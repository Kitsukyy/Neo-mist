
(()=>{'use strict';
const $=s=>document.querySelector(s), $$=s=>Array.from(document.querySelectorAll(s));
const localStorage=MistCore.storageAdapter();
const dbKey='mist-workspace-v3', prefKey='mist-workspace-preferences-v3';
const v2Migration=MistCore.snapshot(localStorage);
let v2StorageFailed=!v2Migration.ok;
const seed=window.MistDesktop?[]:[{id:'conv-1',title:'Design da Mist',date:'Hoje · 19:42',messages:[{role:'user',text:'Quero uma interface que seja elegante, mas tenha identidade própria.'},{role:'assistant',text:'Então a direção pode ser mais silenciosa e intencional.\n\nAcrílico suave, azul como ponto de luz e curvas invertidas nas junções — não em cada botão. A estrutura organiza; a atmosfera dá personalidade.'}]},{id:'conv-2',title:'Ideias para o projeto',date:'Ontem',messages:[]},{id:'conv-3',title:'Uma nova perspectiva',date:'Segunda-feira',messages:[]}];
function hasConversationContent(chat){return MistCore.hasContent(chat)}
function makeConversationDraft(projectId=null){
 const now=Date.now(),chat={id:'conv-'+now+'-'+Math.random().toString(16).slice(2),title:'Nova conversa',date:'Agora',createdAt:now,createdLabel:'Agora',messages:[]};
 if(projectId)chat.projectId=projectId;return chat;
}
function conversationCreatedInfo(chat){
 const raw=chat.createdAt,date=typeof raw==='number'?new Date(raw):raw?new Date(raw):null;
 if(!date||Number.isNaN(date.getTime()))return 'Data de criação não registrada';
 return 'Criada em '+date.toLocaleDateString('pt-BR',{day:'2-digit',month:'2-digit',year:'numeric'})+' às '+date.toLocaleTimeString('pt-BR',{hour:'2-digit',minute:'2-digit'});
}
let chats,selected='conv-1',route='chat',toastTimer;
try{const saved=JSON.parse(localStorage.getItem(dbKey));chats=Array.isArray(saved?.chats)?saved.chats:JSON.parse(JSON.stringify(seed));selected=saved?.selected||selected;if(!chats.some(c=>c.id===selected))selected=chats[0]?.id}catch{chats=JSON.parse(JSON.stringify(seed))}
chats=MistCore.normalizeChats(chats);
const legacyEmptyChats=chats.filter(chat=>!hasConversationContent(chat));
if(legacyEmptyChats.length)try{if(!localStorage.getItem('mist-empty-chat-backup-v1'))localStorage.setItem('mist-empty-chat-backup-v1',JSON.stringify({savedAt:Date.now(),chats:legacyEmptyChats}))}catch{}
chats=chats.filter(hasConversationContent);
if(!chats.length)chats=[makeConversationDraft()];
if(!chats.some(chat=>chat.id===selected))selected=chats[0].id;
function persist(){const history=chats.filter(hasConversationContent);const ok=MistCore.writeJSON(localStorage,dbKey,{chats:history,selected:history.some(chat=>chat.id===selected)?selected:history[0]?.id||null});v2StorageFailed=!ok;window.dispatchEvent(new CustomEvent('mist:storage',{detail:{ok}}));return ok}
function escapeHTML(text){return String(text).replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]))}
function notify(text){const el=$('#toast');el.textContent=text;el.classList.add('show');clearTimeout(toastTimer);toastTimer=setTimeout(()=>el.classList.remove('show'),2600)}
let sidebarEnterTimer;
function syncSidebarState(){const mobile=window.matchMedia('(max-width:700px)').matches;const open=['gallery','projects'].includes(route)?false:(mobile?$('#sidebar').classList.contains('show'):!document.body.classList.contains('sidebar-collapsed'));$('#toggleSidebar').disabled=['gallery','projects'].includes(route);$('#toggleSidebar').setAttribute('aria-expanded',String(open));$('#toggleSidebar').setAttribute('aria-controls','sidebar');if(!open){clearTimeout(sidebarEnterTimer);$('#sidebar').classList.remove('sidebar-entering');if($('#sidebar').contains(document.activeElement))$('#toggleSidebar').focus();closeConversationPopup()}$('#sidebar').inert=!open;document.body.classList.toggle('secondary-sidebar-visible',open&&!mobile);return open}
function animateSidebarEntry(){const sidebar=$('#sidebar');clearTimeout(sidebarEnterTimer);sidebar.classList.remove('sidebar-entering');void sidebar.offsetWidth;sidebar.classList.add('sidebar-entering');sidebarEnterTimer=setTimeout(()=>sidebar.classList.remove('sidebar-entering'),750)}
function closeDrawer(){$('#sidebar').classList.remove('show');$('#scrim').classList.remove('show');syncSidebarState()}
window.addEventListener('resize',syncSidebarState);
let conversationOrder='recent';try{if(localStorage.getItem('mist-conversation-order-v2')==='oldest')conversationOrder='oldest';if(localStorage.getItem('mist-sidebar-archived-collapsed')===null)localStorage.setItem('mist-sidebar-archived-collapsed','true')}catch{}
let conversationPopupAnchor=null;
const conversationPopup=$('#conversationPopup');
// Preserve o rótulo legado; novas conversas recebem uma data real de criação.
chats.forEach(c=>{if(!c.createdLabel)c.createdLabel=c.date});
function createdTime(c){if(!c.createdAt)return c.createdLabel||c.date;const minutes=Math.max(0,Math.floor((Date.now()-c.createdAt)/60000));if(minutes<1)return 'Criada agora';if(minutes<60)return 'Criada há '+minutes+' min';if(minutes<1440)return 'Criada há '+Math.floor(minutes/60)+' h';return 'Criada em '+new Date(c.createdAt).toLocaleDateString('pt-BR')}
function closeConversationPopup(){conversationPopup.hidden=true;conversationPopupAnchor?.setAttribute('aria-expanded','false');conversationPopupAnchor=null}
function conversationActionIcon(label){
 if(/Renomear|Personalizar/.test(label))return 'm16 3 5 5-12 12-6 1 1-6L16 3ZM13 6l5 5';
 if(/Restaurar/.test(label))return 'M4 9v11h16V9M3 4h18v5H3zM12 17v-6m-3 3 3-3 3 3';
 if(/Arquivar/.test(label))return 'M4 9v11h16V9M3 4h18v5H3zM12 11v6m-3-3 3 3 3-3';
 if(/Exportar|Baixar/.test(label))return 'M12 3v12m-4-4 4 4 4-4M4 16v5h16v-5';
 if(/Remover/.test(label))return 'M4 5h10v14H4zM10 12h11m-4-4 4 4-4 4';
 if(/Nova|Novo/.test(label))return 'M12 4v16M4 12h16';
 return 'M3 7V5h7l2 3h9v12H3V7ZM8 14h8m-3-3 3 3-3 3';
}
function openConversationPopup(anchor,options){if(conversationPopupAnchor===anchor&&!conversationPopup.hidden){closeConversationPopup();return}closeConversationPopup();conversationPopup.replaceChildren();for(const option of options){const button=document.createElement('button');button.type='button';const icon=document.createElementNS('http://www.w3.org/2000/svg','svg');icon.setAttribute('viewBox','0 0 24 24');icon.setAttribute('aria-hidden','true');icon.innerHTML='<path d="'+conversationActionIcon(option.label)+'" fill="none" stroke="currentColor" stroke-width="1.6" stroke-linecap="round" stroke-linejoin="round"/>';const text=document.createElement('span');text.textContent=option.label;button.append(icon,text);button.onclick=()=>{closeConversationPopup();option.action()};conversationPopup.append(button)}conversationPopupAnchor=anchor;anchor.setAttribute('aria-expanded','true');conversationPopup.hidden=false;const rect=anchor.getBoundingClientRect();const width=conversationPopup.offsetWidth;conversationPopup.style.left=Math.max(8,Math.min(rect.right-width,innerWidth-width-8))+'px';const height=conversationPopup.offsetHeight;conversationPopup.style.top=Math.max(8,rect.bottom+height+8>innerHeight?rect.top-height-6:rect.bottom+6)+'px';conversationPopup.querySelector('button')?.focus()}
function conversationActivity(chat,index=0){const sent=chat.messages?.at(-1)?.sentAt;const timestamp=typeof sent==='number'?sent:Date.parse(sent);return Number.isFinite(timestamp)?timestamp:Number(chat.createdAt)||-index}
let sidebarSearchFrame=null,sidebarSearchMode=false,sidebarSearchComposing=false;
function archiveConversation(chat){if(chat.archivedAt)delete chat.archivedAt;else chat.archivedAt=Date.now();persist();renderChatList();renderProjectDetailChats()}
function renderChatList(options={}){
 const list=$('#chatList'),archived=$('#archivedSidebarList');list.replaceChildren();archived.replaceChildren();
 const reveal=options.animate||!list.dataset.loaded;for(const panel of [list,archived]){panel.setAttribute('aria-busy','true');panel.dataset.state='loading'}
 const projectIds=new Set(workspaceProjects.map(project=>project.id));
 const ordered=chats.map((c,index)=>({c,index}))
  .filter(({c})=>hasConversationContent(c)&&(c.archivedAt||!projectIds.has(c.projectId)))
  .sort((a,b)=>(conversationOrder==='oldest'?1:-1)*(conversationActivity(a.c,a.index)-conversationActivity(b.c,b.index)));
 for(const [rowIndex,{c}] of ordered.entries()){
  const row=document.createElement('div');row.className='chat-row'+(c.id===selected?' selected':'');row.dataset.chatId=c.id;
  const button=document.createElement('button');button.className='chat-item'+(c.id===selected?' active':'');button.type='button';button.innerHTML=`<span class="chat-name">${escapeHTML(c.title)}</span><span class="date chat-created-info">${escapeHTML(conversationCreatedInfo(c))}</span>`;button.onclick=()=>openProjectConversation(c);button.setAttribute('aria-label',c.title);
  const actions=document.createElement('div');actions.className='chat-row-actions';
  const more=document.createElement('button');more.type='button';more.className='chat-action';more.setAttribute('aria-label','Opções de '+c.title);more.setAttribute('aria-expanded','false');more.innerHTML='<svg aria-hidden="true" viewBox="0 0 24 24"><use href="#i-more"></use></svg>';more.onclick=()=>openConversationPopup(more,chatMenuOptions(c));
  row.oncontextmenu=event=>{event.preventDefault();openConversationPopup(more,chatMenuOptions(c))};actions.append(more);row.append(button,actions);if(reveal&&projectMotionEnabled()){row.classList.add('chat-row-arriving');row.style.setProperty('--chat-arrival-delay',Math.min(rowIndex,8)*18+'ms');row.addEventListener('animationend',event=>{if(event.target===row)row.classList.remove('chat-row-arriving')})}(c.archivedAt?archived:list).append(row);
 }
 for(const [target,text] of [[list,'Nenhuma conversa recente.'],[archived,'Nenhuma conversa arquivada.']])if(!target.children.length){const empty=document.createElement('p');empty.className='chat-empty';empty.textContent=text;target.append(empty)}
 syncLibraryHeading('archived',true);renderSidebarProjects();requestAnimationFrame(()=>{for(const panel of [list,archived]){panel.setAttribute('aria-busy','false');panel.dataset.state='ready';panel.dataset.loaded='true'}});
}
function setConversationOrder(value){
 conversationOrder=value;try{localStorage.setItem('mist-conversation-order-v2',value)}catch{}
 $('#sortRecentConversations').setAttribute('aria-pressed',String(value==='recent'));$('#sortOldestConversations').setAttribute('aria-pressed',String(value==='oldest'));renderChatList({animate:true});
}

let conversationsCollapsed=false;
try{conversationsCollapsed=localStorage.getItem('mist-conversations-collapsed')==='true'}catch{}
function applyConversationCollapse(){const button=$('#conversationSort'),panel=$('#conversationCollapse');button.setAttribute('aria-expanded',String(!conversationsCollapsed));button.setAttribute('aria-label',conversationsCollapsed?'Mostrar recentes':'Ocultar recentes');panel.classList.toggle('is-collapsed',conversationsCollapsed);panel.inert=conversationsCollapsed;panel.setAttribute('aria-hidden',String(conversationsCollapsed))}
$('#conversationSort').onclick=()=>{closeConversationPopup();conversationsCollapsed=!conversationsCollapsed;applyConversationCollapse();try{localStorage.setItem('mist-conversations-collapsed',String(conversationsCollapsed))}catch{}};
applyConversationCollapse();
$('#sortRecentConversations').onclick=()=>setConversationOrder('recent');$('#sortOldestConversations').onclick=()=>setConversationOrder('oldest');
$('#sortRecentConversations').setAttribute('aria-pressed',String(conversationOrder==='recent'));$('#sortOldestConversations').setAttribute('aria-pressed',String(conversationOrder==='oldest'));

document.addEventListener('click',e=>{if(!conversationPopup.contains(e.target)&&!conversationPopupAnchor?.contains(e.target)&&!e.target.closest('.chat-row-actions,.conversation-heading'))closeConversationPopup()});
document.addEventListener('keydown',e=>{if(e.key==='Escape'&&!conversationPopup.hidden){const anchor=conversationPopupAnchor;closeConversationPopup();anchor?.focus()}});
window.addEventListener('resize',closeConversationPopup);$('#chatList').addEventListener('scroll',closeConversationPopup);
function messageSentTime(msg){if(!Number.isFinite(msg.sentAt))return '';const date=new Date(msg.sentAt);if(Number.isNaN(date.getTime()))return '';const label=date.toLocaleTimeString('pt-BR',{hour:'2-digit',minute:'2-digit'});const full=date.toLocaleString('pt-BR');return `<time class="message-sent-time" datetime="${date.toISOString()}" title="Enviada em ${escapeHTML(full)}">${label}</time>`}
const reactionTimers=new WeakMap();
let activeResponseSpeech=null;
function stopResponseSpeech(){
 if(!activeResponseSpeech)return;
 const {button}=activeResponseSpeech;
 activeResponseSpeech=null;
 button.setAttribute('aria-pressed','false');
 button.setAttribute('aria-label','Ler em voz alta');
 button.title='Ler em voz alta';
 window.speechSynthesis.cancel();
}
function readResponse(button,text){
 if(activeResponseSpeech?.button===button){
  stopResponseSpeech();
  playReaction(button,'reaction-read-stop');
  return;
 }
 stopResponseSpeech();
 const utterance=new SpeechSynthesisUtterance(text);
 utterance.lang='pt-BR';
 activeResponseSpeech={button,utterance};
 button.setAttribute('aria-pressed','true');
 button.setAttribute('aria-label','Parar leitura');
 button.title='Parar leitura';
 const finish=()=>{if(activeResponseSpeech?.utterance===utterance)stopResponseSpeech()};
 utterance.onend=finish;
 utterance.onerror=()=>{
  if(activeResponseSpeech?.utterance!==utterance)return;
  finish();notify('Não foi possível ler a resposta em voz alta.');
 };
 try{
  window.speechSynthesis.speak(utterance);
  playReaction(button,'reaction-read');
 }catch{utterance.onerror()}
}
window.addEventListener('pagehide',stopResponseSpeech);
function playReaction(element,name){const previous=reactionTimers.get(element);if(previous){clearTimeout(previous.timer);element.classList.remove(previous.name)}element.classList.remove(name);void element.offsetWidth;element.classList.add(name);const timer=setTimeout(()=>{element.classList.remove(name);reactionTimers.delete(element)},900);reactionTimers.set(element,{name,timer})}
function wireResponseActions(element,msg){
 const reply=element.querySelector('.response-reply');
 reply.onclick=()=>reply.dispatchEvent(new CustomEvent('mist:reply-response',{bubbles:true,detail:msg}));
 const retry=element.querySelector('.response-retry');
 retry.onclick=()=>{
  playReaction(retry,'reaction-retry');
  retry.dispatchEvent(new CustomEvent('mist:retry-response',{bubbles:true,detail:msg}));
 };
 const read=element.querySelector('.response-read');
 read.disabled=!window.speechSynthesis||typeof SpeechSynthesisUtterance!=='function';
 if(read.disabled)read.title='Leitura em voz alta indisponível neste navegador';
 else read.onclick=()=>readResponse(read,msg.text);
 const copy=element.querySelector('.response-copy');let copyResetTimer;copy.onclick=async()=>{let copied=false;try{await navigator.clipboard.writeText(msg.text);copied=true}catch{const field=document.createElement('textarea');field.value=msg.text;field.setAttribute('readonly','');Object.assign(field.style,{position:'fixed',top:'-9999px',opacity:'0'});const focused=document.activeElement;document.body.append(field);field.select();try{copied=document.execCommand('copy')}catch{}field.remove();focused?.focus()}if(!copied){notify('Não foi possível copiar a resposta.');return}copy.setAttribute('aria-label','Resposta copiada');copy.title='Copiado';reactMascot(element,'cat');copy.querySelector('use').setAttribute('href','#i-response-copied');playReaction(copy,'reaction-copied');clearTimeout(copyResetTimer);copyResetTimer=setTimeout(()=>{if(copy.isConnected){copy.setAttribute('aria-label','Copiar resposta');copy.title='Copiar resposta';copy.querySelector('use').setAttribute('href','#i-response-copy')}},1600)};

 const buttons=Array.from(element.querySelectorAll('[data-feedback]'));
 function updateFeedback(){buttons.forEach(button=>button.setAttribute('aria-pressed',String(msg.feedback===button.dataset.feedback)))}
 for(const button of buttons){
  button.onclick=()=>{
   const feedback=button.dataset.feedback;
   msg.feedback=msg.feedback===feedback?null:feedback;
   persist();updateFeedback();
   playReaction(button,feedback==='like'?'reaction-like':'reaction-dislike');
   const mascot=element.querySelector('.chat-mascot');
   if(mascot&&msg.feedback){
    playReaction(mascot,feedback==='like'?'mascot-pleased':'mascot-attentive');
    reactMascot(element,feedback==='like'?'happy':'calm');
   }
  };
 }
 updateFeedback();
}
let chatSwitchAnimation=null;
function animateConversationSwitch(empty){chatSwitchAnimation?.cancel();chatSwitchAnimation=null;if(!projectMotionEnabled())return;const target=empty?$('#intro'):$('#messageList');if(!target.animate)return;chatSwitchAnimation=target.animate([{opacity:.35,transform:'translateY(4px)'},{opacity:1,transform:'translateY(0)'}],{duration:185,easing:'cubic-bezier(.2,.7,.25,1)'});const current=chatSwitchAnimation;current.finished.catch(()=>{}).then(()=>{if(chatSwitchAnimation===current)chatSwitchAnimation=null})}
function responseMetrics(msg){
 const metrics=[
  [msg.metrics?.totalMs,1000,'S','Tempo total da resposta'],
  [msg.metrics?.tps,1,'TPS','Tokens por segundo'],
  [msg.metrics?.ttftMs,1000,'S TTFT','Tempo até o primeiro token']
 ];
 return metrics.map(([value,scale,suffix,description])=>{
  const formatted=Number.isFinite(value)&&value>=0?(value/scale).toFixed(2):'—';
  return `<span title="${description}">${formatted} ${suffix}</span>`;
 }).join('');
}
function responseButton(className,label,icon,attributes=''){
 return `<button class="response-action ${className}" type="button" aria-label="${label}" title="${label}" ${attributes}><svg aria-hidden="true" viewBox="0 0 24 24"><use href="#i-${icon}"></use></svg></button>`;
}
const responseProgressPhrases=[
 ['Pensando','Trabalhou por'],
 ['Organizando a resposta','Organizou a resposta em'],
 ['Preparando a resposta','Preparou a resposta em'],
 ['Reconsiderando','Reformulou a resposta em']
];
function createResponseProgress(label,steps){
 const details=document.createElement('details');
 details.className='mist-response-progress';
 details.innerHTML='<summary><span class="v2-response-label"></span><span class="mist-response-duration"></span><svg aria-hidden="true" viewBox="0 0 24 24"><use href="#i-chevron"></use></svg></summary><div class="mist-response-expand"><ol class="mist-response-steps"></ol></div>';
 details.querySelector('.v2-response-label').textContent=label;
 const list=details.querySelector('.mist-response-steps');
 for(const step of steps){
  const item=document.createElement('li');
  if(typeof step==='string')item.textContent=step;
  else{
   item.innerHTML='<details class="mist-response-step"><summary><svg class="mist-response-step-icon" aria-hidden="true" viewBox="0 0 24 24"><use></use></svg><span></span><svg class="mist-response-step-chevron" aria-hidden="true" viewBox="0 0 24 24"><use href="#i-chevron"></use></svg></summary><div class="mist-response-expand"><p></p></div></details>';
   item.querySelector('.mist-response-step-icon use').setAttribute('href','#i-'+step.icon);
   item.querySelector('summary span').textContent=step.label;
   item.querySelector('p').textContent=step.description;
   animateResponseDisclosure(item.firstElementChild);
  }
  list.append(item);
 }
 return details;
}
function animateResponseDisclosure(details){
 const summary=details.firstElementChild,content=summary.nextElementSibling;
 let animation=null;
 summary.addEventListener('click',event=>{
  if(event.defaultPrevented)return;
  event.preventDefault();
  const opening=!details.open||details.hasAttribute('data-closing');
  const start=details.open?content.getBoundingClientRect().height:0;
  animation?.cancel();
  animation=null;
  if(!projectMotionEnabled()||!content.animate){
   details.open=opening;
   details.removeAttribute('data-closing');
   return;
  }
  if(opening)details.open=true;
  details.toggleAttribute('data-closing',!opening);
  const end=opening?content.getBoundingClientRect().height:0;
  const current=animation=content.animate(
   [{height:start+'px',overflow:'clip'},{height:end+'px',overflow:'clip'}],
   {duration:240,easing:'cubic-bezier(.25,.7,.25,1)',fill:'both'}
  );
  current.finished.then(()=>{
   if(animation!==current)return;
   details.open=opening;
   details.removeAttribute('data-closing');
   current.cancel();
   animation=null;
  },()=>{});
 });
}
function formatCompletedResponseDuration(milliseconds){
 const seconds=Math.floor(milliseconds/1000);
 if(seconds<1)return 'menos de 1 s';
 if(seconds<60)return seconds+' s';
 const minutes=Math.floor(seconds/60);
 return minutes+' min'+(seconds%60?' '+seconds%60+' s':'');
}
function renderMessage(msg,options){
 const node=document.createElement('div');
 node.className='message '+msg.role;
 if(msg.role==='user'){
  node.innerHTML=`<div class="text">${escapeHTML(msg.text).replace(/\n/g,'<br>')}</div>`;
  if(typeof msg.replyQuote==='string'&&msg.replyQuote.trim()){
   const quote=document.createElement('blockquote');
   quote.className='mist-message-quote';
   quote.setAttribute('aria-label','Trecho da Mist');
   quote.textContent=msg.replyQuote;
   node.querySelector('.text').prepend(quote);
  }
  if(options.animateUser){
   node.classList.add('message-arriving');
   node.style.setProperty('--message-delay',(options.delay||0)+'ms');
   node.querySelector('.text').addEventListener('animationend',()=>node.classList.remove('message-arriving'),{once:true});
  }
  return node;
 }
 const prose=escapeHTML(msg.text).split(/\n\n+/).map(paragraph=>`<p>${paragraph.replace(/\n/g,'<br>')}</p>`).join('');
 node.innerHTML=`<div class="assistant-content"><div class="text assistant-prose">${prose}</div>
  <div class="response-actions">
   <div class="response-controls" role="group" aria-label="Ações da resposta">
    ${messageSentTime(msg)}
    ${responseButton('response-copy','Copiar resposta','response-copy')}
    ${responseButton('','Gostei','response-like','data-feedback="like" aria-pressed="false"')}
    ${responseButton('','Não gostei','response-dislike','data-feedback="dislike" aria-pressed="false"')}
    ${responseButton('response-retry','Tentar novamente','response-retry')}
    ${responseButton('response-read','Ler em voz alta','response-speaker','aria-pressed="false"')}
    ${responseButton('response-reply','Responder','response-reply')}
   </div>
   <div class="response-metrics" role="group" aria-label="Métricas da resposta">${responseMetrics(msg)}</div>
  </div></div>`;
 if(msg.demonstration&&Number.isFinite(msg.metrics?.totalMs)){
  const [,completed]=(Number.isInteger(msg.progressVariant)?responseProgressPhrases[msg.progressVariant]:null)||responseProgressPhrases[0];
  const progress=createResponseProgress(completed+' '+formatCompletedResponseDuration(msg.metrics.totalMs),[
   {icon:'chat',label:'Pedido recebido',description:'O pedido foi registrado nesta conversa.'},
   {icon:'response-copied',label:'Resposta preparada',description:'A Mist preparou a resposta de demonstração no navegador.'}
  ]);
  progress.querySelector('.mist-response-duration').hidden=true;
  progress.open=!!options.openProgress;
  animateResponseDisclosure(progress);
  node.querySelector('.assistant-content').prepend(progress);
 }
 wireResponseActions(node,msg);
 if(options.animateAssistant&&projectMotionEnabled()){
  node.classList.add('assistant-arriving');
  const content=node.querySelector('.assistant-content');
  content.addEventListener('animationend',function finish(event){
   if(event.target!==content)return;
   node.classList.remove('assistant-arriving');
   content.removeEventListener('animationend',finish);
  });
 }
 return node;
}
function renderMessages(options={}){
 const conv=chats.find(chat=>chat.id===selected)||chats[0];
 if(!conv)return;
 const list=$('#messageList'),scroll=$('#chatScroll');
 const switching=!!list.dataset.conversation&&list.dataset.conversation!==conv.id;
 const following=scroll.scrollHeight-scroll.scrollTop-scroll.clientHeight<140;
 if(list.dataset.conversation!==conv.id||list.children.length>conv.messages.length){
  stopResponseSpeech();list.replaceChildren();list.dataset.conversation=conv.id;
 }
 const empty=conv.messages.length===0;
 $('.view[data-view="chat"]').classList.toggle('is-empty',empty);
 $('#intro').hidden=!empty;list.hidden=empty;
 $('#message').placeholder=empty?'O que está passando pela sua cabeça?':'Escreva o que está pensando...';
 const replaced=list.children[options.replaceIndex];
 if(replaced){
  const retryFocused=document.activeElement===replaced.querySelector('.response-retry');
  if(replaced.contains(activeResponseSpeech?.button))stopResponseSpeech();
  const replacement=renderMessage(conv.messages[options.replaceIndex],options);
  replaced.replaceWith(replacement);
  if(retryFocused)replacement.querySelector('.response-retry').focus({preventScroll:true});
 }
 for(const msg of conv.messages.slice(list.children.length))list.append(renderMessage(msg,options));
 syncLatestMessageMascot(list,options.animateAssistant);
 requestAnimationFrame(()=>{
  if(selected!==conv.id)return;
  if(empty||switching||following||options.animateUser)scroll.scrollTop=empty?0:scroll.scrollHeight;
  if(switching)animateConversationSwitch(empty);
 });
}
function syncLatestMessageMascot(list,animate){
 const latest=Array.from(list.querySelectorAll('.message.assistant')).at(-1);
 const previous=list.querySelector('.latest-assistant');
 if(!latest||latest===previous)return;
 const mascot=previous?.querySelector('.chat-mascot')||$('#mascotTemplate').content.firstElementChild.cloneNode(true);
 previous?.classList.remove('latest-assistant');
 latest.classList.add('latest-assistant');
 latest.prepend(mascot);
 wireMascot(latest,animate);
}
function navigate(page){if(page!=='chat')stopResponseSpeech();closeProjectInformation(true);closeProjectConversationActions(true);closeProjectSortMenu();closeMainAppMenu();closeMascotMenu();cancelHomeAnimation();route=page;document.body.classList.toggle('gallery-mode',page==='gallery');document.body.classList.toggle('projects-mode',page==='projects');$('#viewName').textContent=({'chat':'Conversa','memory':'Memórias','settings':'Configurações','coding':'Coding','gallery':'Imagens','creations':'Criações','projects':'Projetos'})[page]||'Conversa';$$('[data-nav]').forEach(b=>{b.classList.toggle('active',b.dataset.nav===page);if(b.classList.contains('rail-btn'))b.setAttribute('aria-current',b.dataset.nav===page?'page':'false')});$$('.view').forEach(v=>v.classList.toggle('active',v.dataset.view===page));syncContextSidebar();closeComposerMenus();closeConversationPopup();closeDrawer();syncRailSelection();syncProjectRows();recordAppNavigation()}
$$('[data-nav]').forEach(btn=>btn.addEventListener('click',()=>{if(btn.dataset.nav==='projects')selectedProjectId=null;navigate(btn.dataset.nav)}));
$('#toggleSidebar').onclick=()=>{if(['gallery','projects'].includes(route))return;if(window.matchMedia('(max-width:700px)').matches){$('#sidebar').classList.toggle('show');$('#scrim').classList.toggle('show')}else{document.body.classList.toggle('sidebar-collapsed')}if(syncSidebarState())animateSidebarEntry();if(!$('#mainAppMenu').hidden){closeMainAppMenu();$('#mainMenuToggle').focus({preventScroll:true})} };$('#scrim').onclick=closeDrawer;

