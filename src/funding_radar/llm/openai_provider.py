"""Adaptador OpenAI / compatibles (Azure OpenAI, servidores locales con API compatible).

Usa JSON mode y valida la respuesta con Pydantic en nuestro lado, para no depender de
funcionalidades específicas de cada proveedor compatible.
"""
from __future__ import annotations

import json
from typing import TypeVar

from pydantic import BaseModel, ValidationError

from funding_radar.llm.base import LLMError, LLMProvider
from funding_radar.settings import Settings

M = TypeVar("M", bound=BaseModel)


class OpenAIProvider(LLMProvider):
    name = "openai"

    def __init__(self, settings: Settings):
        try:
            import openai
        except ImportError as e:  # pragma: no cover
            raise LLMError("Instala el extra 'llm': pip install funding-radar[llm]") from e
        if not settings.llm_model:
            raise LLMError("Define FR_LLM_MODEL para el proveedor openai")
        key = settings.openai_api_key.get_secret_value() if settings.openai_api_key else None
        self._openai = openai
        self.client = openai.OpenAI(api_key=key, base_url=settings.openai_base_url, max_retries=3)
        self.model = settings.llm_model

    def complete_structured(self, *, system: str, user: str, schema: type[M], max_tokens: int = 8000) -> M:
        schema_txt = json.dumps(schema.model_json_schema(), ensure_ascii=False)
        try:
            resp = self.client.chat.completions.create(
                model=self.model,
                response_format={"type": "json_object"},
                max_tokens=max_tokens,
                messages=[
                    {"role": "system", "content": system + "\nResponde SOLO con un objeto JSON que cumpla este "
                                                           "JSON Schema:\n" + schema_txt},
                    {"role": "user", "content": user},
                ],
            )
        except self._openai.OpenAIError as e:
            raise LLMError(f"Error del proveedor OpenAI: {e}") from e
        content = resp.choices[0].message.content or ""
        try:
            return schema.model_validate_json(content)
        except ValidationError as e:
            raise LLMError(f"Salida no válida según el esquema: {e}") from e
