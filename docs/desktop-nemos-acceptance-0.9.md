# Aceitação NEMOS desktop 0.9.0

Este roteiro constrói um wheel do checkout, instala-o em um ambiente temporário e executa a GUI fora do checkout, sem `PYTHONPATH=src`. Ele cria dados somente em um perfil sintético sob `/tmp`; não abre nem altera o perfil real do usuário.

## Execução contra o pacote instalado

```sh
ROOT=/tmp/neo-mist-nemos-gui
WHEELS=/tmp/neo-mist-wheels
VENV=/tmp/neo-mist-venv
DATA=/tmp/mist-nemos-installed-acceptance

rm -rf "$WHEELS" "$VENV" "$DATA"
mkdir -p "$WHEELS" "$DATA"
python -m pip wheel --no-deps --no-build-isolation --wheel-dir "$WHEELS" "$ROOT"
python -m venv --system-site-packages "$VENV"
"$VENV/bin/python" -m pip install --no-deps "$WHEELS"/neo_mist-0.9.0-py3-none-any.whl

cd /tmp
env -u PYTHONPATH "$VENV/bin/mist-desktop" --version
env -u PYTHONPATH "$VENV/bin/python" - <<'PY'
import mist
print(mist.__file__)
assert "/site-packages/mist/" in mist.__file__
PY

env -u PYTHONPATH QTWEBENGINE_DISABLE_SANDBOX=1 \
  MIST_ACCEPTANCE_DATA_HOME="$DATA" \
  "$VENV/bin/python" "$ROOT/tests/desktop_smoke.py"
env -u PYTHONPATH QTWEBENGINE_DISABLE_SANDBOX=1 \
  "$VENV/bin/python" "$ROOT/tests/desktop_nemos_smoke.py" \
  --data-root "$DATA" --config-dir "$DATA/config"
```

O primeiro smoke cria projetos A/B pela interface, inicia uma conversa ligada a A e uma conversa global, troca de conversa e reabre A. O segundo usa o mesmo perfil e valida lista/busca/origem, correção concorrente via worker com conflito CAS e recuperação do rascunho, troca A/B, reabertura fria em novo processo e projeção da preferência corrigida em um turno posterior. O worker da correção herda o ambiente do wheel; o teste não injeta o código-fonte no `PYTHONPATH`.

## Evidência do pacote verificado

No wheel executado durante a revisão:

- Versão: `0.9.0`; `mist-desktop --version` retornou `0.9.0`.
- SHA-256: `6cbad7321f55436dfad072873fdb8609d69d3b28170a265d501e0f7372de0016`.
- Import: `/tmp/neo-mist-installed/lib/python3.14/site-packages/mist/__init__.py`.
- Ambos os smokes passaram com Qt WebEngine, fora do checkout e com `PYTHONPATH` removido.
- O fixture conferiu UUID de conversa persistente, chave canônica de A, perfil estável e transcrito de quatro mensagens. Uma preferência global alcançou revisão 3 depois do conflito CAS. Uma memória semântica de projeto A, cuja origem na revisão 1 aponta para o UUID da conversa A, foi corrigida na GUI para revisão 2; após reabrir o app e o motor, A recuperou o texto corrigido em um turno posterior e B não recuperou `PINE-611`.
- `PYTHONPATH=src python -m unittest tests.test_desktop_memory tests.test_desktop_session tests.test_desktop_session_store tests.test_projects`: 34 testes aprovados.
- `node atmosphere/tests/nemos-memory-dom.cjs`: aprovado. `python atmosphere/scripts/build.py --check`: aprovado.
- `npm test --prefix atmosphere`: aprovado. O teste DOM de perfil legado verifica que nota manual e trecho guardado continuam visíveis no HTML e que **Cópia completa → Baixar backup** preserva as chaves originais de notas, trechos e conversas.

Os textos de resposta do perfil de aceitação usam `FakeModel`; não são prova de qualidade de inferência. O estado de conversa/memória, escopos, origem e revisão são registros reais do motor NEMOS, criados somente no perfil sintético descartável. Conforme o requisito atualizado para as quatro frentes, aceite de cenários que dependam de inferência requer modelo real de provedor autorizado; esta evidência simulada não pode ser promovida a esse aceite.

## Estado do aceite com modelo real

| Modelo | Provedor | Cenário | Resultado |
| --- | --- | --- | --- |
| Nenhum configurado/disponível | Nenhum autorizado detectado | Turno posterior usando a memória corrigida de A, com isolamento de B | **Bloqueado**: nesta execução não havia credenciais de provedor no ambiente nem executável Ollama instalado. O `FakeModel` confirma apenas a mecânica local do fluxo; não valida inferência real. |

Quando um provedor autorizado estiver disponível, repetir o cenário com o perfil sintético e registrar nome/versão do modelo, provedor, cenário exato e resultado. Não enviar dados reais do usuário para essa verificação.

## Dados antigos do HTML

A 0.9.0 não importa o HTML. Para reabrir os dados antigos, use o HTML original e o mesmo perfil de navegador onde foram salvos. Exporte em **Configurações → Dados → Cópia completa → Baixar backup**; para trechos guardados isoladamente, use **Trechos guardados → Baixar JSON**. A cópia completa preserva as chaves `mist-*` (incluindo notas, trechos, conversas e projetos). Como nenhuma importação foi executada, não há alegação de repetibilidade/idempotência de import.
