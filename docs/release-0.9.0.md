---
title: Versão 0.9.0
---


A Atmosphere ganhou uma janela desktop. O chat usa o motor local da Mist, respeita o modelo selecionado e pode ser interrompido. A interface preserva rascunhos para exportação quando o navegador bloqueia a gravação.

Esta candidata inclui o simulador offline e adaptadores para modelos locais. Os pesos são fornecidos pelo usuário. A validação de lançamento inclui instalação do pacote, conversa pela janela e verificação dos recursos visuais. A GPU e a inferência com pesos reais precisam de validação em um host com o provedor ativo.

Com o backend NEMOS habilitado, a aba Memórias oferece quatro operações sobre registros autorizados pelo motor: listagem no escopo do perfil e projeto ativos, busca na lista carregada, consulta de origem e versões no inspetor e correção de registros compatíveis com controle de revisão. Uma troca de projeto atualiza a consulta e o inspetor. Conflitos preservam o texto digitado e exigem recarregar a revisão atual antes de tentar novamente.

Importação de dados do HTML e integração do grafo com o NEMOS não fazem parte dos critérios de aceite da 0.9.0. O grafo permanece uma visualização dos dados locais da interface. Para continuar acessando/exportando notas e trechos antigos, abra o HTML original no mesmo perfil de navegador e use **Configurações → Dados → Cópia completa → Baixar backup**; trechos também podem ser exportados em **Trechos guardados → Baixar JSON**. Veja o [contrato desktop e roteiro de aceitação NEMOS](desktop-nemos-acceptance-0.9.md).
