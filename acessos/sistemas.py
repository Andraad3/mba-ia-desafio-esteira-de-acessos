"""Garantias 3 e 5: cada sistema é levado ao estado desejado, e nunca recebe a mesma escrita duas vezes.

Toda tentativa começa consultando o que a pessoa já tem e escreve só a diferença. Assim, uma
chamada que gravou e respondeu erro é percebida na tentativa seguinte, e não repetida.
"""

import asyncio
import time
from collections.abc import Callable, Coroutine
from typing import Any
from urllib.parse import quote

import httpx

from acessos.politica import CONTA

Anotar = Callable[[str, dict[str, Any]], None]
# Recurso que a pessoa tem -> identificadores das remoções necessárias para tirá-lo.
Presentes = dict[str, list[str]]


class SistemaInstavel(Exception):
    """Falha que uma nova tentativa pode resolver. A escrita pode ou não ter sido aplicada."""


class RespostaInesperada(Exception):
    """Resposta que repetir não conserta, como um 422."""


class Sistema:
    nome: str

    def __init__(self, http: httpx.AsyncClient, anotar: Anotar) -> None:
        self._http = http
        self._anotar = anotar

    async def presentes(self, email: str, candidatos: list[str]) -> Presentes:
        raise NotImplementedError

    async def criar(self, email: str, recurso: str) -> None:
        raise NotImplementedError

    async def remover(self, email: str, identificador: str) -> None:
        raise NotImplementedError

    async def _chamar(self, metodo: str, caminho: str, aceitos: tuple[int, ...], **opcoes: Any) -> Any:
        detalhe: dict[str, Any] = {"sistema": self.nome, "chamada": f"{metodo} {caminho}"}
        if "json" in opcoes:
            detalhe["corpo"] = opcoes["json"]
        inicio = time.monotonic()
        try:
            resposta = await self._http.request(metodo, caminho, **opcoes)
        except httpx.TransportError as erro:
            self._anotar("chamada_sistema", {**detalhe, "status": None, "resultado": type(erro).__name__})
            raise SistemaInstavel(f"{self.nome}: {type(erro).__name__}") from erro

        corpo = _corpo(resposta)
        aceita = resposta.status_code in aceitos
        self._anotar(
            "chamada_sistema",
            {
                **detalhe,
                "status": resposta.status_code,
                "resultado": "ok" if aceita else "erro",
                "resposta": corpo,
                "duracao_ms": round((time.monotonic() - inicio) * 1000),
            },
        )
        if aceita:
            return corpo
        mensagem = f"{self.nome}: {metodo} {caminho} respondeu {resposta.status_code}"
        if resposta.status_code >= 500 or resposta.status_code in (408, 429):
            raise SistemaInstavel(mensagem)
        raise RespostaInesperada(mensagem)


class Email(Sistema):
    nome = "email"

    async def presentes(self, email: str, candidatos: list[str]) -> Presentes:
        contas = (await self._chamar("GET", "/email/contas", (200,)))["contas"]
        return {CONTA: [email]} if email in contas else {}

    async def criar(self, email: str, recurso: str) -> None:
        # 409 quer dizer que a conta já está lá, que é o que se queria.
        await self._chamar("POST", "/email/contas", (201, 409), json={"email": email})

    async def remover(self, email: str, identificador: str) -> None:
        await self._chamar("DELETE", f"/email/contas/{_url(identificador)}", (204, 404))


class GitHub(Sistema):
    nome = "github"

    async def presentes(self, email: str, candidatos: list[str]) -> Presentes:
        listas = await asyncio.gather(
            *(self._chamar("GET", f"/github/times/{_url(t)}/membros", (200,)) for t in candidatos)
        )
        return {t: [t] for t, lista in zip(candidatos, listas) if email in lista["membros"]}

    async def criar(self, email: str, recurso: str) -> None:
        await self._chamar("PUT", f"/github/times/{_url(recurso)}/membros/{_url(email)}", (200,))

    async def remover(self, email: str, identificador: str) -> None:
        await self._chamar("DELETE", f"/github/times/{_url(identificador)}/membros/{_url(email)}", (204,))


class Chat(Sistema):
    nome = "chat"

    async def presentes(self, email: str, candidatos: list[str]) -> Presentes:
        listas = await asyncio.gather(
            *(self._chamar("GET", f"/chat/canais/{_url(c)}/membros", (200,)) for c in candidatos)
        )
        return {c: [c] for c, lista in zip(candidatos, listas) if any(r["email"] == email for r in lista["registros"])}

    async def criar(self, email: str, recurso: str) -> None:
        # A chave depende só do acesso, e não da tentativa: repetir devolve o registro anterior.
        await self._chamar(
            "POST",
            f"/chat/canais/{_url(recurso)}/membros",
            (200, 201),
            json={"email": email},
            headers={"Idempotency-Key": f"admissao:{recurso}:{email}"},
        )

    async def remover(self, email: str, identificador: str) -> None:
        await self._chamar("DELETE", f"/chat/canais/{_url(identificador)}/membros/{_url(email)}", (204,))


class Nuvem(Sistema):
    """Sem chave de idempotência: a consulta antes de cada escrita é a única proteção."""

    nome = "nuvem"

    async def presentes(self, email: str, candidatos: list[str]) -> Presentes:
        # Ignora os candidatos: no desligamento, papel fora da política também precisa sair.
        lista = await self._chamar("GET", "/nuvem/papeis", (200,), params={"email": email})
        presentes: Presentes = {}
        for atribuicao in lista["atribuicoes"]:
            if atribuicao["email"] == email:
                presentes.setdefault(atribuicao["papel"], []).append(atribuicao["id"])
        return presentes

    async def criar(self, email: str, recurso: str) -> None:
        await self._chamar("POST", "/nuvem/papeis", (201,), json={"email": email, "papel": recurso})

    async def remover(self, email: str, identificador: str) -> None:
        await self._chamar("DELETE", f"/nuvem/papeis/{_url(identificador)}", (204, 404))


CLASSES: dict[str, type[Sistema]] = {c.nome: c for c in (Email, GitHub, Chat, Nuvem)}


async def garantir_presentes(sistema: Sistema, email: str, desejados: list[str]) -> None:
    """Cria o que falta. Uma falha sobe depois que todas as escritas em voo terminaram."""
    if not desejados:
        return
    atuais = await sistema.presentes(email, desejados)
    await _todas([sistema.criar(email, r) for r in desejados if r not in atuais])


async def garantir_ausentes(sistema: Sistema, email: str, atuais: Presentes, candidatos: list[str]) -> None:
    """Remove tudo o que a pessoa tem no sistema e confere que não sobrou nada."""
    await _todas([sistema.remover(email, i) for ids in atuais.values() for i in ids])
    if sobras := await sistema.presentes(email, candidatos):
        raise SistemaInstavel(f"{sistema.nome}: ainda há acessos após a remoção: {sorted(sobras)}")


async def _todas(escritas: list[Coroutine[Any, Any, None]]) -> None:
    # Sem return_exceptions, uma falha abandonaria escritas em voo, e a próxima
    # consulta poderia não enxergar o que elas ainda vão gravar.
    erros = [r for r in await asyncio.gather(*escritas, return_exceptions=True) if isinstance(r, BaseException)]
    graves = [e for e in erros if not isinstance(e, SistemaInstavel)]
    if erros:
        raise (graves or erros)[0]


def _url(trecho: str) -> str:
    return quote(trecho, safe="@")


def _corpo(resposta: httpx.Response) -> Any:
    try:
        return resposta.json() if resposta.content else None
    except ValueError:
        return resposta.text[:200]
