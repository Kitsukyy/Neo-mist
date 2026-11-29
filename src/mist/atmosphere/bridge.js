(() => {
  const ready = new Promise(resolve => new QWebChannel(qt.webChannelTransport, resolve));
  const requests = new Map();
  let activeProject = null;
  ready.then(channel => channel.objects.engine.completed.connect((id, raw) => {
    const request = requests.get(id);
    if (!request) return;
    requests.delete(id);
    const result = JSON.parse(raw);
    if (result.error) request.reject(new Error(result.error));
    else request.resolve(result);
  }));
  window.MistDesktop = {
    setActiveProject(project) {
      activeProject = typeof project === 'string' && project ? project : null;
      window.dispatchEvent(new CustomEvent('mist:engine-project-change', {detail:{project:activeProject}}));
    },
    async generate(conversationId, project, title, text, model, signal) {
      const engine = (await ready).objects.engine;
      signal.throwIfAborted();
      const id = crypto.randomUUID();
      return new Promise((resolve, reject) => {
        const abort = () => {
          requests.delete(id);
          engine.cancel(id);
          reject(new DOMException('Interrompida', 'AbortError'));
        };
        signal.addEventListener('abort', abort, {once:true});
        requests.set(id, {
          resolve(value) { signal.removeEventListener('abort', abort); resolve(value); },
          reject(error) { signal.removeEventListener('abort', abort); reject(error); }
        });
        engine.submit(id, JSON.stringify({conversation_id: conversationId, project, title, text, model}));
      });
    },
    async memory(project, operation, payload = {}) {
      const engine = (await ready).objects.engine;
      const id = crypto.randomUUID();
      return new Promise((resolve, reject) => {
        requests.set(id, {resolve, reject});
        engine.memory(id, project === undefined ? (activeProject || '') : (project || ''), operation, JSON.stringify(payload));
      });
    }
  };
})();
