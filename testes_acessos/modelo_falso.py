"""Um Gemini de mentira, por regras, para exercitar todo o resto sem gastar cota."""

import json
import re
from collections.abc import AsyncGenerator

from google.adk.agents import LlmAgent
from google.adk.models import BaseLlm, LlmRequest, LlmResponse
from google.genai import types

from acessos.interprete import criar_interprete


class ModeloFalso(BaseLlm):
    model: str = "falso"
    respostas: list[str] = []  # quando houver, saem antes das regras

    async def generate_content_async(
        self, llm_request: LlmRequest, stream: bool = False
    ) -> AsyncGenerator[LlmResponse, None]:
        entrada = llm_request.contents[-1].parts[0].text
        saida = self.respostas.pop(0) if self.respostas else json.dumps(_extrair(entrada))
        yield LlmResponse(content=types.Content(role="model", parts=[types.Part(text=saida)]))


def _extrair(entrada: str) -> dict[str, str | None]:
    falas = [linha[4:] for linha in entrada.splitlines() if linha.startswith("RH: ")]
    texto = "\n".join(falas)
    minusculo = texto.lower()
    desligamento = "desligamento" in minusculo
    pessoa = re.search(r"d[aoe] ([A-ZÁÉ]\w+ [A-Z]\w+)", texto)
    times = re.findall(r"time (?:de |do )?(\w+)", minusculo)
    cargos = {"engenheir": "engenheiro-de-software", "analista": "analista-de-produto"}
    niveis = {"plen": "pleno", "sênior": "senior", "júnior": "junior"}
    return {
        "tipo": "desligamento" if desligamento else "admissao",
        "pessoa": pessoa.group(1) if pessoa else None,
        "time": times[-1] if times else None,
        "cargo": None if desligamento else next((v for k, v in cargos.items() if k in minusculo), None),
        "nivel": None if desligamento else next((v for k, v in niveis.items() if k in minusculo), None),
    }


def interprete_falso(*respostas: str) -> LlmAgent:
    return criar_interprete(["x"]).clone(update={"model": ModeloFalso(respostas=list(respostas))})
