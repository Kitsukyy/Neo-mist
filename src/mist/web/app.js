'use strict';
const token = document.querySelector('meta[name="mist-token"]').content;
const $ = id => document.getElementById(id);
let state, busy = false, tab = 'chat', dialogSubmit, lastProject, lastInspection;
const selectedSources = new Map();
const statuses = {todo:'Pendente',doing:'Em andamento',blocked:'Bloqueada',done:'Concluída',cancelled:'Cancelada'};
const priorities = {low:'Baixa',normal:'Normal',high:'Alta'};
const memoryStatuses = {active:'Ativa',candidate:'Aguardando confirmação',archived:'Arquivada',superseded:'Substituída'};
const epistemic = {declared:'Declaração atribuída',observed:'Observação registrada',confirmed:'Confirmação com critério registrado',inferred:'Inferência',hypothesis:'Hipótese',invalidated:'Invalidada',contradicted:'Contradita',superseded:'Substituída'};
function el(tag, text, className) {
  const node = document.createElement(tag);
  if (text !== undefined) node.textContent = text;
  if (className) node.className = className;
  return node;
}
function button(text, action, className) {
  const node = el('button', text, className);
  node.type = 'button'; node.addEventListener('click', action); return node;
}
function feedback(id, text) { $(id).textContent = text || ''; $(id).hidden = !text; }
function setBusy(value) {
  busy = value;
  document.querySelectorAll('button,input,select,textarea,summary').forEach(n => {
    if (n.tagName === 'SUMMARY') n.style.pointerEvents = value ? 'none' : '';
    else n.disabled = value;
  });
  $('busy-label').textContent = value ? 'Aguarde…' : '';
  if (!value && state) {
    ['edit-project','archive-project','new-task'].forEach(id => $(id).disabled = !state.current);
    const m=state.memory_status, native=m.available&&m.backend==='nemos';
    $('memory-usage').disabled=!m.available&&!m.paused;
    ['save-memory-options','memory-automatic','new-memory'].forEach(id=>$(id).disabled=!m.available);
    ['memory-experiences','experience-days','purge-memory','show-readings'].forEach(id=>$(id).disabled=!native);
    ['show-continuity','new-decision','use-continuity'].forEach(id=>$(id).disabled=!native||!state.current);
    $('new-conclusion').disabled=!native||!selectedSources.size;
  }
}
async function request(path, data) {
  const options = {headers:{'X-Mist-Token':token}, cache:'no-store'};
  if (data) { options.method='POST'; options.headers['Content-Type']='application/json'; options.body=JSON.stringify(data); }
  const response = await fetch(path, options);
  const body = await response.json();
  if (!response.ok) { const error = new Error(body.error || 'Operação não concluída.'); error.notices=body.notices; throw error; }
  return body;
}
async function load() { state = await request('/api/state'); render(); }
async function command(op, args={}) {
  if (busy || !state) return false;
  setBusy(true); feedback('error',''); feedback('notice','');
  try {
    const reply = await request('/api/command',{op,revision:state.revision,...args});
    if(['native-inspect','native-mutate','research-preserve','research-conclusion'].includes(op))lastInspection=null;
    state = reply.state; render(); return true;
  } catch(error) {
    // Refresh is read-only. A timed-out/disconnected POST is never resubmitted.
    try { await load(); } catch { feedback('notice','Não foi possível atualizar os dados. Reinicie a interface ou atualize a página.'); }
    feedback('error',error.message || 'Conexão interrompida. Confira os dados antes de tentar novamente.');
    if (error.notices?.length) feedback('notice',error.notices.join('\n')+' A geração não foi concluída.');
    return false;
  } finally { setBusy(false); }
}
function showTab(name) {
  tab=name;
  document.querySelectorAll('[data-tab]').forEach(n => n.setAttribute('aria-pressed',String(n.dataset.tab===name)));
  ['chat','tasks','memories'].forEach(name => $(name+'-panel').hidden=name!==tab);
  if(name==='memories'&&state?.native_detail)renderInspection();
}
function render() {
  $('scope-title').textContent=state.current?.name || 'Conversa global';
  const a=state.generation_attempt;
  $('provider-label').textContent=a ? (a.stage==='not_invoked'?'Última tentativa · provedor não chamado':a.external?'Última tentativa · API externa':a.simulated?'Última geração · simulação local':'Última geração · modelo local') : state.external?'API externa configurada':state.local_language_models?'Modelo local configurado':'Simulação local configurada';
  if(lastProject!==state.project){selectedSources.clear();$('use-continuity').checked=false;lastProject=state.project;}
  $('version').textContent=state.version;
  $('mode').value=state.mode; $('style').value=state.style;
  $('message').maxLength=state.max_input_chars;
  $('chat-help').textContent=state.external
    ? 'Envio permitido usa '+state.destinations.join(', ')+'. “Somente local” bloqueia a API. Memórias locais ficam fora do envio.'
    : state.local_language_models ? 'Modelos locais configurados. A origem da última geração aparece acima. Enter envia · Shift+Enter cria uma linha.'
    : 'FakeModel é uma simulação: não interpreta perguntas. Memórias automáticas ficam locais. Enter envia · Shift+Enter cria uma linha.';
  const projectList=$('project-list'); projectList.replaceChildren();
  const global=button('Conversa global',()=>command('select',{key:null}),'project-link');
  global.setAttribute('aria-current',String(!state.project)); projectList.append(global);
  state.projects.filter(p=>p.state==='active').forEach(p=>{
    const node=button(p.name,()=>command('select',{key:p.key}),'project-link');
    node.prepend(el('span','◇','project-mark')); node.setAttribute('aria-current',String(state.project===p.key));
    projectList.append(node);
  });
  const archives=$('archive-list'); archives.replaceChildren();
  state.projects.filter(p=>p.state==='archived').forEach(p=>archives.append(button('Reabrir '+p.name,()=>command('project-state',{key:p.key,state:'active'}),'project-link')));
  $('archives').hidden=!archives.childElementCount;
  renderChat(); renderTasks(); renderMemories(); renderMemorySettings(); renderNative(); renderContinuity();
  feedback('notice',state.notices.join('\n'));
  showTab(tab); setBusy(busy);
}
function renderChat() {
  const messages=$('messages'); messages.replaceChildren();
  if (!state.history.length) {
    const welcome=el('div',undefined,'welcome'); welcome.append(el('div','m','orb'),el('h2','Por onde começamos?'),el('p','Um espaço para conversar, organizar seus projetos e continuar de onde você parou.'));
    const suggestions=el('div',undefined,'suggestions');
    suggestions.append(button('Organizar um projeto',()=>{showTab('tasks');projectEditor();}),button('Revisar minhas memórias',()=>showTab('memories')),button('Começar uma conversa',()=>{$('message').focus();}));
    welcome.append(suggestions); messages.append(welcome);
  } else {
    state.history.forEach(m=>{
      const node=el('div',undefined,'message '+m.role);
      if(m.role==='assistant')node.append(el('span','Mist','message-label'));
      node.append(el('span',m.content)); messages.append(node);
    });
    messages.scrollTop=messages.scrollHeight;
  }
}
function renderTasks() {
  const project=state.current;
  $('task-title').textContent=project?.name || 'Seu próximo projeto começa aqui';
  $('objective').textContent=project?.objective || (project ? 'Adicione um objetivo para dar direção ao projeto.' : 'Crie um projeto ou selecione um na barra lateral para organizar suas tarefas.');
  const progress=$('progress'); progress.replaceChildren(); progress.hidden=!project;
  if(project) {
    const data=state.progress; const percent=data.percent===null?'—':Math.round(data.percent)+'%';
    const detail=el('div',undefined,'progress-detail'); detail.append(el('div',(data.counts.done||0)+' de '+data.eligible+' tarefas elegíveis concluídas · progresso declarado'));
    const track=el('progress',undefined,'progress-track');track.max=100;track.value=data.percent||0;track.setAttribute('aria-label','Progresso declarado'); detail.append(track);
    progress.append(el('span',percent,'progress-number'),detail);
  }
  const list=$('tasks');list.replaceChildren();
  if(!project || !state.tasks.length) list.append(el('div',project?'Nenhuma tarefa ainda. Adicione o primeiro passo.':'Seus projetos e tarefas são guardados somente neste computador.','empty-state'));
  state.tasks.forEach(t=>{
    const card=el('article',undefined,'card');const top=el('div',undefined,'card-top');
    top.append(el('h3',t.title,'card-title'),el('span',statuses[t.state],'tag'));
    const actions=el('div',undefined,'card-actions');actions.append(button('Editar tarefa',()=>taskEditor(t)),button('Excluir tarefa',()=>confirmDialog('Excluir tarefa?',t.title,'Esta exclusão não tem lixeira. Cópias antigas do catálogo podem conter o texto.',()=>command('task-delete',{id:t.id,confirm:true}))));
    card.append(top,el('div','Prioridade '+priorities[t.priority]+(t.due_date?' · Prazo '+t.due_date:' · Sem prazo'),'card-meta'),actions);list.append(card);
  });
}
function renderMemories() {
  const query=$('memory-search').value.toLocaleLowerCase('pt-BR');const list=$('memories');list.replaceChildren();
  $('memory-count').textContent=state.memories.length+(state.memories.length===1?' memória exibida · ':' memórias exibidas · ')+(state.current?'globais e deste projeto':'escopo global')+(state.memory_more?' · Há mais memórias; use o terminal para consultá-las.':'');
  state.memories.filter(m=>m.candidate.content.toLocaleLowerCase('pt-BR').includes(query)).forEach(m=>{
    const c=m.candidate;const card=el('article',undefined,'card');const top=el('div',undefined,'card-top');
    top.append(el('p',c.content,'card-title'),el('span',memoryStatuses[m.status],'tag'));
    const privacy=c.sensitivity==='local_only'?'Somente local':state.memory_status.backend==='nemos'?'Classificação externa; envio depende de consentimento':'Envio externo permitido';
    const meta=epistemic[c.state]+' · '+(c.project||'global')+' · '+privacy+'\nFonte: '+({user:'você',model:'modelo',application:'aplicação'}[c.source.origin]||c.source.origin)+' · '+new Date(c.source.timestamp).toLocaleString('pt-BR')+' · Versão '+m.revision;
    const actions=el('div',undefined,'card-actions');actions.append(button('Corrigir',()=>memoryEditor(m)));
    if(m.status==='candidate')actions.append(button('Confirmar',()=>command('memory-accept',{id:m.id})));
    if(m.status==='active'||m.status==='candidate')actions.append(button('Arquivar memória',()=>command('memory-archive',{id:m.id})));
    if(c.sensitivity!=='local_only')actions.append(button('Restringir ao local',()=>command('memory-local',{id:m.id})));
    actions.append(button('Excluir memória',()=>confirmDialog('Excluir memória?',c.content,'Exclui também versões e derivados e limpa a conversa. Backups antigos continuam privados; a restauração respeita o registro de exclusões.',()=>command('memory-delete',{id:m.id,confirm:true}))));
    if(state.memory_status.backend==='nemos'){actions.append(button('Origens e versões',()=>command('native-inspect',{id:m.id})),button('Agendar exclusão',()=>retentionEditor(m)));}
    card.append(top,el('div',meta,'card-meta'),actions);list.append(card);
  });
  if(!list.childElementCount)list.append(el('div',!state.memory_status.available?(state.memory_status.paused?'Recuperação e captura pausadas. Reative para revisar os registros preservados.':'Controles de memória indisponíveis nesta execução.'):query?'Nenhuma memória exibida corresponde à busca.':'Nenhuma memória neste escopo. Você também pode guardar uma declaração manualmente.','empty-state'));
}
function editor(title, specs, help, submit, save='Salvar') {
  if(busy)return;
  $('dialog-title').textContent=title;const container=$('dialog-fields');container.replaceChildren();
  specs.forEach(s=>{
    const label=el('label',s.label);const control=el(s.options?'select':s.multiline?'textarea':'input');
    control.name=s.name;
    if(s.options)Object.entries(s.options).forEach(([value,text])=>{const option=el('option',text);option.value=value;control.append(option);});
    else {if(!s.multiline)control.type=s.type||'text';if(s.max)control.maxLength=s.max;if(s.multiline)control.rows=4;}
    if(s.readonly)control.readOnly=true;if(s.min!==undefined)control.min=s.min;if(s.maximum!==undefined)control.max=s.maximum;
    control.value=s.value||'';control.required=Boolean(s.required);if(s.pattern)control.pattern=s.pattern;
    label.append(control);container.append(label);
  });
  $('dialog-help').textContent=help;$('save-dialog').textContent=save;$('save-dialog').className=save==='Excluir'?'danger':'primary';dialogSubmit=submit;
  $('editor').showModal();
}
function projectEditor(project) {
  const specs=[{name:'name',label:'Nome do projeto',max:200,required:true,value:project?.name},{name:'objective',label:'Objetivo',max:2000,multiline:true,value:project?.objective}];
  editor(project?'Editar projeto':'Criar projeto',specs,'Projetos ficam locais. Selecionar um projeto limpa a conversa e muda o escopo das memórias.',data=>{const key=project?.key || (data.name.normalize('NFD').replace(/[\u0300-\u036f]/g,'').toLowerCase().replace(/[^a-z0-9]+/g,'-').replace(/^-|-$/g,'').slice(0,60)||'projeto')+'-'+crypto.randomUUID().slice(0,8);return command(project?'project-update':'project-create',{...data,key});});
}
function taskEditor(task) {
  if(!state.current)return;
  const specs=[{name:'title',label:'Título da tarefa',max:500,required:true,value:task?.title}];
  if(task)specs.push({name:'state',label:'Estado',options:statuses,value:task.state},{name:'priority',label:'Prioridade',options:priorities,value:task.priority},{name:'due_date',label:'Prazo (opcional)',type:'date',value:task.due_date});
  editor(task?'Editar tarefa':'Adicionar tarefa',specs,'Os estados são registrados por você; nenhuma tarefa é executada automaticamente.',data=>command(task?'task-update':'task-create',task?{...data,id:task.id,due_date:data.due_date||null}:data));
}
function memoryEditor(memory) {
  editor(memory?'Corrigir memória':'Guardar memória',[{name:'text',label:'Declaração',max:2000,multiline:true,required:true,value:memory?.candidate.content}],memory?'A correção fica somente local e limpa o contexto da conversa.':'Informação atribuída a você, guardada somente neste computador.',data=>command(memory?'memory-replace':'memory-create',{...data,...(memory?{id:memory.id}:{})}));
}
function confirmDialog(title, text, help, action) {
  editor(title,[],help,action,'Excluir');$('dialog-fields').append(el('p',text,'muted'));
}
$('editor-form').addEventListener('submit',async event=>{
  event.preventDefault();if(busy)return;
  const data=Object.fromEntries(new FormData(event.currentTarget));$('editor').close();
  await dialogSubmit(data);
});
['close-dialog','cancel-dialog'].forEach(id=>$(id).addEventListener('click',()=>$('editor').close()));
document.querySelectorAll('[data-tab]').forEach(n=>n.addEventListener('click',()=>showTab(n.dataset.tab)));
$('new-project').addEventListener('click',()=>projectEditor());
$('edit-project').addEventListener('click',()=>projectEditor(state.current));
$('archive-project').addEventListener('click',()=>command('project-state',{key:state.project,state:'archived'}));
$('new-task').addEventListener('click',()=>taskEditor());
$('new-memory').addEventListener('click',()=>memoryEditor());
$('new-chat').addEventListener('click',async()=>{if(await command('reset'))showTab('chat');});
$('memory-search').addEventListener('input',()=>{if(state){renderMemories();renderNative();}});
['mode','style'].forEach(id=>$(id).addEventListener('change',()=>command('preferences',{mode:$('mode').value,style:$('style').value})));
$('chat-form').addEventListener('submit',async event=>{
  event.preventDefault();const text=$('message').value;if(busy||!text.trim())return;
  if(await command('chat',{text,local:$('privacy').value==='local',continuity:$('use-continuity').checked})){$('message').value='';$('message').focus();}
});
$('message').addEventListener('keydown',event=>{if(event.key==='Enter'&&!event.shiftKey&&!event.isComposing){event.preventDefault();$('chat-form').requestSubmit();}});

