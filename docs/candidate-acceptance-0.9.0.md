# Aceite local da Mist 0.9.0 em 30/11/2026

O wheel foi instalado fora do checkout e validado em perfis descartáveis com o Qt offscreen. Os testes que exigiram inferência usaram NVIDIA NIM real. Os demais usaram registros sintéticos criados diretamente no motor. As autorizações do agente foram exercitadas com cliques automatizados no painel da janela.

- Commit de código usado para gerar o wheel `d9a052abc42b9b5cad4883179d99e552f1d5cb54`.
- Base do PR #2 `309df671c44ea402ba7af258e485483a7ade8041`.
- Wheel `neo_mist-0.9.0-py3-none-any.whl`.
- SHA-256 `b2f6880d9747bd8c54fa7371fc01539ba76fc1ba94f244d943a0c5e08387c6ea`.
- Patch `mist-0.9.0-d9a052a.mbox`, verificado contra a base do PR.

| Percurso | Resultado no mesmo wheel |
|---|---|
| Chat Qt com Nemotron 3.5 Lightning | Turnos relacionados retornaram 13 e 15. A conversa B respondeu ao seu marcador. A janela voltou a A e o motor persistiu sessões separadas, com quatro e duas mensagens. |
| Retomada e memória por projeto | Nemotron Lightning retomou a sessão de teste de A e recuperou PINE-731, revisão 2. O contexto externo incluiu o valor corrigido e excluiu tanto o anterior quanto o registro de B. O perfil sintético tinha consentimento para esse escopo. |
| Memórias Qt | Lista, busca, origem, correção e troca A/B. Duas inicializações confirmaram a revisão persistida. A suíte de DOM cobriu também conflito CAS e preservação do rascunho. |
| Agente Qt com Nemotron 3.5 Super VL | Leitura, edição autorizada e verificação do arquivo sintético, com estado `completed/verified`, run `df89c80c-e52a-49ff-a5cd-636640fd273f`. O arquivo foi conferido fora da janela. |
| Agente Qt com recusa | O run `d48ae799-c303-40b1-a983-27b17d7ef4a8` registrou `permission_denied` e o arquivo sintético ficou intacto. |
| Troca de projeto durante autorização | O teste abriu B com a edição de A aguardando autorização. O cartão continuou vinculado a A. O run `1c04a3b7-25bb-4659-86da-8c67a88fc478` concluiu e verificou o arquivo original. |
| Primeira abertura e exportação | A janela abriu com perfil limpo sem provedor externo, sem inferência. A interface exportou um backup JSON válido. Os controles de prévia do compositor estavam identificados no texto e no rótulo acessível. |
| Regressão local e pacote | Suíte JavaScript da Atmosphere, verificação da distribuição, integridade ZIP e checksum passaram. |

A correção impede a aba Memórias fechada de abrir um worker em segundo plano quando muda o projeto. Essa consulta concorria com o worker do agente na abertura do armazenamento NEMOS. Ao abrir Memórias, a lista carrega o escopo atual. O teste Qt do NEMOS foi ajustado para semear os dados pelo motor e a verificação de distribuição passou a contar os scripts e os estilos da versão desktop.

O perfil empacotado fornece o alias Lightning. O ensaio do agente selecionou Super VL numa configuração sintética explícita. Em um ensaio anterior, Lightning chegou a aplicar e verificar a edição, mas terminou em `stalled/repeated_outcome`. Esse resultado não vale como conclusão do agente com Lightning.
