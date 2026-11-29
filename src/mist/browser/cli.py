"""Small visible browser console; Atmosphere remains independent."""
import argparse
import json
from pathlib import Path
from mist.audit import JsonAudit
from mist.execution import Execution
from mist.tools import ToolSystem,AutonomyManager,workspace_registry
from mist.tool_contracts import ToolRequest


def main(argv=None):
    parser=argparse.ArgumentParser(description='Mist browser: dedicated visible Chromium with per-call authorization')
    parser.add_argument('--origin',action='append',required=True,help='Exact permitted http(s) origin; repeat for dependencies')
    parser.add_argument('--workspace',default='.')
    parser.add_argument('--persistent',action='store_true',help='Retain the newly created dedicated profile on HD')
    args=parser.parse_args(argv)
    def approve(permission,execution):
        print('Autorizar operação específica:',permission.name,permission.arguments_json)
        return input('Digite AUTORIZAR: ').strip()=='AUTORIZAR'
    root=Path(args.workspace).resolve()
    tools=ToolSystem(root,AutonomyManager(approve),audit=JsonAudit(root/'mist-browser-audit.jsonl'),registry=workspace_registry(browser=True))
    execution=Execution(lambda e:print(e.kind,e.text) if e.kind=='browser_event' else None)
    def invoke(name,arguments):
        result=tools.invoke(ToolRequest(name=name,arguments=arguments),execution)
        if result.status!='succeeded':print(result.model_dump_json());return None
        return result.data['result']
    try:
        opened=invoke('browser_open',{'origins':args.origin,'persistent':args.persistent})
        if opened is None:return 1
        session=opened['session'];tab=opened['tabs'][0]
        print('Janela aberta. Comandos: navigate URL; observe; screenshot; tabs; new URL; tab ID; manual; assisted; autonomous; action JSON; close-tab; quit.')
        while True:
            try:line=input('mist-browser> ').strip()
            except EOFError:break
            cmd,_,value=line.partition(' ')
            base={'session':session,'tab':tab}
            if cmd in ('quit','exit'):break
            if cmd=='navigate':result=invoke('browser_navigate',dict(base,url=value))
            elif cmd in ('observe','screenshot'):result=invoke('browser_observe',dict(base,screenshot=cmd=='screenshot'))
            elif cmd=='tabs':result=invoke('browser_tabs',{'session':session})
            elif cmd=='new':
                result=invoke('browser_new_tab',{'session':session,'url':value or 'about:blank'})
                if result:tab=result['tab']
            elif cmd=='tab':tab=value;continue
            elif cmd in ('manual','assisted','autonomous'):
                result=invoke('browser_control',{'session':session,'mode':cmd,'resume':cmd!='manual'})
            elif cmd=='action':
                try:action=json.loads(value)
                except ValueError:print('JSON inválido');continue
                result=invoke('browser_action',dict(action,**base))
            elif cmd=='close-tab':result=invoke('browser_close_tab',base)
            else:print('Comando desconhecido');continue
            if result:print(json.dumps(result,ensure_ascii=False,indent=2))
    except KeyboardInterrupt:
        execution.cancel()
    finally:tools.close()
    return 0

if __name__=='__main__':raise SystemExit(main())