window.addEventListener('keydown',e=>{if((e.ctrlKey||e.metaKey)&&e.key.toLowerCase()==='b'){e.preventDefault();$('#toggleSidebar').click()}});

function startConversationDraft(projectId=null){
 clearSidebarSearch(false);
 const draft=chats.find(chat=>!hasConversationContent(chat)&&(chat.projectId||null)===projectId)||makeConversationDraft(projectId);
 chats=chats.filter(hasConversationContent);chats.unshift(draft);selected=draft.id;
 persist();renderChatList();renderMessages();navigate('chat');closeDrawer();$('#message').focus({preventScroll:true});
}
$('#newChat').onclick=()=>startConversationDraft();

$('#message').addEventListener('input',()=>{$('#send').disabled=!$('#message').value.trim()});
$('#message').addEventListener('keydown',e=>{if(e.key==='Enter'&&!e.shiftKey&&!e.isComposing&&document.body.dataset.enterSend!=='off'){e.preventDefault();if($('#message').value.trim())$('#composer').requestSubmit()}});

// Transição de boas-vindas para conversa, sem atrasar o envio.
let homeTransitionAnimations=[],homeTitleGhost=null;
function cancelHomeAnimation(){homeTransitionAnimations.forEach(animation=>animation.cancel());homeTransitionAnimations=[];homeTitleGhost?.remove();homeTitleGhost=null}
function captureHomeAnimation(){
 if(!$('.view[data-view="chat"]').classList.contains('is-empty')||document.body.dataset.motion==='off'||matchMedia('(prefers-reduced-motion:reduce)').matches||!Element.prototype.animate)return null;
 const wrapper=$('.view[data-view="chat"] .composer-wrap'),heading=$('#intro h1'),rect=heading.getBoundingClientRect(),style=getComputedStyle(heading),ghost=heading.cloneNode(true);
 ghost.className='home-title-ghost';ghost.setAttribute('aria-hidden','true');
 for(const property of ['font-family','font-size','font-weight','font-style','line-height','letter-spacing','color','text-align'])ghost.style.setProperty(property,style.getPropertyValue(property));
 Object.assign(ghost.style,{position:'fixed',left:rect.left+'px',top:rect.top+'px',width:rect.width+'px',height:rect.height+'px',margin:'0',padding:'0',pointerEvents:'none',zIndex:'30'});
 const sourceEm=heading.querySelector('em'),ghostEm=ghost.querySelector('em');if(sourceEm&&ghostEm){const emStyle=getComputedStyle(sourceEm);for(const property of ['color','font-style','font-weight'])ghostEm.style.setProperty(property,emStyle.getPropertyValue(property))}
 const walker=document.createTreeWalker(ghost,NodeFilter.SHOW_TEXT),texts=[];while(walker.nextNode())texts.push(walker.currentNode);
 for(const text of texts){const fragment=document.createDocumentFragment();for(const char of text.textContent){const span=document.createElement('span');span.textContent=char;span.className='home-exit-letter';fragment.append(span)}text.replaceWith(fragment)}
 const wrapperStyle=getComputedStyle(wrapper);
 return {ghost,rect:wrapper.getBoundingClientRect(),padding:['paddingTop','paddingRight','paddingBottom','paddingLeft'].map(k=>wrapperStyle[k])};
}
function animateHomeToChat(snapshot){
 if(!snapshot)return;cancelHomeAnimation();homeTitleGhost=snapshot.ghost;document.body.append(homeTitleGhost);
 const ghost=homeTitleGhost;

 ghost.querySelectorAll('.home-exit-letter').forEach((letter,index)=>{const animation=letter.animate([{opacity:1,transform:'translateY(0)'},{opacity:0,transform:'translateY(-4px)'}],{duration:440,delay:Math.min(index*5,110),easing:'cubic-bezier(.4,0,.2,1)',fill:'forwards'});homeTransitionAnimations.push(animation)});
 const wrapper=$('.view[data-view="chat"] .composer-wrap'),end=wrapper.getBoundingClientRect(),style=getComputedStyle(wrapper);
 homeTransitionAnimations.push(wrapper.animate([{transform:`translate(${snapshot.rect.left-end.left}px,${snapshot.rect.top-end.top}px)`,width:snapshot.rect.width+'px',paddingTop:snapshot.padding[0],paddingRight:snapshot.padding[1],paddingBottom:snapshot.padding[2],paddingLeft:snapshot.padding[3]},{transform:'translate(0,0)',width:end.width+'px',paddingTop:style.paddingTop,paddingRight:style.paddingRight,paddingBottom:style.paddingBottom,paddingLeft:style.paddingLeft}],{duration:780,delay:40,easing:'cubic-bezier(.22,.61,.36,1)',fill:'backwards'}));

 const current=homeTransitionAnimations;Promise.all(current.map(animation=>animation.finished.catch(()=>{}))).then(()=>{ghost.remove();if(homeTitleGhost===ghost){homeTitleGhost=null;homeTransitionAnimations=[]}});
}
window.addEventListener('resize',cancelHomeAnimation);

let prefs={theme:'dark',blur:22,motion:true};try{prefs={...prefs,...JSON.parse(localStorage.getItem(prefKey)||'{}')}}catch{}function savePrefs(){try{localStorage.setItem(prefKey,JSON.stringify(prefs))}catch{}}
function applyPrefs(){if(!['dark','light','starry'].includes(prefs.theme))prefs.theme='dark';document.body.dataset.theme=prefs.theme;document.documentElement.style.colorScheme=prefs.theme==='light'?'light':'dark';document.body.dataset.motion=prefs.motion?'on':'off';document.documentElement.style.setProperty('--blur',prefs.blur+'px');document.documentElement.style.setProperty('--anim',prefs.motion?'220ms':'0ms');$('#blurSlider').value=prefs.blur;$('#blurLabel').textContent=prefs.blur+' px';$$('[data-theme-choice]').forEach(button=>{const active=button.dataset.themeChoice===prefs.theme;button.classList.toggle('on',active);button.setAttribute('aria-pressed',String(active))});$('#motionOn').classList.toggle('on',prefs.motion);$('#motionOff').classList.toggle('on',!prefs.motion)}
function setTheme(theme){if(!['dark','light','starry'].includes(theme))return;prefs.theme=theme;savePrefs();applyPrefs()}
function nextThemeId(){const themes=['dark','light','starry'];return themes[(themes.indexOf(prefs.theme)+1)%themes.length]}
$$('[data-theme-choice]').forEach(button=>button.onclick=()=>setTheme(button.dataset.themeChoice));$('#blurSlider').oninput=e=>{prefs.blur=+e.target.value;savePrefs();applyPrefs()};$('#motionOn').onclick=()=>{prefs.motion=true;savePrefs();applyPrefs()};$('#motionOff').onclick=()=>{prefs.motion=false;savePrefs();applyPrefs()};

// Controles locais da caixa de mensagem.
const modelToggle=$('#modelToggle'),modelMenu=$('#modelMenu');
const composer=$('#composer'),quickTray=$('.mist-composer-tray');
const trayDock=$('.mist-composer-tray-dock');
const trayItems=$('#mistQuickTrayItems');
const trayGroups=Array.from(trayItems.children);
const toolLevelNames=['Básico','Intermediário','Avançado'];
const composerModeButtons=$$('.mist-tray-center [data-tool]');
if(window.MistDesktop){
 for(const button of trayItems.querySelectorAll('[data-tool], #planningToggle, #goalToggle')){
  const label=button.getAttribute('aria-label');
  button.setAttribute('aria-label',label+' (prévia)');
  button.title='Prévia do compositor. O chat envia apenas texto.';
  const caption=button.querySelector('.mist-tray-label');
  if(caption)caption.textContent+=' (prévia)';
 }
}
const levelMenus=new Map();
for(const trigger of composerModeButtons.filter(button=>button.hasAttribute('aria-controls'))){
 const panel=$('#toolLevelTemplate').content.firstElementChild.cloneNode(true);
 const label=trigger.getAttribute('aria-label');
 panel.id=trigger.getAttribute('aria-controls');
 panel.setAttribute('aria-label',label);
 const range=panel.querySelector('input');
 range.setAttribute('aria-label','Nível de '+label.toLocaleLowerCase('pt-BR'));
 panel.querySelector('[data-disable-level]').setAttribute('aria-label','Desativar '+label.toLocaleLowerCase('pt-BR'));
 composer.append(panel);
 levelMenus.set(trigger,{panel,range,label,level:2});
}
const composerPanels=$$('.mist-composer-tray button[aria-controls]').map(trigger=>({
 trigger,group:trigger.closest('[data-tray-group]'),menu:document.getElementById(trigger.getAttribute('aria-controls'))
})).filter(({menu})=>menu?.classList.contains('mist-composer-panel'));
for(const {group,menu} of composerPanels)menu.dataset.traySide=group.dataset.trayGroup;
let openTrayPanel=null;
function sizeTraySurface(){
 if(!openTrayPanel)return;
 const tray=quickTray.getBoundingClientRect();
 const panel=openTrayPanel.getBoundingClientRect();
 quickTray.style.setProperty('--tray-surface-left',panel.left-tray.left+'px');
 quickTray.style.setProperty('--tray-surface-right',tray.right-panel.right+'px');
}
if(window.ResizeObserver){
 const observer=new ResizeObserver(sizeTraySurface);
 observer.observe(quickTray);
 for(const {menu} of composerPanels)observer.observe(menu);
}
let trayHover=false,trayTimer=0;
function inComposerControls(node){return node instanceof Node&&(composer.contains(node)||trayDock.contains(node))}
function setTrayExpanded(expanded){
 quickTray.dataset.expanded=String(expanded);
 trayItems.toggleAttribute('inert',!expanded);
 trayItems.setAttribute('aria-hidden',String(!expanded));
}
function syncQuickTray(){
 clearTimeout(trayTimer);
 const expanded=trayHover||inComposerControls(document.activeElement)||composerPanels.some(({menu})=>!menu.hidden);
 if(expanded)setTrayExpanded(true);
 else trayTimer=setTimeout(()=>setTrayExpanded(false),520);
}
for(const surface of [composer,quickTray]){
 surface.addEventListener('pointerenter',event=>{
  if(event.pointerType==='touch')return;
  trayHover=true;syncQuickTray();
 });
}
for(const surface of [composer,trayDock]){
 surface.addEventListener('pointerleave',event=>{
  if(event.pointerType==='touch'||inComposerControls(event.relatedTarget))return;
  trayHover=false;
  syncQuickTray();
 });
}
document.addEventListener('focusin',syncQuickTray);
document.addEventListener('focusout',event=>{
 if(inComposerControls(event.target))requestAnimationFrame(syncQuickTray);
});
function setComposerPanel(panel=null){
 if(composerPanels.every(({menu})=>menu.hidden===(menu!==panel)))return;
 const openTrayGroup=composerPanels.find(({menu})=>menu===panel)?.group||null;
 openTrayPanel=openTrayGroup?panel:null;
 quickTray.toggleAttribute('data-compact',!!openTrayGroup);
 for(const group of trayGroups)group.inert=!!openTrayGroup&&group!==openTrayGroup;
 for(const {menu,trigger} of composerPanels){
  menu.hidden=menu!==panel;
  menu.inert=menu.hidden;
  trigger.setAttribute('aria-expanded',String(menu===panel));
 }
 if(openTrayPanel)sizeTraySurface();
 else{
  quickTray.style.removeProperty('--tray-surface-left');
  quickTray.style.removeProperty('--tray-surface-right');
 }
 syncQuickTray();
}
function closeComposerMenus(){setComposerPanel()}
const permissionsMenu=$('#permissionsMenu');
const permissionChoices=Array.from(permissionsMenu.querySelectorAll('input[type="radio"]'));
for(const choice of permissionChoices){
 if(choice.value===prefs.composerPermission)choice.checked=true;
 choice.addEventListener('change',()=>{
  if(!choice.checked)return;
  prefs.composerPermission=choice.value;
  savePrefs();
 });
}
$('#permissionsToggle').onclick=()=>{
 if(!permissionsMenu.hidden){closeComposerMenus();return}
 setComposerPanel(permissionsMenu);
 permissionsMenu.querySelector(':checked').focus({preventScroll:true});
};
modelToggle.onclick=()=>setComposerPanel(modelMenu.hidden?modelMenu:null);
document.addEventListener('click',event=>{
 if(inComposerControls(event.target))return;
 closeComposerMenus();
 syncQuickTray();
});
document.addEventListener('keydown',event=>{
 if(event.key!=='Escape')return;
 const open=composerPanels.find(({menu})=>!menu.hidden);
 if(!open)return;
 event.preventDefault();
 closeComposerMenus();
 open.trigger.focus({preventScroll:true});
});
let composerFiles=[],composerMode='',composerPlanning=false;
const planningToggle=$('#planningToggle');
planningToggle.onclick=()=>{
 closeComposerMenus();
 composerPlanning=!composerPlanning;
 syncComposerModes();
};
function syncComposerModes(){
 planningToggle.setAttribute('aria-pressed',String(composerPlanning));
 for(const button of composerModeButtons){
  const active=button.dataset.tool===composerMode;
  button.setAttribute('aria-pressed',String(active));
  const menu=levelMenus.get(button);
  if(menu){
   button.setAttribute('aria-label',active?menu.label+', nível '+toolLevelNames[menu.level-1]:menu.label);
   menu.panel.toggleAttribute('data-level-active',active);
   menu.panel.querySelector('[data-disable-level]').hidden=!active;
  }
 }
}
function updateToolLevel(range){
 const index=Number(range.value)-1;
 range.setAttribute('aria-valuetext',toolLevelNames[index]);
 range.parentElement.dataset.level=range.value;
 range.parentElement.style.setProperty('--tool-level-index',index);
}
function renderComposerExtras(){syncComposerModes();const box=$('#composerExtras');box.replaceChildren();box.hidden=!composerFiles.length;composerFiles.forEach((file,index)=>{const chip=document.createElement('div');chip.className='composer-chip';const label=document.createElement('span');label.textContent=file.name;const remove=document.createElement('button');remove.type='button';remove.setAttribute('aria-label','Remover '+file.name);remove.innerHTML='<svg aria-hidden="true" viewBox="0 0 24 24"><use href="#i-close"></use></svg>';remove.onclick=()=>{composerFiles.splice(index,1);renderComposerExtras()};chip.append(label,remove);box.append(chip)})}
trayItems.querySelector('[data-tool="files"]').onclick=()=>{
 closeComposerMenus();
 $('#filePicker').click();
};
for(const button of composerModeButtons){
 const menu=levelMenus.get(button);
 if(!menu){
  button.onclick=()=>setComposerMode(composerMode===button.dataset.tool?'':button.dataset.tool);
  continue;
 }
 const {panel,range}=menu,disable=panel.querySelector('[data-disable-level]');
 const apply=()=>{
  menu.level=Number(range.value);
  composerMode=button.dataset.tool;
  syncComposerModes();
 };
 let levelPointer=null;
 function previewLevel(event){
  const track=range.getBoundingClientRect();
  const fraction=(event.clientX-track.left)/track.width;
  range.value=Math.min(3,Math.max(1,Math.floor(fraction*3)+1));
 }
 range.addEventListener('pointerdown',event=>{
  if(event.button!==0||levelPointer!==null)return;
  event.preventDefault();
  levelPointer=event.pointerId;
  range.setPointerCapture(event.pointerId);
  range.focus({preventScroll:true});
  previewLevel(event);
 });
 range.addEventListener('pointermove',event=>{
  if(event.pointerId===levelPointer)previewLevel(event);
 });
 range.addEventListener('pointerup',event=>{
  if(event.pointerId!==levelPointer)return;
  levelPointer=null;
  previewLevel(event);
  apply();
 });
 range.addEventListener('lostpointercapture',()=>{
  if(levelPointer===null)return;
  levelPointer=null;
  range.value=menu.level;
 });
 range.addEventListener('change',apply);
 range.addEventListener('click',event=>{if(event.detail===0)apply()});
 disable.onclick=()=>setComposerMode('');
 range.addEventListener('keydown',event=>{
  if(event.key==='Enter'){event.preventDefault();apply()}
 });
 button.onclick=()=>{
  if(!panel.hidden){closeComposerMenus();return;}
  range.value=menu.level;
  setComposerPanel(panel);
  range.focus({preventScroll:true});
 };
}
function setComposerMode(mode){
 closeComposerMenus();
 composerMode=mode;
 syncComposerModes();
 $('#message').focus({preventScroll:true});
}
$('#filePicker').onchange=e=>{composerFiles.push(...Array.from(e.target.files));e.target.value='';renderComposerExtras()};
let chosenModel='Automático';try{chosenModel=localStorage.getItem('mist-selected-model')||chosenModel}catch{}
function setComposerModel(name){if(!$$('[data-model]').some(b=>b.dataset.model===name))name='Automático';const changed=chosenModel!==name;chosenModel=name;$('#modelLabel').textContent=name;if(changed){const label=$('#modelLabel');label.classList.remove('model-label-change');void label.offsetWidth;label.classList.add('model-label-change')}$$('[data-model]').forEach(b=>b.setAttribute('aria-pressed',String(b.dataset.model===name)));try{localStorage.setItem('mist-selected-model',name)}catch{}}
$$('[data-model]').forEach(button=>button.onclick=()=>{setComposerModel(button.dataset.model);closeComposerMenus();$('#message').focus()});setComposerModel(chosenModel);
const SpeechRecognition=window.SpeechRecognition||window.webkitSpeechRecognition;let recognition=null;
function stopVoiceUI(){$('#voiceToggle').setAttribute('aria-pressed','false');$('#voiceToggle').setAttribute('aria-label','Falar mensagem');$('#voiceToggle').title='Falar mensagem'}
$('#voiceToggle').onclick=()=>{closeComposerMenus();if(!SpeechRecognition){notify('A entrada por voz não está disponível neste navegador.');return}if(recognition){recognition.stop();return}const base=$('#message').value;recognition=new SpeechRecognition();recognition.lang='pt-BR';recognition.interimResults=true;recognition.continuous=false;recognition.onresult=e=>{const spoken=Array.from(e.results).map(r=>r[0].transcript).join(' ');$('#message').value=(base+(base?' ':'')+spoken).slice(0,3000);$('#message').dispatchEvent(new Event('input'))};recognition.onend=()=>{recognition=null;stopVoiceUI()};recognition.onerror=e=>{notify(e.error==='not-allowed'?'Permita o microfone para falar sua mensagem.':'Não foi possível ouvir. Tente novamente.');recognition=null;stopVoiceUI()};try{recognition.start();$('#voiceToggle').setAttribute('aria-pressed','true');$('#voiceToggle').setAttribute('aria-label','Parar de ouvir');$('#voiceToggle').title='Parar de ouvir'}catch{recognition=null;stopVoiceUI();notify('Não foi possível iniciar o microfone.')}};


// A navegação lateral acompanha a área ativa.
const categorySelection={settings:'appearance',memory:'all',coding:'html',gallery:'all',creations:'all',projects:'all'};
function syncContextSidebar(){
 $$('[data-sidebar]').forEach(panel=>panel.hidden=panel.dataset.sidebar!==(route==='projects'?'chat':route));
 $$('[data-category-route]').forEach(button=>{const active=categorySelection[button.dataset.categoryRoute]===button.dataset.category;button.classList.toggle('selected',active);if(active)button.setAttribute('aria-current','page');else button.removeAttribute('aria-current')});
 $$('[data-setting-category]').forEach(row=>row.hidden=categorySelection.settings!=='all'&&row.dataset.settingCategory!==categorySelection.settings);
 $$('[data-memory-category]').forEach(tile=>tile.hidden=categorySelection.memory!=='all'&&tile.dataset.memoryCategory!==categorySelection.memory);
 const grid=$('.view[data-view="memory"] .tile-grid');grid.classList.toggle('single-category',categorySelection.memory!=='all');
 if(route==='coding')syncCodeEditor();if(route==='gallery')renderGeneratedGallery();if(route==='creations'||route==='projects')renderWorkspaceCollections();
}
$$('[data-category-route]').forEach(button=>button.onclick=()=>{categorySelection[button.dataset.categoryRoute]=button.dataset.category;syncContextSidebar();const view=$('.view[data-view="'+button.dataset.categoryRoute+'"] .page-scroll');view.scrollTop=0;closeDrawer()});



function normalizeMistFace(face){
 const keep=['auto','calm','happy','cat','wink','surprised','sleepy'];
 const aliases={"needy":"calm","pout":"calm","sad":"calm","angry":"calm","skeptical":"calm","smirk":"wink","playful":"wink","blush":"cat","shy":"cat","squint":"happy","dazzled":"surprised"};
 return keep.includes(face)?face:(aliases[face]||'calm');
}
const mascotFaces=[["auto","Automática"],["calm","Serena"],["happy","Contente"],["cat","Gatinha"],["wink","Piscadinha"],["surprised","Surpresa"],["sleepy","Sonolenta"]];
let chosenMascotFace='auto',mascotMenuAnchor=null,mascotZoomAnimation=null;const mascotFaceTimers=new WeakMap();
try{const saved=localStorage.getItem('mist-mascot-face');if(saved){chosenMascotFace=normalizeMistFace(saved);if(saved!==chosenMascotFace)localStorage.setItem('mist-mascot-face',chosenMascotFace)}}catch{}
function closeMascotMenu(){disarmMascotReset();mascotZoomAnimation?.cancel();mascotZoomAnimation=null;const menu=$('#mascotExpressionMenu');menu.hidden=true;document.body.classList.remove('mascot-studio-open');$('#app').inert=false;$$('.studio-mascot-target').forEach(row=>row.classList.remove('studio-mascot-target'));mascotMenuAnchor?.setAttribute('aria-expanded','false');mascotMenuAnchor=null}
function reactMascot(element,expression){const mascot=$('.mist-floating-companion')||element.querySelector('.chat-mascot');if(!mascot||chosenMascotFace!=='auto')return;mistActivity(mascot,1.12);setTimeout(()=>mistActivity(mascot,1),850);clearTimeout(mascotFaceTimers.get(mascot));mascot.dataset.face=normalizeMistFace(expression);mascotFaceTimers.set(mascot,setTimeout(()=>{if(mascot.isConnected)mascot.dataset.face=chosenMascotFace==='auto'?'calm':chosenMascotFace},2100))}
function showMascotMenu(mascot){petMist(mascot)}
function wireMascot(element,fresh){const mascot=element.querySelector('.chat-mascot');mascot.dataset.face=chosenMascotFace==='auto'?'calm':chosenMascotFace;wireMistTouch(mascot);if(fresh)reactMascot(element,'happy')}
const faceCatalog={"calm":{"name":"Serena","group":"light"},"happy":{"name":"Contente","group":"light"},"cat":{"name":"Gatinha","group":"light"},"wink":{"name":"Piscadinha","group":"light"},"surprised":{"name":"Surpresa","group":"curious"},"sleepy":{"name":"Sonolenta","group":"quiet"}};
let manualMascotFace=chosenMascotFace==='auto'?'calm':chosenMascotFace,faceLibraryFilter='all';
try{const saved=localStorage.getItem('mist-mascot-manual-face');if(saved){manualMascotFace=normalizeMistFace(saved)==='auto'?'calm':normalizeMistFace(saved);if(saved!==manualMascotFace)localStorage.setItem('mist-mascot-manual-face',manualMascotFace)}}catch{}
const panelMascot=document.createElement('div');panelMascot.className='chat-mascot mascot-panel-avatar';panelMascot.setAttribute('aria-hidden','true');panelMascot.innerHTML=$('#mascotTemplate').content.firstElementChild.innerHTML;$('#mascotPanelPreview').append(panelMascot);
function applyMascotChoice(key){key=normalizeMistFace(key);chosenMascotFace=key;if(key!=='auto')manualMascotFace=key;try{localStorage.setItem('mist-mascot-face',key);localStorage.setItem('mist-mascot-manual-face',manualMascotFace)}catch{}$$('#messageList .chat-mascot,.mist-floating-companion').forEach(mascot=>{clearTimeout(mascotFaceTimers.get(mascot));mascot.dataset.face=key==='auto'?'calm':key});refreshFaceOptions()}
function refreshFaceOptions(){
 const auto=chosenMascotFace==='auto',expression=auto?'calm':chosenMascotFace;panelMascot.dataset.face=expression;
 $('#mascotCurrentExpression').textContent=auto?'No ritmo da conversa':faceCatalog[expression].name;
 $('#mascotExpressionDescription').textContent=auto?'A Mist escolhe como reagir.':'Essa carinha fica com ela.';
 $('#mascotAutoToggle').setAttribute('aria-checked',String(auto));
 $$('#mascotFaceLibrary [data-face-choice]').forEach(button=>button.setAttribute('aria-pressed',String(!auto&&button.dataset.faceChoice===chosenMascotFace)));
 $$('#mascotExpressionMenu [data-face-filter]').forEach(button=>button.setAttribute('aria-pressed',String(button.dataset.faceFilter===faceLibraryFilter)));
 let visible=0;$$('#mascotFaceLibrary [data-face-choice]').forEach(button=>{button.hidden=faceLibraryFilter!=='all'&&faceCatalog[button.dataset.faceChoice].group!==faceLibraryFilter;if(!button.hidden)visible++});const count=$('#mascotFaceCount');if(count)count.textContent=visible+' expressões';
}
for(const [key,label] of mascotFaces){if(key==='auto')continue;const button=document.createElement('button');button.type='button';button.className='mascot-face-card';button.dataset.faceChoice=key;button.setAttribute('aria-label',faceCatalog[key].name);button.title=label===faceCatalog[key].name?label:faceCatalog[key].name+' · '+label;
 const portrait=document.createElement('span');portrait.className='face-card-portrait';portrait.setAttribute('aria-hidden','true');const core=$('#mascotTemplate').content.querySelector('.mascot-core').cloneNode(true);core.className='face-card-core';portrait.append(core);$('#mascotTemplate').content.querySelectorAll('.mascot-themed-core').forEach(skin=>portrait.append(skin.cloneNode(true)));
 const svg=document.createElementNS('http://www.w3.org/2000/svg','svg');svg.setAttribute('viewBox','0 0 100 100');svg.classList.add('face-card-expression');const face=$('#mascotTemplate').content.querySelector('[data-expression="'+key+'"]').cloneNode(true);face.removeAttribute('class');svg.append(face);portrait.append(svg);
 const name=document.createElement('span');name.className='face-card-name';name.textContent=faceCatalog[key].name;button.append(portrait,name);button.onclick=()=>applyMascotChoice(key);$('#mascotFaceLibrary').append(button)}
