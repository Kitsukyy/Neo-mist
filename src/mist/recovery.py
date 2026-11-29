"""Offline backup/recovery of canonical memory and existing operational domains.

The registry's memory, policy and operational watermarks must match exactly.
Recovery preserves a private copy of the displaced directory. Identity/config
are never silently overwritten; optional identity files are backed up and bound.
"""
from contextlib import contextmanager,closing
from datetime import datetime,timezone
from pathlib import Path
from uuid import UUID,uuid4
import ctypes,fcntl,json,os,shutil,sqlite3,tempfile
from nemos.api import Nemos
from nemos import NemosError
from functools import wraps
from nemos.storage import SQLiteMemoryStore
from mist.migration import private,digest,OperationalTable,MigrationError
from mist import persistence_validation

class RecoveryError(ValueError):
 def __init__(self,code):self.code=code;super().__init__(code)

def safe_operation(function):
 @wraps(function)
 def run(*args,**kwargs):
  try:return function(*args,**kwargs)
  except RecoveryError:raise
  except MigrationError as error:raise RecoveryError(error.code) from None
  except (NemosError,OSError,sqlite3.Error,ValueError,TypeError,KeyError,AttributeError):raise RecoveryError('recovery_contract_invalid') from None
 return run

@contextmanager
def offline(directory):
 root=Path(directory).absolute();fds=[]
 try:
  private(root,directory=True)
  for file in (root/'nemos.lock',*sorted(root.glob('agent-*.lock'))):
   private(file);fd=os.open(file,os.O_RDONLY|os.O_NOFOLLOW);fds.append(fd)
   try:fcntl.flock(fd,fcntl.LOCK_EX|fcntl.LOCK_NB)
   except BlockingIOError:raise RecoveryError('application_busy') from None
  if any(root.glob('*-wal')) or any(root.glob('*-journal')):raise RecoveryError('application_not_quiescent')
  yield root
 finally:
  for fd in reversed(fds):os.close(fd)

def covered_directory(root,identity_directory=None):
 known={'nemos.sqlite3','registry.sqlite3','projects.sqlite3','nemos.lock','migration-manifest.json','recovery-manifest.json'}
 identity=Path(identity_directory).absolute() if identity_directory is not None else None
 relative=None
 if identity is not None and identity.is_relative_to(root):
  if identity.parent!=root:raise RecoveryError('nested_identity_requires_separate_recovery')
  relative=identity.name;known.add(relative)
  if {p.name for p in identity.iterdir()}!={'identity.sqlite3','profile'}:raise RecoveryError('uncovered_identity_entry')
 for path in root.iterdir():
  if path.name in known:
   private(path,directory=path.name==relative)
   continue
  if path.name.startswith('agent-') and path.name.endswith('.lock'):
   try:UUID(path.name[6:-5])
   except ValueError:raise RecoveryError('uncovered_directory_entry') from None
   private(path);continue
  raise RecoveryError('uncovered_directory_entry')
 return relative

def copy_private(origin,destination):
 private(origin)
 fd=os.open(destination,os.O_WRONLY|os.O_CREAT|os.O_EXCL|os.O_NOFOLLOW,0o600)
 with Path(origin).open('rb') as stream,os.fdopen(fd,'wb') as target:shutil.copyfileobj(stream,target);target.flush();os.fsync(target.fileno())

def rename(source,destination,flags):
 libc=ctypes.CDLL(None,use_errno=True)
 libc.renameat2.argtypes=[ctypes.c_int,ctypes.c_char_p,ctypes.c_int,ctypes.c_char_p,ctypes.c_uint]
 libc.renameat2.restype=ctypes.c_int
 if libc.renameat2(-100,os.fsencode(source),-100,os.fsencode(destination),flags)!=0:raise RecoveryError('atomic_publish_failed')

def sync(path):
 fd=os.open(path,os.O_RDONLY|os.O_NOFOLLOW)
 try:os.fsync(fd)
 finally:os.close(fd)

def write(path,data):
 fd=os.open(path,os.O_WRONLY|os.O_CREAT|os.O_EXCL|os.O_NOFOLLOW,0o600)
 with os.fdopen(fd,'w') as stream:stream.write(data);stream.flush();os.fsync(stream.fileno())

def sqlite_copy(connection,schema,path):
 fd=os.open(path,os.O_RDWR|os.O_CREAT|os.O_EXCL|os.O_NOFOLLOW,0o600);os.close(fd)
 with closing(sqlite3.connect(path)) as target:connection.backup(target,name=schema)
 sync(path)

