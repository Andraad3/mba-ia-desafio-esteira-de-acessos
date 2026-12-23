"""Plugin do ADK que leva para a trilha o que acontece dentro do framework: modelo, nós e tentativas."""

from typing import Any

from google.adk.agents.callback_context import CallbackContext
from google.adk.agents.invocation_context import InvocationContext
from google.adk.events import Event
from google.adk.models import LlmRequest, LlmResponse
from google.adk.plugins.base_plugin import BasePlugin

from acessos.banco import Banco


class PluginDeAuditoria(BasePlugin):
    def __init__(self, banco: Banco) -> None:
        super().__init__(name="auditoria")
        self._banco = banco

    async def after_model_callback(
        self, *, callback_context: CallbackContext, llm_response: LlmResponse
    ) -> LlmResponse | None:
        if not llm_response.partial:
            uso = llm_response.usage_metadata
            detalhe: dict[str, Any] = {
                "modelo": llm_response.model_version,
                "tokens": uso.total_token_count if uso else None,
                "erro": llm_response.error_message,
            }
            self._banco.anotar(callback_context.session.id, "modelo_respondeu", detalhe)
        return None

    async def on_model_error_callback(
        self, *, callback_context: CallbackContext, llm_request: LlmRequest, error: Exception
    ) -> LlmResponse | None:
        detalhe = {"modelo": llm_request.model, "erro": f"{type(error).__name__}: {error}"[:500]}
        self._banco.anotar(callback_context.session.id, "modelo_falhou", detalhe)
        return None

    async def on_event_callback(self, *, invocation_context: InvocationContext, event: Event) -> Event | None:
        if event.error_code:
            detalhe = {"no": event.node_info.path, "erro": f"{event.error_code}: {event.error_message}"[:500]}
            self._banco.anotar(invocation_context.session.id, "tentativa_falhou", detalhe)
        return None
