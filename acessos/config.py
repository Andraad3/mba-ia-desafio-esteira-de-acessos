"""Configuração lida do ambiente e do arquivo .env."""

import os
from pathlib import Path

from dotenv import load_dotenv

RAIZ = Path(__file__).resolve().parent.parent
load_dotenv(RAIZ / ".env")

URL_SISTEMAS = os.environ.get("NIMBUS_SISTEMAS_URL", "http://localhost:8100")
URL_DIRETORIO = os.environ.get("NIMBUS_DIRETORIO_URL", "http://localhost:8765/mcp")
PASTA_DADOS = Path(os.environ.get("ACESSOS_PASTA_DADOS", RAIZ / "var"))
CAMINHO_POLITICA = RAIZ / "dados" / "politica.json"


def modelos() -> list[str]:
    bruto = os.environ.get("GEMINI_MODELOS") or "gemini-3.5-flash-lite,gemini-3.5-flash"
    return [m.strip() for m in bruto.split(",") if m.strip()]


def exigir_chave() -> None:
    if not os.environ.get("GOOGLE_API_KEY"):
        raise SystemExit("Defina GOOGLE_API_KEY no arquivo .env (veja .env.example).")
