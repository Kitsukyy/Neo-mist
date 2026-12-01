(() => {
  // The desktop bridge injects this asset at DocumentCreation, before <head>
  // exists. Defer DOM work without delaying the bridge itself.
  const install = () => {
  const style = document.createElement('style');
  style.textContent = `
    .nemos-memory-panel{display:grid;gap:16px;margin:8px 0 26px;padding:20px;border:1px solid var(--border,#354153);border-radius:16px;background:var(--surface,#182230);color:var(--text,#e8edf5)}
    .nemos-memory-panel h2{margin:0;font-size:19px}.nemos-memory-panel p{margin:0;color:var(--muted,#9ca9ba);font-size:12px;line-height:1.65}
    .nemos-memory-header{display:flex;align-items:flex-start;justify-content:space-between;gap:14px}.nemos-memory-scope{font-size:11px;color:var(--muted,#9ca9ba)}
    .nemos-memory-search{display:flex;gap:8px}.nemos-memory-search input{flex:1;min-width:0}.nemos-memory-list{display:grid;gap:10px}
    .nemos-memory-card{display:grid;gap:10px;padding:14px;border:1px solid var(--border,#354153);border-radius:12px;background:var(--hover,#202d3d)}
    .nemos-memory-card p{white-space:pre-wrap;overflow-wrap:anywhere;color:var(--text,#e8edf5)}.nemos-memory-meta{white-space:pre-wrap}
    .nemos-memory-actions,.nemos-memory-pages{display:flex;flex-wrap:wrap;gap:8px}.nemos-memory-inspector{display:grid;gap:12px;padding:16px;border:1px solid var(--border,#354153);border-radius:12px;background:var(--surface,#182230)}
    .nemos-memory-inspector h3{margin:0;font-size:15px}.nemos-memory-source,.nemos-memory-history{padding:10px;border:1px solid var(--border,#354153);border-radius:9px;white-space:pre-wrap;overflow-wrap:anywhere;font-size:11px;color:var(--muted,#9ca9ba)}
    .nemos-memory-editor{display:grid;gap:9px}.nemos-memory-editor textarea{width:100%;min-height:100px}.nemos-memory-conflict{display:grid;gap:8px;padding:12px;border:1px solid #b98148;border-radius:10px;background:#4b351f;color:#ffe3bb}
    .nemos-memory-error{color:#ffc4c4!important}.nemos-memory-status{min-height:1em}.nemos-memory-panel button{cursor:pointer}
  `;
  if (document.head) document.head.append(style);
  else document.addEventListener('DOMContentLoaded', () => document.head?.append(style), {once:true});

  function mount(root) {
    if (!window.MistDesktop || root.querySelector('.nemos-memory-panel')) return null;
    const el = (tag, text, className) => {
      const node = document.createElement(tag);
      if (text !== undefined) node.textContent = text;
      if (className) node.className = className;
      return node;
    };
    const button = (label, action) => {
      const node = el('button', label);
      node.type = 'button';
      node.addEventListener('click', action);
      return node;
    };
    const panel = el('section', undefined, 'nemos-memory-panel');
    panel.setAttribute('aria-labelledby', 'nemos-memory-title');
    const header = el('div', undefined, 'nemos-memory-header');
    const title = el('h2', 'Memórias do motor'); title.id = 'nemos-memory-title';
    const intro = el('p', 'Registros autorizados do NEMOS. As notas e trechos locais do HTML continuam no arquivo original e no backup.');
    const scope = el('p', 'Escopo global', 'nemos-memory-scope');
    const heading = el('div'); heading.append(title, intro);
    header.append(heading, scope);
    const searchWrap = el('label', undefined, 'nemos-memory-search');
    const search = el('input'); search.type = 'search'; search.maxLength = 320;
    search.placeholder = 'Buscar memórias no escopo autorizado';
    search.setAttribute('aria-label', 'Buscar memórias NEMOS');
    searchWrap.append(search);
    const status = el('p', '', 'nemos-memory-status'); status.setAttribute('role', 'status'); status.setAttribute('aria-live', 'polite');
    const error = el('p', '', 'nemos-memory-status nemos-memory-error'); error.setAttribute('role', 'alert');
    const list = el('div', undefined, 'nemos-memory-list');
    const pages = el('div', undefined, 'nemos-memory-pages');
    const inspector = el('section', undefined, 'nemos-memory-inspector'); inspector.hidden = true;
    panel.append(header, searchWrap, status, error, list, pages, inspector);
    root.prepend(panel);

    // In desktop mode these localStorage controls would mix different memory sources.
    root.querySelector('.v2-memory-library')?.setAttribute('hidden', '');
    root.querySelector('.v2-memory-tools')?.setAttribute('hidden', '');
    for (const selector of ['.section-topline', ':scope > h1', '.page-lead', '.tile-grid', '.note']) {
      root.querySelector(selector)?.setAttribute('hidden', '');
    }
    root.closest('.view')?.querySelector('.mist-memory-reader')?.setAttribute('hidden', '');
    document.querySelector('.sidebar-section[data-sidebar="memory"]')?.setAttribute('hidden', '');

    let project = window.MistDesktop.activeProjectKey || null;
    let query = '', offset = 0, more = false, records = [], selected = null, revision = null;
    let draft = '', conflict = false, requestSerial = 0, debounce = 0;
    const projectLabel = () => project ? 'Projeto ' + project + ' e memórias globais' : 'Memórias globais';
    const setScope = () => { scope.textContent = projectLabel(); };
    const setError = message => { error.textContent = message || ''; };
    const formatScope = value => {
      const s = value || {};
      return [s.domain || (s.owner ? 'perfil ' + s.owner : s.profile || 'perfil atual'), s.project || 'global'].join(' · ');
    };
    const clearInspector = () => {
      selected = null; revision = null; draft = ''; conflict = false;
      inspector.replaceChildren(); inspector.hidden = true;
    };
    const renderPages = () => {
      pages.replaceChildren();
      if (more) pages.append(button('Carregar mais resultados', () => load(false)));
    };
    const recordCard = record => {
      const card = el('article', undefined, 'nemos-memory-card');
      const stateLabel = record.epistemic_state || 'estado não informado';
      card.append(el('p', record.content || '', ''));
      card.append(el('p', 'Estado: ' + stateLabel + ' · Revisão ' + record.revision + ' · Escopo: ' + formatScope(record.scope), 'nemos-memory-meta'));
      const actions = el('div', undefined, 'nemos-memory-actions');
      actions.append(button('Origem e versões', () => inspect(record.id)));
      if (record.can_correct) actions.append(button('Corrigir', () => inspect(record.id, true)));
      card.append(actions);
      return card;
    };
    async function load(reset = true) {
      if (reset) { offset = 0; records = []; list.replaceChildren(); }
      const serial = ++requestSerial;
      setError(''); status.textContent = 'Consultando o NEMOS…';
      try {
        const operation = query ? 'search' : 'list';
        const result = await window.MistDesktop.memory(project, operation, {
          query: query || undefined, offset
        });
        if (serial !== requestSerial) return;
        const items = Array.isArray(result.items) ? result.items : [];
        records = reset ? items : records.concat(items);
        more = Boolean(result.more);
        offset = records.length;
        list.replaceChildren(...records.map(recordCard));
        status.textContent = more
          ? 'Exibindo ' + records.length + ' resultados. Há mais registros; carregue a próxima página.'
          : records.length + (records.length === 1 ? ' registro autorizado.' : ' registros autorizados.');
        renderPages();
      } catch (exception) {
        if (serial !== requestSerial) return;
        status.textContent = '';
        setError(exception.message || 'Não foi possível consultar as memórias.');
        renderPages();
      }
    }
    async function inspect(id, edit = false) {
      const serial = ++requestSerial;
      setError(''); status.textContent = 'Consultando origem…';
      try {
        const result = await window.MistDesktop.memory(project, 'inspect', {id});
        if (serial !== requestSerial) return;
        selected = result; revision = result.summary?.revision ?? result.record?.revision;
        draft = edit ? (result.record?.assertion?.content || '') : '';
        conflict = false; renderInspector();
        status.textContent = 'Origem carregada.';
        inspector.scrollIntoView({block:'nearest', behavior:'smooth'});
      } catch (exception) {
        if (serial !== requestSerial) return;
        status.textContent = ''; setError(exception.message || 'Não foi possível abrir a origem.');
      }
    }
    function renderInspector() {
      inspector.replaceChildren(); inspector.hidden = !selected;
      if (!selected) return;
      const record = selected.record || {}, summary = selected.summary || {};
      inspector.append(el('h3', 'Origem da memória'));
      inspector.append(el('p', 'ID: ' + (record.id || summary.id || 'não informado') + '\n' +
        (record.assertion?.content || summary.content || '') + '\nEstado: ' +
        (record.assertion?.state || summary.epistemic_state || 'não informado') + ' · Revisão ' + revision +
        '\nEscopo: ' + formatScope(record.scope || summary.scope), 'nemos-memory-meta'));
      const evidence = Array.isArray(record.evidence) ? record.evidence : [];
      if (evidence.length) {
        inspector.append(el('h3', 'Fontes'));
        for (const item of evidence) {
          const source = item.source || {};
          inspector.append(el('div', [source.origin || 'origem não informada', source.reference || 'referência não informada', item.observed_at || ''].filter(Boolean).join('\n'), 'nemos-memory-source'));
        }
      } else inspector.append(el('p', 'O motor não registrou referências de origem para este registro.'));
      if (selected.history?.length) {
        inspector.append(el('h3', 'Histórico de revisões'));
        for (const item of selected.history) {
          const historical = item.record || {};
          inspector.append(el('div', 'Revisão ' + historical.revision + ' · ' + (item.revision?.reason || 'histórico registrado') + '\n' + (historical.assertion?.content || ''), 'nemos-memory-history'));
        }
      }
      if (conflict) {
        const warning = el('div', undefined, 'nemos-memory-conflict');
        warning.append(el('p', 'A memória mudou desde a consulta. Seu texto foi preservado. Recarregue a revisão atual antes de enviar uma nova correção.'));
        warning.append(button('Recarregar revisão atual', async () => {
          const savedDraft = draft;
          await inspect(summary.id || record.id, true);
          draft = savedDraft; conflict = false; renderInspector();
          status.textContent = 'Revisão atualizada. O rascunho foi mantido; envie novamente para aplicar.';
        }));
        inspector.append(warning);
      }
      if (summary.can_correct) {
        const form = el('form', undefined, 'nemos-memory-editor');
        const field = el('textarea'); field.maxLength = 2000; field.required = true;
        field.setAttribute('aria-label', 'Texto corrigido'); field.value = draft;
        field.addEventListener('input', () => { draft = field.value; });
        const submit = el('button', 'Salvar correção'); submit.type = 'submit'; submit.disabled = conflict;
        form.append(el('label', 'Corrigir memória'), field, submit);
        form.addEventListener('submit', async event => {
          event.preventDefault();
          draft = field.value;
          if (!draft.trim() || revision == null) return;
          submit.disabled = true; setError('');
          try {
            await window.MistDesktop.memory(project, 'correct', {
              id: summary.id || record.id, revision, text: draft.trim()
            });
            draft = ''; clearInspector(); status.textContent = 'Correção salva no NEMOS.';
            await load(true);
          } catch (exception) {
            if (exception.code === 'revision_conflict') {
              conflict = true; renderInspector();
            } else setError(exception.message || 'Não foi possível salvar a correção.');
          } finally { submit.disabled = false; }
        });
        inspector.append(form);
      }
      inspector.append(button('Fechar origem', clearInspector));
    }
    search.addEventListener('input', () => {
      clearTimeout(debounce); query = search.value.trim(); clearInspector();
      debounce = setTimeout(() => load(true), 180);
    });
    const memoryView = root.closest('[data-view="memory"]');
    const isVisible = () => !memoryView || memoryView.classList.contains('active');
    let refreshOnOpen = true;
    function refreshVisible() {
      if (!refreshOnOpen || !isVisible()) return;
      refreshOnOpen = false;
      load(true);
    }
    if (memoryView) {
      new MutationObserver(refreshVisible).observe(memoryView, {
        attributes: true, attributeFilter: ['class']
      });
    }
    window.addEventListener('mist:engine-project-change', event => {
      const next = event.detail?.project_key ?? event.detail?.project ?? null;
      if (next === project) return;
      project = next; setScope(); clearInspector();
      records = []; offset = 0; more = false; list.replaceChildren();
      requestSerial++; status.textContent = 'O projeto mudou. Atualizando o escopo…';
      refreshOnOpen = true;
      refreshVisible();
    });
    setScope();
    refreshVisible();
    return {setProject(key) {
      if (typeof window.MistDesktop.setActiveProject === 'function') window.MistDesktop.setActiveProject(key);
    }, reload: () => load(true)};
  }

  window.MistNemosMemory = {mount};
  const autoMount = () => {
    if (!window.MistDesktop) return;
    const root = document.querySelector('.view[data-view="memory"] .page-inner');
    if (root) mount(root);
  };
  if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', autoMount, {once:true});
  else autoMount();
  };
  if (document.head) install();
  else document.addEventListener('DOMContentLoaded', install, {once:true});
})();