$('#mascotAutoToggle').onclick=()=>applyMascotChoice(chosenMascotFace==='auto'?manualMascotFace:'auto');
$$('[data-face-filter]').forEach(button=>button.onclick=()=>{faceLibraryFilter=button.dataset.faceFilter;refreshFaceOptions()});
$('#mascotStudioDone').onclick=()=>{const anchor=mascotMenuAnchor;closeMascotMenu();anchor?.focus()};refreshFaceOptions();
let mascotAppearance={fog:100,tone:'original',motion:true};
try{const saved=JSON.parse(localStorage.getItem('mist-mascot-appearance')||'{}');if(Number.isFinite(saved.fog))mascotAppearance.fog=Math.max(0,Math.min(100,saved.fog));if(['original','mist','rain'].includes(saved.tone))mascotAppearance.tone=saved.tone;if(typeof saved.motion==='boolean')mascotAppearance.motion=saved.motion}catch{}
function applyMascotAppearance(){document.documentElement.style.setProperty('--mascot-fog-strength',mascotAppearance.fog/100);const tones={original:'.7',mist:'.28',rain:'.48'};document.documentElement.style.setProperty('--mascot-saturation',tones[mascotAppearance.tone]);document.body.dataset.mascotMotion=mascotAppearance.motion?'on':'off';document.body.dataset.mascotTone=mascotAppearance.tone;$('#mascotFogIntensity').value=mascotAppearance.fog;$('#mascotFogValue').textContent=mascotAppearance.fog+'%';$('#mascotMotionToggle').setAttribute('aria-checked',String(mascotAppearance.motion));$$('[data-mascot-tone]').forEach(button=>button.setAttribute('aria-pressed',String(button.dataset.mascotTone===mascotAppearance.tone)));try{localStorage.setItem('mist-mascot-appearance',JSON.stringify(mascotAppearance))}catch{}}
$('#mascotFogIntensity').oninput=event=>{mascotAppearance.fog=Number(event.target.value);applyMascotAppearance()};$$('[data-mascot-tone]').forEach(button=>button.onclick=()=>{mascotAppearance.tone=button.dataset.mascotTone;applyMascotAppearance()});$('#mascotMotionToggle').onclick=()=>{mascotAppearance.motion=!mascotAppearance.motion;applyMascotAppearance()};applyMascotAppearance();
let mascotResetArmed=false,mascotResetTimer;
function disarmMascotReset(){clearTimeout(mascotResetTimer);mascotResetArmed=false;const button=$('#mascotStudioReset');button.removeAttribute('data-confirm');button.querySelector('span').textContent='Redefinir';button.querySelector('use').setAttribute('href','#i-studio-reset');button.setAttribute('aria-label','Redefinir a personalização');$('#mascotResetStatus').textContent=''}
$('#mascotStudioReset').onclick=()=>{if(!mascotResetArmed){mascotResetArmed=true;const button=$('#mascotStudioReset');button.dataset.confirm='true';button.querySelector('span').textContent='Confirmar';button.querySelector('use').setAttribute('href','#i-studio-confirm');button.setAttribute('aria-label','Confirmar redefinição da personalização');$('#mascotResetStatus').textContent='Clique novamente em Confirmar para redefinir.';clearTimeout(mascotResetTimer);mascotResetTimer=setTimeout(disarmMascotReset,6000);return}disarmMascotReset();manualMascotFace='calm';faceLibraryFilter='all';mascotAppearance={fog:100,tone:'original',motion:true};applyMascotChoice('auto');applyMascotAppearance();$('#mascotResetStatus').textContent='Personalização redefinida.'};
$('#mascotExpressionMenu').addEventListener('click',event=>{if(!event.target.closest('#mascotStudioReset')&&mascotResetArmed)disarmMascotReset()});
$('#mascotExpressionMenu').addEventListener('input',()=>{if(mascotResetArmed)disarmMascotReset()});
$('#mascotStudioDone').onclick=()=>{const anchor=mascotMenuAnchor;closeMascotMenu();anchor?.focus()};
$('#mascotExpressionMenu').addEventListener('keydown',event=>{if(event.key!=='Tab')return;const focusable=Array.from(event.currentTarget.querySelectorAll('button,input')).filter(el=>!el.disabled&&el.getClientRects().length);const first=focusable[0],last=focusable[focusable.length-1];if(event.shiftKey&&document.activeElement===first){event.preventDefault();last.focus()}else if(!event.shiftKey&&document.activeElement===last){event.preventDefault();first.focus()}});
document.addEventListener('click',event=>{if(!event.target.closest('.chat-mascot,#mascotExpressionMenu'))closeMascotMenu()});document.addEventListener('keydown',event=>{if(event.key==='Escape'&&!$('#mascotExpressionMenu').hidden){const anchor=mascotMenuAnchor;closeMascotMenu();anchor?.focus()}});window.addEventListener('resize',closeMascotMenu);$('#chatScroll').addEventListener('scroll',closeMascotMenu);


function syncRailSelection(){const active=$('.rail .rail-btn.active'),indicator=$('.rail-selection');if(!active||!indicator)return;const size=Math.max(0,Math.min(20,active.offsetHeight-8));indicator.style.height=size+'px';indicator.style.setProperty('--rail-selection-y',(active.offsetTop+(active.offsetHeight-size)/2)+'px');$$('.rail .rail-btn').forEach(button=>button.tabIndex=button===active?0:-1)}
$('.rail').addEventListener('keydown',event=>{if(!['ArrowDown','ArrowUp','Home','End'].includes(event.key))return;const buttons=$$('.rail .rail-btn'),current=buttons.indexOf(document.activeElement);if(current<0)return;event.preventDefault();const index=event.key==='Home'?0:event.key==='End'?buttons.length-1:(current+(event.key==='ArrowDown'?1:-1)+buttons.length)%buttons.length;buttons[index].focus();buttons[index].click()});
window.addEventListener('resize',syncRailSelection);


const defaultCode={html:'<main class="card">\n  <span>Bem-vindo à Mist</span>\n  <h1>Entre ideias e possibilidades.</h1>\n  <button id="hello">Experimentar</button>\n</main>',css:'body { margin: 0; min-height: 100vh; display: grid; place-items: center; background: #1c272e; color: #e0e8e9; font-family: system-ui; }\n.card { padding: 40px; max-width: 320px; }\n.card span { color: #a1b3bb; font-size: 12px; }\nh1 { font-weight: 400; line-height: 1.3; }\nbutton { border: 0; border-radius: 12px; padding: 12px 18px; background: #a8c2cc; color: #1c272e; cursor: pointer; }',js:'document.querySelector("#hello")?.addEventListener("click", () => {\n  document.querySelector("h1").textContent = "Uma ideia ganha forma.";\n});'};
let codingFiles={...defaultCode};try{const saved=JSON.parse(localStorage.getItem('mist-coding-files')||'{}');for(const key of ['html','css','js'])if(typeof saved[key]==='string')codingFiles[key]=saved[key]}catch{}
function syncCodeEditor(){const key=categorySelection.coding;$('#codeEditor').value=codingFiles[key];$('#codeLanguage').textContent={html:'index.html',css:'style.css',js:'script.js'}[key];$$('[data-code-tab]').forEach(button=>{const active=button.dataset.codeTab===key;button.setAttribute('aria-pressed',String(active))})}
function assembleCode(){return '<!doctype html><html><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><meta http-equiv="Content-Security-Policy" content="default-src \'none\'; style-src \'unsafe-inline\'; script-src \'unsafe-inline\'; img-src data:;"><style>'+codingFiles.css+'</style></head><body>'+codingFiles.html+'<scr'+'ipt>'+codingFiles.js+'</scr'+'ipt></body></html>'}
$('#codeEditor').oninput=event=>{codingFiles[categorySelection.coding]=event.target.value;try{localStorage.setItem('mist-coding-files',JSON.stringify(codingFiles))}catch{}};
$('#codeEditor').onkeydown=event=>{if(event.key==='Tab'){event.preventDefault();const editor=event.target,start=editor.selectionStart,end=editor.selectionEnd;editor.setRangeText('  ',start,end,'end');editor.dispatchEvent(new Event('input'))}};
$$('[data-code-tab]').forEach(button=>button.onclick=()=>{categorySelection.coding=button.dataset.codeTab;syncContextSidebar()});
$('#runCode').onclick=()=>{$('#codePreview').srcdoc=assembleCode()};
$('#downloadCode').onclick=()=>{const url=URL.createObjectURL(new Blob([assembleCode()],{type:'text/html'}));const link=document.createElement('a');link.href=url;link.download='mist-projeto.html';link.click();setTimeout(()=>URL.revokeObjectURL(url),1000)};
syncCodeEditor();$('#codePreview').srcdoc=assembleCode();

let favoriteCreations=[];try{const saved=JSON.parse(localStorage.getItem('mist-favorite-creations')||'[]');if(Array.isArray(saved))favoriteCreations=saved.filter(id=>typeof id==='string')}catch{}
function getGeneratedCreations(){return chats.flatMap(chat=>chat.messages.flatMap((message,messageIndex)=>{if(message.role!=='assistant'||!Array.isArray(message.generatedImages))return [];return message.generatedImages.map((image,imageIndex)=>typeof image==='string'?{url:image,id:chat.id+'-'+messageIndex+'-'+imageIndex,title:'Imagem criada com a Mist'}:{...image,id:image.id||chat.id+'-'+messageIndex+'-'+imageIndex,title:image.title||'Imagem criada com a Mist'}).filter(image=>typeof image.url==='string'&&(/^(data:image\/(png|jpeg|webp);base64,|https:\/\/)/i.test(image.url)))})).reverse()}
function renderGeneratedGallery(){syncGalleryTabs();const grid=$('#generatedGalleryGrid');grid.replaceChildren();const creations=getGeneratedCreations().filter(image=>categorySelection.gallery!=='favorites'||favoriteCreations.includes(image.id));$('#generatedGalleryEmpty').hidden=creations.length>0;$('#generatedGalleryEmpty h2').textContent=categorySelection.gallery==='favorites'?'Suas favoritas ficam aqui.':'Suas criações começam aqui.';$('#generatedGalleryEmpty p').textContent=categorySelection.gallery==='favorites'?'Marque suas imagens preferidas para encontrá-las depois.':'As imagens que você criar nas conversas com a Mist aparecem nesta galeria.';for(const image of creations){const card=document.createElement('article');card.className='gallery-card';const open=document.createElement('button');open.type='button';open.className='gallery-open';open.setAttribute('aria-label','Ampliar '+image.title);const picture=document.createElement('img');picture.src=image.url;picture.alt=image.title;picture.loading='lazy';open.append(picture);open.onclick=()=>{$('#galleryLargeImage').src=image.url;$('#galleryLargeImage').alt=image.title;$('#galleryImageTitle').textContent=image.title;$('#galleryLightbox').showModal()};const caption=document.createElement('div');caption.className='gallery-caption';const title=document.createElement('span');title.textContent=image.title;const favorite=document.createElement('button');favorite.type='button';favorite.className='gallery-favorite';const marked=favoriteCreations.includes(image.id);favorite.textContent=marked?'Fixada':'Favoritar';favorite.setAttribute('aria-pressed',String(marked));favorite.onclick=()=>{favoriteCreations=marked?favoriteCreations.filter(id=>id!==image.id):[...favoriteCreations,image.id];try{localStorage.setItem('mist-favorite-creations',JSON.stringify(favoriteCreations))}catch{}renderGeneratedGallery()};caption.append(title,favorite);card.append(open,caption);grid.append(card)}}
$('#galleryStartChat').onclick=()=>{$('#newChat').click();composerMode='image';renderComposerExtras();$('#message').placeholder='Descreva a imagem que você quer criar...';$('#message').focus()};
$('#galleryClose').onclick=()=>$('#galleryLightbox').close();$('#galleryLightbox').addEventListener('click',event=>{if(event.target===$('#galleryLightbox'))$('#galleryLightbox').close()});


const galleryStyles=[
 {name:'Névoa',prompt:'atmosférico, com névoa suave, tons azul-ardósia e luz difusa',colors:['#718a98','#c4d1d5','#405e70','#294450']},
 {name:'Aquarela',prompt:'aquarela delicada, pigmentos naturais e textura de papel',colors:['#e2dccb','#e8c7a2','#8aa49b','#597e7b']},
 {name:'Ilustração',prompt:'ilustração editorial com formas orgânicas e cores equilibradas',colors:['#d9c7b8','#f4d3aa','#6a8892','#3f606a']},
 {name:'3D suave',prompt:'render 3D com formas arredondadas, materiais foscos e luz suave',colors:['#a9bbcc','#e7d8ca','#869dab','#4b7087']},
 {name:'Grafite',prompt:'desenho em grafite com hachuras e textura de papel',colors:['#d5d3cb','#efede6','#989d9a','#5c6463']},
 {name:'Minimalista',prompt:'minimalista, com composição limpa, poucos elementos e espaço negativo',colors:['#d5e0dc','#e7c6aa','#9bb4ad','#577a78']}
];
function syncGalleryTabs(){const styles=categorySelection.gallery==='styles';$('#galleryCreationsPanel').hidden=styles;$('#galleryStylesPanel').hidden=!styles;$$('[data-gallery-tab]').forEach(button=>{const selected=(button.dataset.galleryTab==='styles')===styles;button.setAttribute('aria-selected',String(selected));button.tabIndex=selected?0:-1})}
$$('[data-gallery-tab]').forEach(button=>button.onclick=()=>{categorySelection.gallery=button.dataset.galleryTab==='styles'?'styles':'all';syncContextSidebar()});
$('.gallery-tabs').addEventListener('keydown',event=>{if(!['ArrowLeft','ArrowRight','Home','End'].includes(event.key))return;event.preventDefault();const buttons=$$('[data-gallery-tab]');const index=event.key==='Home'?0:event.key==='End'?1:buttons.indexOf(document.activeElement)===0?1:0;buttons[index].focus();buttons[index].click()});
for(const [index,style] of galleryStyles.entries()){const button=document.createElement('button');button.type='button';button.className='gallery-style-card style-preview-'+index;button.setAttribute('aria-label','Criar no estilo '+style.name);const [bg,sun,back,front]=style.colors;
 button.innerHTML=`<svg class="gallery-style-art" aria-hidden="true" viewBox="0 0 300 380"><rect width="300" height="380" fill="${bg}"/><circle cx="210" cy="98" r="37" fill="${sun}"/><path d="M-20 255Q45 99 112 227T320 181V400H-20Z" fill="${back}"/><path d="M-20 300Q55 199 131 284T320 235V400H-20Z" fill="${front}"/><path d="M-10 340Q80 287 170 330T320 307" fill="none" stroke="${sun}" stroke-width="2" opacity=".45"/><path d="M28 109h83M43 121h96" stroke="${sun}" stroke-width="7" stroke-linecap="round" opacity=".45"/></svg><span class="gallery-style-caption"><span>${style.name}</span><span class="gallery-style-use" aria-hidden="true">↗</span></span>`;
 button.onclick=()=>{$('#newChat').click();composerMode='image';renderComposerExtras();$('#message').value='Crie uma imagem no estilo '+style.prompt+': ';$('#message').dispatchEvent(new Event('input'));$('#message').focus()};$('#galleryStyleGrid').append(button)
}



function readWorkspaceList(key){try{const saved=JSON.parse(localStorage.getItem(key)||'[]');if(Array.isArray(saved))return saved.filter(item=>item&&typeof item.id==='string'&&typeof item.name==='string')}catch{}return []}
let workspaceProjects=readWorkspaceList('mist-projects-v1'),workspaceFolders=readWorkspaceList('mist-folders-v1'),workspaceNameKind='project',selectedProjectId=null;
function saveWorkspaceCollections(){try{localStorage.setItem('mist-projects-v1',JSON.stringify(workspaceProjects));localStorage.setItem('mist-folders-v1',JSON.stringify(workspaceFolders))}catch{notify('Não foi possível salvar neste navegador.')}}
function showWorkspaceName(kind){if(kind==='project'){openProjectCustomizer();return}workspaceNameKind='folder';$('#workspaceNameTitle').textContent='Nova pasta';$('#workspaceCreateSubmit').textContent='Criar pasta';$('#workspaceNameInput').value='';clearWorkspaceNameError();$('#workspaceNameDialog').showModal();$('#workspaceNameInput').focus()}
$('#createProject').onclick=()=>showWorkspaceName('project');$('#createFolder').onclick=()=>showWorkspaceName('folder');$('#workspaceNameCancel').onclick=()=>$('#workspaceNameDialog').close();
function clearWorkspaceNameError(){$('#workspaceNameInput').removeAttribute('aria-invalid');$('#workspaceNameError').hidden=true}
$('#workspaceNameInput').addEventListener('input',clearWorkspaceNameError);
$('#workspaceNameForm').onsubmit=event=>{event.preventDefault();const name=$('#workspaceNameInput').value.trim();if(!name){const input=$('#workspaceNameInput'),message=$('#workspaceNameError');input.setAttribute('aria-invalid','true');message.querySelector('span').textContent='Dê um nome à sua pasta.';message.hidden=false;message.getAnimations().forEach(animation=>animation.cancel());if(!matchMedia('(prefers-reduced-motion: reduce)').matches&&document.body.dataset.motion!=='off')message.animate([{opacity:0,transform:'translateY(-4px)'},{opacity:1,transform:'translateY(0)'}],{duration:200,easing:'ease-out'});input.focus();return}const entry={id:window.crypto?.randomUUID?.()||String(Date.now())+Math.random().toString(16).slice(2),name,createdAt:Date.now(),notes:''};workspaceFolders.unshift(entry);saveWorkspaceCollections();$('#workspaceNameDialog').close();renderWorkspaceCollections()};
function openProject(id){const project=workspaceProjects.find(item=>item.id===id);if(!project)return;selectedProjectId=id;setProjectNotebook('context');$('#projectFolderSearch').value='';$('#projectFolderSearchClear').hidden=true;navigate('projects');$('#projectDetailTitle').textContent=project.name;$('#projectNotes').value=project.notes||'';$('#projectContext').value=project.context||'';renderProjectDetailChats();$('.view[data-view="projects"] .page-scroll').scrollTop=0}

$('#projectNotes').oninput=event=>{const project=workspaceProjects.find(item=>item.id===selectedProjectId);if(project){project.notes=event.target.value;project.updatedAt=Date.now();saveWorkspaceCollections()}};$('#closeProjectDetail').onclick=()=>{selectedProjectId=null;syncProjectFolderView();syncProjectRows()};
$('#closeFolderDetail').onclick=()=>{$('#folderDetail').hidden=true;$('#creationsGrid').hidden=false;renderWorkspaceCollections()};
function collectionCard(item){const button=document.createElement('button');button.type='button';button.className='creation-card';const visual=document.createElement('span');visual.className='creation-card-visual';if(item.kind==='project'){applyProjectAppearance(visual,item);visual.classList.add('project-card-badge')}if(item.kind==='image'){const image=document.createElement('img');image.src=item.url;image.alt='';image.loading='lazy';visual.append(image)}else if(item.kind==='project')visual.innerHTML=projectIconMarkup(item.icon,item.badge);else visual.innerHTML='<svg aria-hidden="true" viewBox="0 0 24 24"><use href="#i-'+(item.kind==='project'?validProjectIcon(item.icon):({folder:'folder',code:'code'}[item.kind]))+'"></use></svg>';const name=document.createElement('strong');name.textContent=item.name;const kind=document.createElement('small');kind.textContent=item.kind==='project'?(chats.filter(chat=>hasConversationContent(chat)&&!chat.archivedAt&&chat.projectId===item.id).length+' '+(chats.filter(chat=>hasConversationContent(chat)&&!chat.archivedAt&&chat.projectId===item.id).length===1?'conversa':'conversas')):{image:'Imagem',folder:'Pasta',code:'Código'}[item.kind];button.append(visual,name,kind);if(item.kind==='project'&&item.description){const description=document.createElement('span');description.className='project-card-description';description.textContent=item.description;button.append(description)}button.onclick=()=>{if(item.kind==='image'){$('#galleryLargeImage').src=item.url;$('#galleryLargeImage').alt=item.name;$('#galleryImageTitle').textContent=item.name;$('#galleryLightbox').showModal()}else if(item.kind==='project')openProject(item.id);else if(item.kind==='code')navigate('coding');else{$('#folderDetailTitle').textContent=item.name;$('#folderDetail').hidden=false;$('#creationsGrid').hidden=true;$('#creationsEmpty').hidden=true}};return button}
function renderWorkspaceCollections(){renderSidebarProjects();const images=getGeneratedCreations().map(image=>({...image,kind:'image',name:image.title})),projects=workspaceProjects.map(item=>({...item,kind:'project'})),folders=workspaceFolders.map(item=>({...item,kind:'folder'}));let codes=[];try{if(localStorage.getItem('mist-coding-files'))codes=[{id:'coding-project',kind:'code',name:'Meu projeto de código'}]}catch{}const all=[...projects,...folders,...codes,...images],filter=categorySelection.creations;$('#creationsGrid').replaceChildren();const shown=all.filter(item=>filter==='all'||item.kind===filter);shown.forEach(item=>$('#creationsGrid').append(collectionCard(item)));$('#creationsEmpty').hidden=shown.length>0||!$('#folderDetail').hidden;$$('[data-hub-filter]').forEach(button=>button.setAttribute('aria-pressed',String(button.dataset.hubFilter===filter)));syncProjectFolderView()}
$$('[data-hub-filter]').forEach(button=>button.onclick=()=>{categorySelection.creations=button.dataset.hubFilter;$('#folderDetail').hidden=true;$('#creationsGrid').hidden=false;syncContextSidebar()});

function syncLibraryHeading(key,hasItems){if(key==='archived')hasItems=true;const button=$('[data-library-toggle="'+key+'"]'),panel=$('#'+key+'SidebarCollapse');button.disabled=!hasItems;button.querySelector('svg').hidden=!hasItems;if(!hasItems){button.setAttribute('aria-expanded','false');panel.classList.add('is-collapsed');panel.inert=true;panel.setAttribute('aria-hidden','true')}else{let collapsed=false;try{collapsed=localStorage.getItem('mist-sidebar-'+key+'-collapsed')==='true'}catch{}button.setAttribute('aria-expanded',String(!collapsed));panel.classList.toggle('is-collapsed',collapsed);panel.inert=collapsed;panel.setAttribute('aria-hidden',String(collapsed))}}
const projectIconCatalog=[["projects", "Projeto"], ["folder", "Pasta"], ["code", "Código"], ["chat", "Conversa"], ["gallery", "Imagens"], ["creations", "Criações"], ["research", "Pesquisa"], ["reason", "Ideias"], ["atmosphere", "Atmosfera"], ["pin", "Destaque"], ["file", "Documento"], ["studio-palette", "Arte"], ["pj-star", "Estrela"], ["pj-rocket", "Foguete"], ["pj-book", "Livro"], ["pj-music", "Música"], ["pj-camera", "Câmera"], ["pj-globe", "Mundo"], ["pj-terminal", "Terminal"], ["pj-flask", "Ciência"], ["pj-game", "Jogos"], ["pj-briefcase", "Trabalho"], ["pj-heart", "Coração"], ["pj-leaf", "Natureza"], ["pj-coffee", "Café"], ["pj-compass", "Explorar"], ["pj-bolt", "Energia"], ["pj-cube", "3D"], ["pj-film", "Cinema"], ["pj-chart", "Métricas"], ["pj-shield", "Segurança"], ["pj-home", "Casa"], ["pj-planet", "Planeta"], ["pj-flower", "Flor"], ["pj-headphones", "Áudio"], ["pj-flag", "Objetivos"], ["pj-sun", "Sol"], ["pj-moon", "Lua"], ["pj-cloud", "Nuvem"], ["pj-umbrella", "Guarda-chuva"], ["pj-mountain", "Montanha"], ["pj-waves", "Ondas"], ["pj-tree", "Árvore"], ["pj-sprout", "Broto"], ["pj-paw", "Pata"], ["pj-fish", "Peixe"], ["pj-butterfly", "Borboleta"], ["pj-feather", "Pluma"], ["pj-pen", "Caneta"], ["pj-notebook", "Caderno"], ["pj-bookmark", "Marcador"], ["pj-graduation", "Estudos"], ["pj-languages", "Idiomas"], ["pj-quote", "Citação"], ["pj-puzzle", "Quebra-cabeça"], ["pj-target", "Alvo"], ["pj-lightbulb", "Inspiração"], ["pj-brain", "Cérebro"], ["pj-network", "Conexões"], ["pj-database", "Banco de dados"], ["pj-server", "Servidor"], ["pj-chip", "Tecnologia"], ["pj-wifi", "Internet"], ["pj-robot", "Robô"], ["pj-keyboard", "Teclado"], ["pj-layers", "Camadas"], ["pj-ruler", "Régua"], ["pj-scissors", "Tesoura"], ["pj-brush", "Pincel"], ["pj-aperture", "Abertura"], ["pj-microphone", "Microfone"], ["pj-radio", "Rádio"], ["pj-calendar", "Calendário"], ["pj-clock", "Tempo"], ["pj-checklist", "Lista de tarefas"], ["pj-trophy", "Troféu"], ["pj-gift", "Presente"], ["pj-wallet", "Finanças"], ["pj-shopping", "Compras"], ["pj-map", "Mapa"], ["pj-plane", "Viagem"], ["pj-bike", "Bicicleta"], ["pj-dumbbell", "Exercícios"], ["pj-utensils", "Culinária"]];
let iconProjectId=null,addingToProjectId=null;
function validProjectIcon(icon){return projectIconCatalog.some(([key])=>key===icon)?icon:'projects'}
function projectIconMarkup(icon,style='linear'){const key=validProjectIcon(icon);return '<svg aria-hidden="true" data-project-icon="'+key+'" viewBox="0 0 24 24"><use href="#i-projectglyph-'+key+'-'+validProjectBadge(style)+'"></use></svg>'}

const projectColors=[['mist','Névoa','#9bbbd3'],['blue','Azul','#7ca8e8'],['violet','Lavanda','#b49bdb'],['rose','Rosa','#d69ab3'],['coral','Coral','#da9b82'],['gold','Dourado','#d4b775'],['green','Sálvia','#90b8a1'],['teal','Turquesa','#78b9ba']];
const projectBadgeStyles=[['linear','Linear'],['solid','Preenchido'],['duotone','Duotônico']];
let customizingProjectId=null,projectCustomization=null;
function projectColor(key){if(MistCore.validHex(key))return key;return (projectColors.find(item=>item[0]===key)||projectColors[0])[2]}
function validProjectBadge(key){const legacy={soft:'duotone',outline:'linear',plain:'linear'};key=legacy[key]||key;return projectBadgeStyles.some(item=>item[0]===key)?key:'linear'}

function applyProjectAppearance(element,project){const style=validProjectBadge(project.badge);element.style.setProperty('--project-color',projectColor(project.color));element.dataset.projectBadge=style;const svg=element.querySelector('svg');if(svg&&svg.querySelector('use')){const key=validProjectIcon(project.icon||svg.dataset.projectIcon);svg.dataset.projectIcon=key;svg.querySelector('use').setAttribute('href','#i-projectglyph-'+key+'-'+style)}}

