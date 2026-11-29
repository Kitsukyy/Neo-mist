# Proposta: execução real do agente na Atmosphere

**Estado:** worker, adaptador e chamada Qt conectados em uma worktree integrada isolada; o caminho de autorização/recibo foi validado com workspace sintético. O desktop ainda não foi aceito com provider real nem demonstrado manualmente pela janela.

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
| Escrita no workspace | `create_file`, `edit_file`, `create_directory`, `apply_patch`, `delete_path` | `write / workspace`; a tarefa apresenta permissão para a ação e caminho | `ToolOutcome` inclui diff/digest/estado do efeito; gravação e edição reais na tarefa registrada |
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

O worker projeta `ToolSystem.discover(agent_only=True)` para a janela. A conferência direta de `workspace_registry().discover(agent_only=True)` nesta build retornou 30 ferramentas:

- Leitura e inspeção: `read_file`, `list_files`, `read_file_range`, `search_files`, `inspect_project`, `workspace_info`, `git_status`, `git_diff`, `describe_tool`, `application_status`, `runtime_status`, `verify_file`, `system_install_status`.
- Escrita no workspace: `edit_file`, `create_file`, `create_directory`, `apply_patch`, `delete_path`.
- Execução, ambiente e instalação: `open_python_app`, `run_command`, `verify_script`, `verify_cli`, `verify_python_project`, `python_interpreters`, `python_environment`, `python_create_environment`, `python_install_dependencies`, `python_run`, `python_install_dependencies_online`, `install_system_packages`.

Não há ferramentas `browser_*` nem pesquisa externa no catálogo desktop. Esses fluxos continuam pela CLI/TUI.

Na branch integrada `integration/mist090-local`, `src/mist/desktop.py` registra `AgentTaskEngine` como segundo objeto QWebChannel (`agent`) e encerra o worker ao sair. `bridge.js` cria o transporte/painel somente após o DOM estar pronto; uma conversa vinculada a projeto obtém o `engineConversationId` persistente e `MistDesktop.activateProject()` do host antes de iniciar. O painel captura projeto, sessão, modelo selecionado e pasta canônica no começo do run; mudança posterior do projeto ativo não redireciona eventos, autorizações ou recibos. A pasta é escolhida por diálogo Qt nativo.

`start` mantém stdin aberto para decisão/cancelamento; `inspect` inicia uma consulta separada do recibo e nunca chama `dispatch` nem reproduz ações. O painel salva os vínculos do último run em `localStorage` e, na montagem seguinte, consulta `RunManager.inspect`; nunca tenta retomar/reexecutar uma operação. O fechamento do painel solicita cancelamento e fecha stdin; depois de 2,5 segundos o host pode encerrar o processo, então o efeito pode ficar desconhecido e deve ser consultado no RunStore após reabrir. A integração não altera o Engine de chat nem os scripts centrais `mist.js`/bootstrap; `v2.js` exporta a API de projeto já existente para uso do bridge, e o build inclui três estilos e seis scripts.

Validação no checkout integrado: `npm test --prefix atmosphere` passou; `python atmosphere/scripts/build.py --check` passou; os 14 testes de agente (Qt, protocolo JSONL, fluxo de ferramenta e integração do worker) e 7 testes de sessão desktop passaram com `PYTHONPATH=src`. O novo teste `test_desktop_agent_worker_integration.py` executa o worker, `Console → Orchestrator → ToolSystem → PolicyGate` e RunStore reais com um stub determinístico de `OllamaProvider`: negação deixa o arquivo inalterado; autorização grava `color=green`, usa `verify_file` e registra diff/recibo; cancelamento em autorização finaliza `cancelled`, e inspeção após “reabrir” retorna `automatic_replay=false` e a operação `not_executed`. Essa validação também encontrou e corrigiu a projeção genérica de cancelamentos como `failed` sem `run_id`, e o fechamento da conexão RunStore criada em consulta de recibo. O modelo é simulado e a resposta humana é enviada por um harness JSONL; o Tool System, filesystem, Policy Gate e RunStore são reais. Os testes Qt usam QProcess real, mas worker sintético. O wheel atualizado `neo_mist-0.9.0-py3-none-any.whl` está em `/tmp/mist-desktop-build-7faeaed/neo_mist-0.9.0-py3-none-any.whl`, SHA-256 `ec893649998c74edb2d03f2588badb8a640091759d8da40d5e1ebee918bc9103`; foi instalado em venv temporário e verificado pelo DOM smoke: `document.readyState=complete`, objetos `MistDesktop`, `MistDesktopAgent`, API e botão/painel Agente. FakeModel foi usado somente para abrir a UI e armazenamento temporário; nenhuma tarefa foi executada nesse smoke. A configuração carregada contém somente `fake-fast` e `fake-primary`; não há runtime Ollama/llama.cpp instalado ou ativo, e o agente recusa provedores simulados. Assim, o modelo não escolheu ferramenta neste ambiente e o aceite manual com modelo real continua pendente. A suíte Python completa também registra falhas nas avaliações de identidade e no bind HTTP loopback sob sandbox. `native-task.json` é evidência anterior de filesystem/runtime reais com decisões do modelo simuladas, não uma demonstração desta janela.

Commits isolados desta frente: `0162a43` worker/protocolo JSONL, `1d469ae` teste de autorização e edição verificável, `59d9557` validação de contexto ao inspecionar recibos após reabertura.

## Estado e próxima etapa

A ligação do host foi integrada e revisada pela Luna 1 nos commits `c964cb8`, `7da736e`, `86b21c0` e `7faeaed` na branch `integration/mist090-local`. O roteiro para executar deny/allow/cancel/close/reopen no pacote instalado está em `docs/agent-desktop-acceptance-runbook.md`. Falta disponibilizar um provider e modelo locais reais que sejam capazes de selecionar a ferramenta; sem eles, não é possível concluir a demonstração com inferência real. UI NEMOS (lista, busca, origem, correção) permanece no escopo da Luna 3; importação HTML e grafo ficam adiados.
