"""Cliente do diretório da empresa. O único caminho até ele é o servidor MCP."""

import asyncio
from collections.abc import Callable
from typing import Any

from mcp import ClientSession
from mcp.client.streamable_http import streamable_http_client

Anotar = Callable[[str, dict[str, Any]], None]


class DiretorioIndisponivel(Exception):
    pass


class Diretorio:
    def __init__(self, url: str, limite_segundos: float = 15.0) -> None:
        self._url = url
        self._limite = limite_segundos

    async def consultar(self, anotar: Anotar, ferramenta: str, **argumentos: str) -> dict[str, Any]:
        try:
            async with asyncio.timeout(self._limite):
                async with streamable_http_client(self._url) as (leitura, escrita, _):
                    async with ClientSession(leitura, escrita) as sessao:
                        await sessao.initialize()
                        resposta = await sessao.call_tool(ferramenta, argumentos)
        except Exception as erro:
            raise DiretorioIndisponivel(f"{ferramenta}: {type(erro).__name__}") from erro
        if resposta.isError or not isinstance(resposta.structuredContent, dict):
            raise DiretorioIndisponivel(f"{ferramenta}: resposta inválida do servidor MCP")
        resultado = resposta.structuredContent
        anotar("consulta_diretorio", {"ferramenta": ferramenta, "argumentos": argumentos, "resultado": resultado})
        return resultado
