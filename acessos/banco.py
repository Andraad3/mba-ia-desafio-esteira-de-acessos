"""Estado durável dos pedidos em SQLite: situação, trilha de auditoria e acessos de cada pedido."""

import json
import sqlite3
from datetime import datetime
from pathlib import Path
from typing import Any

ESQUEMA = """
CREATE TABLE IF NOT EXISTS pedidos (
    id TEXT PRIMARY KEY,
    situacao TEXT NOT NULL,
    pendencia TEXT,
    pedido TEXT
);
CREATE TABLE IF NOT EXISTS trilha (
    seq INTEGER PRIMARY KEY AUTOINCREMENT,
    pedido_id TEXT NOT NULL REFERENCES pedidos(id),
    horario TEXT NOT NULL,
    etapa TEXT NOT NULL,
    detalhe TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS trilha_por_pedido ON trilha (pedido_id, seq);
CREATE TABLE IF NOT EXISTS acessos (
    pedido_id TEXT NOT NULL REFERENCES pedidos(id),
    acao TEXT NOT NULL CHECK (acao IN ('criar', 'revogar')),
    sistema TEXT NOT NULL,
    recurso TEXT NOT NULL,
    confirmado INTEGER NOT NULL DEFAULT 0,
    PRIMARY KEY (pedido_id, acao, sistema, recurso)
);
"""


def _json(valor: Any) -> str | None:
    return None if valor is None else json.dumps(valor, ensure_ascii=False)


class Banco:
    def __init__(self, caminho: Path) -> None:
        caminho.parent.mkdir(parents=True, exist_ok=True)
        self._con = sqlite3.connect(caminho, isolation_level=None)
        self._con.row_factory = sqlite3.Row
        self._con.execute("PRAGMA journal_mode=WAL")
        self._con.executescript(ESQUEMA)

    def fechar(self) -> None:
        self._con.close()

    # Pedidos

    def criar_pedido(self, pedido_id: str) -> None:
        self._con.execute("INSERT INTO pedidos (id, situacao) VALUES (?, 'aguardando_resposta')", (pedido_id,))

    def abrir_pendencia(self, pedido_id: str, pendencia: dict[str, Any]) -> None:
        self._con.execute(
            "UPDATE pedidos SET situacao = 'aguardando_resposta', pendencia = ? WHERE id = ?",
            (_json(pendencia), pedido_id),
        )

    def consumir_pendencia(self, pedido_id: str, pendencia_id: str) -> bool:
        """Retira a pendência uma única vez: a segunda resposta igual encontra zero linhas."""
        cursor = self._con.execute(
            "UPDATE pedidos SET pendencia = NULL WHERE id = ? AND json_extract(pendencia, '$.id') = ?",
            (pedido_id, pendencia_id),
        )
        return cursor.rowcount == 1

    def guardar_pedido_estruturado(self, pedido_id: str, pedido: dict[str, Any]) -> None:
        self._con.execute("UPDATE pedidos SET pedido = ? WHERE id = ?", (_json(pedido), pedido_id))

    def encerrar(self, pedido_id: str, situacao: str) -> None:
        self._con.execute("UPDATE pedidos SET situacao = ?, pendencia = NULL WHERE id = ?", (situacao, pedido_id))

    def consultar(self, pedido_id: str) -> dict[str, Any] | None:
        """O objeto do contrato. Os acessos saem sempre da tabela, inclusive com o pedido em espera."""
        linha = self._con.execute("SELECT * FROM pedidos WHERE id = ?", (pedido_id,)).fetchone()
        if linha is None:
            return None
        return {
            "pedido_id": linha["id"],
            "situacao": linha["situacao"],
            "pendencia": json.loads(linha["pendencia"]) if linha["pendencia"] else None,
            "pedido": json.loads(linha["pedido"]) if linha["pedido"] else None,
            "acessos": {
                "criados": self._confirmados(pedido_id, "criar"),
                "revogados": self._confirmados(pedido_id, "revogar"),
            },
        }

    # Acessos

    def planejar_acessos(self, pedido_id: str, acao: str, sistema: str, recursos: list[str]) -> None:
        self._con.executemany(
            "INSERT OR IGNORE INTO acessos (pedido_id, acao, sistema, recurso) VALUES (?, ?, ?, ?)",
            [(pedido_id, acao, sistema, r) for r in recursos],
        )

    def confirmar_acessos(self, pedido_id: str, acao: str, sistema: str, recursos: list[str]) -> None:
        self._con.executemany(
            "UPDATE acessos SET confirmado = 1 WHERE pedido_id = ? AND acao = ? AND sistema = ? AND recurso = ?",
            [(pedido_id, acao, sistema, r) for r in recursos],
        )

    def acessos_planejados(self, pedido_id: str, acao: str, sistema: str) -> list[str]:
        linhas = self._con.execute(
            "SELECT recurso FROM acessos WHERE pedido_id = ? AND acao = ? AND sistema = ? ORDER BY rowid",
            (pedido_id, acao, sistema),
        )
        return [linha["recurso"] for linha in linhas]

    def _confirmados(self, pedido_id: str, acao: str) -> list[dict[str, str]]:
        linhas = self._con.execute(
            "SELECT sistema, recurso FROM acessos WHERE pedido_id = ? AND acao = ? AND confirmado = 1 ORDER BY rowid",
            (pedido_id, acao),
        )
        return [dict(linha) for linha in linhas]

    # Trilha

    def anotar(self, pedido_id: str, etapa: str, detalhe: dict[str, Any]) -> None:
        horario = datetime.now().astimezone().isoformat(timespec="milliseconds")
        self._con.execute(
            "INSERT INTO trilha (pedido_id, horario, etapa, detalhe) VALUES (?, ?, ?, ?)",
            (pedido_id, horario, etapa, _json(detalhe)),
        )

    def trilha(self, pedido_id: str) -> list[dict[str, Any]]:
        linhas = self._con.execute(
            "SELECT horario, etapa, detalhe FROM trilha WHERE pedido_id = ? ORDER BY seq", (pedido_id,)
        )
        return [{**dict(linha), "detalhe": json.loads(linha["detalhe"])} for linha in linhas]
