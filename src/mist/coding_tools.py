"""File/project tools registered in the existing Tool System."""
import fnmatch
from typing import Annotated, Literal
from pydantic import Field, model_validator
from mist.files import FileReadError, MAX_BYTES, _parts
from mist.tool_contracts import ToolModel, ToolSpec
from mist.workspace import AppliedChangeError

class PathInput(ToolModel):
    path: Annotated[str,Field(min_length=1,max_length=4096)]
    @model_validator(mode='after')
    def safe(self):
        _parts(self.path)
        return self
class DirectoryInput(ToolModel):
    path: str='.'
    depth: Annotated[int,Field(ge=1,le=8)]=4
    limit: Annotated[int,Field(ge=1,le=200)]=200
    @model_validator(mode='after')
    def safe(self):
        _parts(self.path,directory=True)
        return self
class RangeInput(PathInput):
    start_line: Annotated[int,Field(ge=1)]=1
    end_line: Annotated[int,Field(ge=1)]|None=None
    @model_validator(mode='after')
    def interval(self):
        if self.end_line is not None and self.end_line<self.start_line:raise ValueError('Reversed interval')
        return self
class ReadRangeData(ToolModel):
    text:str
    path:str
    digest:str
    start_line:int
    end_line:int
    total_lines:int
    truncated:bool
    encoding:str='utf-8'
class SearchInput(DirectoryInput):
    query:Annotated[str,Field(min_length=1,max_length=256)]
    mode:Literal['name','content']='name'
    case_sensitive:bool=False
class Match(ToolModel):
    path:str
    line:int|None=None
    text:str=''
class SearchData(ToolModel):
    text:str
    matches:list[Match]
    truncated:bool
    skipped:int=0
class Entry(ToolModel):
    path:str
    kind:str
class TreeData(ToolModel):
    text:str
    entries:list[Entry]
    truncated:bool
class WorkspaceInfoInput(ToolModel):
    script: str | None = Field(default=None,max_length=4096,description='Script .py existente, relativo à pasta autorizada, para obter um comando exato de terminal. Não executa o programa.')
    find_script: bool = Field(default=False,description='Se um comando de abertura foi solicitado sem nome de arquivo, procurar um único script principal na raiz. Sem isso, consultar apenas a pasta e o escopo.')
    environment: str | None = Field(default=None,max_length=64,description='Ambiente existente .venv ou .venv-nome; sem valor usa a seleção do projeto.')
    @model_validator(mode='after')
    def safe(self):
        from mist.development import ENV_NAME
        if self.script is not None:
            try:_parts(self.script)
            except FileReadError:raise ValueError('Relative Python script required') from None
            if not self.script.endswith('.py'):raise ValueError('Python script required')
        if self.environment is not None and not ENV_NAME.fullmatch(self.environment):raise ValueError('Project environment required')
        return self
class WorkspaceInfoData(ToolModel):
    text:str
    root:str
    storage:Literal['persistent_host_workspace']='persistent_host_workspace'
    scope:Literal['authorized_root_only']='authorized_root_only'
    desktop_configured:bool
    script:str|None=None
    environment:str|None=None
    terminal_command:str|None=None
    script_candidates:list[str]=Field(default_factory=list)
    candidates_truncated:bool=False
    issues:list[str]=Field(default_factory=list)
    scripts_inspected:bool=False

def workspace_info(a,c):
    import os,shlex
    c.files._anchor()
    root=str(c.files.root);environment=None;command=None;script=a.script;issues=[]
    candidates=[];truncated=False
    if script is None and a.find_script:
        listing=c.files.list('.')
        candidates=[name for name,kind in listing.entries if kind=='arquivo' and name.endswith('.py')
            and not name.startswith('test') and not name.endswith('_test.py')]
        truncated=listing.truncated or len(candidates)>20
        if len(candidates)==1 and not truncated:script=candidates[0]
    text='Pasta real e persistente do host que executa a Mist: '+root+'. O isolamento dos processos não torna os arquivos dessa pasta inexistentes no host. Outras pastas continuam fora do escopo autorizado.'
    if script is not None:
        c.files.snapshot(script)
        try:
            environment,interpreter=c.files.development_environment.host_interpreter(a.environment)
            if environment:c.files.development_environment.tree(environment)
        except FileReadError:
            issues.append('environment_selection_required')
            text+='\nO ambiente Python precisa ser escolhido ou corrigido antes de fornecer o comando.'
        else:
            command='cd '+shlex.quote(root)+' && '+shlex.join([interpreter,'./'+script])
            text+='\nComando para um terminal nesse mesmo host, partindo de qualquer diretório:\n'+command
    return WorkspaceInfoData(text=text,root=root,desktop_configured=bool(os.environ.get('DISPLAY')),
        script=script,environment=environment,terminal_command=command,script_candidates=candidates[:20],candidates_truncated=truncated,issues=issues,scripts_inspected=bool(a.script or a.find_script))
class CreateInput(PathInput):
    content:Annotated[str,Field(max_length=MAX_BYTES)]
class VersionInput(PathInput):
    expected_digest:Annotated[str,Field(pattern='^[0-9a-f]{64}$')]
class PatchEdit(ToolModel):
    start_line:Annotated[int,Field(ge=1)]
    end_line:Annotated[int,Field(ge=0)]
    old:Annotated[str,Field(max_length=MAX_BYTES)]
    new:Annotated[str,Field(max_length=MAX_BYTES)]
class PatchInput(VersionInput):
    edits:Annotated[list[PatchEdit],Field(min_length=1,max_length=32)]
