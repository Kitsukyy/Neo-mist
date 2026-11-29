---
title: Motor local
---


A janela Qt WebEngine carrega a Atmosphere empacotada. Cada envio abre um processo Python, com o histórico da conversa até a mensagem selecionada. Interromper encerra esse processo. O motor recebe texto com sensibilidade local. O modo desktop mantém a execução de ferramentas desativada.

O arquivo de configuração tem o mesmo contrato do motor da Mist. A pasta indicada em `--config-dir` contém `settings.json`, `constitution.json` e `personality.json`. Inicie com a configuração em `examples/local/settings.json`, adaptando o identificador ao modelo servido. A configuração inicial empacotada usa FakeModel.

O exemplo usa llama.cpp na porta local 18080 e o mecanismo de autenticação do adaptador da Mist. O servidor deve estar ativo, com a chave compartilhada em `/run/user/<uid>/mist-llamacpp.key` conforme o runtime da Mist. Para Ollama, configure o modelo com `provider: ollama`, `destination: ollama-local` e o identificador instalado em `model_id`. O adaptador usa a porta local 11434.

O aplicativo guarda os dados na pasta de dados de aplicação indicada pelo Qt. O perfil da janela mantém conversas, temas e rascunhos. O motor registra auditoria e identidade separadamente. A exportação de dados da Atmosphere cobre os registros da interface.
