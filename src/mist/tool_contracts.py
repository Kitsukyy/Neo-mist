"""Versioned contracts and explicit trusted-code tool registration.

Registration never imports code named by a model. Registry handlers are part of
application trust; declaring a capability is not an OS sandbox.
"""
from copy import deepcopy
from dataclasses import dataclass
import json
from typing import Annotated, Callable, Literal
from uuid import UUID, uuid4

from pydantic import BaseModel, ConfigDict, Field, JsonValue, field_validator, model_validator

ToolName = Annotated[str, Field(pattern=r'^[a-z][a-z0-9_]{0,63}$')]
Capability = Literal['read', 'write', 'execute', 'network', 'share']


class ToolModel(BaseModel):
    model_config = ConfigDict(extra='forbid', strict=True, frozen=True, validate_default=True, allow_inf_nan=False)

    @field_validator('path','cwd',mode='before',check_fields=False)
    @classmethod
    def relative_aliases(cls,path):
        # ./ names the same authorized root; canonicalize before schema checks,
        # permission, audit and journal fingerprints. Hidden names and .. still
        # go through the unchanged descriptor-scoped path validators.
        if isinstance(path,str) and path.startswith('./'):
            while path.startswith('./'):path=path[2:]
            return path or '.'
        return path


class ToolRequest(ToolModel):
    version: Literal[1] = 1
    call_id: UUID = Field(default_factory=uuid4)
    name: ToolName
    arguments: dict[str, JsonValue]
    tool_version: Annotated[int, Field(ge=1)] | None = None

    @model_validator(mode='after')
    def bounded(self):
        if len(json.dumps(self.arguments, ensure_ascii=False, allow_nan=False).encode('utf-8')) > 262144:
            raise ValueError('Tool arguments exceed limit')
        return self


class ToolSpec(ToolModel):
    name: ToolName
    version: Annotated[int, Field(ge=1)] = 1
    description: Annotated[str, Field(min_length=1, max_length=1000)]
    capability: Capability
    effects: Literal['none', 'workspace', 'external'] = 'none'
    agent_visible: bool = True
    parallel_safe: bool = False
    verification: bool = False
    max_output_bytes: Annotated[int, Field(ge=1, le=1048576)] = 262144

    @model_validator(mode='after')
    def consistent(self):
        if self.parallel_safe and (self.capability != 'read' or self.effects != 'none'):
            raise ValueError('Only effect-free reads may opt into parallel execution')
        if self.capability == 'read' and self.effects != 'none':
            raise ValueError('Reads may not declare effects')
        if self.capability == 'write' and self.effects != 'workspace':
            raise ValueError('Writes must declare workspace effects')
        return self


class ToolError(ToolModel):
    code: Literal['unknown_tool', 'invalid_arguments', 'invalid_result', 'permission_denied',
                  'cancelled', 'file_error', 'file_not_found', 'environment_not_found','dependency_cache_missing', 'conflict', 'execution_failed', 'audit_failed', 'effect_uncertain',
                  'isolation_unavailable','process_failed','process_timeout','process_output_limit','process_cancelled',
                  'process_not_found','process_permission','process_resource_limit','process_cleanup_failed','process_launch_failed','verification_failed','replay_blocked']
    message: str
    retryable: Literal[False] = False
    fields: tuple[str, ...] = ()
    input_schema: dict[str, JsonValue] | None = None


class ToolOutcome(ToolModel):
    version: Literal[1] = 1
    call_id: UUID
    name: ToolName
    status: Literal['succeeded', 'failed', 'denied', 'cancelled', 'indeterminate']
    data: dict[str, JsonValue] | None = None
    error: ToolError | None = None
    effect_state: Literal['none', 'applied', 'unknown'] = 'none'
    tool_version: Annotated[int, Field(ge=1)] | None = None

    @model_validator(mode='after')
    def consistent(self):
        if (self.status == 'succeeded') != (self.error is None):
            raise ValueError('Outcome status/error mismatch')
        if self.status == 'succeeded' and self.data is None:
            raise ValueError('Success needs validated data')
        if self.status == 'indeterminate' and self.effect_state == 'none':
            raise ValueError('Indeterminate outcome requires possible effects')
        if self.status == 'succeeded' and self.effect_state == 'unknown':
            raise ValueError('Success cannot claim unknown effects')
        if self.status in ('failed', 'denied', 'cancelled') and self.effect_state != 'none':
            if self.status=='denied' or self.data is None or not (self.error.code.startswith('process_') or self.error.code=='verification_failed'):
                raise ValueError('Possible effects require an indeterminate outcome or a validated process receipt')
        return self

    @property
    def text(self):
        if self.data is None:
            return ''
        value = self.data.get('text')
        return value if isinstance(value, str) else json.dumps(self.data, ensure_ascii=False, allow_nan=False)

    @property
    def diff(self):
        value = self.data.get('diff') if self.data is not None else None
        return value if isinstance(value, str) else ''


class ToolPermission(ToolModel):
    call_id: UUID
    name: ToolName
    capability: Capability
    effects: Literal['none', 'workspace', 'external']
    arguments_json: str
    tool_version: Annotated[int, Field(ge=1)] = 1
    preview: str = ''
    browser_mode: Literal['manual','assisted','autonomous'] | None = None
    execution_mode: Literal['isolated','host'] | None = None
    workspace_sha256: Annotated[str,Field(pattern=r'^[0-9a-f]{64}$')] | None = None

    @property
    def arguments(self):
        return json.loads(self.arguments_json)

    @property
    def path(self):
        value = self.arguments.get('path', '')
        return value if isinstance(value, str) else ''

    @property
    def old(self):
        value = self.arguments.get('old', self.arguments.get('content', ''))
        return value if isinstance(value, str) else ''

    @property
    def new(self):
        value = self.arguments.get('new', '')
        return value if isinstance(value, str) else ''


@dataclass(frozen=True)
class ToolDefinition:
    spec: ToolSpec
    input_model: type[ToolModel]
    output_model: type[ToolModel]
    handler: Callable
    prepare: Callable | None = None


class ToolRegistry:
    def __init__(self):
        self._definitions = {}
        self._frozen = False

    def register(self, spec, input_model, output_model, handler, *, prepare=None):
        if self._frozen:
            raise ValueError('Registry is frozen')
        if not isinstance(spec, ToolSpec) or spec.name in self._definitions:
            raise ValueError('Invalid or duplicate tool definition')
        spec = ToolSpec.model_validate_json(spec.model_dump_json())
        for model in (input_model, output_model):
            if not isinstance(model, type) or not issubclass(model, ToolModel):
                raise ValueError('Tool schemas must derive from ToolModel')
            if model.model_config.get('extra') != 'forbid' or not model.model_config.get('strict'):
                raise ValueError('Tool schemas must reject coercion and extra fields')
            model.model_json_schema()  # Fail at registration, not during execution.
        if not callable(handler):
            raise ValueError('Tool handler must be callable')
        if prepare is not None and not callable(prepare):
            raise ValueError('Preparation must be callable')
        self._definitions[spec.name] = ToolDefinition(spec, input_model, output_model, handler, prepare)

    def freeze(self):
        self._frozen = True

    def get(self, name):
        return self._definitions.get(name)

    def discover(self, *, agent_only=False):
        return tuple(deepcopy({**definition.spec.model_dump(),
                               'input_schema': definition.input_model.model_json_schema(),
                               'output_schema': definition.output_model.model_json_schema()})
                     for definition in self._definitions.values()
                     if not agent_only or definition.spec.agent_visible)
