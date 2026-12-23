"""Sobe a API: uv run python -m acessos"""

import uvicorn

from acessos import config
from acessos.api import criar_app
from acessos.interprete import criar_interprete
from acessos.servico import Esteira


def main() -> None:
    config.exigir_chave()

    def criar_esteira() -> Esteira:
        interprete = criar_interprete(config.modelos())
        return Esteira(config.PASTA_DADOS, config.URL_SISTEMAS, config.URL_DIRETORIO, interprete)

    uvicorn.run(criar_app(criar_esteira), host="127.0.0.1", port=8000)


if __name__ == "__main__":
    main()
