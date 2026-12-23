"""Garantia 1: a política, aplicada em código, é a única fonte de acessos."""

import json
import re
import unicodedata
from pathlib import Path
from typing import Any

from acessos.config import CAMINHO_POLITICA

# Acessos agrupados por sistema: {"email": ["conta"], "github": [...], "chat": [...], "nuvem": [...]}
Acessos = dict[str, list[str]]

SISTEMAS = ("email", "github", "chat", "nuvem")
CONTA = "conta"
CAMPO_NA_POLITICA = {"github": "times_github", "chat": "canais", "nuvem": "papeis_nuvem"}


def sem_acento(texto: str) -> str:
    decomposto = unicodedata.normalize("NFKD", texto.casefold())
    return "".join(c for c in decomposto if not unicodedata.combining(c))


def email_corporativo(nome: str) -> str:
    """Primeiro nome e último sobrenome, sem acentos: 'Ana Paula d'Ávila' vira ana.davila@nimbus.dev."""
    partes = [p for p in (re.sub(r"[^a-z0-9-]", "", sem_acento(p)) for p in nome.split()) if p]
    if len(partes) < 2:
        raise ValueError("é preciso ter nome e sobrenome")
    return f"{partes[0]}.{partes[-1]}@nimbus.dev"


class Politica:
    def __init__(self, caminho: Path = CAMINHO_POLITICA) -> None:
        self._regras: dict[str, Any] = json.loads(caminho.read_text(encoding="utf-8"))

    def acessos_de(self, time: str, nivel: str) -> tuple[Acessos, Acessos]:
        """Soma `todos`, o bloco do time e o do nível, e devolve (comuns, sensíveis)."""
        # Índice direto de propósito: time ou nível fora da política é erro, não "sem acessos".
        previstos = self._somar(
            [self._regras["todos"], self._regras["por_time"][time], self._regras["por_nivel"][nivel]]
        )
        marcados = self._somar([self._regras["sensiveis"]])
        comuns = {s: [r for r in previstos[s] if r not in marcados[s]] for s in SISTEMAS}
        sensiveis = {s: [r for r in previstos[s] if r in marcados[s]] for s in SISTEMAS}
        return comuns, {s: recursos for s, recursos in sensiveis.items() if recursos}

    def tudo_que_existe(self) -> Acessos:
        """Todo recurso citado em qualquer bloco: é o que o desligamento precisa varrer."""
        regras = self._regras
        blocos = [regras["todos"], *regras["por_time"].values(), *regras["por_nivel"].values(), regras["sensiveis"]]
        return self._somar(blocos)

    @staticmethod
    def _somar(blocos: list[dict[str, Any]]) -> Acessos:
        soma: Acessos = {"email": [CONTA] if any(b.get("email") for b in blocos) else []}
        for sistema, campo in CAMPO_NA_POLITICA.items():
            soma[sistema] = list(dict.fromkeys(r for b in blocos for r in b.get(campo, [])))
        return soma
