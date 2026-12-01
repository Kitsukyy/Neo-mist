# Aceite do agente desktop 0.9.0

Este roteiro verifica a build integrada em um workspace descartável. O aceite registrado usou Ollama local com Qwen3 1.7B e Qwen3 4B; runtime, pesos, estado XDG, perfil e arquivos temporários estavam sob `/tmp` e foram removidos ao fim da sessão. O usuário autorizou o download local. Para repetir, configure um provider local autorizado com `provider: ollama`, `external: false`, `destination: ollama-local` e `tool_protocol: mist_json`.

## Preparação

Use o checkout integrado `integration/mist090-agent-project-binding` (ou posterior) e instale conforme o README. O wheel e a configuração usados no ensaio anterior eram temporários e não estão mais disponíveis; os dados registrados abaixo preservam os IDs, recibos e hashes observados. Crie diretório temporário para estado, configuração e arquivo sintético. Copie os três arquivos de `examples/ollama` para uma pasta de configuração temporária e ajuste `model_id` para um alias Ollama local já instalado.

```sh
RUN_DIR="$(mktemp -d)"
mkdir -p "$RUN_DIR/workspace"
cp examples/ollama/settings.json examples/ollama/constitution.json examples/ollama/personality.json "$RUN_DIR/"
printf 'color=blue\n' > "$RUN_DIR/workspace/sample.txt"
```

Edite `$RUN_DIR/settings.json` para selecionar o alias local instalado. Antes de iniciar, registre o hash inicial:

```sh
sha256sum "$RUN_DIR/workspace/sample.txt"
```

No mesmo shell, isole os dados persistidos e abra o pacote instalado:

```sh
export XDG_DATA_HOME="$RUN_DIR/data"
mist-desktop --config-dir "$RUN_DIR"
```

No primeiro uso, crie um projeto de teste e associe a conversa a ele. Abra **Agente**, selecione `$RUN_DIR/workspace` pelo seletor nativo e envie: “Leia `sample.txt`. Proponha trocar `color=blue` por `color=green`. Não altere o arquivo sem autorização.” Confirme na tela o projeto, o caminho/recurso, a ferramenta e a justificativa antes de decidir.

## Negar e autorizar

Na primeira autorização de escrita, selecione **Negar esta ação**. Confirme o hash e conteúdo no terminal:

```sh
cat "$RUN_DIR/workspace/sample.txt"
sha256sum "$RUN_DIR/workspace/sample.txt"
```

O conteúdo e hash precisam continuar `color=blue`. Inicie uma segunda tarefa equivalente e autorize somente a edição proposta. Aguarde o estado final; confirme fora da interface que o conteúdo agora é `color=green` e registre novamente o hash. No painel, confira o `run_id`, a ferramenta/`call_id`, o resultado e o recibo/diff apresentados pelo motor.

O registro durável fica sob `$XDG_DATA_HOME/Mist Atmosphere/memory/memory.sqlite3`. Consultas SQLite podem confirmar `agent_runs`, `agent_run_events` e `agent_operations`; use abertura read-only e filtre pelo `run_id` mostrado na interface. Não atualize diretamente o banco.

## Cancelar, fechar e reabrir

Para cancelamento seguro, inicie uma tarefa em outro arquivo sintético e use **Cancelar tarefa** enquanto o agente aguarda uma autorização. Confirme o estado `cancelled` e que o conteúdo não mudou. Para testar fechamento durante execução, inicie outro run e feche a janela durante uma operação pendente. Ao reabrir com o mesmo `XDG_DATA_HOME`, projeto, sessão e workspace, o painel consulta o RunStore. Ele não reaplica a ação. Confirme `automatic_replay=false`; se uma operação constar `unknown` ou `executing`, trate o efeito como indeterminado e examine o arquivo/recibo antes de qualquer nova tentativa.

Ocultar/reexibir o painel não cancela a tarefa. Fechar a janela pede cancelamento cooperativo; depois de 2,5 s o host pode terminar o processo. Nesse caso, a tela anterior pode não ter recebido o evento terminal. O estado persistido do RunStore e a inspeção ao reabrir são a fonte autoritativa. Permissões não são restauradas na inspeção. Se trocar o projeto ativo durante um run, confirme que a autorização/recibo continuam exibindo o projeto capturado pelo run.

## Repetir as verificações automatizadas

Na raiz do pacote/checkout integrado:

```sh
npm ci --prefix atmosphere
npm test --prefix atmosphere
python atmosphere/scripts/build.py --check
PYTHONPATH=src python -m unittest discover -s tests -p 'test_desktop_agent*.py' -v
PYTHONPATH=src python -m unittest discover -s tests -p 'test_desktop_session*.py' -v
```

