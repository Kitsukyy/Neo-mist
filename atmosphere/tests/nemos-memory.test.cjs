const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const {JSDOM} = require('jsdom');

const dom = new JSDOM('<!doctype html><html><head></head><body><main class="view"><div class="page-inner"></div></main></body></html>', {
  url: 'https://mist.test/', runScripts: 'outside-only'
});
const {window} = dom;
const id = '819687a4-11df-41ae-930d-fd7b0e9ce115';
let project = 'project-a';
let calls = [];
let conflicts = 1;
const record = (revision = 1) => ({
  summary: {id, revision, content: 'Preferência anterior', can_correct: true,
    scope: {profile: 'perfil-atual', project}},
  record: {id, revision, assertion: {content: 'Preferência anterior', state: 'confirmed'},
    evidence: [{source: {origin: 'declaração', reference: 'turno 1'}}]},
  history: []
});
window.MistDesktop = {
  get activeProjectKey() { return project; },
  setActiveProject(next) {
    project = next;
    window.dispatchEvent(new window.CustomEvent('mist:engine-project-change', {detail: {project_key: next}}));
  },
  async memory(scope, operation, payload) {
    calls.push({scope, operation, payload});
    if (operation === 'list' || operation === 'search') {
      return {items: [{id, content: scope === 'project-a' ? 'A reservado' : 'B reservado', revision: 1,
        scope: {profile: 'perfil-atual', project: scope}, can_correct: true}], more: false};
    }
    if (operation === 'inspect') return record(2);
    if (operation === 'correct' && conflicts-- > 0) {
      const error = new Error('Esta memória mudou.'); error.code = 'revision_conflict'; throw error;
    }
    return {ok: true};
  }
};
window.HTMLElement.prototype.scrollIntoView = function() {};
window.eval(fs.readFileSync(path.join(__dirname, '../../src/mist/atmosphere/nemos-memory.js'), 'utf8'));
const root = window.document.querySelector('.page-inner');
const flush = async () => { for (let i = 0; i < 8; i++) await Promise.resolve(); };
(async () => {
  window.MistNemosMemory.mount(root);
  await flush();
  assert.match(root.textContent, /A reservado/);
  root.querySelector('button').click(); // open source and revision history
  await flush();
  assert.match(root.textContent, /declaração/);
  root.querySelector('.nemos-memory-search input').value = 'preferência';
  root.querySelector('.nemos-memory-search input').dispatchEvent(new window.Event('input'));
  await new Promise(resolve => setTimeout(resolve, 210));
  await flush();
  assert.equal(calls.at(-1).operation, 'search');
  assert.equal(calls.at(-1).scope, 'project-a');
  root.querySelector('.nemos-memory-card button').click();
  await flush();
  const field = root.querySelector('.nemos-memory-editor textarea');
  field.value = 'Respostas breves'; field.dispatchEvent(new window.Event('input'));
  root.querySelector('.nemos-memory-editor').dispatchEvent(new window.Event('submit', {cancelable: true}));
  await flush();
  assert.match(root.textContent, /Seu texto foi preservado/);
  assert.equal(root.querySelector('.nemos-memory-editor button[type="submit"]').disabled, true);
  assert.equal(root.querySelector('.nemos-memory-editor textarea').value, 'Respostas breves');
  root.querySelector('.nemos-memory-conflict button').click();
  await flush();
  assert.equal(root.querySelector('.nemos-memory-editor textarea').value, 'Respostas breves');
  assert.equal(root.querySelector('.nemos-memory-editor button[type="submit"]').disabled, false);
  root.querySelector('.nemos-memory-editor').dispatchEvent(new window.Event('submit', {cancelable: true}));
  await flush();
  assert.equal(calls.filter(call => call.operation === 'correct').at(-1).payload.revision, 2);

  root.querySelector('.nemos-memory-card button').click();
  await flush();
  window.MistDesktop.setActiveProject('project-b');
  await flush();
  assert.equal(root.querySelector('.nemos-memory-inspector').hidden, true);
  assert.match(root.textContent, /B reservado/);
  assert.doesNotMatch(root.querySelector('.nemos-memory-list').textContent, /A reservado/);
  assert.equal(calls.at(-1).scope, 'project-b');
  console.log('PASS NEMOS GUI: scoped search, source inspection, draft-preserving revision conflict, reload and project switch.');
  dom.window.close();
})().catch(error => { console.error(error); process.exitCode = 1; dom.window.close(); });
