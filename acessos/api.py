"""As quatro rotas do contrato."""

from collections.abc import AsyncIterator, Callable
from contextlib import asynccontextmanager
from typing import Annotated, Any, Literal

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel, StringConstraints

from acessos.servico import Esteira, PedidoNaoExiste, PendenciaNaoExiste, RespostaInvalida

Texto = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1)]


class NovoPedido(BaseModel):
    texto: Texto


class Resposta(BaseModel):
    pendencia_id: str
    resposta: dict[str, Any]


class Acessos(BaseModel):
    criados: list[dict[str, str]]
    revogados: list[dict[str, str]]


class Pedido(BaseModel):
    pedido_id: str
    situacao: Literal["aguardando_resposta", "concluido", "falhou"]
    pendencia: dict[str, Any] | None
    pedido: dict[str, str] | None
    acessos: Acessos


class ItemDaTrilha(BaseModel):
    horario: str
    etapa: str
    detalhe: dict[str, Any]


ERROS: dict[type[Exception], tuple[int, str]] = {
    PedidoNaoExiste: (404, "pedido não encontrado"),
    PendenciaNaoExiste: (409, "não existe pendência com esse id nesse pedido"),
    RespostaInvalida: (422, ""),
}


def criar_app(criar_esteira: Callable[[], Esteira]) -> FastAPI:
    @asynccontextmanager
    async def vida(app: FastAPI) -> AsyncIterator[None]:
        app.state.esteira = criar_esteira()
        yield
        await app.state.esteira.fechar()

    app = FastAPI(title="Esteira de acessos da Nimbus", lifespan=vida)

    async def tratar(_: Request, erro: Exception) -> JSONResponse:
        status, mensagem = ERROS[type(erro)]
        return JSONResponse(status_code=status, content={"erro": mensagem or str(erro)})

    for tipo in ERROS:
        app.add_exception_handler(tipo, tratar)

    @app.post("/pedidos", status_code=201, response_model=Pedido)
    async def abrir(corpo: NovoPedido) -> Any:
        return await app.state.esteira.abrir(corpo.texto)

    @app.post("/pedidos/{pedido_id}/respostas", response_model=Pedido)
    async def responder(pedido_id: str, corpo: Resposta) -> Any:
        return await app.state.esteira.responder(pedido_id, corpo.pendencia_id, corpo.resposta)

    @app.get("/pedidos/{pedido_id}", response_model=Pedido)
    async def consultar(pedido_id: str) -> Any:
        return app.state.esteira.consultar(pedido_id)

    @app.get("/pedidos/{pedido_id}/trilha", response_model=list[ItemDaTrilha])
    async def trilha(pedido_id: str) -> Any:
        return app.state.esteira.trilha(pedido_id)

    return app
