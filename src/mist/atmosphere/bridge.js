(() => {
  const ready = new Promise(resolve => new QWebChannel(qt.webChannelTransport, resolve));
  const requests = new Map();
  const projectActivations = new Map();
  let activeProject = null;
  let activationSerial = 0;
  const projectKey = project => typeof project === 'string' ? project : project?.id || null;
  ready.then(channel => channel.objects.engine.completed.connect((id, raw) => {
    const request = requests.get(id);
    if (!request) return;
    requests.delete(id);
    const result = JSON.parse(raw);
    if (result.error) {
      const error = new Error(result.error);
      error.code = result.code;
      request.reject(error);
    } else request.resolve(result);
  }));
  const setActiveProject = project => {
    activeProject = projectKey(project);
    window.dispatchEvent(new CustomEvent('mist:engine-project-change', {
      detail: {project: activeProject, project_key: activeProject}
    }));
    return activeProject;
  };
  async function activateProject(project) {
    const serial = ++activationSerial;
    const key = projectKey(project);
    if (key) {
      let opening = projectActivations.get(key);
      if (!opening) {
        const details = typeof project === 'object' && project ? project : {id: key, name: key};
        opening = (async () => {
          try {
            await window.MistDesktop.projects('get', {key});
          } catch (error) {
            if (error.code !== 'project_not_found') throw error;
            await window.MistDesktop.projects('create', {
              key, name: details.name || key, objective: details.description || ''
            });
          }
          await window.MistDesktop.projects('open', {key});
        })();
        projectActivations.set(key, opening);
        opening.finally(() => {
          if (projectActivations.get(key) === opening) projectActivations.delete(key);
        }).catch(() => {});
      }
      await opening;
    }
    if (activationSerial === serial) return setActiveProject(project);
    return activeProject;
  }
  window.MistDesktop = {
    get activeProjectKey() { return activeProject; },
    setActiveProject,
    activateProject,
    async generate(conversationId, project, title, text, model, signal, initialHistory = []) {
      const engine = (await ready).objects.engine;
      signal.throwIfAborted();
      await activateProject(project);
      const id = crypto.randomUUID();
      return new Promise((resolve, reject) => {
        const abort = () => {
          requests.delete(id);
          engine.cancel(id);
          reject(new DOMException('Interrompida', 'AbortError'));
        };
        signal.addEventListener('abort', abort, {once: true});
        requests.set(id, {
          resolve(value) { signal.removeEventListener('abort', abort); resolve(value); },
          reject(error) { signal.removeEventListener('abort', abort); reject(error); }
        });
        engine.submit(id, JSON.stringify({conversation_id: conversationId, project, title, text, model,
          initial_history: initialHistory}));
      });
    },
    async memory(project, operation, payload = {}) {
      const engine = (await ready).objects.engine;
      const id = crypto.randomUUID();
      return new Promise((resolve, reject) => {
        requests.set(id, {resolve, reject});
        const key = project === undefined ? activeProject : projectKey(project);
        engine.memory(id, key || '', operation, JSON.stringify(payload));
      });
    },
    async projects(operation, payload = {}) {
      const engine = (await ready).objects.engine;
      const id = crypto.randomUUID();
      return new Promise((resolve, reject) => {
        requests.set(id, {resolve, reject});
        engine.project(id, operation, JSON.stringify(payload));
      });
    }
  };
})();
