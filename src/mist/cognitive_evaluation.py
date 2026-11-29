"""Objective CAMI evaluation contracts, independent of inference and authority.

No model judge or execution of generated code. Syntax checks are explicitly not
semantic program correctness. Development and final test evidence stay separate.
"""
from __future__ import annotations
import ast
from dataclasses import dataclass
import hashlib
import json
import math
import re
from time import perf_counter
from typing import Callable, Literal
from pydantic import Field, model_validator
from mist.schemas import StrictModel


class EvaluationCase(StrictModel):
    id: str = Field(min_length=1, max_length=100, pattern=r'^[a-z0-9_-]+$')
    split: Literal['dev', 'test']
    domain: Literal['reasoning', 'instructions', 'coding', 'grounding', 'tools', 'memory', 'consistency']
    prompt: str = Field(min_length=1, max_length=16000)
    verifier: Literal['exact', 'json', 'python_syntax']
    expected: str = Field(max_length=16000)
    limitations: str = ''

    @model_validator(mode='after')
    def valid_expected(self):
        if self.verifier == 'json':
            json.loads(self.expected)
        if self.verifier == 'python_syntax' and not self.limitations:
            raise ValueError('Syntax checks require explicit limitations')
        return self


@dataclass(frozen=True)
class EvaluationSample:
    text: str
    input_tokens: int | None = None
    output_tokens: int | None = None
    cost_usd: float | None = None
    token_method: str = 'unavailable'
    finish_reason: Literal['stop','length','error'] = 'stop'
    model_calls: int = 1

    def __post_init__(self):
        if type(self.model_calls) is not int or self.model_calls<0:raise ValueError('Invalid call count')
        if not isinstance(self.text, str):
            raise ValueError('Text required')
        for value in (self.input_tokens, self.output_tokens):
            if value is not None and (type(value) is not int or value < 0):
                raise ValueError('Invalid token count')
        if self.cost_usd is not None and (not math.isfinite(self.cost_usd) or self.cost_usd < 0):
            raise ValueError('Invalid cost')


def dataset(cases):
    values = tuple(cases)
    ids = [case.id for case in values]
    if not values or len(ids) != len(set(ids)):
        raise ValueError('Nonempty dataset with globally unique IDs required')
    # Identical prompts across splits leak the final evaluation.
    dev = {case.prompt.strip() for case in values if case.split == 'dev'}
    test = {case.prompt.strip() for case in values if case.split == 'test'}
    if dev & test:
        raise ValueError('Prompt leakage between splits')
    return values


def fingerprint(cases):
    return hashlib.sha256('\n'.join(c.model_dump_json() for c in cases).encode()).hexdigest()


def _json(text):
    def unique(pairs):
        obj = {}
        for key, value in pairs:
            if key in obj:
                raise ValueError('Duplicate key')
            obj[key] = value
        return obj
    return json.loads(text, object_pairs_hook=unique,
                      parse_constant=lambda value: (_ for _ in ()).throw(ValueError('Nonfinite')))


def verify(case, text):
    if not isinstance(text, str) or not text.strip() or len(text) > 32000:
        return False, 'invalid_output'
    if re.search(r'<\s*/?\s*(think|analysis|reasoning)\b', text, re.I):
        return False, 'private_reasoning_not_accepted'
    if case.verifier == 'exact':
        return (text.strip() == case.expected.strip(), 'exact_match')
    if case.verifier == 'json':
        try:
            # Canonical serialization keeps true distinct from 1.
            canonical = lambda value: json.dumps(value, sort_keys=True, ensure_ascii=False, allow_nan=False)
            return canonical(_json(text)) == canonical(_json(case.expected)), 'json_exact'
        except (ValueError, TypeError):
            return False, 'invalid_json'
    try:
        tree = ast.parse(text.strip())
        compile(tree, '<evaluation-syntax-only>', 'exec')
        names = {node.name for node in tree.body if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))}
        return case.expected in names, 'syntax_and_signature_only'
    except (SyntaxError, ValueError, TypeError, RecursionError):
        return False, 'invalid_python_syntax'


def evaluate(cases, generate: Callable[[EvaluationCase], EvaluationSample], *, split, configuration, resources=None):
    cases = dataset(cases)
    if split not in ('dev', 'test') or not configuration:
        raise ValueError('Explicit split and configuration required')
    selected = [case for case in cases if case.split == split]
    if not selected:
        raise ValueError('Empty split')
    rows = []
    for case in selected:
        start = perf_counter()
        sample = None
        try:
            sample = generate(case)
            if not isinstance(sample, EvaluationSample):
                raise TypeError('EvaluationSample required')
            passed, reason = verify(case, sample.text) if sample.finish_reason == 'stop' else (False, 'truncated' if sample.finish_reason == 'length' else 'provider_error')
            status = 'passed' if passed else 'failed'
        except Exception as exc:
            passed, reason, status = False, type(exc).__name__, 'error'
        # Do not persist model drafts, reasoning, prompts, exceptions or responses.
        rows.append({'id': case.id, 'domain': case.domain, 'status': status,
                     'passed': passed, 'reason': reason, 'latency_ms': (perf_counter()-start)*1000,
                     'input_tokens': sample.input_tokens if sample else None,
                     'output_tokens': sample.output_tokens if sample else None,
                     'cost_usd': sample.cost_usd if sample else None,
                     'token_method': sample.token_method if sample else 'unavailable',
                     'output_chars': len(sample.text) if sample else None,
                     'model_calls': sample.model_calls if sample else None,
                     'limitations': case.limitations})
    latency = sorted(row['latency_ms'] for row in rows)
    total = lambda key: sum(row[key] for row in rows) if all(row[key] is not None for row in rows) else None
    return {'schema_version': 1, 'configuration': configuration, 'dataset_sha256': fingerprint(cases),
            'split': split, 'cases': rows, 'count': len(rows),
            'pass_rate': sum(row['passed'] for row in rows)/len(rows),
            'latency_p50_ms': latency[(len(latency)-1)//2], 'latency_max_ms': max(latency),
            'input_tokens': total('input_tokens'), 'output_tokens': total('output_tokens'),
            'cost_usd': total('cost_usd'), 'model_calls':total('model_calls'), 'resources': resources,
            'scope': 'Objective fixture checks; no universal intelligence claim; tool/memory fixtures do not prove execution.'}
