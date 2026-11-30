/* Mist Atmosphere V2 — local experience layer. No network or AI provider. */
globalThis.MistV2={install(api){
 'use strict';
 const C=MistCore,$=selector=>document.querySelector(selector),$$=selector=>Array.from(document.querySelectorAll(selector));
 const storage=C.storageAdapter(),sessionKey='mist-atmosphere-v2-session',themeKey='mist-atmosphere-v2-themes',companionKey='mist-atmosphere-v2-companion',notesKey='mist-atmosphere-v2-notes';
 const object=value=>value&&typeof value==='object'&&!Array.isArray(value)?value:{};
 const session=object(C.readJSON(storage,sessionKey,{}));
 let drafts=Object.fromEntries(Object.entries(object(session.drafts)).filter(([,value])=>typeof value==='string'&&value.trim()).map(([key,value])=>[key,value.slice(0,3000)]));
 const replyDrafts=Object.fromEntries(Object.entries(object(session.replyDrafts)).filter(([,text])=>typeof text==='string'&&text.trim()));
 const positions=new Map(),jobs=C.pendingController(),stopped=new Set(),retryTargets=new Map(),responseTimes=new Map();
 let currentDraft=null,saveTimer=0,lastChat=null;
 const inflight=new Map(),turnContexts=new Map();
 let recoveredPending=false;
 for(const conversation of api.chats){
  for(const message of conversation.messages){
   if(message.role!=='user')continue;
   if(message.generationState==='pending'){message.generationState='interrupted';recoveredPending=true}
   if(message.generationState==='interrupted')stopped.add(conversation.id);
  }
 }
 if(recoveredPending)api.persist();
 function setLatestTurnState(context,state){
  const latest=context?.findLast(message=>message.role==='user');
  if(latest)latest.generationState=state;
 }
 const isPending=id=>jobs.has(id)||inflight.has(id);
 function stopResponse(id){
  const request=inflight.get(id);
  const stoppedNow=request?true:jobs.stop(id);
  if(!stoppedNow)return false;
  const conversation=api.chats.find(item=>item.id===id);
  setLatestTurnState(turnContexts.get(id)||conversation?.messages,'interrupted');api.persist();
  turnContexts.delete(id);
  if(request){inflight.delete(id);request.abort()}
  return true;
 }
 const chat=()=>api.chats.find(item=>item.id===api.selected);
 function engineConversationId(conversation){
  if(!conversation.engineConversationId){conversation.engineConversationId=window.crypto.randomUUID();api.persist()}
  return conversation.engineConversationId;
 }
 const element=(tag,className,text)=>{const node=document.createElement(tag);if(className)node.className=className;if(text!==undefined)node.textContent=text;return node};
 const button=(label,action,className='v2-button')=>{const node=element('button',className,label);node.type='button';node.onclick=action;return node};
 function download(name,content,type='application/json'){
  const url=URL.createObjectURL(new Blob([content],{type})),link=element('a');link.href=url;link.download=name;document.body.append(link);link.click();link.remove();setTimeout(()=>URL.revokeObjectURL(url),1000);
 }
 const banner=element('div','v2-storage-banner');banner.setAttribute('role','status');banner.hidden=true;
 banner.append(element('span','','Este navegador não conseguiu salvar as alterações.'));
  banner.append(button('Baixar cópia de segurança',()=>exportBackup()));
 $('.stage').prepend(banner);
 function storageState(ok){banner.hidden=ok;document.body.classList.toggle('v2-storage-error',!ok)}
 function save(key,value){const ok=C.writeJSON(storage,key,value);if(!ok)storageState(false);return ok}
 window.addEventListener('mist:storage',event=>storageState(event.detail.ok&&!Object.keys(C.pendingWrites()).length));
 storageState(!api.storageFailed&&api.migration.ok);
 if(!api.migration.ok)banner.firstChild.textContent='Não foi possível criar a cópia de segurança local. Baixe seus dados para preservá-los.';
 function persistDrafts(){save(sessionKey,{version:2,drafts,replyDrafts})}
 function rememberDraft(){
  clearTimeout(saveTimer);if(!currentDraft)return;
  const value=$('#message').value;if(value.trim())drafts[currentDraft]=value;else delete drafts[currentDraft];persistDrafts();
 }
 function forgetDraft(){
  clearTimeout(saveTimer);
  if(currentDraft){delete drafts[currentDraft];delete replyDrafts[currentDraft]}
  currentDraft=null;persistDrafts();
 }
 const field=$('#message'),scroll=$('#chatScroll'),view=$('.view[data-view="chat"]');
 const replyBox=$('#composerReply'),replyTextNode=$('#composerReplyText'),replySelection=$('#replySelection');
 let selectedExcerpt='',selectingReply=false;
 function hideReplySelection(){replySelection.hidden=true;selectedExcerpt=''}
 function syncReplyQuote(){
  const quote=replyDrafts[currentDraft]||'';
  replyBox.hidden=!quote;
  replyTextNode.textContent=quote;
 }
 function setReplyQuote(quote){
  if(!currentDraft)return;
  if(quote)replyDrafts[currentDraft]=quote;
  else delete replyDrafts[currentDraft];
  persistDrafts();syncReplyQuote();
  api.closeComposerMenus();
  field.focus({preventScroll:true});
 }
 function showReplySelection(){
  const selection=window.getSelection();
  if(selectingReply||api.route!=='chat'||!selection||selection.isCollapsed||selection.rangeCount!==1){hideReplySelection();return}
  const range=selection.getRangeAt(0);
  const startNode=range.startContainer;
  const start=(startNode.nodeType===Node.ELEMENT_NODE?startNode:startNode.parentElement)?.closest('.assistant-prose');
  if(!start||!start.contains(range.endContainer)||!$('#messageList').contains(start)){hideReplySelection();return}
  const text=selection.toString().trim(),bounds=range.getBoundingClientRect?.();
  const chatBounds=scroll.getBoundingClientRect();
  const visibleTop=Math.max(0,chatBounds.top+($('.mist-chat-header')?.offsetHeight||0));
  const visibleBottom=Math.min(innerHeight,chatBounds.bottom,$('#composer').getBoundingClientRect().top);
  if(!text||!bounds?.width||bounds.bottom<=visibleTop||bounds.top>=visibleBottom){hideReplySelection();return}
  selectedExcerpt=text;replySelection.hidden=false;
  const {width,height}=replySelection.getBoundingClientRect();
  const left=Math.max(6,Math.min(innerWidth-width-6,(bounds.left+bounds.right-width)/2));
  const above=bounds.top-height-8;
  const top=above>=visibleTop?above:Math.min(visibleBottom-height,bounds.bottom+8);
  replySelection.style.left=left+'px';replySelection.style.top=Math.max(visibleTop,top)+'px';
 }
 document.addEventListener('selectionchange',showReplySelection);
 document.addEventListener('pointerdown',event=>{
  if(replySelection.contains(event.target)){event.preventDefault();return}
  selectingReply=!!event.target.closest?.('#messageList .assistant-prose')&&event.pointerType!=='touch';
  hideReplySelection();
 });
 document.addEventListener('pointerup',()=>{
  if(!selectingReply)return;
  selectingReply=false;showReplySelection();
 });
 document.addEventListener('pointercancel',()=>{selectingReply=false;hideReplySelection()});
 document.addEventListener('keydown',event=>{if(event.key==='Escape')hideReplySelection()});
 scroll.addEventListener('scroll',hideReplySelection,{passive:true});
 window.addEventListener('resize',hideReplySelection);
 replySelection.onclick=()=>{
  if(!selectedExcerpt)return;
  const quote=selectedExcerpt;
  window.getSelection()?.removeAllRanges();
  hideReplySelection();
  setReplyQuote(quote);
 };
 $('#removeComposerReply').onclick=()=>setReplyQuote('');
 $('#messageList').addEventListener('mist:reply-response',event=>{
  if(!chat()?.messages.includes(event.detail))return;
  window.getSelection()?.removeAllRanges();
  hideReplySelection();
  setReplyQuote(event.detail.text);
 });
 const goalToggle=$('#goalToggle'),goalMenu=$('#goalMenu');
 const goalComplete=$('#completeGoal'),goalCancel=$('#cancelGoal');
 const activeGoal=conv=>conv?.goal?.status==='active'?conv.goal:null;
 let goalEntry=null,previousGoalPlaceholder='';
 function syncGoalPanel(){
  const conv=chat(),goal=conv?.goal,active=activeGoal(conv);
  const entering=!!conv&&goalEntry===conv;
  const prompt='O que você quer alcançar?';
  goalToggle.setAttribute('aria-pressed',String(!!active||entering));
  if(entering){
   if(field.placeholder!==prompt)previousGoalPlaceholder=field.placeholder;
   field.placeholder=prompt;
   field.setAttribute('aria-label',prompt);
  }else if(field.getAttribute('aria-label')===prompt){
   if(field.placeholder===prompt)field.placeholder=previousGoalPlaceholder;
   field.removeAttribute('aria-label');
  }
  if(goalMenu.hidden)return;
  goalComplete.hidden=goalCancel.hidden=!active;
  goalComplete.disabled=goalCancel.disabled=!!conv&&isPending(conv.id);
  $('#goalProgressObjective').textContent=goal?.objective||'';
  $('#goalProgressCriterion').hidden=!goal?.criterion;
  $('#goalProgressCriterion').textContent=goal?.criterion?'Critério: '+goal.criterion:'';
  $('#goalProgressStatus').textContent=goal?.status==='complete'?'Meta concluída.':goal?.status==='cancelled'?'Meta cancelada.'
   :active?active.steps+' '+(active.steps===1?'etapa revisada':'etapas revisadas')+' · Meta ativa':'';
 }
 field.addEventListener('keydown',event=>{
  if(event.key!=='Escape'||!goalEntry||goalEntry!==chat())return;
  event.preventDefault();
  goalEntry=null;syncGoalPanel();
 });
 goalToggle.onclick=()=>{
  if(!goalMenu.hidden){api.closeComposerMenus();return}
  const conv=chat();
  if(activeGoal(conv)){
   api.setComposerPanel(goalMenu);syncGoalPanel();
   $('#goalTitle').focus({preventScroll:true});
   return;
  }
  api.closeComposerMenus();
  goalEntry=goalEntry===conv?null:conv;
  syncGoalPanel();
  field.focus({preventScroll:true});
 };
 function finishGoal(status){
  const conv=chat(),goal=activeGoal(conv);
  if(!goal||isPending(conv.id))return;
  goal.status=status;
  api.persist();syncGoalPanel();
  $('#goalTitle').focus({preventScroll:true});
 }
 goalComplete.onclick=()=>finishGoal('complete');
 goalCancel.onclick=()=>finishGoal('cancelled');
 const projectTrigger=$('#composerProjectToggle'),projectLabel=$('#composerProjectLabel');
 const projectIcon=projectTrigger.querySelector('svg');
 const projectIconSlot=element('span','mist-tray-project-icon');
 projectIcon.before(projectIconSlot);
 projectIconSlot.append(projectIcon);
 function composerProject(){return api.projects.find(project=>project.id===chat()?.projectId)}
 function syncComposerProject(){
  const project=composerProject();
  projectLabel.textContent=project?.name||'Mover para projeto';
  projectLabel.classList.toggle('mist-tray-label',!project);
  if(project)projectTrigger.title=project.name;
  else{
   projectTrigger.removeAttribute('title');
   delete projectTrigger.dataset.tooltip;
  }
  projectTrigger.setAttribute('aria-label',project?'Projeto atual: '+project.name:'Mover para projeto');
  const iconKey=project?[project.icon,project.badge].join(':'):'folder';
  if(projectIconSlot.dataset.icon!==iconKey){
   if(project)projectIconSlot.innerHTML=api.projectIconMarkup(project.icon,project.badge);
   else projectIconSlot.replaceChildren(projectIcon);
   projectIconSlot.dataset.icon=iconKey;
  }
  projectIconSlot.style.color=project?api.projectColor(project.color):'';
 }
 // The header owns a background layer, while messages remain in a separate scroller.
 const bar=element('header','mist-chat-header');bar.hidden=true;bar.setAttribute('aria-label','Cabeçalho da conversa');
 const glass=element('div','mist-chat-header-glass');glass.setAttribute('aria-hidden','true');
 const identity=element('h2','mist-chat-heading');
 const title=button('',()=>beginRename(chat()),'mist-chat-title');title.setAttribute('aria-label','Renomear conversa');
 const titleInput=element('input','mist-chat-title mist-chat-title-input');
 titleInput.type='text';titleInput.maxLength=100;titleInput.autocomplete='off';titleInput.hidden=true;
 titleInput.setAttribute('aria-label','Nome da conversa');
 let editingTitleId=null;
 function beginRename(conv){
  if(!C.hasContent(conv))return;
  if(api.route!=='chat'||api.selected!==conv.id)api.openProjectConversation(conv);
  editingTitleId=conv.id;
  titleInput.value=conv.title;
  titleInput.removeAttribute('aria-invalid');
  title.hidden=true;
  titleInput.hidden=false;
  titleInput.focus({preventScroll:true});
  titleInput.select();
 }
 function finishRename(save,restoreFocus=false){
  if(editingTitleId===null)return;
  const id=editingTitleId,name=titleInput.value.trim();
  editingTitleId=null;
  titleInput.hidden=true;
  title.hidden=false;
  if(save&&name)api.renameConversation(id,name);
  if(restoreFocus)title.focus({preventScroll:true});
 }
 titleInput.addEventListener('input',()=>titleInput.removeAttribute('aria-invalid'));
 titleInput.addEventListener('blur',()=>finishRename(false));
 titleInput.addEventListener('keydown',event=>{
  if(event.isComposing||!['Enter','Escape'].includes(event.key))return;
  event.preventDefault();
  event.stopPropagation();
  if(event.key==='Enter'&&!titleInput.value.trim()){
   titleInput.setAttribute('aria-invalid','true');
   return;
  }
  finishRename(event.key==='Enter',true);
 });
 identity.append(title,titleInput);bar.append(glass,identity);scroll.before(bar);
 const windowGradient=element('div','mist-window-gradient');windowGradient.setAttribute('aria-hidden','true');$('#app').append(windowGradient);
 const jump=button('',()=>goToLatest(),'v2-jump-latest');
 jump.setAttribute('aria-label','Ir para a última mensagem');
 jump.innerHTML='<svg viewBox="0 0 24 24" aria-hidden="true" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><path d="M12 4v15m-6-6 6 6 6-6"/></svg>';
 jump.hidden=true;view.append(jump);
 function goToLatest(){scroll.scrollTo({top:scroll.scrollHeight,behavior:api.projectMotionEnabled()?'smooth':'auto'})}

 const messageList=$('#messageList');
 const activity=element('div','v2-response-state');activity.hidden=true;
 const activityProgress=api.createResponseProgress('Pensando',['Mensagem recebida','Preparando a resposta de demonstração']);
 const activityText=activityProgress.querySelector('.v2-response-label');
 const activityDuration=activityProgress.querySelector('.mist-response-duration');
 const activitySteps=activityProgress.querySelector('.mist-response-steps').children;
 let activityClock=0,activityConversation=null;
 const progressPhrases=api.responseProgressPhrases;
 let nextProgressVariant=0;
 const activityAction=button('Interromper',()=>{
  if(stopResponse(api.selected)){
   const timing=responseTimes.get(api.selected);if(timing)timing.endedAt=performance.now();
   stopped.add(api.selected);
   syncConversation();
  }else resume(chat());
 },'v2-text-button');
 activityText.setAttribute('role','status');
 const activityDots=element('span','v2-activity-dots');activityDots.setAttribute('aria-hidden','true');
 for(let index=0;index<3;index++)activityDots.append(element('span','v2-activity-dot'));
 activityProgress.querySelector('summary').prepend(activityDots);
 activity.append(activityProgress,activityAction);
 messageList.after(activity);
 const composerWrap=$('.composer-wrap');
 $('#message').removeAttribute('aria-describedby');
 // Render the chat scrollbar in front of the glass instead of filtering a native gutter.
 const chatRail=element('div','mist-chat-scrollbar'),chatThumb=element('span','mist-chat-scrollbar-thumb');
 chatRail.hidden=true;chatRail.tabIndex=0;chatRail.setAttribute('role','scrollbar');chatRail.setAttribute('aria-label','Rolagem da conversa');chatRail.setAttribute('aria-controls','chatScroll');chatRail.setAttribute('aria-orientation','vertical');chatRail.setAttribute('aria-valuemin','0');chatRail.append(chatThumb);view.append(chatRail);
 let railMetrics={maximum:0,travel:0,thumb:0},railPointer=null,railGrab=0;
 const windowControls=$('.mist-window-controls');
 function syncChatRail(){
  if(api.route!=='chat'||view.classList.contains('is-empty')){
   chatRail.hidden=true;
   return;
  }
  const height=scroll.clientHeight;
  const top=Math.max(scroll.offsetTop+12,windowControls.offsetHeight+4);
  const trackHeight=Math.max(0,scroll.offsetTop+height-composerWrap.offsetHeight-12-top);
  const maximum=Math.max(0,scroll.scrollHeight-height);
  const thumb=Math.min(trackHeight,Math.max(36,trackHeight*height/Math.max(1,scroll.scrollHeight)));
  const travel=trackHeight-thumb;
  railMetrics={maximum,travel,thumb};chatRail.hidden=maximum<=0||travel<=0;chatRail.style.top=top+'px';chatRail.style.height=trackHeight+'px';
  chatThumb.style.height=thumb+'px';chatThumb.style.transform='translateY('+(maximum?Math.max(0,Math.min(maximum,scroll.scrollTop))/maximum*travel:0)+'px)';chatRail.setAttribute('aria-valuemax',String(Math.round(maximum)));chatRail.setAttribute('aria-valuenow',String(Math.round(Math.max(0,Math.min(maximum,scroll.scrollTop)))));
 }
 function railScroll(top){scroll.scrollTop=Math.max(0,Math.min(railMetrics.maximum,top));updateJump()}
 function moveRail(event){const rect=chatRail.getBoundingClientRect();if(railMetrics.travel)railScroll((event.clientY-rect.top-railGrab)/railMetrics.travel*railMetrics.maximum)}
 chatRail.addEventListener('pointerdown',event=>{if(event.button!==0)return;event.preventDefault();chatRail.dataset.input='pointer';railPointer=event.pointerId;railGrab=event.target===chatThumb?event.clientY-chatThumb.getBoundingClientRect().top:railMetrics.thumb/2;chatRail.dataset.dragging='true';chatRail.setPointerCapture?.(event.pointerId);chatRail.focus({preventScroll:true});moveRail(event)});
 chatRail.addEventListener('pointermove',event=>{if(railPointer!==null&&event.pointerId===railPointer)moveRail(event)});
 function releaseRail(event){if(event.pointerId!==railPointer)return;railPointer=null;chatRail.dataset.dragging='false';if(chatRail.hasPointerCapture?.(event.pointerId))chatRail.releasePointerCapture(event.pointerId)}
 chatRail.addEventListener('pointerup',releaseRail);chatRail.addEventListener('pointercancel',releaseRail);chatRail.addEventListener('lostpointercapture',()=>{railPointer=null;chatRail.dataset.dragging='false'});
 chatRail.addEventListener('keydown',event=>{chatRail.dataset.input='keyboard';const moves={ArrowUp:-40,ArrowDown:40,PageUp:-scroll.clientHeight*.9,PageDown:scroll.clientHeight*.9};if(event.key in moves){event.preventDefault();railScroll(scroll.scrollTop+moves[event.key])}else if(['Home','End'].includes(event.key)){event.preventDefault();railScroll(event.key==='Home'?0:railMetrics.maximum)}});
 chatRail.addEventListener('wheel',event=>{if(event.ctrlKey||!event.deltaY)return;event.preventDefault();railScroll(scroll.scrollTop+event.deltaY*(event.deltaMode===1?16:event.deltaMode===2?scroll.clientHeight:1))},{passive:false});

 function updateJump(){
  const remaining=scroll.scrollHeight-scroll.clientHeight-scroll.scrollTop;
  jump.hidden=!C.hasContent(chat())||api.route!=='chat'||remaining<160;
  const gutter=Math.max(0,(scroll.offsetWidth-scroll.clientWidth)/2);
  const scrollbar=Math.max(gutter,scroll.scrollHeight>scroll.clientHeight?12:0);
  view.style.setProperty('--mist-scrollbar-safe',scrollbar+'px');
  view.style.setProperty('--mist-scrollbar-gutter',gutter+'px');
  syncChatRail();
 }
 function syncConversation(){
  const conv=chat(),pending=!!conv&&isPending(conv.id),paused=!!conv&&stopped.has(conv.id);
  if(editingTitleId!==null&&(api.route!=='chat'||conv?.id!==editingTitleId))finishRename(false);
  identity.hidden=!C.hasContent(conv);bar.hidden=identity.hidden;title.textContent=conv?.title||'';
  title.setAttribute('aria-label','Renomear '+(conv?.title||'conversa'));
  syncResponseActivity(conv,pending,paused);
  $('#send').disabled=pending||!field.value.trim();
  $('#composer').setAttribute('aria-busy',String(pending));
  $('#send').setAttribute('aria-label',pending?'Aguardando resposta':'Enviar mensagem');
  syncComposerProject();
  syncGoalPanel();
  updateJump();
 }
 function syncResponseActivity(conv,pending,paused){
  clearTimeout(activityClock);
  const visible=api.route==='chat'&&(pending||paused);
  if(!visible&&activity.contains(document.activeElement)&&api.route==='chat')field.focus({preventScroll:true});
  activity.hidden=!visible;
  if(!visible){
   activityProgress.open=false;
   activityConversation=null;
   if(messageList.nextElementSibling!==activity)messageList.after(activity);
   return;
  }
  if(activityConversation!==conv.id)activityProgress.open=false;
  activityConversation=conv.id;
  const target=retryTargets.get(conv.id);
  const targetContent=target?messageList.children[conv.messages.indexOf(target)]?.querySelector('.assistant-content'):null;
  if(targetContent){if(activity.parentElement!==targetContent)targetContent.prepend(activity)}
  else if(messageList.nextElementSibling!==activity)messageList.after(activity);
  activity.classList.toggle('is-paused',paused);
  const timing=responseTimes.get(conv.id);
  const progressLabel=timing?.goal?'Revisando a meta':timing?.planning?'Montando um plano':(progressPhrases[timing?.variant]||progressPhrases[0])[0];
  const label=pending?progressLabel:'Resposta interrompida.';
  const action=pending?'Interromper':'Continuar';
  if(activityText.textContent!==label)activityText.textContent=label;
  if(activityAction.textContent!==action)activityAction.textContent=action;
  activitySteps[0].textContent=target?'Pedido para tentar novamente recebido':'Mensagem recebida';
  activitySteps[1].textContent=paused?'Preparação interrompida':timing?.goal?'Conferindo o próximo passo da meta':timing?.planning?'Organizando as etapas do plano':window.MistDesktop?'Consultando o motor local':'Preparando a resposta de demonstração';
  function updateClock(){
   const elapsed=timing?(timing.endedAt??performance.now())-timing.startedAt:0;
   const display=Math.floor(elapsed/1000)+' s';
   if(activityDuration.textContent!==display)activityDuration.textContent=display;
   if(pending)activityClock=setTimeout(updateClock,250);
  }
  updateClock();
 }
 const originalRender=api.renderMessages;
 api.renderMessages=function(options={}){
  const conv=chat(),key=C.draftKey(conv),changed=key!==currentDraft;
  if(changed){rememberDraft();currentDraft=key;field.value=drafts[key]||'';hideReplySelection()}
  syncReplyQuote();
  originalRender(options);syncConversation();
  if(lastChat!==conv?.id){
   lastChat=conv?.id;
   if(positions.has(conv?.id))requestAnimationFrame(()=>{if(api.selected===conv.id)scroll.scrollTop=positions.get(conv.id)});
  }
 };
 field.addEventListener('input',()=>{clearTimeout(saveTimer);saveTimer=setTimeout(rememberDraft,200);syncConversation()});
 field.addEventListener('blur',rememberDraft);
 window.addEventListener('pagehide',rememberDraft);
 scroll.addEventListener('scroll',()=>{if(api.selected)positions.set(api.selected,scroll.scrollTop);updateJump()},{passive:true});
 if(window.ResizeObserver){
  const scrollObserver=new ResizeObserver(updateJump);
  scrollObserver.observe(scroll);
  scrollObserver.observe(composerWrap);
 }
 const originalNavigate=api.navigate;
 api.navigate=function(page){if(api.route==='chat'&&page!=='chat'){rememberDraft();hideReplySelection()}originalNavigate(page);if(page==='memory'){window.MistDesktop?.setActiveProject(api.selectedProjectId||chat()?.projectId||null);renderMemory()}syncConversation()};
 const originalDraft=api.startConversationDraft;
 api.startConversationDraft=function(projectId=null){rememberDraft();originalDraft(projectId);syncConversation()};
 const originalOpen=api.openProjectConversation;
 api.openProjectConversation=function(conv){rememberDraft();originalOpen(conv);window.MistDesktop?.setActiveProject(conv?.projectId||null);syncConversation()};
 const originalOpenProject=api.openProject;
 api.openProject=function(projectId){originalOpenProject(projectId);window.MistDesktop?.setActiveProject(projectId||null)};
 function replyText(messages){
  const prompts=messages.filter(message=>message.role==='user'),latest=prompts.at(-1),last=latest?.text||'';
  const goal=latest?.goalStep;
  if(goal&&Number.isInteger(goal.step)&&goal.step>0){
   const reviewPrompts=[
    'Qual é o menor passo que podemos fazer agora e conferir em seguida?',
    'O que já está pronto? Mostre o resultado ou descreva o que ainda falta para alcançar o objetivo.',
    'Qual pendência ainda impede a conclusão? Escolha um ajuste e confira o resultado de novo.'
   ];
   const step=latest.planning?'Antes de executar, divida o próximo passo em uma ação, um resultado esperado e uma forma de conferência.':reviewPrompts[(goal.step-1)%reviewPrompts.length];
   const criterion=goal.criterion?'\n\nCritério de conclusão: '+goal.criterion:'';
   return 'Meta · etapa '+goal.step+' · '+goal.objective+criterion+'\n\n'+step+'\n\nQuando o objetivo estiver atendido, abra Meta e confirme a conclusão. Até lá, a meta continua ativa.';
  }
  if(latest?.planning===true){
   const topic=last.length>140?last.slice(0,140)+'…':last;
   return 'Rascunho de plano para “'+topic+'”\n\n1. Definir o resultado esperado e como conferir se está pronto.\n2. Levantar as informações, os recursos e as decisões que ainda faltam.\n3. Ordenar as etapas pelas dependências e escolher o menor primeiro passo que possa ser verificado.\n\nQual dessas etapas você quer detalhar antes de começar?';
  }
  if(prompts.length<=1)return 'Sua ideia já tem um lugar aqui. Podemos começar por definir o que você quer alcançar, reunir as referências e escolher um primeiro passo.\n\nEsta é uma resposta de demonstração da Mist Atmosphere V2. A conversa fica salva neste navegador.';
  return 'Podemos seguir a partir de “'+last.slice(0,140)+'”. Vale separar o objetivo principal, o que você já sabe e a próxima ação que quer experimentar.\n\nNa versão conectada, a Mist poderá desenvolver essa resposta com um modelo de IA. Nesta prévia, você pode explorar a interface, guardar trechos e organizar o projeto.';
 }
 function resume(conv,target=retryTargets.get(conv?.id)){
  if(!conv||conv.archivedAt||isPending(conv.id))return;
  if(target)retryTargets.set(conv.id,target);else retryTargets.delete(conv.id);
  const previousVariant=stopped.has(conv.id)?responseTimes.get(conv.id)?.variant:null;
  const variant=target?progressPhrases.length-1:previousVariant??nextProgressVariant++%(progressPhrases.length-1);
  stopped.delete(conv.id);
  const startedAt=performance.now();
  const replaceIndex=target?conv.messages.indexOf(target):-1;
  const context=target?conv.messages.slice(0,replaceIndex):conv.messages;
  turnContexts.set(conv.id,context);
  const latest=context.findLast(message=>message.role==='user');
  setLatestTurnState(context,'pending');api.persist();
  const goal=latest?.goalStep,active=activeGoal(conv);
  responseTimes.set(conv.id,{startedAt,variant,planning:latest?.planning===true,goal:!!goal});
  const deliver=async()=>{
   if(!api.chats.includes(conv)||conv.archivedAt)return;
   try{
    const replaceIndex=target?conv.messages.indexOf(target):-1;
    if(target&&replaceIndex<0){retryTargets.delete(conv.id);responseTimes.delete(conv.id);syncConversation();return}
    const context=target?conv.messages.slice(0,replaceIndex):conv.messages;
    const quote=context.findLast(message=>message.role==='user')?.replyQuote;
    const reference=typeof quote==='string'&&quote.trim()?'Sobre o trecho “'+quote.slice(0,140)+(quote.length>140?'…':'')+'”:\n\n':'';
    let result;
    if(window.MistDesktop){
     const request=new AbortController();
     inflight.set(conv.id,request);
     try{
      const latest=context.at(-1),project=api.projects.find(item=>item.id===conv.projectId);
      const messageText=latest.replyQuote?'Trecho citado: '+latest.replyQuote+'\n\n'+latest.text:latest.text;
      result=await window.MistDesktop.generate(engineConversationId(conv),project?{id:project.id,name:project.name,description:project.description||''}:null,
       conv.title,messageText,window.MistModels.getSelected().id,request.signal);
      if(request.signal.aborted||conv.archivedAt||!api.chats.includes(conv)){turnContexts.delete(conv.id);return}
     }finally{
      if(inflight.get(conv.id)===request)inflight.delete(conv.id);
     }
    }
    const text=result?result.text:reference+replyText(context);
    const response={role:'assistant',text,sentAt:Date.now(),demonstration:!result||result.simulated===true,
     simulated:result?.simulated===true,model:result?.model,progressVariant:variant,metrics:{totalMs:performance.now()-startedAt}};
    if(target)conv.messages[replaceIndex]=response;else conv.messages.push(response);
    setLatestTurnState(context,'completed');turnContexts.delete(conv.id);
    if(!target&&goal&&active&&goal.revision===active.revision&&activeGoal(conv)===active)active.steps=goal.step;
    const openProgress=activityConversation===conv.id&&activityProgress.open;
    retryTargets.delete(conv.id);responseTimes.delete(conv.id);
    api.persist();api.renderChatList();
    if(api.selected===conv.id&&(api.route==='chat'||target)){
     api.renderMessages({animateAssistant:api.route==='chat',replaceIndex,openProgress});
    }
   }catch(error){
    if(error.name==="AbortError"){
     setLatestTurnState(context,'interrupted');turnContexts.delete(conv.id);stopped.add(conv.id);api.persist();syncConversation();return;
    }
    setLatestTurnState(context,'failed');turnContexts.delete(conv.id);api.persist();
    const timing=responseTimes.get(conv.id);
    if(timing)timing.endedAt=performance.now();
    stopped.add(conv.id);api.notify(window.MistDesktop?error.message:'A prévia não conseguiu concluir a resposta. Você pode tentar novamente.');
   }
   syncConversation();
  };
  if(window.MistDesktop)deliver();else jobs.start(conv.id,deliver,1000);
  syncConversation();
 }
 $('#messageList').addEventListener('mist:retry-response',event=>{
  const conv=chat(),target=event.detail;
  if(!conv?.messages.includes(target)||target.role!=='assistant')return;
  if(conv.archivedAt){api.notify('Restaure a conversa para tentar novamente.');return}
  if(stopped.has(conv.id)&&!retryTargets.has(conv.id)){api.notify('Retome a resposta interrompida antes de tentar novamente.');return}
  resume(conv,target);
 });
 // The legacy capture listener is replaced by a clear, local-only submit flow.
 $('#composer').addEventListener('submit',event=>{
  event.preventDefault();event.stopImmediatePropagation();
  const content=field.value.trim(),conv=chat();if(!content||!conv||isPending(conv.id))return;
  if(api.files.length||api.mode)api.notify('Arquivos e ferramentas são demonstrativos. Apenas o texto será enviado nesta prévia.');
  const planning=api.planning;
  if(goalEntry===conv){
   conv.goal={status:'active',objective:content,steps:0,revision:(conv.goal?.revision||0)+1};
   goalEntry=null;
  }
  const goal=activeGoal(conv);
  api.stopVoice();api.files=[];api.mode='';api.planning=false;api.renderComposerExtras();api.closeComposerMenus();
  const home=api.captureHomeAnimation();if(!home)api.cancelHomeAnimation();
  if(!C.hasContent(conv))conv.createdAt=Date.now();
  if(conv.archivedAt)delete conv.archivedAt;
  const message={role:'user',text:content,sentAt:Date.now()};
  if(replyDrafts[currentDraft])message.replyQuote=replyDrafts[currentDraft];
  if(planning)message.planning=true;
  if(goal)message.goalStep={objective:goal.objective,criterion:goal.criterion,revision:goal.revision,step:goal.steps+1};
  conv.messages.push(message);
  if(conv.title==='Nova conversa')conv.title=content.length>48?content.slice(0,48)+'…':content;
  forgetDraft();field.value='';api.persist();api.renderChatList();api.renderMessages({animateUser:true,delay:home?260:0});api.animateHomeToChat(home);resume(conv,null);field.focus({preventScroll:true});
 },true);
 function exportChat(conv){if(!conv)return;download('mist-'+C.normalize(conv.title).replace(/[^a-z0-9]+/g,'-').slice(0,60)+'.md',C.exportMarkdown(conv),'text/markdown;charset=utf-8')}
 function archive(conv){
  if(!conv||!C.hasContent(conv))return;
  if(conv.archivedAt){delete conv.archivedAt;api.notify('Conversa restaurada.')}else{stopResponse(conv.id);stopped.delete(conv.id);retryTargets.delete(conv.id);responseTimes.delete(conv.id);conv.archivedAt=Date.now();api.notify('Conversa arquivada. Você pode restaurá-la em Arquivados.')}
  api.persist();api.renderChatList();api.renderProjectDetailChats();syncConversation();
 }
 const oldMenu=api.chatMenuOptions;
 api.chatMenuOptions=conv=>[{label:'Renomear conversa',action:()=>beginRename(conv)},...oldMenu(conv),{label:'Exportar conversa em Markdown',action:()=>exportChat(conv)},{label:conv.archivedAt?'Restaurar conversa':'Arquivar conversa',action:()=>archive(conv)}];
 api.archiveConversation=archive;
 const oldList=api.renderChatList;api.renderChatList=function(options={}){oldList(options);syncConversation()};
 // Model catalog adapter: the UI is ready for providers; no requests or credentials here.
 (function initModelPicker(){
  const menu=$('#modelMenu'),trigger=$('#modelToggle'),label=$('#modelLabel'),selectionKey='mist-model-selection-v2';
  const automatic={id:'auto',name:'Automático',description:'A Mist escolhe conforme a tarefa.',provider:'',available:true,capabilities:[]};
  let catalog=[automatic,...C.normalizeModels([
   {id:'fast',name:'Rápido',description:'Para ideias rápidas e conversas leves.',demo:true},
   {id:'balanced',name:'Equilibrado',description:'Um equilíbrio entre agilidade e profundidade.',demo:true},
   {id:'advanced',name:'Avançado',description:'Para explorar tarefas mais complexas.',demo:true}
  ])];
  let preferred=C.readJSON(storage,selectionKey,null)?.id||({'Automático':'auto','Rápido':'fast','Equilibrado':'balanced','Avançado':'advanced'}[storage.getItem('mist-selected-model')]||'auto');
  let selected=catalog.some(model=>model.id===preferred)?preferred:'auto',active=null,status='ready',catalogIsDemo=true,errorMessage='',searchTimer=0,wheelFrame=0,wheelTarget=0;
  const rows=new Map();
  menu.classList.add('mist-model-picker');menu.replaceChildren();menu.setAttribute('aria-label','Selecionar modelo');
  trigger.setAttribute('aria-haspopup','listbox');trigger.setAttribute('aria-controls',menu.id);
  const heading=element('div','mist-model-heading');heading.append(element('span','','Modelos'));
  const mode=element('span','mist-model-mode','Prévia');heading.append(mode);
  const searchWrap=element('div','mist-model-search');
  const search=element('input');search.type='search';search.placeholder='Buscar modelos';search.autocomplete='off';search.setAttribute('aria-label','Buscar modelos');search.setAttribute('role','combobox');search.setAttribute('aria-autocomplete','list');search.setAttribute('aria-expanded','false');search.setAttribute('aria-controls','mistModelOptions');
  searchWrap.innerHTML='<svg viewBox="0 0 24 24" aria-hidden="true" fill="none" stroke="currentColor" stroke-width="1.6"><circle cx="10.5" cy="10.5" r="6.5"/><path d="m16 16 4 4"/></svg>';searchWrap.append(search);
  const viewport=element('div','mist-model-viewport'),list=element('div','mist-model-list');list.id='mistModelOptions';list.setAttribute('role','listbox');list.setAttribute('aria-label','Modelos disponíveis');viewport.append(list);
  const state=element('div','mist-model-state');state.setAttribute('role','status');state.hidden=true;
  const stateText=element('p'),retry=button('Tentar novamente',()=>window.dispatchEvent(new Event('mist:models-retry')),'mist-model-retry');retry.hidden=true;state.append(stateText,retry);
  const footer=element('div','mist-model-footer');const footnote=element('span','','Perfis de demonstração');footer.append(footnote);
  const announcement=element('span','mist-model-announcement');announcement.setAttribute('role','status');announcement.setAttribute('aria-live','polite');
  menu.append(heading,searchWrap,viewport,state,footer,announcement);
  function current(){return catalog.find(model=>model.id===selected)||automatic}
  function motion(){return api.projectMotionEnabled()}
  function stopWheel(){if(wheelFrame)cancelAnimationFrame(wheelFrame);wheelFrame=0;wheelTarget=list.scrollTop}
  function updateEdges(){viewport.dataset.top=String(list.scrollTop>2);viewport.dataset.bottom=String(list.scrollHeight-list.clientHeight-list.scrollTop>2)}
  function syncSelection(){
   const model=current();label.textContent=model.name;trigger.setAttribute('aria-label','Selecionar modelo: '+model.name);
   for(const [id,row] of rows){row.setAttribute('aria-selected',String(id===selected));row.classList.toggle('is-selected',id===selected)}
  }
  function enabled(){return Array.from(list.querySelectorAll('.mist-model-choice')).filter(row=>!row.disabled)}
  function highlight(id,reveal=true){
   active=id;
   for(const row of list.querySelectorAll('.mist-model-choice'))row.classList.toggle('is-active',row.dataset.modelId===id);
   const row=rows.get(id);
   if(!row||!row.isConnected){search.removeAttribute('aria-activedescendant');return}
   search.setAttribute('aria-activedescendant',row.id);
   if(reveal){
    const top=row.offsetTop,bottom=top+row.offsetHeight;
    let target=list.scrollTop;if(top<target+6)target=Math.max(0,top-6);else if(bottom>target+list.clientHeight-6)target=bottom-list.clientHeight+6;
    if(target!==list.scrollTop)list.scrollTo({top:Math.max(0,target),behavior:motion()?'smooth':'auto'});
   }
  }
  function rowFor(model,index){
   let row=rows.get(model.id);
   if(!row){row=button('',()=>choose(model.id),'mist-model-choice');row.id='mistModelOption-'+rows.size;row.tabIndex=-1;row.setAttribute('role','option');rows.set(model.id,row)}
   row.classList.remove('is-confirming');row.replaceChildren();row.dataset.modelId=model.id;row.dataset.model=model.name;row.disabled=!model.available;row.setAttribute('aria-disabled',String(!model.available));row.style.setProperty('--model-delay',Math.min(index*24,144)+'ms');
   const copy=element('span','mist-model-copy'),name=element('span','mist-model-name',model.name);copy.append(name);
   const description=!model.available?(model.disabledReason||'Indisponível no momento'):model.description;
   if(description)copy.append(element('span','mist-model-description',description));
   if(model.provider)copy.append(element('span','mist-model-provider',model.provider));
   const check=element('span','mist-model-check');check.setAttribute('aria-hidden','true');check.innerHTML='<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.9" stroke-linecap="round" stroke-linejoin="round"><path d="m5 12 4 4L19 6"/></svg>';
   row.append(copy,check);return row;
  }
  function render(animate=false){
   stopWheel();list.replaceChildren();state.hidden=true;retry.hidden=true;search.removeAttribute('aria-activedescendant');viewport.hidden=false;
   list.setAttribute('aria-busy',String(status==='loading'));mode.textContent=catalogIsDemo?'Prévia':'Catálogo';footnote.textContent=catalogIsDemo?'Perfis de demonstração':'A disponibilidade depende do provedor.';
   list.classList.toggle('is-arriving',animate&&motion());
   if(status==='loading'){
    for(let i=0;i<3;i++){const skeleton=element('div','mist-model-skeleton');skeleton.setAttribute('aria-hidden','true');skeleton.append(element('span'),element('span'));list.append(skeleton)}
    state.hidden=false;stateText.textContent='Carregando modelos…';active=null;updateEdges();return;
   }
   if(status==='error'){
    viewport.hidden=true;state.hidden=false;stateText.textContent=errorMessage||'Não foi possível carregar os modelos.';retry.hidden=false;active=null;updateEdges();return;
   }
   const terms=C.normalize(search.value.trim()).split(/\s+/).filter(Boolean),matches=catalog.filter(model=>{const text=C.normalize(model.name+' '+model.description+' '+model.provider);return terms.every(term=>text.includes(term))});
   for(const [index,model] of matches.entries())list.append(rowFor(model,index));
   if(!matches.length){viewport.hidden=true;state.hidden=false;stateText.textContent='Nenhum modelo encontrado.'}
   else if(!catalogIsDemo&&catalog.length===1){state.hidden=false;stateText.textContent='Nenhum modelo conectado no momento.'}
   syncSelection();const options=enabled();highlight(options.some(row=>row.dataset.modelId===active)?active:options.some(row=>row.dataset.modelId===selected)?selected:options[0]?.dataset.modelId||null,false);
   updateEdges();
  }
  function close(focus=false){
   clearTimeout(searchTimer);searchTimer=0;
   api.closeComposerMenus();
   if(focus)trigger.focus({preventScroll:true});
  }
  function open(){
   if(document.querySelector('dialog[open]'))return;
   search.value='';active=selected;render(true);
   api.setComposerPanel(menu);
   search.setAttribute('aria-expanded','true');search.focus({preventScroll:true});
   requestAnimationFrame(()=>{if(!menu.hidden)highlight(active,true)});
  }
  function choose(id,{focus=true,reason='user'}={}){
   const model=catalog.find(model=>model.id===id);if(!model||!model.available||status!=='ready')return false;
   const changed=selected!==id;selected=id;preferred=id;save(selectionKey,{id});try{storage.setItem('mist-selected-model',model.name)}catch{storageState(false)}syncSelection();
   const row=rows.get(id);row?.classList.add('is-confirming');announcement.textContent=model.name+' selecionado.';
   if(changed){window.dispatchEvent(new CustomEvent('mist:model-change',{detail:{...model,reason}}));if(motion())label.animate?.([{opacity:.2,transform:'translateY(3px)'},{opacity:1,transform:'translateY(0)'}],{duration:180,easing:'ease-out'})}
   if(!menu.hidden)close(focus);return true;
  }
  trigger.onclick=()=>{if(menu.hidden)open();else close(true)};
  trigger.addEventListener('keydown',event=>{if(['ArrowDown','ArrowUp'].includes(event.key)){event.preventDefault();open()}else if(event.key==='Escape'&&!menu.hidden){event.preventDefault();event.stopPropagation();close(true)}});
  search.addEventListener('input',()=>{clearTimeout(searchTimer);searchTimer=setTimeout(()=>{searchTimer=0;render(false)},70)});
  search.addEventListener('keydown',event=>{
   if(event.isComposing)return;
   if(event.key==='Escape'){event.preventDefault();event.stopPropagation();close(true);return}
   if(event.key==='Tab'){
    if(status==='error'&&!event.shiftKey){event.preventDefault();retry.focus()}else close(true);return;
   }
   if(event.key==='Enter'){event.preventDefault();clearTimeout(searchTimer);render(false);if(active)choose(active);return}
   if(!['ArrowDown','ArrowUp','Home','End','PageDown','PageUp'].includes(event.key))return;
   event.preventDefault();stopWheel();if(searchTimer){clearTimeout(searchTimer);searchTimer=0;render(false)}if(status!=='ready')return;
   const options=enabled();if(!options.length)return;
   const at=options.findIndex(row=>row.dataset.modelId===active),next=event.key==='Home'?0:event.key==='End'?options.length-1:event.key==='PageDown'?Math.min(options.length-1,at+5):event.key==='PageUp'?Math.max(0,at-5):(at+(event.key==='ArrowDown'?1:-1)+options.length)%options.length;
   highlight(options[next].dataset.modelId,true);
  });
  retry.addEventListener('keydown',event=>{if(event.key==='Escape'){event.preventDefault();event.stopPropagation();close(true)}else if(event.key==='Tab')close(true)});
  list.addEventListener('pointermove',event=>{const row=event.target.closest('.mist-model-choice');if(row&&!row.disabled)highlight(row.dataset.modelId,false)});
  list.addEventListener('scroll',()=>{if(!wheelFrame)wheelTarget=list.scrollTop;updateEdges()},{passive:true});
  list.addEventListener('wheel',event=>{
   if(event.ctrlKey||Math.abs(event.deltaX)>Math.abs(event.deltaY))return;
   if(event.deltaMode===0&&(Math.abs(event.deltaY)<40||!Number.isInteger(event.deltaY)))return;
   const limit=Math.max(0,list.scrollHeight-list.clientHeight);if(!limit)return;
   event.preventDefault();const delta=event.deltaY*(event.deltaMode===1?20:event.deltaMode===2?list.clientHeight:1);
   wheelTarget=Math.max(0,Math.min(limit,(wheelFrame?wheelTarget:list.scrollTop)+delta));
   if(!motion()){list.scrollTop=wheelTarget;updateEdges();return}
   if(wheelFrame)return;
   function step(){const remaining=wheelTarget-list.scrollTop;if(Math.abs(remaining)<1.5){list.scrollTop=wheelTarget;wheelFrame=0;updateEdges();return}list.scrollTop+=remaining*.26;wheelFrame=requestAnimationFrame(step);updateEdges()}
   wheelFrame=requestAnimationFrame(step);
  },{passive:false});
  list.addEventListener('pointerdown',stopWheel);list.addEventListener('touchstart',stopWheel,{passive:true});
  if(window.ResizeObserver)new ResizeObserver(updateEdges).observe(menu);
  new MutationObserver(()=>{
   if(!menu.hidden)return;
   clearTimeout(searchTimer);searchTimer=0;
   search.removeAttribute('aria-activedescendant');
   search.setAttribute('aria-expanded','false');
   stopWheel();
  }).observe(menu,{attributes:true,attributeFilter:['hidden']});
  window.MistModels=Object.freeze({
   setCatalog(models){
    const previous=selected;catalog=[automatic,...C.normalizeModels(models)];catalogIsDemo=false;status='ready';errorMessage='';rows.clear();
    selected=catalog.find(model=>model.id===preferred&&model.available)?.id||catalog.find(model=>model.id===selected&&model.available)?.id||'auto';
    if(menu.hidden)search.value='';
    syncSelection();render(!menu.hidden);if(previous!==selected)window.dispatchEvent(new CustomEvent('mist:model-change',{detail:{...current(),reason:'catalog'}}));
   },
   setLoading(loading=true){status=loading?'loading':'ready';render(false)},
   setError(message){status='error';errorMessage=typeof message==='string'?message.slice(0,240):'';render(false)},
   getSelected(){const model=current();return {...model,capabilities:[...model.capabilities],demo:catalogIsDemo||model.demo===true}},
   select(id){return choose(id,{focus:false,reason:'integration'})}
  });
  if(window.MistDesktop)window.MistModels.setCatalog(window.mistDesktopCatalog);
  syncSelection();render(false);
 })();
 window.addEventListener('mist:model-change',event=>{
  if(event.detail?.reason==='user'&&event.detail.provider==='NVIDIA NIM')
   api.notify('As próximas mensagens serão enviadas à NVIDIA NIM. Se houver falha, a Mist não trocará automaticamente para Ollama.');
 });

 // Additional panels share the composer with the tools and model picker.
 const capabilitiesMenu=$('#capabilitiesMenu'),composerProjectMenu=$('#composerProjectMenu');
 const quickActionsMenu=$('#quickActionsMenu'),quickActionsToggle=$('#quickActionsToggle');
 const capabilityDetails={
  text:['Texto','chat'],vision:['Análise de imagens','image'],image:['Imagens','image'],
  image_generation:['Geração de imagens','image'],reasoning:['Raciocínio','reason'],
  tools:['Uso de ferramentas','sliders'],tool_calling:['Uso de ferramentas','sliders'],
  audio:['Áudio','mic'],voice:['Voz','mic'],web_search:['Busca na web','research'],
  code:['Código','code'],files:['Arquivos','file'],streaming:['Resposta em tempo real','motion']
 };
 function composerSymbol(id){
  const ns='http://www.w3.org/2000/svg',svg=document.createElementNS(ns,'svg'),use=document.createElementNS(ns,'use');
  svg.setAttribute('viewBox','0 0 24 24');svg.setAttribute('aria-hidden','true');
  use.setAttribute('href','#i-'+id);svg.append(use);return svg;
 }
 function panelHeading(label){
  const heading=element('h2','mist-composer-panel-title',label);
  heading.tabIndex=-1;
  return heading;
 }
 function renderCapabilities(){
  const model=window.MistModels.getSelected();
  capabilitiesMenu.replaceChildren(panelHeading('Capacidades de '+model.name));
  const names=new Map();
  for(const value of model.capabilities){
   const label=value.trim().slice(0,72);
   if(!label)continue;
   const key=label.toLowerCase().replace(/[ -]+/g,'_');
   const [name,icon]=Object.hasOwn(capabilityDetails,key)?capabilityDetails[key]:[label,'pj-bolt'];
   names.set(name,icon);
  }
  if(!names.size){
   capabilitiesMenu.append(element('p','mist-composer-panel-note',model.demo?'As capacidades aparecem quando um modelo estiver conectado.':'O catálogo não informou capacidades para este modelo.'));
   return;
  }
  const list=element('ul','mist-composer-capabilities');
  for(const [name,icon] of names){
   const item=element('li');
   item.append(composerSymbol(icon),element('span','',name));
   list.append(item);
  }
  capabilitiesMenu.append(list);
 }
 function moveComposerConversation(project){
  const conv=chat();
  if(!conv||!api.projects.some(item=>item.id===project.id))return;
  if(!C.hasContent(conv)){
   const destination=C.draftKey({...conv,projectId:project.id});
   const edited=field.value.trim()?field.value:'',saved=drafts[destination]||'';
   if(edited&&saved&&edited!==saved){
    api.notify('Esse projeto já tem um rascunho. Abra o projeto para concluir o rascunho antes de mover este.');
    return;
   }
   if(currentDraft!==destination)delete drafts[currentDraft];
   currentDraft=destination;
   field.value=edited||saved;
   rememberDraft();
  }
  api.closeComposerMenus();
  api.assignChatToProject(conv,project.id);
  api.renderMessages();
  field.focus({preventScroll:true});
 }
 function projectPanelButton(project,action,label){
  const node=button('',action,'tool-option mist-composer-project-choice');
  const icon=element('span','mist-tray-project-icon');
  icon.innerHTML=api.projectIconMarkup(project.icon,project.badge);
  icon.style.color=api.projectColor(project.color);
  node.append(icon,element('span','',project.name));
  node.setAttribute('aria-label',label+project.name);
  return node;
 }
 function renderComposerProject(){
  const project=composerProject();
  composerProjectMenu.replaceChildren(panelHeading(project?'Projeto atual':'Mover para projeto'));
  if(project){
   composerProjectMenu.append(projectPanelButton(project,()=>api.openProject(project.id),'Abrir projeto '));
   return;
  }
  if(!api.projects.length){
   composerProjectMenu.append(element('p','mist-composer-panel-note','Você ainda não tem projetos.'));
   const createProject=button('',()=>{api.closeComposerMenus();$('#sidebarNewProject').click()},'tool-option mist-composer-project-choice');
   createProject.append(composerSymbol('plus'),element('span','','Criar projeto'));
   composerProjectMenu.append(createProject);
   return;
  }
  const choices=element('div','mist-composer-projects');
  for(const candidate of api.projects){
   choices.append(projectPanelButton(candidate,()=>moveComposerConversation(candidate),'Mover para '));
  }
  composerProjectMenu.append(choices);
 }
 function toggleComposerDetails(panel,render){
  if(!panel.hidden){api.closeComposerMenus();return}
  render();
  api.setComposerPanel(panel);
  (panel.querySelector('button')||panel.firstElementChild).focus({preventScroll:true});
 }
 function renderQuickActions(){
  const actions=[
   ['Nova conversa','new',()=>api.startConversationDraft()],
   ['Busca rápida','search',()=>$('#commandLauncher').click()]
  ];
  const conv=chat();
  if(C.hasContent(conv))actions.push(['Exportar conversa','file',()=>exportChat(conv)]);
  const list=element('div','mist-composer-projects');
  for(const [label,icon,action] of actions){
   const choice=button('',()=>{
    api.closeComposerMenus();
    quickActionsToggle.focus({preventScroll:true});
    action();
   },'tool-option mist-composer-project-choice');
   choice.append(composerSymbol(icon),element('span','',label));
   list.append(choice);
  }
  quickActionsMenu.replaceChildren(panelHeading('Ações rápidas'),list);
 }
 quickActionsToggle.onclick=()=>toggleComposerDetails(quickActionsMenu,renderQuickActions);
 $('#capabilitiesToggle').onclick=()=>toggleComposerDetails(capabilitiesMenu,renderCapabilities);
 projectTrigger.onclick=()=>toggleComposerDetails(composerProjectMenu,renderComposerProject);
 window.addEventListener('mist:model-change',()=>{if(!capabilitiesMenu.hidden)renderCapabilities()});

 // Theme controls are scoped to each theme, in addition to all retained V1 options.
 const themes=object(C.readJSON(storage,themeKey,{}));
 const themeGroup=element('section','pref-group v2-theme-controls');themeGroup.innerHTML='<h2>Luz e presença</h2><div class="pref-group-body"><div class="pref-row"><div class="pref-label"><span>Luz ambiente</span><small>Um brilho discreto, no ritmo do tema.</small></div><div class="pref-range"><input class="mist-range" id="v2AmbientLight" type="range" min="0" max="100" step="5" aria-label="Luz ambiente"><output id="v2AmbientLightValue"></output></div></div><div class="pref-row"><div class="pref-label"><span>Atmosfera tranquila</span><small>Reduz o movimento decorativo neste tema.</small></div><label class="pref-switch"><input id="v2QuietTheme" type="checkbox" role="switch" aria-label="Atmosfera tranquila"><span aria-hidden="true"></span></label></div></div>';
 $('.appearance-settings-column .appearance-footer').before(themeGroup);
 const themeStatus=element('p','v2-theme-status');themeStatus.setAttribute('role','status');themeGroup.append(themeStatus);
 const themeNames={dark:'Padrão noturno',light:'Padrão claro',starry:'Céu estrelado'};
 function applyTheme(){
  const heading=$('#intro h1');
  if(heading.dataset.copyTheme!==api.prefs.theme){
   heading.innerHTML=api.prefs.theme==='starry'?'Ao infinito<br/><em>e além.</em>':'O que vamos<br/><em>clarear hoje?</em>';
   heading.setAttribute('aria-label',api.prefs.theme==='starry'?'Ao infinito e além.':'O que vamos clarear hoje?');
   heading.dataset.copyTheme=api.prefs.theme;
  }
  const current=object(themes[api.prefs.theme]);
  const light=Number.isFinite(current.light)?Math.max(0,Math.min(100,current.light)):35;
  document.body.style.setProperty('--v2-ambient-opacity',String(light/100*.16));document.body.dataset.v2Quiet=current.quiet?'on':'off';
  $('#v2AmbientLight').value=String(light);$('#v2AmbientLight').style.setProperty('--range-fill',light+'%');$('#v2AmbientLight').setAttribute('aria-valuetext',light+'%');$('#v2AmbientLightValue').textContent=light+'%';$('#v2QuietTheme').checked=!!current.quiet;
  themeStatus.textContent=themeNames[api.prefs.theme]+' · ajustes individuais';
 }
 function saveTheme(){themes[api.prefs.theme]={light:Number($('#v2AmbientLight').value),quiet:$('#v2QuietTheme').checked};save(themeKey,themes);applyTheme()}
 $('#v2AmbientLight').oninput=saveTheme;$('#v2QuietTheme').onchange=saveTheme;
 const oldTheme=api.setTheme;api.setTheme=function(theme){oldTheme(theme);applyTheme()};
 $('#resetCurrentTheme').addEventListener('click',()=>{delete themes[api.prefs.theme];save(themeKey,themes);applyTheme()});applyTheme();
 // Companion settings use finite feedback and preserve all six approved faces.
 const companion=object(C.readJSON(storage,companionKey,{}));
 const companionGroup=element('section','pref-group v2-companion-controls');companionGroup.innerHTML='<h2>Jeito de reagir</h2><div class="pref-group-body"><div class="pref-row"><div class="pref-label"><span>Intensidade do carinho</span><small>Escolha um gesto sutil ou mais expressivo.</small></div><div class="segmented" id="v2ReactionChoices" aria-label="Intensidade da reação"><button type="button" data-reaction="gentle">Sutil</button><button type="button" data-reaction="lively">Expressiva</button></div></div><div class="pref-row"><div class="pref-label"><span>Pequenos brilhos</span><small>Partículas breves ao interagir.</small></div><label class="pref-switch"><input type="checkbox" id="v2MistParticles" role="switch" aria-label="Partículas da Mist"><span aria-hidden="true"></span></label></div></div>';
 $('[data-setting-category="mist"]').append(companionGroup);
 function applyCompanion(){
  document.body.dataset.v2Reaction=companion.reaction==='lively'?'lively':'gentle';document.body.dataset.v2Particles=companion.particles===false?'off':'on';
  $$('[data-reaction]').forEach(node=>{const active=node.dataset.reaction===document.body.dataset.v2Reaction;node.classList.toggle('on',active);node.setAttribute('aria-pressed',String(active))});$('#v2MistParticles').checked=companion.particles!==false;
 }
 $$('[data-reaction]').forEach(node=>node.onclick=()=>{companion.reaction=node.dataset.reaction;save(companionKey,companion);applyCompanion()});
 $('#v2MistParticles').onchange=()=>{companion.particles=$('#v2MistParticles').checked;save(companionKey,companion);applyCompanion()};applyCompanion();
 const oldPet=api.petMist;
 api.petMist=function(mascot,kind='pet'){
  oldPet(mascot,kind);
  if(api.chosenFace!=='auto')mascot.dataset.face=api.chosenFace;
  if(document.body.dataset.v2Reaction==='gentle'){
   mascot.getAnimations().forEach(animation=>animation.cancel());
   if(api.projectMotionEnabled()&&document.body.dataset.mascotMotion!=='off')mascot.animate?.([{transform:'scale(1)'},{transform:'scale(1.025)',offset:.45},{transform:'scale(1)'}],{duration:420,easing:'ease-out'});
  }
 };
 // Memory is a local library: bookmarked turns plus explicit, user-written notes.
 const memoryInner=$('.view[data-view="memory"] .page-inner');
 memoryInner.querySelector('h1').textContent='Memórias';
 memoryInner.querySelector('.page-lead').hidden=true;
 memoryInner.querySelector('.section-topline').hidden=true;
 memoryInner.querySelector('.tile-grid').hidden=true;memoryInner.querySelector('.note').hidden=true;
 const library=element('div','v2-memory-library');memoryInner.append(library);
 const memoryReader=element('section','mist-memory-reader');
 memoryReader.hidden=true;memoryReader.setAttribute('aria-label','Memória selecionada');
 memoryInner.closest('.view').append(memoryReader);
 let selectedMemoryKey=null;
 const explorerSelection=new Set();
 let explorerSelectionAnchor=null;
 const memoryTools=element('div','v2-memory-tools'),memorySearch=element('input');memorySearch.type='search';memorySearch.placeholder='Buscar memórias';memorySearch.setAttribute('aria-label','Buscar memórias');
 const memorySidebarSearch=element('div','mist-memory-sidebar-search');
 const sidebarSearchField=element('div','mist-memory-search-field');
 const sidebarSearchInput=element('input');
 sidebarSearchInput.type='search';sidebarSearchInput.placeholder='Buscar…';
 sidebarSearchInput.maxLength=320;
 sidebarSearchInput.setAttribute('aria-label','Buscar memórias');
 sidebarSearchField.append(sidebarSearchInput);
 const sidebarMemoryResults=element('div','mist-memory-sidebar-results');
 sidebarMemoryResults.hidden=true;sidebarMemoryResults.setAttribute('aria-label','Resultados da busca de memórias');
 const sidebarMemoryTree=element('div','mist-memory-sidebar-results mist-memory-tree');
 sidebarMemoryTree.setAttribute('aria-label','Pastas e memórias');
 const sidebarMemoryActions=element('div','mist-memory-sidebar-actions');
 sidebarMemoryActions.setAttribute('role','group');sidebarMemoryActions.setAttribute('aria-label','Ações de memórias');
 function memoryAction(label,icon,action){
  const control=button('',action,'mist-memory-sidebar-action');
  control.setAttribute('aria-label',label);control.title=label;
  control.append(composerSymbol(icon));return control;
 }
 const searchHistoryKey='mist-atmosphere-v2-memory-searches';
 const storedSearches=C.readJSON(storage,searchHistoryKey,[]);
 let searchHistory=Array.isArray(storedSearches)?storedSearches.filter(item=>typeof item==='string').slice(0,6):[];
 const searchOptions=element('div','mist-memory-search-options');
 searchOptions.id='mistMemorySearchOptions';searchOptions.hidden=true;
 const searchSettings=memoryAction('Opções de busca','sliders',()=>setMemorySearchOptions(searchOptions.hidden));
 function setMemorySearchOptions(open){
  searchOptions.hidden=!open;
  if(!open)searchSortControl.open=false;
  searchSettings.setAttribute('aria-expanded',String(open));
 }
 searchSettings.setAttribute('aria-expanded','false');
 searchSettings.setAttribute('aria-controls',searchOptions.id);
 function searchOption(label,checked){
  const wrapper=element('label');
  const input=element('input');input.type='checkbox';input.checked=checked;input.onchange=refreshSidebarSearch;
  wrapper.append(input,label);searchOptions.append(wrapper);return input;
 }
 const matchSearchCase=searchOption('Maiúsculas exatas',false);
 const showSearchContext=searchOption('Mostrar trechos',true);
 const searchSortControl=element('details','mist-memory-search-sort');
 const searchSortTrigger=element('summary');
 const searchSortLabel=element('span');
 const searchSortChoices=element('div','mist-memory-search-sort-choices');
 searchSortChoices.setAttribute('role','group');
 searchSortChoices.setAttribute('aria-label','Ordenar resultados');
 searchSortTrigger.append(composerSymbol('memory-sort'),searchSortLabel);
 searchSortControl.append(searchSortTrigger,searchSortChoices);
 searchOptions.append(searchSortControl);
 const memoryFoldersKey='mist-atmosphere-v2-memory-folders',memorySortKey='mist-atmosphere-v2-memory-sort';
 const storedMemoryFolders=C.readJSON(storage,memoryFoldersKey,[]);
 let memoryFolders=Array.isArray(storedMemoryFolders)?storedMemoryFolders.filter(item=>typeof item?.id==='string'&&typeof item.name==='string'):[];
 const memorySortNames={recent:'Mais recentes',oldest:'Mais antigas',name:'Nome (A–Z)',reverseName:'Nome (Z–A)',updated:'Editadas recentemente',oldestEdit:'Editadas há mais tempo'};
 let searchSort='name';
 function updateSearchSort(){
  searchSortLabel.textContent=memorySortNames[searchSort];
  searchSortTrigger.setAttribute('aria-label','Ordenar resultados. '+memorySortNames[searchSort]);
  for(const choice of searchSortChoices.children)choice.setAttribute('aria-pressed',String(choice.dataset.order===searchSort));
 }
 searchSortControl.addEventListener('keydown',event=>{
  if(event.key!=='Escape'||!searchSortControl.open)return;
  event.preventDefault();searchSortControl.open=false;searchSortTrigger.focus({preventScroll:true});
 });
 const savedMemorySort=C.readJSON(storage,memorySortKey,'recent');
 let memorySort=Object.hasOwn(memorySortNames,savedMemorySort)?savedMemorySort:'recent';
 const sortMenu=element('div','mist-memory-sort-menu');
 sortMenu.id='mistMemorySidebarSort';sortMenu.hidden=true;
 sortMenu.setAttribute('role','group');sortMenu.setAttribute('aria-label','Ordenar memórias');
 const sortTrigger=memoryAction('Ordenar','memory-sort',()=>setMemorySortMenu(sortMenu.hidden));
 sortTrigger.setAttribute('aria-controls',sortMenu.id);sortTrigger.setAttribute('aria-expanded','false');
 function setMemorySortMenu(open,restoreFocus=false){
  sortMenu.hidden=!open;
  sortTrigger.setAttribute('aria-expanded',String(open));
  if(open)sortMenu.querySelector('[aria-pressed="true"]').focus({preventScroll:true});
  else if(restoreFocus)sortTrigger.focus({preventScroll:true});
 }
 for(const [order,label] of Object.entries(memorySortNames)){
  const searchChoice=button(label,()=>{
   searchSort=order;updateSearchSort();
   searchSortControl.open=false;searchSortTrigger.focus({preventScroll:true});refreshSidebarSearch();
  },'mist-memory-search-sort-choice');
  searchChoice.dataset.order=order;searchSortChoices.append(searchChoice);
  const choice=button(label,()=>{
   memorySort=order;save(memorySortKey,order);
   for(const option of sortMenu.children)option.setAttribute('aria-pressed',String(option===choice));
   setMemorySortMenu(false,true);renderMemory();
  });
  choice.setAttribute('aria-pressed',String(memorySort===order));sortMenu.append(choice);
 }
 updateSearchSort();
 sidebarMemoryActions.addEventListener('keydown',event=>{
  if(event.key!=='Escape'||sortMenu.hidden)return;
  event.stopPropagation();setMemorySortMenu(false,true);
 });
 document.addEventListener('click',event=>{
  if(!sortMenu.hidden&&!sidebarMemoryActions.contains(event.target))setMemorySortMenu(false);
 });
 const folderDialog=element('dialog','v2-note-dialog');
 folderDialog.setAttribute('aria-labelledby','mistMemoryFolderTitle');
 folderDialog.innerHTML='<form><h2 id="mistMemoryFolderTitle">Nova pasta</h2><label for="mistMemoryFolderName">Nome da pasta</label><input id="mistMemoryFolderName" maxlength="80" required><div class="v2-dialog-actions"><button type="button">Cancelar</button><button type="submit" class="v2-button-primary">Criar pasta</button></div></form>';
 const folderName=folderDialog.querySelector('input');
 let folderEdit=null,folderParent=null;
 const folderSubmit=folderDialog.querySelector('button[type="submit"]');
 function openMemoryFolder(parentId=null,folder=null){
  folderEdit=folder;folderParent=parentId;folderName.value=folder?.name||'';
  folderDialog.querySelector('h2').textContent=folder?'Renomear pasta':'Nova pasta';
  folderSubmit.textContent=folder?'Salvar nome':'Criar pasta';
  folderDialog.showModal();
 }
 const newFolder=memoryAction('Nova pasta','memory-folder-add',()=>openMemoryFolder());
 folderDialog.querySelector('button[type="button"]').onclick=()=>folderDialog.close();
 folderDialog.querySelector('form').onsubmit=event=>{
  event.preventDefault();const name=folderName.value.trim();
  if(!name){folderName.focus();return}
  const folder=folderEdit?{...folderEdit,name,updatedAt:Date.now()}:{id:crypto.randomUUID(),name,createdAt:Date.now(),parentId:folderParent};
  const next=folderEdit?memoryFolders.map(item=>item.id===folder.id?folder:item):[...memoryFolders,folder];
  if(!save(memoryFoldersKey,next))return;
  memoryFolders=next;
  if(folderParent)expandedMemoryFolders.add(folderParent);
  folderDialog.close();renderMemory();
 };
 document.body.append(folderDialog);
 const expandedMemoryFolders=new Set();
 sidebarMemoryActions.append(memoryAction('Nova memória','new',()=>openMemoryDialog()),newFolder,sortTrigger,sortMenu);
 const sidebarMemoryHeader=element('div','mist-memory-sidebar-header');
 const sidebarMemoryTabs=element('div','mist-memory-sidebar-tabs');
 const searchExpansion=element('div','mist-memory-search-expansion');
 searchExpansion.append(sidebarSearchField,searchSettings);
 sidebarMemoryHeader.append(sidebarMemoryTabs,searchExpansion);
 sidebarMemoryTabs.setAttribute('role','tablist');sidebarMemoryTabs.setAttribute('aria-label','Painéis de memórias');
 const explorePanel=element('div','mist-memory-sidebar-panel');
 const searchPanel=element('div','mist-memory-sidebar-panel');
 explorePanel.append(sidebarMemoryActions,sidebarMemoryTree);
 searchPanel.append(searchOptions,sidebarMemoryResults);
 const memoryTabs=[
  {key:'explore',label:'Explorar',icon:'folder',panel:explorePanel},
  {key:'search',label:'Buscar',icon:'search',panel:searchPanel}
 ];
 function selectMemoryTab(index,moveFocus=false){
  memoryTabs.forEach(({tab,panel},position)=>{
   const selected=position===index;
   tab.setAttribute('aria-selected',String(selected));tab.tabIndex=selected?0:-1;
   panel.hidden=!selected;
  });
  const searchOpen=memoryTabs[index].key==='search';
  sidebarMemoryHeader.toggleAttribute('data-search-open',searchOpen);
  searchExpansion.toggleAttribute('inert',!searchOpen);
  if(index!==0){setMemorySortMenu(false);closeExplorerMenu()}
  if(moveFocus)memoryTabs[index].tab.focus({preventScroll:true});
 }
 memoryTabs.forEach((item,index)=>{
  const {key,label,icon,panel}=item;
  const activate=()=>{
   selectMemoryTab(index);
   if(key==='search')sidebarSearchInput.focus({preventScroll:true});
  };
  const tab=button('',activate,'mist-memory-sidebar-tab');
  item.tab=tab;tab.id='mist-memory-tab-'+key;panel.id='mist-memory-panel-'+key;
  tab.setAttribute('role','tab');tab.setAttribute('aria-controls',panel.id);
  tab.setAttribute('aria-label',label);
  panel.setAttribute('role','tabpanel');panel.setAttribute('aria-labelledby',tab.id);
  tab.append(composerSymbol(icon));sidebarMemoryTabs.append(tab);
  if(key==='explore'){
   const visibleLabel=element('span','mist-memory-tab-label',label);
   visibleLabel.setAttribute('aria-hidden','true');tab.append(visibleLabel);
  }
  tab.addEventListener('pointerenter',event=>{
   if(event.pointerType!=='mouse')return;
   tab.classList.add('is-mouse-over');
   if(key==='search')activate();
  });
  tab.addEventListener('pointerleave',()=>tab.classList.remove('is-mouse-over'));
  tab.addEventListener('keydown',event=>{
   if(!['ArrowLeft','ArrowRight','Home','End'].includes(event.key))return;
   event.preventDefault();
   selectMemoryTab(event.key==='Home'?0:event.key==='End'?memoryTabs.length-1:(index+(event.key==='ArrowRight'?1:-1)+memoryTabs.length)%memoryTabs.length,true);
  });
 });
 selectMemoryTab(0);
 let searchCloseTimer;
 memorySidebarSearch.addEventListener('pointerenter',event=>{
  if(event.pointerType==='mouse')clearTimeout(searchCloseTimer);
 });
 memorySidebarSearch.addEventListener('pointerleave',event=>{
  if(event.pointerType!=='mouse'||searchPanel.hidden||sidebarSearchInput.value.trim())return;
  searchCloseTimer=setTimeout(()=>{
   if(searchPanel.hidden||sidebarSearchInput.value.trim())return;
   setMemorySearchOptions(false);
   selectMemoryTab(0);
  },100);
 });
 memorySidebarSearch.append(sidebarMemoryHeader,explorePanel,searchPanel);
 $('[data-sidebar="memory"]').prepend(memorySidebarSearch);
 const memoryFilter=element('select','mist-memory-filter');
 memoryFilter.setAttribute('aria-label','Filtrar memórias por classificação');
 for(const [value,label] of [['all','Todas as memórias'],['confirmed','Confirmadas'],['inferred','Inferências'],['hypotheses','Hipóteses'],['saved','Trechos guardados']]){
  memoryFilter.append(new Option(label,value));
 }
 memoryFilter.onchange=()=>{api.memoryCategory=memoryFilter.value;api.syncContextSidebar();renderMemory()};
 const addMemory=button('Guardar memória',()=>openMemoryDialog());addMemory.id='v2MemoryAdd';
 memoryTools.append(memorySearch,memoryFilter,addMemory);library.append(memoryTools);
 const memoryList=element('div','v2-memory-list');library.append(memoryList);
 const noteDialog=element('dialog','v2-note-dialog');noteDialog.id='v2NoteDialog';noteDialog.setAttribute('aria-labelledby','v2NoteTitle');
 noteDialog.innerHTML='<form id="v2NoteForm"><h2 id="v2NoteTitle">Guardar memória</h2><label for="v2NoteText">O que você quer lembrar?</label><textarea id="v2NoteText" rows="5" maxlength="2000" required placeholder="Uma ideia, um fato ou uma possibilidade…"></textarea><label for="v2NoteCategory">Estado da memória</label><select id="v2NoteCategory"><option value="confirmed">Confirmado</option><option value="inferred">Inferência</option><option value="hypotheses">Hipótese</option></select><p class="v2-note-hint">A categoria é escolhida por você. A Mist não extrai memórias automaticamente.</p><div class="v2-dialog-actions"><button type="button" id="v2NoteCancel">Cancelar</button><button type="submit" class="v2-button-primary">Guardar memória</button></div></form>';
 document.body.append(noteDialog);$('#v2NoteCancel').onclick=()=>noteDialog.close();
 let memoryFolderTarget=null,memoryEdit=null;
 function openMemoryDialog(folderId=null,item=null){
  memoryFolderTarget=folderId;memoryEdit=item;
  $('#v2NoteText').value=item?.text||'';
  $('#v2NoteText').setCustomValidity('');
  $('#v2NoteCategory').value=item?.category||'confirmed';
  $('#v2NoteTitle').textContent=item?'Editar memória':'Guardar memória';
  $('#v2NoteForm [type="submit"]').textContent=item?'Salvar memória':'Guardar memória';
  noteDialog.showModal();
 }
 const rawNotes=C.readJSON(storage,notesKey,[]);let notes=Array.isArray(rawNotes)?rawNotes.filter(note=>note&&typeof note.text==='string'&&typeof note.id==='string'):[];
 const savedTurnsKey='mist-saved-turns-v1',linksKey='mist-atmosphere-v2-memory-links';
 const memoryBackupKey='mist-atmosphere-v2-memory-reset-backup';
 let undoNote=null;
 const memoryUndo=element('div','v2-memory-undo');memoryUndo.hidden=true;memoryUndo.append(element('span','','Memória removida.'),button('Desfazer',()=>{if(!undoNote)return;notes.unshift(undoNote);undoNote=null;save(notesKey,notes);memoryUndo.hidden=true;renderMemory()}));library.append(memoryUndo);
 $('#v2NoteForm').onsubmit=event=>{
  event.preventDefault();
  const field=$('#v2NoteText'),text=field.value.trim();
  if(!text){field.setCustomValidity('Escreva o que você quer lembrar.');field.reportValidity();field.focus();return}
  const record={
   ...(memoryEdit||{id:crypto.randomUUID(),createdAt:Date.now()}),
   text,category:$('#v2NoteCategory').value,folderId:memoryFolderTarget,updatedAt:Date.now()
  };
  delete record.type;
  const next=memoryEdit?notes.map(item=>item.id===record.id?record:item):[record,...notes];
  if(!save(notesKey,next))return;
  notes=next;
  for(const folder of memoryFolderTrail(memoryFolderTarget))expandedMemoryFolders.add(folder.id);
  noteDialog.close();renderMemory();
 };
 const savedTab=button('Trechos guardados',()=>{api.memoryCategory='saved';api.syncContextSidebar();renderMemory()},'category-button');savedTab.dataset.categoryRoute='memory';savedTab.dataset.category='saved';savedTab.innerHTML='<svg viewBox="0 0 24 24" aria-hidden="true"><use href="#i-pin"></use></svg><span>Trechos guardados</span>';$('[data-category-route="memory"]').parentElement.append(savedTab);
 $('#v2NoteText').addEventListener('input',()=>$('#v2NoteText').setCustomValidity(''));
 const categoryNames={confirmed:'Confirmado',inferred:'Inferência',hypotheses:'Hipótese'};
 function openMemorySource(item){
  const conv=api.chats.find(conv=>conv.id===item.conversationId);
  if(!conv){api.notify('A conversa original não está disponível neste navegador.');return}
  api.openProjectConversation(conv);
  if(Number.isInteger(item.messageIndex))requestAnimationFrame(()=>$('#messageList').children[item.messageIndex]?.scrollIntoView({block:'center',behavior:api.projectMotionEnabled()?'smooth':'auto'}));
 }
 function installMemoryGraph(){
  const graph=element('div','mist-memory-graph');
  graph.innerHTML='<div class="mist-memory-map" tabindex="0" aria-label="Grafo de memórias. Use as setas para mover e mais ou menos para aproximar."><div class="mist-memory-world"><svg aria-hidden="true"></svg><div class="mist-memory-nodes"></div></div><div class="mist-memory-map-empty" hidden></div><p class="mist-memory-map-status" role="status"></p><div class="mist-memory-zoom" role="group" aria-label="Zoom do grafo"><button type="button" aria-label="Afastar">−</button><button type="button" aria-label="Enquadrar memórias">Enquadrar</button><button type="button" aria-label="Aproximar">+</button></div></div><section class="mist-memory-inspector" aria-label="Detalhes da memória"></section>';
  const map=graph.querySelector('.mist-memory-map'),world=graph.querySelector('.mist-memory-world');
  const lines=world.querySelector('svg'),nodes=world.querySelector('.mist-memory-nodes');
  const inspector=graph.querySelector('.mist-memory-inspector'),empty=graph.querySelector('.mist-memory-map-empty');
  const mapStatus=graph.querySelector('.mist-memory-map-status');
  const legend=element('div','mist-memory-legend');
  const types={confirmed:'Confirmado',inferred:'Inferência',hypotheses:'Hipótese',saved:'Trecho guardado',source:'Conversa de origem',unclassified:'Sem classificação'};
  for(const [type,label] of Object.entries(types)){
   const item=element('span','',label);item.dataset.type=type;legend.append(item);
  }
  legend.setAttribute('aria-label','Legenda do grafo');
  map.append(legend);
  library.insertBefore(graph,memoryList);
  const mapToggle=button('Grafo',()=>setView(true)),listToggle=button('Lista',()=>setView(false));
  const views=element('div','mist-memory-view-switch');
  views.setAttribute('role','group');views.setAttribute('aria-label','Visualização de memórias');
  views.append(mapToggle,listToggle);memoryTools.insertBefore(views,memoryTools.lastElementChild);
  let graphVisible=true,selected=null,focusId=null,entries=[],visible=[],edges=[],positions=new Map();
  let camera={x:0,y:0,zoom:1},gesture=null,frame=0,fitPending=true;
  function readLinks(){
   const raw=C.readJSON(storage,linksKey,[]);
   return Array.isArray(raw)?raw.filter(link=>typeof link?.from==='string'&&typeof link.to==='string'&&link.from!==link.to):[];
  }
  let links=readLinks();
  function setView(show){
   graphVisible=show;graph.hidden=!show;memoryList.hidden=show;
   mapToggle.setAttribute('aria-pressed',String(show));listToggle.setAttribute('aria-pressed',String(!show));
   if(show&&fitPending)queueFit();
  }
  function transform(){world.style.transform='translate('+camera.x+'px,'+camera.y+'px) scale('+camera.zoom+')'}
  function fit(){
   if(!map.clientWidth||!map.clientHeight||!visible.length)return;
   let left=Infinity,right=-Infinity,top=Infinity,bottom=-Infinity;
   for(const item of visible){
    const {x,y}=positions.get(item.graphId);
    left=Math.min(left,x);right=Math.max(right,x);top=Math.min(top,y);bottom=Math.max(bottom,y);
   }
   const inset=visible.length<=8?158:72;
   const zoom=Math.max(.08,Math.min(1.12,(map.clientWidth-inset)/Math.max(1,right-left),(map.clientHeight-118)/Math.max(1,bottom-top)));
   camera={zoom,x:(map.clientWidth-(right+left)*zoom)/2,y:(map.clientHeight-(top+bottom)*zoom)/2};
   fitPending=false;transform();
  }
  function queueFit(){cancelAnimationFrame(frame);frame=requestAnimationFrame(fit)}
  function zoomBy(factor,x=map.clientWidth/2,y=map.clientHeight/2){
   const zoom=Math.max(.08,Math.min(3,camera.zoom*factor)),ratio=zoom/camera.zoom;
   camera={zoom,x:x-(x-camera.x)*ratio,y:y-(y-camera.y)*ratio};transform();
  }
  const [zoomOut,fitButton,zoomIn]=map.querySelectorAll('.mist-memory-zoom button');
  zoomOut.onclick=()=>zoomBy(1/1.23);zoomIn.onclick=()=>zoomBy(1.23);fitButton.onclick=fit;
  map.addEventListener('wheel',event=>{
   if(graph.hidden||!visible.length)return;
   event.preventDefault();const bounds=map.getBoundingClientRect();
   zoomBy(Math.exp(-Math.max(-100,Math.min(100,event.deltaY))*.003),event.clientX-bounds.left,event.clientY-bounds.top);
  },{passive:false});
  map.addEventListener('pointerdown',event=>{
   if(event.button!==0||event.target.closest('button')||!visible.length)return;
   gesture={id:event.pointerId,x:event.clientX-camera.x,y:event.clientY-camera.y};
   map.setPointerCapture?.(event.pointerId);
  });
  map.addEventListener('pointermove',event=>{
   if(gesture?.id!==event.pointerId)return;
   camera.x=event.clientX-gesture.x;camera.y=event.clientY-gesture.y;transform();
  });
  map.addEventListener('lostpointercapture',()=>gesture=null);
  map.addEventListener('keydown',event=>{
   if(event.target!==map)return;
   const movement={ArrowLeft:[32,0],ArrowRight:[-32,0],ArrowUp:[0,32],ArrowDown:[0,-32]}[event.key];
   if(movement){camera.x+=movement[0];camera.y+=movement[1];transform()}
   else if(event.key==='+'||event.key==='=')zoomBy(1.23);
   else if(event.key==='-')zoomBy(1/1.23);
   else if(event.key==='Home')fit();
   else return;
   event.preventDefault();
  });
  if(window.ResizeObserver)new ResizeObserver(()=>{if(!graph.hidden&&map.clientWidth)queueFit()}).observe(map);
  function labelFor(item){
   const label=(item.text||item.answer||'Trecho guardado').replace(/\s+/g,' ').trim();
   return label.length>66?label.slice(0,65)+'…':label;
  }
  function select(id,focus=false){
   selected=id;renderInspector();paintSelection();
   if(focus)nodes.querySelector('[aria-pressed="true"]')?.focus({preventScroll:true});
   if(id&&matchMedia('(max-width:850px)').matches){
    inspector.scrollIntoView?.({block:'nearest',behavior:api.projectMotionEnabled()?'smooth':'auto'});
   }
  }
  function paintSelection(){
   const neighbors=new Set();
   for(const edge of edges){
    const linked=edge.from===selected||edge.to===selected;
    edge.node.classList.toggle('is-linked',linked);
    if(linked){neighbors.add(edge.from);neighbors.add(edge.to)}
   }
   for(const node of nodes.children){
    const current=node.dataset.nodeId===selected;
    node.setAttribute('aria-pressed',String(current));
    node.classList.toggle('is-neighbor',neighbors.has(node.dataset.nodeId));
   }
  }
  function renderInspector(){
   inspector.replaceChildren();
   const node=visible.find(item=>item.graphId===selected);
   graph.toggleAttribute('data-inspecting',!!node);
   inspector.hidden=!node;
   if(!node)return;
   const close=button('×',()=>{select(null);map.focus({preventScroll:true})},'mist-memory-inspector-close');
   close.setAttribute('aria-label','Fechar detalhes da memória');
   inspector.append(close);
   inspector.append(element('span','mist-memory-kind',types[node.category]||'Memória'),element('h2','',labelFor(node)));
   if(node.category==='source'){
    inspector.append(button('Abrir conversa',()=>openMemorySource(node)));
   }else{
    const date=node.createdAt?new Date(node.createdAt).toLocaleDateString('pt-BR'):'Data não registrada';
    inspector.append(element('p','mist-memory-muted',(node.type==='saved'?'Guardado da conversa':'Registrado por você')+' · '+date));
    if(node.type==='saved'){
     const conversation=api.chats.find(conv=>conv.id===node.conversationId);
     const project=api.projects.find(item=>item.id===conversation?.projectId);
     if(project)inspector.append(element('p','mist-memory-muted','Projeto · '+project.name));
     if(conversation)inspector.append(button('Abrir origem ↗',()=>openMemorySource(node)));
     else inspector.append(element('p','mist-memory-muted','Conversa de origem indisponível.'));
    }
    const remaining=[node.text===labelFor(node)?'':node.text,node.answer].filter(Boolean);
    if(remaining.length)inspector.append(element('p','mist-memory-content',remaining.join('\n\n')));
   }
   const related=edges.filter(edge=>edge.from===selected||edge.to===selected);
   if(related.length){
    inspector.append(element('h3','','Vínculos'));
    for(const edge of related){
     const other=visible.find(item=>item.graphId===(edge.from===selected?edge.to:edge.from));
     if(!other)continue;
     const row=element('div','mist-memory-link-row');
     row.append(button((edge.provenance?'Origem · ':'')+labelFor(other),()=>select(other.graphId,true),'v2-text-button'));
     if(!edge.provenance){
      const remove=button('×',()=>{links=links.filter(link=>link.from!==edge.from||link.to!==edge.to);save(linksKey,links);renderMemory()});
      remove.setAttribute('aria-label','Desvincular '+labelFor(other));row.append(remove);
     }
     inspector.append(row);
    }
   }
   if(focusId||related.length){
    inspector.append(button(focusId?'Ver grafo completo':'Focar nos vínculos',()=>{
     focusId=focusId?null:node.graphId;
     fitPending=true;
     renderMemory();
    }));
   }
   if(node.category==='source')return;
   const candidates=entries.filter(item=>item.graphId!==selected&&!links.some(link=>(link.from===selected&&link.to===item.graphId)||(link.to===selected&&link.from===item.graphId)));
   if(!candidates.length)return;
   const linkSelect=element('select');linkSelect.setAttribute('aria-label','Escolher memória para vincular');
   linkSelect.append(new Option('Escolher memória…',''));
   for(const item of candidates)linkSelect.append(new Option(labelFor(item),item.graphId));
   const add=button('Vincular',()=>{
    if(!linkSelect.value)return;
    links.push({from:selected,to:linkSelect.value});save(linksKey,links);renderMemory();
   });
   add.disabled=true;linkSelect.onchange=()=>{add.disabled=!linkSelect.value};
   const linkForm=element('div','mist-memory-link-form');linkForm.append(linkSelect,add);inspector.append(linkForm);
  }
  function layout(items,relations){
   const byId=new Map(items.map(item=>[item.graphId,item]));
   const adjacency=new Map(items.map(item=>[item.graphId,new Set()]));
   for(const {from,to} of relations){
    if(!adjacency.has(from)||!adjacency.has(to))continue;
    adjacency.get(from).add(to);adjacency.get(to).add(from);
   }
   const ordered=[...byId.keys()].sort((a,b)=>adjacency.get(b).size-adjacency.get(a).size||a.localeCompare(b));
   const visited=new Set(),components=[];
   for(const root of ordered){
    if(visited.has(root))continue;
    const group=[root];visited.add(root);
    for(let index=0;index<group.length;index++){
     for(const neighbor of adjacency.get(group[index])){
      if(visited.has(neighbor))continue;
      visited.add(neighbor);group.push(neighbor);
     }
    }
    components.push(group);
   }
   components.sort((a,b)=>b.length-a.length);
   positions=new Map();
   const spacing=items.length<=8?136:54,goldenAngle=2.39996323;
   const occupied=[];
   let extent=0;
   components.forEach((group,componentIndex)=>{
    const radius=group.length<=1?spacing*.43:Math.sqrt(group.length-1)*spacing*.58+spacing*.38;
    let center={x:extent+radius,y:0};
    for(let attempt=componentIndex*2;attempt<componentIndex*2+300;attempt++){
     const angle=attempt*goldenAngle,orbit=spacing*.48*Math.sqrt(attempt);
     const x=Math.cos(angle)*orbit*1.32,y=Math.sin(angle)*orbit*.82;
     if(occupied.some(other=>Math.hypot(x-other.x,y-other.y)<radius+other.radius))continue;
     center={x,y};break;
    }
    occupied.push({...center,radius});
    extent=Math.max(extent,Math.abs(center.x)+radius,Math.abs(center.y)+radius);
    group.forEach((id,index)=>{
     const angle=(index-1)*goldenAngle+componentIndex*.71-.7;
     const orbit=index===0?0:Math.sqrt(index)*spacing*.58;
     positions.set(id,{
      x:center.x+Math.cos(angle)*orbit,y:center.y+Math.sin(angle)*orbit,
      degree:adjacency.get(id).size,labelAbove:index>0&&Math.sin(angle)<.35
     });
    });
   });
   const origin=extent+32,width=origin*2;
   for(const position of positions.values()){position.x+=origin;position.y+=origin}
   world.style.width=width+'px';world.style.height=width+'px';
   lines.setAttribute('viewBox','0 0 '+width+' '+width);
  }
  let lastGraphKey='',lastVisibleKey='';
  function render(allItems,matches){
   const identity=item=>item.type+':'+item.id;
   entries=allItems.map(item=>({...item,category:Object.hasOwn(types,item.category)&&item.category!=='source'?item.category:'unclassified',graphId:identity(item)}));
   const matched=new Set(matches.map(identity)),sources=new Map(),shown=entries.filter(item=>matched.has(item.graphId));
   for(const item of entries.filter(item=>item.type==='saved'&&item.conversationId)){
    const conv=api.chats.find(conv=>conv.id===item.conversationId);
    if(conv)sources.set(conv.id,{graphId:'source:'+conv.id,category:'source',text:conv.title,conversationId:conv.id});
   }
   const visibleSources=new Set(shown.map(item=>item.conversationId));
   visible=[...shown,...[...sources.values()].filter(item=>visibleSources.has(item.conversationId))];
   const sourceEdges=entries.filter(item=>sources.has(item.conversationId)).map(item=>({from:item.graphId,to:'source:'+item.conversationId,provenance:true}));
   const allEdges=[...links,...sourceEdges];
   if(focusId&&!visible.some(item=>item.graphId===focusId))focusId=null;
   if(focusId){
    const neighborhood=new Set([focusId]);
    for(const edge of allEdges){
     if(edge.from===focusId)neighborhood.add(edge.to);
     if(edge.to===focusId)neighborhood.add(edge.from);
    }
    visible=visible.filter(item=>neighborhood.has(item.graphId));
   }
   const key=JSON.stringify([entries.map(item=>item.graphId),allEdges]);
   if(key!==lastGraphKey){layout([...entries,...sources.values()],allEdges);lastGraphKey=key;fitPending=true}
   const visibleKey=JSON.stringify(visible.map(item=>item.graphId));
   if(visibleKey!==lastVisibleKey){lastVisibleKey=visibleKey;fitPending=true}
   const ids=new Set(visible.map(item=>item.graphId));
   if(!ids.has(selected))selected=ids.has(focusId)?focusId:null;
   nodes.replaceChildren();lines.replaceChildren();
   edges=[];
   for(const link of allEdges){
    if(!ids.has(link.from)||!ids.has(link.to))continue;
    const from=positions.get(link.from),to=positions.get(link.to);
    const line=document.createElementNS('http://www.w3.org/2000/svg','line');
    for(const [key,value] of Object.entries({x1:from.x,y1:from.y,x2:to.x,y2:to.y}))line.setAttribute(key,value);
    line.classList.toggle('is-source',!!link.provenance);lines.append(line);edges.push({...link,node:line});
   }
   for(const item of visible){
    const {x,y,degree,labelAbove}=positions.get(item.graphId),node=button('',()=>select(item.graphId),'mist-memory-node');
    node.dataset.nodeId=item.graphId;node.dataset.type=item.category;
    node.setAttribute('aria-label',(types[item.category]||'Memória')+' · '+labelFor(item));
    node.style.left=x+'px';node.style.top=y+'px';
    node.style.setProperty('--memory-dot',12+Math.min(9,Math.sqrt(degree)*3)+'px');
    node.toggleAttribute('data-label-above',labelAbove);
    node.append(element('span','',labelFor(item)));nodes.append(node);
   }
   empty.hidden=!!visible.length;
   empty.replaceChildren();
   if(!visible.length){
    const state=element('div','mist-memory-empty-copy');
    if(!entries.length)state.append(element('div','mist-memory-empty-mark'));
    state.append(element('h2','',entries.length?'Nenhum resultado':'Sua primeira memória'));
    state.append(element('p','mist-memory-muted',entries.length?'A busca e a classificação escolhidas não encontraram memórias.':'Registre algo que vale lembrar ou guarde um trecho de uma conversa.'));
    state.append(entries.length?button('Limpar filtros',()=>{
     memorySearch.value='';api.memoryCategory='all';api.syncContextSidebar();renderMemory();
    }):button('Guardar memória',()=>openMemoryDialog()));
    empty.append(state);
   }
   const memoryCount=visible.filter(item=>item.category!=='source').length;
   mapStatus.hidden=!visible.length;
   mapStatus.textContent=(focusId?'Foco · ':'')+memoryCount+' '+(memoryCount===1?'memória':'memórias')+' · '+edges.length+' '+(edges.length===1?'vínculo':'vínculos');
   map.toggleAttribute('data-sparse',visible.length<=8);
   legend.hidden=!visible.length;
   for(const item of legend.children)item.hidden=!visible.some(node=>node.category===item.dataset.type);
   map.querySelector('.mist-memory-zoom').hidden=!visible.length;
   renderInspector();paintSelection();
   if(graphVisible&&fitPending)queueFit();
  }
  setView(true);
  return {render,refreshLinks(){links=readLinks();selected=focusId=null;fitPending=true}};
 }
 const memoryGraph=installMemoryGraph();
 const clearMemory=button('Limpar exemplos',resetLocalMemories,'v2-text-button');
 clearMemory.id='mistClearMemoryExamples';clearMemory.hidden=true;memoryTools.append(clearMemory);
 const restoreMemory=button('Restaurar memórias da limpeza',restoreLocalMemories);
 restoreMemory.id='mistRestoreMemoryExamples';restoreMemory.hidden=!C.readJSON(storage,memoryBackupKey,null);
 function currentMemory(){
  const links=C.readJSON(storage,linksKey,[]);
  return {notes,saved:object(C.readJSON(storage,savedTurnsKey,{})),links:Array.isArray(links)?links.filter(link=>typeof link?.from==='string'&&typeof link.to==='string'):[]};
 }
 function mergeMemory(first,second){
  const unique=(items,key)=>Array.from(new Map(items.map(item=>[key(item),item])).values());
  return {
   notes:unique([...first.notes,...second.notes],item=>item.id),
   saved:{...first.saved,...second.saved},
   links:unique([...first.links,...second.links],item=>JSON.stringify([item.from,item.to].sort()))
  };
 }
 function writeMemory(next){
  const current=currentMemory();
  const changes=[[notesKey,next.notes,current.notes],[savedTurnsKey,next.saved,current.saved],[linksKey,next.links,current.links]];
  for(const [key,value] of changes){
   if(save(key,value))continue;
   for(const [restoreKey,,oldValue] of changes)save(restoreKey,oldValue);
   api.notify('A limpeza não foi aplicada. Confira o armazenamento do navegador.');
   return false;
  }
  notes=next.notes;undoNote=null;memoryUndo.hidden=true;
  memoryGraph.refreshLinks();
  window.dispatchEvent(new Event('mist:saved-turns-reload'));
  renderMemory();
  return true;
 }
 function resetLocalMemories(){
  const current=currentMemory(),previous=C.readJSON(storage,memoryBackupKey,null);
  if(!save(memoryBackupKey,previous?mergeMemory(previous,current):current))return;
  restoreMemory.hidden=false;
  if(writeMemory({notes:[],saved:{},links:[]}))api.notify('Exemplos removidos. Uma cópia pode ser restaurada em Configurações.');
 }
 function restoreLocalMemories(){
  const previous=C.readJSON(storage,memoryBackupKey,null);
  if(!previous||!writeMemory(mergeMemory(previous,currentMemory())))return;
  if(save(memoryBackupKey,null))restoreMemory.hidden=true;
  api.notify('Memórias restauradas.');
 }
 function matchesMemory(item,query){return C.normalize(item.text+' '+(item.answer||'')).includes(query)}
 function memoryFolderTrail(id){
  const trail=[],seen=new Set();
  let folder=memoryFoldersById.get(id);
  while(folder&&!seen.has(folder.id)){
   seen.add(folder.id);trail.unshift(folder);
   folder=memoryFoldersById.get(folder.parentId);
  }
  return trail;
 }
 function memoryFolderPath(id){return memoryFolderTrail(id).map(folder=>folder.name).join(' / ')}
 function memoryTitle(item){return (item.name||item.text||item.answer||'Trecho guardado').replace(/\s+/g,' ').trim()}
 function sortSidebarMemory(a,b,order=memorySort){
  const name=memoryTitle(a).localeCompare(memoryTitle(b),'pt-BR');
  if(order==='name'||order==='reverseName')return order==='name'?name:-name;
  const edited=order==='updated'||order==='oldestEdit';
  const time=item=>(edited?item.updatedAt:null)||item.createdAt||0;
  const delta=time(b)-time(a);
  return (order==='oldest'||order==='oldestEdit'?-delta:delta)||name;
 }
 function moveDestinationAllowed(item,isFolder,destination){
  const current=(isFolder?item.parentId:item.folderId)||null;
  if(current===destination)return false;
  return !isFolder||!memoryFolderTrail(destination).some(folder=>folder.id===item.id);
 }
 function moveExplorerItem(item,isFolder,destination){
  return moveExplorerItems([item],isFolder,destination);
 }
 function moveExplorerItems(items,isFolder,destination){
  if(destination&&!memoryFolders.some(folder=>folder.id===destination))return false;
  const movable=items.filter(item=>moveDestinationAllowed(item,isFolder,destination));
  if(!movable.length)return false;
  const updatedAt=Date.now();
  const move=record=>({...record,[isFolder?'parentId':'folderId']:destination,updatedAt});
  if(isFolder){
   const id=movable[0].id;
   if(!memoryFolders.some(folder=>folder.id===id))return false;
   const next=memoryFolders.map(folder=>folder.id===id?move(folder):folder);
   if(!save(memoryFoldersKey,next))return false;
   memoryFolders=next;
  }else{
   const noteIds=new Set(movable.filter(item=>item.type==='note').map(item=>item.id));
   const savedItems=movable.filter(item=>item.type==='saved');
   const saved=object(C.readJSON(storage,savedTurnsKey,{}));
   if(notes.filter(note=>noteIds.has(note.id)).length!==noteIds.size||
    savedItems.some(item=>!Object.hasOwn(saved,item.id)))return false;
   const changes=[];
   const nextNotes=notes.map(note=>noteIds.has(note.id)?move(note):note);
   if(noteIds.size)changes.push([notesKey,nextNotes,notes]);
   if(savedItems.length){
    const nextSaved={...saved};
    for(const item of savedItems)nextSaved[item.id]=move(saved[item.id]);
    changes.push([savedTurnsKey,nextSaved,saved]);
   }
   for(const [index,[key,value]] of changes.entries()){
    if(save(key,value))continue;
    for(const [restoreKey,,previous] of changes.slice(0,index+1).reverse())save(restoreKey,previous);
    return false;
   }
   notes=nextNotes;
   if(savedItems.length)window.dispatchEvent(new Event('mist:saved-turns-reload'));
  }
  for(const folder of memoryFolderTrail(destination))expandedMemoryFolders.add(folder.id);
  renderMemory();
  api.notify(isFolder?'Pasta movida.':movable.length===1?'Memória movida.':movable.length+' memórias movidas.');
  return true;
 }
 const explorerDialog=element('dialog','v2-note-dialog');
 explorerDialog.innerHTML='<form><h2 id="mistMemoryExplorerTitle"></h2><div class="mist-memory-explorer-body"></div><div class="v2-dialog-actions"><button type="button">Cancelar</button><button type="submit" class="v2-button-primary"></button></div></form>';
 explorerDialog.setAttribute('aria-labelledby','mistMemoryExplorerTitle');
 explorerDialog.querySelector('[type="button"]').onclick=()=>explorerDialog.close();
 document.body.append(explorerDialog);
 function openExplorerDialog(label,action,content,submit){
  explorerDialog.querySelector('h2').textContent=label;
  explorerDialog.querySelector('.mist-memory-explorer-body').replaceChildren(content);
  explorerDialog.querySelector('[type="submit"]').textContent=action;
  explorerDialog.querySelector('form').onsubmit=event=>{
   event.preventDefault();if(submit())explorerDialog.close();
  };
  explorerDialog.showModal();
 }
 function pickExplorerDestination(item,isFolder){
  const field=element('select');
  field.setAttribute('aria-label','Pasta de destino');
  if(moveDestinationAllowed(item,isFolder,null))field.append(new Option('Raiz de Memórias',''));
  const paths=memoryFolders.filter(folder=>moveDestinationAllowed(item,isFolder,folder.id))
   .map(folder=>[memoryFolderPath(folder.id),folder.id]).sort(([a],[b])=>a.localeCompare(b,'pt-BR'));
  for(const [path,id] of paths)field.append(new Option(path,id));
  if(!field.options.length){api.notify('Crie outra pasta para mover este item.');return}
  openExplorerDialog('Mover '+(isFolder?'pasta':'memória'),'Mover',field,()=>moveExplorerItem(item,isFolder,field.value||null));
 }
 function removeExplorerItem(item,isFolder){
  if(isFolder&&(memoryFolders.some(folder=>folder.parentId===item.id)||memoryEntries.some(entry=>entry.folderId===item.id))){
   api.notify('Mova o conteúdo da pasta antes de excluí-la.');return;
  }
  openExplorerDialog(isFolder?'Excluir pasta?':'Excluir memória?','Excluir',element('p','',memoryTitle(item)),()=>{
   const next=(isFolder?memoryFolders:notes).filter(record=>record.id!==item.id);
   if(!save(isFolder?memoryFoldersKey:notesKey,next))return false;
   if(isFolder){memoryFolders=next;expandedMemoryFolders.delete(item.id)}else notes=next;
   renderMemory();api.notify(isFolder?'Pasta excluída.':'Memória excluída.');
   return true;
  });
 }
 const explorerMenu=element('div','mist-memory-sort-menu mist-memory-context-menu');
 explorerMenu.id='mistMemoryExplorerMenu';explorerMenu.hidden=true;
 explorerMenu.setAttribute('role','group');explorerMenu.setAttribute('aria-label','Ações do item');
 document.body.append(explorerMenu);
 let explorerMenuTrigger=null,draggedMemory=null,activeMemoryDrop=null;
 const memoryRootDrop=element('div','mist-memory-root-drop','Soltar na raiz');
 memoryRootDrop.hidden=true;
 sidebarMemoryActions.append(memoryRootDrop);
 wireMemoryDrop(memoryRootDrop,null);
 function closeExplorerMenu(restoreFocus=false){
  explorerMenu.hidden=true;
  explorerMenuTrigger?.setAttribute('aria-expanded','false');
  if(restoreFocus)explorerMenuTrigger?.focus({preventScroll:true});
  explorerMenuTrigger=null;
 }
 function openExplorerMenu(trigger,item,isFolder,point){
  closeExplorerMenu();
  const actions=isFolder?[
   ['Guardar memória aqui',()=>openMemoryDialog(item.id)],
   ['Nova subpasta',()=>openMemoryFolder(item.id)],
   ['Pesquisar nesta pasta',()=>openMemorySearch('pasta:'+JSON.stringify(memoryFolderPath(item.id)))],
   ['Renomear pasta',()=>openMemoryFolder(item.parentId,item)]
  ]:item.type==='saved'?[]:[['Editar memória',()=>openMemoryDialog(item.folderId,item)]];
  actions.push(['Mover para…',()=>pickExplorerDestination(item,isFolder)]);
  if(isFolder||item.type!=='saved')actions.push(['Excluir',()=>removeExplorerItem(item,isFolder)]);
  explorerMenu.replaceChildren(...actions.map(([label,action])=>button(label,()=>{closeExplorerMenu(true);action()})));
  explorerMenuTrigger=trigger;trigger.setAttribute('aria-expanded','true');explorerMenu.hidden=false;
  const anchor=trigger.getBoundingClientRect(),rect=explorerMenu.getBoundingClientRect();
  explorerMenu.style.left=Math.max(8,Math.min(point?.clientX??(anchor.right-rect.width),innerWidth-rect.width-8))+'px';
  explorerMenu.style.top=Math.max(8,Math.min(point?.clientY??anchor.bottom,innerHeight-rect.height-8))+'px';
  explorerMenu.firstElementChild.focus({preventScroll:true});
 }
 document.addEventListener('pointerdown',event=>{
  if(!explorerMenu.hidden&&!explorerMenu.contains(event.target)&&!explorerMenuTrigger?.contains(event.target))closeExplorerMenu();
 });
 document.addEventListener('keydown',event=>{
  if(event.key==='Escape'&&!explorerMenu.hidden){event.preventDefault();closeExplorerMenu(true)}
 });
 window.addEventListener('resize',()=>closeExplorerMenu());
 sidebarMemoryTree.addEventListener('scroll',()=>closeExplorerMenu());
 function wireExplorerRow(row,item,isFolder,handle=row){
  const trigger=memoryAction(isFolder?'Ações da pasta':'Ações da memória','more',()=>{
   if(explorerMenuTrigger===trigger)closeExplorerMenu(true);else openExplorerMenu(trigger,item,isFolder);
  });
  trigger.classList.add('mist-memory-row-menu');
  trigger.setAttribute('aria-controls',explorerMenu.id);trigger.setAttribute('aria-expanded','false');
  row.append(trigger);
  trigger.addEventListener('click',event=>event.preventDefault());
  row.addEventListener('contextmenu',event=>{event.preventDefault();openExplorerMenu(trigger,item,isFolder,event)});
  handle.draggable=true;
  handle.addEventListener('dragstart',event=>{
   if(trigger.contains(event.target)){event.preventDefault();return}
   closeExplorerMenu();
   const grouped=!isFolder&&explorerSelection.has(memoryEntryKey(item));
   const items=grouped?memoryEntries.filter(entry=>explorerSelection.has(memoryEntryKey(entry))):[item];
   const rows=grouped?[...sidebarMemoryTree.querySelectorAll('[data-memory-entry]')].filter(entry=>explorerSelection.has(entry.dataset.memoryEntry)):[row];
   draggedMemory={items,isFolder,rows};
   for(const entry of rows)entry.setAttribute('data-memory-dragging','');
   memoryRootDrop.hidden=!items.some(entry=>moveDestinationAllowed(entry,isFolder,null));
   event.dataTransfer.effectAllowed='move';
   event.dataTransfer.setData('application/x-mist-memory',item.id);
  });
  handle.addEventListener('dragend',finishMemoryDrag);
  if(isFolder)wireMemoryDrop(row,item.id);
 }
 function markMemoryDrop(target=null){
  if(activeMemoryDrop===target)return;
  activeMemoryDrop?.removeAttribute('data-drop-target');
  activeMemoryDrop=target;
  target?.setAttribute('data-drop-target','');
 }
 function finishMemoryDrag(){
  markMemoryDrop();
  for(const row of draggedMemory?.rows||[])row.removeAttribute('data-memory-dragging');
  draggedMemory=null;
  memoryRootDrop.hidden=true;
 }
 function wireMemoryDrop(target,destination){
  const accepts=()=>draggedMemory?.items.some(item=>moveDestinationAllowed(item,draggedMemory.isFolder,destination));
  target.addEventListener('dragover',event=>{
   if(!accepts())return;
   event.preventDefault();event.stopPropagation();
   event.dataTransfer.dropEffect='move';markMemoryDrop(target);
  });
  target.addEventListener('dragleave',event=>{
   if(activeMemoryDrop===target&&!target.contains(event.relatedTarget))markMemoryDrop();
  });
  target.addEventListener('drop',event=>{
   if(!accepts())return;
   event.preventDefault();event.stopPropagation();
   const {items,isFolder}=draggedMemory;finishMemoryDrag();
   moveExplorerItems(items,isFolder,destination);
  });
 }
 const memoryEntryKey=item=>item.type+':'+item.id;
 function updateExplorerSelection(){
  for(const row of sidebarMemoryTree.querySelectorAll('[data-memory-entry]')){
   row.querySelector('.mist-memory-tree-entry-title').setAttribute('aria-pressed',String(explorerSelection.has(row.dataset.memoryEntry)));
  }
 }
 function chooseExplorerEntry(item,event){
  const key=memoryEntryKey(item);
  if(event.shiftKey){
   const visible=[...sidebarMemoryTree.querySelectorAll('[data-memory-entry]')]
    .filter(row=>!row.closest('details:not([open])')).map(row=>row.dataset.memoryEntry);
   const start=visible.indexOf(explorerSelectionAnchor),end=visible.indexOf(key);
   if(!event.altKey)explorerSelection.clear();
   if(start>=0&&end>=0){
    for(const id of visible.slice(Math.min(start,end),Math.max(start,end)+1))explorerSelection.add(id);
   }else{
    explorerSelection.add(key);explorerSelectionAnchor=key;
   }
  }else{
   if(!event.altKey)explorerSelection.clear();
   if(explorerSelection.has(key))explorerSelection.delete(key);else explorerSelection.add(key);
   explorerSelectionAnchor=key;
  }
  updateExplorerSelection();
  if(event.altKey||event.shiftKey)return;
  selectMemoryEntry(item);
  if($('#scrim').classList.contains('show'))$('#scrim').click();
 }
 sidebarMemoryTree.addEventListener('keydown',event=>{
  if(event.key!=='Escape'||!explorerSelection.size||!explorerMenu.hidden)return;
  event.preventDefault();explorerSelection.clear();explorerSelectionAnchor=null;updateExplorerSelection();
 });
 function selectMemoryEntry(item){
  selectedMemoryKey=memoryEntryKey(item);
  for(const row of sidebarMemoryTree.querySelectorAll('[data-memory-entry]')){
   row.querySelector('.mist-memory-tree-entry-title').setAttribute('aria-current',String(row.dataset.memoryEntry===selectedMemoryKey));
  }
  renderMemoryReader(item);
  memoryReader.scrollTop=0;
 }
 function renderMemoryReader(item){
  memoryReader.hidden=!item;
  memoryReader.replaceChildren();
  if(!item)return;
  const content=element('article','mist-memory-reader-content');
  const header=element('header');
  const folder=memoryFolderPath(item.folderId);
  const category=item.type==='saved'?'Trecho guardado':categoryNames[item.category]||'Memória';
  header.append(element('span','',folder?folder+' · '+category:category));
  header.append(item.type==='saved'
   ?button('Abrir conversa',()=>openMemorySource(item),'v2-button')
   :button('Editar',()=>openMemoryDialog(item.folderId,item),'v2-button'));
  content.append(header);
  if(item.type==='saved'&&item.text)content.append(element('h1','',item.text));
  const text=item.type==='saved'?item.answer:item.text;
  if(text)content.append(element('p','',text));
  memoryReader.append(content);
 }
 function sidebarMemoryEntry(item){
  const row=element('div','mist-memory-tree-entry');
  row.dataset.memoryEntry=memoryEntryKey(item);
  const title=button('',event=>chooseExplorerEntry(item,event),'mist-memory-tree-entry-title');
  title.setAttribute('aria-current',String(row.dataset.memoryEntry===selectedMemoryKey));
  title.setAttribute('aria-pressed',String(explorerSelection.has(row.dataset.memoryEntry)));
  title.append(element('span','mist-memory-row-name',memoryTitle(item)));row.append(title);
  wireExplorerRow(row,item,false,title);
  return row;
 }
 function sidebarMemoryResult(item,{context}={}){
  const row=element('details','mist-memory-sidebar-result');
  const title=memoryTitle(item);
  const summary=element('summary');
  summary.append(element('span','mist-memory-row-name',title.length<=75?title:title.slice(0,74)+'…'));
  if(context)summary.append(element('span','mist-memory-search-context',context));
  row.append(summary,element('p','',[item.text,item.answer].filter(Boolean).join('\n\n')));
  if(item.type==='saved')row.append(button('Abrir conversa',()=>openMemorySource(item),'v2-text-button'));
  row.append(button('Mostrar em Explorar',()=>revealMemoryInExplorer(item),'v2-text-button'));
  return row;
 }
 function revealMemoryInExplorer(item){
  selectMemoryTab(0);
  for(const folder of memoryFolderTrail(item.folderId))expandedMemoryFolders.add(folder.id);
  renderSidebarMemoryTree(memoryEntries);
  const row=[...sidebarMemoryTree.querySelectorAll('[data-memory-entry]')].find(node=>node.dataset.memoryEntry===memoryEntryKey(item));
  if(!row)return;
  selectMemoryEntry(item);
  row.querySelector('.mist-memory-tree-entry-title').focus({preventScroll:true});
  row.scrollIntoView?.({block:'nearest'});
 }
 function renderSidebarMemoryTree(entries){
  closeExplorerMenu();
  if(draggedMemory)finishMemoryDrag();
  const folderIds=new Set(memoryFolders.map(folder=>folder.id));
  const foldersByParent=new Map(),entriesByFolder=new Map();
  const index=(map,id,item)=>{
   if(!map.has(id))map.set(id,[]);
   map.get(id).push(item);
  };
  for(const folder of memoryFolders){
   const ancestors=memoryFolderTrail(folder.parentId);
   const parent=ancestors.some(ancestor=>ancestor.id===folder.id)?null:ancestors.at(-1)?.id||null;
   index(foldersByParent,parent,folder);
  }
  for(const item of entries)index(entriesByFolder,folderIds.has(item.folderId)?item.folderId:null,item);
  function renderChildren(container,parent){
   for(const folder of (foldersByParent.get(parent)||[]).sort((a,b)=>sortSidebarMemory(a,b))){
    const group=element('details','mist-memory-sidebar-folder');
    group.dataset.memoryFolder=folder.id;group.open=expandedMemoryFolders.has(folder.id);
    const heading=element('summary');
    const indicator=composerSymbol('chevron');
    indicator.classList.add('mist-memory-tree-chevron');
    heading.append(indicator,element('span','mist-memory-row-name',folder.name));
    wireExplorerRow(heading,folder,true);
    const branch=element('div','mist-memory-tree-branch');
    renderChildren(branch,folder.id);
    group.append(heading);
    if(branch.childElementCount)group.append(branch);
    container.append(group);
    group.addEventListener('toggle',()=>{
     if(!group.isConnected)return;
     if(group.open)expandedMemoryFolders.add(folder.id);
     else expandedMemoryFolders.delete(folder.id);
    });
   }
   for(const item of (entriesByFolder.get(parent)||[]).sort((a,b)=>sortSidebarMemory(a,b))){
    container.append(sidebarMemoryEntry(item));
   }
  }
  sidebarMemoryTree.replaceChildren();renderChildren(sidebarMemoryTree,null);
 }
 let memoryEntries=[],memorySearchRecords=[],memoryFoldersById=new Map();
 function rememberMemorySearch(query){
  if(!query||C.compileMemorySearch(query).error)return;
  const next=[query,...searchHistory.filter(item=>item!==query)].slice(0,6);
  if(save(searchHistoryKey,next))searchHistory=next;
 }
 function openMemorySearch(query){
  if(api.route!=='memory')api.navigate('memory');
  const mobile=matchMedia('(max-width:700px)').matches;
  if(mobile?!$('#sidebar').classList.contains('show'):document.body.classList.contains('sidebar-collapsed'))$('#toggleSidebar').click();
  selectMemoryTab(1);
  if(query!==undefined){
   sidebarSearchInput.value=query.slice(0,sidebarSearchInput.maxLength);
   refreshSidebarSearch();
  }
  sidebarSearchInput.focus({preventScroll:true});
 }
 function refreshSidebarSearch(){renderSidebarMemoryResults()}
 function memorySearchContext(content,search){
  const folded=search.fold(content);
  const positions=search.terms.map(term=>folded.indexOf(term)).filter(index=>index>=0);
  const start=positions.length?Math.max(0,Math.min(...positions)-38):0;
  const end=start+145;
  return (start?'…':'')+content.slice(start,end).trim()+(content.length>end?'…':'');
 }
 function renderSidebarMemoryResults(){
  const query=sidebarSearchInput.value.trim();
  sidebarMemoryResults.replaceChildren();
  sidebarMemoryResults.hidden=!query&&!searchHistory.length;
  if(!query){
   if(!searchHistory.length)return;
   sidebarMemoryResults.append(element('p','mist-memory-search-status','Buscas recentes'));
   for(const recent of searchHistory)sidebarMemoryResults.append(button(recent,()=>openMemorySearch(recent),'mist-memory-recent-search'));
   sidebarMemoryResults.append(button('Limpar histórico',()=>{
    if(!save(searchHistoryKey,[]))return;
    searchHistory=[];refreshSidebarSearch();sidebarSearchInput.focus({preventScroll:true});
   },'v2-text-button'));
   return;
  }
  const status=element('p','mist-memory-search-status');
  status.setAttribute('role','status');sidebarMemoryResults.append(status);
  const search=C.compileMemorySearch(query,matchSearchCase.checked);
  if(search.error){status.textContent=search.error;return}
  const results=memorySearchRecords.filter(search.matches).sort((a,b)=>sortSidebarMemory(a.item,b.item,searchSort));
  status.textContent=results.length?(results.length===1?'1 memória encontrada':results.length+' memórias encontradas'):'Nenhuma memória encontrada.';
  for(const result of results){
   const context=showSearchContext.checked?memorySearchContext(result.content,search):'';
   sidebarMemoryResults.append(sidebarMemoryResult(result.item,{context}));
  }
 }
 function renderMemory(){
  const category=api.memoryCategory||'all',query=C.normalize(memorySearch.value);memoryList.replaceChildren();
  memoryFilter.value=category;
  const saved=Object.entries(object(C.readJSON(storage,savedTurnsKey,{}))).filter(([,item])=>item&&typeof item==='object').map(([key,item])=>({...item,id:key}));
  const entries=[...notes.map(note=>({...note,type:'note'})),...saved.map(item=>({...item,type:'saved',text:item.question||'',category:'saved',createdAt:item.savedAt}))].sort((a,b)=>(b.createdAt||0)-(a.createdAt||0));
  clearMemory.hidden=!entries.length;
  memoryEntries=entries;
  const availableMemoryKeys=new Set(entries.map(memoryEntryKey));
  for(const key of explorerSelection)if(!availableMemoryKeys.has(key))explorerSelection.delete(key);
  if(!availableMemoryKeys.has(explorerSelectionAnchor))explorerSelectionAnchor=null;
  memoryFoldersById=new Map(memoryFolders.map(folder=>[folder.id,folder]));
  const paths=new Map(memoryFolders.map(folder=>[folder.id,memoryFolderPath(folder.id)]));
  memorySearchRecords=entries.map(item=>({
   item,content:[item.text,item.answer].filter(Boolean).join(' '),folder:paths.get(item.folderId)||'',
   type:item.type==='saved'?'Trecho guardado':categoryNames[item.category]||'Memória'
  }));
  renderSidebarMemoryTree(entries);
  const selectedEntry=entries.find(item=>memoryEntryKey(item)===selectedMemoryKey);
  if(!selectedEntry)selectedMemoryKey=null;
  renderMemoryReader(selectedEntry);
  refreshSidebarSearch();
  const matches=entries.filter(item=>(category==='all'||category===item.category)&&matchesMemory(item,query));
  memoryGraph.render(entries,matches);
  if(!matches.length){const empty=element('div','v2-memory-empty');empty.append(element('span','v2-empty-symbol','✧'),element('h2','',query?'Nenhuma memória encontrada.':'Nenhuma memória guardada.'),element('p','',query?'Tente outra palavra ou escolha uma categoria diferente.':'Guarde um trecho das respostas da Mist ou adicione uma memória.'));memoryList.append(empty);return}
  for(const item of matches){
   const card=element('article','v2-memory-card');const top=element('div','v2-memory-card-top');
   top.append(element('span','v2-eyebrow',item.type==='saved'?'TRECHO GUARDADO':categoryNames[item.category]||'NOTA'),element('time','',new Date(item.createdAt||0).toLocaleDateString('pt-BR')));
   card.append(top,element('p','v2-memory-question',item.text));
   if(item.type==='saved'){
    if(item.answer)card.append(element('p','v2-memory-answer',item.answer.slice(0,350)+(item.answer.length>350?'…':'')));
    const open=button('Abrir conversa ↗',()=>openMemorySource(item),'v2-text-button');card.append(open);
   }else card.append(button('Remover memória',()=>{undoNote=item;notes=notes.filter(note=>note.id!==item.id);save(notesKey,notes);memoryUndo.hidden=false;renderMemory()},'v2-text-button'));
   memoryList.append(card);
  }
 }
 memorySearch.oninput=renderMemory;$$('[data-category-route="memory"]').forEach(node=>node.addEventListener('click',renderMemory));window.addEventListener('mist:saved-turns-change',renderMemory);
 sidebarSearchInput.oninput=refreshSidebarSearch;
 sidebarSearchInput.addEventListener('keydown',event=>{
  if(event.key==='Enter'){event.preventDefault();rememberMemorySearch(sidebarSearchInput.value.trim())}
  if(event.key==='Escape'&&sidebarSearchInput.value){
   event.preventDefault();sidebarSearchInput.value='';refreshSidebarSearch();
  }
 });
 document.addEventListener('keydown',event=>{
  if(!(event.ctrlKey||event.metaKey)||!event.shiftKey||event.key.toLowerCase()!=='f'||document.querySelector('dialog[open]'))return;
  event.preventDefault();openMemorySearch(getSelection()?.toString().trim()||undefined);
 });
 // Folders retain notes and references; removing a reference never deletes the source.
 let activeFolder=null;
 const folderArea=element('div','v2-folder-area');folderArea.innerHTML='<label class="v2-folder-label" for="v2FolderNotes">Notas da pasta</label><textarea id="v2FolderNotes" rows="3" maxlength="4000" placeholder="O que você quer reunir aqui?"></textarea><div class="v2-folder-heading"><h2>Referências</h2><button id="v2FolderAdd" class="v2-button" type="button">Adicionar referência</button></div><div id="v2FolderItems" class="v2-folder-items"></div>';
 $('#folderDetail').querySelector(':scope > p')?.remove();$('#folderDetail').append(folderArea);
 const folderPicker=element('dialog','v2-note-dialog');folderPicker.id='v2FolderPicker';folderPicker.setAttribute('aria-labelledby','v2FolderPickerTitle');folderPicker.innerHTML='<h2 id="v2FolderPickerTitle">Adicionar à pasta</h2><div id="v2FolderChoices" class="v2-folder-choices"></div><div class="v2-dialog-actions"><button type="button" id="v2FolderPickerClose">Fechar</button></div>';document.body.append(folderPicker);$('#v2FolderPickerClose').onclick=()=>folderPicker.close();
 function folderSources(){
  const items=[...api.projects.map(item=>({...item,kind:'project'})),...api.images.map(item=>({...item,kind:'image',name:item.title}))];
  if(storage.getItem('mist-coding-files'))items.push({id:'coding-project',kind:'code',name:'Meu projeto de código'});return items;
 }
 function renderFolder(id){
  activeFolder=api.folders.find(folder=>folder.id===id);if(!activeFolder)return;
  $('#v2FolderNotes').value=activeFolder.notes||'';const list=$('#v2FolderItems');list.replaceChildren();const entries=Array.isArray(activeFolder.entries)?activeFolder.entries:[],sources=folderSources();
  for(const reference of entries){const item=sources.find(item=>item.id===reference.id&&item.kind===reference.kind);if(!item)continue;const row=element('article','v2-folder-reference');row.append(api.collectionCard(item),button('Remover da pasta',()=>{activeFolder.entries=activeFolder.entries.filter(entry=>entry.id!==reference.id||entry.kind!==reference.kind);api.saveWorkspaceCollections();renderFolder(id)},'v2-text-button'));list.append(row)}
  if(!list.children.length)list.append(element('p','v2-area-note','Reúna projetos, imagens da galeria e seu código. Os originais continuam em suas respectivas áreas.'));
 }
 $('#v2FolderNotes').oninput=()=>{if(activeFolder){activeFolder.notes=$('#v2FolderNotes').value;api.saveWorkspaceCollections()}};
 $('#v2FolderAdd').onclick=()=>{
  if(!activeFolder)return;const choices=$('#v2FolderChoices');choices.replaceChildren();const entries=Array.isArray(activeFolder.entries)?activeFolder.entries:[];
  for(const item of folderSources().filter(item=>!entries.some(entry=>entry.kind===item.kind&&entry.id===item.id)))choices.append(button(item.name,()=>{const folder=activeFolder;folder.entries=[...entries,{kind:item.kind,id:item.id}];api.saveWorkspaceCollections();folderPicker.close();renderFolder(folder.id)}));
  if(!choices.children.length)choices.append(element('p','v2-area-note','Nenhuma referência disponível. Crie um projeto ou salve um código para adicioná-lo aqui.'));folderPicker.showModal();
 };
 const oldCollection=api.collectionCard;
 api.collectionCard=function(item){const card=oldCollection(item);if(item.kind==='folder'){const open=card.onclick;card.onclick=()=>{open();renderFolder(item.id)}}return card};
 api.renderWorkspaceCollections();
 // Truthful boundaries for areas that still need a connected service.
 const notices={coding:'Editor local · o código é executado em uma prévia isolada no navegador.',gallery:'Galeria de demonstração · a geração de imagens ainda não está conectada.',creations:'Pastas locais · organize suas criações neste navegador.'};
 for(const [name,text] of Object.entries(notices)){const parent=$('.view[data-view="'+name+'"] .page-scroll');if(parent){const info=element('p','v2-area-note',text);const anchor=parent.querySelector('.workspace-heading,.gallery-tabs');if(anchor)anchor.after(info);else parent.prepend(info)}}
 const dataPanel=$('[data-setting-category="data"]'),backupGroup=element('section','pref-group');backupGroup.innerHTML='<h2>Cópia completa</h2><div class="pref-group-body"><div class="pref-row"><div class="pref-label"><span>Dados da Mist Atmosphere</span><small>Conversas, projetos, temas, rascunhos, notas e preferências.</small></div><button class="pref-button" type="button" id="v2ExportAll">Baixar backup</button></div></div>';
 backupGroup.append(restoreMemory);
 dataPanel.append(backupGroup);
 function exportBackup(){rememberDraft();let records={};try{for(let i=0;i<storage.length;i++){const key=storage.key(i);if(key?.startsWith('mist-'))records[key]=storage.getItem(key)}}catch{}records={...records,...C.pendingWrites()};download('mist-atmosphere-v2-backup.json',JSON.stringify({version:2,exportedAt:Date.now(),records},null,2))}
 $('#v2ExportAll').onclick=exportBackup;
 // Escape and arrow navigation remain consistent for the sidebar action menu.
 $('#conversationPopup').addEventListener('keydown',event=>{if(!['ArrowDown','ArrowUp','Home','End'].includes(event.key))return;event.preventDefault();const buttons=Array.from(event.currentTarget.querySelectorAll('button')),at=buttons.indexOf(document.activeElement);buttons[event.key==='Home'?0:event.key==='End'?buttons.length-1:(at+(event.key==='ArrowDown'?1:-1)+buttons.length)%buttons.length]?.focus()});
 document.addEventListener('keydown',event=>{if((event.ctrlKey||event.metaKey)&&event.shiftKey&&event.key.toLowerCase()==='o'&&!document.querySelector('dialog[open]')){event.preventDefault();api.startConversationDraft()}});
 // Small starting points below the composer. Selecting an idea never sends it.
 (function initInspirations(){
  const groups=[
   {id:'write',name:'Escrever',icon:'M16 3l5 5-12 12-6 1 1-6L16 3ZM13 6l5 5',ideas:[
    ['Um texto com a minha voz','Encontre um tom que combine com você.','Quero escrever um texto com a minha voz. Pergunte sobre o assunto, para quem vou escrever e o tom que quero transmitir.'],
    ['Destravar o primeiro parágrafo','Encontre um começo sem encarar a página em branco.','Quero destravar o começo de um texto. Peça que eu conte a ideia e sugira três formas diferentes de começar.'],
    ['Dizer mais com menos','Dê clareza a uma mensagem importante.','Quero deixar uma mensagem mais clara e concisa. Peça o rascunho e preserve o sentido e meu jeito de falar.'],
    ['Uma história que prende','Transforme uma cena em ponto de partida.','Quero criar uma história curta. Me ajude a escolher um personagem, um desejo e um detalhe inesperado para a primeira cena.'],
    ['Mudar o ponto de vista','Explore outras maneiras de contar a mesma ideia.','Quero experimentar diferentes formas de contar uma ideia. Peça meu tema e proponha três abordagens com intenções distintas.'],
    ['Uma mensagem delicada','Encontre palavras cuidadosas para uma conversa.','Quero escrever uma mensagem delicada com respeito e clareza. Primeiro pergunte o contexto, o que preciso dizer e o que quero evitar.']
   ]},
   {id:'explore',name:'Explorar',icon:'M12 3l8 4v10l-8 4-8-4V7l8-4ZM4 7l8 4 8-4M12 11v10',ideas:[
    ['Entender de verdade','Comece pelo essencial e avance com exemplos.','Quero entender melhor um assunto. Pergunte qual é o tema e o que já sei; depois explique por etapas, com um exemplo concreto.'],
    ['Ligar duas ideias','Encontre conexões que eu ainda não vi.','Quero encontrar conexões entre dois assuntos. Peça que eu escolha os temas e explore semelhanças, diferenças e usos inesperados.'],
    ['Aprender fazendo','Troque a teoria por um pequeno experimento.','Quero aprender algo colocando a mão na massa. Pergunte o que desejo aprender e proponha um exercício curto com dificuldade gradual.'],
    ['Uma pergunta melhor','Descubra o que vale investigar.','Tenho curiosidade sobre um assunto e quero formular perguntas melhores. Pergunte o tema e me ajude a escolher uma pergunta para investigar.'],
    ['Comparar caminhos','Organize as diferenças sem complicar.','Quero comparar duas opções. Peça quais são e quais critérios importam; me ajude a avaliar os prós, os contras e as incertezas.'],
    ['Testar o que entendi','Use perguntas para encontrar as lacunas.','Quero testar minha compreensão de um tema. Pergunte o assunto e faça uma pergunta de cada vez, ajustando a dificuldade às minhas respostas.']
   ]},
   {id:'code',name:'Programar',icon:'M8 6l-6 6 6 6M16 6l6 6-6 6M14 3l-4 18',ideas:[
    ['Tirar um projeto do papel','Escolha um primeiro passo pequeno e possível.','Quero começar um projeto de programação. Pergunte o que ele deve fazer, meu nível de experiência e a linguagem que pretendo usar.'],
    ['Entender um erro','Investigue a causa, além da mensagem.','Preciso entender um erro no meu código. Peça a mensagem de erro, o trecho relevante e o comportamento que eu esperava.'],
    ['Ler um código comigo','Entenda as decisões por trás de cada parte.','Quero entender um trecho de código. Peça que eu o cole e explique a lógica por partes, indicando as suposições importantes.'],
    ['Melhorar uma interface','Encontre mudanças que façam diferença.','Quero melhorar uma interface. Pergunte quem vai usá-la, qual tarefa precisa ficar mais fácil e o que hoje parece confuso.'],
    ['Um desafio do meu nível','Pratique sem pular etapas.','Quero praticar programação com um desafio curto. Pergunte minha linguagem e meu nível e proponha uma tarefa com exemplos e critérios de conclusão.'],
    ['Dar um próximo passo ao código','Escolha uma melhoria que eu consiga verificar.','Quero evoluir um projeto de código existente. Peça um resumo e me ajude a escolher uma melhoria pequena, útil e fácil de verificar.']
   ]},
   {id:'organize',name:'Organizar',icon:'M9 6h12M9 12h12M9 18h12M3 5l1 1 2-2M3 11l1 1 2-2M3 17l1 1 2-2',ideas:[
    ['Desembaraçar uma ideia','Separe o objetivo do que ainda está em aberto.','Tenho uma ideia ainda desorganizada. Peça que eu a conte livremente e ajude a separar objetivo, dúvidas e primeiros passos.'],
    ['Uma semana mais leve','Abra espaço para o que realmente importa.','Quero organizar minha semana de um jeito realista. Pergunte meus compromissos, prioridades e quanto tempo livre tenho.'],
    ['Escolher por onde começar','Transforme muitas tarefas em um próximo passo.','Estou com muitas tarefas e não sei por onde começar. Peça a lista e ajude a escolher uma próxima ação pequena e concreta.'],
    ['Preparar uma conversa','Organize os pontos antes de chegar lá.','Quero me preparar para uma conversa importante. Pergunte com quem será, o objetivo e os pontos que preciso abordar.'],
    ['Dar forma a um projeto','Encontre etapas e critérios de progresso.','Quero organizar um projeto. Peça o objetivo, as restrições e o prazo, e transforme isso em etapas verificáveis.'],
    ['Guardar o que decidimos','Reúna decisões e próximos passos.','Quero organizar anotações de uma conversa ou reunião. Peça que eu as cole e separe decisões, dúvidas e próximos passos sem inventar informações.']
   ]}
  ];
  const spark={id:'spark',name:'Me inspire',icon:'M12 2l2.5 7.5L22 12l-7.5 2.5L12 22l-2.5-7.5L2 12l7.5-2.5L12 2Z'};
  const wrapper=$('.composer-wrap'),form=$('#composer'),launcher=element('nav','mist-inspirations');launcher.hidden=true;launcher.setAttribute('aria-label','Inspirações para conversar');
  const panel=element('section','mist-inspiration-panel');panel.id='mistInspirationPanel';panel.hidden=true;panel.setAttribute('aria-labelledby','mistInspirationTitle');
  const top=element('div','mist-inspiration-heading'),heading=element('h2');heading.id='mistInspirationTitle';
  const close=button('',()=>closeIdeas(true),'mist-inspiration-close');close.setAttribute('aria-label','Fechar ideias');close.innerHTML='<svg viewBox="0 0 24 24" aria-hidden="true" fill="none" stroke="currentColor" stroke-width="1.7" stroke-linecap="round"><path d="m6 6 12 12M18 6 6 18"/></svg>';
  top.append(heading,close);
  const choices=element('div','mist-inspiration-choices');
  const bottom=element('div','mist-inspiration-footer'),refresh=button('Ver outras ideias',()=>renderIdeas(true),'mist-inspiration-refresh');bottom.append(refresh);
  panel.append(top,choices,bottom);wrapper.append(launcher);document.body.append(panel);
  const buttons=new Map(),previousIdeas=new Map();const launcherGlide=element('span','mist-inspiration-glide');launcherGlide.setAttribute('aria-hidden','true');launcherGlide.hidden=true;launcher.prepend(launcherGlide);let selectedGroup=null,closeTimer=0,observedConversation=api.selected;
  function symbol(path){const span=element('span','mist-inspiration-symbol');span.setAttribute('aria-hidden','true');span.innerHTML='<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.6" stroke-linecap="round" stroke-linejoin="round"><path d="'+path+'"/></svg>';return span}
  function updateLauncher(){const node=buttons.get(selectedGroup);launcherGlide.hidden=!node;if(node){launcherGlide.style.width=node.offsetWidth+'px';launcherGlide.style.height=node.offsetHeight+'px';launcherGlide.style.transform='translate3d('+node.offsetLeft+'px,'+node.offsetTop+'px,0)'}}
  function place(){
   updateLauncher();if(panel.hidden)return;
   const rect=form.getBoundingClientRect(),wrapRect=wrapper.getBoundingClientRect(),bounds=view.getBoundingClientRect();
   const leftBoundary=Math.max(12,bounds.left+12),rightBoundary=Math.min(innerWidth-12,bounds.right||innerWidth-12);
   const width=Math.min(720,rect.width||640,Math.max(0,rightBoundary-leftBoundary));
   panel.dataset.compact=String(width<500);
   panel.style.width=width+'px';panel.style.left=Math.max(leftBoundary,Math.min(rect.width?rect.left+(rect.width-width)/2:leftBoundary,rightBoundary-width))+'px';
   panel.style.maxHeight=Math.max(100,Math.min(360,innerHeight-Math.max(0,bounds.top)-24))+'px';
   panel.style.top=Math.max(Math.max(12,bounds.top+12),Math.min(wrapRect.top-panel.offsetHeight-10,innerHeight-panel.offsetHeight-12))+'px';
  }
  function closeIdeas(focus=false,instant=false){
   clearTimeout(closeTimer);panel.getAnimations().forEach(animation=>animation.cancel());const previous=selectedGroup;selectedGroup=null;updateLauncher();
   for(const node of buttons.values()){node.setAttribute('aria-expanded','false');node.setAttribute('aria-pressed','false')}
   if(focus)buttons.get(previous)?.focus({preventScroll:true});
   panel.dataset.state='closing';if(instant||!api.projectMotionEnabled())panel.hidden=true;else closeTimer=setTimeout(()=>{panel.hidden=true},130);
  }
  function fillIdea(prompt){
   const text=field.value.trim()?field.value+'\n\n'+prompt:prompt;
   if(text.length>Number(field.maxLength||3000)){api.notify('Abra um pouco de espaço na mensagem para acrescentar esta ideia.');return false}
   field.value=text;field.dispatchEvent(new Event('input',{bubbles:true}));rememberDraft();closeIdeas(false,true);field.focus({preventScroll:true});field.setSelectionRange(text.length,text.length);return true;
  }
  function renderIdeas(animate=false){
   if(!selectedGroup)return;const group=groups.find(item=>item.id===selectedGroup)||spark;
   heading.replaceChildren(symbol(group.icon),document.createTextNode(group.name));
   const pool=(group.id==='spark'?groups:groups.filter(item=>item.id===group.id)).flatMap(item=>item.ideas.map((idea,index)=>({id:item.id+'-'+index,idea})));
   const previous=new Set(previousIdeas.get(group.id)||[]);
   const shuffled=pool.map(item=>({...item,order:Math.random(),previous:previous.has(item.id)})).sort((a,b)=>Number(a.previous)-Number(b.previous)||a.order-b.order).slice(0,4);
   previousIdeas.set(group.id,shuffled.map(item=>item.id));choices.replaceChildren();
   shuffled.forEach(({idea},index)=>{
    const node=button('',()=>fillIdea(idea[2]),'mist-inspiration-idea');node.style.setProperty('--idea-delay',index*30+'ms');
    const title=element('span','mist-inspiration-label',idea[0]),hint=element('span','mist-inspiration-hint',idea[1]);node.append(title,hint);
    const arrow=symbol('M5 12h14m-6-6 6 6-6 6');arrow.classList.add('mist-idea-arrow');node.append(arrow);
    if(index===0){const cta=element('span','mist-idea-cta','Começar por aqui');cta.setAttribute('aria-hidden','true');node.append(cta)}choices.append(node);
   });
   choices.classList.toggle('is-arriving',animate&&api.projectMotionEnabled());place();
  }
  function openIdeas(id,focusIdea=true){
   if(!panel.hidden&&selectedGroup===id){closeIdeas(true);return}
   if(document.querySelector('dialog[open]'))return;
   clearTimeout(closeTimer);api.closeComposerMenus();selectedGroup=id;panel.hidden=false;panel.dataset.state='open';
   for(const [key,node] of buttons){node.setAttribute('aria-expanded',String(key===id));node.setAttribute('aria-pressed',String(key===id))}
   renderIdeas(true);if(api.projectMotionEnabled())panel.animate?.([{opacity:0,transform:'translateY(7px) scale(.99)'},{opacity:1,transform:'translateY(0) scale(1)'}],{duration:200,easing:'cubic-bezier(.2,.8,.2,1)'});if(focusIdea)choices.querySelector('button')?.focus({preventScroll:true});
  }
  for(const group of [...groups,spark]){
   const node=button('',()=>openIdeas(group.id),'mist-inspiration-category');node.dataset.inspiration=group.id;node.setAttribute('aria-controls',panel.id);node.setAttribute('aria-expanded','false');node.setAttribute('aria-pressed','false');node.append(symbol(group.icon),element('span','',group.name));const caret=symbol('m7 14 5-5 5 5');caret.classList.add('mist-category-chevron');node.append(caret);buttons.set(group.id,node);launcher.append(node);
   node.addEventListener('keydown',event=>{
    if(!['ArrowLeft','ArrowRight','Home','End'].includes(event.key))return;event.preventDefault();const all=[...buttons.values()],at=all.indexOf(node),next=event.key==='Home'?0:event.key==='End'?all.length-1:(at+(event.key==='ArrowRight'?1:-1)+all.length)%all.length;all[next].focus({preventScroll:true});if(!panel.hidden&&selectedGroup)openIdeas(all[next].dataset.inspiration,false);
   });
  }
  panel.addEventListener('keydown',event=>{
   if(event.key==='Escape'){event.preventDefault();event.stopPropagation();closeIdeas(true);return}
   const all=Array.from(choices.querySelectorAll('button')),at=all.indexOf(document.activeElement);
   if(at<0||!['ArrowDown','ArrowUp','Home','End'].includes(event.key))return;event.preventDefault();const next=event.key==='Home'?0:event.key==='End'?all.length-1:(at+(event.key==='ArrowDown'?1:-1)+all.length)%all.length;all[next].focus({preventScroll:true});all[next].scrollIntoView({block:'nearest',behavior:api.projectMotionEnabled()?'smooth':'auto'});
  });
  document.addEventListener('pointerdown',event=>{if(!panel.hidden&&!panel.contains(event.target)&&!launcher.contains(event.target))closeIdeas(false,true)});
  document.addEventListener('focusin',event=>{if(!panel.hidden&&!panel.contains(event.target)&&!launcher.contains(event.target))closeIdeas(false,true)});
  document.addEventListener('keydown',event=>{if(event.key==='Escape'&&!panel.hidden){event.preventDefault();closeIdeas(true)}});
  window.addEventListener('resize',place);
  if(window.ResizeObserver){const observer=new ResizeObserver(place);observer.observe(wrapper);observer.observe(panel)}
  // Reimagined idea stream: each lane owns its interaction and pause state.
  const brainstorm=element('section','mist-brainstorm');brainstorm.setAttribute('aria-label','Brainstorm de ideias');brainstorm.dataset.paused='false';
  const pause=button('',()=>{const paused=brainstorm.dataset.paused!=='true';brainstorm.dataset.paused=String(paused);pause.setAttribute('aria-pressed',String(paused));pause.setAttribute('aria-label',paused?'Retomar movimento das ideias':'Pausar movimento das ideias')},'mist-brainstorm-pause');
  pause.setAttribute('aria-label','Pausar movimento das ideias');pause.setAttribute('aria-pressed','false');pause.innerHTML='<svg class="brainstorm-pause-icon" viewBox="0 0 24 24" aria-hidden="true" fill="none" stroke="currentColor" stroke-width="1.7"><path d="M8 5v14M16 5v14"/></svg><svg class="brainstorm-play-icon" viewBox="0 0 24 24" aria-hidden="true" fill="none" stroke="currentColor" stroke-width="1.7" stroke-linejoin="round"><path d="m8 4 12 8-12 8V4Z"/></svg>';
  const windowed=element('div','mist-brainstorm-window');brainstorm.append(pause,windowed);
  const allIdeas=groups.flatMap(group=>group.ideas.map(idea=>({idea,group}))),lanes=[[],[],[]],laneElements=[];
  allIdeas.forEach((entry,index)=>lanes[index%lanes.length].push(entry));
  function resetLaneSelection(){
   for(const row of laneElements){row.dataset.paused='false';row.querySelectorAll('.mist-brainstorm-card').forEach(card=>card.classList.remove('is-picked'));row.querySelector('.mist-lane-resume').hidden=true}
  }
  lanes.forEach((entries,lane)=>{
   const row=element('div','mist-brainstorm-row'),track=element('div','mist-brainstorm-track');row.dataset.direction=lane%2===0?'right':'left';row.dataset.paused='false';row.dataset.lane=String(lane);track.style.setProperty('--lane-duration',[128,149,139][lane]+'s');laneElements.push(row);
   const resumeLane=button('',()=>{row.dataset.paused='false';row.querySelectorAll('.mist-brainstorm-card').forEach(card=>card.classList.remove('is-picked'));resumeLane.hidden=true;field.focus({preventScroll:true})},'mist-lane-resume');resumeLane.hidden=true;resumeLane.setAttribute('aria-label','Retomar movimento desta faixa');resumeLane.innerHTML='<svg viewBox="0 0 24 24" aria-hidden="true" fill="none" stroke="currentColor" stroke-width="1.7" stroke-linejoin="round"><path d="m9 5 10 7-10 7V5Z"/></svg>';
   for(let copy=0;copy<2;copy++){
    const group=element('div','mist-brainstorm-group');if(copy)group.setAttribute('aria-hidden','true');
    for(const [entryIndex,entry] of entries.entries()){
     const card=button('',()=>{
      if(!fillIdea(entry.idea[2]))return;
      resetLaneSelection();row.dataset.paused='true';resumeLane.hidden=false;
      row.querySelectorAll('.mist-brainstorm-card').forEach(node=>node.classList.toggle('is-picked',node.dataset.idea===String(entryIndex)));
     },'mist-brainstorm-card');
     card.dataset.idea=String(entryIndex);card.style.setProperty('--idea-card-width',Math.max(168,Math.min(248,entry.idea[0].length*5.5+64))+'px');card.setAttribute('aria-label',entry.idea[0]+'. '+entry.idea[1]);
     const glyph=symbol(entry.group.icon),copyText=element('span','mist-brainstorm-copy',entry.idea[0]);glyph.classList.add('mist-brainstorm-glyph');card.append(glyph,copyText);card.tabIndex=!copy&&entryIndex===0?0:-1;
     if(copy)card.addEventListener('pointerdown',event=>event.preventDefault());
     else card.addEventListener('keydown',event=>{if(!['ArrowLeft','ArrowRight','Home','End'].includes(event.key))return;event.preventDefault();const all=Array.from(group.querySelectorAll('button')),at=all.indexOf(card),next=event.key==='Home'?0:event.key==='End'?all.length-1:(at+(event.key==='ArrowRight'?1:-1)+all.length)%all.length;all.forEach((node,i)=>node.tabIndex=i===next?0:-1);all[next].focus({preventScroll:true});all[next].scrollIntoView({block:'nearest',inline:'center',behavior:'auto'})});
     group.append(card);
    }
    track.append(group);
   }
   let touchPause=0;row.addEventListener('pointerdown',()=>{clearTimeout(touchPause);row.classList.add('is-interacting')});
   const release=()=>{clearTimeout(touchPause);touchPause=setTimeout(()=>row.classList.remove('is-interacting'),250)};
   row.addEventListener('pointerup',release);row.addEventListener('pointercancel',release);
   row.append(track,resumeLane);windowed.append(row);
  });
  scroll.after(brainstorm);

  const beforeNavigate=api.navigate;api.navigate=function(page){closeIdeas(false,true);beforeNavigate(page)};
  const beforeMessages=api.renderMessages;api.renderMessages=function(options={}){if(api.selected!==observedConversation||options.animateUser){closeIdeas(false,true);resetLaneSelection();observedConversation=api.selected}beforeMessages(options)};
 })();

 // Shared custom color surface, above both the page and native project dialogs.
 (function installColorPicker(){
  const panel=element('section','mist-color-picker');panel.id='mistColorPicker';panel.hidden=true;panel.setAttribute('role','dialog');panel.setAttribute('aria-label','Escolher cor personalizada');
  panel.innerHTML='<header class="mist-color-heading"><span>Cor personalizada</span><button type="button" class="mist-color-close" aria-label="Fechar seletor de cor"><svg viewBox="0 0 24 24" aria-hidden="true"><path d="m6 6 12 12M18 6 6 18"/></svg></button></header><div class="mist-color-plane" tabindex="0" role="slider" aria-label="Saturação e brilho. Use as setas para ajustar." aria-valuemin="0" aria-valuemax="100"><span class="mist-color-cursor" aria-hidden="true"></span></div><div class="mist-color-tone"><span class="mist-color-preview" aria-hidden="true"></span><input class="mist-color-hue" type="range" min="0" max="359" step="1" aria-label="Tonalidade da cor"/></div><div class="mist-color-values"><label class="mist-color-hex-label">HEX<input class="mist-color-hex" type="text" maxlength="7" spellcheck="false" autocomplete="off" aria-label="Cor hexadecimal"/></label><label>R<input type="number" min="0" max="255" step="1" data-color-channel="0" aria-label="Vermelho"/></label><label>G<input type="number" min="0" max="255" step="1" data-color-channel="1" aria-label="Verde"/></label><label>B<input type="number" min="0" max="255" step="1" data-color-channel="2" aria-label="Azul"/></label></div>';
  const topLayer=typeof panel.showPopover==='function';if(topLayer)panel.setAttribute('popover','manual');
  document.body.append(panel);
  const plane=panel.querySelector('.mist-color-plane'),cursor=panel.querySelector('.mist-color-cursor'),hue=panel.querySelector('.mist-color-hue'),hex=panel.querySelector('.mist-color-hex'),channels=[...panel.querySelectorAll('[data-color-channel]')];
  let target=null,opener=null,h=0,s=0,v=0,dragging=null,closingTimer=0;
  function toRGB(){const c=v*s,x=c*(1-Math.abs((h/60)%2-1)),m=v-c,parts=h<60?[c,x,0]:h<120?[x,c,0]:h<180?[0,c,x]:h<240?[0,x,c]:h<300?[x,0,c]:[c,0,x];return parts.map(n=>Math.round((n+m)*255))}
  function fromRGB(rgb){const [r,g,b]=rgb.map(n=>n/255),max=Math.max(r,g,b),min=Math.min(r,g,b),delta=max-min;v=max;s=max?delta/max:0;if(delta)h=((max===r?(g-b)/delta:max===g?(b-r)/delta+2:(r-g)/delta+4)*60+360)%360}
  const readHex=value=>[1,3,5].map(i=>parseInt(value.slice(i,i+2),16));
  function render(write=false,source=null){
   const rgb=toRGB(),value='#'+rgb.map(n=>n.toString(16).padStart(2,'0')).join('');
   panel.style.setProperty('--picker-hue',h);panel.style.setProperty('--picker-color',value);cursor.style.left=s*100+'%';cursor.style.top=(1-v)*100+'%';
   hue.value=String(Math.round(h));plane.setAttribute('aria-valuenow',String(Math.round(s*100)));plane.setAttribute('aria-valuetext',Math.round(s*100)+'% de saturação, '+Math.round(v*100)+'% de brilho');
   if(source!==hex)hex.value=value.toUpperCase();hex.removeAttribute('aria-invalid');channels.forEach((node,i)=>{if(node!==source)node.value=rgb[i]});
   if(write&&target?.isConnected){target.value=value;target.dispatchEvent(new Event('input',{bubbles:true}))}
  }
  function place(){
   if(panel.hidden||!opener)return;if(!target?.isConnected){close(false,true);return}
   const rect=opener.getBoundingClientRect(),width=Math.min(284,innerWidth-24);panel.style.width=width+'px';panel.style.maxHeight=Math.max(120,innerHeight-24)+'px';
   const host=!topLayer?panel.closest('dialog[open]'):null,hostRect=host?.getBoundingClientRect();
   const height=panel.offsetHeight,left=Math.max(12,Math.min(rect.right-width,innerWidth-width-12)),top=Math.max(12,Math.min(rect.bottom+10+height<=innerHeight-12?rect.bottom+10:rect.top-height-10,innerHeight-height-12));
   panel.style.left=(left-(hostRect?.left||0))+'px';panel.style.top=(top-(hostRect?.top||0))+'px';
  }
  function close(focus=false,instant=false){
   if(panel.hidden)return;clearTimeout(closingTimer);dragging=null;panel.getAnimations().forEach(animation=>animation.cancel());const previous=opener;opener?.setAttribute('aria-expanded','false');target=null;opener=null;
   panel.dataset.state='closing';if(focus&&previous?.isConnected)previous.focus({preventScroll:true});
   const finish=()=>{if(topLayer)panel.hidePopover();panel.hidden=true};if(instant||!api.projectMotionEnabled())finish();else closingTimer=setTimeout(finish,130);
  }
  function open(label){
   const input=label.querySelector('input[type="color"]');if(!input)return;if(target===input&&!panel.hidden){close(true);return}
   close(false,true);clearTimeout(closingTimer);target=input;opener=label;label.setAttribute('aria-expanded','true');
   const host=input.closest('dialog[open]');(host||document.body).append(panel);panel.hidden=false;panel.dataset.state='open';panel.style.position=topLayer||!host?'fixed':'absolute';if(topLayer)panel.showPopover();fromRGB(readHex(input.value));render();place();
   if(api.projectMotionEnabled())panel.animate?.([{opacity:0,transform:'translateY(5px) scale(.98)'},{opacity:1,transform:'translateY(0) scale(1)'}],{duration:190,easing:'cubic-bezier(.2,.8,.2,1)'});
   plane.focus({preventScroll:true});
  }
  // Capture the label click before the browser launches its platform color dialog.
  document.addEventListener('click',event=>{const label=event.target.closest?.('.mist-custom-color');if(!label)return;event.preventDefault();open(label)},true);
  document.addEventListener('keydown',event=>{const label=event.target.closest?.('.mist-custom-color');if(label&&['Enter',' '].includes(event.key)){event.preventDefault();open(label)}});
  document.addEventListener('pointerdown',event=>{if(!panel.hidden&&!panel.contains(event.target)&&!event.target.closest?.('.mist-custom-color'))close(false,true)},true);
  panel.querySelector('.mist-color-close').onclick=()=>close(true);
  panel.addEventListener('keydown',event=>{if(event.key==='Escape'){event.preventDefault();event.stopPropagation();close(true)}else if(event.key==='Enter'&&event.target.matches('input:not([type="range"])')){event.preventDefault();event.target.blur();plane.focus({preventScroll:true})}});
  const clamp=(number,min,max)=>Math.max(min,Math.min(max,number));
  function pick(event){const rect=plane.getBoundingClientRect();if(!rect.width||!rect.height)return;s=clamp((event.clientX-rect.left)/rect.width,0,1);v=1-clamp((event.clientY-rect.top)/rect.height,0,1);render(true)}
  plane.addEventListener('pointerdown',event=>{if(event.button!==0)return;event.preventDefault();dragging=event.pointerId;plane.setPointerCapture?.(event.pointerId);plane.focus({preventScroll:true});pick(event)});
  plane.addEventListener('pointermove',event=>{if(dragging===event.pointerId)pick(event)});
  function release(event){if(dragging!==event.pointerId)return;dragging=null;if(plane.hasPointerCapture?.(event.pointerId))plane.releasePointerCapture(event.pointerId)}
  plane.addEventListener('pointerup',release);plane.addEventListener('pointercancel',release);plane.addEventListener('lostpointercapture',()=>{dragging=null});
  plane.addEventListener('keydown',event=>{if(!['ArrowLeft','ArrowRight','ArrowUp','ArrowDown','Home','End'].includes(event.key))return;event.preventDefault();const step=event.shiftKey ? .1 : .01;if(event.key==='Home')s=0;else if(event.key==='End')s=1;else if(event.key==='ArrowLeft')s=clamp(s-step,0,1);else if(event.key==='ArrowRight')s=clamp(s+step,0,1);else v=clamp(v+(event.key==='ArrowUp'?step:-step),0,1);render(true)});
  hue.oninput=()=>{h=Number(hue.value);render(true,hue)};
  hex.oninput=()=>{const value='#'+hex.value.replace(/^#/,'');if(!/^#[0-9a-f]{6}$/i.test(value)){hex.setAttribute('aria-invalid','true');return}fromRGB(readHex(value));render(true,hex)};
  hex.addEventListener('blur',()=>render());
  channels.forEach(node=>{node.oninput=()=>{if(channels.some(input=>input.value===''||!Number.isInteger(Number(input.value))||Number(input.value)<0||Number(input.value)>255))return;fromRGB(channels.map(input=>Number(input.value)));render(true,node)};node.addEventListener('blur',()=>render())});
  document.addEventListener('close',event=>{if(event.target.contains(panel))close(false,true)},true);
  document.addEventListener('focusin',event=>{if(!panel.hidden&&panel.dataset.state==='open'&&!panel.contains(event.target)&&event.target!==opener)close(false,true)});
  window.addEventListener('resize',place);document.addEventListener('scroll',place,true);
 })();

 // Exactly one row owns the sidebar interaction; pointer focus never leaves a second hover behind.
 (function installSidebarInteraction(){
  const library=$('#sidebarLibrary');let current=null,mode='pointer';
  let lastPointer=null;
  function owner(node){const row=node?.closest?.('.chat-row,.project-chat-row');return row&&library.contains(row)?row:null}
  function activate(row){if(current===row)return;current?.classList.remove('is-interacting-row');current=row;current?.classList.add('is-interacting-row')}
  function modality(value){mode=value;library.dataset.input=value}
  modality('pointer');
  function followPointer(event){
   if(event.pointerType==='touch')return;
   const {clientX:x,clientY:y}=event;
   // Layout can dispatch a boundary event even when the mouse hasn't moved.
   if(lastPointer?.x===x&&lastPointer.y===y)return;
   lastPointer={x,y};
   modality('pointer');
   activate(owner(event.target));
  }
  library.addEventListener('pointerover',followPointer);
  library.addEventListener('pointermove',followPointer);
  library.addEventListener('pointerleave',()=>{lastPointer=null;if(mode==='pointer')activate(null)});
  document.addEventListener('pointerdown',event=>{
   lastPointer={x:event.clientX,y:event.clientY};
   modality('pointer');activate(owner(event.target));
  },true);
  document.addEventListener('keydown',event=>{if(['Tab','ArrowUp','ArrowDown','ArrowLeft','ArrowRight','Home','End'].includes(event.key)){modality('keyboard');activate(owner(document.activeElement))}},true);
  library.addEventListener('focusin',event=>{if(mode==='keyboard')activate(owner(event.target))});
  library.addEventListener('focusout',event=>{if(mode==='keyboard')activate(owner(event.relatedTarget))});
  window.addEventListener('blur',()=>{lastPointer=null;activate(null)});
 })();

 renderMemory();api.renderChatList();api.renderMessages();
 document.documentElement.dataset.mistReady='v2';
}};
