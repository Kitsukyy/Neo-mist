# Proposta: execução real do agente na Atmosphere

**Estado:** worker, adaptador e chamada Qt conectados em uma worktree integrada isolada. O percurso foi exercitado na janela Qt instalada com Ollama/Qwen3 real em arquivos sintéticos: a negação preservou o arquivo e uma autorização aplicou a edição. O estado final do modelo permaneceu `stalled`/`failed` em razão de respostas repetidas ou argumentos fora do schema; a ação aplicada e seus recibos são verificáveis e não foram repetidos.

## Base examinada

**Base de integração atual:** branch `integration/mist090-local`, HEAD `fd9c6cb` (mais as alterações locais do worker/testes descritas abaixo), descendente da integração inicial `ceef7f8`. A árvore incorpora o motor de Luna 2, a identidade de sessão/projeto da Luna 2, o NEMOS da Luna 3 e o host revisado pela Luna 1. Contém `Orchestrator`, Tool System, Policy Gate, RunStore, `mist.desktop`, NEMOS e a ligação Qt da tarefa do agente.

**Base de comportamento auditada:** checkpoint de Terminal Experience `Terminal-Experience-1.0/workspace-te12/source` (Mist 0.6.73.dev0+te.13, 22/11/2026). Essa fonte é externa ao worktree e não tem Git; proveniência: `workspace-te12/SOURCE-MANIFEST-te13.json`, SHA-256 `50374e6f9bf27c1fc1e33f69f491942c0a7f37b344a418b1d9632cb952f114d9`.

O desktop atual carrega a Atmosphere HTML e registra `AgentTaskEngine` como segundo objeto QWebChannel `agent`; a API do chat permanece em `engine`. O painel de tarefa chama o worker real e usa as ferramentas habilitadas do motor. Antes dessa integração, o HTML não encaminhava tarefas do agente. Em ambos os estados, controles de permissão, planejamento, meta e anexos da composição não criam concessões no motor; cada autorização da tarefa vai ao Policy Gate.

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

`start` mantém stdin aberto para decisão/cancelamento; `inspect` inicia uma consulta separada do recibo e nunca chama `dispatch` nem reproduz ações. O painel salva os vínculos do último run em `localStorage` e, na montagem seguinte, consulta `RunManager.inspect`; nunca tenta retomar/reexecutar uma operação. Ocultar/reexibir o painel não cancela o run. Fechar a janela solicita cancelamento cooperativo e fecha stdin; depois de 2,5 segundos o host pode encerrar o processo, então um efeito pode ficar desconhecido e deve ser consultado no RunStore após reabrir. A integração não altera o Engine de chat nem os scripts centrais `mist.js`/bootstrap; `v2.js` exporta a API de projeto já existente para uso do bridge, e o build inclui três estilos e seis scripts.

Validação automatizada no checkout integrado: `npm test --prefix atmosphere` passou; `python atmosphere/scripts/build.py --check` passou; 16 testes de agente (Qt, protocolo JSONL, fluxo de ferramenta e integração QProcess/worker) e 7 testes de sessão desktop passaram com `PYTHONPATH=src`. A integração usa `Console → Orchestrator → ToolSystem → PolicyGate` e RunStore reais; testes determinísticos substituem só o provider e mantêm filesystem, política e recibos reais. A autorização sem prévia agora apresenta a descrição registrada da ferramenta, e um teste cobre essa projeção.

Aceite de janela com provider real (29/11/2026; estado XDG e workspace em `/tmp/mist-agent-ui`): o Qwen3 1.7B selecionou ferramentas reais. No run `7cd1463f-658a-422a-8342-42466acc3848`, `edit_file` em `deny.txt` foi negado (`permission_denied`, operação `not_executed`) e os bytes continuaram `color=blue`. No run `1523dd12-e986-4999-aac3-8fd50dbe9e5b`, `edit_file` em `allow.txt` recebeu autorização, aplicou o diff e deixou `color=green` (SHA-256 `df1c303bd3548a0238b96abfa73e9e24e104d50ccea3a1a92630545f6e51f083`). A verificação do run não completou: o modelo repetiu `read_file` e enviou `content` a ferramentas que só aceitam `expected_text`; o motor encerrou `stalled` sem repetir a edição. Uma execução separada do worker real (run `0782940e-9d16-4db4-a409-b0229819ed5f`) registrou `read_file`, `edit_file` e `verify_file` com sucesso e digest confirmado, mas também terminou `stalled` por `unchanged_attempt`. Qwen3 4B foi testado em arquivo novo e retornou `INVALID_RESPONSE` antes de qualquer operação.

Fechamento/reabertura da janela Qt: run `9e377da1-f164-404d-b32e-65ee608d385b` foi fechado pelo host enquanto `read_file` aguardava autorização. O motor registrou `cancelled`; o recibo `b621db9f-2d8b-4ce8-91cb-1594808583b7` ficou `not_executed`, `effect_state=none`. Na janela reaberta, com o mesmo perfil, projeto e workspace, a inspeção apresentou `automatic_replay=false` e `resume_decision=inspect_only`; nenhuma ferramenta foi chamada de novo. Os testes QProcess também cobrem cancelamento solicitado e encerramento de worker em autorização pendente. A edição autorizada da janela não foi repetida. Harnesses e capturas: `/tmp/mist-agent-ui/run_window_accept.py`, `/tmp/mist-agent-ui/close_window_pending_auth.py`, `/tmp/mist-agent-ui/reopen_inspect_window.py`, `/tmp/mist-agent-ui/agent-window-result.png` e `/tmp/mist-agent-ui/agent-window-reopened-inspection.png`. As decisões foram automatizadas pela interface Qt/DOM; não são capturas de sessão manual.

Commits isolados desta frente: `0162a43` worker/protocolo JSONL, `1d469ae` teste de autorização e edição verificável, `59d9557` validação de contexto ao inspecionar recibos após reabertura.

## Estado e próxima etapa

A ligação do host foi integrada e revisada pela Luna 1 nos commits `c964cb8`, `7da736e`, `86b21c0` e `7faeaed` na branch `integration/mist090-local`; os acréscimos desta rodada estão commitados em `fe8b1df` e `81870e1`. Ainda falta uma conclusão `completed` com provider real. A troca de projeto foi verificada no teste de componente do painel (`agent-task-panel.test.cjs`): o contexto passa de A para B durante autorização pendente, enquanto autorização, recibo e inspeção continuam em A. Essa troca de projeto foi coberta no painel automatizado, não na janela com modelo real. UI NEMOS (lista, busca, origem, correção) permanece no escopo da Luna 3; importação HTML e grafo ficam adiados.