let projectPanelClosing=false,projectPanelExit=null;
function projectMotionEnabled(){return document.body.dataset.motion!=='off'&&!matchMedia('(prefers-reduced-motion: reduce)').matches}
function closeProjectCustomizer(afterClose=null){const dialog=$('#projectCustomizeDialog');if(!dialog.open||projectPanelClosing)return;projectPanelClosing=true;dialog.classList.add('project-panel-closing');const finish=()=>{dialog.close();dialog.classList.remove('project-panel-closing');projectPanelClosing=false;projectPanelExit=null;if(typeof afterClose==='function')afterClose()};if(!projectMotionEnabled()||!dialog.animate){finish();return}projectPanelExit=dialog.animate([{opacity:1,transform:'translateY(0) scale(1)'},{opacity:0,transform:'translateY(8px) scale(.985)'}],{duration:160,easing:'cubic-bezier(.4,0,1,1)',fill:'forwards'});const exit=projectPanelExit;exit.finished.catch(()=>{}).then(()=>{exit.cancel();finish()})}
$('#projectCustomizeDialog').addEventListener('cancel',event=>{event.preventDefault();closeProjectCustomizer()});
function openProjectCustomizer(id=null){if(projectPanelClosing)return;const project=id?workspaceProjects.find(item=>item.id===id):null;if(id&&!project)return;customizingProjectId=id;projectCustomization={name:project?project.name:'',description:project?project.description||'':'',icon:validProjectIcon(project?.icon),color:project?.color||'mist',badge:validProjectBadge(project?.badge)};$('#projectCustomizeTitle').textContent=project?'Personalizar projeto':'Novo projeto';$('#projectCustomizeSubmit').textContent=project?'Salvar alterações':'Criar projeto';$('#projectCustomName').value=projectCustomization.name;$('#projectCustomDescription').value=projectCustomization.description;updateProjectDescriptionCount();$('#projectCustomName').removeAttribute('aria-invalid');$('#projectCustomNameError').hidden=true;const colors=$('#projectColorChoices');colors.replaceChildren();for(const [key,label,color] of projectColors){const button=document.createElement('button');button.type='button';button.style.setProperty('--swatch',color);button.dataset.projectColor=key;button.setAttribute('aria-label',label);button.title=label;button.onclick=()=>{projectCustomization.color=key;updateProjectCustomizationPreview()};colors.append(button)}const custom=document.createElement('label');custom.className='mist-custom-color project-custom-color';custom.title='Cor personalizada';custom.tabIndex=0;custom.setAttribute('role','button');custom.setAttribute('aria-label','Escolher cor personalizada do projeto');custom.setAttribute('aria-haspopup','dialog');custom.setAttribute('aria-controls','mistColorPicker');custom.setAttribute('aria-expanded','false');const customInput=document.createElement('input');customInput.type='color';customInput.tabIndex=-1;customInput.id='projectCustomColor';customInput.value=MistCore.validHex(projectCustomization.color)?projectCustomization.color:'#82b7f8';customInput.setAttribute('aria-label','Escolher cor personalizada do projeto');customInput.oninput=()=>{projectCustomization.color=customInput.value;updateProjectCustomizationPreview()};custom.append(customInput);colors.append(custom);const badges=$('#projectBadgeChoices');badges.replaceChildren();for(const [key,label] of projectBadgeStyles){const button=document.createElement('button');button.type='button';button.dataset.badgeChoice=key;button.innerHTML=projectIconMarkup(projectCustomization.icon,key);const styleLabel=document.createElement('span');styleLabel.textContent=label;button.append(styleLabel);button.onclick=()=>{projectCustomization.badge=key;updateProjectCustomizationPreview()};badges.append(button)}const icons=$('#projectCustomIconChoices');$('#projectIconCount').textContent=projectIconCatalog.length+' opções';icons.replaceChildren();for(const [key,label] of projectIconCatalog){const button=document.createElement('button');button.type='button';button.dataset.iconChoice=key;button.innerHTML=projectIconMarkup(key);button.setAttribute('aria-label',label);button.title=label;button.onclick=()=>{projectCustomization.icon=key;updateProjectCustomizationPreview()};icons.append(button)}$('#projectCustomPreviewIcon').dataset.visualKey='';updateProjectCustomizationPreview();$('#projectCustomizeDialog').showModal();$('#projectCustomizeDialog').scrollTop=0;$('#projectCustomName').focus({preventScroll:true})}
function updateProjectCustomizationPreview(){if(!projectCustomization)return;const preview=$('#projectCustomPreviewIcon'),visualKey=[projectCustomization.icon,projectCustomization.badge,projectCustomization.color].join(':');if(preview.dataset.icon!==projectCustomization.icon){preview.innerHTML=projectIconMarkup(projectCustomization.icon);preview.dataset.icon=projectCustomization.icon}const changed=!!preview.dataset.visualKey&&preview.dataset.visualKey!==visualKey;preview.dataset.visualKey=visualKey;applyProjectAppearance(preview,projectCustomization);if(changed&&$('#projectCustomizeDialog').open&&projectMotionEnabled()&&preview.animate){preview.getAnimations().forEach(animation=>animation.cancel());preview.animate([{opacity:.65,transform:'scale(.9) rotate(-4deg)'},{opacity:1,transform:'scale(1.045) rotate(1deg)',offset:.65},{opacity:1,transform:'scale(1) rotate(0deg)'}],{duration:310,easing:'cubic-bezier(.22,.75,.25,1)'})}$$('[data-badge-choice]').forEach(button=>{const use=button.querySelector('use');if(use)use.setAttribute('href','#i-projectglyph-'+validProjectIcon(projectCustomization.icon)+'-'+button.dataset.badgeChoice)});$$('[data-icon-choice]').forEach(button=>{const use=button.querySelector('use');if(use)use.setAttribute('href','#i-projectglyph-'+button.dataset.iconChoice+'-'+validProjectBadge(projectCustomization.badge))});$('#projectBadgeChoices').style.setProperty('--badge-index',Math.max(0,projectBadgeStyles.findIndex(item=>item[0]===projectCustomization.badge)));$('#projectCustomPreviewName').textContent=projectCustomization.name.trim()||'Seu projeto';$('#projectCustomPreviewDescription').textContent=projectCustomization.description.trim()||'Um espaço para suas próximas ideias.';$('#projectCustomizeDialog').style.setProperty('--project-color',projectColor(projectCustomization.color));const custom=$('#projectColorChoices .project-custom-color');if(custom){const selected=MistCore.validHex(projectCustomization.color);custom.dataset.selected=String(selected);if(selected){custom.style.setProperty('--custom-color',projectCustomization.color);custom.querySelector('input').value=projectCustomization.color}}$$('[data-project-color]').forEach(button=>button.setAttribute('aria-pressed',String(button.dataset.projectColor===projectCustomization.color)));$$('[data-badge-choice]').forEach(button=>button.setAttribute('aria-pressed',String(button.dataset.badgeChoice===projectCustomization.badge)));$$('[data-icon-choice]').forEach(button=>button.setAttribute('aria-pressed',String(button.dataset.iconChoice===projectCustomization.icon)))}
$('#projectCustomName').oninput=event=>{projectCustomization.name=event.target.value;event.target.removeAttribute('aria-invalid');$('#projectCustomNameError').hidden=true;updateProjectCustomizationPreview()};
function updateProjectDescriptionCount(){$('#projectDescriptionCount').textContent=$('#projectCustomDescription').value.length+' / 200'}
$('#projectCustomDescription').oninput=event=>{projectCustomization.description=event.target.value;updateProjectDescriptionCount();updateProjectCustomizationPreview()};
$('#projectCustomizeCancel').onclick=$('#projectCustomizeClose').onclick=closeProjectCustomizer;
$('#projectCustomizeForm').onsubmit=event=>{event.preventDefault();if(projectPanelClosing)return;const draft=projectCustomization;if(!draft)return;if(!draft.name.trim()){$('#projectCustomName').setAttribute('aria-invalid','true');$('#projectCustomNameError').hidden=false;$('#projectCustomName').focus();return}const values={name:draft.name.trim(),description:draft.description.trim(),icon:validProjectIcon(draft.icon),color:MistCore.validHex(draft.color)||projectColors.some(item=>item[0]===draft.color)?draft.color:'mist',badge:validProjectBadge(draft.badge)};if(customizingProjectId){const project=workspaceProjects.find(item=>item.id===customizingProjectId);if(!project)return;Object.assign(project,values,{updatedAt:Date.now()});saveWorkspaceCollections();renderWorkspaceCollections();renderProjectDetailChats();closeProjectCustomizer()}else{const entry={id:window.crypto?.randomUUID?.()||String(Date.now())+Math.random().toString(16).slice(2),...values,createdAt:Date.now(),notes:'',context:''};workspaceProjects.unshift(entry);saveWorkspaceCollections();renderWorkspaceCollections();closeProjectCustomizer(()=>openProject(entry.id))}};
$('#projectCustomIconChoices').addEventListener('keydown',event=>{
 if(!['ArrowLeft','ArrowRight','ArrowUp','ArrowDown','Home','End'].includes(event.key))return;
 const visible=$$('#projectCustomIconChoices button').filter(node=>!node.hidden),at=visible.indexOf(document.activeElement);if(at<0)return;event.preventDefault();
 const columns=getComputedStyle($('#projectCustomIconChoices')).gridTemplateColumns.split(' ').filter(Boolean).length||9;
 const delta={ArrowLeft:-1,ArrowRight:1,ArrowUp:-columns,ArrowDown:columns}[event.key];const next=event.key==='Home'?0:event.key==='End'?visible.length-1:Math.max(0,Math.min(visible.length-1,at+delta));visible[next]?.focus({preventScroll:true});visible[next]?.scrollIntoView({block:'nearest'});
});
function chooseProjectIcon(id=null){openProjectCustomizer(id)}


$('#closeProjectTools').onclick=()=>$('#projectToolsDialog').close();
function projectAddMenu(anchor,id){openConversationPopup(anchor,[{label:'Nova conversa',action:()=>createProjectConversation(id)},{label:'Adicionar conversa existente',action:()=>showProjectChatPicker(id)},{label:'Personalizar projeto',action:()=>chooseProjectIcon(id)}])}
function createProjectConversation(projectId){if(workspaceProjects.some(project=>project.id===projectId))startConversationDraft(projectId)}
function openProjectConversation(chat){closeConversationPopup();if(selected===chat.id&&route==='chat'){closeDrawer();return}selected=chat.id;persist();renderMessages();navigate('chat');closeDrawer()}
function projectConversationButton(chat){const row=document.createElement('div');row.className='project-chat-row';row.dataset.chatId=chat.id;const button=document.createElement('button');button.type='button';button.className='project-conversation'+(chat.id===selected?' active':'');const name=document.createElement('span');name.className='chat-name';name.textContent=chat.title;const meta=document.createElement('span');meta.className='chat-created-info';meta.textContent=conversationCreatedInfo(chat);button.append(name,meta);button.onclick=()=>openProjectConversation(chat);const more=document.createElement('button');more.type='button';more.className='chat-action project-chat-more';more.setAttribute('aria-label','Opções de '+chat.title);more.innerHTML='<svg aria-hidden="true" viewBox="0 0 24 24"><use href="#i-more"></use></svg>';more.onclick=()=>openConversationPopup(more,chatMenuOptions(chat));row.oncontextmenu=event=>{event.preventDefault();openConversationPopup(more,chatMenuOptions(chat))};button.setAttribute('aria-label',chat.title);row.append(button,more);return row}

function assignChatToProject(chat,projectId){if(projectId&&!workspaceProjects.some(project=>project.id===projectId))return;if(projectId)chat.projectId=projectId;else delete chat.projectId;persist();renderChatList();renderProjectDetailChats()}
function showProjectChatPicker(id){addingToProjectId=id;const project=workspaceProjects.find(item=>item.id===id);if(!project)return;$('#projectToolsTitle').textContent='Adicionar conversa';$('#projectToolsCaption').textContent='Em '+project.name;$('#projectChatSearch').hidden=false;$('#projectChatSearch').value='';renderProjectChatPicker();$('#projectToolsDialog').showModal();$('#projectChatSearch').focus()}
function renderProjectChatPicker(){const list=$('#projectToolsChoices');list.className='project-chat-choices';list.replaceChildren();const query=$('#projectChatSearch').value.trim().toLocaleLowerCase('pt-BR');const available=chats.filter(chat=>hasConversationContent(chat)&&!chat.archivedAt&&chat.projectId!==addingToProjectId&&chat.title.toLocaleLowerCase('pt-BR').includes(query));for(const chat of available){const button=document.createElement('button');button.type='button';button.className='project-chat-choice';const title=document.createElement('strong');title.textContent=chat.title;const description=document.createElement('small');const current=workspaceProjects.find(project=>project.id===chat.projectId);description.textContent=current?'Mover de '+current.name:'Adicionar ao projeto';button.append(title,description);button.onclick=()=>{assignChatToProject(chat,addingToProjectId);$('#projectToolsDialog').close()};list.append(button)}if(!available.length){const empty=document.createElement('p');empty.className='project-tools-caption';empty.textContent=query?'Nenhuma conversa encontrada.':'Nenhuma conversa disponível para adicionar.';list.append(empty)}}
$('#projectChatSearch').oninput=renderProjectChatPicker;
function renderProjectDetailChats(){const project=workspaceProjects.find(item=>item.id===selectedProjectId);if(!project)return;syncProjectInformationState();$('#projectDetailIcon').innerHTML=projectIconMarkup(project.icon);applyProjectAppearance($('#projectDetailIcon'),project);$('#projectDetailIcon').onclick=()=>chooseProjectIcon(project.id);$('#projectFolderSettings').onclick=()=>chooseProjectIcon(project.id);$('#projectDetailTitle').textContent=project.name;$('#projectDetailDescription').textContent=project.description||'';$('#projectDetailDescription').hidden=!project.description;$('#projectDetail').style.setProperty('--project-color',projectColor(project.color));$('#projectFolderMeta').textContent=project.createdAt?'Criado em '+new Date(project.createdAt).toLocaleDateString('pt-BR'):'';$('#projectDetailAdd').onclick=toggleProjectConversationActions;const list=$('#projectDetailChats');list.replaceChildren();const all=chats.filter(chat=>hasConversationContent(chat)&&!chat.archivedAt&&chat.projectId===project.id),query=$('#projectFolderSearch').value.trim().toLocaleLowerCase('pt-BR'),filtered=all.filter(chat=>MistCore.searchText(chat).includes(MistCore.normalize(query)));$('#projectConversationCount').textContent=String(all.length);for(const chat of filtered){const row=projectConversationButton(chat);row.classList.add('project-folder-chat');const button=row.querySelector('.project-conversation');const icon=document.createElement('span');icon.className='project-folder-chat-icon';icon.innerHTML='<svg viewBox="0 0 24 24"><use href="#i-chat"></use></svg>';button.prepend(icon);const metadata=document.createElement('small');const last=chat.messages.at(-1);metadata.textContent=last?.text?last.text.replace(/\s+/g,' ').slice(0,100):'Conversa pronta para começar';button.append(metadata);const time=document.createElement('span');time.className='project-folder-chat-time';time.textContent=chat.messages.length?chat.messages.length+' '+(chat.messages.length===1?'mensagem':'mensagens'):'Nova';row.insertBefore(time,row.lastElementChild);list.append(row)}const empty=$('#projectFolderChatsEmpty');empty.hidden=filtered.length>0;empty.querySelector('h3').textContent=query?'Nenhuma conversa encontrada.':'Uma conversa pode ser o começo.';empty.querySelector('p').textContent=query?'Tente buscar por outro nome.':'Crie um chat ou traga uma conversa que já começou.'}

function syncProjectRows(){const chat=chats.find(item=>item.id===selected);const activeId=route==='projects'?selectedProjectId:route==='chat'?chat?.projectId:null;$$('.sidebar-project-row').forEach(row=>{const active=row.dataset.projectId===activeId;row.classList.toggle('is-active',active);const button=row.querySelector('.sidebar-project');if(active)button.setAttribute('aria-current','page');else button.removeAttribute('aria-current')});syncSidebarActiveRows()}
let sidebarProjectCollapse={},sidebarProjectShowAll=new Set();try{const saved=JSON.parse(localStorage.getItem('mist-sidebar-project-collapse-v1')||'{}');if(saved&&typeof saved==='object'&&!Array.isArray(saved))sidebarProjectCollapse=saved}catch{}
function chatMenuOptions(chat){return [...workspaceProjects.filter(project=>project.id!==chat.projectId).map(project=>({label:'Mover para '+project.name,action:()=>assignChatToProject(chat,project.id)})),...(chat.projectId?[{label:'Remover do projeto',action:()=>assignChatToProject(chat,null)}]:[])]}
function renameConversation(id,name){
 const chat=chats.find(item=>item.id===id);
 if(!chat||!name||chat.title===name)return;
 chat.title=name;
 persist();
 renderChatList();
 if(selectedProjectId)renderProjectDetailChats();
 if(route==='projects'||route==='creations')renderWorkspaceCollections();
}
function syncSidebarActiveRows(){
 let activeRow=null;
 for(const row of $$('.sidebar-library [data-chat-id]')){
  const active=route==='chat'&&row.dataset.chatId===selected;
  row.classList.toggle('selected',active);
  if(active&&(row.parentElement.id==='chatList'||row.classList.contains('project-thread')))activeRow=row;
  const button=row.querySelector('.chat-item,.project-conversation');
  if(button){
   button.classList.toggle('active',active);
   if(active)button.setAttribute('aria-current','page');else button.removeAttribute('aria-current');
  }
 }
 moveSidebarSelectionMarker(activeRow);
}
function moveSidebarSelectionMarker(row){
 let marker=$('#sidebarLibrary .chat-selection-marker');
 if(!row){marker?.remove();return}
 if(marker?.parentElement===row)return;
 const withinList=marker?.parentElement.parentElement===row.parentElement;
 const previousTop=withinList&&projectMotionEnabled()&&marker.getClientRects().length
  ?marker.getBoundingClientRect().top:null;
 if(marker)marker.getAnimations?.().forEach(animation=>animation.cancel());
 else{
  marker=document.createElement('span');
  marker.className='chat-selection-marker';
  marker.setAttribute('aria-hidden','true');
 }
 row.prepend(marker);
 if(previousTop===null||!marker.getClientRects().length)return;
 const distance=previousTop-marker.getBoundingClientRect().top;
 if(Math.abs(distance)>1)marker.animate?.(
  [{transform:'translateY('+distance+'px)'},{transform:'translateY(0)'}],
  {duration:260,easing:'cubic-bezier(.22,.73,.25,1)'}
 );
}
conversationPopup.addEventListener('keydown',event=>{if(!['ArrowDown','ArrowUp','Home','End'].includes(event.key))return;event.preventDefault();const buttons=Array.from(conversationPopup.querySelectorAll('button')),index=buttons.indexOf(document.activeElement);if(!buttons.length)return;const next=event.key==='Home'?0:event.key==='End'?buttons.length-1:(index+(event.key==='ArrowDown'?1:-1)+buttons.length)%buttons.length;buttons[next].focus()});
function renderSidebarProjects(){
 const list=$('#projectsSidebarList');list.replaceChildren();
 for(const project of workspaceProjects){
  const matchingChats=chats.filter(chat=>hasConversationContent(chat)&&!chat.archivedAt&&chat.projectId===project.id).sort((a,b)=>conversationActivity(b)-conversationActivity(a));
  const group=document.createElement('div');group.className='sidebar-project-group project-tree';group.dataset.projectId=project.id;group.style.setProperty('--project-color',projectColor(project.color));
  const row=document.createElement('div');row.className='sidebar-project-row';row.dataset.projectId=project.id;
  const icon=document.createElement('button');icon.type='button';icon.className='project-icon-button';icon.innerHTML=projectIconMarkup(project.icon);icon.setAttribute('aria-label','Personalizar '+project.name);applyProjectAppearance(icon,project);icon.onclick=()=>chooseProjectIcon(project.id);
  const button=document.createElement('button');button.type='button';button.className='chat-item sidebar-project';
  const name=document.createElement('span');name.className='chat-name';name.textContent=project.name;button.append(name);button.onclick=()=>createProjectConversation(project.id);button.setAttribute('aria-label','Nova conversa em '+project.name);
  const add=document.createElement('button');add.type='button';add.className='chat-action project-add project-settings';add.innerHTML='<svg aria-hidden="true" viewBox="0 0 24 24"><use href="#i-settings"></use></svg>';add.setAttribute('aria-label','Configurações de '+project.name);add.title='Configurações do projeto';add.onclick=()=>chooseProjectIcon(project.id);
  const disclosure=document.createElement('button');disclosure.type='button';disclosure.className='project-disclosure';
  disclosure.innerHTML='<svg viewBox="0 0 24 24" aria-hidden="true" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><path d="m9 5 7 7-7 7"/></svg>';
  const childrenId='sidebar-project-children-'+project.id;disclosure.setAttribute('aria-controls',childrenId);
  row.append(icon,button,add,disclosure);row.oncontextmenu=event=>{event.preventDefault();projectAddMenu(add,project.id)};group.append(row);
  const collapse=document.createElement('div');collapse.id=childrenId;collapse.className='project-children-collapse';
  const inner=document.createElement('div');inner.className='project-children-inner';
  const children=document.createElement('div');children.className='sidebar-project-chats project-thread-list';children.setAttribute('role','list');children.setAttribute('aria-label','Conversas de '+project.name);
  const expanded=!!sidebarSearchQuery()||sidebarProjectShowAll.has(project.id);
  for(const chat of matchingChats.slice(0,expanded?matchingChats.length:5)){
   const thread=projectConversationButton(chat);thread.classList.add('project-thread');thread.setAttribute('role','listitem');
   const mark=document.createElementNS('http://www.w3.org/2000/svg','svg');mark.classList.add('project-thread-icon');mark.setAttribute('viewBox','0 0 24 24');mark.setAttribute('aria-hidden','true');
   mark.innerHTML='<path d="M7 17H5a2 2 0 0 1-2-2V6a2 2 0 0 1 2-2h14a2 2 0 0 1 2 2v9a2 2 0 0 1-2 2h-7l-5 4v-4Z" fill="none" stroke="currentColor" stroke-width="1.6" stroke-linecap="round" stroke-linejoin="round"/>';
   thread.querySelector('.project-conversation').prepend(mark);children.append(thread);
  }
  if(matchingChats.length>5&&!sidebarSearchQuery()){
   const showMore=document.createElement('button');showMore.type='button';showMore.className='sidebar-project-show-more';showMore.textContent=expanded?'Mostrar menos':'Ver todas as conversas';showMore.setAttribute('aria-expanded',String(expanded));
   showMore.onclick=()=>{
    if(expanded)sidebarProjectShowAll.delete(project.id);else sidebarProjectShowAll.add(project.id);
    const savedScroll=$('#sidebarLibrary').scrollTop;renderSidebarProjects();$('#sidebarLibrary').scrollTop=savedScroll;
    Array.from(list.children).find(node=>node.dataset.projectId===project.id)?.querySelector('.sidebar-project-show-more')?.focus({preventScroll:true});
   };
   const moreItem=document.createElement('div');moreItem.setAttribute('role','listitem');moreItem.append(showMore);children.append(moreItem);
  }
  inner.append(children);collapse.append(inner);
  const applyCollapsed=collapsed=>{
   if(collapsed&&collapse.contains(document.activeElement))disclosure.focus({preventScroll:true});
   collapse.classList.toggle('is-collapsed',collapsed);collapse.inert=collapsed;collapse.setAttribute('aria-hidden',String(collapsed));
   disclosure.setAttribute('aria-expanded',String(!collapsed));disclosure.setAttribute('aria-label',(collapsed?'Mostrar':'Recolher')+' conversas de '+project.name);group.dataset.projectState=collapsed?'collapsed':'expanded';
  };
  const setCollapsed=collapsed=>{
   sidebarProjectCollapse[project.id]=collapsed;try{localStorage.setItem('mist-sidebar-project-collapse-v1',JSON.stringify(sidebarProjectCollapse))}catch{}
   applyCollapsed(collapsed);
  };
  applyCollapsed(!sidebarSearchQuery()&&!!sidebarProjectCollapse[project.id]);
  disclosure.onclick=()=>setCollapsed(disclosure.getAttribute('aria-expanded')==='true');
  disclosure.addEventListener('keydown',event=>{if(!['ArrowLeft','ArrowRight'].includes(event.key))return;event.preventDefault();event.stopPropagation();setCollapsed(event.key==='ArrowLeft')});
  collapse.addEventListener('keydown',event=>{if(event.key==='ArrowLeft'){event.preventDefault();event.stopPropagation();setCollapsed(true)}});
  group.append(collapse);list.append(group);
 }
 syncLibraryHeading('projects',list.children.length>0);syncProjectRows();applySidebarSearch();
}


$('#sidebarNewProject').onclick=()=>showWorkspaceName('project');
$$('[data-library-toggle]').forEach(button=>{const key=button.dataset.libraryToggle,panel=$('#'+key+'SidebarCollapse');function apply(collapsed){if(button.disabled)collapsed=true;button.setAttribute('aria-expanded',String(!collapsed));panel.classList.toggle('is-collapsed',collapsed);panel.inert=collapsed;panel.setAttribute('aria-hidden',String(collapsed))}try{apply(localStorage.getItem('mist-sidebar-'+key+'-collapsed')==='true')}catch{}button.onclick=()=>{const collapsed=button.getAttribute('aria-expanded')==='true';apply(collapsed);try{localStorage.setItem('mist-sidebar-'+key+'-collapsed',String(collapsed))}catch{}}});
let projectsHubLayout='grid';try{projectsHubLayout=localStorage.getItem('mist-projects-layout')==='list'?'list':'grid'}catch{}
function projectActivity(project){const times=[Number(project.createdAt)||0,Number(project.updatedAt)||0];for(const chat of chats.filter(item=>item.projectId===project.id)){times.push(Number(chat.createdAt)||0);for(const message of chat.messages||[]){const time=typeof message.sentAt==='number'?message.sentAt:Date.parse(message.sentAt);if(Number.isFinite(time))times.push(time)}}return Math.max(...times)}
function projectActivityLabel(time){if(!time)return 'Sem atividade recente';const today=new Date(),date=new Date(time);if(date.toDateString()===today.toDateString())return 'Hoje';const yesterday=new Date();yesterday.setDate(yesterday.getDate()-1);if(date.toDateString()===yesterday.toDateString())return 'Ontem';return date.toLocaleDateString('pt-BR',{day:'2-digit',month:'short'})}
function renderProjectsHub(){
 const grid=$('#projectsGrid'),query=$('#projectsHubSearch').value.trim().toLocaleLowerCase('pt-BR'),sort=$('#projectsHubSort').value;
 const projects=workspaceProjects.filter(project=>(project.name+' '+(project.description||'')).toLocaleLowerCase('pt-BR').includes(query));
 projects.sort((a,b)=>sort==='name'?a.name.localeCompare(b.name,'pt-BR'):sort==='newest'?(Number(b.createdAt)||0)-(Number(a.createdAt)||0):projectActivity(b)-projectActivity(a));
 $('#projectsSearchCount').textContent=query?projects.length+' '+(projects.length===1?'resultado':'resultados'):'';
 grid.dataset.layout=projectsHubLayout;
 grid.replaceChildren(...projects.map(projectFolderCard));
 $('#projectsEmpty').hidden=workspaceProjects.length>0;
 $('#projectsSearchEmpty').hidden=!workspaceProjects.length||projects.length>0;
 $('.projects-hub-toolbar').hidden=!workspaceProjects.length;
 if(!workspaceProjects.length&&!$('#projectsHubSearchPanel').hidden)setProjectsHubSearch(false);
 $$('[data-project-layout]').forEach(button=>button.setAttribute('aria-pressed',String(button.dataset.projectLayout===projectsHubLayout)));
}
function projectFolderCard(project){
 const card=document.createElement('article');
 card.className='project-hub-card';
 card.style.setProperty('--project-color',projectColor(project.color));
 const open=document.createElement('button');
 open.className='project-hub-open';
 open.type='button';
 open.setAttribute('aria-label','Abrir projeto '+project.name);
 const badge=document.createElement('span');
 badge.className='project-badge project-hub-badge';
 badge.innerHTML=projectIconMarkup(project.icon);
 applyProjectAppearance(badge,project);
 const title=document.createElement('strong');
 title.textContent=project.name;
 const body=document.createElement('span');
 body.className='project-hub-copy';
 const activity=document.createElement('span');
 activity.className='project-hub-activity';
 activity.textContent=projectActivityLabel(projectActivity(project));
 body.append(title,activity);
 if(project.description)open.title=project.description;
 open.append(badge,body);
 open.onclick=()=>openProject(project.id);
 const more=document.createElement('button');
 more.className='project-hub-more';
 more.type='button';
 more.setAttribute('aria-label','Opções de '+project.name);
 more.title='Opções do projeto';
 more.innerHTML='<svg viewBox="0 0 24 24"><use href="#i-more"></use></svg>';
 more.onclick=()=>openConversationPopup(more,[{label:'Personalizar projeto',action:()=>chooseProjectIcon(project.id)},{label:'Nova conversa',action:()=>createProjectConversation(project.id)},{label:'Trazer conversa existente',action:()=>showProjectChatPicker(project.id)}]);
 card.append(open,more);
 return card;
}
function setProjectsHubSearch(open,{focus=open}={}){
 const field=$('#projectsHubSearch');
 $('#projectsHubSearchPanel').hidden=!open;
 $('#projectsSearchToggle').setAttribute('aria-expanded',String(open));
 if(focus){field.focus({preventScroll:true});field.select()}
 else if(!open&&field.value){field.value='';renderProjectsHub()}
}
const projectSearchControl=$('.projects-hub-search-control');
let projectSearchHovered=false;
function dismissProjectSearchIfIdle(focusTarget){
 if(!projectSearchHovered&&!projectSearchControl.contains(focusTarget)&&!$('#projectsHubSearch').value.trim())setProjectsHubSearch(false);
}
projectSearchControl.addEventListener('pointerenter',event=>{
 if(event.pointerType!=='mouse')return;
 projectSearchHovered=true;
 setProjectsHubSearch(true,{focus:false});
});
projectSearchControl.addEventListener('pointerleave',event=>{
 if(event.pointerType!=='mouse')return;
 projectSearchHovered=false;
 dismissProjectSearchIfIdle(document.activeElement);
});
projectSearchControl.addEventListener('focusout',event=>dismissProjectSearchIfIdle(event.relatedTarget));
$('#projectsSearchToggle').onclick=()=>setProjectsHubSearch(true);
$('#projectsHubSearch').addEventListener('keydown',event=>{
 if(event.key!=='Escape')return;
 event.preventDefault();
 event.stopPropagation();
 setProjectsHubSearch(false);
 $('#projectsSearchToggle').focus();
});
$('#projectsHubSearch').oninput=renderProjectsHub;
$('#projectsHubSort').onchange=renderProjectsHub;
$('#projectsClearSearch').onclick=()=>{$('#projectsHubSearch').value='';renderProjectsHub();$('#projectsHubSearch').focus()};
$$('[data-project-layout]').forEach(button=>button.onclick=()=>{
 projectsHubLayout=button.dataset.projectLayout;
 try{localStorage.setItem('mist-projects-layout',projectsHubLayout)}catch{}
 renderProjectsHub();
 closeProjectSortMenu();
 $('#projectSortToggle').focus();
});
let projectNotebookAnimation=null,projectNotebookHeightAnimation=null,projectNotebookRevision=0;
function updateProjectNotebookIndicator(){const tabs=$('.project-information-dialog .project-notebook-tabs'),button=tabs.querySelector('[aria-selected=true]');if(!button||!$('#projectInformationDialog').open)return;tabs.style.setProperty('--notebook-tab-x',button.offsetLeft+'px');tabs.style.setProperty('--notebook-tab-width',button.offsetWidth+'px')}
function setProjectNotebook(key){if(!['context','notes'].includes(key))return;const revision=++projectNotebookRevision;projectNotebookAnimation?.cancel();projectNotebookHeightAnimation?.cancel();projectNotebookAnimation=null;projectNotebookHeightAnimation=null;const context=$('#projectContextPanel'),notes=$('#projectNotesPanel'),target=key==='context'?context:notes,current=!context.hidden?context:notes,dialog=$('#projectInformationDialog'),deck=$('.project-notebook-deck');$$('[data-project-notebook]').forEach(button=>{const active=button.dataset.projectNotebook===key;button.setAttribute('aria-selected',String(active));button.tabIndex=active?0:-1});updateProjectNotebookIndicator();const apply=()=>{context.hidden=key!=='context';notes.hidden=key!=='notes'};if(current===target||!dialog.open||!projectMotionEnabled()||!current.animate){apply();queueProjectFieldGrowth();return}const previousHeight=deck.getBoundingClientRect().height,old=current.animate([{opacity:1,transform:'translateX(0)'},{opacity:0,transform:'translateX('+(key==='notes'?-4:4)+'px)'}],{duration:75,easing:'ease-in',fill:'forwards'});projectNotebookAnimation=old;old.finished.catch(()=>{}).then(()=>{if(revision!==projectNotebookRevision)return;old.cancel();apply();if(!dialog.open){projectNotebookAnimation=null;return}if(projectFieldFrame!==null){cancelAnimationFrame(projectFieldFrame);projectFieldFrame=null}growProjectFields();const nextHeight=deck.getBoundingClientRect().height;projectNotebookAnimation=target.animate([{opacity:0,transform:'translateX('+(key==='notes'?5:-5)+'px)'},{opacity:1,transform:'translateX(0)'}],{duration:170,easing:'cubic-bezier(.2,.7,.25,1)'});if(Math.abs(previousHeight-nextHeight)>1)projectNotebookHeightAnimation=deck.animate([{height:previousHeight+'px'},{height:nextHeight+'px'}],{duration:190,easing:'cubic-bezier(.2,.7,.25,1)'})})}