class DeleteInput(VersionInput):
    directory:bool=False
class ChangeData(ToolModel):
    text:str
    path:str
    operation:str
    diff:str
    durable:bool
    digest:str|None=None
    recovery_path:str|None=None
class EmptyInput(ToolModel):pass
class GitDiffInput(ToolModel):
    staged:bool=False
class GitData(ToolModel):
    text:str
    truncated:bool
    operation:str
    scoped:bool=True
class SchemaInput(ToolModel):
    name:str
class SchemaData(ToolModel):
    text:str
    definition:dict

def read_range(a,c):
    snapshot=c.files.snapshot(a.path);lines=snapshot.text.splitlines(keepends=True)
    if a.start_line>len(lines)+1:raise FileReadError('Linha inicial além do fim do arquivo.')
    end=min(a.end_line or len(lines),len(lines))
    return ReadRangeData(text=''.join(lines[a.start_line-1:end]),path=a.path,digest=snapshot.digest,
                         start_line=a.start_line,end_line=end,total_lines=len(lines),
                         truncated=a.start_line>1 or end<len(lines))

def inspect(a,c):
    entries,truncated=c.files.walk(a.path,depth=a.depth,limit=a.limit,execution=c.execution)
    return TreeData(text='\n'.join(f'{kind}: {path}' for path,kind in entries),
                    entries=[Entry(path=path,kind=kind) for path,kind in entries],truncated=truncated)

def search(a,c):
    entries,truncated=c.files.walk(a.path,depth=a.depth,limit=200,execution=c.execution)
    matches=[];skipped=0
    query=a.query if a.case_sensitive else a.query.casefold()
    for path,kind in entries:
        c.execution.check()
        if a.mode=='name':
            target=path if a.case_sensitive else path.casefold()
            if fnmatch.fnmatchcase(target,query) or fnmatch.fnmatchcase(target.rsplit('/',1)[-1],query):
                matches.append(Match(path=path))
        elif kind=='arquivo':
            try:lines=c.files.read(path).splitlines()
            except FileReadError:skipped+=1;continue
            for line,text in enumerate(lines,1):
                if query in (text if a.case_sensitive else text.casefold()):
                    matches.append(Match(path=path,line=line,text=text[:500]))
                    if len(text)>500:truncated=True
                    if len(matches)>=a.limit:truncated=True;break
        if len(matches)>=a.limit:truncated=True;break
    return SearchData(text='\n'.join(f'{m.path}:{m.line or ""} {m.text}' for m in matches),
                      matches=matches,truncated=truncated,skipped=skipped)

def apply(a,c):
    try:data=c.files.commit(c.prepared,c.execution)
    except AppliedChangeError as exc:
        c.applied(exc.data)
        raise
    except FileReadError:
        c.effect_known=True
        raise
    c.applied(data)
    return ChangeData(**data)

def register_coding_tools(registry):
    def add(name,description,model,result,handler,*,prepare=None,write=False):
        registry.register(ToolSpec(name=name,description=description,capability='write' if write else 'read',
                          effects='workspace' if write else 'none',
                          parallel_safe=name in ('read_file_range','search_files','inspect_project')),model,result,handler,prepare=prepare)
    add('read_file_range','Ler intervalo de linhas e obter digest da versão.',RangeInput,ReadRangeData,read_range)
    add('search_files','Buscar nomes por glob ou conteúdo literal.',SearchInput,SearchData,search)
    add('inspect_project','Inspecionar árvore limitada do projeto.',DirectoryInput,TreeData,inspect)
    add('workspace_info','Consultar a pasta real e persistente autorizada no host. Com script existente, obter comando exato para um terminal no mesmo host; não executa nem concede acesso fora da pasta.',WorkspaceInfoInput,WorkspaceInfoData,workspace_info)
    add('create_file','Criar arquivo UTF-8 sem sobrescrever.',CreateInput,ChangeData,apply,write=True,
        prepare=lambda a,w:w.prepare('create_file',a.path,content=a.content))
    add('create_directory','Criar um diretório sem substituir caminhos.',PathInput,ChangeData,apply,write=True,
        prepare=lambda a,w:w.prepare('create_directory',a.path))
    add('apply_patch','Aplicar edições de linhas sobre digest e contexto exatos.',PatchInput,ChangeData,apply,write=True,
        prepare=lambda a,w:w.prepare('apply_patch',a.path,edits=a.edits,expected_digest=a.expected_digest))
    add('delete_path','Excluir arquivo textual ou diretório vazio da versão aprovada.',DeleteInput,ChangeData,apply,write=True,
        prepare=lambda a,w:w.prepare('delete_path',a.path,expected_digest=a.expected_digest,directory=a.directory))
    from mist.git_workspace import query_git
    add('git_status','Consultar status Git sem hooks/configuração executável.',EmptyInput,GitData,
        lambda a,c:GitData(**query_git(c.files,'git_status',c.execution)))
    add('git_diff','Consultar diff Git; staged seleciona o índice.',GitDiffInput,GitData,
        lambda a,c:GitData(**query_git(c.files,'git_diff',c.execution,staged=a.staged)))
    def describe(a,c):
        active=c.registry if getattr(c,'registry',None) is not None else registry
        definition=next((item for item in active.discover(agent_only=True) if item['name']==a.name),None)
        if definition is None:raise FileReadError('Ferramenta não encontrada.')
        import json
        return SchemaData(text=json.dumps(definition,ensure_ascii=False),definition=definition)
    add('describe_tool','Consultar o schema de uma ferramenta antes de usá-la.',SchemaInput,SchemaData,describe)
