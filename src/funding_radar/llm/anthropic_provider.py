"""Adaptador Anthropic (Claude). Salida estructurada validada con Pydantic vía `messages.parse`.

Se activa el fallback server-side ante rechazos (`fallbacks="default"`), de modo que si el modelo
principal declina una petición, la API la reintenta con otro modelo dentro de la misma llamada.
"""
from __future__ import annotations

import logging
from typing import TypeVar

from pydantic import BaseModel, ValidationError

from funding_radar.llm.base import LLMError, LLMProvider
from funding_radar.settings import Settings

log = logging.getLogger(__name__)
M = TypeVar("M", bound=BaseModel)

DEFAULT_MODEL = "claude-opus-5-5"


class AnthropicProvider(LLMProvider):
    name = "anthropic"

    def __init__(self, settings: Settings):
        try:
            import anthropic
        except ImportError as e:  # pragma: no cover
            raise LLMError("Instala el extra 'llm': pip install funding-radar[llm]") from e
        self._anthropic = anthropic
        api_key = settings.anthropic_api_key.get_secret_value() if settings.anthropic_api_key else None
        # Sin api_key explícita, el SDK resuelve ANTHROPIC_API_KEY / perfiles del entorno.
        self.client = anthropic.Anthropic(api_key=api_key, max_retries=3) if api_key else anthropic.Anthropic(max_retries=3)
        self.model = settings.llm_model or DEFAULT_MODEL

    def complete_structured(self, *, system: str, user: str, schema: type[M], max_tokens: int = 8000) -> M:
        a = self._anthropic
        try:
            response = self.client.beta.messages.parse(
                model=self.model,
                max_tokens=max_tokens,
                system=system,
                messages=[{"role": "user", "content": user}],
                output_format=schema,
                output_config={"effort": "medium"},
                betas=["server-side-fallback-2026-07-01"],
                fallbacks="default",
            )
        except a.RateLimitError as e:
            raise LLMError(f"Límite de peticiones del proveedor: {e}") from e
        except a.APIStatusError as e:
            raise LLMError(f"Error de API ({e.status_code}): {e.message}") from e
        except a.APIConnectionError as e:
            raise LLMError(f"Error de conexión con el proveedor: {e}") from e
        except ValidationError as e:
            raise LLMError(f"Salida no válida según el esquema: {e}") from e

        if response.stop_reason == "refusal":
            raise LLMError("El modelo rechazó la petición")
        if response.stop_reason == "max_tokens":
            raise LLMError("Salida truncada (max_tokens)")
        parsed = response.parsed_output
        if parsed is None:
            raise LLMError("Respuesta sin salida estructurada")
        return parsed
