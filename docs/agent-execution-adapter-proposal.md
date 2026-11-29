# Proposta: execução real do agente na Atmosphere

**Estado:** worker, adaptador e pipeline sintético isolados; a chamada Qt e a execução pela janela ainda não estão conectadas.

## Base examinada

**Base de código:** commit do motor `9251e67` (Luna 2), mais commits `4373022` e `ac23954` de sessão/projeto, descendentes do commit-base `0336c49b9c02f838c0fe8f9ae953f26ae75bc4c9`. O worktree isolado está em `/tmp/mist-atmosphere-agent`, branch `codex/atmosphere-agent-adapter`. A árvore contém `Orchestrator`, Tool System, Policy Gate, RunStore, `mist.desktop` e NEMOS.

**Base de comportamento auditada:** checkpoint de Terminal Experience `Terminal-Experience-1.0/workspace-te12/source` (Mist 0.6.73.dev0+te.13, 22/11/2026). Essa fonte é externa ao worktree e não tem Git; proveniência: `workspace-te12/SOURCE-MANIFEST-te13.json`, SHA-256 `50374e6f9bf27c1fc1e33f69f491942c0a7f37b344a418b1d9632cb952f114d9`. A árvore versionada de Luna 2 oferece agora o núcleo necessário para a integração. O `Engine` de `mist.desktop` ainda expõe apenas `submit`, `memory` e `cancel`, com uma resposta JSON ao fim; ele ainda não encaminha eventos ou autorizações do agente.

Atmosphere hoje é uma página HTML local. `Mist-Atmosphere/README.md` informa que respostas e ferramentas são demonstrativas e não há provedor conectado. Seus controles de permissão, planejamento, meta e anexos são estado local do compositor; não concedem permissão ao motor.

## Percurso mínimo proposto

Uma tarefa de agente separada de uma mensagem de conversa comum: em um projeto de teste, ler `hello.txt`, propor uma edição curta, pedir autorização para `edit_file`, aguardar a decisão, executar somente após aprovação, mostrar o recibo e confirmar o conteúdo gravado. Usar workspace sintético descartável com `hello.txt` e nenhum dado pessoal. Primeiro caso de edição deve ser de escopo único e não instalar pacotes nem usar rede/navegador.

O envio precisa declarar explicitamente `intent: agent_task`; um envio comum continua no fluxo de conversa até haver decisão separada da Luna 2. Antes de criar o run, o host seleciona `app.project` (chave textual do ProjectStore) e grava no metadata a sessão, `relationship_owner`, identidade do workspace e `project_binding` (chave + revisão/digest do catálogo). A seleção fica congelada para aquele run. Uma troca visual de projeto durante a execução pode alterar o contexto do próximo run, nunca redirecionar ações ou autorizações da execução existente. A interface continua mostrando o projeto original junto a cada ação e recibo. A retomada revalida o binding e pode recusar se projeto, revisão, sessão, owner ou workspace divergirem. Nome ou caminho escrito pelo modelo não identifica nem autoriza workspace.

## Contrato visual alinhado aos registros do motor

| Cartão/linha da interface | Dado do motor | Exibição proposta |
|---|---|---|
| Solicitação | mensagem do usuário + `run_id`, `session_id` | texto, etiqueta “Tarefa do agente”, status inicial |
| Projeto associado | `app.project`, sessão, `relationship_owner`, identidade do workspace e `project_binding` registrados no metadata de criação | projeto e revisão vinculados ao run; seleção posterior não redireciona este run; revalidar binding antes de retomar |
| Ação proposta | `ToolRequest.call_id`, `name`, `arguments`, versão e permissão imutável | ferramenta, motivo em linguagem simples, recurso/caminho exato, efeito previsto |
| Pedido de autorização | `ToolPermission`; decisão `ask/allow`, origem `manual/grant/broad`; evento `authorization` | “Permitir”, “Negar” e “Cancelar tarefa”; não reutilizar o nível visual da Atmosphere como concessão |
| Ação executada | `operation_started`; ferramenta e `call_id` | em andamento, mantendo a ação proposta visível |
| Resultado | `ToolOutcome.status`, `effect_state`, dados/recibo e evento `tool_outcome` | sucesso/falha/negado/cancelado/indeterminado, diff, digest, saída/exit e verificação quando disponíveis |
| Falha | código estável `ToolError.code`, `retryable` (atualmente sempre falso) e diagnóstico | erro observado e próximo passo seguro; sem botão de retry automático |
| Interrupção/retomada | estado real do run e `RunManager.inspect`/recibo | mostrar “resultado desconhecido” até consultar recibo/estado; exigir nova autorização após retomada |

