"""Liga a API ao Runner do ADK: abre pedidos, devolve respostas às pausas e consulta."""

import asyncio
import logging
import uuid
from pathlib import Path
from typing import Any

import httpx
from google.adk.apps import App, ResumabilityConfig
from google.adk.runners import Runner
from google.adk.sessions import DatabaseSessionService
from google.adk.workflow import BaseNode
from google.adk.workflow.utils._workflow_hitl_utils import create_request_input_response
from google.genai import types

from acessos.auditoria import PluginDeAuditoria
from acessos.banco import Banco
from acessos.diretorio import Diretorio
from acessos.fluxo import NOME, Fluxo
from acessos.politica import Politica

USUARIO = "rh"
log = logging.getLogger(__name__)


class PedidoNaoExiste(Exception):
    pass


class PendenciaNaoExiste(Exception):
    pass


class RespostaInvalida(Exception):
    pass


class Esteira:
    def __init__(self, pasta: Path, url_sistemas: str, url_diretorio: str, interprete: BaseNode) -> None:
        self._banco = Banco(pasta / "pedidos.db")
        self._http = httpx.AsyncClient(base_url=url_sistemas, timeout=30)
        fluxo = Fluxo(self._banco, Politica(), Diretorio(url_diretorio), self._http)
        # A sessão em disco é o que permite retomar uma pausa depois de reiniciar a API.
        self._sessoes = DatabaseSessionService(db_url=f"sqlite+aiosqlite:///{pasta / 'sessoes.db'}")
        self._runner = Runner(
            app=App(
                name=NOME,
                root_agent=fluxo.montar(interprete),
                plugins=[PluginDeAuditoria(self._banco)],
                resumability_config=ResumabilityConfig(is_resumable=True),
            ),
            session_service=self._sessoes,
        )
        self._um_por_vez = asyncio.Lock()

    async def fechar(self) -> None:
        await self._runner.close()
        await self._http.aclose()
        self._banco.fechar()

    async def abrir(self, texto: str) -> dict[str, Any]:
        async with self._um_por_vez:
            pedido_id = uuid.uuid4().hex
            await self._sessoes.create_session(app_name=NOME, user_id=USUARIO, session_id=pedido_id)
            self._banco.criar_pedido(pedido_id)
            self._banco.anotar(pedido_id, "pedido_recebido", {"texto": texto})
            await self._rodar(pedido_id, types.Part(text=texto))
            return self.consultar(pedido_id)

    async def responder(self, pedido_id: str, pendencia_id: str, resposta: dict[str, Any]) -> dict[str, Any]:
        async with self._um_por_vez:
            pendencia = self.consultar(pedido_id)["pendencia"]
            if pendencia is None or pendencia["id"] != pendencia_id:
                raise PendenciaNaoExiste(pendencia_id)
            if pendencia["tipo"] == "aprovacao":
                etapa, entrada = "decisao_do_gestor", _ler_decisao(resposta)
                detalhe = {**entrada, "gestor": pendencia["gestor"], "acessos": pendencia["acessos"]}
            else:
                etapa, entrada = "resposta_do_rh", _ler_texto(resposta)
                detalhe = entrada
            # O ADK aceita responder duas vezes à mesma pausa. Quem garante o 409 é o banco.
            if not self._banco.consumir_pendencia(pedido_id, pendencia_id):
                raise PendenciaNaoExiste(pendencia_id)
            self._banco.anotar(pedido_id, etapa, {"pendencia_id": pendencia_id, **detalhe})
            await self._rodar(pedido_id, create_request_input_response(pendencia_id, entrada))
            return self.consultar(pedido_id)

    def consultar(self, pedido_id: str) -> dict[str, Any]:
        pedido = self._banco.consultar(pedido_id)
        if pedido is None:
            raise PedidoNaoExiste(pedido_id)
        return pedido

    def trilha(self, pedido_id: str) -> list[dict[str, Any]]:
        self.consultar(pedido_id)
        return self._banco.trilha(pedido_id)

    async def _rodar(self, pedido_id: str, parte: types.Part) -> None:
        """Roda até o pedido concluir ou pausar. Uma pausa deixa os ramos irmãos chegarem ao fim."""
        mensagem = types.Content(role="user", parts=[parte])
        erro: str | None = None
        try:
            async for _ in self._runner.run_async(user_id=USUARIO, session_id=pedido_id, new_message=mensagem):
                # Eventos com error_code são ignorados aqui: o ADK emite um a cada tentativa que falha,
                # inclusive nas que depois dão certo. O plugin os leva para a trilha.
                pass
        except Exception as e:
            log.exception("pedido %s interrompido", pedido_id)
            erro = f"{type(e).__name__}: {e}"[:500]

        pedido = self.consultar(pedido_id)
        parado_sem_motivo = pedido["situacao"] == "aguardando_resposta" and pedido["pendencia"] is None
        if erro or parado_sem_motivo:
            self._banco.encerrar(pedido_id, "falhou")
            self._banco.anotar(pedido_id, "pedido_falhou", {"erro": erro or "o fluxo parou sem concluir"})


def _ler_decisao(resposta: dict[str, Any]) -> dict[str, Any]:
    if not isinstance(resposta.get("aprovado"), bool):
        raise RespostaInvalida('Responda a aprovação com {"aprovado": true} ou {"aprovado": false}.')
    return {"aprovado": resposta["aprovado"]}


def _ler_texto(resposta: dict[str, Any]) -> dict[str, Any]:
    texto = resposta.get("texto")
    if not isinstance(texto, str) or not texto.strip():
        raise RespostaInvalida('Responda a pergunta com {"texto": "..."}.')
    return {"texto": texto}