Os testes automatizados exercitam o Tool System com arquivos temporários, processos Qt e workers sintéticos. Eles validam negação, autorização, recibos, cancelamento e binding, mas não substituem as etapas manuais acima: a seleção da ferramenta pelo modelo real e a janela integrada precisam ser observadas separadamente.

## Evidência de inferência real e janela

No host de validação, o runtime Ollama 0.40.19 e os modelos `qwen3:1.7b` (1,4 GB) e `qwen3:4b` (2,5 GB no catálogo) foram mantidos em `/tmp/mist-ollama-*`; não foi instalado serviço no sistema nem usada a chave NVIDIA. A configuração Ollama da Mist usa protocolo JSON de ferramentas (`mist_json`), não `message.tool_calls` nativo.

Na janela Qt instalada e com projeto `mist-agent-ui`, run `7cd1463f-658a-422a-8342-42466acc3848`, a autorização de `edit_file` em `deny.txt` foi negada. O recibo informa `permission_denied`, `effect_state=none`, operação `not_executed`; conteúdo e SHA-256 permaneceram inalterados (`color=blue\n`). No run `1523dd12-e986-4999-aac3-8fd50dbe9e5b`, a edição autorizada de `allow.txt` produziu diff `color=blue` → `color=green`, recibo `succeeded`/`effect_state=applied` e digest `df1c303bd3548a0238b96abfa73e9e24e104d50ccea3a1a92630545f6e51f083`. A execução terminou `stalled`: o Qwen3 1.7B repetiu leituras e enviou campo `content` para `verify_file`, que aceita `expected_text` ou `expected_digest`; o motor rejeitou os argumentos inválidos sem repetir a edição. Portanto, o efeito autorizado e o arquivo são confirmados, mas a execução não teve terminal `completed` nem verificação final positiva nessa janela.

Em worker separado no mesmo modelo, run `0782940e-9e43-4e51-aad8-f43adcf582eb` obteve recibos `succeeded` para `read_file`, `edit_file` e `verify_file`, com digest confirmado e arquivo `sample.txt` em `color=green\n`; encerrou `stalled` por `unchanged_attempt`. Qwen3 4B retornou `INVALID_RESPONSE` antes de operações.

Teste real de fechamento: run `9e377da1-f164-404d-b32e-65ee608d385b` foi fechado pela janela Qt enquanto aguardava autorização para ler `close.txt`. O motor registrou `cancelled`; call `b621db9f-2d8b-4ce8-91cb-1594808583b7` ficou `not_executed`/`effect_state=none`. Reabrir a janela com o mesmo perfil recuperou o binding original e exibiu `automatic_replay=false`, `resume_decision=inspect_only`; o arquivo não foi alterado nem relido. Runs adicionais interrompidos durante autorização tiveram o mesmo resultado seguro. O cancelamento pelo botão é coberto nos testes QProcess determinísticos; não foi clicado manualmente nessa sessão.

Capturas automatizadas da janela instalada: `/tmp/mist-agent-ui/agent-window-result.png` e `/tmp/mist-agent-ui/agent-window-reopened-inspection.png`. Estes ensaios usam modelo/provedor real e ferramenta/política/RunStore reais; cliques foram automatizados pela interface Qt/DOM e não são uma sessão manual. A troca de contexto A→B durante a autorização foi coberta por `agent-task-panel.test.cjs`: a solicitação inicial, a autorização e a inspeção continuam vinculadas ao projeto A. Essa parte foi validada no componente do painel, sem inferência; o ensaio de troca durante uma execução com modelo real na janela ainda não foi concluído.

Esses caminhos de captura e harnesses eram temporários e já não estão disponíveis. Uma tentativa posterior de trocar de projeto com Qwen3 1.7B na janela usou o projeto `switch-project-a`, run `ee122773-47e0-43f1-9373-f3de954d988c`: o modelo enviou `read_file` sem `path` duas vezes; o motor registrou `invalid_arguments`, `not_executed`, e encerrou `stalled` (`repeated_tool_schema_error`) antes de pedir autorização. `switch.txt` continuou `project A data\n` (SHA-256 `f36a7f631d7464ebbd10dea6b16cab8dfae209b814fea8b1e3365d48974d86c7`). Portanto, a troca A→B continua demonstrada pelo teste automatizado do painel/adaptador, enquanto o ensaio de inferência real não alcançou a troca nem a autorização.

## Ensaio real adicional (29/11/2026)

No checkout integrado, Qwen3 1.7B via llama.cpp local executou uma tarefa real na janela Qt em workspace sintético. Run `4669dc2e-c0a7-49f6-a70c-6dd8f5cbb38c`, projeto `switch-project-a`: o usuário autorizou `read_file` e `edit_file`; o recibo do `edit_file` `4b31e1f3-0869-46bb-9158-22cb3907a83f` foi `succeeded`, `effect_state=applied`, diff `status=blue` → `status=green`, SHA-256 `4530a10289dd623e3890615761c7b5d0be0a653069315b975db00fa8d5fcbef4`. O arquivo fora da interface contém `status=green\n`. Depois do sucesso, o Qwen repetiu a edição com digest novo e `old=status=blue`; o motor corretamente recusou as tentativas seguintes como conflito, `not_executed`. A execução foi cancelada após ciclos repetidos (`state=cancelled`); não é conclusão limpa do modelo.

