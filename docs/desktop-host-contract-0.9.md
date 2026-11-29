# Contrato do host desktop para chat e NEMOS

Contrato verificado no pacote 0.9.0 construído a partir da branch `luna3/nemos-memory-gui`. O worker local (`src/mist/desktop_worker.py`) abre o mesmo perfil de identidade e diretório de memória NEMOS em cada operação. O navegador envia somente intenção e IDs, nunca snapshots de memória como autoridade.

## Identidade e escopo

- `conversation_id` é o UUID da conversa e da sessão no `SessionStore`; `conversations.id` usa o mesmo identificador. `SessionStore.resume` valida owner/perfil e exige que o projeto salvo corresponda ao projeto ativo antes de restaurar a conversa.
- `project` é a chave textual canônica do `ProjectStore`; `conversations.project` guarda essa chave ou `null`. IDs de projeto próprios do `localStorage` só servem quando o adaptador os mapeia explicitamente para a chave do motor.
- `relationship.owner` e `MemoryStore.profile` são o hash do perfil usado por registros tipados (preferências/relacionamentos). `MemoryStore.bridge.owner` é outro identificador: UUID privado NEMOS em `Scope.owner`. Não os intercambiar.
- Um escopo NEMOS de projeto usa `uuid5(Scope.owner, 'mist.project:' + project_key)`. A sessão continua sendo o UUID da conversa, e não o nome do projeto.
- Listagem e busca chamam `memory_controls.listing(app, limit, offset, query)`: escopos globais + projeto ativo, grants do motor e visibilidade de owner/sessão são aplicados antes de paginação. Busca também cobre registros tipados do contrato Mist que não pertencem ao FTS genérico. `more` sinaliza resultados além da página atual; não significa que a interface já carregou todos.
- Com projeto A ativo, registros globais e de A podem aparecer; registros de B não. Trocar de projeto fecha o inspetor e refaz a consulta no novo escopo.

## Operações do adaptador

As operações são requisições `kind: "memory"` ao worker e retornam JSON pelo canal de conclusão Qt.

- `list` recebe `project` e `offset`, retorna `status`, até 200 itens e `more`.
- `search` recebe o mesmo `project`, texto e `offset`, e aplica exatamente os mesmos filtros de autorização e paginação da lista.
- `inspect` recebe UUID canônico do registro NEMOS e retorna record/summary, estado epistêmico, escopo, evidências/origem e até 20 revisões, conforme autorização NEMOS.
- `correct` recebe UUID, texto e revisão esperada. Chama `memory_controls.mutate(..., "correct")`, que faz compare-and-swap e invalida o contexto transitório depois de persistir a correção.

Erro de revisão retorna `code: "revision_conflict"` e orienta recarregar. A interface deve preservar o texto digitado até a pessoa recarregar explicitamente ou tentar de novo com a revisão nova.

Estados como nota manual, trecho guardado, hipótese e memória confirmada não são convertidos entre si pela GUI: a interface mostra o estado epistêmico que o motor devolveu. Correção de preferência/estilo tipada segue a projeção já existente do motor; esses registros podem não aparecer no recall genérico, pois `context_eligible=false` é intencional. O aceite verifica a preferência corrigida via `PreferenceLearning.load`, `last_preference_state` e `last_identity_decision`, não por `last_memory_assembly`.

## Chat

O worker de chat abre a aplicação com o perfil local, aplica o modelo solicitado e invoca `app.handle` com sensibilidade local. Para continuidade entre workers, o adaptador GUI deve salvar e reabrir pelo `SessionStore` antes de cada turno, usando `conversation_id`, owner e `project` canônicos. O modelo só pode acessar memória via o caminho normal do motor, que consulta o escopo do perfil e o projeto ativo, além do global, conforme tipo de memória e destino.

## Dados antigos da Atmosphere

Não há importação de dados do HTML na 0.9.0. Notas e trechos guardados permanecem no armazenamento do HTML, sem cópia para o banco NEMOS. Para continuar usando/exportando esses dados, abra a versão HTML original no mesmo navegador/perfil em que foram criados; em **Configurações → Dados → Cópia completa**, use **Baixar backup**. Essa cópia contém as chaves `mist-*` do navegador (incluindo conversas, projetos, notas e preferências); **Trechos guardados → Baixar JSON** também exporta os trechos isoladamente. O backup e o armazenamento original não são modificados pela aba Memórias desktop. A importação não foi executada, portanto não se afirma idempotência de import.

O roteiro do wheel instalado e as verificações reproduzíveis estão em [desktop-nemos-acceptance-0.9.md](desktop-nemos-acceptance-0.9.md).
