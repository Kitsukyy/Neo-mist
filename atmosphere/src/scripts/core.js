/* Mist Atmosphere V2 — pure data helpers, shared by the app and Node tests. */
(function(root,factory){
 const api=factory();
 if(typeof module==='object'&&module.exports)module.exports=api;else root.MistCore=api;
})(globalThis,function(){
 'use strict';
 const unsaved=new Map();
 const normalize=value=>String(value??'').normalize('NFD').replace(/[\u0300-\u036f]/g,'').toLocaleLowerCase('pt-BR');
 const hasContent=chat=>Array.isArray(chat?.messages)&&chat.messages.some(message=>typeof message?.text==='string'&&message.text.trim());
 const searchText=chat=>normalize([chat?.title,...(chat?.messages||[]).map(message=>message?.text||'')].join(' '));
 function compileMemorySearch(query,matchCase=false){
  const tokens=query.match(/"(?:\\.|[^"\\])*"|[A-Za-z]+:|[()-]|[^\s"()\-][^\s"()]*/g)||[];
  const fields={pasta:'folder',tipo:'type',conteudo:'content'};
  const fold=matchCase?value=>String(value??''):normalize;
  const terms=[];
  let cursor=0;
  const invalid=()=>{throw new Error('Revise as aspas, os parênteses ou os termos da busca.')};
  function expression(field,depth){
   if(depth>20)invalid();
   const options=[];
   do{
    if(options.length)cursor++;
    const group=[];
    while(cursor<tokens.length&&tokens[cursor]!==')'&&tokens[cursor]!=='OR'){
     const exclude=tokens[cursor]==='-';
     if(exclude)cursor++;
     let scope=field;
     if(Object.hasOwn(fields,tokens[cursor]?.slice(0,-1))&&tokens[cursor].endsWith(':')){
      scope=fields[tokens[cursor].slice(0,-1)];cursor++;
     }
     const token=tokens[cursor++];
     if(!token||token===')'||token==='OR'||token==='-')invalid();
     let test;
     if(token==='('){
      test=expression(scope,depth+1);
      if(tokens[cursor++]!==')')invalid();
     }else{
      const phrase=token.startsWith('"');
      const value=fold(phrase?token.slice(1,-1).replace(/\\(["\\])/g,'$1'):token);
      if(!value)invalid();
      if(!exclude&&(!scope||scope==='content'))terms.push(value);
      test=item=>{
       const text=fold(scope?item[scope]:[item.content,item.folder,item.type].join(' '));
       return phrase&&scope==='folder'?('/ '+text+' /').includes('/ '+value+' /'):text.includes(value);
      };
     }
     group.push(exclude?item=>!test(item):test);
    }
    if(!group.length)invalid();
    options.push(group);
   }while(tokens[cursor]==='OR');
   return item=>options.some(group=>group.every(test=>test(item)));
  }
  try{
   const tokenized=query.replace(/"(?:\\.|[^"\\])*"/g,'');
   if(tokenized.includes('"'))invalid();
   const matches=expression('',0);
   if(cursor!==tokens.length)invalid();
   return {matches,terms,fold};
  }catch(error){return {error:error.message}}
 }
 function normalizeChats(value){
  if(!Array.isArray(value))return [];
  const ids=new Set();
  return value.flatMap((chat,index)=>{
   if(!chat||typeof chat!=='object')return [];
   let id=typeof chat.id==='string'&&chat.id?chat.id:'recovered-'+index;
   while(ids.has(id))id+='-recovered-'+index;
   ids.add(id);
   const messages=Array.isArray(chat.messages)?chat.messages.filter(message=>message&&['user','assistant'].includes(message.role)&&typeof message.text==='string').map(message=>({...message})):[];
   const result={...chat,id,title:typeof chat.title==='string'&&chat.title.trim()?chat.title:'Nova conversa',messages};
   if(!result.createdAt){const first=messages.find(message=>Number.isFinite(message.sentAt));if(first)result.createdAt=first.sentAt}
   return [result];
  });
 }
 const validHex=value=>typeof value==='string'&&/^#[0-9a-f]{6}$/i.test(value);
 function contrastInk(hex){if(!validHex(hex))return '#152127';const rgb=[1,3,5].map(i=>parseInt(hex.slice(i,i+2),16));return (rgb[0]*299+rgb[1]*587+rgb[2]*114)/1000>150?'#152127':'#f7f9fa'}
 function normalizeModels(value){
  const seen=new Set(['auto']);
  return (Array.isArray(value)?value:[]).flatMap(item=>{
   if(!item||typeof item.id!=='string'||!item.id.trim()||typeof item.name!=='string'||!item.name.trim()||seen.has(item.id.trim()))return [];
   const id=item.id.trim();seen.add(id);
   return [{id,name:item.name.trim().slice(0,100),description:typeof item.description==='string'?item.description.slice(0,300):'',provider:typeof item.provider==='string'?item.provider.slice(0,80):'',available:item.available!==false,disabledReason:typeof item.disabledReason==='string'?item.disabledReason.slice(0,200):'',capabilities:Array.isArray(item.capabilities)?item.capabilities.filter(value=>typeof value==='string').slice(0,12):[],demo:item.demo===true}];
  });
 }
 function draftKey(chat){return hasContent(chat)?'chat:'+chat.id:'new:'+(chat?.projectId||'general')}
 function readJSON(storage,key,fallback){
  try{const raw=storage.getItem(key);return raw===null?fallback:JSON.parse(raw)}catch{return fallback}
 }
 function snapshot(storage){
  const marker='mist-atmosphere-v2-meta',backup='mist-atmosphere-v2-snapshot';
  try{
   if(storage.getItem(marker))return {ok:true,existing:true};
   const records={};
   for(let i=0;i<storage.length;i++){const key=storage.key(i);if(key?.startsWith('mist-')&&key!==marker&&key!==backup)records[key]=storage.getItem(key)}
   if(!storage.getItem(backup))storage.setItem(backup,JSON.stringify({version:1,createdAt:Date.now(),records}));
   storage.setItem(marker,JSON.stringify({version:2,migratedAt:Date.now()}));return {ok:true,existing:false};
  }catch(error){return {ok:false,error:String(error?.message||error)}}
 }
 function storageAdapter(storage){
  // Some browsers throw even when accessing the localStorage property.
  if(storage===undefined){
   try{storage=globalThis.localStorage}catch{storage=null}
  }
  function report(key,ok){
   if(typeof globalThis.dispatchEvent==='function'&&typeof globalThis.CustomEvent==='function'){
    globalThis.dispatchEvent(new CustomEvent('mist:storage',{detail:{ok,key}}));
   }
  }
  return {
   get length(){return storage?.length??0},
   key:index=>storage?.key(index)??null,
   getItem:key=>storage?.getItem(key)??null,
   removeItem(key){
    storage?.removeItem(key);
    unsaved.delete(key);
   },
   setItem(key,value){
    try{
     if(!storage)throw new Error('Armazenamento indisponível.');
     storage.setItem(key,value);
    }catch(error){
     unsaved.set(key,String(value));
     report(key,false);
     throw error;
    }
    unsaved.delete(key);
    report(key,true);
   }
  };
 }
 function writeJSON(storage,key,value){try{storage.setItem(key,JSON.stringify(value));return true}catch{return false}}
 function exportMarkdown(chat){
  const date=Number.isFinite(chat.createdAt)?new Date(chat.createdAt).toLocaleString('pt-BR'):'Não registrada';
  return '# '+String(chat.title||'Conversa')+'\n\nCriada em: '+date+'\n\n'+(chat.messages||[]).map(message=>{
   const quote=typeof message.replyQuote==='string'&&message.replyQuote.trim()?message.replyQuote.split(/\r?\n/).map(line=>'> '+line).join('\n')+'\n\n':'';
   return '## '+(message.role==='user'?'Você':'Mist')+'\n\n'+quote+message.text;
  }).join('\n\n')+'\n';
 }
 function pendingController(schedule=setTimeout,cancel=clearTimeout){
  const jobs=new Map();
  return {
   has:id=>jobs.has(id),
   start(id,callback,delay=850){
    if(jobs.has(id))return false;
    const token={};jobs.set(id,token);
    token.timer=schedule(()=>{if(jobs.get(id)!==token)return;jobs.delete(id);callback()},delay);return true;
   },
   stop(id){const job=jobs.get(id);if(!job)return false;jobs.delete(id);cancel(job.timer);return true},
   stopAll(){for(const id of jobs.keys())this.stop(id)}
  };
 }
 return {normalize,hasContent,searchText,compileMemorySearch,normalizeChats,validHex,contrastInk,normalizeModels,draftKey,readJSON,writeJSON,storageAdapter,pendingWrites:()=>Object.fromEntries(unsaved),snapshot,exportMarkdown,pendingController};
});
