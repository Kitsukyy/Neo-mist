---
title: Versão 0.9.0
---


A Atmosphere ganhou uma janela desktop. O chat usa o motor da Mist, respeita o modelo selecionado e pode ser interrompido. O NVIDIA NIM fica disponível com opt-in explícito (`--allow-external`); a credencial permanece fora da interface. A interface preserva rascunhos para exportação quando o navegador bloqueia a gravação.

Esta candidata inclui o simulador offline e adaptadores para modelos locais. Os pesos são fornecidos pelo usuário. A validação de lançamento inclui instalação do pacote, conversa pela janela e verificação dos recursos visuais. A GPU e a inferência com pesos reais precisam de validação em um host com o provedor ativo.

Status desta candidata: chat e retomada de projeto passaram com NVIDIA NIM; consulta/correção NEMOS persistiu no motor e foi usada em turno posterior com consentimento no perfil de teste. O smoke visual NEMOS abortou no início do Qt sob pressão de memória. A tarefa do agente não concluiu (`needs_input`/`INVALID_RESPONSE` ou `PROVIDER_UNAVAILABLE`). Não publicar `v0.9.0` até que o agente termine como `completed` e as verificações pendentes estejam concluídas.

Com o backend NEMOS habilitado, a aba Memórias oferece quatro operações sobre registros autorizados pelo motor, incluindo declarações e preferências nativas da Mist: `list` pagina o perfil e projeto ativos; `search` consulta os registros autorizados nesse escopo; `inspect` mostra origem e versões; e `correct` altera registros compatíveis com controle de revisão. Uma troca de projeto atualiza lista, busca e inspetor. Conflitos preservam o texto digitado, bloqueiam novo envio e permitem recarregar a revisão atual antes de tentar novamente.

Importação de dados do HTML e integração do grafo com o NEMOS não fazem parte dos critérios de aceite da 0.9.0. O grafo permanece uma visualização dos dados locais da interface.
