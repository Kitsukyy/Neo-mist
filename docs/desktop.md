---
title: Motor local
---


A janela Qt WebEngine carrega a Atmosphere empacotada. Cada envio comum abre um processo Python, com o histórico da conversa até a mensagem selecionada. Interromper encerra esse processo. O motor recebe texto com sensibilidade local.

Uma tarefa do agente é uma ação explícita separada de uma mensagem comum. Exige uma conversa associada a um projeto e uma pasta selecionada no diálogo nativo. O motor usa o modelo configurado, o Orchestrator, o Tool System e o Policy Gate existentes. A interface não concede acesso: cada ação sujeita a autorização aguarda uma decisão do usuário. Resultado e recibo vêm do RunStore. Ao fechar a janela, o host pede cancelamento; se o processo tiver efeito indeterminado, consulte o recibo após reabrir antes de considerar outra tentativa. A janela não oferece ferramentas de navegador.

O arquivo de configuração tem o mesmo contrato do motor da Mist. A pasta indicada em `--config-dir` contém `settings.json`, `constitution.json` e `personality.json`. A configuração inicial empacotada usa FakeModel para conferir a interface; tarefas do agente recusam provedores simulados. Para execução real, use um provider local configurado, por exemplo Ollama (`provider: ollama`, `destination: ollama-local`, `model_id` correspondente ao modelo instalado) ou llama.cpp pelo runtime local da Mist. O modelo precisa estar disponível no seletor e seguir instruções de ferramenta; o exemplo Ollama mostra a estrutura da configuração, não certifica capacidade de uso de ferramentas.

O exemplo usa llama.cpp na porta local 18080 e o mecanismo de autenticação do adaptador da Mist. O servidor deve estar ativo, com a chave compartilhada em `/run/user/<uid>/mist-llamacpp.key` conforme o runtime da Mist. Para Ollama, configure o modelo com `provider: ollama`, `destination: ollama-local` e o identificador instalado em `model_id`. O adaptador usa a porta local 11434.

O aplicativo guarda os dados na pasta de dados de aplicação indicada pelo Qt. O perfil da janela mantém conversas, temas e rascunhos. O motor registra auditoria, identidade, sessões e recibos nessa área. A exportação de dados da Atmosphere cobre os registros da interface, não substitui o RunStore.

Para repetir o fluxo com um modelo local já instalado e dados temporários, siga [o roteiro de aceite do agente desktop](agent-desktop-acceptance-runbook.md).
