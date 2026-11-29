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

  const agentReady = new Promise((resolve, reject) => {
    const initialize = async () => {
      try {
        const channel = await ready;
        const transport = new QtAgentTaskTransport(channel.objects.agent);
        resolve({transport, adapter: new AgentTaskAdapter(transport)});
      } catch (error) { reject(error); }
    };
    if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', initialize, {once:true});
    else initialize();
  });

  window.MistDesktopAgent = {
    async start(payload, onEvent) { return (await agentReady).adapter.start(payload, onEvent); },
    async respond(taskId, actionId, decision) { return (await agentReady).adapter.respond(taskId, actionId, decision); },
    async cancel(taskId) { return (await agentReady).adapter.cancel(taskId); },
    async inspect(runId, projectId, binding) { return (await agentReady).adapter.inspect(runId, projectId, binding); },
    async chooseWorkspace() { return (await agentReady).transport.chooseWorkspace(); },
    get adapterReady() { return agentReady.then(({adapter}) => adapter); },
  };

  agentReady.then(({transport, adapter}) => {
    const api = window.MistAtmosphereAPI;
    const tray = document.querySelector('.mist-tray-center');
    const wrap = document.querySelector('.view[data-view="chat"] .composer-wrap');
    if (!api || !tray || !wrap) return;
    const toggle = document.createElement('button');
    toggle.type = 'button';
    toggle.className = 'mist-tray-tool';
    toggle.id = 'agentTaskToggle';
    toggle.setAttribute('aria-label', 'Tarefa do agente');
    toggle.setAttribute('aria-expanded', 'false');
    toggle.textContent = 'Agente';
    tray.appendChild(toggle);
    const surface = document.createElement('div');
    surface.className = 'mist-agent-task-surface';
    surface.hidden = true;
    wrap.appendChild(surface);
    const context = async () => {
      const conversation = api.chats.find((item) => item.id === api.selected);
      if (!conversation) throw new Error('Abra uma conversa vinculada a um projeto para iniciar a tarefa.');
      const project = api.projects.find((item) => item.id === conversation.projectId);
      if (!project) throw new Error('Vincule esta conversa ao projeto de teste antes de iniciar a tarefa.');
      if (!conversation.engineConversationId) {
        conversation.engineConversationId = crypto.randomUUID();
        api.persist();
      }
      const projectId = await window.MistDesktop.activateProject({id:project.id,name:project.name,
        description:project.description || ''});
      const model = window.MistModels?.getSelected();
      if (!projectId || !model?.id) throw new Error('Não foi possível confirmar o projeto e o modelo no motor.');
      return {conversation_id:conversation.engineConversationId, session_id:conversation.engineConversationId,
        project_id:projectId, project_name:project.name, selected_model:model.id};
    };
    const panel = mountAgentTaskPanel({document, container:surface, adapter,
      getContext:context, chooseWorkspace:() => transport.chooseWorkspace()});
    toggle.addEventListener('click', () => {
      surface.hidden = !surface.hidden;
      toggle.setAttribute('aria-expanded', String(!surface.hidden));
      if (!surface.hidden) panel.element.querySelector('textarea')?.focus();
    });
    window.MistDesktopAgent.panel = panel;
  }).catch((error) => {
    window.dispatchEvent(new CustomEvent('mist:agent-task-unavailable', {detail:{message:error.message}}));
  });
})();
