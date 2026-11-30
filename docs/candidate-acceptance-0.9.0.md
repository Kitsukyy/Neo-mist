# Aceite da candidata Mist 0.9.0

O wheel-base foi instalado fora do checkout; SHA-256 `810ccdf72d980a7aef0c813031391dc4df25d40ceb25a0a53e230fae1e3a9672`. Para o Dia 2 foi gerado o wheel com perfil NVIDIA instalável, a partir do commit de código `b1bee97ceb4d822eb253d2a4cf60544e930476a4`; SHA-256 `f49b9cb2e309c39b763a246aaf807b9aa5a01f61fa424fe1102c43eec86d94e0`. A chave foi lida pelo loader da Mist em `~/.config/neo-mist/.env`, sem ser exibida nem copiada. Todo conteúdo enviado foi sintético. Nenhum modelo local foi iniciado.

## Percursos

| Percurso | Resultado | Evidência |
|---|---|---|
| Conversa e retomada de sessão | **Passou no wheel-base; pendente no wheel Dia 2** | No SHA `810cc…a9672`, duas mensagens reais relacionadas no Projeto A foram seguidas por fechamento e reabertura da sessão; os quatro turnos foram recuperados usando Lightning com configuração temporária `nvidia-fast` → Lightning. No SHA `f49b…d94e0`, o perfil empacotado e alias `nvidia-lightning` foram instalados, mas uma nova conversa expirou no provedor (`PROVIDER_TIMEOUT`, ~120 s). |
| Retomada de projeto | **Passou no wheel-base; pendente no wheel Dia 2** | Três processos CLI separados, mesma sessão, perfil e projeto `resume-project`; o NIM recuperou `ORBIT-741` nas duas retomadas. O perfil NIM instalável do novo wheel foi validado, mas esse percurso completo ainda não foi repetido nele. |
| Memória NEMOS | **Operações locais passaram no wheel Dia 2; NIM/GUI visual pendentes** | No SHA `f49b…d94e0`, list/search/source/correction CAS passaram: rev1→rev2, origem `user`, conflito stale retornou `TOOL_CONFLICT`, o registro do Projeto A não apareceu no B e o consentimento ficou A=true/B=false. A correção genérica marcou rev2 como `local_only`; não houve turno NIM no wheel novo. O harness reabriu metadados/Projeto A, mas não vinculou o UUID da sessão antes de `resume`, então esse vínculo não foi aceito. No wheel-base `810cc…a9672`, um registro sintético explicitamente compartilhável foi recuperado pelo NIM como `PINE-731` em A e excluído em B. O teste JS não foi repetido (`jsdom` ausente) e o Qt abortou antes de abrir no host sem X11. |
| Tarefa do agente com autorização | **Falhou nos dois wheels; candidata mantida** | No wheel-base, Lightning produziu `INVALID_RESPONSE` antes da autorização em uma amostra. Super VL autorizou leitura, edição e verificação, mas repetiu operações e terminou `stalled/repeated_outcome`; outros ensaios terminaram `needs_input/share_denied`. No wheel `f49b…d94e0`, Super VL autorizou leitura, compartilhamento e edição sintéticas, mas uma solicitação de contexto de verificação fora do limite foi negada; RunStore terminou `needs_input/share_denied`, sem verificar e sem `completed`. Nenhum arquivo saiu de `/tmp`. |

## Opt-in NVIDIA

O desktop aceita provedor NVIDIA somente quando iniciado explicitamente com `--allow-external`. Sem essa opção, a configuração externa é recusada. A chave não é passada à Atmosphere. O teste usou apenas perfis e arquivos sintéticos em `/tmp`.

## Escopo e validação

- Desktop: conversa, sessões/projetos e revisão NEMOS. O caminho de recuperação conserva o perfil e o projeto ativos.
- CLI/TUI: continuam disponíveis pelo motor; a retomada de projeto acima foi exercitada pela CLI instalada.
- NVIDIA: `mist-nvidia-setup` instala o perfil NIM empacotado em uma pasta nova, sem substituir configurações pessoais; o alias é `nvidia-lightning`.
- Prévia identificada: controles demonstrativos da Atmosphere continuam identificados como prévia.
- Adiados: importação de conversas HTML legadas e grafo NEMOS.
- Verificado localmente no wheel Dia 2: instalação fora do checkout, hash, 178 membros sem arquivos/nomes de credenciais, instalador NIM, configuração `nvidia-lightning` validada e 2 testes do instalador aprovados. Os fluxos NIM completos de conversa/projeto e NEMOS ainda precisam ser repetidos no SHA exato `f49b…d94e0`.
- CI remota do commit `309df671c44ea402ba7af258e485483a7ade8041`: passou no push e no PR. A CI não executa inferência NIM.
- O commit `b1bee97ceb4d822eb253d2a4cf60544e930476a4` e wheel Dia 2 ainda não estão na branch remota do PR; a sessão local não tem credencial Git de escrita. A CI não foi executada para esse commit.
- Pendências desta candidata: completar agente como `completed`, repetir chat/projeto/NEMOS no novo wheel, abrir a janela Qt em sessão gráfica, primeiro uso sem provedor, exportação pela UI e tornar anexos/ferramentas demonstrativos mais claros antes do envio.

Não criar a tag nem publicar `v0.9.0` enquanto um percurso obrigatório falhar ou permanecer sem verificação.
