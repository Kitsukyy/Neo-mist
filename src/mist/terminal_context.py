"""Bounded public projections of research/browser receipts, without decisions."""
import json
from mist.files import terminal_text
CONTEXT_EVENTS=frozenset(('research','research_progress','research_evidence','research_adaptation','research_report','browser_event'))
def context_projection(kind,raw):
    item=json.loads(raw)
    if not isinstance(item,dict):raise ValueError('invalid event')
    if kind=='research':
        return 'Pesquisa · '+terminal_text(str(item.get('policy','')),multiline=False),{k:item.get(k) for k in ('policy','selection_reason')}
    if kind=='research_progress':
        return f"Pesquisa · {item.get('documents',0)} fontes · {item.get('calls',0)} chamadas",{k:item.get(k) for k in ('documents','calls','errors')}
    if kind=='research_evidence':
        return 'Evidência observada · '+terminal_text(str(item.get('url','')),multiline=False),{k:item.get(k) for k in ('url','document_id','excerpt_id')}
    if kind=='research_adaptation':
        return 'Pesquisa · estratégia atualizada',{'decision':item.get('decision')}
    if kind=='research_report':
        return 'Pesquisa · '+terminal_text(str(item.get('status','')),multiline=False),{k:item.get(k) for k in ('status','stop_reason','uncertainties')}
    if kind=='browser_event':
        return 'Chromium · '+terminal_text(str(item.get('operation','')),multiline=False),{k:item.get(k) for k in ('operation','session','tab','mode','paused')}
    raise ValueError('unsupported event')
