---
title: Versão 0.9.0
---


A Atmosphere ganhou uma janela desktop. O chat usa o motor local da Mist, restaura conversa/perfil/projeto/histórico, respeita o modelo selecionado e pode ser interrompido. Turnos que estavam pendentes após fechamento inesperado são identificados como interrompidos e só continuam após ação explícita.

O simulador offline é identificado nas respostas. Ollama é um destino local. NVIDIA NIM é um destino externo separado, habilitado somente por `--allow-nvidia-nim` e seleção explícita no seletor; não há fallback entre provedores. A configuração de exemplo oferece Kimi K3.1 Pro, Nemotron 3.5 Super e Nemotron 3.5 Lightning 30B A3B. Lightning prioriza latência; a qualidade deve ser avaliada no cenário do usuário. A chave NVIDIA vem do perfil seguro local e não é incluída na configuração, auditoria ou pacote.

Com o backend NEMOS habilitado, a aba Memórias oferece quatro operações sobre registros autorizados pelo motor, incluindo declarações e preferências nativas da Mist: `list` pagina o perfil e projeto ativos; `search` consulta os registros autorizados nesse escopo; `inspect` mostra origem e versões; e `correct` altera registros compatíveis com controle de revisão. Uma troca de projeto atualiza lista, busca e inspetor. Conflitos preservam o texto digitado, bloqueiam novo envio e permitem recarregar a revisão atual antes de tentar novamente.

Importação de dados do HTML e integração do grafo com o NEMOS não fazem parte dos critérios de aceite da 0.9.0. O grafo permanece uma visualização dos dados locais da interface.

O contrato de integração e a amostra real estão em [desktop-host-contract-0.9.md](desktop-host-contract-0.9.md) e [desktop-real-run-0.9.0.md](desktop-real-run-0.9.0.md). As quatro operações da aba Memórias são `list`, `search`, `inspect` e `correct` sob as políticas de perfil/projeto do NEMOS.