Estados do orquestrador a projetar sem inventar um estado visual que implique conclusão: `preparing`, `inferring`, `validating`, `executing`, `observing`; finais `completed`, `failed`, `needs_input`, `exhausted`, `stalled`, `cancelled`, `paused`, `interrupted`. `call_id` identifica a ação; `run_id` identifica a tarefa; `model_request_id` identifica a solicitação ao modelo. Sequência e eventos vêm de `AgentEvent` e do journal, não de animação da UI.

## Autorizações por família de capacidade

| Capacidade | Ferramentas de referência | Política observada na te.13 | Evidência/limite |
|---|---|---|---|
| Leitura do workspace | `list_files`, `read_file`, `read_file_range`, `search_files`, `inspect_project`, `workspace_info` | `read / none`; concessão pode ser estrita ou de sessão vinculada ao hash da raiz | `authorization.py`; leitura real aparece na tarefa `native-task.json` |
| Escrita no workspace | `create_file`, `edit_file`, `create_directory`, `apply_patch`, `delete_path`, `rename_path` | `write / workspace`; a tarefa apresenta permissão para a ação e caminho | `ToolOutcome` inclui diff/digest/estado do efeito; gravação e edição reais na tarefa registrada |
| Terminal | `run_command`, `verify_script`, `verify_cli`, `verify_python_project` | `execute / external`; concessão automática só se isolado e dentro da raiz, caso contrário autorização | Execução real isolada em `native-task.json`; não equivale a shell livre/host |
| Ambiente e pacotes | `python_environment`, `python_interpreters`, `python_create_environment`, `python_install_dependencies`, `python_install_dependencies_online`, `install_system_packages`, `system_install_status` | consulta read-only/exec sem efeito; criação/instalação exige autorização; instalação de sistema é aprovação específica em terminal próprio | guia e relatório TE-13 cobrem teste focado simulado; instalação real não foi executada |
| Pesquisa | CLI `/search`, `/research` e opção `--web` | pesquisa local pode ser leitura; acesso externo usa `network / external` e política de rede | `Meta-09/evidencias/research.json` registra `real_browser=false`; prova separada de pesquisa pública em TE-16 |
| Navegador | ferramentas `browser_*` | navegação autônoma pode usar concessão exata, expirada e vinculada a workspace/argumentos; ações de página continuam manuais; acesso externo não herda permissão ampla do workspace | `authorization.py`; ensaios Chromium e evidências separados do percurso sintético |

Todas as famílias passam pelo Policy Gate e auditoria do motor. Níveis de permissão visuais atuais (`always/sensitive/authorized`) são preferências de compositor e não devem ser convertidos em `PolicyGrant`.

## Falha, cancelamento e retomada

O registro agentic `Terminal-Experience-1.0/Meta-16/capturas/agentic/native-task.json` demonstra: `run_id=f69af9a7-cd40-4a8e-933b-a859266878e7`, `session_id=f52be1f6-6145-496f-b483-e4e5fcebce95`, 7 chamadas de ferramenta; `create_file` e `edit_file` aplicaram alterações com recibo/digest; uma primeira `verify_script` falhou com `verification_failed` e `SyntaxError`; a edição seguinte corrigiu o arquivo e a verificação terminou `verified`, com `unresolved_operations=0`. O modelo foi simulado, enquanto filesystem e runtime foram reais.

O motor persiste operações `planned → executing → completed/not_executed/unknown`. Na recuperação, uma operação ainda `planned` vira `not_executed`; uma operação interrompida em `executing` pode virar `unknown`. O motor bloqueia replay de efeitos `completed`, `executing` ou `unknown`, e retomada não restaura permissões. A UI deve consultar run/recibo antes de oferecer qualquer nova tentativa. Cada decisão, resultado e retomada conserva o projeto capturado no início; a janela mostra esse vínculo mesmo após a troca do projeto ativo. Cancelamento é cooperativo e preserva recibos de efeitos já aplicados; a interface não deve prometer reversão.

## Worker isolado e protocolo para o host

