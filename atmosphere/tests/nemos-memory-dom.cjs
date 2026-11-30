const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const {JSDOM} = require('jsdom');

const source = fs.readFileSync(path.join(__dirname, '../../src/mist/atmosphere/nemos-memory.js'), 'utf8');
const dom = new JSDOM(`<!doctype html><html><head></head><body>
  <aside><section class="sidebar-section" data-sidebar="memory">Local library</section></aside>
  <main class="view" data-view="memory"><div class="page-inner"><h1>Memórias</h1>
    <div class="v2-memory-tools">Local tools</div><div class="v2-memory-library">Local records</div>
    <section class="mist-memory-reader">Local reader</section>
  </div></main></body></html>`, {url:'https://mist.test/', runScripts:'outside-only'});
const {window} = dom;
window.HTMLElement.prototype.scrollIntoView = function() {};

const recordId = '04f2b661-ae4c-47ce-9538-0eed08a05b54';
const calls = [];
let revision = 1;
let staleWrite = true;
function item(project='alpha') {
  return {id:recordId,revision,content:'Prefer respostas concisas',epistemic_state:'hypothesis',
    lifecycle:'active',scope:{owner:'profile-uuid',project:project === 'alpha' ? 'project-uuid' : project},
    can_correct:true};
}
window.MistDesktop = {
  activeProjectKey:null,
  setActiveProject(key) { this.activeProjectKey=key||null; window.dispatchEvent(new window.CustomEvent('mist:engine-project-change', {detail:{project_key:this.activeProjectKey}})); },
  async memory(project, operation, payload={}) {
    calls.push({project,operation,payload});
    if (operation === 'list' || operation === 'search') {
      return {items:[item(project)],more:operation==='list' && payload.offset===0};
    }
    if (operation === 'inspect') {
      const current = item(project);
      return {record:{id:recordId,revision,scope:current.scope,
        assertion:{content:revision===1?'Prefer respostas concisas':'Prefer respostas diretas',state:'hypothesis'},
        evidence:[{observed_at:'2026-11-29T12:00:00Z',source:{origin:'user',reference:'session:abc/message:def'}}]},
        summary:{...current},history:[{record:{revision:1,assertion:{content:'Prefer respostas concisas'}},revision:{reason:'captura inicial'}}]};
    }
    if (operation === 'correct') {
      if (staleWrite) { staleWrite=false; revision=2; throw Object.assign(new Error('Conflito de revisão'),{code:'revision_conflict'}); }
      assert.equal(payload.revision,2);
      revision=3;
      return {id:recordId};
    }
    throw new Error('operação inesperada: '+operation);
  }
};

window.eval(source);
window.document.dispatchEvent(new window.Event('DOMContentLoaded'));
const pause = ms => new Promise(resolve => setTimeout(resolve,ms));
const button = label => [...window.document.querySelectorAll('button')].find(node=>node.textContent.trim()===label);

(async () => {
  await pause(0);
  const panel=window.document.querySelector('.nemos-memory-panel');
  assert.ok(panel,'NEMOS panel mounted');
  const memoryView=window.document.querySelector('[data-view="memory"]');
  assert.equal(calls.length,0,'closed panel does not acquire the memory store');
  window.MistDesktop.setActiveProject('alpha'); await pause(0);
  assert.equal(calls.length,0,'project change leaves the worker idle while memories are closed');
  memoryView.classList.add('active'); await pause(0);
  assert.equal(calls[0].project,'alpha');
  assert.ok(panel.textContent.includes('Há mais registros'));
  assert.ok(window.document.querySelector('.v2-memory-library').hidden);
  assert.ok(window.document.querySelector('[data-sidebar="memory"]').hidden);

  button('Origem e versões').click(); await pause(0);
  assert.ok(panel.textContent.includes(recordId));
  assert.ok(panel.textContent.includes('session:abc/message:def'));
  assert.ok(panel.textContent.includes('perfil profile-uuid'));
  assert.ok(panel.textContent.includes('Hipótese') || panel.textContent.includes('hypothesis'));

  button('Fechar origem').click();
  button('Corrigir').click(); await pause(0);
  const field=panel.querySelector('textarea');
  field.value='Prefer respostas curtas'; field.dispatchEvent(new window.Event('input',{bubbles:true}));
  panel.querySelector('form').dispatchEvent(new window.Event('submit',{bubbles:true,cancelable:true}));
  await pause(0);
  assert.equal(field.value,'Prefer respostas curtas','conflict retains correction draft');
  assert.ok(button('Salvar correção').disabled,'conflicted revision cannot be resubmitted');
  button('Recarregar revisão atual').click(); await pause(0);
  assert.equal(panel.querySelector('textarea').value,'Prefer respostas curtas');
  assert.equal(panel.querySelector('textarea').closest('form').querySelector('button').disabled,false);
  panel.querySelector('form').dispatchEvent(new window.Event('submit',{bubbles:true,cancelable:true}));
  await pause(0);
  assert.equal(revision,3);
  assert.ok(calls.some(call=>call.operation==='correct'&&call.payload.revision===2));

  const search=panel.querySelector('input[type="search"]');
  search.value='concisas'; search.dispatchEvent(new window.Event('input',{bubbles:true})); await pause(220);
  assert.ok(calls.some(call=>call.operation==='search'&&call.payload.query==='concisas'));
  window.MistDesktop.setActiveProject('beta'); await pause(0);
  assert.equal(panel.querySelector('.nemos-memory-inspector').hidden,true);
  assert.equal(calls.at(-1).project,'beta');
  console.log('PASS NEMOS GUI: paginated list, search, source/scope inspector, scoped project switch, and CAS draft recovery.');
  dom.window.close();
})().catch(error=>{console.error(error);process.exitCode=1;dom.window.close()});
