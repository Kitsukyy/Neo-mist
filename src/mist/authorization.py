from mist.errors import ErrorCode, MistError


class Authorizer:
    def __init__(self, autonomy=None):
        self.autonomy = autonomy

    def require_tool(self, tool_name, execution=None) -> None:
        if self.autonomy is not None and execution is not None:
            self.autonomy.require(tool_name, execution)
            return
        # No executor exists. Tool names and model output cannot grant authority.
        raise MistError(ErrorCode.AUTHORIZATION_DENIED)


# Registered trusted code still has to honor runtime/Guard. A model cannot add
# names here or grant itself authority by declaring a harmless capability.
import hashlib,json
from datetime import datetime,timezone
from typing import Annotated,Literal
from pydantic import Field,field_validator
from mist.tool_contracts import ToolModel

KNOWN_AUTOMATION={
 **{name:('read','none') for name in ('read_file','list_files','read_file_range','search_files','inspect_project','describe_tool','workspace_info')},
 **{name:('write','workspace') for name in ('edit_file','create_file','create_directory','apply_patch','delete_path','rename_path')},
 'run_command':('execute','external'),
 **{name:('execute','none') for name in ('python_interpreters','python_environment')},
 **{name:('execute','external') for name in ('python_create_environment','python_install_dependencies','python_run','verify_script','verify_cli','verify_python_project')},
 'runtime_status':('read','none'),'application_status':('read','none'),
 'system_install_status':('read','none'),'verify_file':('read','none'),
}

def arguments_sha256(permission):
    return hashlib.sha256(json.dumps(permission.arguments,sort_keys=True,ensure_ascii=False,separators=(',',':')).encode()).hexdigest()


def workspace_binding_sha256(files):
    binding = json.dumps([files.root, files._root_identity], ensure_ascii=False)
    return hashlib.sha256(binding.encode('utf-8')).hexdigest()


class PolicyGrant(ToolModel):
    scope: Literal['exact','workspace_session'] = 'exact'
    name: str
    tool_version: Annotated[int,Field(ge=1)]=1
    capability: Literal['read','write','execute','network','share']
    effects: Literal['none','workspace','external']
    workspace_sha256: Annotated[str,Field(pattern=r'^[0-9a-f]{64}$')]
    arguments_sha256: Annotated[str,Field(pattern=r'^[0-9a-f]{64}$')]
    expires_at: datetime
    @field_validator('expires_at')
    @classmethod
    def aware(cls,value):
        if value.tzinfo is None:raise ValueError('timezone required')
        return value

class PolicyDecision(ToolModel):
    decision: Literal['allow','ask']
    source: Literal['manual','grant','broad']
    reason: str

class PolicyGate:
    """Pure decision over immutable permission; no callback or effect execution."""
    @staticmethod
    def evaluate(permission,*,level=0,grants=(),broad_workspace=None):
        from mist.tool_contracts import ToolPermission
        ask=PolicyDecision(decision='ask',source='manual',reason='explicit_approval_required')
        if not isinstance(permission,ToolPermission):return ask
        # Only exact, expiring grants can automate browser navigation, and only
        # in a host-approved autonomous session. Actions/open/control never use
        # this path; broad workspace access does not authorize browser traffic.
        if (permission.name in ('browser_navigate','browser_new_tab')
                and permission.browser_mode=='autonomous' and permission.capability=='network'
                and permission.effects=='external' and permission.workspace_sha256 and level in (1,2)):
            for raw in grants:
                g=PolicyGrant.model_validate_json(raw.model_dump_json())
                if (g.name==permission.name and g.tool_version==permission.tool_version
                    and g.capability==permission.capability and g.effects==permission.effects
                    and g.workspace_sha256==permission.workspace_sha256
                    and g.arguments_sha256==arguments_sha256(permission)
                    and g.expires_at>datetime.now(timezone.utc)):
                    return PolicyDecision(decision='allow',source='grant',reason='exact_browser_navigation_grant')
        if permission.execution_mode!='host' and permission.workspace_sha256 and level in (1,2):
            for grant in grants:
                if (grant.scope=='workspace_session' and grant.name==permission.name
                        and grant.tool_version==permission.tool_version and grant.capability==permission.capability
                        and grant.effects==permission.effects and grant.workspace_sha256==permission.workspace_sha256
                        and grant.expires_at>datetime.now(timezone.utc)
                        and (KNOWN_AUTOMATION.get(permission.name)==(permission.capability,permission.effects)
                             or permission.name=='share_context' and permission.capability=='share' and permission.effects=='none')
                        and (permission.capability!='execute' or permission.execution_mode=='isolated')):
                    return PolicyDecision(decision='allow',source='grant',reason='workspace_session_grant')
        if (permission.execution_mode=='host'  or permission.capability in ('share','network')
                or KNOWN_AUTOMATION.get(permission.name)!=(permission.capability,permission.effects)
                or not permission.workspace_sha256):return ask
        if permission.capability=='execute' and permission.execution_mode!='isolated':return ask
        if level==1:
            for raw in grants:
                grant=PolicyGrant.model_validate_json(raw.model_dump_json())
                if (grant.name==permission.name and grant.tool_version==permission.tool_version
                    and grant.capability==permission.capability and grant.effects==permission.effects
                    and grant.workspace_sha256==permission.workspace_sha256
                    and grant.arguments_sha256==arguments_sha256(permission)
                    and grant.expires_at>datetime.now(timezone.utc)):
                    return PolicyDecision(decision='allow',source='grant',reason='exact_unexpired_grant')
        if level==2 and broad_workspace==permission.workspace_sha256:
            return PolicyDecision(decision='allow',source='broad',reason='explicit_workspace_access')
        return ask


def workspace_session_grants(files,registry):
    """Trusted host opt-in for one owning console; never accepted from a model.

    Files stay within the validated workspace, execution stays isolated, and
    Host, external sharing, deletion, identity, memory deletion and arbitrary
    network remain manual.
    """
    from datetime import timedelta
    binding=workspace_binding_sha256(files)
    expires=datetime.now(timezone.utc)+timedelta(hours=24)
    result=[]
    for name,(capability,effects) in KNOWN_AUTOMATION.items():
        definition=registry.get(name)
        if definition is None or name in ('delete_path','rename_path'):continue
        result.append(PolicyGrant(scope='workspace_session',name=name,tool_version=definition.spec.version,
            capability=capability,effects=effects,workspace_sha256=binding,arguments_sha256='0'*64,expires_at=expires))
    return tuple(result)
