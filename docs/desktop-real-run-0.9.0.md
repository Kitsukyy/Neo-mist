# Registro de validação desktop 0.9.0

## Inferência real

- Build Qt instalada: `neo_mist-0.9.0-py3-none-any.whl`, SHA-256 `11a965f6c41ed1219be38cc25dd8e62be5af54ba7253c24df68a2bd9e454d970`.
- Interface de referência: Atmosphere em QtWebEngine. Perfil temporário, projeto global e seletor `nvidia-kimi-k3.1-pro`.
- Conversa A: `Quanto é 19 + 23?` → `19 + 23 = 42.`; seguimento `E se eu acrescentar 8 ao resultado anterior?` → `42 + 8 = 50`.
- Conversa B: marcador `BETA-482`; resposta identificou o marcador como pertencente à conversa B. A interface voltou a abrir A; a inspeção do NEMOS encontrou duas sessões do mesmo perfil com históricos de 4 e 2 mensagens, sem mistura entre elas.
- Preferência comportamental: perfil temporário recebeu somente `Prefiro respostas breves`; apenas esse registro e o consentimento para `nvidia-integrate` foram liberados. Lightning respondeu `19 + 23 é 42.`. O worker registrou `preference_applied=true` e `style_source=preference` após carregar a preferência do NEMOS. Este envio foi externo à NVIDIA segundo a autorização do usuário.
- Lightning isolado: `nvidia/nemotron-3.5-lightning-30b-a3b`, pergunta breve `Quanto é 19 + 23?`, resposta `42`, `simulated=false`, cerca de 3,6 s nesta execução. É uma amostra de latência e de uma conta simples; não mede raciocínio geral nem qualidade abrangente.

## Simulação e inspeção

- Os testes de ciclo de vida usam um servidor local de teste, não um modelo. Um caso mantém a chamada ativa, clica em Interromper, faz o servidor tentar enviar uma resposta atrasada e confirma que ela não aparece; em seguida uma nova mensagem no mesmo chat recebe uma resposta na mesma rota. Outro caso fecha e reabre a janela, exige Continuar manualmente e confirma que o mesmo ID de conversa permanece selecionado.
- A indisponibilidade e recuperação do provedor são cobertas pelo teste de rota/erro e nova tentativa. Não foram apresentadas como inferência real.
- A verificação instalada da aba Memórias semeia registros de teste no NEMOS e exercita lista, busca, origem, correção com revisão, troca de Projeto A para B e reabertura do processo. As chamadas de memória são reais; os dados são fixture local.
- Inspeção do motor confirmou restauração do histórico pelo `SessionStore`, mesmo owner de perfil, vínculo fixo de projeto e preferência aplicada pelo resolvedor do motor. A montagem de contexto em testes confirmou que `alfa-742` do Projeto A não entra no contexto do Projeto B.
- Ollama não estava ativo neste ambiente; nenhum resultado foi atribuído a um modelo Ollama real. Nenhum `FakeModel` foi usado em demonstração ou avaliação de inferência.

## Qualidade e integração

As respostas Kimi e Lightning demonstraram o fluxo de duas mensagens, seletor, troca/retorno de conversa, persistência e uso da preferência autorizada. As contas simples não sustentam uma conclusão sobre qualidade geral. A correção da integração foi avaliada separadamente por isolamento de sessões, owner, projeto, política de destino, cancelamento, erro compreensível e retomada manual.
