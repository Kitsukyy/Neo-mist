---
title: Versão 0.9.0
---


A Atmosphere ganhou uma janela desktop. O chat usa o motor local da Mist, respeita o modelo selecionado e pode ser interrompido. A interface preserva rascunhos para exportação quando o navegador bloqueia a gravação.

Esta candidata inclui o simulador offline e adaptadores para modelos locais. Os pesos são fornecidos pelo usuário. A validação de lançamento inclui instalação do pacote, conversa pela janela e verificação dos recursos visuais. A GPU e a inferência com pesos reais precisam de validação em um host com o provedor ativo.

Status desta candidata: chat, retomada de projeto e revisão NEMOS foram exercitados com Qwen3 1.7B local. A tarefa do agente aplicou e verificou a edição autorizada, mas o modelo repetiu uma chamada depois da verificação e o motor encerrou como `stalled`. Não publicar `v0.9.0` até que esse percurso termine como `completed`.

Com o backend NEMOS habilitado, a aba Memórias oferece quatro operações sobre registros autorizados pelo motor, incluindo declarações e preferências nativas da Mist: `list` pagina o perfil e projeto ativos; `search` consulta os registros autorizados nesse escopo; `inspect` mostra origem e versões; e `correct` altera registros compatíveis com controle de revisão. Uma troca de projeto atualiza lista, busca e inspetor. Conflitos preservam o texto digitado, bloqueiam novo envio e permitem recarregar a revisão atual antes de tentar novamente.

Importação de dados do HTML e integração do grafo com o NEMOS não fazem parte dos critérios de aceite da 0.9.0. O grafo permanece uma visualização dos dados locais da interface.
