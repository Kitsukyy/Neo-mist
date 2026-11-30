# Aceite da candidata Mist 0.9.0

Validação feita com o wheel `neo_mist-0.9.0-py3-none-any.whl` instalado fora do checkout em `/tmp/mist090-final-venv-exact`. Provedor: NVIDIA NIM (`nvidia/nemotron-3.5-lightning-30b-a3b`), chave lida pelo próprio aplicativo do arquivo privado `~/.config/neo-mist/.env`. As respostas testadas indicaram `simulated=false`. Todo conteúdo enviado ao provedor foi sintético. Nenhum modelo de inferência local foi iniciado nesta rodada.

## Percursos

| Percurso | Resultado | Evidência |
|---|---|---|
| Conversa na janela desktop | **Passou** | Três respostas reais NIM; duas conversas permaneceram isoladas, a conversa A foi reaberta e o histórico do motor persistiu. Modelo retornado: `nvidia/nemotron-3.5-lightning-30b-a3b`. |
| Retomada de projeto | **Passou** | Três processos CLI separados, mesma sessão, perfil e projeto `resume-project`; o NIM recuperou `ORBIT-741` nas duas retomadas. |
| Memória NEMOS | **Passou no contrato do motor; interface Qt não revalidada nesta rodada** | Lista, busca, origem `user` e correção persistida foram consultadas no store NEMOS do wheel instalado. A revisão corrigida foi escolhida no turno seguinte com consentimento de compartilhamento limitado ao perfil de teste sintético. O smoke visual da janela abortou na inicialização do Qt (`SIGABRT`) sob pressão de memória do host; não chegou a abrir a tela. |
| Tarefa do agente com autorização | **Falhou; candidata mantida** | Com Lightning real, `read_file` foi autorizado, mas a rodada pediu `share_context`; a primeira tentativa foi negada pelo roteiro e terminou `needs_input`. Na repetição, o roteiro permitia compartilhar apenas o arquivo sintético, mas o NIM devolveu resposta inválida (`INVALID_RESPONSE`) antes de qualquer outra autorização ou edição. Um teste separado com `nvidia/nemotron-3-super-120b-a12b` terminou `PROVIDER_UNAVAILABLE`. Nenhuma repetição alterou arquivo do usuário. |

## Opt-in NVIDIA

O desktop aceita provedor NVIDIA somente quando iniciado explicitamente com `--allow-external`. Sem essa opção, a configuração externa é recusada. A chave não é passada à Atmosphere. O teste usou apenas perfis e arquivos sintéticos em `/tmp`.

## Escopo e validação

- Desktop: conversa, sessões/projetos e revisão NEMOS. O caminho de recuperação conserva o perfil e o projeto ativos.
- CLI/TUI: continuam disponíveis pelo motor; a retomada de projeto acima foi exercitada pela CLI instalada.
- Prévia identificada: controles demonstrativos da Atmosphere continuam identificados como prévia.
- Adiados: importação de conversas HTML legadas e grafo NEMOS.
- Verificado localmente: conversa, retomada de projeto, consultas/correção NEMOS no motor, tentativa autorizada do agente, instalação fora do checkout e wheel.
- CI remota: verificar o workflow para o commit integrado exato; CI não executa inferência NIM.
- Pendências desta candidata: conclusão do agente como `completed`, smoke visual NEMOS em host com memória disponível e verificação da primeira abertura sem provedor, exportação e controles demonstrativos.

Não criar a tag nem publicar `v0.9.0` enquanto um percurso obrigatório falhar ou permanecer sem verificação.
