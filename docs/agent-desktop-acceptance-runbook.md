# Aceite do agente desktop 0.9.0

Este roteiro verifica a build instalada em um workspace descartável. Ele requer um provider local real que já esteja instalado e um modelo capaz de seguir instruções de ferramentas. A configuração default contém apenas FakeModel e o agente a recusa. Não baixe pesos nem altere o perfil habitual para executar o aceite.

## Preparação

Instale a build integrada conforme o README e confirme que o checkout/pacote inclui o commit `7faeaed` ou posterior. Também é possível repetir a instalação do wheel entregue: `/tmp/mist-desktop-build-7faeaed/neo_mist-0.9.0-py3-none-any.whl` (SHA-256 `ec893649998c74edb2d03f2588badb8a640091759d8da40d5e1ebee918bc9103`). O smoke deste wheel confirmou que a janela carrega o painel, mas usou FakeModel apenas para abrir a UI e não executou tarefa. Crie um diretório temporário para estado, configuração e arquivo sintético. Copie os três arquivos de `examples/ollama` para uma pasta de configuração temporária e atualize somente o `model_id` para um alias já instalado no Ollama. Mantenha `provider: ollama`, `external: false` e `destination: ollama-local`. Não use configuração NVIDIA: o desktop aceita apenas modelos locais.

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

O host pede cancelamento cooperativo ao fechar; depois de 2,5 s pode terminar o processo. Nesse caso, a tela anterior pode não ter recebido o evento terminal. O estado persistido do RunStore e a inspeção ao reabrir são a fonte autoritativa. Permissões não são restauradas na inspeção. Se trocar o projeto ativo durante um run, confirme que a autorização/recibo continuam exibindo o projeto capturado pelo run.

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

## Capacidades fora do catálogo desktop

O worker desktop projeta `ToolSystem.discover(agent_only=True)`; consulte `available_tools` no evento `started` da execução:

- Leitura/inspeção: `read_file`, `list_files`, `read_file_range`, `search_files`, `inspect_project`, `workspace_info`, `git_status`, `git_diff`, `describe_tool`, `application_status`, `runtime_status`, `verify_file`, `system_install_status`.
- Escrita: `edit_file`, `create_file`, `create_directory`, `apply_patch`, `delete_path`.
- Execução/ambiente/instalação: `open_python_app`, `run_command`, `verify_script`, `verify_cli`, `verify_python_project`, `python_interpreters`, `python_environment`, `python_create_environment`, `python_install_dependencies`, `python_run`, `python_install_dependencies_online`, `install_system_packages`.

São 30 ferramentas nesta build. Navegação `browser_*` e pesquisa externa não estão habilitadas na janela; use os fluxos CLI/TUI correspondentes, sujeitos às permissões de rede do motor. A instalação de pacotes do sistema segue seu fluxo específico no terminal. A lista não concede permissões; o Policy Gate do motor decide cada operação.