$$('[data-project-notebook]').forEach(button=>{button.onclick=()=>setProjectNotebook(button.dataset.projectNotebook);button.onkeydown=event=>{if(!['ArrowLeft','ArrowRight','Home','End'].includes(event.key))return;event.preventDefault();const key=event.key==='Home'?'context':event.key==='End'?'notes':button.dataset.projectNotebook==='context'?'notes':'context';setProjectNotebook(key);$('[data-project-notebook="'+key+'"]').focus()}});
function syncProjectFolderView(){const exists=workspaceProjects.some(project=>project.id===selectedProjectId);$('#projectsOverview').hidden=exists;$('#projectDetail').hidden=!exists;if(exists)renderProjectDetailChats();else renderProjectsHub()}
$('#createFirstProject').onclick=()=>showWorkspaceName('project');

$('#projectFolderSearch').oninput=()=>{$('#projectFolderSearchClear').hidden=!$('#projectFolderSearch').value;renderProjectDetailChats()};

$('#projectContext').oninput=event=>{const project=workspaceProjects.find(item=>item.id===selectedProjectId);if(!project)return;project.context=event.target.value;project.updatedAt=Date.now();saveWorkspaceCollections();showProjectInfoSaved()};
const previousProjectNotesInput=$('#projectNotes').oninput;
$('#projectNotes').oninput=event=>{previousProjectNotesInput(event);showProjectInfoSaved()};
function showProjectInfoSaved(){}

renderSidebarProjects();
let appNavigation=[],appNavigationIndex=-1,appNavigationRestoring=false;
function appNavigationState(){return {page:route,chat:route==='chat'?selected:null,project:route==='projects'?selectedProjectId:null}}
function updateAppHistoryControls(){$('#appBack').disabled=appNavigationIndex<=0;$('#appForward').disabled=appNavigationIndex>=appNavigation.length-1}
function recordAppNavigation(){if(appNavigationRestoring){updateAppHistoryControls();return}const state=appNavigationState(),current=appNavigation[appNavigationIndex];if(current&&JSON.stringify(current)===JSON.stringify(state)){updateAppHistoryControls();return}appNavigation=appNavigation.slice(0,appNavigationIndex+1);appNavigation.push(state);if(appNavigation.length>80)appNavigation.shift();appNavigationIndex=appNavigation.length-1;updateAppHistoryControls()}
function travelAppNavigation(delta){const index=appNavigationIndex+delta;if(index<0||index>=appNavigation.length)return;const state=appNavigation[index];appNavigationIndex=index;appNavigationRestoring=true;try{if(state.page==='chat'&&chats.some(chat=>chat.id===state.chat)){selected=state.chat;persist();renderMessages()}selectedProjectId=state.project&&workspaceProjects.some(project=>project.id===state.project)?state.project:null;if(state.page==='projects'&&selectedProjectId)openProject(selectedProjectId);else navigate(state.page)}finally{appNavigationRestoring=false;updateAppHistoryControls()}}
$('#appBack').onclick=()=>{travelAppNavigation(-1);$('#mainMenuToggle').focus({preventScroll:true})};
$('#appForward').onclick=()=>{travelAppNavigation(1);$('#mainMenuToggle').focus({preventScroll:true})};
function closeMainAppMenu(){$('#mainAppMenu').hidden=true;$('#mainMenuToggle').setAttribute('aria-expanded','false')}
$('#mainMenuToggle').onclick=()=>{const menu=$('#mainAppMenu'),opening=menu.hidden;closeComposerMenus();closeConversationPopup();closeMainAppMenu();if(opening){menu.hidden=false;$('#mainMenuToggle').setAttribute('aria-expanded','true');const rect=$('#mainMenuToggle').getBoundingClientRect();menu.style.left=Math.max(8,rect.left)+'px';menu.style.top=rect.bottom+7+'px';menu.querySelector('button:not(:disabled)').focus()}};
$('#menuNewChat').onclick=()=>{closeMainAppMenu();$('#newChat').click()};
$$('[data-menu-page]').forEach(button=>button.onclick=()=>{if(button.dataset.menuPage==='projects')selectedProjectId=null;navigate(button.dataset.menuPage)});
document.addEventListener('click',event=>{if(!event.target.closest('#mainAppMenu,#mainMenuToggle'))closeMainAppMenu()});
document.addEventListener('keydown',event=>{if(event.key==='Escape'&&!$('#mainAppMenu').hidden){closeMainAppMenu();$('#mainMenuToggle').focus()}});
window.addEventListener('resize',closeMainAppMenu);
$('#windowExpand').onclick=async()=>{try{if(document.fullscreenElement)await document.exitFullscreen();else if(document.documentElement.requestFullscreen)await document.documentElement.requestFullscreen();else notify('A expansão de janela não está disponível neste navegador.')}catch{notify('Este navegador não permite expandir a janela por esse botão.')}};
document.addEventListener('fullscreenchange',()=>{const expanded=!!document.fullscreenElement,button=$('#windowExpand');button.setAttribute('aria-pressed',String(expanded));button.setAttribute('aria-label',expanded?'Restaurar':'Expandir');button.dataset.tooltip=expanded?'Restaurar':'Expandir';button.querySelector('use').setAttribute('href',expanded?'#i-title-restore':'#i-title-max')});
$('#windowMinimize').onclick=()=>notify('Para minimizar, use os controles da janela do navegador.');
$('#windowClose').onclick=()=>notify('Para fechar, use os controles da janela ou aba do navegador.');

// The desktop window already has native minimize, maximize and close controls.
if(window.MistDesktop)document.querySelector('.mist-window-controls').style.display='none';

function sidebarSearchQuery(){return $('#sidebarSearch').value.trim().normalize('NFD').replace(/[\u0300-\u036f]/g,'').toLocaleLowerCase('pt-BR')}
function sidebarMatches(value){const query=sidebarSearchQuery();return !query||String(value).normalize('NFD').replace(/[\u0300-\u036f]/g,'').toLocaleLowerCase('pt-BR').includes(query)}
function syncSidebarSearchResults(){const searching=!!sidebarSearchQuery(),groups=[['archived',Array.from($('#archivedSidebarList').querySelectorAll('.chat-row')).filter(row=>!row.hidden).length],['projects',Array.from($('#projectsSidebarList').children).filter(group=>!group.hidden).length],['conversations',Array.from($('#chatList').querySelectorAll('.chat-row')).filter(row=>!row.hidden).length]];$('#sidebarSearchClear').hidden=!searching;$('#sidebarSearchShortcut').hidden=searching;$('#sidebarSearchEmpty').hidden=!searching||groups.some(([,count])=>count>0);for(const [key,count] of groups){const button=key==='conversations'?$('#conversationSort'):$('[data-library-toggle="'+key+'"]'),panel=key==='conversations'?$('#conversationCollapse'):$('#'+key+'SidebarCollapse');button.closest('.conversation-heading').hidden=searching&&!count;panel.hidden=searching&&!count;if(searching&&count){button.setAttribute('aria-expanded','true');panel.classList.remove('is-collapsed');panel.inert=false;panel.setAttribute('aria-hidden','false')}}if(!searching)applyConversationCollapse()}
function clearSidebarSearch(render=true){if(sidebarSearchFrame!==null){cancelAnimationFrame(sidebarSearchFrame);sidebarSearchFrame=null}$('#sidebarSearch').value='';if(render)runSidebarSearch();else sidebarSearchMode=false}
function sidebarSearchText(value){return String(value||'').normalize('NFD').replace(/[\u0300-\u036f]/g,'').toLocaleLowerCase('pt-BR')}
function applySidebarSearch(){const query=sidebarSearchQuery(),chatMap=new Map(chats.map(chat=>[chat.id,chat])),projectMap=new Map(workspaceProjects.map(project=>[project.id,project]));for(const id of ['chatList','archivedSidebarList']){for(const row of $('#'+id).querySelectorAll('.chat-row')){if(row.dataset.searchText===undefined)row.dataset.searchText=MistCore.searchText(chatMap.get(row.dataset.chatId));row.hidden=!!query&&!row.dataset.searchText.includes(query)}}for(const group of $('#projectsSidebarList').children){const project=projectMap.get(group.dataset.projectId);if(!project)continue;if(group.dataset.searchText===undefined)group.dataset.searchText=sidebarSearchText(project.name+' '+(project.description||''));const projectMatch=!query||group.dataset.searchText.includes(query);let childMatch=false;for(const row of group.querySelectorAll('.project-chat-row')){if(row.dataset.searchText===undefined)row.dataset.searchText=MistCore.searchText(chatMap.get(row.dataset.chatId));const match=projectMatch||row.dataset.searchText.includes(query);row.hidden=!match;childMatch=childMatch||match}group.hidden=!projectMatch&&!childMatch}const pinned=Array.from($('#archivedSidebarList').querySelectorAll('.chat-row')).some(row=>!row.hidden);syncLibraryHeading('archived',pinned);syncLibraryHeading('projects',Array.from($('#projectsSidebarList').children).some(group=>!group.hidden));syncSidebarSearchResults()}
function runSidebarSearch(){sidebarSearchFrame=null;const searching=!!sidebarSearchQuery();if(searching!==sidebarSearchMode){sidebarSearchMode=searching;renderSidebarProjects()}else applySidebarSearch()}
function scheduleSidebarSearch(){const searching=!!sidebarSearchQuery();$('#sidebarSearchClear').hidden=!searching;$('#sidebarSearchShortcut').hidden=searching;if(sidebarSearchComposing)return;if(sidebarSearchFrame!==null)cancelAnimationFrame(sidebarSearchFrame);sidebarSearchFrame=requestAnimationFrame(runSidebarSearch)}
$('#sidebarSearch').oninput=()=>{if(!conversationPopup.hidden)closeConversationPopup();scheduleSidebarSearch()};
$('#sidebarSearch').addEventListener('compositionstart',()=>{sidebarSearchComposing=true});
$('#sidebarSearch').addEventListener('compositionend',()=>{sidebarSearchComposing=false;scheduleSidebarSearch()});
$('#sidebarSearchClear').onclick=()=>{clearSidebarSearch();$('#sidebarSearch').focus()};
$('#sidebarSearch').addEventListener('keydown',event=>{if(event.key==='Escape'&&sidebarSearchQuery()){event.stopPropagation();clearSidebarSearch()}});
$('#sidebarSearchShortcut').textContent='/';
document.addEventListener('keydown',event=>{if((event.ctrlKey||event.metaKey)&&event.key.toLowerCase()==='k'){if($('#commandPalette').open){event.preventDefault();closeCommandPalette();return}if(!document.querySelector('dialog[open]')){event.preventDefault();openCommandPalette()}return}if(event.key==='/'&&!event.ctrlKey&&!event.metaKey&&!event.altKey&&!event.target.closest('input,textarea,select,[contenteditable=true]')&&!document.querySelector('dialog[open]')){event.preventDefault();if(route==='projects'){if(selectedProjectId){$('#projectFolderSearch').focus();$('#projectFolderSearch').select()}else if(!$('.projects-hub-toolbar').hidden)setProjectsHubSearch(true);return}if(route!=='chat')navigate('chat');const mobile=matchMedia('(max-width:700px)').matches;if(mobile&&!$('#sidebar').classList.contains('show')||!mobile&&document.body.classList.contains('sidebar-collapsed'))$('#toggleSidebar').click();$('#sidebarSearch').focus()}});

function closeProjectSortMenu(){$('#projectSortMenu').hidden=true;$('#projectSortToggle').setAttribute('aria-expanded','false')}
function positionProjectSortMenu(){const rect=$('#projectSortToggle').getBoundingClientRect(),menu=$('#projectSortMenu');menu.style.left=Math.max(8,Math.min(rect.right-menu.offsetWidth,innerWidth-menu.offsetWidth-8))+'px';menu.style.top=Math.max(8,rect.bottom+menu.offsetHeight+6>innerHeight?rect.top-menu.offsetHeight-6:rect.bottom+6)+'px'}
$('#projectSortToggle').onclick=()=>{const opening=$('#projectSortMenu').hidden;closeProjectSortMenu();if(opening){$('#projectSortMenu').hidden=false;$('#projectSortToggle').setAttribute('aria-expanded','true');positionProjectSortMenu();$('#projectSortMenu [aria-selected=true]').focus()}};
$$('[data-project-sort]').forEach(button=>button.onclick=()=>{$('#projectsHubSort').value=button.dataset.projectSort;$('#projectSortToggle').setAttribute('aria-label','Ordenar projetos: '+button.textContent.trim());$$('[data-project-sort]').forEach(option=>option.setAttribute('aria-selected',String(option===button)));$('#projectsHubSort').dispatchEvent(new Event('change',{bubbles:true}));closeProjectSortMenu();$('#projectSortToggle').focus()});
$('#projectSortMenu').addEventListener('keydown',event=>{const buttons=$$('[data-project-sort]'),index=buttons.indexOf(document.activeElement);if(event.key==='Escape'){event.preventDefault();event.stopPropagation();closeProjectSortMenu();$('#projectSortToggle').focus();return}if(event.key==='Tab'){
 const items=[...buttons,...$$('[data-project-layout]')],current=items.indexOf(document.activeElement);
 if(event.shiftKey?current===0:current===items.length-1){
  event.preventDefault();
  closeProjectSortMenu();
  $(event.shiftKey?'#projectSortToggle':'#createProject').focus();
 }
 return;
}
if(index<0||!['ArrowDown','ArrowUp','Home','End'].includes(event.key))return;event.preventDefault();const next=event.key==='Home'?0:event.key==='End'?buttons.length-1:(index+(event.key==='ArrowDown'?1:-1)+buttons.length)%buttons.length;buttons[next].focus()});
$('#projectSortToggle').addEventListener('keydown',event=>{if(['ArrowDown','ArrowUp'].includes(event.key)&&$('#projectSortMenu').hidden){event.preventDefault();$('#projectSortToggle').click()}});
document.addEventListener('click',event=>{if(!event.target.closest('#projectSortMenu,#projectSortToggle'))closeProjectSortMenu()});
window.addEventListener('resize',closeProjectSortMenu);document.addEventListener('scroll',event=>{if(!$('#projectSortMenu').contains(event.target))closeProjectSortMenu()},true);
$('#projectFolderSearchClear').onclick=()=>{$('#projectFolderSearch').value='';$('#projectFolderSearchClear').hidden=true;renderProjectDetailChats();$('#projectFolderSearch').focus()};
$('#projectFolderSearch').addEventListener('keydown',event=>{if(event.key==='Escape'&&event.target.value){event.preventDefault();event.stopPropagation();$('#projectFolderSearchClear').click()}});
const projectAutoFields=$$('#projectContext,#projectNotes,#projectCustomDescription');let projectFieldFrame=null;
function growProjectFields(){projectFieldFrame=null;for(const field of projectAutoFields){if(!field.getClientRects().length)continue;const style=getComputedStyle(field),minimum=parseFloat(style.minHeight)||80,maximum=parseFloat(style.maxHeight)||320;field.style.height='auto';const needed=field.scrollHeight+(parseFloat(style.borderTopWidth)||0)+(parseFloat(style.borderBottomWidth)||0);field.style.height=Math.min(maximum,Math.max(minimum,needed))+'px';field.style.overflowY=needed>maximum?'auto':'hidden'}}
function queueProjectFieldGrowth(){if(projectFieldFrame===null)projectFieldFrame=requestAnimationFrame(growProjectFields)}
projectAutoFields.forEach(field=>field.addEventListener('input',queueProjectFieldGrowth));
new MutationObserver(records=>{if(records.some(record=>projectAutoFields.some(field=>record.target===field||record.target.contains(field))))queueProjectFieldGrowth()}).observe(document.body,{subtree:true,attributes:true,attributeFilter:['hidden','open']});
window.addEventListener('resize',queueProjectFieldGrowth);queueProjectFieldGrowth();

let projectConversationMenuTimer=null;
function closeProjectConversationActions(immediate=false){const menu=$('#projectConversationActions');clearTimeout(projectConversationMenuTimer);$('#projectDetailAdd').setAttribute('aria-expanded','false');if(menu.hidden)return;if(immediate||!projectMotionEnabled()){menu.hidden=true;menu.classList.remove('is-leaving');return}menu.classList.add('is-leaving');projectConversationMenuTimer=setTimeout(()=>{menu.hidden=true;menu.classList.remove('is-leaving')},130)}
function toggleProjectConversationActions(){const menu=$('#projectConversationActions'),opening=menu.hidden||menu.classList.contains('is-leaving');closeProjectConversationActions(true);if(!opening||!selectedProjectId)return;closeConversationPopup();closeProjectSortMenu();menu.hidden=false;$('#projectDetailAdd').setAttribute('aria-expanded','true');const rect=$('#projectDetailAdd').getBoundingClientRect(),above=rect.bottom+menu.offsetHeight+7>innerHeight;menu.style.left=Math.max(8,Math.min(rect.right-menu.offsetWidth,innerWidth-menu.offsetWidth-8))+'px';menu.style.top=Math.max(8,above?rect.top-menu.offsetHeight-7:rect.bottom+7)+'px';menu.style.transformOrigin=above?'bottom right':'top right';$('#projectActionNew').focus()}
$('#projectActionNew').onclick=()=>{const id=selectedProjectId;closeProjectConversationActions(true);createProjectConversation(id)};
$('#projectActionBring').onclick=()=>{const id=selectedProjectId;closeProjectConversationActions(true);showProjectChatPicker(id)};
document.addEventListener('click',event=>{if(!event.target.closest('#projectDetailAdd,#projectConversationActions'))closeProjectConversationActions()});
$('#projectConversationActions').addEventListener('keydown',event=>{const options=[$('#projectActionNew'),$('#projectActionBring')],index=options.indexOf(document.activeElement);if(event.key==='Escape'){event.preventDefault();event.stopPropagation();closeProjectConversationActions();$('#projectDetailAdd').focus();return}if(event.key==='Tab'){closeProjectConversationActions(true);$('#projectDetailAdd').focus();return}if(!['ArrowDown','ArrowUp','Home','End'].includes(event.key))return;event.preventDefault();const next=event.key==='Home'?0:event.key==='End'?1:(index+1)%2;options[next].focus()});
$('#projectDetailAdd').addEventListener('keydown',event=>{if(['ArrowDown','ArrowUp'].includes(event.key)&&$('#projectConversationActions').hidden){event.preventDefault();toggleProjectConversationActions()}});
window.addEventListener('resize',()=>closeProjectConversationActions(true));
document.addEventListener('scroll',event=>{if(!$('#projectConversationActions').contains(event.target))closeProjectConversationActions(true)},true);

let hoveredWindowControl=null;
function highlightWindowControl(button){const group=$('.mist-window-controls'),highlight=$('.window-control-highlight');if(!button){group.classList.remove('has-window-highlight');hoveredWindowControl=null;return}const rect=button.getBoundingClientRect(),parent=group.getBoundingClientRect();highlight.style.width=Math.max(20,rect.width-8)+'px';highlight.style.setProperty('--window-highlight-x',(rect.left-parent.left+4)+'px');group.dataset.windowHighlight=button.id==='windowClose'?'close':'normal';group.classList.add('has-window-highlight');hoveredWindowControl=button}
$('.mist-window-controls').addEventListener('pointerover',event=>{const button=event.target.closest('.mist-window-button');if(button)highlightWindowControl(button)});
$('.mist-window-controls').addEventListener('pointerleave',()=>{const focused=$('.mist-window-controls .mist-window-button:focus-visible');highlightWindowControl(focused)});
$('.mist-window-controls').addEventListener('focusin',event=>{if(event.target.matches('.mist-window-button:focus-visible'))highlightWindowControl(event.target)});
$('.mist-window-controls').addEventListener('focusout',()=>requestAnimationFrame(()=>{if(!$('.mist-window-controls').contains(document.activeElement)&&!$('.mist-window-controls').matches(':hover'))highlightWindowControl(null)}));
window.addEventListener('resize',()=>{if(hoveredWindowControl)highlightWindowControl(hoveredWindowControl)});


