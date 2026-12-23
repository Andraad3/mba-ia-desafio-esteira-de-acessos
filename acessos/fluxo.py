"""O grafo do pedido: um agente lê, o código decide, e os quatro sistemas são atendidos em paralelo."""

import asyncio
import json
from dataclasses import asdict
from functools import partial
from typing import Any

import httpx
from google.adk.agents.context import Context
from google.adk.events.request_input import RequestInput
from google.adk.workflow import START, BaseNode, JoinNode, RetryConfig, Workflow, node

from acessos.banco import Banco
from acessos.conferencia import Duvida, conferir_pedido
from acessos.diretorio import Anotar, Diretorio, DiretorioIndisponivel
from acessos.interprete import PedidoExtraido
from acessos.politica import SISTEMAS, Politica
from acessos.sistemas import CLASSES, Sistema, SistemaInstavel, garantir_ausentes, garantir_presentes

NOME = "esteira_de_acessos"

# Insiste por cerca de dez minutos em um sistema fora do ar antes de desistir.
INSISTIR = RetryConfig(
    max_attempts=120, initial_delay=0.5, backoff_factor=2, max_delay=5, jitter=0.2, exceptions=[SistemaInstavel]
)
INSISTIR_DIRETORIO = RetryConfig(max_attempts=5, initial_delay=0.5, max_delay=4, exceptions=[DiretorioIndisponivel])


