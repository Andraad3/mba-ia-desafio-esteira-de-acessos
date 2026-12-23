"""Confere, em código, o que o modelo extraiu: contra o diretório (por MCP) e contra o texto do RH.

Existir no diretório não basta. Se o RH escreve "Jurídico" e o modelo devolve "risco", o valor
existe, mas ninguém o pediu. Por isso cada valor também precisa ter sido citado pelo RH.
"""

import re
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import Any

from acessos.interprete import PedidoExtraido
from acessos.politica import email_corporativo, sem_acento

Consultar = Callable[..., Awaitable[dict[str, Any]]]

LIGACOES = {"de", "da", "do", "das", "dos", "a", "o", "e"}
ABREVIACOES = {"jr": "junior", "pl": "pleno", "sr": "senior", "sra": "senior"}


@dataclass
class Conferido:
    pedido: dict[str, str]
    email: str
    gestor: dict[str, str] | None = None


@dataclass
class Duvida:
    mensagem: str


def _palavras(texto: str) -> list[str]:
    return [p for p in re.findall(r"[a-z0-9]+", sem_acento(texto)) if p not in LIGACOES]


def _igual(escrita: str, oficial: str) -> bool:
    """Aceita flexão de gênero e número: plena/pleno, produtos/produto."""
    if escrita == oficial:
        return True
    raiz = oficial[:-1] if oficial[-1] in "ao" else oficial
    return len(raiz) >= 4 and re.fullmatch(re.escape(raiz) + "(a|o)?s?", escrita) is not None


def _nivel_citado(nivel: str, palavra: str) -> bool:
    return _igual(ABREVIACOES.get(palavra, palavra), sem_acento(nivel))


def _achar(oficiais: list[str], palavras: list[str]) -> int | None:
    """Posição em que a sequência oficial aparece, aceitando "eng." por "engenheiro"."""
    for i in range(len(palavras) - len(oficiais) + 1):
        trecho = palavras[i : i + len(oficiais)]
        if all(_igual(e, o) or (len(e) >= 3 and o.startswith(e)) for e, o in zip(trecho, oficiais)):
            return i
    return None


class TextoDoRH:
    def __init__(self, mensagens: list[str], cargos: list[str], niveis: list[str]) -> None:
        todas = [_palavras(m) for m in mensagens]
        self._niveis = [p for palavras in todas for p in palavras]
        # Sem os níveis no meio, "engenheira sênior de software" vira uma sequência contígua.
        self._sem_nivel = [[p for p in ps if not any(_nivel_citado(n, p) for n in niveis)] for ps in todas]
        # Sem os cargos, o "dados" de "engenheiro de dados" não passa por time Dados.
        self._sem_cargo = [self._tirar_cargos(ps, cargos) for ps in self._sem_nivel]

    @staticmethod
    def _tirar_cargos(palavras: list[str], cargos: list[str]) -> list[str]:
        restantes = list(palavras)
        for cargo in map(_palavras, cargos):
            while (i := _achar(cargo, restantes)) is not None:
                restantes[i : i + len(cargo)] = ["|"]
        return restantes

    def cita_nivel(self, nivel: str) -> bool:
        return any(_nivel_citado(nivel, p) for p in self._niveis)

    def cita_cargo(self, cargo: str) -> bool:
        return any(_achar(_palavras(cargo), ps) is not None for ps in self._sem_nivel)

    def cita_time(self, time: str) -> bool:
        oficiais = _palavras(time)
        return any(
            all(_igual(e, o) for e, o in zip(ps[i:], oficiais))
            for ps in self._sem_cargo
            for i in range(len(ps) - len(oficiais) + 1)
        )

    def cita_pessoa(self, pessoa: str) -> bool:
        return set(_palavras(pessoa)) <= set(self._niveis)


async def conferir_pedido(
    extraido: PedidoExtraido, mensagens_rh: list[str], consultar: Consultar
) -> Conferido | Duvida:
    pessoa = (extraido.pessoa or "").strip()
    if extraido.tipo is None:
        return Duvida("O pedido é de admissão ou de desligamento? Informe também o nome completo da pessoa.")
    if not pessoa or not TextoDoRH(mensagens_rh, [], []).cita_pessoa(pessoa):
        return Duvida("Qual é o nome completo da pessoa?")
    if extraido.tipo == "desligamento":
        return await _conferir_desligamento(pessoa, consultar)
    return await _conferir_admissao(extraido, pessoa, mensagens_rh, consultar)


async def _conferir_desligamento(pessoa: str, consultar: Consultar) -> Conferido | Duvida:
    achado = await consultar("consultar_colaborador", nome_ou_email=pessoa)
    if not achado["encontrado"]:
        return Duvida(f"Não encontrei {pessoa} no diretório. Qual é o nome completo ou o e-mail de quem está saindo?")
    return Conferido({"tipo": "desligamento", "pessoa": achado["nome"]}, achado["email"])


async def _conferir_admissao(
    extraido: PedidoExtraido, pessoa: str, mensagens_rh: list[str], consultar: Consultar
) -> Conferido | Duvida:
    catalogo = await consultar("listar_cargos")
    cargos = {c["id"]: c["nome"] for c in catalogo["cargos"]}
    niveis: list[str] = catalogo["niveis"]
    texto = TextoDoRH(mensagens_rh, list(cargos.values()), niveis)
    perguntas: list[str] = []

    try:
        email = email_corporativo(pessoa)
    except ValueError:
        email = ""
        perguntas.append(f"Qual é o nome completo de {pessoa}, com sobrenome?")

    time = await consultar("consultar_time", nome_ou_id=extraido.time) if extraido.time else {"encontrado": False}
    if not time["encontrado"] or not texto.cita_time(time["nome"]):
        validos = ", ".join(t["nome"] for t in (await consultar("listar_times"))["times"])
        perguntas.append(f"Qual é o time de {pessoa}? Os times que existem são: {validos}.")

    cargo = next((i for i, nome in cargos.items() if _mesmo(extraido.cargo, i, nome)), None)
    if cargo is None or not texto.cita_cargo(cargos[cargo]):
        perguntas.append(f"Qual é o cargo de {pessoa}? Os cargos que existem são: {', '.join(cargos.values())}.")

    nivel = next((n for n in niveis if _mesmo(extraido.nivel, n)), None)
    if nivel is None or not texto.cita_nivel(nivel):
        perguntas.append(f"Qual é o nível de {pessoa}? Os níveis que existem são: {', '.join(niveis)}.")

    if perguntas or cargo is None or nivel is None:
        return Duvida(" ".join(perguntas))

    # Outra pessoa ativa com o mesmo endereço herdaria os acessos em silêncio.
    if (await consultar("consultar_colaborador", nome_ou_email=email))["encontrado"]:
        return Duvida(
            f"O endereço {email} já é de alguém no diretório. Confirma o nome completo de quem está entrando?"
        )
    return Conferido(
        {"tipo": "admissao", "pessoa": pessoa, "time": time["id"], "cargo": cargo, "nivel": nivel},
        email,
        {"nome": time["gestor"]["nome"], "email": time["gestor"]["email"]},
    )


def _mesmo(valor: str | None, *oficiais: str) -> bool:
    return bool(valor) and any(_palavras(valor or "") == _palavras(o) for o in oficiais)
