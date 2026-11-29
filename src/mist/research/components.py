"""Component manifests over the existing ToolRegistry, never a competing executor."""
from dataclasses import dataclass
from time import monotonic
from typing import Annotated,Literal
from pydantic import Field
from mist.tool_contracts import ToolModel,ToolSpec,ToolRequest,ToolName,Capability

class Dependency(ToolModel):
    name: ToolName
    version: Annotated[int,Field(ge=1)] = 1

class ComponentManifest(ToolModel):
    schema_version: Literal[1] = 1
    id: ToolName
    version: Annotated[int,Field(ge=1)] = 1
    kind: Literal['Tool','Strategy','Workflow']
    description: Annotated[str,Field(min_length=1,max_length=1000)]
    capability: Capability
    dependencies: Annotated[tuple[Dependency,...],Field(max_length=20)] = ()
    max_calls: Annotated[int,Field(ge=0,le=100)] = 0
    timeout_seconds: Annotated[float,Field(gt=0,le=120)] = 30.0
    max_output_bytes: Annotated[int,Field(ge=1,le=262144)] = 65536

@dataclass
class ComponentContext:
    execution: object
    _system: object
    _manifest: ComponentManifest
    _deadline: float
    _calls: int = 0
    def invoke(self,name,arguments):
        self.execution.check()
        if monotonic()>self._deadline:raise ValueError('component deadline')
        dependencies={d.name:d.version for d in self._manifest.dependencies}
        if name not in dependencies or self._calls>=self._manifest.max_calls:raise ValueError('undeclared dependency or component budget')
        self._calls+=1
        result=self._system.invoke(ToolRequest(name=name,arguments=arguments,tool_version=dependencies[name]),self.execution)
        if monotonic()>self._deadline:raise ValueError('component deadline')
        return result

class ComponentSDK:
    """Trusted host registration. Manifests are contracts, not a Python sandbox.

    All registrations and invocations use ToolRegistry/ToolSystem validation and
    authorization. Strategy/Workflow handlers may only compose declared ports;
    no model-supplied imports, entrypoints or arbitrary manifest execution.
    """
    def __init__(self,registry):self.registry=registry;self._manifests={};self._system=None
    def register(self,manifest,input_model,output_model,handler):
        m=ComponentManifest.model_validate_json(manifest.model_dump_json())
        if m.id in self._manifests or self.registry.get(m.id):raise ValueError('duplicate component')
        if len({d.name for d in m.dependencies})!=len(m.dependencies):raise ValueError('duplicate dependency')
        for dependency in m.dependencies:
            definition=self.registry.get(dependency.name)
            if definition is None or definition.spec.version!=dependency.version:raise ValueError('missing dependency version')
            if definition.spec.effects!='none':raise ValueError('research components cannot compose effects')
            if definition.spec.capability not in ('read',m.capability):raise ValueError('dependency capability exceeds manifest')
        if m.kind=='Tool' and m.dependencies:raise ValueError('Tool cannot declare composition')
        if m.kind!='Tool' and (not m.dependencies or not m.max_calls):raise ValueError('composition needs bounded dependencies')
        if not callable(handler):raise ValueError('trusted callable required')
        def dispatch(args,context):
            if self._system is None:raise ValueError('SDK not bound')
            # Registry extension copies trusted handlers. Nested operations must
            # still use the system owning this call, with its current Gate and
            # workspace, rather than the replaced (and closed) original host.
            active=getattr(context,'system',None) or self._system
            definition=active.registry.get(m.id)
            if definition is None or definition.handler is not dispatch:raise ValueError('component binding')
            port=ComponentContext(context.execution,active,m,monotonic()+m.timeout_seconds)
            result=handler(args,port)
            context.execution.check()
            if monotonic()>port._deadline:raise ValueError('component deadline')
            return result
        self.registry.register(ToolSpec(name=m.id,version=m.version,description=m.description,
            capability=m.capability,max_output_bytes=m.max_output_bytes),input_model,output_model,dispatch)
        self._manifests[m.id]=m
    def bind(self,system):
        if self._system is not None or system.registry is not self.registry:raise ValueError('SDK binding')
        self._system=system
    def discover(self):
        return tuple({'manifest':m.model_dump(mode='json'),
                      'input_schema':self.registry.get(m.id).input_model.model_json_schema(),
                      'output_schema':self.registry.get(m.id).output_model.model_json_schema()}
                     for m in self._manifests.values())
