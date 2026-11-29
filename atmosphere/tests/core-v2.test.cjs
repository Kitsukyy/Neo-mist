const {test}=require('node:test'),assert=require('node:assert/strict');
const C=require('../src/scripts/core.js');
function memory(initial={},fail=false){const map=new Map(Object.entries(initial));return {get length(){return map.size},key:i=>[...map.keys()][i],getItem:k=>map.get(k)??null,setItem(k,v){if(fail)throw new Error('QuotaExceededError');map.set(k,String(v))},removeItem:k=>map.delete(k)}}
test('normalization preserves content, metadata and duplicate conversations with repaired IDs',()=>{
 const input=[{id:'same',title:'Primeira',projectId:'p',pinned:true,messages:[{role:'user',text:'Olá',sentAt:123}]},{id:'same',title:'Segunda',messages:[{role:'assistant',text:'Outra resposta'}]},null,{id:'empty',messages:[{role:'user',text:'  '}]}];
 const original=JSON.stringify(input),normalized=C.normalizeChats(input);
 assert.equal(normalized.length,3);assert.equal(new Set(normalized.map(c=>c.id)).size,3);assert.equal(normalized[1].messages[0].text,'Outra resposta');assert.equal(normalized[0].createdAt,123);assert.equal(normalized[0].projectId,'p');assert.equal(normalized[0].pinned,true);assert.equal(JSON.stringify(input),original);assert.equal(normalized.filter(C.hasContent).length,2);
});
test('search covers accents, title and message text',()=>{
 const text=C.searchText({title:'Próxima reunião',messages:[{text:'Revisar arquitetura e ação'}]});assert.ok(text.includes('proxima reuniao'));assert.ok(text.includes(C.normalize('AÇÃO')));assert.ok(text.includes('arquitetura'));
});
test('memory search handles grouped terms, phrases, exclusions and folder paths',()=>{
 const item={content:'Plano de revisão da Mist',folder:'Projetos / Pesquisa / Rascunhos',type:'Hipótese'};
 const queries=[
  ['plano (mist OR neve) -luz',true],
  ['conteudo:"de revisao" tipo:hipotese',true],
  ['pasta:"Projetos / Pesquisa"',true],
  ['pasta:"Projetos / Pesq"',false],
  ['conteudo:(pesquisa OR neve)',false],
  ['plano -(revisao mist)',false]
 ];
 for(const [query,expected] of queries)assert.equal(C.compileMemorySearch(query).matches(item),expected,query);
 assert.equal(C.compileMemorySearch('mist',true).matches(item),false);
 for(const query of ['"frase','(mist OR)','pasta:','mist OR','mist)'])assert.ok(C.compileMemorySearch(query).error,query);
});
test('draft context is stable for new conversations but unique for real chats',()=>{
 assert.equal(C.draftKey({id:'draft1',messages:[]}),C.draftKey({id:'draft2',messages:[]}));assert.notEqual(C.draftKey({projectId:'p',messages:[]}),C.draftKey({messages:[]}));assert.equal(C.draftKey({id:'one',messages:[{text:'a'}]}),'chat:one');
});
test('snapshot is created before migration, preserved across reload and retains malformed raw data',()=>{
 const store=memory({'mist-workspace-v3':'{"malformed":','mist-theme-details-v1':'{"dark":{"accent":"sage"}}','unrelated':'private'});
 assert.equal(C.snapshot(store).ok,true);const original=store.getItem('mist-atmosphere-v2-snapshot');const records=JSON.parse(original).records;assert.equal(records['mist-workspace-v3'],'{"malformed":');assert.equal(records.unrelated,undefined);store.setItem('mist-workspace-v3','{"chats":[]}');assert.equal(C.snapshot(store).existing,true);assert.equal(store.getItem('mist-atmosphere-v2-snapshot'),original);
});
test('failed writes do not mark migration as complete or throw away the original',()=>{
 const store=memory({'mist-workspace-v3':'original'},true);assert.equal(C.snapshot(store).ok,false);assert.equal(store.getItem('mist-atmosphere-v2-meta'),null);assert.equal(C.writeJSON(store,'mist-workspace-v3',{chats:[]}),false);assert.equal(store.getItem('mist-workspace-v3'),'original');assert.equal(C.readJSON(store,'mist-workspace-v3','fallback'),'fallback');
});
test('cancelled jobs cannot deliver a late response, even after resuming the same chat',()=>{
 const callbacks=[],cancelled=[];const jobs=C.pendingController(fn=>{callbacks.push(fn);return callbacks.length},id=>cancelled.push(id));let count=0;
 assert.equal(jobs.start('a',()=>count++),true);assert.equal(jobs.start('a',()=>count++),false);assert.equal(jobs.start('b',()=>count+=10),true);jobs.stop('a');assert.deepEqual(cancelled,[1]);jobs.start('a',()=>count+=100);callbacks[0]();assert.equal(count,0);callbacks[2]();assert.equal(count,100);assert.equal(jobs.has('a'),false);callbacks[1]();assert.equal(count,110);assert.equal(jobs.has('b'),false);
});
test('Markdown export contains the full conversation without executing markup',()=>{
 const result=C.exportMarkdown({title:'Teste',messages:[{role:'user',text:'<script>alert(1)</script>'},{role:'assistant',text:'Linha 1\nLinha 2'}]});assert.ok(result.includes('## Você\n\n<script>'));assert.ok(result.includes('Linha 1\nLinha 2'));assert.ok(result.includes('Não registrada'));
});

test('unsaved preference writes are available for the safety export',()=>{
 const raw=memory({},true),storage=C.storageAdapter(raw);assert.equal(C.writeJSON(storage,'mist-test-setting',{value:42}),false);assert.equal(JSON.parse(C.pendingWrites()['mist-test-setting']).value,42);assert.equal(raw.getItem('mist-test-setting'),null);
});

test('model catalogs normalize IDs and keep untrusted labels as plain data',()=>{
 const input=[{id:'real-1',name:'Modelo <img src=x>',provider:'Oficina',available:false,disabledReason:'Sem acesso',capabilities:['text',null]},{id:'real-1',name:'Duplicado'},{id:'auto',name:'Auto adulterado'},{id:'bad'},null];
 const result=C.normalizeModels(input);assert.equal(result.length,1);assert.equal(result[0].id,'real-1');assert.equal(result[0].available,false);assert.equal(result[0].name,'Modelo <img src=x>');assert.deepEqual(result[0].capabilities,['text']);
});

test('custom colors accept complete hex values and keep controls readable',()=>{
 assert.equal(C.validHex('#38a4d1'),true);assert.equal(C.validHex('#ABCDEF'),true);assert.equal(C.validHex('red'),false);assert.equal(C.validHex('#fff'),false);assert.equal(C.contrastInk('#000000'),'#f7f9fa');assert.equal(C.contrastInk('#ffffff'),'#152127');
});
