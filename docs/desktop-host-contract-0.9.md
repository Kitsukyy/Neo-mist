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

O worker de chat abre a aplicação com o perfil local, aplica o modelo solicitado e invoca `app.handle` com sensibilidade local. Para continuidade entre workers, o adaptador GUI deve salvar e reabrir pelo `SessionStore` antes de cada turno, usando os IDs canônicos. O modelo só pode acessar memória via o caminho normal do motor, que recupera os escopos do perfil/projeto/destino.
