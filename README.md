# Mist

A Mist é uma assistente pessoal com interface desktop e motor conversacional. A Atmosphere reúne conversas, projetos, rascunhos e temas em uma janela. A candidata **0.9.0** integra o chat e os projetos ao motor Python, com suporte ao NVIDIA NIM quando explicitamente habilitado.

![Janela da Atmosphere no Linux](docs/images/atmosphere-0.9.0.png)

## Abrir no Linux

Com Python 3.11 ou superior, execute na pasta do projeto:

```sh
python3 -m venv .venv
.venv/bin/python -m pip install .
.venv/bin/mist-desktop
```

A primeira abertura pode usar o **FakeModel**, um simulador identificado nas respostas. Para configurar NVIDIA NIM a partir do pacote instalado, mantenha a credencial privada em `~/.config/neo-mist/.env` e execute `mist-nvidia-setup`. O comando cria um perfil NVIDIA separado em `~/.config/neo-mist-nvidia`, sem substituir configurações existentes. Depois inicie `mist-desktop --config-dir ~/.config/neo-mist-nvidia --allow-external` e escolha `nvidia-lightning` no seletor. Sem `--allow-external`, mensagens ficam bloqueadas para modelos remotos. A Mist não lê a chave de arquivos `.env` arbitrários nem envia a chave à interface web.

Conversas e preferências ficam no perfil da janela. A exportação em **Configurações → Dados** salva uma cópia. Uma conversa aberta anteriormente no navegador continua vinculada ao perfil daquele navegador.

## O que está disponível

- Chat de texto com histórico por conversa, seleção de modelo e interrupção de resposta.
- Organização de conversas por projeto, busca, arquivo e exportação.
- Temas, mascote, notas e recursos de memória.
- Com o motor NEMOS ativo, a aba Memórias lista e busca registros autorizados no perfil e projeto selecionados, incluindo declarações e preferências nativas da Mist; consulta origem e versões pelo inspetor e corrige registros compatíveis usando a revisão atual.
- Tarefas explícitas do agente em projeto e pasta escolhidos: cada ferramenta pede decisão ao usuário no Policy Gate do motor e mostra ação, recurso, resultado e recibo. O catálogo disponível depende do motor; a janela não habilita navegador.

Os anexos da Atmosphere ainda são demonstrativos. O grafo continua limitado aos registros da interface. Importar dados antigos do HTML e integrar o grafo ao NEMOS ficam fora da versão 0.9.0.

[Instalação e modelos](docs/desktop.md) · [Notas da 0.9.0](docs/release-0.9.0.md) · [Contribuição](CONTRIBUTING.md) · [Apache 2.0](LICENSE)