let commandItems=[],commandMatches=[],commandIndex=0,commandClosing=false,commandRecent=[],commandFrame=null,commandComposing=false,commandKeyboardSelection=false,commandPointerStart=null,commandOpener=null;
const commandNodePool=new Map();
try{const saved=JSON.parse(localStorage.getItem('mist-command-recent')||'[]');if(Array.isArray(saved))commandRecent=saved.filter(key=>typeof key==='string').slice(0,20)}catch{}
function commandNormalize(value){return String(value||'').normalize('NFD').replace(/[\u0300-\u036f]/g,'').toLocaleLowerCase('pt-BR')}
function commandQueryParts(value){const raw=String(value||'').trimStart(),prefix=/^[@#>]/.test(raw)?raw[0]:'';return {prefix,query:(prefix?raw.slice(1):raw).trim()}}
function prepareCommandItem(item){const aliases={'page:chat':'chat chats mensagens','page:projects':'pastas trabalho','page:gallery':'galeria imagens fotos','page:coding':'codigo programar html css javascript','page:memory':'lembrancas memoria','page:settings':'preferencias ajustes configuracao','action:new-chat':'criar iniciar mensagem','action:new-project':'criar pasta'};return {...item,keywords:aliases[item.id]||item.keywords||'',searchLabel:commandNormalize(item.label),searchMeta:commandNormalize(item.description+' '+(aliases[item.id]||item.keywords||''))}}
function commandMatchScore(item,query){const needle=commandNormalize(query).trim(),label=item.searchLabel??commandNormalize(item.label),meta=item.searchMeta??commandNormalize((item.description||'')+' '+(item.keywords||''));if(!needle)return 0;if(label===needle)return -220;if(label.startsWith(needle))return -130+Math.min(label.length-needle.length,20);const exact=label.indexOf(needle);if(exact>=0)return -85+exact;let score=0;for(const token of needle.split(/\s+/)){const position=label.indexOf(token);if(position>=0){score+=position+(position===0?-30:-10);continue}if(meta.includes(token)){score+=45+meta.indexOf(token);continue}let cursor=0,gap=0,last=-1;for(const char of token){const found=label.indexOf(char,cursor);if(found<0)return Infinity;gap+=last<0?found:found-last-1;last=found;cursor=found+1}score+=95+gap+Math.max(0,label.length-token.length)}return score}
function buildCommandItems(){const items=[];for(const chat of chats.filter(chat=>hasConversationContent(chat)&&!chat.archivedAt).sort((a,b)=>conversationActivity(b)-conversationActivity(a))){const project=workspaceProjects.find(item=>item.id===chat.projectId);items.push({id:'chat:'+chat.id,type:'chat',label:chat.title,description:project?project.name:(chat.messages.length?chat.messages.length+' mensagens':'Conversa vazia'),keywords:MistCore.searchText(chat),icon:'chat',action:()=>{clearSidebarSearch(false);openProjectConversation(chat)}})}for(const project of workspaceProjects)items.push({id:'project:'+project.id,type:'project',label:project.name,description:project.description||'Projeto',project,icon:project.icon,action:()=>{clearSidebarSearch(false);openProject(project.id)}});items.push({id:'action:new-chat',type:'action',label:'Nova conversa',description:'Começar um chat',icon:'new',action:()=>$('#newChat').click()},{id:'action:new-project',type:'action',label:'Novo projeto',description:'Reunir conversas e contexto',icon:'folder',action:()=>showWorkspaceName('project')});for(const [page,label,icon] of [['chat','Conversas','chat'],['projects','Projetos','projects'],['gallery','Imagens','gallery'],['memory','Memórias','memory'],['settings','Configurações','settings']])items.push({id:'page:'+page,type:'page',label,description:'Abrir aba',icon,action:()=>{if(page==='projects')selectedProjectId=null;navigate(page)}});items.push({id:'action:theme',type:'action',label:'Alternar tema',description:'Aplicar '+({dark:'Padrão noturno',light:'Padrão claro',starry:'Céu estrelado'}[nextThemeId()]),icon:'atmosphere',keywords:'aparencia claro escuro ceu estrelado estrelas',action:()=>setTheme(nextThemeId())});return items.map(prepareCommandItem)}
function openCommandPalette(){if(commandClosing||document.querySelector('dialog[open]'))return;commandOpener=$('#mainAppMenu').contains(document.activeElement)?$('#mainMenuToggle'):document.activeElement;closeComposerMenus();closeMainAppMenu();closeConversationPopup();closeProjectSortMenu();closeProjectConversationActions(true);commandItems=buildCommandItems();commandNodePool.clear();$('#commandQuery').value='';commandIndex=0;commandKeyboardSelection=false;renderCommandResults();$('#commandLauncher').setAttribute('aria-expanded','true');$('#commandQuery').setAttribute('aria-expanded','true');$('#commandPalette').showModal();$('#commandQuery').focus({preventScroll:true});$('#commandResults').scrollTop=0;requestAnimationFrame(()=>positionCommandHighlight(true))}
function closeCommandPalette(action=null){const dialog=$('#commandPalette');if(!dialog.open||commandClosing)return;commandClosing=true;$('#commandSelectionGlide').classList.remove('is-visible');if(commandFrame!==null){cancelAnimationFrame(commandFrame);commandFrame=null}$('#commandLauncher').setAttribute('aria-expanded','false');const finish=()=>{dialog.close();$('#commandQuery').setAttribute('aria-expanded','false');dialog.classList.remove('is-closing');commandClosing=false;commandComposing=false;commandPointerStart=null;if(action)action();else if(commandOpener?.isConnected)commandOpener.focus({preventScroll:true})};if(!projectMotionEnabled()||!dialog.animate){finish();return}dialog.classList.add('is-closing');const animation=dialog.animate([{opacity:1,transform:'translateY(0) scale(1)'},{opacity:0,transform:'translateY(-4px) scale(.99)'}],{duration:120,easing:'cubic-bezier(.4,0,1,1)',fill:'forwards'});animation.finished.catch(()=>{}).then(()=>{animation.cancel();finish()})}
function commandVisibleMatches(items,value){const {prefix,query}=commandQueryParts(value),recent=new Map(commandRecent.map((id,index)=>[id,index]));const matches=items.filter(item=>!prefix||(prefix==='@'?item.type==='chat':prefix==='#'?item.type==='project':['action','page'].includes(item.type))).map((item,index)=>({item,index,score:commandMatchScore(item,query)})).filter(entry=>Number.isFinite(entry.score));matches.sort((a,b)=>a.score-b.score||(recent.get(a.item.id)??100)-(recent.get(b.item.id)??100)||a.index-b.index);if(!prefix&&!query){const used=new Set(),chosen=[],add=item=>{if(item&&!used.has(item.id)){used.add(item.id);chosen.push(item)}};commandRecent.slice(0,3).forEach(id=>add(items.find(item=>item.id===id)));items.filter(item=>item.type==='chat').slice(0,4).forEach(add);items.filter(item=>item.type==='project').slice(0,3).forEach(add);['action:new-chat','action:new-project','page:creations','page:settings'].forEach(id=>add(items.find(item=>item.id===id)));return chosen.slice(0,12)}return matches.slice(0,40).map(entry=>entry.item)}
function commandHighlight(element,text,query){const normalized=commandNormalize(text),ranges=[];for(const token of commandNormalize(query).split(/\s+/).filter(Boolean)){let found=normalized.indexOf(token);if(found>=0){ranges.push([found,found+token.length]);continue}let cursor=0,positions=[];for(const char of token){const index=normalized.indexOf(char,cursor);if(index<0){positions=[];break}positions.push(index);cursor=index+1}positions.forEach(index=>ranges.push([index,index+1]))}const chars=Array.from(String(text)),fragment=document.createDocumentFragment();let offset=0,plain='',marked='',lastMarked=false;const flush=()=>{if(marked){const mark=document.createElement('mark');mark.textContent=marked;fragment.append(mark);marked=''}if(plain){fragment.append(document.createTextNode(plain));plain=''}};for(const char of chars){const length=commandNormalize(char).length,match=ranges.some(([start,end])=>offset<end&&offset+length>start);if(match!==lastMarked)flush();if(match)marked+=char;else plain+=char;lastMarked=match;offset+=length}flush();element.replaceChildren(fragment)}
function commandIsCurrent(item){return item.type==='chat'?route==='chat'&&item.id==='chat:'+selected:item.type==='project'?route==='projects'&&item.id==='project:'+selectedProjectId:item.type==='page'&&item.id==='page:'+route}
function commandResultNode(item){let cached=commandNodePool.get(item.id);if(cached)return cached;const button=document.createElement('button');button.type='button';button.id='command-option-'+commandNodePool.size;button.className='command-result';button.setAttribute('role','option');button.setAttribute('aria-selected','false');button.tabIndex=-1;const icon=document.createElement('span');icon.className='command-result-icon';if(item.project){icon.innerHTML=projectIconMarkup(item.project.icon,item.project.badge);icon.style.color=projectColor(item.project.color)}else icon.innerHTML='<svg viewBox="0 0 24 24" aria-hidden="true"><use href="#i-'+item.icon+'"></use></svg>';const copy=document.createElement('span');copy.className='command-result-copy';const title=document.createElement('strong'),description=document.createElement('small');copy.append(title,description);const kind=document.createElement('span');kind.className='command-result-kind';button.append(icon,copy,kind);button.onclick=()=>{flushCommandResults();const index=commandMatches.findIndex(match=>match.id===item.id);if(index>=0)executeCommand(index)};button.addEventListener('pointermove',event=>{if(!(event.movementX||event.movementY))return;const index=commandMatches.findIndex(match=>match.id===item.id);if(index>=0&&commandIndex!==index){commandIndex=index;commandKeyboardSelection=false;syncCommandSelection(false)}});cached={button,title,description,kind,highlightKey:null};commandNodePool.set(item.id,cached);return cached}
function renderCommandResults(){if(commandFrame!==null)cancelAnimationFrame(commandFrame);commandFrame=null;const value=$('#commandQuery').value,{prefix,query}=commandQueryParts(value),previousId=commandKeyboardSelection?commandMatches[commandIndex]?.id:null;commandMatches=commandVisibleMatches(commandItems,value);const retained=previousId?commandMatches.findIndex(item=>item.id===previousId):-1;commandIndex=retained>=0?retained:0;const list=$('#commandResults'),labels={chat:'Conversa',project:'Projeto',action:'Ação',page:'Aba'},headings={'@':'Conversas','#':'Projetos','>':'Ações e abas'};$('#commandResultHeading').textContent=prefix?headings[prefix]:query?'Resultados':'Acesso rápido';$('#commandResultCount').textContent=query||prefix?commandMatches.length+' '+(commandMatches.length===1?'resultado':'resultados'):'';$('#commandEmpty').hidden=commandMatches.length>0;list.hidden=!commandMatches.length;$('#commandEmptyDescription').textContent=prefix&&!query?(prefix==='@'?'Suas conversas aparecerão aqui.':prefix==='#'?'Seus projetos aparecerão aqui.':'Nenhuma ação disponível.'):'Tente outro nome ou mude o filtro.';$$('[data-command-prefix]').forEach(button=>button.setAttribute('aria-pressed',String(button.dataset.commandPrefix===prefix)));commandMatches.forEach((item,index)=>{const cached=commandResultNode(item),key=item.label+'\n'+item.description+'\n'+query;if(cached.highlightKey!==key){commandHighlight(cached.title,item.label,query);commandHighlight(cached.description,item.description,query);cached.highlightKey=key}cached.kind.textContent=commandIsCurrent(item)?'Atual':labels[item.type];cached.button.classList.toggle('is-current',commandIsCurrent(item));if(list.children[index]!==cached.button)list.insertBefore(cached.button,list.children[index]||null)});while(list.children.length>commandMatches.length)list.lastElementChild.remove();syncCommandSelection(false);if(!commandKeyboardSelection)list.scrollTop=0;positionCommandHighlight(true)}
let commandGlideFrame=null;
function positionCommandHighlight(instant=false){const list=$('#commandResults'),glide=$('#commandSelectionGlide'),active=list.children[commandIndex];if(!$('#commandPalette').open||list.hidden||!active){glide.classList.remove('is-visible');return}const initial=!glide.classList.contains('is-visible');glide.classList.toggle('is-instant',instant||initial||!projectMotionEnabled());glide.style.width=active.offsetWidth+'px';glide.style.height=active.offsetHeight+'px';glide.style.transform='translate3d('+active.offsetLeft+'px,'+(active.offsetTop-list.scrollTop)+'px,0)';glide.classList.add('is-visible');if(instant||initial){if(commandGlideFrame!==null)cancelAnimationFrame(commandGlideFrame);commandGlideFrame=requestAnimationFrame(()=>{glide.classList.remove('is-instant');commandGlideFrame=null})}}
$('#commandResults').addEventListener('scroll',()=>positionCommandHighlight(true),{passive:true});
window.addEventListener('resize',()=>{if($('#commandPalette').open)positionCommandHighlight(true)});
function syncCommandSelection(scroll=true){const buttons=Array.from($('#commandResults').children);buttons.forEach((button,index)=>button.setAttribute('aria-selected',String(index===commandIndex)));const active=buttons[commandIndex];if(active){$('#commandQuery').setAttribute('aria-activedescendant',active.id);if(scroll)active.scrollIntoView({block:'nearest',behavior:'auto'})}else $('#commandQuery').removeAttribute('aria-activedescendant');positionCommandHighlight()}
function scheduleCommandResults(){if(commandClosing)return;if(commandFrame!==null)cancelAnimationFrame(commandFrame);commandFrame=requestAnimationFrame(renderCommandResults)}
function flushCommandResults(){if(commandFrame!==null){cancelAnimationFrame(commandFrame);commandFrame=null;renderCommandResults()}}
function executeCommand(index=commandIndex){if(commandFrame!==null){flushCommandResults();index=commandIndex}const item=commandMatches[index];if(!item||commandClosing)return;commandRecent=[item.id,...commandRecent.filter(id=>id!==item.id)].slice(0,20);try{localStorage.setItem('mist-command-recent',JSON.stringify(commandRecent))}catch{}closeCommandPalette(item.action)}
function setCommandPrefix(prefix){const {query}=commandQueryParts($('#commandQuery').value);$('#commandQuery').value=(prefix?prefix+' ':'')+query;commandKeyboardSelection=false;renderCommandResults();$('#commandQuery').focus({preventScroll:true});$('#commandQuery').setSelectionRange($('#commandQuery').value.length,$('#commandQuery').value.length)}
$('#commandLauncher').onclick=openCommandPalette;
$('#commandLauncher').setAttribute('aria-expanded','false');
$('#commandLauncherKey').textContent=/Mac|iPhone|iPad/.test(navigator.platform)?'⌘ K':'Ctrl K';

function clearCommandQuery(){$('#commandQuery').value='';commandKeyboardSelection=false;renderCommandResults();$('#commandQuery').focus({preventScroll:true})}
$('#commandEmptyReset').onclick=clearCommandQuery;
$('#commandQuery').oninput=event=>{commandKeyboardSelection=false;if(!event.isComposing&&!commandComposing)scheduleCommandResults()};
$('#commandQuery').addEventListener('compositionstart',()=>{commandComposing=true});
$('#commandQuery').addEventListener('compositionend',()=>{commandComposing=false;scheduleCommandResults()});
$('#commandQuery').addEventListener('keydown',event=>{if(event.isComposing||commandComposing)return;const arrows=['ArrowDown','ArrowUp','PageDown','PageUp'];if(arrows.includes(event.key)||['Home','End'].includes(event.key)&&(event.ctrlKey||event.metaKey)){event.preventDefault();flushCommandResults();if(!commandMatches.length)return;commandKeyboardSelection=true;const length=commandMatches.length;commandIndex=event.key==='Home'?0:event.key==='End'?length-1:event.key==='PageDown'?Math.min(length-1,commandIndex+5):event.key==='PageUp'?Math.max(0,commandIndex-5):(commandIndex+(event.key==='ArrowDown'?1:-1)+length)%length;syncCommandSelection()}else if(event.key==='Enter'){event.preventDefault();flushCommandResults();executeCommand()}});
$('#commandPalette').addEventListener('cancel',event=>{event.preventDefault();closeCommandPalette()});
$('#commandPalette').addEventListener('pointerdown',event=>{const rect=$('#commandPalette').getBoundingClientRect();commandPointerStart=event.target===$('#commandPalette')&&(event.clientX<rect.left||event.clientX>rect.right||event.clientY<rect.top||event.clientY>rect.bottom)});
$('#commandPalette').addEventListener('click',event=>{if(commandPointerStart&&event.target===$('#commandPalette'))closeCommandPalette();commandPointerStart=null});
$$('[data-command-prefix]').forEach(button=>button.onclick=()=>setCommandPrefix(button.dataset.commandPrefix));



let projectInformationClosing=false;
function syncProjectInformationState(){const project=workspaceProjects.find(item=>item.id===selectedProjectId),hasContent=!!(project&&(project.context?.trim()||project.notes?.trim()));$('#projectInformationToggle').classList.toggle('has-information',hasContent)}
function openProjectInformation(){if(projectInformationClosing)return;const project=workspaceProjects.find(item=>item.id===selectedProjectId);if(!project)return;closeProjectConversationActions(true);$('#projectInformationDialog').style.setProperty('--project-color',projectColor(project.color));$('#projectContext').value=project.context||'';$('#projectNotes').value=project.notes||'';$('#projectInformationToggle').setAttribute('aria-expanded','true');$('#projectInformationDialog').showModal();queueProjectFieldGrowth();requestAnimationFrame(updateProjectNotebookIndicator)}
function closeProjectInformation(immediate=false){const dialog=$('#projectInformationDialog');if(!dialog.open)return;if(projectInformationClosing&&!immediate)return;$('#projectInformationToggle').setAttribute('aria-expanded','false');if(immediate||!projectMotionEnabled()||!dialog.animate){dialog.getAnimations().forEach(animation=>animation.cancel());dialog.close();dialog.classList.remove('is-closing');projectInformationClosing=false;return}projectInformationClosing=true;dialog.classList.add('is-closing');const animation=dialog.animate([{opacity:1,transform:'translateX(0)'},{opacity:0,transform:'translateX(10px)'}],{duration:150,easing:'ease-in',fill:'forwards'});animation.finished.catch(()=>{}).then(()=>{animation.cancel();dialog.close();dialog.classList.remove('is-closing');projectInformationClosing=false})}
$('#projectInformationToggle').onclick=openProjectInformation;
$('#projectInformationClose').onclick=()=>closeProjectInformation();
$('#projectInformationDialog').addEventListener('cancel',event=>{event.preventDefault();closeProjectInformation()});
$('#projectInformationDialog').addEventListener('click',event=>{if(event.target!==event.currentTarget)return;const rect=event.currentTarget.getBoundingClientRect();if(event.clientX<rect.left||event.clientX>rect.right||event.clientY<rect.top||event.clientY>rect.bottom)closeProjectInformation()});
$('#projectContext').addEventListener('input',syncProjectInformationState);
$('#projectNotes').addEventListener('input',syncProjectInformationState);

window.addEventListener('resize',()=>{if($('#projectInformationDialog').open)updateProjectNotebookIndicator()});
persist();renderChatList();renderMessages();applyPrefs();navigate('chat');requestAnimationFrame(syncRailSelection);

// Reserve espaço para a última mensagem, sem desenhar uma faixa de fundo.
const chatView=$('.view[data-view="chat"]'),floatingComposer=chatView.querySelector('.composer-wrap');
function measureComposerOverlap(){chatView.style.setProperty('--composer-overlap',Math.ceil(floatingComposer.getBoundingClientRect().height)+'px')}
if(window.ResizeObserver){new ResizeObserver(measureComposerOverlap).observe(floatingComposer)}
window.addEventListener('resize',measureComposerOverlap);measureComposerOverlap();

// Tooltips delegados atendem também a controles criados durante a conversa.
const mistTooltip=document.createElement('div');mistTooltip.id='mistTooltip';mistTooltip.className='mist-tooltip';mistTooltip.setAttribute('role','tooltip');mistTooltip.setAttribute('aria-hidden','true');document.body.append(mistTooltip);
let tooltipAnchor=null,tooltipTimer,tooltipPreviousDescription=null;
function migrateTooltip(element){const title=element.getAttribute('title');if(title){element.dataset.tooltip=title;element.removeAttribute('title')}}
$$('[title]').forEach(migrateTooltip);
function hideMistTooltip(){clearTimeout(tooltipTimer);mistTooltip.classList.remove('is-visible');mistTooltip.setAttribute('aria-hidden','true');if(tooltipAnchor){if(tooltipPreviousDescription===null)tooltipAnchor.removeAttribute('aria-describedby');else tooltipAnchor.setAttribute('aria-describedby',tooltipPreviousDescription)}tooltipAnchor=null;tooltipPreviousDescription=null}
function showMistTooltip(anchor,immediate=false){if(anchor.matches('.chat-item,.project-conversation'))return;if(matchMedia('(hover:none)').matches&&!immediate)return;migrateTooltip(anchor);const label=anchor.dataset.tooltip;if(!label||anchor.disabled)return;if(tooltipAnchor===anchor&&mistTooltip.classList.contains('is-visible'))return;hideMistTooltip();tooltipAnchor=anchor;tooltipPreviousDescription=anchor.getAttribute('aria-describedby');tooltipTimer=setTimeout(()=>{if(!anchor.isConnected||!anchor.getClientRects().length){hideMistTooltip();return}mistTooltip.textContent=anchor.dataset.tooltip;const rect=anchor.getBoundingClientRect();mistTooltip.style.left='0px';mistTooltip.style.top='0px';const width=mistTooltip.offsetWidth,height=mistTooltip.offsetHeight;let x,y;if(anchor.closest('.rail')){x=rect.right+10;y=rect.top+(rect.height-height)/2}else{x=rect.left+(rect.width-width)/2;y=rect.top-height-9;if(y<8)y=rect.bottom+9}mistTooltip.style.left=Math.max(8,Math.min(x,innerWidth-width-8))+'px';mistTooltip.style.top=Math.max(8,Math.min(y,innerHeight-height-8))+'px';anchor.setAttribute('aria-describedby',[tooltipPreviousDescription,'mistTooltip'].filter(Boolean).join(' '));mistTooltip.setAttribute('aria-hidden','false');mistTooltip.classList.add('is-visible')},immediate?0:350)}
document.addEventListener('pointerover',event=>{const anchor=event.target.closest('[title],[data-tooltip]');if(anchor)showMistTooltip(anchor)});
document.addEventListener('pointerout',event=>{if(tooltipAnchor&&!tooltipAnchor.contains(event.relatedTarget))hideMistTooltip()});
document.addEventListener('focusin',event=>{
 const anchor=event.target.closest('[title],[data-tooltip]');
 if(anchor&&(!anchor.closest('.mist-tray-items')||anchor.matches(':focus-visible')))showMistTooltip(anchor,true);
});
document.addEventListener('focusout',hideMistTooltip);document.addEventListener('pointerdown',hideMistTooltip);document.addEventListener('scroll',hideMistTooltip,true);window.addEventListener('resize',hideMistTooltip);document.addEventListener('keydown',event=>{if(event.key==='Escape')hideMistTooltip()});
new MutationObserver(records=>{for(const record of records){if(record.type==='attributes'){migrateTooltip(record.target);if(record.target===tooltipAnchor&&mistTooltip.classList.contains('is-visible'))mistTooltip.textContent=record.target.dataset.tooltip}else{record.addedNodes.forEach(node=>{if(node.nodeType===1){if(node.hasAttribute('title'))migrateTooltip(node);node.querySelectorAll('[title]').forEach(migrateTooltip)}})}}}).observe(document.body,{subtree:true,childList:true,attributes:true,attributeFilter:['title']});


// A compact table of conversation turns, inspired by document outlines.
(function initChatOutline(){
 const view=$('.view[data-view="chat"]'),scroll=$('#chatScroll'),list=$('#messageList');
 const nav=$('#chatRuler'),track=$('#chatRulerTrack'),preview=$('#chatRulerPreview');
 const roleLabel=$('#chatRulerRole'),counter=$('#chatRulerCount'),excerpt=$('#chatRulerExcerpt'),followup=$('#chatRulerFollowup'),answer=$('#chatRulerAnswer');
 const clamp=(n,a,b)=>Math.max(a,Math.min(b,n)),clean=value=>String(value||'').replace(/\s+/g,' ').trim();
 let entries=[],buttons=[],signature='',active=-1,frame=0,dirty=true,previewTimer=0,hovered=-1;
 const saveButton=$('#chatPreviewSave'),savedKey='mist-saved-turns-v1';
 let savedTurns={};try{savedTurns=JSON.parse(localStorage.getItem(savedKey)||'{}')||{}}catch{}
 function turnKey(entry){return JSON.stringify([entry.conversationId||selected,entry.messageIndex,entry.text])}
 function resetExpansion(){
  buttons.forEach(button=>{button.classList.remove('is-tick-entering');button.style.removeProperty('--tick-expansion');button.style.removeProperty('--tick-width');button.style.removeProperty('--tick-visibility')});
 }
 function expandAround(index){
  buttons.forEach(button=>button.classList.remove('is-tick-entering'));
  const current=buttons[index];
  if(current){void current.offsetWidth;current.classList.add('is-tick-entering')}
  buttons.forEach((button,i)=>{
   const distance=Math.abs(i-index);
   const strength=Math.exp(-distance*distance/12.5);
   button.style.setProperty('--tick-width',Math.round(7+strength*19)+'px');
   button.style.setProperty('--tick-visibility',String(.48+strength*.48));
  });
 }
 track.addEventListener('pointerleave',resetExpansion);
 const messageSaves=new Map();
 let observedConversation=null,observedTurnCount=0,arrivalTimer=0;
 let resumeTimer=0,pendingTurns=0;
 const newer=document.createElement('button');
 newer.type='button';newer.className='chat-index-newer';newer.hidden=true;
 newer.setAttribute('aria-label','Ir para a mensagem mais recente');
 nav.append(newer);
 newer.addEventListener('click',()=>{pendingTurns=0;newer.hidden=true;jump(entries.length-1)});
 function followActive(){
  if(active<0||!buttons[active])return;
  const top=active*15,bottom=top+15;
  let target=track.scrollTop;
  if(top<target)target=Math.max(0,top-45);
  else if(bottom>target+track.clientHeight-24)target=bottom-track.clientHeight+69;
  if(target!==track.scrollTop){
   const reduced=document.body.dataset.motion==='off'||matchMedia('(prefers-reduced-motion: reduce)').matches;
   track.scrollTo({top:target,behavior:reduced?'instant':'smooth'});
  }
 }
 function updateEdges(){
  const above=track.scrollTop>2,below=track.scrollTop+track.clientHeight<track.scrollHeight-2;
  if(above)nav.classList.add('has-earlier');else nav.classList.remove('has-earlier');
  if(below)nav.classList.add('has-later');else nav.classList.remove('has-later');
 }
 function scheduleFollow(){
  clearTimeout(resumeTimer);
  resumeTimer=setTimeout(()=>{
   if(!nav.matches?.(':hover')&&!nav.contains(document.activeElement)){followActive();updateEdges()}
  },900);
 }
 nav.addEventListener('pointerenter',()=>clearTimeout(resumeTimer));
 nav.addEventListener('pointerleave',scheduleFollow);
 nav.addEventListener('focusout',scheduleFollow);

 function syncMessageSaves(){
  for(const [button,entry] of messageSaves){
   if(!button.isConnected){messageSaves.delete(button);continue}
   const saved=!!savedTurns[turnKey(entry)];
   button.setAttribute('aria-pressed',String(saved));
   button.setAttribute('aria-label',saved?'Remover dos trechos guardados':'Guardar trecho');
   button.title=saved?'Remover dos trechos guardados':'Guardar trecho';
  }
 }
 function syncSavedMarks(){
  buttons.forEach((button,index)=>{
   const entry=entries[index],saved=entry.savedCount>0||!!savedTurns[turnKey(entry)];
   if(saved)button.classList.add('is-saved');else button.classList.remove('is-saved');
   button.setAttribute('aria-label',(saved?'Trecho guardado. ':'')+'Ir para '+(entry.text.slice(0,120)||'a mensagem '+(index+1)));
  });
 }
 function toggleSaved(entry){
  const key=turnKey(entry),next={...savedTurns};
  if(next[key])delete next[key];else next[key]={conversationId:entry.conversationId||selected,messageIndex:entry.messageIndex,question:entry.text,answer:entry.answer,savedAt:Date.now()};
  try{localStorage.setItem(savedKey,JSON.stringify(next));savedTurns=next;syncSave();syncMessageSaves();syncSavedMarks();queue(true);window.dispatchEvent(new Event('mist:saved-turns-change'));return true}catch{return false}
 }
 window.addEventListener('mist:saved-turns-reload',()=>{
  savedTurns={};
  try{savedTurns=JSON.parse(localStorage.getItem(savedKey)||'{}')||{}}catch{}
  syncMessageSaves();
  queue(true);
 });
 function wireMessageSaves(all,conversationId){
  all.forEach((turn,index)=>{
   if(turn.role!=='assistant')return;
   const actions=turn.node.querySelector('.response-controls');if(!actions)return;
   const prompt=all[index-1]?.role==='user'?all[index-1]:turn;
   const entry={...prompt,conversationId,answer:turn.text};
   let button=actions.querySelector('.response-save');
   if(!button){
    button=document.createElement('button');button.type='button';button.className='response-action response-save';
    button.innerHTML='<svg viewBox="0 0 24 24" fill="none" aria-hidden="true"><use href="#i-response-bookmark"></use></svg>';
    actions.append(button);
    button.addEventListener('click',()=>{
     const item=messageSaves.get(button);
     if(!item)return;
     if(toggleSaved(item))playReaction(button,button.getAttribute('aria-pressed')==='true'?'reaction-saved':'reaction-unsaved');
     else button.title='Não foi possível guardar neste navegador';
    });
   }
   messageSaves.set(button,entry);
  });
  syncMessageSaves();
 }
 function syncSave(){
  const entry=entries[hovered],saved=!!(entry&&savedTurns[turnKey(entry)]);
  saveButton.setAttribute('aria-pressed',String(saved));
  saveButton.setAttribute('aria-label',saved?'Remover dos trechos guardados':'Guardar trecho');
  saveButton.title=saved?'Remover dos trechos guardados':'Guardar trecho';
 }
 function deferHide(){clearTimeout(previewTimer);previewTimer=setTimeout(hidePreview,180)}
 preview.addEventListener('pointerenter',()=>clearTimeout(previewTimer));
 preview.addEventListener('pointerleave',deferHide);
 preview.addEventListener('focusin',()=>clearTimeout(previewTimer));
 preview.addEventListener('focusout',event=>{if(!preview.contains(event.relatedTarget))deferHide()});
 preview.addEventListener('keydown',event=>{if(event.key==='Escape'){const index=hovered;hidePreview();buttons[index]?.focus({preventScroll:true})}});
 saveButton.addEventListener('click',()=>{
  const entry=entries[hovered];if(!entry)return;
  if(!toggleSaved(entry))saveButton.title='Não foi possível guardar neste navegador';
 });
 function layoutTop(node){let y=0;for(let el=node;el;el=el.offsetParent)y+=el.offsetTop||0;return y}
 function hidePreview(){clearTimeout(previewTimer);hovered=-1;preview.classList.remove('is-visible');preview.setAttribute('aria-hidden','true');buttons.forEach(button=>button.removeAttribute('aria-describedby'))}
 function showPreview(index){
  if(nav.hidden||!entries[index])return;
  const changed=hovered!==index&&preview.classList.contains('is-visible');
  const entry=entries[index];hovered=index;syncSave();
  if(changed&&document.body.dataset.previewMotion!=='off'&&document.body.dataset.motion!=='off'&&!matchMedia('(prefers-reduced-motion: reduce)').matches){
   [excerpt,answer].forEach(node=>{
    node.getAnimations?.().forEach(animation=>animation.cancel());
    node.animate?.([{opacity:.5,transform:'translateY(2px)'},{opacity:1,transform:'translateY(0)'}],{duration:180,easing:'cubic-bezier(.2,.7,.2,1)'});
   });
  }
  roleLabel.textContent=entry.role==='user'?'Você':'Mist';counter.textContent=(entry.ordinal+1)+' de '+entry.total;
  excerpt.textContent=entry.text.slice(0,220)||'Mensagem sem texto';answer.textContent=entry.answer.slice(0,240);followup.hidden=!entry.answer;
  const rect=buttons[index].getBoundingClientRect(),box=nav.getBoundingClientRect();
  const desired=rect.top-box.top+rect.height/2-preview.offsetHeight/2;
  const center=parseFloat(nav.style.top)||0;
  const headerHeight=view.querySelector('.mist-chat-header')?.offsetHeight||0;
  const upper=nav.offsetHeight/2-center+headerHeight+8;
  const lower=scroll.clientHeight-floatingComposer.offsetHeight-center+nav.offsetHeight/2-preview.offsetHeight-12;
  preview.style.top=clamp(desired,upper,Math.max(upper,lower))+'px';
  preview.classList.add('is-visible');preview.setAttribute('aria-hidden','false');buttons[index].setAttribute('aria-describedby','chatRulerPreview');
 }
 function requestPreview(index){
  clearTimeout(previewTimer);
  if(preview.classList.contains('is-visible'))showPreview(index);
  else previewTimer=setTimeout(()=>showPreview(index),85);
 }
 function focusEntry(index){
  index=clamp(index,0,buttons.length-1);
  buttons.forEach((button,i)=>button.tabIndex=i===index?0:-1);
  const top=index*15,bottom=top+15;
  if(top<track.scrollTop)track.scrollTop=top;
  else if(bottom>track.scrollTop+track.clientHeight-24)track.scrollTop=bottom-track.clientHeight+24;
  buttons[index].focus({preventScroll:true});showPreview(index);
 }
 function jump(index){
  if(!entries[index])return;
  hidePreview();
  const reduced=document.body.dataset.motion==='off'||matchMedia('(prefers-reduced-motion: reduce)').matches;
  scroll.scrollTo({top:Math.max(0,entries[index].top-32),behavior:reduced?'instant':'smooth'});
 }
 function build(){
  hidePreview();track.replaceChildren();buttons=[];
  entries.forEach((entry,index)=>{
   const item=document.createElement('li'),button=document.createElement('button');
   button.type='button';button.className='chat-outline-item';button.tabIndex=index===0?0:-1;
   button.setAttribute('aria-label','Ir para '+(entry.text.slice(0,120)||'a mensagem '+(index+1)));
   const line=document.createElement('span');line.setAttribute('aria-hidden','true');line.style.width=clamp(6+Math.sqrt(entry.text.length||1),8,16)+'px';button.append(line);item.append(button);track.append(item);buttons.push(button);
   button.addEventListener('pointerenter',event=>{
    if(event.pointerType==='touch'||nav.classList.contains('is-index-scrolling'))return;
    expandAround(index);
    buttons.forEach((mark,i)=>{if(Math.abs(i-index)===1)mark.classList.add('is-near');else mark.classList.remove('is-near')});
    requestPreview(index);
   });
   button.addEventListener('pointerleave',()=>{buttons.forEach(mark=>mark.classList.remove('is-near'));deferHide()});
   button.addEventListener('focus',()=>{expandAround(index);requestPreview(index)});
   button.addEventListener('blur',()=>{resetExpansion();deferHide()});
   button.addEventListener('click',()=>jump(index));
   button.addEventListener('keydown',event=>{
    if(event.key==='Escape'){hidePreview();return}
    let next=index;
    if(event.altKey&&(event.key==='ArrowDown'||event.key==='ArrowUp')){
     const direction=event.key==='ArrowDown'?1:-1;
     for(let i=index+direction;i>=0&&i<entries.length;i+=direction){
      if(savedTurns[turnKey(entries[i])]){next=i;break}
     }
     event.preventDefault();focusEntry(next);return;
    }
    if(event.key==='ArrowDown'||event.key==='ArrowRight')next++;
    else if(event.key==='ArrowUp'||event.key==='ArrowLeft')next--;
    else if(event.key==='Home')next=0;
    else if(event.key==='End')next=entries.length-1;
    else return;
    event.preventDefault();focusEntry(next);
   });
  });active=-1;
 }
 function measure(){
  dirty=false;
  const conv=chats.find(item=>item.id===selected)||chats[0],base=layoutTop(scroll);
  const all=Array.from(list.children).filter(node=>node.classList.contains('message')).map((node,index)=>{
   const msg=conv?.messages[index];
   return {node,messageIndex:index,top:layoutTop(node)-base,role:msg?.role||(node.classList.contains('user')?'user':'assistant'),text:clean(msg?.text||node.querySelector('.text')?.textContent),answer:''};
  });
  for(let i=0;i<all.length;i++)if(all[i].role==='user'&&all[i+1]?.role==='assistant')all[i].answer=all[i+1].text;
  wireMessageSaves(all,conv?.id);
  const prompts=all.filter(item=>item.role==='user'),turns=prompts.length?prompts:all;
  if(observedConversation!==conv?.id){pendingTurns=0;newer.hidden=true}
  const newTurn=observedConversation===conv?.id&&turns.length>observedTurnCount;
  observedConversation=conv?.id;observedTurnCount=turns.length;
  // Every question gets its own native, scrollable index item.
  entries=turns.map((entry,ordinal)=>({...entry,ordinal,total:turns.length,rangeStart:ordinal,rangeEnd:ordinal+1,rangeTop:entry.top,savedCount:savedTurns[turnKey(entry)]?1:0}));
  nav.hidden=!view.classList.contains('active')||view.classList.contains('is-empty')||entries.length<2||scroll.clientHeight<=0||scroll.scrollHeight-scroll.clientHeight<48;
  if(nav.hidden){hidePreview();return}
  const nextSignature=JSON.stringify([conv?.id,entries.map(item=>[item.messageIndex,item.text,item.total,item.rangeStart,item.rangeEnd])]);
  if(nextSignature!==signature){signature=nextSignature;build()}
  syncSavedMarks();
  if(newTurn){
   if(scroll.scrollHeight-scroll.clientHeight-scroll.scrollTop>100){
    pendingTurns++;newer.textContent='↓ '+pendingTurns;newer.hidden=false;
    newer.setAttribute('aria-label',pendingTurns+' novas mensagens. Ir para a mais recente');
   }
   clearTimeout(arrivalTimer);
   nav.classList.remove('has-new-turn');
   buttons.forEach(button=>button.classList.remove('is-new-turn'));
   void nav.offsetWidth;
   nav.classList.add('has-new-turn');buttons[buttons.length-1]?.classList.add('is-new-turn');
   arrivalTimer=setTimeout(()=>{nav.classList.remove('has-new-turn');buttons.forEach(button=>button.classList.remove('is-new-turn'))},1100);
  }
  const headerHeight=view.querySelector('.mist-chat-header')?.offsetHeight||0;
  const visibleHeight=scroll.clientHeight-headerHeight-floatingComposer.offsetHeight;
  const height=Math.min(440,Math.max(32,visibleHeight-40),entries.length*15+22);
  nav.style.top=(headerHeight+Math.max(16+height/2,visibleHeight/2))+'px';
  track.style.height=height+'px';
 }
 function update(){
  frame=0;if(dirty)measure();if(nav.hidden||!entries.length)return;
  updateEdges();
  if(scroll.scrollHeight-scroll.clientHeight-scroll.scrollTop<48){pendingTurns=0;newer.hidden=true}
  let index=0;const line=scroll.scrollTop+Math.min(100,scroll.clientHeight*.18);
  if(scroll.scrollTop+scroll.clientHeight>=scroll.scrollHeight-3)index=entries.length-1;
  else for(let i=1;i<entries.length;i++){if(entries[i].rangeTop>line)break;index=i}
  if(index!==active){
   active=index;
   // Follow the conversation unless the user is browsing the index itself.
   if(!nav.matches?.(':hover')&&!nav.contains(document.activeElement)){
    const itemTop=index*15,itemBottom=itemTop+15;
    if(itemTop<track.scrollTop)track.scrollTop=itemTop;
    else if(itemBottom>track.scrollTop+track.clientHeight-24)track.scrollTop=itemBottom-track.clientHeight+24;
   }
   buttons.forEach((button,i)=>{if(i===index)button.setAttribute('aria-current','location');else button.removeAttribute('aria-current')});
   if(!nav.contains(document.activeElement))buttons.forEach((button,i)=>button.tabIndex=i===index?0:-1);
  }
 }
 function queue(layout=false){dirty=dirty||layout;if(!frame)frame=requestAnimationFrame(update)}
 // The index lives inside the native scrolling region: wheel/touch scroll work normally.
 scroll.addEventListener('scroll',()=>{hidePreview();queue()},{passive:true});
 let indexScrollTimer=0;
 track.addEventListener('scroll',()=>{
  hidePreview();updateEdges();
  // Only decorate user browsing, not automatic following of the conversation.
  if(!nav.matches?.(':hover')&&!nav.contains(document.activeElement))return;
  nav.classList.add('is-index-scrolling');resetExpansion();
  buttons.forEach(button=>button.classList.remove('is-near'));
  clearTimeout(indexScrollTimer);
  indexScrollTimer=setTimeout(()=>nav.classList.remove('is-index-scrolling'),520);
 },{passive:true});
 track.addEventListener('pointerleave',()=>{clearTimeout(indexScrollTimer);nav.classList.remove('is-index-scrolling')});
 window.addEventListener('resize',()=>{hidePreview();queue(true)},{passive:true});
 document.addEventListener('pointerdown',event=>{if(!nav.contains(event.target))hidePreview()});
 new MutationObserver(()=>{hidePreview();queue(true)}).observe(list,{childList:true,subtree:true,characterData:true,attributes:true,attributeFilter:['data-conversation']});
 new MutationObserver(()=>{hidePreview();queue(true)}).observe(view,{attributes:true,attributeFilter:['class']});
 if(window.ResizeObserver){const observer=new ResizeObserver(()=>queue(true));observer.observe(scroll);observer.observe(list);observer.observe($('#composer'))}
 document.fonts?.ready.then(()=>queue(true));
 queue(true);
})();



// Unified, persistent controls for the interface and the Mist companion.
(function initSettingsWorkspace(){
 const key='mist-interface-settings-v1';
 const defaults={decorations:true,showMascot:true,mascotSize:'normal',density:'comfortable',chatWidth:'normal',fontSize:14,lineHeight:'normal',timestamps:true,ruler:true,previews:true,previewAnswers:true,actions:'always',enterSend:true,backgroundMotion:true,previewMotion:true};
 const enums={mascotSize:['small','normal','large'],density:['comfortable','compact'],chatWidth:['narrow','normal','wide'],lineHeight:['normal','relaxed'],actions:['always','hover']};
 let values={...defaults};
 try{
  const raw=JSON.parse(localStorage.getItem(key)||'{}');
  for(const [name,initial] of Object.entries(defaults)){
   if(typeof initial==='boolean'&&typeof raw[name]==='boolean')values[name]=raw[name];
   else if(enums[name]?.includes(raw[name]))values[name]=raw[name];
   else if(name==='fontSize'&&Number.isFinite(raw[name]))values[name]=Math.max(12,Math.min(18,raw[name]));
  }
 }catch{}
 const preview=$('#mascotTemplate').content.firstElementChild.cloneNode(true);
 preview.removeAttribute('title');preview.removeAttribute('data-tooltip');preview.removeAttribute('aria-expanded');preview.tabIndex=0;
 $('#settingsMistAvatar').append(preview);
 for(const [id,face] of Object.entries(faceCatalog)){const option=document.createElement('option');option.value=id;option.textContent=face.name;$('#settingsFace').append(option)}
 const kebab=name=>name.replace(/[A-Z]/g,c=>'-'+c.toLowerCase());
 function apply(){
  for(const [name,value] of Object.entries(values))if(name!=='fontSize')document.body.setAttribute('data-'+kebab(name),typeof value==='boolean'?(value?'on':'off'):value);
  document.documentElement.style.setProperty('--reading-size',values.fontSize+'px');
  document.documentElement.style.setProperty('--reading-line',values.lineHeight==='relaxed'?'2':'1.8');
 }
 function sync(){
  const atmosphereLabels={dark:['Nuvens','Nuvens nas bordas da interface.'],starry:['Astros','Sol e planetas em cada página.'],light:['Elementos decorativos','']};
  const labels=atmosphereLabels[prefs.theme]||atmosphereLabels.dark;
  $('#themeDecorationsRow').hidden=prefs.theme==='light';
  $('#themeDecorationsLabel').textContent=labels[0];
  $('#themeDecorationsDescription').textContent=labels[1];
  $('[data-pref="decorations"]').setAttribute('aria-label',labels[0]);
  const categoryTitles={appearance:'Aparência',mist:'Mist',interface:'Interface',conversations:'Conversas',motion:'Movimento',data:'Dados'};
  const title=categoryTitles[categorySelection.settings]||'Configurações';
  if($('#settingsCategoryTitle').textContent!==title)$('#settingsCategoryTitle').textContent=title;
  for(const control of $$('[data-pref]')){
   const name=control.dataset.pref;
   const value=name==='aura'?mascotAppearance.fog:name==='tone'?mascotAppearance.tone:name==='autoFace'?chosenMascotFace==='auto':name==='mascotMotion'?mascotAppearance.motion:values[name];
   if(control.type==='checkbox')control.checked=!!value;else control.value=String(value);
  }
  $$('[data-pref-output]').forEach(out=>{const name=out.dataset.prefOutput;out.textContent=name==='aura'?mascotAppearance.fog+'%':values[name]+' px'});
  $('#settingsFace').value=chosenMascotFace==='auto'?manualMascotFace:chosenMascotFace;
  $('#settingsFace').disabled=chosenMascotFace==='auto';
  preview.dataset.face=chosenMascotFace==='auto'?'calm':chosenMascotFace;
  $('#settingsChatCount').textContent=chats.filter(hasConversationContent).length;
  try{$('#settingsSavedCount').textContent=Object.keys(JSON.parse(localStorage.getItem('mist-saved-turns-v1')||'{}')).length}catch{$('#settingsSavedCount').textContent='0'}
  $('#settingsExportSaved').disabled=$('#settingsSavedCount').textContent==='0';
 }
 function save(){try{localStorage.setItem(key,JSON.stringify(values))}catch{}}
 for(const control of $$('[data-pref]'))control.addEventListener(control.type==='range'?'input':'change',()=>{
  const name=control.dataset.pref,value=control.type==='checkbox'?control.checked:control.type==='range'?Number(control.value):control.value;
  if(name==='aura'){mascotAppearance.fog=value;applyMascotAppearance()}
  else if(name==='tone'){mascotAppearance.tone=value;applyMascotAppearance()}
  else if(name==='mascotMotion'){mascotAppearance.motion=value;applyMascotAppearance()}
  else if(name==='autoFace')applyMascotChoice(value?'auto':manualMascotFace);
  else{values[name]=value;apply();save()}
  sync();
 });
 $('#settingsFace').addEventListener('change',event=>{applyMascotChoice(event.target.value);sync()});
 const originalAppearance=applyMascotAppearance;
 applyMascotAppearance=function(){originalAppearance();sync()};
 const originalChoice=applyMascotChoice;
 applyMascotChoice=function(face){originalChoice(face);sync()};
 // Refresh counts on entry and animate just the panel, preserving native focus.
 for(const button of $$('[data-category-route="settings"]'))button.addEventListener('click',()=>{
  sync();
  const panel=$('.settings-panel:not([hidden])');
  if(panel&&projectMotionEnabled())panel.animate?.([{opacity:0,transform:'translateY(6px)'},{opacity:1,transform:'translateY(0)'}],{duration:220,easing:'cubic-bezier(.2,.7,.2,1)'});
 });
 const settingsView=$('.view[data-view="settings"]');
 new MutationObserver(()=>{if(settingsView.classList.contains('active'))sync()}).observe(settingsView,{attributes:true,attributeFilter:['class']});
 function download(name,data){
  const blob=new Blob([JSON.stringify(data,null,2)],{type:'application/json'});
  const url=URL.createObjectURL(blob),link=document.createElement('a');link.href=url;link.download=name;document.body.append(link);link.click();link.remove();setTimeout(()=>URL.revokeObjectURL(url),1000);
  $('#settingsExportStatus').textContent='Arquivo exportado.';
 }
 $('#settingsExportWorkspace').onclick=()=>download('mist-conversas-projetos.json',{version:1,chats:chats.filter(hasConversationContent),projects:workspaceProjects,folders:workspaceFolders});
 $('#settingsExportSaved').onclick=()=>{try{download('mist-trechos-guardados.json',JSON.parse(localStorage.getItem('mist-saved-turns-v1')||'{}'))}catch{$('#settingsExportStatus').textContent='Não foi possível exportar os trechos.'}};
 $('#settingsExportPrefs').onclick=()=>download('mist-preferencias.json',{version:1,interface:values,appearance:prefs,mist:mascotAppearance,expression:chosenMascotFace,wardrobe:(()=>{try{return JSON.parse(localStorage.getItem('mist-wardrobe-v1')||'{}')}catch{return {}}})()});
 const atmosphereKey='mist-theme-atmosphere-v1';
 let atmospheres={};
 try{const raw=JSON.parse(localStorage.getItem(atmosphereKey)||'{}');if(raw&&typeof raw==='object'&&!Array.isArray(raw))atmospheres=raw}catch{}
 function readAtmosphere(theme){
  const raw=atmospheres[theme]||{};
  return {decorations:typeof raw.decorations==='boolean'?raw.decorations:true,blur:Number.isFinite(raw.blur)?Math.max(0,Math.min(32,raw.blur)):22};
 }
 function storeAtmosphere(){
  atmospheres[prefs.theme]={decorations:values.decorations,blur:prefs.blur};
  try{localStorage.setItem(atmosphereKey,JSON.stringify(atmospheres))}catch{}
 }
 // Preserve the current appearance while migrating from shared preferences.
 if(!atmospheres[prefs.theme])storeAtmosphere();
 const currentAtmosphere=readAtmosphere(prefs.theme);
 values.decorations=currentAtmosphere.decorations;prefs.blur=currentAtmosphere.blur;savePrefs();applyPrefs();
 const originalSetTheme=setTheme;
 setTheme=function(theme){
  if(!['dark','light','starry'].includes(theme)||theme===prefs.theme)return;
  storeAtmosphere();
  const next=readAtmosphere(theme);values.decorations=next.decorations;prefs.blur=next.blur;
  originalSetTheme(theme);apply();save();sync();
 };
 $('#blurSlider').addEventListener('input',storeAtmosphere);
 $('[data-pref="decorations"]').addEventListener('change',storeAtmosphere);
 apply();sync();
})();


// Affection and movement share one gesture controller, so dragging never clicks.
const mistPetAnimations=new WeakMap();
let mistFloat=null;
function restoreMistFace(mascot,delay=1800){
 clearTimeout(mascotFaceTimers.get(mascot));
 mascotFaceTimers.set(mascot,setTimeout(()=>{if(mascot.isConnected)mascot.dataset.face=chosenMascotFace==='auto'?'calm':chosenMascotFace},delay));
}
function petMist(mascot,kind='pet'){
 if(!mascot)return;
 mistActivity(mascot,kind==='cuddle'?1.22:1.12);setTimeout(()=>mistActivity(mascot,1),950);
 const count=Number(mascot.dataset.petCount||0)+1;mascot.dataset.petCount=String(count);
 mascot.dataset.face=(kind==='cuddle'?['cat','happy','sleepy']:['happy','wink','cat'])[(count-1)%3];
 restoreMistFace(mascot,kind==='cuddle'?2500:1800);
 if(!projectMotionEnabled()||document.body.dataset.mascotMotion==='off')return;
 mistPetAnimations.get(mascot)?.cancel();
 const animation=mascot.animate?.(kind==='cuddle'?[{transform:'rotate(0) scale(1)'},{transform:'rotate(-5deg) scale(1.05,.97)',offset:.28},{transform:'rotate(4deg) scale(1.03)',offset:.65},{transform:'rotate(0) scale(1)'}]:[{transform:'scale(1)'},{transform:'translateY(2px) scale(1.06,.93)',offset:.27},{transform:'translateY(-3px) scale(.98,1.04)',offset:.6},{transform:'scale(1)'}],{duration:kind==='cuddle'?800:520,easing:'cubic-bezier(.2,.7,.2,1)'});
 if(animation)mistPetAnimations.set(mascot,animation);
 // Small, finite feedback; no particles accumulate after repeated affection.
 mascot.querySelectorAll('.mist-pet-heart,.mist-affection-ripple').forEach(node=>node.remove());
 const ripple=document.createElement('span');ripple.className='mist-affection-ripple';ripple.setAttribute('aria-hidden','true');mascot.append(ripple);setTimeout(()=>ripple.remove(),900);
 for(let i=0;i<(kind==='cuddle'?2:1);i++){
  const heart=document.createElement('span');heart.className='mist-pet-heart';heart.textContent=i?'✦':'♥';heart.style.setProperty('--pet-delay',i*110+'ms');heart.style.setProperty('--pet-x',i?'8px':'-5px');heart.setAttribute('aria-hidden','true');mascot.append(heart);setTimeout(()=>heart.remove(),1200);
 }
}
function mistActivity(mascot,level=1,x=0,y=0){
 mascot.style.setProperty('--mist-activity',String(level));
 mascot.style.setProperty('--mist-flow-x',x.toFixed(1)+'px');
 mascot.style.setProperty('--mist-flow-y',y.toFixed(1)+'px');
}
function mistWisp(state,dx,dy){
 if(!projectMotionEnabled()||document.body.dataset.mascotMotion==='off')return;
 if(Date.now()-(state.lastWisp||0)<90)return;state.lastWisp=Date.now();
 const wisp=document.createElement('span');wisp.className='mist-motion-wisp';
 wisp.style.setProperty('--wisp-x',Math.max(-25,Math.min(25,-dx*2))+'px');
 wisp.style.setProperty('--wisp-y',Math.max(-20,Math.min(20,-dy*2))+'px');
 wisp.setAttribute('aria-hidden','true');state.shell.append(wisp);setTimeout(()=>wisp.remove(),650);
}
function returnMistHome(immediate=false){
 if(!mistFloat)return;
 const state=mistFloat;if(state.returning&&immediate!==true)return;
 state.returning=true;state.shell.classList.remove('is-being-dragged');state.shell.classList.add('is-returning');
 const source=state.source;
 function finish(){
  if(mistFloat!==state)return;
  state.shell.remove();
  source.classList.remove('mist-away');
  mistFloat=null;
  if(source?.isConnected){mistActivity(source,1.1);restoreMistFace(source,900);setTimeout(()=>mistActivity(source,1),350)}
 }
 if(immediate===true||!projectMotionEnabled()||!source?.isConnected){finish();return}
 const rect=source.getBoundingClientRect(),ratio=rect.width/state.size;
 state.avatar.dataset.face='cat';mistActivity(state.avatar,1.2);
 const animation=state.shell.animate?.([
  {transform:'translate3d('+state.x+'px,'+state.y+'px,0) scale(1)',opacity:1},
  {transform:'translate3d('+rect.left+'px,'+rect.top+'px,0) scale('+ratio+')',opacity:1}
 ],{duration:Math.max(320,Math.min(600,Math.hypot(rect.left-state.x,rect.top-state.y)*.4+280)),easing:'cubic-bezier(.22,.7,.22,1)',fill:'forwards'});
 if(animation?.finished)animation.finished.then(finish,finish);else finish();
}
function placeFloatingMist(state,x,y){
 const size=state.size;
 state.x=Math.max(8,Math.min(innerWidth-size-8,x));
 state.y=Math.max(8,Math.min(innerHeight-size-8,y));
 state.shell.style.transform='translate3d('+state.x+'px,'+state.y+'px,0)';
}
function liftMist(mascot,rect){
 if(mistFloat?.avatar===mascot&&!mistFloat.returning)return mistFloat;
 if(mistFloat)returnMistHome(true);
 const shell=document.createElement('div');shell.className='mist-float-shell';shell.setAttribute('role','group');shell.setAttribute('aria-label','Mist, companhia móvel');
 const avatar=mascot.cloneNode(true);avatar.classList.add('mist-floating-companion');delete avatar.dataset.touchWired;avatar.querySelectorAll('.mist-pet-heart,.mist-affection-ripple').forEach(node=>node.remove());
 avatar.style.width=rect.width+'px';avatar.style.height=rect.height+'px';avatar.style.margin='0';avatar.tabIndex=-1;avatar.classList.remove('mist-away');
 const home=document.createElement('button');home.className='mist-return-home';home.type='button';home.setAttribute('aria-label','Recolocar a Mist no lugar');home.innerHTML='<svg viewBox="0 0 24 24" aria-hidden="true"><path d="m9 5-6 6 6 6M3 11h10a7 7 0 0 1 7 7" fill="none" stroke="currentColor" stroke-width="1.7" stroke-linecap="round" stroke-linejoin="round"/></svg>';
 home.onclick=returnMistHome;shell.append(avatar,home);document.body.append(shell);
 const state={source:mascot,shell,avatar,size:rect.width,x:rect.left,y:rect.top};
 mistFloat=state;shell.style.width=rect.width+'px';shell.style.height=rect.height+'px';
 mascot.classList.add('mist-away');
 placeFloatingMist(state,rect.left,rect.top);wireMistTouch(avatar);
 avatar.addEventListener('keydown',event=>{
  if(event.key==='Escape'){event.preventDefault();returnMistHome();return}
  if(!event.altKey||!['ArrowLeft','ArrowRight','ArrowUp','ArrowDown'].includes(event.key))return;
  event.preventDefault();placeFloatingMist(state,state.x+(event.key==='ArrowRight'?12:event.key==='ArrowLeft'?-12:0),state.y+(event.key==='ArrowDown'?12:event.key==='ArrowUp'?-12:0));
 });
 return state;
}
window.addEventListener('resize',()=>{if(mistFloat)placeFloatingMist(mistFloat,mistFloat.x,mistFloat.y)});
function wireMistTouch(mascot){
 if(mascot.dataset.touchWired)return;mascot.dataset.touchWired='true';
 mascot.removeAttribute('title');mascot.removeAttribute('data-tooltip');mascot.removeAttribute('aria-expanded');
 mascot.setAttribute('aria-label','Mist: clique para fazer carinho, segure e arraste para mover');
 let hold=0,down=false,held=false,dragging=false,origin=null,startX=0,startY=0,state=null,suppress=false;
 function finish(event,cancelled=false){
  if(!down)return;down=false;clearTimeout(hold);
  if(dragging&&state){
   state.shell.classList.remove('is-being-dragged');suppress=true;
   returnMistHome(cancelled);
  }
  if(mascot.hasPointerCapture?.(event.pointerId))mascot.releasePointerCapture(event.pointerId);
  dragging=false;
 }
 mascot.onclick=()=>{if(suppress||held){suppress=false;held=false;return}petMist(mascot)};
 mascot.addEventListener('pointerdown',event=>{
  if(event.button!==0)return;
  down=true;held=false;dragging=false;suppress=false;origin=mascot.getBoundingClientRect();startX=event.clientX;startY=event.clientY;state=null;
  mascot.setPointerCapture?.(event.pointerId);
  hold=setTimeout(()=>{if(down&&!dragging){held=true;petMist(mascot,'cuddle')}},480);
 });
 mascot.addEventListener('pointermove',event=>{
  if(!down)return;
  const dx=event.clientX-startX,dy=event.clientY-startY;
  if(!dragging&&Math.hypot(dx,dy)<7)return;
  if(!dragging){
   clearTimeout(hold);held=false;dragging=true;suppress=true;state=liftMist(mascot,origin);
   mistPetAnimations.get(mascot)?.cancel();mistPetAnimations.get(state.avatar)?.cancel();
   state.avatar.dataset.face='calm';state.shell.classList.add('is-being-dragged');
  }
  if(state.returning)return;
  const vx=origin.left+dx-state.x,vy=origin.top+dy-state.y;
  mistActivity(state.avatar,1.12,Math.max(-8,Math.min(8,-vx*.28)),Math.max(-7,Math.min(7,-vy*.28)));
  mistWisp(state,vx,vy);
  placeFloatingMist(state,origin.left+dx,origin.top+dy);
 });
 mascot.addEventListener('pointerup',event=>finish(event));
 mascot.addEventListener('pointercancel',event=>{finish(event,true);suppress=true});
 mascot.addEventListener('lostpointercapture',event=>{if(down)finish(event,true)});
 mascot.addEventListener('contextmenu',event=>event.preventDefault());
}


// The settings companion area is a dressing room, sharing appearance with chat.
(function initMistAtelier(){
 const storeKey='mist-wardrobe-v1';
 const hats=[['none','Sem chapéu'],['beanie','Gorrinho'],['bucket','Pescador'],['wizard','Feiticeira'],['crown','Coroa'],['beret','Boina']];
 const details=[['none','Sem detalhe'],['glasses','Óculos'],['scarf','Cachecol'],['bow','Laço']];
 const colors=[['blue','#92b6ca','Brisa'],['rose','#d5a6b5','Rosa'],['sage','#9dbbaa','Sálvia'],['sand','#d5c29a','Areia'],['lilac','#b6a5d3','Lilás']];
 let outfit={hat:'none',detail:'none',color:'blue'};
 try{
  const raw=JSON.parse(localStorage.getItem(storeKey)||'{}');
  if(hats.some(([id])=>id===raw.hat))outfit.hat=raw.hat;
  if(details.some(([id])=>id===raw.detail))outfit.detail=raw.detail;
  if(colors.some(([id])=>id===raw.color))outfit.color=raw.color;
 }catch{}
 function accessorySVG(){
  return '<svg class="mist-accessories" viewBox="0 0 100 100" aria-hidden="true">'+(outfit.hat!=='none'?'<use href="#mist-hat-'+outfit.hat+'"></use>':'')+(outfit.detail!=='none'?'<use href="#mist-detail-'+outfit.detail+'"></use>':'')+'</svg>';
 }
 function dress(mascot){
  const signature=outfit.hat+'/'+outfit.detail;
  if(mascot.dataset.outfit===signature)return;
  mascot.querySelector('.mist-accessories')?.remove();
  mascot.insertAdjacentHTML('beforeend',accessorySVG());
  mascot.dataset.outfit=signature;
 }
 function sync(){
  document.documentElement.style.setProperty('--mist-accessory-color',colors.find(([id])=>id===outfit.color)[1]);
  $$('.chat-mascot').forEach(dress);
  // New messages inherit the same outfit directly from the template.
  dress($('#mascotTemplate').content.firstElementChild);
  $$('[data-atelier-hat]').forEach(button=>button.setAttribute('aria-pressed',String(button.dataset.atelierHat===outfit.hat)));
  $$('[data-atelier-detail]').forEach(button=>button.setAttribute('aria-pressed',String(button.dataset.atelierDetail===outfit.detail)));
  $$('[data-atelier-color]').forEach(button=>button.setAttribute('aria-pressed',String(button.dataset.atelierColor===outfit.color)));
  $$('[data-atelier-face]').forEach(button=>button.setAttribute('aria-pressed',String(chosenMascotFace===button.dataset.atelierFace)));
  $('#atelierOutfitName').textContent=outfit.hat==='none'?'Do jeitinho dela':hats.find(([id])=>id===outfit.hat)[1];
  $('#atelierFaceName').textContent=chosenMascotFace==='auto'?'Carinhas no ritmo da conversa':faceCatalog[chosenMascotFace].name;
 }
 function save(){try{localStorage.setItem(storeKey,JSON.stringify(outfit))}catch{}sync()}
 function tile(kind,id,label){
  const button=document.createElement('button');button.type='button';button.className='atelier-item';button.dataset['atelier'+(kind==='hat'?'Hat':'Detail')]=id;button.setAttribute('aria-pressed','false');
  button.innerHTML='<span class="atelier-item-art" aria-hidden="true">'+(id==='none'?'<svg viewBox="0 0 100 100"><circle cx="50" cy="50" r="21" fill="none" stroke="currentColor" stroke-width="2"/><path d="m35 65 30-30" fill="none" stroke="currentColor" stroke-width="2"/></svg>':'<svg viewBox="'+(kind==='hat'?'5 -8 90 55':'12 30 76 70')+'"><use href="#mist-'+kind+'-'+id+'"></use></svg>')+'</span><span>'+label+'</span>';
  button.addEventListener('click',()=>{outfit[kind]=id;save()});
  return button;
 }
 hats.forEach(([id,label])=>$('#atelierHats').append(tile('hat',id,label)));
 details.forEach(([id,label])=>$('#atelierDetails').append(tile('detail',id,label)));
 colors.forEach(([id,color,label])=>{
  const button=document.createElement('button');button.type='button';button.className='atelier-swatch';button.dataset.atelierColor=id;button.style.setProperty('--swatch',color);button.setAttribute('aria-label',label);button.addEventListener('click',()=>{outfit.color=id;save()});$('#atelierColors').append(button);
 });
 for(const [face,label] of Object.entries(faceCatalog)){
  const original=$('#mascotFaceLibrary [data-face-choice="'+face+'"]');if(!original)continue;
  const button=original.cloneNode(true);button.className='atelier-face';button.removeAttribute('title');button.removeAttribute('data-tooltip');button.removeAttribute('data-face-choice');button.dataset.atelierFace=face;
  button.addEventListener('click',()=>{applyMascotChoice(face);sync()});$('#atelierFaces').append(button);
 }
 const tabs=$$('[data-atelier-tab]');
 tabs.forEach((button,index)=>{
  button.addEventListener('click',()=>{
   tabs.forEach(tab=>{const active=tab===button;tab.setAttribute('aria-selected',String(active));tab.tabIndex=active?0:-1});
   $$('[data-atelier-pane]').forEach(pane=>{pane.hidden=pane.dataset.atelierPane!==button.dataset.atelierTab;if(!pane.hidden&&projectMotionEnabled())pane.animate?.([{opacity:0,transform:'translateY(5px)'},{opacity:1,transform:'translateY(0)'}],{duration:200,easing:'ease-out'})});
  });
  button.addEventListener('keydown',event=>{
   if(!['ArrowLeft','ArrowRight','Home','End'].includes(event.key))return;event.preventDefault();
   const next=event.key==='Home'?0:event.key==='End'?tabs.length-1:(index+(event.key==='ArrowRight'?1:-1)+tabs.length)%tabs.length;tabs[next].click();tabs[next].focus();
  });
 });
 const originalChoice=applyMascotChoice;
 applyMascotChoice=function(face){originalChoice(face);sync()};
 $('#atelierRemoveAccessories').onclick=()=>{outfit.hat='none';outfit.detail='none';save()};
 const portrait=$('#settingsMistAvatar .chat-mascot');portrait.tabIndex=0;portrait.removeAttribute('aria-hidden');wireMistTouch(portrait);
 $$('#messageList .chat-mascot').forEach(wireMistTouch);
 const observer=new MutationObserver(()=>{$$('#messageList .chat-mascot').forEach(mascot=>{dress(mascot);wireMistTouch(mascot)})});
 observer.observe($('#messageList'),{childList:true,subtree:true});
 sync();
})();


// Additional appearance choices are scoped and persisted to each theme.
(function initThemeDetails(){
 const key='mist-theme-details-v1';
 const defaults={accent:'auto',customColor:'#82b7f8',contrast:'normal',panels:'glass',cloudStrength:100,cloudPosition:'both',starBrightness:100,starDensity:'normal',planetStrength:100,planetSize:'normal',warmth:0};
 const options={accent:['auto','blue','sage','lilac','sand','custom'],contrast:['soft','normal','high'],panels:['glass','solid'],cloudPosition:['both','bottom','top'],starDensity:['sparse','normal','rich'],planetSize:['small','normal','large']};
 const colors={blue:'#95b7d6',sage:'#9bbfb0',lilac:'#b9a9d6',sand:'#d4bf99'};
 let records={};
 try{const raw=JSON.parse(localStorage.getItem(key)||'{}');if(raw&&typeof raw==='object'&&!Array.isArray(raw))records=raw}catch{}
 function read(theme){
  const value={...defaults},raw=records[theme]||{};
  for(const name of Object.keys(defaults)){
   if(name==='customColor'&&MistCore.validHex(raw[name]))value[name]=raw[name];
   else if(options[name]?.includes(raw[name]))value[name]=raw[name];
   else if(typeof defaults[name]==='number'&&Number.isFinite(raw[name]))value[name]=Math.max(name==='planetStrength'?15:0,Math.min(100,raw[name]));
  }
  return value;
 }
 let current=read(prefs.theme);
 const mixed=(a,b,p)=>'#'+[0,2,4].map(i=>Math.round(parseInt(a.slice(i,i+2),16)*(1-p)+parseInt(b.slice(i,i+2),16)*p).toString(16).padStart(2,'0')).join('');
 function apply(){
  const body=document.body,style=body.style;
  body.dataset.themeContrast=current.contrast;body.dataset.panelStyle=current.panels;body.dataset.cloudPosition=current.cloudPosition;
  if(current.accent==='auto'){style.removeProperty('--blue');style.removeProperty('--primary');style.removeProperty('--send-ink')}
  else{const color=current.accent==='custom'?current.customColor:colors[current.accent];style.setProperty('--blue',color);style.setProperty('--primary',color);style.setProperty('--send-ink',MistCore.contrastInk(color))}
  style.setProperty('--theme-cloud-strength',String(current.cloudStrength/100));
  style.setProperty('--theme-star-dim',String(1-current.starBrightness/100));
  style.setProperty('--theme-star-grid',({sparse:'2200px 1375px',normal:'1600px 1000px',rich:'1100px 688px'})[current.starDensity]);
  style.setProperty('--theme-planet-strength',String(current.planetStrength/100));
  style.setProperty('--theme-planet-size',({small:'190px',normal:'255px',large:'320px'})[current.planetSize]);
  const lightColors={'--stage':['edf5ff','fff6e9'],'--surface':['e2edfa','f4eadc'],'--surface2':['d6e5f7','ecdeca'],'--sidebar':['e2edfa','f0e7da']};
  for(const [name,pair] of Object.entries(lightColors))if(prefs.theme==='light')style.setProperty(name,mixed(pair[0],pair[1],current.warmth/100));else style.removeProperty(name);
  sync();
 }
 function sync(){
  $$('[data-theme-options]').forEach(pane=>{
   const wasHidden=pane.hidden;pane.hidden=pane.dataset.themeOptions!==prefs.theme;
   if(wasHidden&&!pane.hidden&&projectMotionEnabled())pane.animate?.([{opacity:0,transform:'translateY(5px)'},{opacity:1,transform:'translateY(0)'}],{duration:200,easing:'cubic-bezier(.2,.7,.2,1)'});
  });
  $$('[data-theme-detail]').forEach(input=>{
   const name=input.dataset.themeDetail;input.value=String(current[name]);
   input.disabled=!$('[data-pref="decorations"]').checked&&(['cloudStrength','cloudPosition','planetStrength','planetSize'].includes(name));
  });
  $$('[data-theme-value]').forEach(out=>out.textContent=current[out.dataset.themeValue]+'%');
  $$('[data-theme-accent]').forEach(button=>button.setAttribute('aria-pressed',String(button.dataset.themeAccent===current.accent)));
  customAccent.dataset.selected=String(current.accent==='custom');customAccent.style.setProperty('--custom-color',current.customColor);customAccentInput.value=current.customColor;
  $('#blurSlider').disabled=current.panels==='solid';
  $('#blurSlider').setAttribute('aria-disabled',String(current.panels==='solid'));
 }
 function save(){records[prefs.theme]={...current};try{localStorage.setItem(key,JSON.stringify(records))}catch{}}
 for(const [name,color,label] of [['auto',null,'Cor do tema'],['blue',colors.blue,'Azul'],['sage',colors.sage,'Sálvia'],['lilac',colors.lilac,'Lilás'],['sand',colors.sand,'Areia']]){
  const button=document.createElement('button');button.type='button';button.className='theme-accent-swatch';button.dataset.themeAccent=name;button.setAttribute('aria-label',label);button.setAttribute('aria-pressed','false');if(color)button.style.setProperty('--swatch',color);
  button.onclick=()=>{current.accent=name;save();apply();$('#appearanceThemeStatus').textContent=''};$('#themeAccentChoices').append(button);
 }
 const customAccent=document.createElement('label');customAccent.className='theme-accent-swatch mist-custom-color theme-custom-color';customAccent.title='Cor personalizada';customAccent.tabIndex=0;customAccent.setAttribute('role','button');customAccent.setAttribute('aria-label','Escolher cor de destaque personalizada');customAccent.setAttribute('aria-haspopup','dialog');customAccent.setAttribute('aria-controls','mistColorPicker');customAccent.setAttribute('aria-expanded','false');
 const customAccentInput=document.createElement('input');customAccentInput.type='color';customAccentInput.tabIndex=-1;customAccentInput.id='themeCustomColor';customAccentInput.setAttribute('aria-label','Escolher cor de destaque personalizada');customAccentInput.oninput=()=>{current.accent='custom';current.customColor=customAccentInput.value;save();apply();$('#appearanceThemeStatus').textContent=''};customAccent.append(customAccentInput);$('#themeAccentChoices').append(customAccent);
 $$('[data-theme-detail]').forEach(input=>input.addEventListener(input.type==='range'?'input':'change',()=>{
  current[input.dataset.themeDetail]=input.type==='range'?Number(input.value):input.value;save();apply();$('#appearanceThemeStatus').textContent='';
 }));
 $('[data-pref="decorations"]').addEventListener('change',sync);
 const previousSetTheme=setTheme;
 setTheme=function(theme){if(!['dark','light','starry'].includes(theme))return;save();previousSetTheme(theme);current=read(prefs.theme);apply();$('#appearanceThemeStatus').textContent=''};
 $('#resetCurrentTheme').onclick=()=>{
  current={...defaults};
  const decoration=$('[data-pref="decorations"]');decoration.checked=true;decoration.dispatchEvent(new Event('change',{bubbles:true}));
  $('#blurSlider').value=22;$('#blurSlider').dispatchEvent(new Event('input',{bubbles:true}));
  save();apply();$('#appearanceThemeStatus').textContent='Tema restaurado.';
 };
 apply();
})();


// Theme-aware, select-only comboboxes, keeping the native selects as state owners.
(function initMistSelects(){
 const selects=$$('select.pref-select');
 if(!selects.length)return;
 const valueDescriptor=Object.getOwnPropertyDescriptor(HTMLSelectElement.prototype,'value');
 const menu=document.createElement('div');menu.id='mistSelectMenu';menu.className='mist-select-menu';menu.setAttribute('role','listbox');menu.hidden=true;document.body.append(menu);
 let opened=null,active=-1,closeTimer=0,typed='',typeTimer=0;
 function close(focus=false,instant=false){
  const old=opened;opened=null;typed='';clearTimeout(typeTimer);
  if(old){old.button.setAttribute('aria-expanded','false');old.button.removeAttribute('aria-activedescendant');if(focus)old.button.focus({preventScroll:true})}
  clearTimeout(closeTimer);
  menu.classList.remove('is-open');
  if(instant||document.body.dataset.motion==='off'||matchMedia('(prefers-reduced-motion: reduce)').matches)menu.hidden=true;
  else closeTimer=setTimeout(()=>{if(!opened)menu.hidden=true},130);
 }
 function label(select){return select.options[select.selectedIndex]?.textContent.trim()||'Selecionar'}
 function sync(entry){
  entry.text.textContent=label(entry.select);
  entry.button.disabled=entry.select.disabled;
  entry.button.setAttribute('aria-label',(entry.select.getAttribute('aria-label')||'Selecionar')+': '+label(entry.select));
  if(opened===entry){if(entry.select.disabled)close(false,true);else render()}
 }
 function enabledIndices(){return Array.from(opened.select.options).map((option,i)=>!option.disabled&&!option.hidden?i:-1).filter(i=>i>=0)}
 function highlight(index){
  if(!opened)return;active=index;
  Array.from(menu.children).forEach(row=>row.classList.toggle('is-active',Number(row.dataset.optionIndex)===index));
  const row=Array.from(menu.children).find(row=>Number(row.dataset.optionIndex)===index);
  if(row){
   opened.button.setAttribute('aria-activedescendant',row.id);
   const top=row.offsetTop,bottom=top+row.offsetHeight;
   if(top<menu.scrollTop)menu.scrollTop=top;
   else if(bottom>menu.scrollTop+menu.clientHeight)menu.scrollTop=bottom-menu.clientHeight;
  }
 }
 function render(){
  if(!opened)return;
  menu.replaceChildren();menu.setAttribute('aria-label',opened.select.getAttribute('aria-label')||'Opções');
  Array.from(opened.select.options).forEach((option,index)=>{
   if(option.hidden)return;
   const row=document.createElement('div');row.id='mistSelectOption-'+index;row.className='mist-select-option';row.dataset.optionIndex=String(index);
   row.setAttribute('role','option');row.setAttribute('aria-selected',String(index===opened.select.selectedIndex));
   row.setAttribute('aria-disabled',String(option.disabled));
   const text=document.createElement('span');text.textContent=option.textContent;
   const check=document.createElementNS('http://www.w3.org/2000/svg','svg');check.setAttribute('viewBox','0 0 24 24');check.setAttribute('aria-hidden','true');
   const use=document.createElementNS('http://www.w3.org/2000/svg','use');use.setAttribute('href','#i-copy-done');check.append(use);row.append(text,check);menu.append(row);
  });
  highlight(opened.select.selectedIndex);
 }
 function place(){
  if(!opened)return;
  const rect=opened.button.getBoundingClientRect(),spaceBelow=innerHeight-rect.bottom-12,spaceAbove=rect.top-12;
  menu.style.minWidth=Math.min(Math.max(rect.width,152),innerWidth-20)+'px';
  menu.style.maxWidth=Math.min(280,innerWidth-20)+'px';
  menu.style.maxHeight=Math.max(64,Math.min(286,Math.max(spaceBelow,spaceAbove)))+'px';
  const width=menu.offsetWidth,height=menu.offsetHeight;
  const above=spaceBelow<height&&spaceAbove>spaceBelow;
  menu.style.left=Math.max(10,Math.min(rect.left,innerWidth-width-10))+'px';
  menu.style.top=Math.max(10,above?rect.top-height-6:Math.min(rect.bottom+6,innerHeight-height-10))+'px';
  menu.style.transformOrigin=above?'bottom center':'top center';
 }
 function open(entry){
  if(entry.select.disabled)return;
  if(opened===entry){close();return}
  close(false,true);clearTimeout(closeTimer);opened=entry;menu.hidden=false;menu.classList.remove('is-open');
  entry.button.setAttribute('aria-expanded','true');render();place();
  // Only one finite entrance, respecting both motion preferences.
  void menu.offsetWidth;menu.classList.add('is-open');
 }
 function choose(index){
  if(!opened||!opened.select.options[index]||opened.select.options[index].disabled)return;
  const entry=opened,old=entry.select.value;
  entry.select.value=entry.select.options[index].value;
  close(true);
  if(old!==entry.select.value){entry.select.dispatchEvent(new Event('input',{bubbles:true}));entry.select.dispatchEvent(new Event('change',{bubbles:true}))}
  sync(entry);
 }
 for(const [index,select] of selects.entries()){
  const wrapper=document.createElement('span');wrapper.className='mist-select';
  const button=document.createElement('button');button.type='button';button.className='mist-select-trigger';button.id='mistSelectTrigger-'+index;button.setAttribute('role','combobox');button.setAttribute('aria-haspopup','listbox');button.setAttribute('aria-expanded','false');button.setAttribute('aria-controls',menu.id);
  const text=document.createElement('span');text.className='mist-select-value';
  button.innerHTML='<svg class="mist-select-chevron" viewBox="0 0 24 24" aria-hidden="true"><path d="m8 10 4 4 4-4" fill="none" stroke="currentColor" stroke-width="1.7" stroke-linecap="round" stroke-linejoin="round"/></svg>';button.prepend(text);
  select.before(wrapper);wrapper.append(select,button);select.classList.add('mist-native-select');select.tabIndex=-1;select.setAttribute('aria-hidden','true');
  const entry={select,button,text};
  // Existing preference code writes .value directly; keep the visible label in sync.
  if(valueDescriptor?.get&&valueDescriptor?.set)Object.defineProperty(select,'value',{configurable:true,get(){return valueDescriptor.get.call(this)},set(value){valueDescriptor.set.call(this,value);sync(entry)}});
  select.addEventListener('change',()=>sync(entry));
  new MutationObserver(()=>sync(entry)).observe(select,{attributes:true,attributeFilter:['disabled','aria-label'],childList:true,subtree:true,characterData:true});
  button.onclick=()=>open(entry);
  button.addEventListener('keydown',event=>{
   const key=event.key;
   if(key==='Escape'&&opened){event.preventDefault();event.stopPropagation();close(true);return}
   if(key==='Tab'){close();return}
   if(['ArrowDown','ArrowUp','Home','End'].includes(key)){
    event.preventDefault();if(opened!==entry)open(entry);
    const indices=enabledIndices();if(!indices.length)return;
    const at=indices.indexOf(active),next=key==='Home'?indices[0]:key==='End'?indices.at(-1):indices[Math.max(0,Math.min(indices.length-1,at+(key==='ArrowDown'?1:-1)))];
    highlight(next);return;
   }
   if((key==='Enter'||key===' ')&&opened===entry){event.preventDefault();choose(active);return}
   if(key.length===1&&!event.ctrlKey&&!event.metaKey&&!event.altKey){
    event.preventDefault();if(opened!==entry)open(entry);clearTimeout(typeTimer);typed+=key.toLocaleLowerCase('pt-BR');
    const found=enabledIndices().find(i=>select.options[i].textContent.trim().toLocaleLowerCase('pt-BR').startsWith(typed));
    if(found!==undefined)highlight(found);typeTimer=setTimeout(()=>typed='',650);
   }
  });
  sync(entry);
 }
 menu.addEventListener('pointerdown',event=>event.preventDefault());
 menu.addEventListener('pointermove',event=>{const row=event.target.closest('[data-option-index]');if(row&&row.getAttribute('aria-disabled')!=='true')highlight(Number(row.dataset.optionIndex))});
 menu.addEventListener('click',event=>{const row=event.target.closest('[data-option-index]');if(row)choose(Number(row.dataset.optionIndex))});
 document.addEventListener('pointerdown',event=>{if(opened&&!opened.button.contains(event.target)&&!menu.contains(event.target))close()});
 document.addEventListener('focusin',event=>{if(opened&&!opened.button.contains(event.target)&&!menu.contains(event.target))close()});
 document.addEventListener('scroll',event=>{if(opened&&event.target!==menu&&!menu.contains(event.target))close(false,true)},true);
 window.addEventListener('resize',()=>close(false,true));
})();


// Native range gestures and keyboard behaviour, with a theme-aware visual track.
(function initMistRanges(){
 const descriptor=Object.getOwnPropertyDescriptor(HTMLInputElement.prototype,'value');
 const ranges=$$('input[type="range"]');
 function refresh(input){
  const min=Number(input.min||0),max=Number(input.max||100),value=Number(input.value);
  const progress=max>min?Math.max(0,Math.min(100,(value-min)/(max-min)*100)):0;
  input.style.setProperty('--range-fill',progress+'%');
  const pixels=input.id==='blurSlider'||input.dataset.pref==='fontSize';
  if(input.parentElement.classList.contains('mist-tool-level-control'))updateToolLevel(input);
  else input.setAttribute('aria-valuetext',input.value+(pixels?' pixels':'%'));
  if(input.disabled)input.classList.remove('is-range-dragging');
 }
 for(const input of ranges){
  input.classList.add('mist-range');
  if(descriptor?.get&&descriptor?.set)Object.defineProperty(input,'value',{configurable:true,get(){return descriptor.get.call(this)},set(value){descriptor.set.call(this,value);refresh(this)}});
  input.addEventListener('input',()=>refresh(input));
  input.addEventListener('change',()=>refresh(input));
  input.addEventListener('pointerdown',()=>{if(!input.disabled)input.classList.add('is-range-dragging')});
  input.addEventListener('blur',()=>input.classList.remove('is-range-dragging'));
  new MutationObserver(()=>refresh(input)).observe(input,{attributes:true,attributeFilter:['min','max','disabled','value']});
  refresh(input);
 }
 const release=()=>ranges.forEach(input=>input.classList.remove('is-range-dragging'));
 document.addEventListener('pointerup',release);
 document.addEventListener('pointercancel',release);
 window.addEventListener('blur',release);
})();



// Native scrolling with gradual fading at both list edges.
(function initSidebarSoftBoundary(){
 const library=$('#sidebarLibrary'),nodes=new Set(),near=new Set();
 let frame=0;
 const clamp=value=>Math.max(0,Math.min(1,value));
 const ease=value=>{const t=clamp(value);return t*t*(3-2*t)};
 function edgeOpacity(top,bottom,viewTop,viewBottom,scrollTop,remaining){
  return Math.min(1-ease(scrollTop/42)*(1-ease((bottom-viewTop)/48)),1-ease(remaining/42)*(1-ease((viewBottom-top)/44)));
 }
 function paint(){
  frame=0;const bounds=library.getBoundingClientRect();
  const remaining=Math.max(0,library.scrollHeight-library.clientHeight-library.scrollTop);
  for(const node of near){
   if(!node.isConnected)continue;
   const rect=node.getBoundingClientRect(),alpha=edgeOpacity(rect.top,rect.bottom,bounds.top,bounds.bottom,library.scrollTop,remaining);
   const opacity=alpha.toFixed(3),blur=((1-alpha)*1.4).toFixed(2)+'px';
   if(node.style.getPropertyValue('--sidebar-edge-opacity')!==opacity)node.style.setProperty('--sidebar-edge-opacity',opacity);
   if(node.style.getPropertyValue('--sidebar-edge-blur')!==blur)node.style.setProperty('--sidebar-edge-blur',blur);
  }
 }
 function queue(){if(!frame)frame=requestAnimationFrame(paint)}
 const visibility=window.IntersectionObserver?new IntersectionObserver(entries=>{
  for(const entry of entries){
   if(entry.isIntersecting)near.add(entry.target);
   else{near.delete(entry.target);entry.target.style.setProperty('--sidebar-edge-opacity','0')}
  }
  queue();
 },{root:library,rootMargin:'70px 0px',threshold:0}):null;
 function refresh(){
  for(const node of nodes)if(!node.isConnected){visibility?.unobserve(node);nodes.delete(node);near.delete(node)}
  library.querySelectorAll('.chat-row,.project-chat-row,.conversation-heading').forEach(node=>{
   if(nodes.has(node))return;
   nodes.add(node);near.add(node);node.classList.add('sidebar-scroll-fade');visibility?.observe(node);
  });
  queue();
 }
 library.addEventListener('scroll',queue,{passive:true});
 library.addEventListener('transitionend',queue);
 new MutationObserver(refresh).observe(library,{childList:true,subtree:true});
 new ResizeObserver(queue).observe(library);
 window.addEventListener('resize',queue,{passive:true});
 refresh();
})();



const v2API={get chats(){return chats},set chats(value){chats=value},get selected(){return selected},set selected(value){selected=value},get route(){return route},get prefs(){return prefs},get storageFailed(){return v2StorageFailed},get migration(){return v2Migration},get chosenFace(){return chosenMascotFace},get memoryCategory(){return categorySelection.memory},set memoryCategory(value){categorySelection.memory=value},get selectedProjectId(){return selectedProjectId},syncContextSidebar,renameConversation,assignChatToProject,openProject,projectIconMarkup,projectColor,createResponseProgress,responseProgressPhrases,stopVoice:()=>recognition?.stop(),persist,notify,clearSidebarSearch,renderProjectDetailChats,get projects(){return workspaceProjects},get folders(){return workspaceFolders},get images(){return getGeneratedCreations()},saveWorkspaceCollections,renderWorkspaceCollections,get files(){return composerFiles},set files(value){composerFiles=value},get mode(){return composerMode},set mode(value){composerMode=value},get planning(){return composerPlanning},set planning(value){composerPlanning=value},renderComposerExtras,captureHomeAnimation,cancelHomeAnimation,animateHomeToChat,closeComposerMenus,setComposerPanel,projectMotionEnabled};
Object.defineProperty(v2API,'collectionCard',{get:()=>collectionCard,set:value=>collectionCard=value});
Object.defineProperty(v2API,'archiveConversation',{get:()=>archiveConversation,set:value=>archiveConversation=value});
Object.defineProperty(v2API,'renderMessages',{get:()=>renderMessages,set:value=>renderMessages=value});
Object.defineProperty(v2API,'renderChatList',{get:()=>renderChatList,set:value=>renderChatList=value});
Object.defineProperty(v2API,'navigate',{get:()=>navigate,set:value=>navigate=value});
Object.defineProperty(v2API,'openProjectConversation',{get:()=>openProjectConversation,set:value=>openProjectConversation=value});
Object.defineProperty(v2API,'startConversationDraft',{get:()=>startConversationDraft,set:value=>startConversationDraft=value});
Object.defineProperty(v2API,'chatMenuOptions',{get:()=>chatMenuOptions,set:value=>chatMenuOptions=value});
Object.defineProperty(v2API,'setTheme',{get:()=>setTheme,set:value=>setTheme=value});
Object.defineProperty(v2API,'applyPrefs',{get:()=>applyPrefs,set:value=>applyPrefs=value});
Object.defineProperty(v2API,'petMist',{get:()=>petMist,set:value=>petMist=value});
MistV2.install(v2API);

})();