`src/mist/desktop_agent_worker.py` executa o caminho existente `Console → Orchestrator → ToolSystem → PolicyGate`. O `JsonLineChannel` usa stdin/stdout em linhas JSON: o host envia `kind/intent=agent_task` com task UUID, conversation/session UUID, chave de projeto, modelo, texto e raiz do workspace escolhida pelo host; o worker emite `started`, `progress`, `authorization_required`, `action_started`, `action_result`, `verification` e um final `completed/needs_input/failed/cancelled`. `authorization_response` repete task/session/project e `action_id`; `cancel` chama `Execution.cancel()`. O host precisa manter stdin aberto durante o run; EOF solicita cancelamento.

Para uma autorização, o worker mostra ferramenta, capacidade/efeitos, `call_id`, preview e recurso; a decisão passa pelo `AutonomyManager` e Policy Gate do motor com nível 0 e sem grants herdados. Não há concessão local. O run registra session, owner, project key, project binding e workspace identity no metadata canônico do Orchestrator. `agent_inspect` reabre perfil/sessão/projeto e usa `RunManager.inspect`; nunca executa nem retoma a operação. Efeito `unknown` exige revisão.

O worker projeta o catálogo efetivo retornado por `ToolSystem.discover(agent_only=True)` para a janela. Nesta configuração estão registradas leitura, busca local, edição/criação/patch/exclusão de arquivos, inspeção de projeto, Git status/diff, execução/verificação Python e instalação de pacotes; não há ferramentas `browser_*` porque o desktop não habilita o registry de navegador.

O Qt WebChannel integrado ainda não inicia este worker: o `Engine` da branch de integração só oferece `submit`, `memory` e `cancel` para processos de resposta única. Nesta branch, entrego a composição isolada `src/mist/desktop_agent_qt.py::AgentTaskEngine`, que deve ser registrada como segundo objeto QWebChannel `agent`; ela expõe slots `start(json)`, `respond(json)`, `cancel(json)`, `inspect(json)` e sinal `agentEvent(json)`. O componente `agent-task-qt-transport.js` converte essa superfície em Promises e callbacks para `AgentTaskAdapter`; `agent-task-panel.js` exibe solicitação, projeto congelado, autorização por ação, recibos, falha, cancelamento e inspeção sem retry. O host ainda precisa registrar/injetar esses componentes e fornecer workspace canônico pelo seletor de pasta nativo. `start` mantém stdin aberto para decisão/cancelamento; `inspect` inicia uma consulta separada do recibo e nunca chama `dispatch` nem reproduz ações. O fechamento pede cancelamento e fecha stdin; depois de 2,5 segundos pode terminar o processo, então o estado de efeito pode ficar desconhecido e deve ser consultado no RunStore após reabrir. Esta branch não modifica `desktop.py`, `bridge.js`, `mist.js`, `v2.js`, bootstrap nem build.

Validação do componente isolado: 14 testes Python, incluindo três testes com QProcess real e worker sintético para fluxo de autorização, cancelamento, inspeção pós-reabertura, recusa de modelo fake e mismatch de projeto; três arquivos de teste JavaScript cobrem o adaptador, transporte WebChannel e painel. Também passaram `node --check`, `py_compile` e `git diff --check`. O teste de edição chama o Tool System real em arquivos sintéticos: a negativa deixa bytes iguais, e a aprovação grava `HELLO`, retorna diff e registra auditoria bloqueada/aprovada/concluída. O processo QProcess é real, mas o worker dos testes Qt é simulado; a decisão humana e o modelo também são simulados. Isso ainda não é execução pela janela instalada, nem valida modelo real ou build desktop integrada. `native-task.json` é evidência anterior de filesystem/runtime reais com decisões do modelo simuladas, não uma demonstração desta janela.

Commits isolados desta frente: `0162a43` worker/protocolo JSONL, `1d469ae` teste de autorização e edição verificável, `59d9557` validação de contexto ao inspecionar recibos após reabertura.

## Decisão solicitada

Próxima etapa: Luna 1 conectar o worker e o adaptador ao Engine/WebChannel na worktree integrada e executar o aceite desktop de negar, autorizar, cancelar, reabrir e inspecionar recibos. A identidade do projeto é `app.project` antes da criação do run; UI NEMOS (lista, busca, origem, correção) é da Luna 3 e importação/grafo ficam fora desta frente.
