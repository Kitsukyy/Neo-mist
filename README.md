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

A configuração inicial permanece offline e identifica o simulador em cada resposta. Para modelos reais, `examples/desktop` oferece Ollama local e os modelos NVIDIA NIM Kimi K3.1 Pro, Nemotron 3.5 Super e Lightning 30B A3B. Instale `smollm2:135m` no Ollama para usar o caminho local. O NIM exige habilitação explícita: `.venv/bin/mist-desktop --config-dir examples/desktop --allow-nvidia-nim`. A seleção NVIDIA avisa que a conversa segue para NIM; em caso de falha não há fallback automático. O seletor marca o Lightning como opção de baixa latência e identifica o provedor de cada modelo.

Conversas e preferências ficam no perfil da janela. A exportação em **Configurações → Dados** salva uma cópia. Uma conversa aberta anteriormente no navegador continua vinculada ao perfil daquele navegador.

## O que está disponível

- Chat de texto com histórico por conversa, seleção de modelo e interrupção de resposta.
- Organização de conversas por projeto, busca, arquivo e exportação.
- Temas, mascote, notas e recursos de memória.
- Com o motor NEMOS ativo, a aba Memórias oferece quatro operações nos registros autorizados pelo perfil e projeto selecionados, incluindo declarações e preferências nativas da Mist: `list` pagina registros, `search` busca nesse escopo, `inspect` consulta origem e versões, e `correct` corrige registros compatíveis usando controle de revisão. A troca de projeto atualiza a lista, a busca e o inspetor; em conflito, o rascunho é preservado até recarregar a revisão atual.

As ferramentas e os anexos da Atmosphere ainda são demonstrativos. O grafo continua limitado aos registros da interface. Importar dados antigos do HTML e integrar o grafo ao NEMOS ficam fora da versão 0.9.0.

[Instalação e modelos](docs/desktop.md) · [Notas da 0.9.0](docs/release-0.9.0.md) · [Contribuição](CONTRIBUTING.md) · [Apache 2.0](LICENSE)
