---
title: Versão 0.9.0
---


A Atmosphere ganhou uma janela desktop. O chat usa o motor da Mist, respeita o modelo selecionado e pode ser interrompido. O NVIDIA NIM fica disponível com opt-in explícito (`--allow-external`); a credencial permanece fora da interface. A interface preserva rascunhos para exportação quando o navegador bloqueia a gravação.

Esta candidata inclui o simulador offline e adaptadores para modelos locais. Os pesos são fornecidos pelo usuário. A validação de lançamento inclui instalação do pacote, conversa pela janela e verificação dos recursos visuais. A GPU e a inferência com pesos reais precisam de validação em um host com o provedor ativo.

Status desta candidata: o wheel-base teve conversa/sessão, retomada de projeto e recuperação NEMOS com escopo externo explícito aprovadas. O wheel Dia 2 inclui perfil NVIDIA instalável e alias `nvidia-lightning`; os testes do instalador passaram, mas a nova chamada NIM de conversa expirou. O agente ainda não termina como `completed` (`stalled/repeated_outcome` ou `needs_input/share_denied`). Qt visual, primeira abertura e exportação pela UI continuam pendentes. Não publicar `v0.9.0` até que todos os percursos e verificações pendentes passem.

Com o backend NEMOS habilitado, a aba Memórias oferece quatro operações sobre registros autorizados pelo motor, incluindo declarações e preferências nativas da Mist: `list` pagina o perfil e projeto ativos; `search` consulta os registros autorizados nesse escopo; `inspect` mostra origem e versões; e `correct` altera registros compatíveis com controle de revisão. Uma troca de projeto atualiza lista, busca e inspetor. Conflitos preservam o texto digitado, bloqueiam novo envio e permitem recarregar a revisão atual antes de tentar novamente.

Importação de dados do HTML e integração do grafo com o NEMOS não fazem parte dos critérios de aceite da 0.9.0. O grafo permanece uma visualização dos dados locais da interface.
