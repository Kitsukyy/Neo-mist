# Aceite da candidata Mist 0.9.0

O wheel original foi instalado fora do checkout; SHA-256 `810ccdf72d980a7aef0c813031391dc4df25d40ceb25a0a53e230fae1e3a9672`, versão `0.9.0`. A chave foi lida pelo loader da Mist em `~/.config/neo-mist/.env`, sem ser exibida nem copiada. Todo conteúdo enviado foi sintético e as inferências aprovadas indicaram `simulated=false`. Nenhum modelo local foi iniciado.

## Percursos

| Percurso | Resultado | Evidência |
|---|---|---|
| Conversa e retomada de sessão | **Passou no motor instalado** | Duas mensagens relacionadas no Projeto A, mesma conversa e perfil, modelo `nvidia/nemotron-3.5-lightning-30b-a3b`, `simulated=false`; fechar/reabrir `SessionStore` recuperou os quatro turnos. O teste usou configuração temporária `nvidia-fast` → Lightning. A configuração agora empacotada oferece o alias explícito `nvidia-lightning`. |
| Retomada de projeto | **Passou** | Três processos CLI separados, mesma sessão, perfil e projeto `resume-project`; o NIM recuperou `ORBIT-741` nas duas retomadas. |
| Memória NEMOS | **Passou no contrato motor/JS; visual Qt pendente** | Lista, busca, origem e correção/CAS passaram com dados sintéticos. Em um perfil separado, a memória PINE rev1→rev2 foi autorizada como externa desde a origem e só no Projeto A; o NIM respondeu `PINE-731`, sem incluir registros de outros escopos. A sessão foi reaberta e o projeto A preservado. Outra preferência `local_only` e memória PINE local-only continuaram excluídas. O Qt abortou antes de abrir no host sem X11. |
| Tarefa do agente com autorização | **Falhou; candidata mantida** | No modelo Lightning houve `INVALID_RESPONSE` antes da autorização em uma amostra. Com Super VL, leitura/edição/verificação sintéticas foram autorizadas e verificadas, mas o run terminou `stalled/repeated_outcome`; em outros ensaios, `share_context` negado levou a `needs_input/share_denied`. Não houve terminal `completed`. Todos os arquivos permaneceram em workspaces sintéticos. |

## Opt-in NVIDIA

O desktop aceita provedor NVIDIA somente quando iniciado explicitamente com `--allow-external`. Sem essa opção, a configuração externa é recusada. A chave não é passada à Atmosphere. O teste usou apenas perfis e arquivos sintéticos em `/tmp`.

## Escopo e validação

- Desktop: conversa, sessões/projetos e revisão NEMOS. O caminho de recuperação conserva o perfil e o projeto ativos.
- CLI/TUI: continuam disponíveis pelo motor; a retomada de projeto acima foi exercitada pela CLI instalada.
- NVIDIA: `mist-nvidia-setup` instala o perfil NIM empacotado em uma pasta nova, sem substituir configurações pessoais; o alias é `nvidia-lightning`.
- Prévia identificada: controles demonstrativos da Atmosphere continuam identificados como prévia.
- Adiados: importação de conversas HTML legadas e grafo NEMOS.
- Verificado localmente: instalação fora do checkout, hash do wheel original, conversa/sessão NIM, retomada de projeto, correção e recuperação NEMOS no motor/JS, e worker do agente até o limite descrito acima.
- CI remota do commit `309df671c44ea402ba7af258e485483a7ade8041`: passou no push e no PR. A CI não executa inferência NIM.
- Pendências desta candidata: repetir o aceite relevante no wheel rebuilt, conclusão do agente como `completed`, abrir a janela Qt em sessão gráfica, primeiro uso sem provedor, exportação pela UI e tornar anexos/ferramentas demonstrativos mais claros antes do envio.

Não criar a tag nem publicar `v0.9.0` enquanto um percurso obrigatório falhar ou permanecer sem verificação.
