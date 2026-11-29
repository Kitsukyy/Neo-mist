# Mist

A Mist é uma assistente pessoal com interface desktop e motor conversacional local. A Atmosphere reúne conversas, projetos, rascunhos e temas em uma janela. A candidata **0.9.0** traz o chat da interface para o motor Python.

![Janela da Atmosphere no Linux](docs/assets/atmosphere.png)

## Abrir no Linux

Com Python 3.11 ou superior, execute na pasta do projeto:

```sh
python3 -m venv .venv
.venv/bin/python -m pip install .
.venv/bin/mist-desktop
```

A primeira abertura usa o **FakeModel**, um simulador identificado nas respostas. Ele permite conferir a instalação sem baixar pesos. Para conversar com um modelo de linguagem, inicie o provedor local e informe sua configuração com `mist-desktop --config-dir PASTA`. O seletor mostra os modelos dessa configuração. Com Ollama e o modelo de exemplo instalados, use `.venv/bin/mist-desktop --config-dir examples/ollama`.

Conversas e preferências ficam no perfil da janela. A exportação em **Configurações → Dados** salva uma cópia. Uma conversa aberta anteriormente no navegador continua vinculada ao perfil daquele navegador.

## O que está disponível

- Chat de texto com histórico por conversa, seleção de modelo e interrupção de resposta.
- Organização de conversas por projeto, busca, arquivo e exportação.
- Temas, mascote, notas e recursos de memória.
- Com o motor NEMOS ativo, a aba Memórias lista e busca registros autorizados no perfil e projeto selecionados, incluindo declarações e preferências nativas da Mist; consulta origem e versões pelo inspetor e corrige registros compatíveis usando a revisão atual.
- Tarefas explícitas do agente em projeto e pasta escolhidos: cada ferramenta pede decisão ao usuário no Policy Gate do motor e mostra ação, recurso, resultado e recibo. O catálogo disponível depende do motor; a janela não habilita navegador.

Os anexos da Atmosphere ainda são demonstrativos. O grafo continua limitado aos registros da interface. Importar dados antigos do HTML e integrar o grafo ao NEMOS ficam fora da versão 0.9.0.

[Instalação e modelos](docs/desktop.md) · [Notas da 0.9.0](docs/release-0.9.0.md) · [Contribuição](CONTRIBUTING.md) · [Apache 2.0](LICENSE)