function renderMemorySettings() {
  const m=state.memory_status,native=m.available&&m.backend==='nemos';
  $('memory-help').textContent=!m.available?'Recuperação e captura de memórias indisponíveis nesta execução.':m.automatic?'Declarações reconhecidas são guardadas automaticamente, somente no seu computador. Você pode revisar, corrigir ou excluir.':'Captura automática desativada. Memórias existentes continuam disponíveis; guardar uma seleção é uma ação explícita.';
  $('memory-backend').textContent=m.paused?'Recuperação e captura pausadas nesta execução.':!m.available?'Memória não configurada nesta execução.':native?'Memória integrada ao NEMOS.':'Memória legada: controles existentes preservados; recursos NEMOS exigem início explícito nesse backend.';
  $('memory-usage').checked=m.available;$('memory-automatic').checked=m.automatic;$('memory-experiences').checked=native&&m.agent_experiences;$('experience-days').value=m.agent_retention_days;
  const e=m.embeddings;
  const reasons={disabled:'desligado',configured:'configurado, ainda não carregado',ready:'disponível',optional_provider_unavailable:'componente opcional indisponível',budget_disabled:'sem orçamento de chamadas',external_disabled:'uso externo desativado',provider_closed:'provedor encerrado',rate_limited:'limite da API atingido',audit_unavailable:'auditoria indisponível',remote_error:'falha no serviço externo',credentials_unavailable:'credencial indisponível'};
  $('embedding-status').textContent=e?'Recuperação: '+({disabled:'lexical',local:'embeddings locais',nvidia:'embeddings pela API externa'}[e.mode]||e.mode)+' · '+(reasons[e.reason]||e.reason)+(e.remaining_requests!==null?' · Chamadas restantes neste provedor: '+e.remaining_requests:'')+(m.last_recall?' · Última consulta de escopo: '+m.last_recall.hits+' candidata(s)'+(m.last_recall.fallback?' · limitação observada na recuperação':''):' · Sem consulta observada nesta execução.'):'Estado de embeddings indisponível neste modo.';
  if(m.fact_context_items!==null&&m.fact_context_items!==undefined)$('embedding-status').textContent+=' Pacote de fatos da última geração: '+m.fact_context_items+' item(ns). Preferências e relações usam projeções próprias.';
  if(e&&m.embedding_limits){const l=m.embedding_limits;$('embedding-status').textContent+=' Limites configurados: '+l.max_chars+' caracteres por entrada, lote '+l.index_batch_size+', timeout '+l.timeout+' s. Orçamento de chamadas desta configuração: '+l.request_budget+'.'+(e.mode==='nvidia'?' Consulta externa: '+(m.remote_queries_opt_in?'opt-in configurado':'desativada')+'.':'');}
  $('native-memory-area').hidden=!native;
}
function scopeName(r){return (r.scope.project?(state.current?.name||'projeto'):'global')+(r.scope.domain?' · experiências do perfil':'');}
function retentionEditor(r){
  editor('Agendar exclusão',[{name:'days',label:'Excluir a partir de quantos dias?',type:'number',value:1,min:1,maximum:365,required:true}],
    'A política é aplicada antes de gerar novas respostas ou ao aplicar exclusões vencidas. Não há execução em segundo plano. Um prazo existente só pode ser antecipado. Não apaga transcrições, recibos, backups ou envios anteriores.',
    data=>command('native-mutate',{id:r.id,expected_revision:r.revision,action:'retention',days:Number(data.days)}));
}
function nativeCorrect(r){editor('Corrigir interpretação',[{name:'text',label:'Texto corrigido',max:2000,multiline:true,required:true,value:r.content}],
  'Conserva histórico e registra sua correção. Não transforma inferência em confirmação. Derivados e verificações podem perder validade.',data=>command('native-mutate',{id:r.id,expected_revision:r.revision,action:'correct',text:data.text}));}