class Fluxo:
    """Os nós de código. A sessão do ADK tem o mesmo id do pedido, e é assim que cada nó sabe de quem cuida."""

    def __init__(self, banco: Banco, politica: Politica, diretorio: Diretorio, http: httpx.AsyncClient) -> None:
        self._banco = banco
        self._politica = politica
        self._diretorio = diretorio
        self._http = http

    # Leitura e conferência

    async def reunir(self, ctx: Context, node_input: Any) -> str:
        """Entrega ao agente a conversa inteira e o catálogo, lido do diretório por MCP."""
        times = (await self._consultar(ctx, "listar_times"))["times"]
        cargos = await self._consultar(ctx, "listar_cargos")
        catalogo = {"times": [{"id": t["id"], "nome": t["nome"]} for t in times], **cargos}
        falas = "\n".join(f"{quem}: {texto}" for quem, texto in self._conversa(ctx.session.id))
        return f"Catálogo do diretório:\n{json.dumps(catalogo, ensure_ascii=False)}\n\nConversa:\n{falas}"

    async def conferir(self, ctx: Context, node_input: dict[str, Any]) -> dict[str, Any]:
        pedido_id = ctx.session.id
        extraido = PedidoExtraido.model_validate(node_input)
        self._banco.anotar(pedido_id, "pedido_extraido", extraido.model_dump())
        mensagens = [texto for quem, texto in self._conversa(pedido_id) if quem == "RH"]
        resultado = await conferir_pedido(extraido, mensagens, partial(self._consultar, ctx))
        if isinstance(resultado, Duvida):
            ctx.route = "perguntar"
            return {"mensagem": resultado.mensagem}
        self._banco.guardar_pedido_estruturado(pedido_id, resultado.pedido)
        self._banco.anotar(pedido_id, "pedido_estruturado", asdict(resultado))
        ctx.route = resultado.pedido["tipo"]
        return asdict(resultado)

    async def perguntar_ao_rh(self, ctx: Context, node_input: dict[str, Any]) -> RequestInput:
        pedido_id = ctx.session.id
        numero = sum(quem == "Esteira" for quem, _ in self._conversa(pedido_id)) + 1
        return self._pausar(
            pedido_id,
            "pergunta_ao_rh",
            {"id": f"{pedido_id}-pergunta-{numero}", "tipo": "dado_faltante", "mensagem": node_input["mensagem"]},
        )

    # Admissão

    async def planejar(self, ctx: Context, node_input: dict[str, Any]) -> dict[str, Any]:
        """Garantia 1: os acessos saem da política, a partir do time e do nível conferidos."""
        pedido = node_input["pedido"]
        comuns, sensiveis = self._politica.acessos_de(pedido["time"], pedido["nivel"])
        plano = {
            "email": node_input["email"],
            "gestor": node_input["gestor"],
            "comuns": comuns,
            "sensiveis": sensiveis,
        }
        self._banco.anotar(ctx.session.id, "acessos_previstos", plano)
        return plano

    async def _criar_em(self, sistema: str, ctx: Context, node_input: dict[str, Any]) -> str:
        await self._criar(ctx.session.id, sistema, node_input["email"], node_input["comuns"][sistema])
        return sistema

    async def pedir_aprovacao(self, ctx: Context, node_input: dict[str, Any]) -> Any:
        """Garantia 2: pausa só este ramo. Os irmãos criam os acessos comuns enquanto o gestor não decide."""
        sensiveis = node_input["sensiveis"]
        if not sensiveis:
            return {"aprovado": False}
        pedido_id, gestor = ctx.session.id, node_input["gestor"]
        ctx.state["a_liberar"] = {"email": node_input["email"], "acessos": sensiveis}
        lista = [{"sistema": s, "recurso": r} for s, recursos in sensiveis.items() for r in recursos]
        nomes = ", ".join(f"{a['recurso']} ({a['sistema']})" for a in lista)
        return self._pausar(
            pedido_id,
            "aprovacao_solicitada",
            {
                "id": f"{pedido_id}-aprovacao",
                "tipo": "aprovacao",
                "mensagem": f"{gestor['nome']}, você aprova {nomes} para {node_input['email']}?",
                "gestor": gestor,
                "acessos": lista,
            },
        )

    async def liberar_sensiveis(self, ctx: Context, node_input: dict[str, Any]) -> str:
        if node_input.get("aprovado") is not True:
            return "nada a liberar"
        liberar = ctx.state["a_liberar"]
        tarefas = [self._criar(ctx.session.id, s, liberar["email"], rs) for s, rs in liberar["acessos"].items()]
        falhas = [r for r in await asyncio.gather(*tarefas, return_exceptions=True) if isinstance(r, BaseException)]
        if falhas:
            raise falhas[0]
        return "liberados"

    # Desligamento

    async def _revogar_em(self, sistema: str, ctx: Context, node_input: dict[str, Any]) -> str:
        """Garantia 5: varre tudo o que a política conhece, e não só o que o time da pessoa daria."""
        pedido_id, email = ctx.session.id, node_input["email"]
        candidatos = self._politica.tudo_que_existe()[sistema]
        cliente = self._sistema(sistema, pedido_id)
        atuais = await cliente.presentes(email, candidatos)
        # Anotado antes de remover: se a remoção grava e responde erro, a próxima consulta já não o mostra.
        self._banco.planejar_acessos(pedido_id, "revogar", sistema, list(atuais))
        await garantir_ausentes(cliente, email, atuais, candidatos)
        planejados = self._banco.acessos_planejados(pedido_id, "revogar", sistema)
        self._banco.confirmar_acessos(pedido_id, "revogar", sistema, planejados)
        return sistema

    async def concluir(self, ctx: Context, node_input: Any) -> str:
        self._banco.encerrar(ctx.session.id, "concluido")
        self._banco.anotar(ctx.session.id, "pedido_concluido", self._banco.consultar(ctx.session.id)["acessos"])
        return "concluido"

    # Grafo

    def montar(self, interprete: BaseNode) -> Workflow:
        reunir = node(self.reunir, name="reunir", retry_config=INSISTIR_DIRETORIO)
        conferir = node(self.conferir, name="conferir", retry_config=INSISTIR_DIRETORIO)
        perguntar = node(self.perguntar_ao_rh, name="perguntar_ao_rh")
        planejar = node(self.planejar, name="planejar")
        aprovar = node(self.pedir_aprovacao, name="pedir_aprovacao")
        liberar = node(self.liberar_sensiveis, name="liberar_sensiveis", retry_config=INSISTIR)
        criar = tuple(self._ramo("criar", self._criar_em, s) for s in SISTEMAS)
        revogar = tuple(self._ramo("revogar", self._revogar_em, s) for s in SISTEMAS)
        return Workflow(
            name=NOME,
            edges=[
                (START, reunir, interprete, conferir),
                (conferir, {"perguntar": perguntar, "admissao": planejar, "desligamento": revogar}),
                (perguntar, reunir),
                (planejar, (*criar, aprovar)),
                (aprovar, liberar),
                ((*criar, liberar), JoinNode(name="juntar_admissao"), node(self.concluir, name="concluir_admissao")),
                (revogar, JoinNode(name="juntar_desligamento"), node(self.concluir, name="concluir_desligamento")),
            ],
        )

    @staticmethod
    def _ramo(verbo: str, metodo: Any, sistema: str) -> BaseNode:
        async def ramo(ctx: Context, node_input: dict[str, Any]) -> str:
            return await metodo(sistema, ctx, node_input)

        return node(ramo, name=f"{verbo}_{sistema}", retry_config=INSISTIR)

    # Apoio

    async def _criar(self, pedido_id: str, sistema: str, email: str, recursos: list[str]) -> None:
        self._banco.planejar_acessos(pedido_id, "criar", sistema, recursos)
        await garantir_presentes(self._sistema(sistema, pedido_id), email, recursos)
        self._banco.confirmar_acessos(pedido_id, "criar", sistema, recursos)

    def _pausar(self, pedido_id: str, etapa: str, pendencia: dict[str, Any]) -> RequestInput:
        self._banco.abrir_pendencia(pedido_id, pendencia)
        self._banco.anotar(pedido_id, etapa, pendencia)
        return RequestInput(interrupt_id=pendencia["id"], message=pendencia["mensagem"])

    def _conversa(self, pedido_id: str) -> list[tuple[str, str]]:
        """Pedido, perguntas e respostas, lidos da trilha: valem também depois de um reinício."""
        falas = {
            "pedido_recebido": ("RH", "texto"),
            "resposta_do_rh": ("RH", "texto"),
            "pergunta_ao_rh": ("Esteira", "mensagem"),
        }
        return [
            (falas[item["etapa"]][0], item["detalhe"][falas[item["etapa"]][1]])
            for item in self._banco.trilha(pedido_id)
            if item["etapa"] in falas
        ]

    def _anotador(self, pedido_id: str) -> Anotar:
        return partial(self._banco.anotar, pedido_id)

    def _sistema(self, nome: str, pedido_id: str) -> Sistema:
        return CLASSES[nome](self._http, self._anotador(pedido_id))

    async def _consultar(self, ctx: Context, ferramenta: str, **argumentos: str) -> dict[str, Any]:
        return await self._diretorio.consultar(self._anotador(ctx.session.id), ferramenta, **argumentos)