def validate_operational_snapshot(directory,namespace):
 with closing(sqlite3.connect((directory/'nemos.sqlite3').as_uri()+'?mode=ro',uri=True)) as db:
  db.row_factory=sqlite3.Row;db.execute('PRAGMA trusted_schema=OFF');db.execute('PRAGMA query_only=ON')
  names={r[0] for r in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
  tables=[]
  for name in sorted(names&persistence_validation.COLUMNS.keys()):
   columns=tuple(row['name'] for row in db.execute('PRAGMA table_info('+name+')'))
   tables.append(OperationalTable(name,columns,tuple(tuple(row) for row in db.execute('SELECT * FROM '+name))))
  persistence_validation.operational(tables)
  if (directory/'projects.sqlite3').exists():
   db.execute('ATTACH DATABASE ? AS projects',((directory/'projects.sqlite3').as_uri()+'?mode=ro',))
   persistence_validation.projects(db,namespace=namespace)

@safe_operation
def backup_application(directory,destination,*,identity_directory=None):
 """Offline snapshot; no credential/model/cache/audit-file scraping.

 Identity is optionally included as a separate bound component. The manifest
 explicitly enumerates external components omitted from this backup contract.
 """
 dest=Path(destination).absolute();private(dest.parent,directory=True)
 if dest.exists() or dest.is_symlink():raise RecoveryError('destination_exists')
 with offline(directory) as root:
  identity_relative=covered_directory(root,identity_directory)
  with tempfile.TemporaryDirectory(prefix='.mist-backup-',dir=dest.parent) as temporary:
   stage=Path(temporary)/'snapshot';stage.mkdir(mode=0o700)
   for file in ('nemos.sqlite3','registry.sqlite3'):private(root/file)
   with closing(sqlite3.connect((root/'nemos.sqlite3').as_uri()+'?mode=ro',uri=True,isolation_level=None)) as db:
    db.execute('PRAGMA trusted_schema=OFF');db.execute('PRAGMA query_only=ON')
    db.execute('ATTACH DATABASE ? AS registry',((root/'registry.sqlite3').as_uri()+'?mode=ro',))
    components={'main':'nemos.sqlite3','registry':'registry.sqlite3'}
    if (root/'projects.sqlite3').exists():
     private(root/'projects.sqlite3');db.execute('ATTACH DATABASE ? AS projects',((root/'projects.sqlite3').as_uri()+'?mode=ro',));components['projects']='projects.sqlite3'
    identity=None;profile_data=None
    if identity_directory is not None:
     identity=Path(identity_directory).absolute();private(identity,directory=True)
     for file in ('identity.sqlite3','profile'):private(identity/file)
     profile_data=(identity/'profile').read_bytes()
     db.execute('ATTACH DATABASE ? AS identity',((identity/'identity.sqlite3').as_uri()+'?mode=ro',))
     (stage/'identity').mkdir(mode=0o700);components['identity']='identity/identity.sqlite3'
    db.execute('BEGIN')
    for schema in components:
     if db.execute(f'PRAGMA {schema}.quick_check').fetchone()[0]!='ok':raise RecoveryError('component_integrity')
    if (db.execute('PRAGMA main.user_version').fetchone()[0],db.execute('PRAGMA registry.user_version').fetchone()[0])!=(13,5):raise RecoveryError('upgrade_requires_separate_backup')
    source_hashes={name:digest(root/name) for schema,name in components.items() if schema!='identity'}
    identity_hashes={name:digest(identity/name) for name in ('identity.sqlite3','profile')} if identity is not None else {}
    for schema,name in components.items():sqlite_copy(db,schema,stage/name)
    if identity is not None:
     if profile_data!=(identity/'profile').read_bytes():raise RecoveryError('identity_changed')
     fd=os.open(stage/'identity/profile',os.O_WRONLY|os.O_CREAT|os.O_EXCL,0o600)
     with os.fdopen(fd,'wb') as stream:stream.write(profile_data);stream.flush();os.fsync(stream.fileno())
   # Validate the copied canonical pair. The source has never been opened writable.
   with Nemos(stage,authorize=lambda *a:False,admin=lambda a:a=='diagnostics') as api:
    state=api.diagnostics();namespace=str(api.storage.namespace)
   validate_operational_snapshot(stage,namespace)
   files={str(file.relative_to(stage)):digest(file) for file in stage.rglob('*') if file.is_file() and file.name!='nemos.lock'}
   omitted=['models','caches','credentials','external_audit_files','configuration']
   if identity_directory is None:omitted.append('identity')
   manifest={'format_version':1,'coverage':'mist-memory-operational-domains','namespace':namespace,
    'created_at':datetime.now(timezone.utc).isoformat(),'files':files,'source_sha256':source_hashes,'identity_source_sha256':identity_hashes,'omitted':omitted,
    'identity_relative':identity_relative,'identity_restore':'separate_existing_identity_recovery_only','diagnostics':state.model_dump(mode='json')}
   write(stage/'application-backup.json',json.dumps(manifest,indent=2)+'\n')
   write(stage/'complete',namespace)
   if (stage/'identity').exists():sync(stage/'identity')
   sync(stage);rename(stage,dest,1);sync(dest.parent)
   return manifest

@safe_operation
def recover_application(directory,snapshot,*,identity_directory=None):
 """Recover a stationary snapshot only; never overwrite a newer registry/journal.

 The old directory is quarantined for inspection, not erased. Existing identity
 may be checked against the backed-up component, but is never replaced here.
 """
 snap=Path(snapshot).absolute();private(snap,directory=True)
 for name in ('application-backup.json','complete','registry.sqlite3','nemos.sqlite3'):private(snap/name)
 try:manifest=json.loads((snap/'application-backup.json').read_text())
 except (ValueError,UnicodeError):raise RecoveryError('invalid_manifest') from None
 allowed={'nemos.sqlite3','registry.sqlite3','projects.sqlite3','identity/identity.sqlite3','identity/profile'}
 if (type(manifest.get('format_version')) is not int or manifest.get('format_version')!=1 or manifest.get('coverage')!='mist-memory-operational-domains'
     or not isinstance(manifest.get('files'),dict) or not {'nemos.sqlite3','registry.sqlite3'}<=manifest['files'].keys()
     or set(manifest['files'])-allowed):raise RecoveryError('invalid_manifest')
 UUID(manifest['namespace'])
 if (snap/'complete').read_text()!=manifest['namespace']:raise RecoveryError('incomplete_snapshot')
 for name,value in manifest['files'].items():
  private(snap/name)
  if digest(snap/name)!=value:raise RecoveryError('snapshot_changed')
 if identity_directory is not None:
  identity=Path(identity_directory).absolute();private(identity,directory=True)
  for file in ('identity.sqlite3','profile'):
   private(identity/file)
   if manifest.get('identity_source_sha256',{}).get(file)!=digest(identity/file):raise RecoveryError('identity_binding_changed')
 with offline(directory) as root:
  relative=covered_directory(root,identity_directory)
  if relative!=manifest.get('identity_relative'):raise RecoveryError('identity_location_changed')
  private(root/'registry.sqlite3')
  with closing(sqlite3.connect((root/'registry.sqlite3').as_uri()+'?mode=ro',uri=True)) as current,closing(sqlite3.connect((snap/'registry.sqlite3').as_uri()+'?mode=ro',uri=True)) as saved:
   current.execute('PRAGMA trusted_schema=OFF');saved.execute('PRAGMA trusted_schema=OFF')
   if SQLiteMemoryStore._registry_state(current)!=SQLiteMemoryStore._registry_state(saved):raise RecoveryError('stale_registry_or_operations')
  if ('projects.sqlite3' in manifest['files'])!=(root/'projects.sqlite3').exists():raise RecoveryError('project_domain_changed')
  if (root/'projects.sqlite3').exists():
   private(root/'projects.sqlite3')
   if digest(root/'projects.sqlite3')!=manifest.get('source_sha256',{}).get('projects.sqlite3'):raise RecoveryError('project_domain_changed')
  work=Path(tempfile.mkdtemp(prefix='.mist-recover-',dir=root.parent));published=False
  try:
   stage=work/'candidate';stage.mkdir(mode=0o700)
   for name in ('nemos.sqlite3','registry.sqlite3','projects.sqlite3'):
    if name not in manifest['files']:continue
    fd=os.open(stage/name,os.O_WRONLY|os.O_CREAT|os.O_EXCL,0o600)
    with (snap/name).open('rb') as stream,os.fdopen(fd,'wb') as target:shutil.copyfileobj(stream,target);target.flush();os.fsync(target.fileno())
   if relative is not None:
    (stage/relative).mkdir(mode=0o700)
    for file in ('identity.sqlite3','profile'):copy_private(Path(identity_directory)/file,stage/relative/file)
   if (root/'migration-manifest.json').exists():copy_private(root/'migration-manifest.json',stage/'migration-manifest.json')
   with Nemos(stage,authorize=lambda *a:False,admin=lambda a:a=='diagnostics') as api:
    if str(api.storage.namespace)!=manifest['namespace']:raise RecoveryError('namespace_mismatch')
    api.diagnostics()
   validate_operational_snapshot(stage,manifest['namespace'])
   write(stage/'recovery-manifest.json',json.dumps({'format_version':1,'snapshot_sha256':digest(snap/'application-backup.json'),'identity_replaced':False},indent=2)+'\n')
   if relative is not None:sync(stage/relative)
   sync(stage)
   # Exchange the complete directory in one syscall. The displaced directory
   # remains at work/candidate with its original registry and lock inode.
   rename(stage,root,2);published=True;sync(root.parent)
   return {'restored':True,'quarantine':str(stage),'identity_replaced':False}
  finally:
   if not published:shutil.rmtree(work)
