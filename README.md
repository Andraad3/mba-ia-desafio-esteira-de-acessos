# Esteira de acessos da Nimbus

Um pedido do RH em texto livre vira exatamente os acessos previstos na política, criados uma única vez, com aprovação do gestor para o que é sensível. Feito em Python com Google ADK 2 (`google-adk==2.17.1`).

## Arquitetura

```
START ─► reunir ─► interprete ─► conferir
            ▲        (Gemini)        │
            │                        ├─ "perguntar" ────► perguntar_ao_rh ─┐
            └────────────────────────┼─────────────────────────────────────┘
                                     │
                                     ├─ "admissao" ─────► planejar
                                     │                       ├─► criar_email ──────────────────────────┐
                                     │                       ├─► criar_github ─────────────────────────┤
                                     │                       ├─► criar_chat ───────────────────────────┤
                                     │                       ├─► criar_nuvem ──────────────────────────┼─► juntar_admissao ─► concluir_admissao
                                     │                       └─► pedir_aprovacao ─► liberar_sensiveis ─┘
                                     │
                                     └─ "desligamento" ─┬─► revogar_email ───┐
                                                        ├─► revogar_github ──┤
                                                        ├─► revogar_chat ────┼─► juntar_desligamento ─► concluir_desligamento
                                                        └─► revogar_nuvem ───┘
```

O grafo está em `acessos/fluxo.py`, no método `Fluxo.montar`.

| Nó | O que faz | Por que é assim |
|---|---|---|
| `reunir` | Junta a conversa com o RH e o catálogo de times, cargos e níveis, lido por MCP. | Lê a conversa da trilha em disco, então ela vale também depois de um reinício. |
| `interprete` | **O único agente** (`acessos/interprete.py`). Um `LlmAgent` com `output_schema` que extrai tipo, pessoa, time, cargo e nível. | Recebe o catálogo pronto e não tem ferramentas. Assim, cada leitura costuma custar uma chamada ao modelo, e evita-se a resposta vazia que modelos menores dão depois de usar uma ferramenta. |
| `conferir` | Valida o que o modelo extraiu contra o diretório, por MCP, e contra o texto do RH (`acessos/conferencia.py`). Escolhe a rota. | O valor precisa existir **e** ter sido escrito pelo RH. Isso barra o modelo que troca "Jurídico" por um time real, ou que deduz o time Dados de "engenheiro de dados". |
| `perguntar_ao_rh` | Pausa com `RequestInput` e volta para `reunir` com a resposta. | O ciclo se repete até o pedido ficar válido, e nada é criado antes disso. |
| `planejar` | Aplica a política ao time e ao nível. | Código puro. |
| `criar_*` | Um ramo por sistema, com os acessos comuns. | Rodam em paralelo, e cada um repete só o próprio sistema. |
| `pedir_aprovacao` | Pausa com `RequestInput` se houver acesso sensível. | É irmão dos ramos `criar_*`: pausa só o próprio ramo. |
| `liberar_sensiveis` | Cria os sensíveis se o gestor aprovou. | Fica depois da pausa, então não roda sem uma resposta. |
| `revogar_*` | Um ramo por sistema. Remove tudo o que a pessoa tem. | Mesma lógica de paralelismo e repetição. |
| `juntar_*` | `JoinNode`: espera todos os ramos. | O pedido só conclui quando todos terminam. |
| `concluir_*` | Marca o pedido como concluído. | |

**Estado.** Tudo fica em `var/`: `pedidos.db` guarda situação, pendência, acessos e trilha (`acessos/banco.py`), e `sessoes.db` guarda as sessões do ADK. A sessão tem o mesmo id do pedido.

**API.** As rotas estão em `acessos/api.py`, e `acessos/servico.py` as liga ao `Runner`. A chamada volta quando o pedido conclui ou pausa.

**Trilha.** Os nós registram o pedido extraído, as perguntas, as respostas, a decisão do gestor e cada chamada aos sistemas (`Sistema._chamar`, em `acessos/sistemas.py`). O plugin do ADK (`acessos/auditoria.py`) acrescenta o que só o framework vê: respostas e erros do modelo e tentativas que falharam.

### Limitações do ADK e como foram contornadas

- **Cada tentativa que falha emite um evento com `error_code`**, mesmo que a seguinte dê certo. Tratar esse evento como erro derrubaria um pedido saudável. Por isso `Esteira._rodar` decide a situação pelo estado gravado e por exceções, e não pelos eventos.
- **O ADK não recusa a segunda resposta à mesma pausa.** O 409 vem do banco: `Banco.consumir_pendencia` retira a pendência com um `UPDATE` que só acerta uma vez.
- **A saída do agente não chega ao plugin como saída de nó.** O nó `conferir` grava o pedido extraído na trilha.
- **`create_request_input_response` fica em um módulo interno do ADK.** É mais um motivo para a versão exata estar fixada.
- **`FallbackModel` é experimental** e emite um aviso ao subir. Foi mantido porque a cota gratuita é por modelo: se um esgota, o próximo assume.

## Garantias

### 1. Quem decide acesso é a política

`acessos/politica.py`, `Politica.acessos_de`:

```python
previstos = self._somar(
    [self._regras["todos"], self._regras["por_time"][time], self._regras["por_nivel"][nivel]]
)
```