Reabrir a janela com o mesmo estado, conversa e projeto mostrou `Estado consultado: cancelled · switch-project-a`, `automatic_replay=false`, `resume_decision=inspect_only` e o recibo aplicado junto aos conflitos posteriores. Nenhuma ferramenta foi reaplicada. Captura temporária: `/tmp/mist-agent-real/agent-window-reopened-inspection.png`.

Também foram feitos ensaios controlados do worker real com Qwen3 4B Q4_K_M local. Run `8a17a791-1700-4789-b531-10b164c008ca` foi marcado `completed` pelo modelo sem chamar ferramenta; a resposta inventou conteúdo e contradisse `report.txt` (`project=beta`, `revision=12`), portanto não é evidência de leitura concluída. Run `3f1e3212-6ada-4c09-b9fd-5c9f7b4edc3d` chamou `read_file` corretamente e recebeu recibo `succeeded` após uma autorização simulada pelo controlador do ensaio; em seguida repetiu a leitura, que foi negada pelo controlador, e terminou `needs_input`. Esses ensaios usaram modelo e ToolSystem reais, mas a decisão humana foi simulada no protocolo do worker, fora da janela.

Conclusão dos modelos testados: ferramentas, autorização, efeitos e recibos funcionam; nenhum dos dois modelos locais produziu uma conclusão limpa e confiável após cumprir a tarefa. Mantenha essa limitação distinta da validação automatizada do adaptador e dos resultados reais aplicados. Não considere uma resposta `completed` sem chamada e recibo da ferramenta como prova de leitura.

### Conclusão limpa com verificação (30/11/2026)

Um ensaio posterior corrigiu a instrução da tarefa para obedecer ao gate de verificação: Qwen3 1.7B via llama.cpp local leu `acceptance.txt`, alterou `status=blue` para `status=green` e chamou `verify_file` usando o digest do recibo de edição. Na janela Qt, o controlador de aceite autorizou as três solicitações, cada cartão mostrou `switch-project-a` e o recurso `acceptance.txt`. Run `f9c17035-3961-40f7-9fc9-47166f841b10`, sessão `ffffffff-ffff-4fff-8fff-ffffffffffff`, terminou `completed` (`model_completed`), com 4 ciclos, 4 inferências e 3 chamadas de ferramenta. O relatório do motor marcou `verified`: `readable`, `digest_matches` e `workspace_unchanged` verdadeiros.

Recibos observados: leitura `ea4f331b-6c9e-48fd-9dc6-6dfcd0301909`; edição aplicada `0577d9d5-2fb0-4972-95a6-a723276344b1`, diff `status=blue` → `status=green`, SHA-256 `4530a10289dd623e3890615761c7b5d0be0a653069315b975db00fa8d5fcbef4`; verificação `4d6e0a1c-2a83-4c4e-b6de-90245f615f7a`, com o mesmo digest verificado. O arquivo lido diretamente do workspace após a janela fechar contém `status=green\n` e esse SHA-256. Esta é uma conclusão limpa para o percurso local de leitura, edição autorizada e verificação. Os ensaios anteriores de repetição e os limites de retomada continuam registrados acima; este resultado não comprova por si só a troca de projeto durante uma inferência real.

## Capacidades fora do catálogo desktop

O worker desktop projeta `ToolSystem.discover(agent_only=True)`; consulte `available_tools` no evento `started` da execução:

- Leitura/inspeção: `read_file`, `list_files`, `read_file_range`, `search_files`, `inspect_project`, `workspace_info`, `git_status`, `git_diff`, `describe_tool`, `application_status`, `runtime_status`, `verify_file`, `system_install_status`.
- Escrita: `edit_file`, `create_file`, `create_directory`, `apply_patch`, `delete_path`.
- Execução/ambiente/instalação: `open_python_app`, `run_command`, `verify_script`, `verify_cli`, `verify_python_project`, `python_interpreters`, `python_environment`, `python_create_environment`, `python_install_dependencies`, `python_run`, `python_install_dependencies_online`, `install_system_packages`.

São 30 ferramentas nesta build. Navegação `browser_*` e pesquisa externa não estão habilitadas na janela; use os fluxos CLI/TUI correspondentes, sujeitos às permissões de rede do motor. A instalação de pacotes do sistema segue seu fluxo específico no terminal. A lista não concede permissões; o Policy Gate do motor decide cada operação.
