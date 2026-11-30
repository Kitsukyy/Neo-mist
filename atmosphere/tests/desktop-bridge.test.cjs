const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const {JSDOM} = require('jsdom');

const dom = new JSDOM('<!doctype html><html><head></head><body></body></html>', {
  url: 'https://mist.test/', runScripts: 'outside-only'
});
const {window} = dom;
const submitted = [];
const cancelled = [];
let complete;
const engine = {
  completed: {connect(callback) { complete = callback; }},
  submit(id, payload) { submitted.push({id, payload: JSON.parse(payload)}); },
  cancel(id) { cancelled.push(id); }
};
window.qt = {webChannelTransport: {}};
window.QWebChannel = function(_transport, callback) { callback({objects: {engine}}); };
window.eval(fs.readFileSync(path.join(__dirname, '../../src/mist/atmosphere/bridge.js'), 'utf8'));
const flush = async () => { for (let i = 0; i < 8; i++) await Promise.resolve(); };

(async () => {
  await flush();
  const controllerA = new window.AbortController();
  const controllerB = new window.AbortController();
  const responseA = window.MistDesktop.generate('aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa', null,
    'Conversa A', 'Primeira mensagem A', 'ollama-test-model', controllerA.signal);
  const responseB = window.MistDesktop.generate('bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb', null,
    'Conversa B', 'Primeira mensagem B', 'ollama-test-model', controllerB.signal);
  await flush();
  assert.equal(submitted.length, 2);
  assert.notEqual(submitted[0].id, submitted[1].id);
  assert.equal(submitted[0].payload.conversation_id, 'aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa');
  assert.equal(submitted[1].payload.conversation_id, 'bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb');

  const rejectedA = assert.rejects(responseA, error => error.name === 'AbortError');
  controllerA.abort();
  await rejectedA;
  assert.deepEqual(cancelled, [submitted[0].id]);
  complete(submitted[0].id, JSON.stringify({text: 'resposta atrasada A'}));
  complete(submitted[1].id, JSON.stringify({text: 'resposta B'}));
  assert.equal((await responseB).text, 'resposta B');

  // The same conversation can start a fresh turn after cancellation. A stale
  // completion from the previous request ID cannot settle the new request.
  const controllerRetry = new window.AbortController();
  const retry = window.MistDesktop.generate('aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa', null,
    'Conversa A', 'Nova tentativa A', 'ollama-test-model', controllerRetry.signal);
  await flush();
  assert.notEqual(submitted[2].id, submitted[0].id);
  complete(submitted[0].id, JSON.stringify({text: 'resposta atrasada A'}));
  complete(submitted[2].id, JSON.stringify({text: 'resposta nova A'}));
  assert.equal((await retry).text, 'resposta nova A');
  console.log('PASS desktop bridge: concurrent conversation IDs, cancellation, late-response suppression and retry.');
  dom.window.close();
})().catch(error => { console.error(error); process.exitCode = 1; dom.window.close(); });
