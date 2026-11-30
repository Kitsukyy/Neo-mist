# Contrato do host desktop para chat e NEMOS

Revisão de trabalho baseada em `0336c49b9c02f838c0fe8f9ae953f26ae75bc4c9`. O worker local (`src/mist/desktop_worker.py`) abre o mesmo perfil de identidade e diretório de memória NEMOS em cada operação. O navegador envia somente intenção e IDs, nunca snapshots de memória como autoridade.

## Identidade e escopo

- `conversation_id` é UUID de sessão do motor. `SessionStore.resume` valida owner/perfil, identidade, modelo, projeto ativo e revisão de memória antes de restaurar estado de geração.
- `project` é uma chave textual cadastrada no `ProjectStore` do motor. Atmosphere deve manter o vínculo explícito com a chave canônica. IDs próprios do `localStorage` não são aceitos como equivalentes sem esse vínculo.
- `profile`/owner deriva da identidade carregada pelo host. Não pode ser escolhido pelo browser.
- Listagem e busca usam `memory_controls.listing(app, limit, offset)`, que aplica `_scopes(app)`, a visibilidade NEMOS por perfil/sessão e grants do perfil, projeto ativo e memórias globais. Isso inclui registros NEMOS nativos e declarações/preferências `mist.memory-item` que o motor permite ler; registros ocultos por perfil ou sessão não entram nos resultados. `more` indica páginas restantes.

## Operações do adaptador

As operações são requisições `kind: "memory"` ao worker e retornam JSON pelo canal de conclusão Qt.

- `list` recebe `project` e `offset`, retorna `status`, até 200 itens e `more`.
- `search` recebe o mesmo escopo, `query` e `offset`, e pagina os registros autorizados que correspondem à busca.
- `inspect` recebe UUID canônico do registro e retorna origem, escopo e histórico de revisões conforme autorização NEMOS.
- `correct` recebe UUID, texto e revisão esperada. Chama `memory_controls.mutate(..., "correct")`, que faz compare-and-swap e invalida o contexto transitório depois de persistir a correção.

Erro de revisão retorna `code: "revision_conflict"` e orienta recarregar. A interface preserva o texto digitado, bloqueia novo envio e permite recarregar explicitamente a revisão atual antes de tentar de novo.

## Chat

Cada envio chama `MistDesktop.generate(conversationId, project, title, text, model, signal)`. A ponte ativa o projeto canônico e submete um trabalho ao host Qt. `Engine` mantém uma fila FIFO e executa um worker por vez: cada processo abre o mesmo armazenamento NEMOS com bloqueio exclusivo, então operações simultâneas causariam falha de armazenamento. Conversas distintas podem aguardar na fila; cancelar remove um pedido ainda enfileirado ou encerra somente o worker ativo. O worker valida o UUID da conversa e seu vínculo ao projeto, restaura perfil e histórico pelo `SessionStore`, seleciona o modelo e chama `app.handle`. A sessão é gravada depois da resposta. A GUI só adiciona a resposta se a conversa ainda existir e a geração não tiver sido cancelada.

O JSON de resposta contém `text`, `model`, `simulated`, `conversation_id`, `project`, `profile` e `diagnostics.preference_applied/style_source`. A conclusão retorna no sinal Qt `completed(key, raw)`; esta revisão não transmite tokens do provedor. `AbortSignal` chama `engine.cancel`, remove a solicitação pendente e descarta respostas tardias. O host mata apenas o worker cancelado; no fechamento mata e aguarda todos os workers ativos. Após crash, um turno `pending` vira `interrupted` e só reenvia quando a pessoa escolhe Continuar.

Erros são `{error, code}` e apresentados no chat. `provider_unavailable`, `provider_timeout`, `provider_auth`, `provider_rate_limit`, `unknown_model`, `external_disabled` e `privacy_blocked` não acionam outra rota. O simulador offline, Ollama local e NVIDIA NIM são distinguíveis pelo catálogo/resultado. NIM exige `--allow-nvidia-nim` e modelo NVIDIA selecionado; a política NEMOS filtra contexto memória item a item. Falha local não migra conteúdo para NIM.

O motor reconstrói contexto canônico a cada worker: projeto, perfil, conversa e histórico via SessionStore, identidade, personalidade, preferências tipadas e escopos de memória autorizados. Não enviar snapshots de memória do browser como contexto confiável. Preferências comportamentais são resolvidas pelo `PreferenceLearning`; não usar recall genérico para preferência tipada.
