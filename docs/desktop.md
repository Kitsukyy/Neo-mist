---
title: Motor local
---


A janela Qt usa QtWebEngine (Chromium embutido) para renderizar a Atmosphere empacotada; a GUI não é composta de widgets Qt nativos. `QWebChannel` liga a página ao host Python. Os pedidos de memória e chat entram numa fila FIFO e um worker Python por vez restaura perfil, conversa, projeto, histórico e contexto pelo `SessionStore` antes de chamar `app.handle`. Isso respeita o bloqueio exclusivo do armazenamento NEMOS; conversas separadas ficam isoladas enquanto aguardam atendimento. Interromper remove o pedido da fila ou encerra o worker ativo; no fechamento da janela, a fila é descartada e o worker ativo encerrado. Após fechamento inesperado, o turno pendente aparece como interrompido e exige ação manual para continuar. Ferramentas continuam desativadas.

O arquivo de configuração tem o mesmo contrato do motor da Mist. A pasta indicada em `--config-dir` contém `settings.json`, `constitution.json` e `personality.json`. `examples/desktop` combina Ollama com modelos externos NVIDIA. O destino NIM só é habilitado com `--allow-nvidia-nim` e escolha explícita no seletor; seleção de um modelo externo envia a conversa e o contexto que a política permite à NVIDIA. A falha do Ollama nunca troca a rota para NIM. Os resultados incluem a marcação `simulated` para distinguir simulações de inferência real.

Para llama.cpp, configure `provider: llamacpp`, `destination: llamacpp-local` e o modelo/porta locais. Para Ollama, use `provider: ollama`, `destination: ollama-local`, o identificador instalado em `model_id` e `local_ollama_port` (11434 por padrão). O seletor inclui a opção Nemotron Lightning de menor latência para comparação no cenário do usuário; uma medição local curta registrou 3,4 s nesta build, sem garantia de desempenho futuro.

O aplicativo guarda os dados na pasta de dados de aplicação indicada pelo Qt. O perfil da janela mantém conversas, temas e rascunhos. O motor registra auditoria e identidade separadamente. A exportação de dados da Atmosphere cobre os registros da interface.