**Por que não depende do modelo:** `PedidoExtraido` (`acessos/interprete.py`) não tem campo de acesso. O modelo só influencia o time e o nível, que passam por `conferir_pedido` antes de chegar aqui.

### 2. Nada sensível sem o gestor

`acessos/fluxo.py`, `Fluxo.liberar_sensiveis`:

```python
if node_input.get("aprovado") is not True:
    return "nada a liberar"
```

- `Fluxo.pedir_aprovacao` abre a pendência com o gestor do time, que veio do diretório.
- `(planejar, (*criar, aprovar))`, em `Fluxo.montar`, faz os acessos comuns saírem enquanto a decisão não chega.
- `DatabaseSessionService` e `ResumabilityConfig`, em `acessos/servico.py`, permitem retomar a pausa depois de um reinício.

**Por que não depende do modelo:** a lista de sensíveis vem da política, e a decisão é um booleano lido por `_ler_decisao` (`acessos/servico.py`). Nenhum modelo roda depois de `conferir`.

### 3. Cada acesso acontece uma vez só

`acessos/sistemas.py`, `garantir_presentes`:

```python
atuais = await sistema.presentes(email, desejados)
await _todas([sistema.criar(email, r) for r in desejados if r not in atuais])
```

- **Toda tentativa consulta antes e escreve só a diferença.** Uma chamada que gravou e respondeu erro aparece na consulta seguinte e não é repetida. Na nuvem, que não tem chave de idempotência, essa é a única proteção, e ela conta com a premissa do enunciado de um pedido por vez.
- **Proteções próprias de cada sistema:** o chat recebe uma `Idempotency-Key` fixa por acesso (`Chat.criar`), o e-mail aceita 409 como "já está lá" (`Email.criar`) e o GitHub é idempotente.
- **`_todas` espera as escritas em voo** antes de deixar a falha subir, para a próxima consulta ver o estado final delas.
- **A repetição** é a `RetryConfig` `INSISTIR` (`acessos/fluxo.py`), aplicada a cada ramo. Ela insiste por cerca de dez minutos, e só em falhas que podem passar (`SistemaInstavel`).

**Por que não depende do modelo:** é só código e HTTP, e nenhuma chamada aos sistemas parte do agente.

### 4. Os quatro sistemas em paralelo

`acessos/fluxo.py`, `Fluxo.montar`:

```python
(planejar, (*criar, aprovar)),
(aprovar, liberar),
((*criar, liberar), JoinNode(name="juntar_admissao"), node(self.concluir, name="concluir_admissao")),
```

**Por que não depende do modelo:** é a forma do grafo.

### 5. Desligamento não deixa sobra

`acessos/sistemas.py`, `garantir_ausentes`:

```python
await _todas([sistema.remover(email, i) for ids in atuais.values() for i in ids])
if sobras := await sistema.presentes(email, candidatos):
    raise SistemaInstavel(f"{sistema.nome}: ainda há acessos após a remoção: {sorted(sobras)}")
```

- **A busca é ampla:** `Politica.tudo_que_existe` reúne todos os times e canais citados na política, inclusive os sensíveis. Na nuvem, saem todos os papéis da pessoa.
- **O ramo só termina quando uma nova consulta não encontra nada.** Se sobrou algo, `INSISTIR` tenta de novo.
- **Ninguém mais é afetado:** toda remoção leva o e-mail da pessoa ou o id de uma atribuição dela.

**Por que não depende do modelo:** o e-mail vem do diretório (`_conferir_desligamento`, em `acessos/conferencia.py`), e o que remover vem da política e dos próprios sistemas.

## Como rodar

**Pré-requisitos:** Python 3.12 ou superior, [uv](https://docs.astral.sh/uv/) e uma chave do [Google AI Studio](https://aistudio.google.com/apikey).

```bash
cp .env.example .env    # preencha GOOGLE_API_KEY
uv sync
```

| Variável | Obrigatória | O que é |
|---|---|---|
| `GOOGLE_API_KEY` | sim | Chave do Google AI Studio. |
| `GEMINI_MODELOS` | não | Modelos do intérprete, separados por vírgula e em ordem de preferência. Confira no AI Studio os limites de cada um no seu projeto. |

Suba cada serviço em um terminal, a partir da raiz do projeto:

```bash
uv run nimbus-sistemas      # http://localhost:8100
uv run nimbus-diretorio     # http://localhost:8765/mcp
uv run python -m acessos    # a API, em http://localhost:8000
```

Exemplo:

```bash
curl -X POST http://localhost:8000/pedidos -H 'Content-Type: application/json' \
  -d '{"texto": "Admissão da Carla Mendes, engenheira de software plena no time de Risco, início em 10/03."}'
```

### Conferências

```bash
uv run pytest testes_acessos                          # não precisa de chave
uv run python scripts/fluxo_avaliador.py --simulado   # passos 1 a 11 do enunciado, com um modelo falso
uv run python scripts/fluxo_avaliador.py              # os mesmos passos, com o Gemini
```

O roteiro sobe os três serviços sozinho, então as portas 8000, 8100 e 8765 precisam estar livres. Para apagar o histórico, pare a API e remova `var/pedidos.db*` e `var/sessoes.db*`.
