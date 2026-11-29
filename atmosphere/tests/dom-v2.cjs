/* Structural DOM tests. jsdom does not render or verify pixel layout. */
const assert=require('node:assert/strict'),fs=require('node:fs'),path=require('node:path');
const {JSDOM}=require('jsdom');
const project=path.resolve(__dirname,'..');
const fixture={chats:[{id:'one',title:'Primeira ideia',createdAt:1794090000000,messages:[{role:'user',text:'Organizar referência de arquitetura',sentAt:1794090000000},{role:'assistant',text:'Vamos organizar as referências.',sentAt:1794090001000}]},{id:'two',title:'Outra conversa',createdAt:1794090010000,messages:[{role:'user',text:'Testar o projeto',sentAt:1794090010000}]},{id:'empty',title:'Nova conversa',messages:[]}],selected:'one'};
async function create(width=1440,saved={},failWrites=false,withPopovers=false,blockedStorage=false){
 const dom=new JSDOM(fs.readFileSync(path.join(project,'src/index.html'),'utf8'),{url:'https://mist.test/',runScripts:'outside-only'}),w=dom.window;
 w.innerWidth=width;w.innerHeight=900;
 let next=1,now=0;const timers=new Map(),frames=new Map();
 w.setTimeout=(fn,delay=0)=>{const id=next++;timers.set(id,{fn,at:now+Number(delay)});return id};w.clearTimeout=id=>timers.delete(id);
 w.requestAnimationFrame=fn=>{const id=next++;frames.set(id,fn);return id};w.cancelAnimationFrame=id=>frames.delete(id);
 w.matchMedia=q=>({matches:q.includes('prefers-reduced-motion')?false:(q.match(/max-width:\s*(\d+)px/)?width<=Number(q.match(/max-width:\s*(\d+)px/)[1]):false),addEventListener(){},removeEventListener(){}});
 w.ResizeObserver=class{observe(){}unobserve(){}disconnect(){}};w.IntersectionObserver=class{observe(){}unobserve(){}disconnect(){}};
 w.HTMLElement.prototype.scrollTo=function(options){this.scrollTop=options.top||0;this.dispatchEvent(new w.Event('scroll'))};
 w.HTMLElement.prototype.scrollIntoView=function(){this.dataset.scrolledIntoView='true'};
 w.SpeechSynthesisUtterance=class{constructor(text){this.text=text}};
 w.speechSynthesis={current:null,speak(utterance){this.current=utterance},cancel(){this.current=null}};
 w.HTMLElement.prototype.getAnimations=()=>[];if(withPopovers){w.HTMLElement.prototype.showPopover=function(){this.dataset.testTopLayer='open'};w.HTMLElement.prototype.hidePopover=function(){this.dataset.testTopLayer='closed'}}
 w.HTMLElement.prototype.animate=function(){return {cancel(){},finished:Promise.resolve(),play(){}}};
 w.HTMLElement.prototype.setPointerCapture=function(){};w.HTMLElement.prototype.releasePointerCapture=function(){};w.HTMLElement.prototype.hasPointerCapture=()=>false;
 w.HTMLDialogElement.prototype.showModal=function(){this.open=true;this.dispatchEvent(new w.Event('toggle'))};w.HTMLDialogElement.prototype.close=function(){this.open=false;this.dispatchEvent(new w.Event('close'))};
 const downloads=[];w.URL.createObjectURL=blob=>{downloads.push(blob);return 'blob:test'};w.URL.revokeObjectURL=()=>{};w.CSS={escape:value=>value};
 w.localStorage.setItem('mist-workspace-v3',JSON.stringify(fixture));w.localStorage.setItem('mist-workspace-preferences-v3',JSON.stringify({theme:'dark',blur:22,motion:false}));
 for(const [k,v]of Object.entries(saved))w.localStorage.setItem(k,v);
 if(failWrites)w.Storage.prototype.setItem=function(){throw new Error('QuotaExceededError')};
 if(blockedStorage)Object.defineProperty(w,'localStorage',{get(){throw new w.DOMException('Storage blocked','SecurityError')}});
 const errors=[];w.addEventListener('error',e=>errors.push(e.error||e.message));
 for(const name of ['core.js','v2.js','mist.js']){if(name==='mist.js'){const install=w.MistV2.install;w.MistV2.install=api=>{w.__testAPI=api;return install.call(w.MistV2,api)}}try{w.eval(fs.readFileSync(path.join(project,'src/scripts',name),'utf8')+'\n//# sourceURL='+name)}catch(e){throw new Error('Startup '+name+': '+e.stack)}}
 const micro=async()=>{await Promise.resolve();await Promise.resolve()};
 async function flush(){await micro();for(let turn=0;turn<3;turn++){const todo=[...frames.values()];frames.clear();for(const fn of todo)fn(now);await micro()}if(errors.length)throw errors[0]}
 async function tick(ms){const end=now+ms;for(let n=0;n<1000;n++){const entry=[...timers].filter(([,v])=>v.at<=end).sort((a,b)=>a[1].at-b[1].at)[0];if(!entry)break;timers.delete(entry[0]);now=entry[1].at;entry[1].fn();await micro()}now=end;await flush()}
 await flush();return {dom,w,$:s=>w.document.querySelector(s),$$:s=>[...w.document.querySelectorAll(s)],tick,flush,errors,downloads};
}
(async()=>{
 const legacyNote={id:'legacy-note-7',text:'Nota manual antiga recuperável',category:'idea',createdAt:1794090000000};
 const legacySnippet={conversationId:'one',messageIndex:0,question:'Pergunta antiga',answer:'Trecho guardado antigo',savedAt:1794090001000};
 const legacySavedTurns={[JSON.stringify(['one',0,'Pergunta antiga'])]:legacySnippet};
 const legacy=await create(1440,{
  'mist-atmosphere-v2-notes':JSON.stringify([legacyNote]),
  'mist-saved-turns-v1':JSON.stringify(legacySavedTurns)
 });
 legacy.$('[data-nav="memory"]').click();await legacy.flush();
 assert.ok(legacy.$('.view[data-view="memory"]').textContent.includes(legacyNote.text));
 assert.ok(legacy.$('.view[data-view="memory"]').textContent.includes(legacySnippet.answer));
 legacy.$('[data-nav="settings"]').click();
 legacy.$('[data-category-route="settings"][data-category="data"]').click();await legacy.flush();
 assert.ok(legacy.$('#v2ExportAll'));
 let downloadedName=null;legacy.w.HTMLAnchorElement.prototype.click=function(){downloadedName=this.download};
 legacy.$('#v2ExportAll').click();
 const blob=legacy.downloads.at(-1),blobSymbol=Object.getOwnPropertySymbols(blob).find(symbol=>symbol.description==='impl');
 const backup=JSON.parse(blob[blobSymbol]._buffer.toString());
 assert.equal(downloadedName,'mist-atmosphere-v2-backup.json');
 assert.deepEqual(JSON.parse(backup.records['mist-atmosphere-v2-notes']),[legacyNote]);
 assert.deepEqual(JSON.parse(backup.records['mist-saved-turns-v1']),legacySavedTurns);
 assert.equal(JSON.parse(backup.records['mist-workspace-v3']).chats.length,2);
 assert.equal(legacy.w.localStorage.getItem('mist-atmosphere-v2-notes'),JSON.stringify([legacyNote]));
 assert.equal(legacy.w.localStorage.getItem('mist-saved-turns-v1'),JSON.stringify(legacySavedTurns));
 legacy.dom.window.close();
 console.log('PASS legacy HTML profile: manual notes and saved snippets remain visible and export in the complete backup.');

 const app=await create(),{w,$,$$}=app;
 assert.equal(w.document.documentElement.dataset.mistReady,'v2');assert.deepEqual($$('.rail [data-nav]').map(button=>button.dataset.nav),['chat','projects','memory','gallery','settings']);assert.equal($('#navMoreToggle'),null);assert.equal($('#navOverflowMenu'),null);assert.equal($('.mist-chat-header').nextElementSibling,$('#chatScroll'));assert.equal($('.mist-chat-header-glass').textContent,'');assert.ok(!$('.mist-chat-header-glass').contains($('.mist-chat-title')));assert.equal($('#chatProjectContext'),null);
 assert.equal(JSON.parse(w.localStorage.getItem('mist-workspace-v3')).chats.length,2);
 const snap=JSON.parse(w.localStorage.getItem('mist-atmosphere-v2-snapshot'));assert.equal(JSON.parse(snap.records['mist-workspace-v3']).chats.length,3);
 assert.equal($$('#chatList .chat-row').length,2);
 // Only one sidebar row owns hover/keyboard interaction, regardless of retained browser focus.
 const firstRow=$('[data-chat-id="one"]'),secondRow=$('[data-chat-id="two"]');firstRow.dispatchEvent(new w.MouseEvent('pointerover',{clientY:10,bubbles:true}));firstRow.querySelector('.chat-item').focus();secondRow.dispatchEvent(new w.MouseEvent('pointerover',{clientY:40,bubbles:true}));assert.equal($$('#sidebarLibrary .is-interacting-row').length,1);assert.equal(secondRow.classList.contains('is-interacting-row'),true);assert.equal(firstRow.classList.contains('is-interacting-row'),false);assert.equal($('#sidebarLibrary').dataset.input,'pointer');
 firstRow.dispatchEvent(new w.MouseEvent('pointerover',{clientY:40,bubbles:true}));assert.ok(secondRow.classList.contains('is-interacting-row'),'a mudança de altura não deve trocar a linha sob o ponteiro parado');
 w.document.dispatchEvent(new w.KeyboardEvent('keydown',{key:'Tab',bubbles:true}));firstRow.querySelector('.chat-item').focus();assert.equal(firstRow.classList.contains('is-interacting-row'),true);assert.equal($$('#sidebarLibrary .is-interacting-row').length,1);secondRow.dispatchEvent(new w.MouseEvent('pointermove',{clientY:42,bubbles:true}));assert.equal(secondRow.classList.contains('is-interacting-row'),true);$('#sidebarLibrary').dispatchEvent(new w.MouseEvent('pointerleave'));assert.equal($$('#sidebarLibrary .is-interacting-row').length,0);
 // Drafts survive switching and a new app instance.
 $('#message').value='Meu rascunho na primeira';$('#message').dispatchEvent(new w.Event('input',{bubbles:true}));await app.tick(250);
 $('[data-chat-id="two"] .chat-item').click();await app.flush();assert.equal($('#message').value,'');
 $('#message').value='Rascunho da segunda';$('#message').dispatchEvent(new w.Event('input',{bubbles:true}));await app.tick(250);
 $('[data-chat-id="one"] .chat-item').click();await app.flush();assert.equal($('#message').value,'Meu rascunho na primeira');
 const session=w.localStorage.getItem('mist-atmosphere-v2-session');const reloaded=await create(1440,{'mist-atmosphere-v2-session':session});assert.equal(reloaded.$('#message').value,'Meu rascunho na primeira');reloaded.dom.window.close();
 for(const page of ['memory','gallery','projects','chat']){$('.rail [data-nav="'+page+'"]').click();await app.flush();assert.equal($('.view.active').dataset.view,page);assert.equal($('.rail [aria-current="page"]').dataset.nav,page)}
 assert.equal($('.mist-topbar'),null);
 const appMenu=$('#mainAppMenu'),menuTrigger=$('#mainMenuToggle');
 for(const id of ['appBack','appForward','toggleSidebar','commandLauncher'])assert.ok(appMenu.contains($('#'+id)));
 assert.equal($('.mist-window-controls').parentElement,$('#app'));
 menuTrigger.click();$('#appBack').click();await app.flush();assert.equal($('.view.active').dataset.view,'projects');assert.equal(appMenu.hidden,true);
 menuTrigger.click();$('#appForward').click();await app.flush();assert.equal($('.view.active').dataset.view,'chat');
 const sidebarExpanded=$('#toggleSidebar').getAttribute('aria-expanded');
 menuTrigger.click();$('#toggleSidebar').click();assert.notEqual($('#toggleSidebar').getAttribute('aria-expanded'),sidebarExpanded);assert.equal(appMenu.hidden,true);
 menuTrigger.click();$('#toggleSidebar').click();
 menuTrigger.click();$('#commandLauncher').focus();$('#commandLauncher').click();assert.equal($('#commandPalette').open,true);assert.equal(appMenu.hidden,true);
 $('#commandPalette').dispatchEvent(new w.Event('cancel',{cancelable:true}));await app.flush();assert.equal($('#commandPalette').open,false);assert.equal(w.document.activeElement,menuTrigger);
 const headerTitle=$('button.mist-chat-title'),inlineTitle=$('.mist-chat-title-input');
 headerTitle.click();assert.equal(w.document.activeElement,inlineTitle);assert.equal(inlineTitle.value,'Primeira ideia');
 inlineTitle.value='Nome descartado';inlineTitle.dispatchEvent(new w.KeyboardEvent('keydown',{key:'Escape',bubbles:true}));assert.equal(headerTitle.textContent,'Primeira ideia');
 $('#chatList [data-chat-id="two"] .chat-action').click();$$('#conversationPopup button').find(node=>node.textContent==='Renomear conversa').click();
 assert.equal(inlineTitle.value,'Outra conversa');assert.equal(inlineTitle.hidden,false);assert.equal($('#renameConversationDialog'),null);
 inlineTitle.value='  Outra conversa revisada  ';inlineTitle.dispatchEvent(new w.KeyboardEvent('keydown',{key:'Enter',bubbles:true}));
 assert.equal(headerTitle.textContent,'Outra conversa revisada');assert.equal($('#chatList [data-chat-id="two"] .chat-name').textContent,'Outra conversa revisada');
 assert.equal(JSON.parse(w.localStorage.getItem('mist-workspace-v3')).chats.find(item=>item.id==='two').title,'Outra conversa revisada');
 $('#chatList [data-chat-id="one"] .chat-item').click();await app.flush();
 // Full content search finds a match absent from the title.
 $('#sidebarSearch').value='arquitetura';$('#sidebarSearch').dispatchEvent(new w.Event('input'));await app.flush();assert.equal($('[data-chat-id="one"]').hidden,false);assert.equal($('[data-chat-id="two"]').hidden,true);$('#sidebarSearchClear').click();await app.flush();
 // Submit, stop, and resume: no late response after stopping.
 $('#composer').dispatchEvent(new w.Event('submit',{bubbles:true,cancelable:true}));await app.flush();assert.equal($('#composer').getAttribute('aria-busy'),'true');assert.equal($('#message').value,'');
 $('.v2-response-state button').click();await app.tick(1200);let history=JSON.parse(w.localStorage.getItem('mist-workspace-v3'));assert.equal(history.chats.find(c=>c.id==='one').messages.length,3);assert.ok($('.v2-response-label').textContent.includes('interrompida'));
 $('.v2-response-state button').click();const reading=$('#chatScroll');Object.defineProperty(reading,'scrollHeight',{configurable:true,value:2400});Object.defineProperty(reading,'clientHeight',{configurable:true,value:600});reading.scrollTop=200;reading.dispatchEvent(new w.Event('scroll'));await app.tick(1200);assert.equal(reading.scrollTop,200,'a resposta não deve interromper a leitura');Object.defineProperty(reading,'offsetWidth',{value:900,configurable:true});Object.defineProperty(reading,'clientWidth',{value:870,configurable:true});reading.dispatchEvent(new w.Event('scroll'));assert.equal($('.view[data-view="chat"]').style.getPropertyValue('--mist-scrollbar-safe'),'15px');assert.equal($('.view[data-view="chat"]').style.getPropertyValue('--mist-scrollbar-gutter'),'15px');const chatRail=$('.mist-chat-scrollbar'),chatThumb=$('.mist-chat-scrollbar-thumb');Object.defineProperty($('.mist-window-controls'),'offsetHeight',{value:46,configurable:true});Object.defineProperty($('.composer-wrap'),'offsetHeight',{value:112,configurable:true});reading.dispatchEvent(new w.Event('scroll'));assert.equal(chatRail.style.top,'50px');assert.equal(chatRail.style.height,'426px');assert.equal(chatRail.hidden,false);assert.equal(chatRail.getAttribute('aria-valuemax'),'1800');assert.equal(chatThumb.style.height,'106.5px');chatRail.dispatchEvent(new w.KeyboardEvent('keydown',{key:'End',bubbles:true,cancelable:true}));assert.equal(reading.scrollTop,1800);assert.equal(chatThumb.style.transform,'translateY(319.5px)');chatRail.dispatchEvent(new w.KeyboardEvent('keydown',{key:'Home',bubbles:true,cancelable:true}));assert.equal(reading.scrollTop,0);assert.equal(chatThumb.style.transform,'translateY(0px)');chatRail.dispatchEvent(new w.WheelEvent('wheel',{deltaY:120,bubbles:true,cancelable:true}));assert.equal(reading.scrollTop,120);chatRail.getBoundingClientRect=()=>({top:50});chatRail.dispatchEvent(new w.MouseEvent('pointerdown',{button:0,clientY:476,bubbles:true,cancelable:true}));assert.equal(reading.scrollTop,1800);chatRail.dispatchEvent(new w.MouseEvent('pointerup',{button:0,bubbles:true}));assert.equal(chatRail.dataset.dragging,'false');reading.scrollTop=0;reading.dispatchEvent(new w.Event('scroll'));reading.scrollTop=200;reading.dispatchEvent(new w.Event('scroll'));assert.equal($('.v2-jump-latest').hidden,false);history=JSON.parse(w.localStorage.getItem('mist-workspace-v3'));assert.equal(history.chats.find(c=>c.id==='one').messages.length,4);assert.equal($('#composer').getAttribute('aria-busy'),'false');
 // Only the latest response displays the interactive mascot.
 const latestMist=$('#messageList .latest-assistant .chat-mascot');
 assert.ok($('#messageList .assistant:not(.latest-assistant)'));
 assert.deepEqual($$('#messageList .chat-mascot'),[latestMist]);
 latestMist.getBoundingClientRect=()=>({left:100,top:100,width:42,height:42,right:142,bottom:142});
 latestMist.dispatchEvent(new w.MouseEvent('pointerdown',{clientX:120,clientY:120,button:0,bubbles:true}));
 latestMist.dispatchEvent(new w.MouseEvent('pointermove',{clientX:160,clientY:160,button:0,bubbles:true}));
 assert.ok(latestMist.classList.contains('mist-away'));
 latestMist.dispatchEvent(new w.MouseEvent('pointerup',{clientX:160,clientY:160,button:0,bubbles:true}));
 await app.flush();
 assert.equal(latestMist.classList.contains('mist-away'),false);
 assert.equal($('.mist-float-shell'),null);
 // Multiple clicks never put empty conversations in any history/search list.
 $('#newChat').click();$('#newChat').click();await app.flush();assert.equal($$('#chatList .chat-row').length,2);
 $('#commandLauncher').click();await app.flush();assert.ok(!$('#commandResults').textContent.includes('Conversa vazia'));$('#commandPalette').close();
 // Theme configuration stays per theme; original theme details still function.
 $('[data-nav="settings"]').click();await app.flush();$('#v2AmbientLight').value='75';$('#v2AmbientLight').dispatchEvent(new w.Event('input'));$('#lightBtn').click();await app.flush();assert.equal($('#v2AmbientLight').value,'35');$('#v2QuietTheme').checked=true;$('#v2QuietTheme').dispatchEvent(new w.Event('change'));$('#darkBtn').click();await app.flush();assert.equal($('#v2AmbientLight').value,'75');assert.equal($('#v2QuietTheme').checked,false);$('#lightBtn').click();await app.flush();assert.equal($('#v2QuietTheme').checked,true);
 $('#starryBtn').click();await app.flush();assert.equal($('#v2AmbientLight').value,'35');const stars=$('[data-theme-detail="starBrightness"]');stars.value='55';stars.dispatchEvent(new w.Event('input'));assert.equal(w.document.body.style.getPropertyValue('--theme-star-dim'),'0.44999999999999996');const panels=$('[data-theme-detail="panels"]');panels.value='solid';panels.dispatchEvent(new w.Event('change'));assert.equal($('#blurSlider').disabled,true);panels.value='glass';panels.dispatchEvent(new w.Event('change'));assert.equal($('#blurSlider').disabled,false);
 // Bookmarks are visible in their own category rather than classified as facts.
 $('[data-nav="chat"]').click();$('[data-chat-id="one"] .chat-item').click();await app.flush();$$('.response-save').at(-1).click();await app.flush();$('[data-nav="memory"]').click();await app.flush();$('[data-category-route="memory"][data-category="saved"]').click();await app.flush();assert.ok($('.v2-memory-list').textContent.includes('TRECHO GUARDADO'));$('[data-category-route="memory"][data-category="all"]').click();await app.flush();
 // Memory notes are explicit and removal is reversible.
 $('[data-nav="memory"]').click();await app.flush();$('#v2MemoryAdd').click();assert.equal($('#v2NoteDialog').open,true);$('#v2NoteText').value='   ';$('#v2NoteForm').dispatchEvent(new w.Event('submit',{cancelable:true}));assert.equal($('#v2NoteDialog').open,true);assert.equal($('#v2NoteText').validity.valid,false);$('#v2NoteText').value='Uma hipótese para testar';$('#v2NoteText').dispatchEvent(new w.Event('input'));$('#v2NoteCategory').value='hypotheses';$('#v2NoteForm').dispatchEvent(new w.Event('submit',{cancelable:true}));await app.flush();assert.ok($('.v2-memory-list').textContent.includes('Uma hipótese para testar'));
 const map=$('.mist-memory-graph'),inspector=$('.mist-memory-inspector');
 assert.equal(map.hidden,false);assert.equal($('.v2-memory-list').hidden,true);
 assert.ok(map.querySelector('line.is-source'));
 map.querySelector('button[data-type="hypotheses"]').click();
 assert.ok(inspector.textContent.includes('Uma hipótese para testar'));
 const linkTarget=inspector.querySelector('select');
 linkTarget.value=linkTarget.options[1].value;linkTarget.dispatchEvent(new w.Event('change'));
 [...inspector.querySelectorAll('button')].find(button=>button.textContent==='Vincular').click();
 assert.equal(JSON.parse(w.localStorage.getItem('mist-atmosphere-v2-memory-links')).length,1);
 assert.ok(map.querySelector('line:not(.is-source).is-linked'));
 [...inspector.querySelectorAll('button')].find(button=>button.textContent==='Focar nos vínculos').click();
 assert.equal(map.querySelectorAll('.mist-memory-node').length,2);
 [...inspector.querySelectorAll('button')].find(button=>button.textContent==='Ver grafo completo').click();
 assert.ok(map.querySelectorAll('.mist-memory-node').length>=3);
 [...$$('.mist-memory-view-switch button')].find(button=>button.textContent==='Lista').click();
 assert.equal($('.v2-memory-list').hidden,false);
 $('.v2-memory-card .v2-text-button').click();await app.flush();assert.equal($('.v2-memory-undo').hidden,false);$('.v2-memory-undo button').click();await app.flush();assert.ok($('.v2-memory-list').textContent.includes('Uma hipótese para testar'));
 const storedConversations=w.localStorage.getItem('mist-workspace-v3');
 $('#mistClearMemoryExamples').click();
 assert.equal(map.querySelectorAll('.mist-memory-node').length,0);
 assert.deepEqual(JSON.parse(w.localStorage.getItem('mist-saved-turns-v1')),{});
 assert.equal(w.localStorage.getItem('mist-workspace-v3'),storedConversations);
 const exampleBackup=JSON.parse(w.localStorage.getItem('mist-atmosphere-v2-memory-reset-backup'));
 assert.equal(exampleBackup.notes.length,1);
 assert.equal(exampleBackup.links.length,1);
 assert.equal(Object.keys(exampleBackup.saved).length,1);
 $('#mistRestoreMemoryExamples').click();
 assert.equal(map.querySelectorAll('.mist-memory-node').length,3);
 assert.equal($('#mistRestoreMemoryExamples').hidden,true);
 // Archive and restore do not delete content.
 $('[data-nav="chat"]').click();$('#chatList [data-chat-id="one"] .chat-item').click();await app.flush();$('#chatList [data-chat-id="one"] .chat-action[aria-label^="Opções"]').click();$$('#conversationPopup button').find(node=>node.textContent==='Arquivar conversa').click();await app.flush();assert.equal($('#chatList [data-chat-id="one"]'),null);assert.ok($('#archivedSidebarList [data-chat-id="one"]'));assert.equal(JSON.parse(w.localStorage.getItem('mist-workspace-v3')).chats.find(c=>c.id==='one').messages.length,4);$('[data-library-toggle="archived"]').click();await app.flush();assert.equal($('[data-library-toggle="archived"]').getAttribute('aria-expanded'),'true');$('#archivedSidebarList [data-chat-id="one"] .chat-action').click();$$('#conversationPopup button').find(node=>node.textContent==='Restaurar conversa').click();await app.flush();assert.ok($('#chatList [data-chat-id="one"]'));assert.equal($('.pin-action'),null);assert.equal($('[data-library-toggle="pinned"]'),null);
 // Project creation, notes and conversation assignment preserve context.
 $('[data-nav="projects"]').click();await app.flush();$('#createProject').click();await app.flush();$('#projectCustomName').value='Projeto V2';$('#projectCustomName').dispatchEvent(new w.Event('input',{bubbles:true}));$('#projectCustomDescription').value='Referências e passos';$('#projectCustomDescription').dispatchEvent(new w.Event('input',{bubbles:true}));$('#projectCustomizeForm').dispatchEvent(new w.Event('submit',{cancelable:true}));await app.flush();const projectData=JSON.parse(w.localStorage.getItem('mist-projects-v1')).find(item=>item.name==='Projeto V2');assert.ok(projectData);$('#projectContext').value='Manter a identidade da Mist';$('#projectContext').dispatchEvent(new w.Event('input'));assert.equal(JSON.parse(w.localStorage.getItem('mist-projects-v1')).find(item=>item.id===projectData.id).context,'Manter a identidade da Mist');$('#projectDetailAdd').click();$('#projectActionNew').click();await app.flush();$('#message').value='Primeiro passo do projeto';$('#message').dispatchEvent(new w.Event('input'));$('#composer').dispatchEvent(new w.Event('submit',{cancelable:true,bubbles:true}));await app.tick(1200);assert.equal(JSON.parse(w.localStorage.getItem('mist-workspace-v3')).chats.find(item=>item.title==='Primeiro passo do projeto').projectId,projectData.id);
 // Folders keep notes and reversible references to real projects.
 w.__testAPI.navigate('creations');await app.flush();$('#createFolder').click();$('#workspaceNameInput').value='Referências da V2';$('#workspaceNameForm').dispatchEvent(new w.Event('submit',{cancelable:true}));await app.flush();const folderCard=$$('.creation-card').find(node=>node.querySelector('strong')?.textContent==='Referências da V2');assert.ok(folderCard);folderCard.click();await app.flush();$('#v2FolderNotes').value='Reunir as decisões';$('#v2FolderNotes').dispatchEvent(new w.Event('input'));$('#v2FolderAdd').click();await app.flush();const projectChoice=$$('#v2FolderChoices button').find(node=>node.textContent==='Projeto V2');assert.ok(projectChoice);projectChoice.click();await app.flush();assert.equal(JSON.parse(w.localStorage.getItem('mist-folders-v1'))[0].entries[0].id,projectData.id);assert.ok($('#v2FolderItems').textContent.includes('Projeto V2'));$('#v2FolderItems .v2-text-button').click();await app.flush();assert.equal(JSON.parse(w.localStorage.getItem('mist-folders-v1'))[0].entries.length,0);assert.equal(JSON.parse(w.localStorage.getItem('mist-folders-v1'))[0].notes,'Reunir as decisões');assert.equal($$('.v2-area-note').filter(node=>node.closest('.view[data-view="coding"],.view[data-view="gallery"],.view[data-view="creations"]')&&!node.closest('#folderDetail')).length,3);
 // Pointer dragging returns home and preserves a manual face.
 $('[data-nav="settings"]').click();$('[data-category-route="settings"][data-category="mist"]').click();await app.flush();$('[data-atelier-tab="faces"]').click();await app.flush();const fixed=$$('[data-atelier-face]').find(node=>node.dataset.atelierFace==='cat');assert.ok(fixed);fixed.click();
 const mascot=$('#settingsMistAvatar .chat-mascot');mascot.click();assert.equal(mascot.dataset.face,'cat');$('[data-atelier-hat="beanie"]').click();assert.equal(JSON.parse(w.localStorage.getItem('mist-wardrobe-v1')).hat,'beanie');assert.ok(mascot.querySelector('use[href="#mist-hat-beanie"]'));mascot.getBoundingClientRect=()=>({left:100,top:100,width:136,height:136,right:236,bottom:236});mascot.dispatchEvent(new w.MouseEvent('pointerdown',{clientX:120,clientY:120,button:0,bubbles:true}));mascot.dispatchEvent(new w.MouseEvent('pointermove',{clientX:220,clientY:220,button:0,bubbles:true}));assert.equal($$('.mist-float-shell').length,1);mascot.dispatchEvent(new w.MouseEvent('pointerup',{clientX:220,clientY:220,button:0,bubbles:true}));await app.flush();assert.equal($$('.mist-float-shell').length,0);assert.equal(mascot.classList.contains('mist-away'),false);
 // All dynamic IDs remain unique.
 const ids=$$('[id]').map(node=>node.id);assert.equal(new Set(ids).size,ids.length);assert.equal($$('[data-atelier-face]').length,6);assert.ok(!$('#folderDetail').textContent.includes('Esta pasta ainda está vazia.'));
 console.log('PASS desktop: migration, drafts/reload, search, reading position, stop/resume, no empty chats, three themes, memory/undo, archive, projects, folder references, accessories, drag return, unique IDs.');
 app.dom.window.close();
 const blocked=await create(1440,{},false,false,true);
 assert.equal(blocked.$('.v2-storage-banner').hidden,false);
 blocked.$('#message').value='Rascunho com armazenamento bloqueado';
 blocked.$('#message').dispatchEvent(new blocked.w.Event('input'));
 await blocked.tick(250);
 assert.ok(Object.values(blocked.w.MistCore.pendingWrites()).some(value=>value.includes('Rascunho com armazenamento bloqueado')));
 blocked.dom.window.close();
 const failed=await create(1440,{},true);assert.equal(failed.$('.v2-storage-banner').hidden,false);failed.$('#message').value='Texto que precisa de backup';failed.$('#message').dispatchEvent(new failed.w.Event('input'));await failed.tick(250);assert.ok(Object.keys(failed.w.MistCore.pendingWrites()).length);assert.equal(JSON.parse(failed.w.localStorage.getItem('mist-workspace-v3')).chats.length,3);failed.dom.window.close();console.log('PASS write failure: persistent warning and unsaved data retained for export.');
 // Response activity, cancellation and jump to the latest message.
 const notices=await create(),n=notices.$,nw=notices.w;
 const submitNotice=text=>{n('#message').value=text;n('#message').dispatchEvent(new nw.Event('input'));n('#composer').dispatchEvent(new nw.Event('submit',{bubbles:true,cancelable:true}))};
 assert.equal(n('.v2-jump-latest').textContent,'');assert.ok(n('.v2-jump-latest svg'));assert.equal(n('.v2-jump-latest').getAttribute('aria-label'),'Ir para a última mensagem');
 submitNotice('Uma ideia para terminar');
 const thinking=n('.v2-response-state');
 assert.equal(n('#messageList').nextElementSibling,thinking);
 assert.equal(thinking.hidden,false);
 assert.equal(n('.v2-response-label').textContent,'Pensando');
 assert.equal(thinking.querySelectorAll('.v2-activity-dot').length,3);
 await notices.tick(1200);assert.equal(thinking.hidden,true);assert.equal(n('.mist-completion-nudge'),null);
 const noticeScroll=n('#chatScroll');
 Object.defineProperty(noticeScroll,'scrollHeight',{value:2400,configurable:true});
 Object.defineProperty(noticeScroll,'clientHeight',{value:600,configurable:true});
 noticeScroll.scrollTop=200;noticeScroll.dispatchEvent(new nw.Event('scroll'));
 assert.equal(n('.v2-jump-latest').hidden,false);
 n('.v2-jump-latest').click();assert.equal(noticeScroll.scrollTop,2400);
 submitNotice('Interromper esta ideia');n('.v2-response-state button').click();
 await notices.tick(1200);assert.ok(thinking.classList.contains('is-paused'));
 n('.v2-response-state button').click();n('[data-chat-id="two"] .chat-item').click();
 await notices.tick(1200);assert.equal(thinking.hidden,true);
 n('[data-chat-id="one"] .chat-item').click();await notices.flush();
 const savedMessages=()=>JSON.parse(nw.localStorage.getItem('mist-workspace-v3')).chats.find(chat=>chat.id==='one').messages;
 const earlier=n('#messageList .message.assistant');
 assert.deepEqual([...earlier.querySelectorAll('.response-controls button')].map(button=>button.getAttribute('aria-label')),
  ['Copiar resposta','Gostei','Não gostei','Tentar novamente','Ler em voz alta','Responder','Guardar trecho']);
 const read=earlier.querySelector('.response-read');read.click();
 assert.equal(nw.speechSynthesis.current.text,savedMessages()[1].text);
 assert.equal(read.getAttribute('aria-pressed'),'true');read.click();assert.equal(nw.speechSynthesis.current,null);
 const original=savedMessages();
 earlier.querySelector('.response-retry').click();
 assert.equal(thinking.parentElement,earlier.querySelector('.assistant-content'));
 assert.equal(n('.v2-response-label').textContent,'Reconsiderando');
 n('.v2-response-state button').click();
 assert.ok(thinking.classList.contains('is-paused'));
 await notices.tick(1200);assert.deepEqual(savedMessages(),original);
 n('.v2-response-state button').click();await notices.tick(1200);
 const retried=savedMessages();
 assert.notEqual(retried[1].text,original[1].text);
 assert.deepEqual(retried.slice(2),original.slice(2));
 assert.ok(Number.isFinite(retried[1].metrics.totalMs));
 const metrics=[...n('#messageList .response-metrics').children].map(node=>node.textContent);
 assert.match(metrics[0],/^\d+\.\d{2} S$/);
 assert.deepEqual(metrics.slice(1),['— TPS','— S TTFT']);
 notices.dom.window.close();console.log('PASS response flow: inline activity, jump action, cancellation, retry and conversation isolation.');
 // Model picker keeps stable IDs, supports a real catalog, and handles async states.
 const picker=await create(1440,{'mist-projects-v1':JSON.stringify([{id:'composer-project',name:'Referências',icon:'pj-book',color:'mist'}])}),m=picker.$,mw=picker.w,modelEvents=[];mw.addEventListener('mist:model-change',event=>modelEvents.push(event.detail));
 const tray=m('.mist-composer-tray'),trayItems=m('#mistQuickTrayItems');
 assert.equal(tray.dataset.expanded,'false');assert.ok(trayItems.hasAttribute('inert'));
 assert.equal(trayItems.firstElementChild.firstElementChild,m('#quickActionsToggle'));
 assert.equal(m('#quickActionsToggle').nextElementSibling,m('#permissionsToggle'));
 assert.equal(m('#permissionsToggle').nextElementSibling,m('[data-tool="files"]'));
 assert.equal(trayItems.lastElementChild.lastElementChild,m('#composerProjectToggle'));
 assert.equal(m('#mistQuickTrayToggle'),null);
 assert.ok(m('#modelLabel').hidden);
 assert.equal(m('#composerProjectLabel').hidden,false);
 assert.deepEqual(picker.$$('.mist-tray-label').map(node=>node.textContent),['Mais ações','Permissões','Enviar arquivos','Meta','Planejar','Criar imagem','Pesquisa','Raciocínio','Capacidades','Modelos','Mover para projeto']);
 assert.ok(picker.$$('.mist-tray-label').every(node=>!node.parentElement.hasAttribute('data-tooltip')));
 m('#composer').dispatchEvent(new mw.MouseEvent('pointerenter'));
 assert.equal(tray.dataset.expanded,'true');
 m('#composer').dispatchEvent(new mw.MouseEvent('pointerleave'));await picker.tick(550);
 assert.equal(tray.dataset.expanded,'false');
 m('#message').focus();assert.equal(tray.dataset.expanded,'true');assert.equal(trayItems.hasAttribute('inert'),false);
 m('#newChat').focus();await picker.tick(550);assert.equal(tray.dataset.expanded,'false');
 m('#quickActionsToggle').click();assert.equal(m('#quickActionsMenu').hidden,false);assert.equal(tray.dataset.expanded,'true');
 assert.ok(picker.$$('#quickActionsMenu button').some(button=>button.textContent==='Busca rápida'));
 await picker.tick(550);assert.equal(tray.dataset.expanded,'true');
 m('#quickActionsMenu button').dispatchEvent(new mw.KeyboardEvent('keydown',{key:'Escape',bubbles:true,cancelable:true}));
 assert.equal(m('#quickActionsMenu').hidden,true);assert.equal(mw.document.activeElement,m('#quickActionsToggle'));
 const permissions=m('#permissionsMenu'),permissionsToggle=m('#permissionsToggle');
 permissionsToggle.click();assert.equal(permissions.hidden,false);
 assert.equal(new Set(picker.$$('#permissionsMenu .mist-permission-icon use').map(node=>node.getAttribute('href'))).size,3);
 assert.equal(mw.document.activeElement.value,'always');
 m('#permissionsMenu [value="sensitive"]').click();
 assert.equal(JSON.parse(mw.localStorage.getItem('mist-workspace-preferences-v3')).composerPermission,'sensitive');
 permissions.querySelector(':checked').dispatchEvent(new mw.KeyboardEvent('keydown',{key:'Escape',bubbles:true,cancelable:true}));
 assert.equal(permissions.hidden,true);assert.equal(mw.document.activeElement,permissionsToggle);
 m('#newChat').focus();await picker.tick(550);assert.equal(tray.dataset.expanded,'false');
 m('#modelToggle').click();await picker.flush();assert.equal(m('#modelMenu').hidden,false);assert.equal(mw.document.activeElement,m('.mist-model-search input'));assert.equal(m('#modelMenu').parentElement,m('#composer'));
 const toolbar=m('.mist-composer-tray');
 assert.ok(toolbar.contains(m('#modelToggle')));
 assert.equal(m('#toolsToggle'),null);assert.equal(m('#toolsMenu'),null);
 assert.deepEqual(picker.$$('.mist-tray-center [data-tool]').map(button=>button.dataset.tool),['image','research','reason']);
 m('#message').value='Rascunho preservado';
 const reason=m('[data-tool="reason"]');
 reason.click();assert.equal(m('#modelMenu').hidden,true);assert.equal(m('#message').value,'Rascunho preservado');
 const reasonRange=m('#reasonLevelMenu input');
 assert.equal(mw.document.activeElement,reasonRange);assert.equal(reason.getAttribute('aria-pressed'),'false');
 assert.deepEqual([reasonRange.min,reasonRange.max,reasonRange.step],['1','3','1']);
 reasonRange.value='3';assert.equal(reasonRange.getAttribute('aria-valuetext'),'Avançado');
 reasonRange.dispatchEvent(new mw.Event('change',{bubbles:true}));
 assert.equal(mw.document.activeElement,reasonRange);assert.equal(reason.getAttribute('aria-pressed'),'true');
 assert.equal(reason.getAttribute('aria-label'),'Raciocínio, nível Avançado');
 assert.equal(m('#reasonLevelMenu').hidden,false);
 reason.click();reason.click();assert.equal(reasonRange.value,'3');
 m('#reasonLevelMenu [data-disable-level]').click();assert.equal(reason.getAttribute('aria-pressed'),'false');
 const research=m('[data-tool="research"]');
 research.click();assert.equal(m('#researchLevelMenu').hidden,false);
 const researchRange=m('#researchLevelMenu input');researchRange.value='1';
 researchRange.dispatchEvent(new mw.KeyboardEvent('keydown',{key:'Enter',bubbles:true,cancelable:true}));
 assert.equal(research.getAttribute('aria-label'),'Pesquisa, nível Básico');
 assert.equal(m('#researchLevelMenu').hidden,false);
 const planning=m('#planningToggle');
 assert.equal(planning.parentElement,m('.mist-tray-center'));
 planning.click();assert.equal(planning.getAttribute('aria-pressed'),'true');
 assert.equal(research.getAttribute('aria-pressed'),'true');
 planning.click();assert.equal(planning.getAttribute('aria-pressed'),'false');
 let openedFilePicker=false;
 m('#filePicker').addEventListener('click',()=>{openedFilePicker=true},{once:true});
 m('[data-tool="files"]').click();assert.equal(openedFilePicker,true);
 m('#modelToggle').click();await picker.flush();
 const query=m('.mist-model-search input');query.dispatchEvent(new mw.KeyboardEvent('keydown',{key:'ArrowDown',bubbles:true,cancelable:true}));query.dispatchEvent(new mw.KeyboardEvent('keydown',{key:'Enter',bubbles:true,cancelable:true}));await picker.flush();assert.equal(mw.MistModels.getSelected().id,'fast');assert.equal(m('#modelLabel').textContent,'Rápido');assert.equal(mw.localStorage.getItem('mist-selected-model'),'Rápido');assert.equal(m('#modelMenu').hidden,true);
 const realModels=Array.from({length:12},(_,i)=>({id:'real-'+(i+1),name:'Modelo '+(i+1),description:'Referência rápida para tarefas',provider:'Oficina',available:i!==3,disabledReason:'Acesso indisponível',capabilities:['text']}));
 mw.MistModels.setCatalog(realModels);assert.equal(mw.MistModels.getSelected().id,'auto');m('#modelToggle').click();await picker.flush();assert.equal(picker.$$('.mist-model-choice').length,13);assert.equal(mw.MistModels.select('real-4'),false);assert.equal(m('[data-model-id="real-4"]').disabled,true);
 query.value='modelo 11';query.dispatchEvent(new mw.Event('input'));await picker.tick(100);assert.equal(picker.$$('.mist-model-choice').length,1);query.dispatchEvent(new mw.KeyboardEvent('keydown',{key:'Enter',bubbles:true,cancelable:true}));await picker.flush();assert.equal(mw.MistModels.getSelected().id,'real-11');assert.equal(mw.MistModels.getSelected().demo,false);assert.equal(modelEvents.at(-1).id,'real-11');assert.equal(m('#modelLabel').textContent,'Modelo 11');
 m('#capabilitiesToggle').click();assert.equal(m('#capabilitiesMenu').hidden,false);
 assert.equal(m('#capabilitiesMenu li').textContent,'Texto');
 assert.ok(m('#capabilitiesMenu li svg'));assert.equal(m('#modelMenu').hidden,true);
 m('#composerProjectToggle').click();assert.equal(m('#capabilitiesMenu').hidden,true);
 assert.equal(m('#composerProjectMenu').hidden,false);m('#composerProjectMenu button').click();await picker.flush();
 assert.equal(m('#composerProjectLabel').textContent,'Referências');
 assert.ok(!m('#composerProjectLabel').classList.contains('mist-tray-label'));
 assert.equal(m('#composerProjectToggle').dataset.tooltip,'Referências');
 assert.equal(JSON.parse(mw.localStorage.getItem('mist-workspace-v3')).chats.find(chat=>chat.id==='one').projectId,'composer-project');
 const projectThread='#projectsSidebarList [data-chat-id="one"]';
 const recentThread='#chatList [data-chat-id="one"]';
 const archivedThread='#archivedSidebarList [data-chat-id="one"]';
 const chooseThreadAction=(selector,label)=>{
  m(selector+' .chat-action').click();
  picker.$$('#conversationPopup button').find(node=>node.textContent===label).click();
 };
 assert.ok(m(projectThread));assert.equal(m(recentThread),null);
 chooseThreadAction(projectThread,'Arquivar conversa');
 assert.ok(m(archivedThread));assert.equal(m(projectThread),null);assert.equal(m(recentThread),null);
 chooseThreadAction(archivedThread,'Restaurar conversa');
 assert.ok(m(projectThread));assert.equal(m(archivedThread),null);assert.equal(m(recentThread),null);
 m('#composerProjectToggle').click();assert.equal(m('#composerProjectMenu h2').textContent,'Projeto atual');
 m('#composerProjectToggle').click();
 const selectedData=mw.localStorage.getItem('mist-model-selection-v2');const pickerReload=await create(1440,{'mist-model-selection-v2':selectedData});pickerReload.w.MistModels.setCatalog(realModels);assert.equal(pickerReload.w.MistModels.getSelected().id,'real-11');pickerReload.dom.window.close();
 mw.MistModels.setLoading(true);m('#modelToggle').click();await picker.flush();assert.equal(m('#mistModelOptions').getAttribute('aria-busy'),'true');assert.equal(picker.$$('.mist-model-skeleton').length,3);assert.equal(mw.MistModels.getSelected().id,'real-11');assert.equal(mw.MistModels.select('real-1'),false);
 mw.MistModels.setError('Não foi possível conectar <img src=x>');await picker.flush();assert.equal(m('.mist-model-retry').hidden,false);assert.equal(m('.mist-model-state img'),null);let retries=0;mw.addEventListener('mist:models-retry',()=>retries++);m('.mist-model-retry').click();assert.equal(retries,1);
 mw.MistModels.setCatalog(realModels);await picker.flush();const modelList=m('#mistModelOptions');Object.defineProperty(modelList,'scrollHeight',{value:800,configurable:true});Object.defineProperty(modelList,'clientHeight',{value:200,configurable:true});
 const wheel=new mw.WheelEvent('wheel',{deltaY:120,cancelable:true,bubbles:true});modelList.dispatchEvent(wheel);assert.equal(wheel.defaultPrevented,true);assert.equal(modelList.scrollTop,120);const zoom=new mw.WheelEvent('wheel',{deltaY:120,ctrlKey:true,cancelable:true,bubbles:true});modelList.dispatchEvent(zoom);assert.equal(zoom.defaultPrevented,false);
 query.value='zzzzzz';query.dispatchEvent(new mw.Event('input'));await picker.tick(100);assert.ok(m('.mist-model-state').textContent.includes('Nenhum modelo encontrado'));query.dispatchEvent(new mw.KeyboardEvent('keydown',{key:'Escape',bubbles:true,cancelable:true}));await picker.flush();assert.equal(m('#modelMenu').hidden,true);assert.equal(mw.document.activeElement,m('#modelToggle'));
 mw.MistModels.setCatalog([]);assert.equal(mw.MistModels.getSelected().id,'auto');assert.ok(m('.mist-model-state').textContent.includes('Nenhum modelo conectado'));const modelIds=picker.$$('[id]').map(node=>node.id);assert.equal(new Set(modelIds).size,modelIds.length);
 m('#newChat').click();await picker.flush();
 m('#message').value='Rascunho no projeto';m('#message').dispatchEvent(new mw.Event('input'));
 m('#composerProjectToggle').click();m('#composerProjectMenu button').click();await picker.flush();
 assert.equal(m('#message').value,'Rascunho no projeto');assert.equal(m('#composerProjectLabel').textContent,'Referências');
 assert.equal(JSON.parse(mw.localStorage.getItem('mist-atmosphere-v2-session')).drafts['new:composer-project'],'Rascunho no projeto');
 assert.equal(JSON.parse(mw.localStorage.getItem('mist-workspace-v3')).chats.length,2);
 planning.click();
 m('#composer').dispatchEvent(new mw.Event('submit',{bubbles:true,cancelable:true}));
 assert.equal(planning.getAttribute('aria-pressed'),'false');
 assert.match(m('.v2-response-label').textContent,/Montando um plano/);
 await picker.tick(1100);
 const planned=JSON.parse(mw.localStorage.getItem('mist-workspace-v3')).chats.find(chat=>chat.title==='Rascunho no projeto');
 assert.equal(planned.messages[0].planning,true);
 assert.match(planned.messages[1].text,/Rascunho de plano/);
 const goal=m('#goalToggle');
 assert.equal(goal.parentElement,m('.mist-tray-center'));
 goal.click();
 assert.equal(mw.document.activeElement,m('#message'));
 assert.equal(m('#goalMenu').hidden,true);
 assert.equal(m('#message').placeholder,'O que você quer alcançar?');
 m('#message').dispatchEvent(new mw.KeyboardEvent('keydown',{key:'Escape',bubbles:true,cancelable:true}));
 assert.equal(goal.getAttribute('aria-pressed'),'false');
 assert.equal(m('#message').placeholder,'Escreva o que está pensando...');
 goal.click();
 assert.equal(goal.getAttribute('aria-pressed'),'true');
 for(const [index,text] of ['Revisar o protótipo','Revisar a navegação'].entries()){
  m('#message').value=text;
  m('#composer').dispatchEvent(new mw.Event('submit',{bubbles:true,cancelable:true}));
  assert.match(m('.v2-response-state .v2-response-label').textContent,/Revisando a meta/);
  await picker.tick(1100);
  const progress=JSON.parse(mw.localStorage.getItem('mist-workspace-v3')).chats.find(chat=>chat.id===planned.id);
  assert.equal(progress.goal.steps,index+1);
  assert.equal(progress.goal.status,'active');
  assert.equal(progress.goal.objective,'Revisar o protótipo');
  assert.match(progress.messages.at(-1).text,new RegExp('Meta · etapa '+(index+1)));
 }
 goal.click();
 m('#completeGoal').click();
 assert.equal(goal.getAttribute('aria-pressed'),'false');
 assert.match(m('#goalProgressStatus').textContent,/Meta concluída/);
 const origin=m('#messageList .assistant-prose').textContent;
 m('#message').value='Pergunta sobre essa resposta';
 m('#messageList .response-reply').click();
 assert.equal(m('#composerReply').hidden,false);
 assert.equal(m('#message').value,'Pergunta sobre essa resposta');
 assert.equal(mw.document.activeElement,m('#message'));
 m('#removeComposerReply').click();
 assert.equal(m('#composerReply').hidden,true);
 m('#messageList .response-reply').click();
 m('#composer').dispatchEvent(new mw.Event('submit',{bubbles:true,cancelable:true}));
 assert.equal(m('#composerReply').hidden,true);
 const quoted=JSON.parse(mw.localStorage.getItem('mist-workspace-v3')).chats.find(chat=>chat.id===planned.id).messages.at(-1);
 assert.ok(origin.startsWith(quoted.replyQuote.slice(0,18)));
 assert.equal(m('#messageList .message.user:last-child blockquote').textContent,quoted.replyQuote);
 await picker.tick(1100);
 assert.match(m('#messageList .message.assistant:last-child .assistant-prose').textContent,/^Sobre o trecho/);
 picker.dom.window.close();console.log('PASS model picker: keyboard, search, stable selection/reload, catalog, unavailable models, loading/error/retry, scrolling, empty state and unique IDs.');
 // Discrete mouse wheel motion is eased, while pointer input can interrupt it.
 const smoothPicker=await create(1440,{'mist-workspace-preferences-v3':JSON.stringify({theme:'dark',blur:22,motion:true})}),sp=smoothPicker.$,sw=smoothPicker.w;
 sw.MistModels.setCatalog(Array.from({length:15},(_,i)=>({id:'smooth-'+i,name:'Modelo '+i,description:'Pronto para conectar'})));sp('#modelToggle').click();await smoothPicker.flush();const smoothList=sp('#mistModelOptions');Object.defineProperty(smoothList,'scrollHeight',{value:1000,configurable:true});Object.defineProperty(smoothList,'clientHeight',{value:200,configurable:true});
 smoothList.dispatchEvent(new sw.WheelEvent('wheel',{deltaY:160,cancelable:true,bubbles:true}));await smoothPicker.flush();assert.ok(smoothList.scrollTop>0&&smoothList.scrollTop<160);smoothList.dispatchEvent(new sw.Event('pointerdown'));const pausedScroll=smoothList.scrollTop;await smoothPicker.flush();assert.equal(smoothList.scrollTop,pausedScroll);
 smoothList.dispatchEvent(new sw.WheelEvent('wheel',{deltaY:120,cancelable:true,bubbles:true}));for(let i=0;i<9;i++)await smoothPicker.flush();assert.ok(Math.abs(smoothList.scrollTop-(pausedScroll+120))<1.5);smoothPicker.dom.window.close();console.log('PASS model scrolling: eased wheel progression and pointer cancellation.');
 // Inspiration categories provide editable starting points without sending or replacing drafts.
 const inspiration=await create(),ip=inspiration.$,iw=inspiration.w;
 assert.equal(inspiration.$$('.mist-inspiration-category').length,5);assert.equal(ip('.mist-inspiration-panel').hidden,true);const beforeIdeas=iw.localStorage.getItem('mist-workspace-v3');
 ip('[data-inspiration="write"]').click();await inspiration.flush();assert.equal(ip('.mist-inspiration-panel').hidden,false);assert.equal(inspiration.$$('.mist-inspiration-idea').length,4);assert.equal(ip('[data-inspiration="write"]').getAttribute('aria-expanded'),'true');
 ip('.mist-inspiration-idea').click();await inspiration.flush();const firstIdea=ip('#message').value;assert.ok(firstIdea.length>30);assert.equal(iw.localStorage.getItem('mist-workspace-v3'),beforeIdeas);assert.equal(ip('.mist-inspiration-panel').hidden,true);assert.equal(iw.document.activeElement,ip('#message'));assert.equal(JSON.parse(iw.localStorage.getItem('mist-atmosphere-v2-session')).drafts['chat:one'],firstIdea);
 ip('[data-inspiration="organize"]').click();await inspiration.flush();const firstTitles=inspiration.$$('.mist-inspiration-label').map(node=>node.textContent);ip('.mist-inspiration-refresh').click();await inspiration.flush();assert.notDeepEqual(inspiration.$$('.mist-inspiration-label').map(node=>node.textContent).sort(),firstTitles.sort());
 const ideaButtons=inspiration.$$('.mist-inspiration-idea');ideaButtons[0].focus();ideaButtons[0].dispatchEvent(new iw.KeyboardEvent('keydown',{key:'ArrowDown',bubbles:true,cancelable:true}));assert.equal(iw.document.activeElement,ideaButtons[1]);ideaButtons[1].dispatchEvent(new iw.KeyboardEvent('keydown',{key:'Escape',bubbles:true,cancelable:true}));assert.equal(ip('.mist-inspiration-panel').hidden,true);assert.equal(iw.document.activeElement,ip('[data-inspiration="organize"]'));
 ip('[data-inspiration="organize"]').click();ip('.mist-inspiration-idea').click();await inspiration.flush();assert.ok(ip('#message').value.startsWith(firstIdea+'\n\n'));assert.equal(iw.localStorage.getItem('mist-workspace-v3'),beforeIdeas);
 ip('#message').value='x'.repeat(2990);ip('#message').dispatchEvent(new iw.Event('input'));ip('[data-inspiration="code"]').click();ip('.mist-inspiration-idea').click();await inspiration.flush();assert.equal(ip('#message').value.length,2990);assert.equal(ip('.mist-inspiration-panel').hidden,false);assert.ok(ip('#toast').textContent.includes('espaço'));
 ip('#newChat').click();await inspiration.flush();assert.equal(ip('.mist-inspiration-panel').hidden,true);ip('[data-inspiration="spark"]').click();await inspiration.flush();assert.equal(inspiration.$$('.mist-inspiration-idea').length,4);ip('[data-nav="settings"]').click();await inspiration.flush();assert.equal(ip('.mist-inspiration-panel').hidden,true);
 inspiration.dom.window.close();console.log('PASS inspirations: categories, editable prompts, draft preservation, no automatic send, refresh, keyboard, length limit and navigation.');
 const smallIdeas=await create(360);smallIdeas.$('[data-inspiration="explore"]').click();await smallIdeas.flush();assert.equal(smallIdeas.$('.mist-inspiration-panel').dataset.compact,'true');smallIdeas.dom.window.close();
 // Pending history requests: custom theme/project colors, archive actions and brainstorm.
 const fixes=await create(1440,{},false,true),f=fixes.$,fw=fixes.w;
 f('[data-nav="settings"]').click();f('#starryBtn').click();await fixes.flush();f('#themeCustomColor').closest('.mist-custom-color').click();assert.equal(f('#mistColorPicker').hidden,false);assert.equal(f('#mistColorPicker').dataset.testTopLayer,'open');assert.equal(f('#mistColorPicker').parentElement,fw.document.body);f('.mist-color-hex').value='b156d8';f('.mist-color-hex').dispatchEvent(new fw.Event('input'));assert.equal(f('#themeCustomColor').value,'#b156d8');f('.mist-color-hex').value='oops';f('.mist-color-hex').dispatchEvent(new fw.Event('input'));assert.equal(f('#themeCustomColor').value,'#b156d8');assert.equal(f('.mist-color-hex').getAttribute('aria-invalid'),'true');f('.mist-color-plane').dispatchEvent(new fw.KeyboardEvent('keydown',{key:'Escape',bubbles:true,cancelable:true}));assert.equal(f('#mistColorPicker').hidden,true);assert.equal(fw.document.activeElement,f('#themeCustomColor').closest('.mist-custom-color'));assert.equal(fw.document.body.style.getPropertyValue('--primary'),'#b156d8');assert.equal(JSON.parse(fw.localStorage.getItem('mist-theme-details-v1')).starry.customColor,'#b156d8');f('#darkBtn').click();await fixes.flush();assert.notEqual(fw.document.body.style.getPropertyValue('--primary'),'#b156d8');f('#starryBtn').click();await fixes.flush();assert.equal(fw.document.body.style.getPropertyValue('--primary'),'#b156d8');
 f('[data-nav="projects"]').click();f('#createProject').click();f('#projectCustomName').value='Cor livre';f('#projectCustomName').dispatchEvent(new fw.Event('input'));f('#projectCustomColor').closest('.mist-custom-color').dispatchEvent(new fw.KeyboardEvent('keydown',{key:'Enter',bubbles:true,cancelable:true}));assert.equal(f('#mistColorPicker').parentElement,f('#projectCustomizeDialog'));assert.equal(f('#mistColorPicker').getAttribute('popover'),'manual');assert.equal(f('#mistColorPicker').dataset.testTopLayer,'open');assert.equal(f('#mistColorPicker').style.position,'fixed');const colorPlane=f('.mist-color-plane');colorPlane.getBoundingClientRect=()=>({left:0,top:0,width:200,height:150});f('.mist-color-hue').value='120';f('.mist-color-hue').dispatchEvent(new fw.Event('input'));colorPlane.dispatchEvent(new fw.MouseEvent('pointerdown',{button:0,clientX:200,clientY:0,bubbles:true}));colorPlane.dispatchEvent(new fw.MouseEvent('pointerup',{button:0,bubbles:true}));assert.equal(f('#projectCustomColor').value,'#00ff00');f('[data-color-channel="0"]').value='255';f('[data-color-channel="0"]').dispatchEvent(new fw.Event('input'));assert.equal(f('#projectCustomColor').value,'#ffff00');f('.mist-color-hex').value='#38a4d1';f('.mist-color-hex').dispatchEvent(new fw.Event('input'));f('.mist-color-close').click();assert.equal(f('#mistColorPicker').hidden,true);f('#projectCustomizeForm').dispatchEvent(new fw.Event('submit',{cancelable:true}));await fixes.flush();assert.equal(JSON.parse(fw.localStorage.getItem('mist-projects-v1'))[0].color,'#38a4d1');assert.equal(f('#projectDetailIcon').style.getPropertyValue('--project-color'),'#38a4d1');
 f('[data-nav="chat"]').click();await fixes.flush();const recentOrder=fixes.$$('#chatList .chat-row').map(row=>row.dataset.chatId);fw.document.body.dataset.motion='on';f('#sortOldestConversations').click();assert.equal(f('#chatList').getAttribute('aria-busy'),'true');assert.equal(fixes.$$('#chatList .chat-row-arriving').length,recentOrder.length);assert.deepEqual(fixes.$$('#chatList .chat-row').map(row=>row.dataset.chatId),recentOrder.toReversed());await fixes.flush();assert.equal(f('#chatList').getAttribute('aria-busy'),'false');assert.equal(fixes.$$('.archive-action').length,0);assert.ok(fixes.$$('#chatList .chat-row-actions').every(node=>node.children.length===1));f('#conversationSort').click();assert.equal(f('#conversationCollapse').inert,true);assert.equal(f('#conversationCollapse').getAttribute('aria-hidden'),'true');f('#conversationSort').click();assert.equal(f('#conversationCollapse').inert,false);fw.document.body.dataset.motion='off';assert.equal(f('#sortOldestConversations').getAttribute('aria-pressed'),'true');assert.equal(fw.localStorage.getItem('mist-conversation-order-v2'),'oldest');f('#chatList .chat-row .chat-action[aria-label^="Opções"]').click();assert.ok(fixes.$$('#conversationPopup button').every(node=>node.querySelector('svg')));
 f('#newChat').click();await fixes.flush();assert.equal(fixes.$$('.mist-brainstorm-row').length,3);assert.deepEqual(fixes.$$('.mist-brainstorm-row').map(node=>node.dataset.direction),['right','left','right']);assert.equal(fixes.$$('.mist-brainstorm-card[tabindex="0"]').length,3);const rail=f('.mist-brainstorm-group');const railCards=Array.from(rail.querySelectorAll('button'));railCards[0].focus();railCards[0].dispatchEvent(new fw.KeyboardEvent('keydown',{key:'ArrowRight',bubbles:true,cancelable:true}));assert.equal(fw.document.activeElement,railCards[1]);f('.mist-brainstorm-pause').click();assert.equal(f('.mist-brainstorm').dataset.paused,'true');const countBefore=JSON.parse(fw.localStorage.getItem('mist-workspace-v3')).chats.length;f('.mist-brainstorm-pause').click();assert.equal(f('.mist-brainstorm').dataset.paused,'false');f('.mist-brainstorm-card').click();await fixes.flush();const lanes=fixes.$$('.mist-brainstorm-row');assert.deepEqual(lanes.map(row=>row.dataset.paused),['true','false','false']);assert.equal(lanes[0].querySelector('.mist-lane-resume').hidden,false);lanes[1].querySelector('.mist-brainstorm-card').click();assert.deepEqual(lanes.map(row=>row.dataset.paused),['false','true','false']);assert.equal(lanes[0].querySelector('.mist-lane-resume').hidden,true);assert.equal(lanes[1].querySelectorAll('.is-picked').length,2);lanes[1].querySelector('.mist-lane-resume').click();assert.ok(lanes.every(row=>row.dataset.paused==='false'));assert.equal(lanes[1].querySelector('.mist-lane-resume').hidden,true);f('.mist-inspiration-category').click();assert.ok(f('.mist-idea-cta'));assert.ok(f('.mist-inspiration-glide'));assert.ok(f('#message').value.length>20);assert.equal(JSON.parse(fw.localStorage.getItem('mist-workspace-v3')).chats.length,countBefore);assert.ok(f('.mist-window-gradient'));fixes.dom.window.close();console.log('PASS accumulated fixes: archive-only actions, sorting icons, custom colors per theme/project and three independent brainstorm lanes and reimagined inspirations.');
 // Project trees keep disclosure visible for populated and empty projects.
 const treeChats=Array.from({length:7},(_,i)=>({id:'thread-'+i,title:'Conversa '+i,projectId:'tree',createdAt:1794090000000-i,messages:[{role:'user',text:i===6?'Referência única do último chat':'Ideia '+i,sentAt:1794090000000-i}]}));
 const treeProjects=[{id:'tree',name:'Awa',color:'coral',icon:'pj-leaf',badge:'linear'},{id:'empty-tree',name:'Novo projeto',color:'blue',icon:'projects',badge:'linear'}];
 const treeData={'mist-workspace-v3':JSON.stringify({chats:treeChats,selected:'thread-0'}),'mist-projects-v1':JSON.stringify(treeProjects),'mist-sidebar-project-collapse-v1':JSON.stringify({tree:true})};
 const treeApp=await create(1440,treeData),t=treeApp.$,tw=treeApp.w;
 let tree=t('.project-tree[data-project-id="tree"]'),disclosure=tree.querySelector('.project-disclosure');
 assert.equal(disclosure.hidden,false);assert.equal(disclosure.getAttribute('aria-expanded'),'false');assert.equal(tree.querySelector('.project-children-collapse').inert,true);assert.equal(tree.querySelectorAll('.project-thread').length,5);
 assert.equal(t('.project-tree[data-project-id="empty-tree"] .project-disclosure').hidden,false);
 disclosure.click();assert.equal(disclosure.getAttribute('aria-expanded'),'true');assert.equal(tree.querySelector('.project-children-collapse').inert,false);
 tree.querySelector('.sidebar-project-show-more').click();await treeApp.flush();tree=t('.project-tree[data-project-id="tree"]');assert.equal(tree.querySelectorAll('.project-thread').length,7);
 const active=tree.querySelector('[data-chat-id="thread-0"] .project-conversation');assert.equal(active.getAttribute('aria-current'),'page');active.focus();active.dispatchEvent(new tw.KeyboardEvent('keydown',{key:'ArrowLeft',bubbles:true}));
 disclosure=tree.querySelector('.project-disclosure');assert.equal(disclosure.getAttribute('aria-expanded'),'false');assert.equal(tw.document.activeElement,disclosure);assert.equal(JSON.parse(tw.localStorage.getItem('mist-sidebar-project-collapse-v1')).tree,true);
 const treeReload=await create(1440,{...treeData,'mist-sidebar-project-collapse-v1':tw.localStorage.getItem('mist-sidebar-project-collapse-v1')});assert.equal(treeReload.$('.project-tree[data-project-id="tree"] .project-disclosure').getAttribute('aria-expanded'),'false');treeReload.dom.window.close();
 disclosure.dispatchEvent(new tw.KeyboardEvent('keydown',{key:'ArrowRight',bubbles:true}));assert.equal(disclosure.getAttribute('aria-expanded'),'true');disclosure.click();
 t('#sidebarSearch').value='referencia unica';t('#sidebarSearch').dispatchEvent(new tw.Event('input'));await treeApp.flush();tree=t('.project-tree[data-project-id="tree"]');assert.equal(tree.querySelector('.project-disclosure').getAttribute('aria-expanded'),'true');assert.equal(tree.querySelector('[data-chat-id="thread-6"]').hidden,false);
 t('#sidebarSearchClear').click();await treeApp.flush();assert.equal(t('.project-tree[data-project-id="tree"] .project-disclosure').getAttribute('aria-expanded'),'false');
 assert.equal(t('.project-tree[data-project-id="empty-tree"] .project-thread-empty'),null);await treeApp.flush();assert.equal(JSON.parse(tw.localStorage.getItem('mist-workspace-v3')).chats.length,7);
 t('.project-tree[data-project-id="empty-tree"] .project-settings').click();assert.equal(t('#projectCustomizeDialog').open,true);
 const iconChoices=treeApp.$$('#projectCustomIconChoices button');assert.equal(iconChoices.length,84);for(const icon of iconChoices){for(const style of ['linear','solid','duotone'])assert.ok(tw.document.getElementById('i-projectglyph-'+icon.dataset.iconChoice+'-'+style))}
 assert.equal(t('#projectIconSearch'),null);
 const newIconIds=iconChoices.slice(36).map(node=>node.dataset.iconChoice);assert.equal(newIconIds.length,48);for(const id of newIconIds){assert.ok(tw.document.getElementById('i-projectglyph-'+id+'-solid').querySelector('g[fill="currentColor"]'));assert.ok(tw.document.getElementById('i-projectglyph-'+id+'-duotone').querySelector('use[href="#i-projectglyph-'+id+'-solid"]'))}
 const colorTrigger=t('#projectCustomColor').closest('.mist-custom-color');colorTrigger.getBoundingClientRect=()=>({left:640,right:670,top:100,bottom:130});t('#projectCustomizeDialog').getBoundingClientRect=()=>({left:300,top:50});colorTrigger.click();assert.equal(t('#mistColorPicker').hidden,false);assert.equal(t('#mistColorPicker').style.position,'absolute');assert.equal(t('#mistColorPicker').style.left,'86px');t('.mist-color-close').click();assert.equal(t('#mistColorPicker').hidden,true);
t('[data-icon-choice="pj-tree"]').click();assert.equal(t('[data-icon-choice="pj-tree"]').getAttribute('aria-pressed'),'true');assert.equal(t('#projectCustomPreviewIcon svg').dataset.projectIcon,'pj-tree');assert.equal(iconChoices.filter(node=>!node.hidden).length,84);


 t('dialog[open]').close();t('.project-tree[data-project-id="empty-tree"] .sidebar-project').click();await treeApp.flush();assert.equal(t('#message').value,'');assert.equal(JSON.parse(tw.localStorage.getItem('mist-workspace-v3')).chats.length,7);assert.equal(t('.view[data-view="chat"]').classList.contains('active'),true);assert.equal(t('#chatProjectContext'),null);assert.equal(t('.mist-chat-header').hidden,true);assert.equal(t('#composerProjectLabel').textContent,'Novo projeto');
 treeApp.dom.window.close();console.log('PASS project tree: permanent disclosure, empty state, keyboard, persisted collapse, expanded list, search and no empty history.');
 for(const width of [360,768,1920]){const a=await create(width);assert.equal(a.w.document.documentElement.dataset.mistReady,'v2');a.$('#newChat').click();await a.flush();assert.equal(a.$('#message').value,'');a.$('[data-nav="settings"]').click();await a.flush();assert.ok(a.$('#v2AmbientLight'));a.dom.window.close();console.log('PASS DOM viewport',width,'(no layout rendering)')}
})().catch(error=>{console.error(error.stack);process.exitCode=1});
