"""Sobe os serviços da Nimbus como processos à parte, em portas livres, com a espera reduzida."""

import os
import socket
import subprocess
import sys
import time
from collections.abc import Iterator

import httpx
import pytest


def _porta_livre() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


@pytest.fixture(scope="session")
def servicos() -> Iterator[tuple[str, str]]:
    sistemas, diretorio = _porta_livre(), _porta_livre()
    uvicorn = [sys.executable, "-m", "uvicorn", "--log-level", "warning", "--port"]
    ambiente = {**os.environ, "NIMBUS_ESPERA_MS": "60"}
    processos = [
        subprocess.Popen([*uvicorn, str(sistemas), "nimbus.sistemas:app"], env=ambiente),
        subprocess.Popen([*uvicorn, str(diretorio), "--factory", "nimbus.diretorio_mcp:mcp.streamable_http_app"]),
    ]
    try:
        for porta in (sistemas, diretorio):
            _esperar(porta)
        yield f"http://127.0.0.1:{sistemas}", f"http://127.0.0.1:{diretorio}/mcp"
    finally:
        for processo in processos:
            processo.terminate()
        for processo in processos:
            processo.wait(10)


def _esperar(porta: int) -> None:
    limite = time.monotonic() + 20
    while time.monotonic() < limite:
        with socket.socket() as s:
            if s.connect_ex(("127.0.0.1", porta)) == 0:
                return
        time.sleep(0.1)
    raise RuntimeError(f"nada respondeu na porta {porta}")


@pytest.fixture
def nimbus(servicos: tuple[str, str]) -> Iterator[httpx.Client]:
    with httpx.Client(base_url=servicos[0]) as cliente:
        cliente.post("/admin/reset").raise_for_status()
        yield cliente
