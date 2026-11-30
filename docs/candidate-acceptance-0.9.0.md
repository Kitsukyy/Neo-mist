# Aceite da candidata Mist 0.9.0

Esta rodada usou a instalação do wheel fora do checkout, perfil e arquivos sintéticos em `/tmp`, e o modelo local real Qwen3 1.7B via llama.cpp. A referência integrada de código usada para gerar o wheel foi `96bb9769963b789141ae71fe53102961c482e002`. O wheel foi `neo_mist-0.9.0-py3-none-any.whl`, SHA-256 `b6e1b97e2800042adb9b688d2dc13580389bb958d7d7ea72f759a44ef5497920`.

## Resultados locais

| Percurso | Resultado | Evidência |
|---|---|---|
| Chat real e troca/retomada de conversa | Passou | Qwen3 1.7B (`llamacpp`, `qwen3:1.7b`, `simulated=false`); três respostas na janela Qt; duas sessões isoladas, retorno à conversa A e histórico persistido (4 e 2 mensagens). |
| Retomada de projeto | Passou | Projeto `resume-project`, mesma conversa e mesmo perfil em três invocações separadas do worker instalado; Qwen3 recuperou `ORBIT-741` nos turnos posteriores. |
| NEMOS: lista, busca, origem e correção | Passou | Janela Qt instalada; preferência sintética corrigida da revisão 1 para 2, origem consultada, projeto A/B isolados e reabertura do perfil preservou a revisão 2. |
| Revisão corrigida em turno posterior | Passou com ressalva | Turno real posterior pelo motor instalado selecionou o registro NEMOS revisão 2; diagnóstico `style_source=preference`, estilo `concise`, `simulated=false`. A resposta textual foi genérica; o critério foi a revisão selecionada pelo motor, não a qualidade da redação. |
| Tarefa do agente com autorização | **Falhou; candidata mantida** | Qwen3 1.7B (`llamacpp`, `qwen3:1.7b`). No run `7fbc3551-fb92-4af5-9c46-58492206dfa6`, `read_file`, edição autorizada e `verify_file` tiveram recibos `succeeded`; o arquivo sintético terminou em `status=green\n`, SHA-256 `4530a10289dd623e3890615761c7b5d0be0a653069315b975db00fa8d5fcbef4`, e o relatório marcou `verification=verified`. Em seguida o modelo repetiu `edit_file`; a operação foi recusada sem efeito e o run terminou `stalled` (`repeated_tool_schema_error`), não `completed`. |

### Reprodução da falha do agente

Com `acceptance.txt` contendo `status=blue\n`, configuração local `provider=llamacpp`, `model_id=qwen3:1.7b`, contexto 16384 e saída 512 tokens, a instrução permite somente `read_file`, `edit_file` e `verify_file`. Autorizações foram enviadas pela ponte Qt apenas para `acceptance.txt`. Os três recibos previstos foram bem-sucedidos e o digest foi verificado; o Qwen solicitou uma segunda edição com argumentos inválidos após a verificação, e o motor encerrou como `stalled`. Não se considera a tarefa concluída.

Uma tentativa anterior, run `a9bed6d3-df98-4cb2-80aa-c3c268aeb07b`, não alterou o arquivo e também terminou `stalled` após chamadas repetidas e inválidas a `run_command`.

## Escopo da candidata

- Desktop: chat local, sessões de conversa, projetos e revisão de memórias NEMOS com lista, busca, origem e correção.
- CLI/TUI: permanecem disponíveis conforme o motor e as configurações locais.
- Prévia identificada: recursos demonstrativos da Atmosphere continuam identificados pela interface.
- Adiados: importação de dados do HTML legado e grafo conectado ao NEMOS.
- Limitação bloqueadora: o agente pode aplicar e verificar a ação autorizada, mas o modelo testado repetiu uma ferramenta e não concluiu o run. Esta candidata não está pronta para tag/publicação.

## CI e publicação

Este documento registra validação local. A CI remota deve ser reportada apenas para o SHA exato desta revisão integrada; o workflow não executa inferência nem usa `FakeModel`. A tag final e a publicação aguardam aprovação do usuário.
