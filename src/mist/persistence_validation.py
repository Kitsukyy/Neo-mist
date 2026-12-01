"""Read-only validation of existing operational contracts for backup/import."""
import json,re
from uuid import UUID
from mist.output import strict_json
from mist.schemas import ConversationMessage,Role
from mist.sessions import MAX_SESSION_SNAPSHOT_BYTES
from mist.projects import ProjectStore

COLUMNS={
 'conversation_drafts':('session','text'),
 'conversations':('id','title','project','updated','data'),
 'conversation_turns':('seq','session','data'),
 'agent_runs':('id','session','state','metadata','checkpoint','report','updated'),
 'agent_run_events':('run','seq','kind','data'),
 'agent_operations':('run','call','fingerprint','effects','state','request','outcome'),
 'agent_messages':('id','run','text','state'),
}
def messages(data,*,turn=False):
 if not isinstance(data,list):raise ValueError('invalid conversation')
 values=[ConversationMessage.model_validate_json(json.dumps(value)) for value in data]
 if len(values)%2 or (turn and len(values)!=2) or any(m.role is not(Role.USER if i%2==0 else Role.ASSISTANT) for i,m in enumerate(values)):raise ValueError('invalid conversation roles')

def operational(tables):
 """Accept table objects exposing name/columns/rows, without executing source SQL."""
 run_ids=set();references=[];conversation_ids=set();draft_sessions=set()
 for table in tables:
  if COLUMNS.get(table.name)!=table.columns:raise ValueError('unsupported operational schema')
  for values in table.rows:
   row=dict(zip(table.columns,values,strict=True))
   if table.name=='conversations':
    conversation_ids.add(UUID(row['id']))
    if not isinstance(row['data'],str) or len(row['data'].encode())>MAX_SESSION_SNAPSHOT_BYTES:raise ValueError('conversation capacity')
    doc=strict_json(row['data'])
    if not isinstance(doc,dict) or type(doc.get('version')) is not int or doc['version']!=1:raise ValueError('conversation version')
    messages(doc.get('history',[]))
    owner=doc.get('relationship_owner')
    if owner is not None and not re.fullmatch(r'[a-f0-9]{64}',owner):raise ValueError('conversation profile')
   elif table.name=='conversation_drafts':
    draft_sessions.add(UUID(row['session']))
    if not isinstance(row['text'],str) or len(row['text'])>16000:raise ValueError('draft capacity')
   elif table.name=='conversation_turns':
    UUID(row['session'])
    if type(row['seq']) is not int or row['seq']<1:raise ValueError('turn sequence')
    messages(strict_json(row['data']),turn=True)
   elif table.name=='agent_runs':
    run=UUID(row['id']);run_ids.add(run);UUID(row['session'])
    for key in ('metadata','checkpoint','report'):
     if row[key] is not None:strict_json(row[key])
   else:
    references.append(UUID(row['run']))
    if table.name=='agent_run_events':strict_json(row['data'])
    elif table.name=='agent_operations':
     if row['effects'] not in ('none','workspace','external'):raise ValueError('operation effects')
     for key in ('request','outcome'):
      if row[key] is not None:strict_json(row[key])
 if draft_sessions-conversation_ids:raise ValueError('orphan conversation draft')
 if set(references)-run_ids:raise ValueError('orphan operational journal')

def projects(db,*,namespace):
 rows=db.execute('SELECT namespace FROM projects.meta').fetchall()
 if len(rows)!=1 or rows[0][0]!=str(namespace):raise ValueError('project namespace')
 if db.execute('PRAGMA projects.foreign_key_check').fetchone():raise ValueError('project reference')
 keys=set()
 for row in db.execute('SELECT key,data FROM projects.catalog'):
  item=ProjectStore._project_record(row);keys.add(item.key)
 positions=set()
 for row in db.execute('SELECT id,project,position,data FROM projects.tasks'):
  item=ProjectStore._task_record(row);position=(item.project,item.position)
  if item.project not in keys or position in positions:raise ValueError('project task position')
  positions.add(position)
