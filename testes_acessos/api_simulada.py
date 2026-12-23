"""A API de verdade com o modelo falso: uv run python -m testes_acessos.api_simulada"""

import uvicorn

from acessos import config
from acessos.api import criar_app
from acessos.servico import Esteira
from testes_acessos.modelo_falso import interprete_falso

if __name__ == "__main__":
    app = criar_app(lambda: Esteira(config.PASTA_DADOS, config.URL_SISTEMAS, config.URL_DIRETORIO, interprete_falso()))
    uvicorn.run(app, host="127.0.0.1", port=8000, log_level="warning")
