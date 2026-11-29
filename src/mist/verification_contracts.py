"""Observable verification contracts, independent of model assertions."""
from typing import Annotated, Literal
from uuid import UUID
from pydantic import Field
from mist.tool_contracts import ToolModel

VerificationStatus=Literal['verified','partial','unverified','failed']

def is_verification_boilerplate(text):
    if not isinstance(text,str):return False
    text=' '.join(text.split())
    summaries=('Resultado parcial: há verificações incompletas, desatualizadas ou obrigatórias pendentes.',
        'Resultado não comprovado: há falhas observadas ainda sem resolução.',
        'Resultado não verificado por critérios observáveis.')
    return any(text in (summary,summary+' A conclusão operacional ainda não foi comprovada.') for summary in summaries)

class Diagnostic(ToolModel):
    category: str
    summary: str
    hints: tuple[str,...] = ()
    excerpt: str = ''

class TestCounts(ToolModel):
    run: Annotated[int,Field(ge=0,le=100000)]
    failed: Annotated[int,Field(ge=0,le=100000)] = 0
    errors: Annotated[int,Field(ge=0,le=100000)] = 0
    skipped: Annotated[int,Field(ge=0,le=100000)] = 0
    expected_failures: Annotated[int,Field(ge=0,le=100000)] = 0

class VerificationResult(ToolModel):
    version: Literal[1] = 1
    call_id: UUID
    kind: Literal['script','cli','python_project','file']
    check: Literal['run','syntax'] | None = None
    check_key: str
    scope: str
    status: VerificationStatus
    input_digest: str
    source_digests: dict[str,str]
    test_digests: dict[str,str] = Field(default_factory=dict)
    criteria: dict[str,bool]
    diagnostic: Diagnostic
    process: dict | None = None
    tests: TestCounts | None = None
    text: str

class VerificationRequirement(ToolModel):
    tool: Literal['verify_script','verify_cli','verify_python_project','verify_file']
    arguments: dict

class VerificationPolicy(ToolModel):
    checks: Annotated[tuple[VerificationRequirement,...],Field(max_length=8)] = ()
    allow_test_changes: bool = False

class VerificationSummary(ToolModel):
    status: VerificationStatus = 'unverified'
    verified: int = 0
    failed: int = 0
    partial: int = 0
    stale: int = 0
    unresolved_operations: int = 0
    pending_required: int = 0
    corrections: int = 0
    scope: Literal['registered_checks','required_checks','package_installs','none'] = 'none'
    text: str = 'Nenhuma verificação observável registrada.'
    checks: tuple[dict,...] = ()