function nativeInvalidate(r){editor('Invalidar informação',[{name:'text',label:'Motivo',max:1000,multiline:true,required:true}],
  'Mantém o histórico e retira a informação do contexto elegível. Para outra versão de documento, selecione uma nova leitura real.',data=>command('native-mutate',{id:r.id,expected_revision:r.revision,action:'invalidate',text:data.text}));}
function toggleSource(r){
  if(selectedSources.has(r.id))selectedSources.delete(r.id);
  else if(selectedSources.size<8)selectedSources.set(r.id,{id:r.id,revision:r.revision,content:r.content});
  else feedback('error','Escolha até oito fontes.');
  renderNative();setBusy(busy);
}
function renderNative(){
  const list=$('native-records');list.replaceChildren();
  const query=$('memory-search').value.toLocaleLowerCase('pt-BR');
  (state.native_memories.items||[]).filter(r=>r.content.toLocaleLowerCase('pt-BR').includes(query)).forEach(r=>{
    const card=el('article',undefined,'card'),top=el('div',undefined,'card-top'),actions=el('div',undefined,'card-actions');
    top.append(el('p',r.content,'card-title'),el('span',epistemic[r.epistemic_state]||r.epistemic_state,'tag'));
    const kind={semantic:'Informação registrada',episodic:'Episódio registrado',procedural:'Procedimento',factual:'Afirmação'}[r.kind]||r.kind;
    card.append(top,el('p',kind+' · '+scopeName(r)+' · Versão '+r.revision+' · '+(r.sensitivity==='local_only'?'Somente local':'Classificação externa')+'\nValidade contextual: '+(r.valid_until?new Date(r.valid_until).toLocaleString('pt-BR'):'sem prazo declarado')+'\nExclusão agendada: '+(r.purge_after?new Date(r.purge_after).toLocaleString('pt-BR'):'não agendada'),'card-meta'));
    actions.append(button('Origens e versões',()=>command('native-inspect',{id:r.id})));
    if(r.can_correct)actions.append(button('Corrigir interpretação',()=>nativeCorrect(r)));
    if(r.epistemic_state!=='invalidated')actions.append(button('Invalidar',()=>nativeInvalidate(r)));
    actions.append(button('Agendar exclusão',()=>retentionEditor(r)),button('Excluir',()=>confirmDialog('Excluir memória?',r.content,
      'Exclui versões e derivados no NEMOS. Limpa o contexto de geração; não apaga transcrições, recibos operacionais, backups antigos ou cópias já enviadas.',()=>command('native-mutate',{id:r.id,expected_revision:r.revision,action:'delete',confirm:true}))));
    if(r.sources.some(s=>s.reference.startsWith('mist-read:')||s.reference.startsWith('mist-research-selection:')))actions.append(button(selectedSources.has(r.id)?'Retirar das fontes':'Usar como fonte',()=>toggleSource(r)));
    card.append(actions);list.append(card);
  });
  if(!list.childElementCount)list.append(el('p','Nenhuma pesquisa ou experiência exibida neste escopo.','fine-print'));
  if(state.native_memories.more)list.append(el('p','Exibição limitada; há outros registros no backend.','fine-print'));
  $('source-selection').textContent=selectedSources.size?selectedSources.size+' fonte(s) selecionada(s). A seleção ainda não grava uma conclusão.':'';
  if(state.native_error)list.append(el('p',state.native_error,'muted'));
  const receipts=$('reading-receipts');receipts.replaceChildren();
  if(state.readings_requested&&!state.reading_receipts.items.length)receipts.append(el('p','Nenhum recibo recente neste perfil e projeto. As leituras vêm das tarefas com ferramentas do terminal.','fine-print'));
  (state.reading_receipts.items||[]).forEach(r=>{
    const card=el('article',undefined,'card');card.append(el('h3',r.path),el('p','Versão lida · linhas a partir de '+r.start_line+(r.preview_truncated?' · prévia limitada a 2000 caracteres':''),'card-meta'),el('pre',r.text,'source-data'),button('Selecionar trecho',()=>readingEditor(r)));receipts.append(card);
  });
  if(state.reading_receipts.more)receipts.append(el('p','Consulta limitada a recibos recentes; a lista não é exaustiva.','fine-print'));
  renderInspection();
}
function renderInspection(){
  const detail=state.native_detail,container=$('native-detail');container.replaceChildren();$('native-inspector').hidden=!detail;
  if(!detail){lastInspection=null;return;}
  const r=detail.record;
  container.append(el('p',r.assertion.content,'muted'),el('p',(epistemic[r.assertion.state]||r.assertion.state)+' · revisão '+r.revision+' · '+scopeName(r)+'\nO estado registrado não certifica a veracidade do texto.','card-meta'));
  container.append(el('p','Validade contextual: '+(detail.summary.valid_until?new Date(detail.summary.valid_until).toLocaleString('pt-BR'):'sem prazo declarado')+'\nExclusão agendada: '+(detail.summary.purge_after?new Date(detail.summary.purge_after).toLocaleString('pt-BR'):'não agendada')+(detail.summary.retention_due?' · prazo vencido; aplique as exclusões.':''),'card-meta'));
  const origins={user:'você',model:'modelo',application:'aplicação',document:'documento',tool:'ferramenta'};
  const reliability={unknown:'desconhecida',unassessed:'não avaliada',assessed:'avaliação registrada'};
  r.evidence.forEach(e=>container.append(el('p','Origem: '+(origins[e.source.origin]||e.source.origin)+' · '+sourceDescription(e.source.reference)+'\nObservação registrada: '+(e.observed_at?new Date(e.observed_at).toLocaleString('pt-BR'):'não informada')+'\nConfiabilidade: '+(reliability[e.source.reliability]||e.source.reliability),'card-meta')));
  const history=el('details'),versions=el('div');history.append(el('summary','Histórico de versões'));
  detail.history.forEach(h=>{
    const originNames=Array.from(new Set(h.record.evidence.map(e=>origins[e.source.origin]||e.source.origin))).join(', ')||'não informada';
    const reason=h.revision?.reason==='mist.user_research_correction'?'correção explícita da interpretação':h.revision?.reason||'registro inicial';
    versions.append(el('p','Versão '+h.record.revision+' · '+(h.revision?.source_actor_known===false?'autor da alteração não informado':reason)+' · origem: '+originNames+'\n'+h.record.assertion.content,'card-meta'));
  });
  if(detail.history_more)versions.append(el('p','Histórico parcial: limite de exibição atingido.','fine-print'));
  history.append(versions);container.append(history);
  (detail.experiences||[]).forEach(item=>{
    const outcomes={unknown:'desconhecido',observed_success:'sucesso observado no critério registrado',observed_failure:'falha observada'};
    const section=el('details');section.append(el('summary','Tentativa histórica · '+(outcomes[item.attempt.outcome]||item.attempt.outcome)),el('p','Não autoriza repetir ações nem comprova a tarefa atual. O parecer atesta somente seu critério registrado.','fine-print'));
    item.verifications.forEach(v=>section.append(el('p','Parecer registrado: '+(v.verdict?'positivo':'negativo')+' · '+v.criterion+' · '+v.verifier_id+' · '+new Date(v.at).toLocaleString('pt-BR'),'card-meta')));
    section.append(el('pre',JSON.stringify(item,null,2),'source-data'));container.append(section);
  });
  if(detail.experiences_more)container.append(el('p','Histórico de tentativas limitado à exibição recente.','fine-print'));
  detail.consents.forEach(c=>{
    const row=el('p','Destino '+c.destination+' · '+(c.allowed?'consentimento permitido':'consentimento negado')+' · revisão '+c.revision,'card-meta');
    if(c.allowed)row.append(button('Revogar para este escopo',()=>editor('Revogar consentimento?',[],'Afeta as memórias desse escopo e destino. Não desfaz envios anteriores e não apaga cópias externas.',()=>command('native-revoke',{id:r.id,destination:c.destination,expected_revision:c.revision}),'Revogar')));
    container.append(row);
  });
  const raw=el('details');raw.append(el('summary','Referências, condições e evidências completas'),el('pre',JSON.stringify(r,null,2),'source-data'));container.append(raw);
  const key=r.id+':'+r.revision;
  if(tab==='memories'&&lastInspection!==key){lastInspection=key;$('native-inspector').scrollIntoView({block:'start'});$('native-inspector').focus({preventScroll:true});}
}
function sourceDescription(reference){
  if(reference.startsWith('mist-research-selection:'))return 'interpretação selecionada explicitamente';
  if(reference.startsWith('mist-read:')){
    try{const q=new URL(reference).searchParams;return (q.get('path')||'arquivo')+' · linhas '+(q.get('lines')||'não informadas')+' · versão '+(q.get('sha256')||'').slice(0,12)+'…';}catch{return reference;}
  }
  if(reference.startsWith('mist-run:'))return 'Recibo local da execução '+reference.slice(9).split(':sha256:')[0];
  return reference;
}
function readingEditor(r){
  editor('Guardar evidência selecionada',[{name:'excerpt',label:'Selecione um trecho da versão lida (sem editar)',multiline:true,readonly:true,value:r.text},{name:'days',label:'Validade contextual (dias)',type:'number',min:1,maximum:365,value:30,required:true}],
    'Sem seleção, guarda a prévia inteira. É evidência dessa versão histórica, sem confirmar a veracidade do documento. Guardar pode invalidar um checkpoint antigo.',data=>{
      const control=$('editor-form').elements.namedItem('excerpt');let start=control.selectionStart,end=control.selectionEnd;
      if(start===end){start=0;end=r.text.length;}
      return command('research-preserve',{run_id:r.run_id,call_id:r.call_id,expected_digest:r.digest,start:Array.from(r.text.slice(0,start)).length,end:Array.from(r.text.slice(0,end)).length,retention_days:Number(data.days)});
    });
}
function conclusionEditor(){
  if(!selectedSources.size)return;
  const refs=Array.from(selectedSources.values());
  editor('Guardar conclusão',[{name:'text',label:'Conclusão',multiline:true,max:2000,required:true},{name:'origin',label:'Origem do texto',options:{model:'Modelo',user:'Você'},value:'model'},{name:'state',label:'Estado',options:{inferred:'Inferência',hypothesis:'Hipótese'},value:'inferred'},{name:'days',label:'Validade contextual (dias)',type:'number',min:1,maximum:365,value:30,required:true}],
    'Fontes selecionadas: '+refs.map(r=>r.content).join(' · ')+'. Repetição e seleção humana não confirmam a conclusão.',data=>command('research-conclusion',{text:data.text,origin:data.origin,state:data.state,retention_days:Number(data.days),references:refs.map(r=>({id:r.id,revision:r.revision}))}));
}
function renderContinuity(){
  const view=state.continuity_view,container=$('continuity-content');container.replaceChildren();$('continuity-card').hidden=!view;
  if(!view)return;
  container.append(el('p',view.project.objective,'muted'),el('p',view.next_task_proposal?'Proposta: '+view.next_task_proposal.title:'Nenhuma próxima tarefa proposta.','muted'),el('p','Progresso declarado: '+JSON.stringify(view.task_counts)+'. Nenhuma proposta executa ações ou concede permissões.'+(view.partial?' Visão parcial por limite de exibição.':''),'fine-print'));
  view.decisions.forEach(d=>container.append(el('p','Decisão · versão '+d.ref.revision+': '+d.assertion.content,'card-meta')));
  view.runs.forEach(r=>container.append(el('p','Execução '+r.id+' · '+r.state+' · '+(r.resume_candidate?'candidata a revisão para retomada':'retomada não indicada')+'. Autorização não concedida.','card-meta')));
  const raw=el('details');raw.append(el('summary','Origens e referências da continuidade'),el('pre',JSON.stringify(view,null,2),'source-data'));container.append(raw);
}
$('memory-usage').addEventListener('change',()=>command('memory-usage',{enabled:$('memory-usage').checked}));
$('save-memory-options').addEventListener('click',()=>command('memory-options',{automatic:$('memory-automatic').checked,experiences:$('memory-experiences').checked,days:Number($('experience-days').value)}));
$('purge-memory').addEventListener('click',()=>confirmDialog('Aplicar exclusões vencidas?','As políticas de retenção vencidas deste escopo serão aplicadas.','Exclui memórias e derivados; transcrições, recibos, backups e envios anteriores permanecem separados.',()=>command('native-purge',{confirm:true})));
$('show-readings').addEventListener('click',()=>command('research-readings'));
$('new-conclusion').addEventListener('click',conclusionEditor);
$('show-continuity').addEventListener('click',()=>command('continuity-view'));
$('new-decision').addEventListener('click',()=>editor('Guardar decisão do projeto',[{name:'text',label:'Decisão',multiline:true,max:2000,required:true}],'Declaração atribuída a você, somente local. Não comprova execução.',data=>command('decision-create',data)));
$('close-inspector').addEventListener('click',()=>command('native-close'));
$('use-continuity').addEventListener('change',()=>{if($('use-continuity').checked)$('privacy').value='local';});

setBusy(true);
load().catch(error=>feedback('error',error.message||'Não foi possível conectar. Confira se o terminal continua aberto.')).finally(()=>setBusy(false));
