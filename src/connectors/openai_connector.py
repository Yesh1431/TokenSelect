"""OpenAI SDK connector (used when a model has no endpoint_url and provider == 'openai')."""

import os
import time
from typing import Any, Dict, Optional

from .base import BaseConnector, ModelResponse


class OpenAIConnector(BaseConnector):
    """Connector for OpenAI models via the official SDK."""

    @property
    def provider_name(self) -> str:
        return 'openai'

    def __init__(self, api_key: Optional[str] = None, base_url: Optional[str] = None):
        self.api_key = api_key or os.getenv('OPENAI_API_KEY')
        if not self.api_key:
            raise ValueError("OpenAI API key is required (set OPENAI_API_KEY)")
        try:
            import openai
        except ImportError as exc:  # pragma: no cover - depends on env
            raise ValueError("The 'openai' package is not installed") from exc

        client_kwargs: Dict[str, Any] = {'api_key': self.api_key}
        resolved_base_url = base_url or os.getenv('OPENAI_BASE_URL')
        if resolved_base_url:
            client_kwargs['base_url'] = resolved_base_url
        self.client = openai.AsyncOpenAI(**client_kwargs)

    async def generate(
        self,
        prompt: str,
        model: str = 'gpt-4o-mini',
        temperature: float = 0.7,
        max_tokens: Optional[int] = None,
        **kwargs,
    ) -> ModelResponse:
        start = time.perf_counter()
        try:
            response = await self.client.chat.completions.create(
                model=model,
                messages=[{'role': 'user', 'content': prompt}],
                temperature=temperature,
                max_tokens=max_tokens,
                **kwargs,
            )
        except Exception as exc:  # SDK raises many error types
            return ModelResponse.error(model, self.provider_name, str(exc),
                                       (time.perf_counter() - start) * 1000)

        usage = response.usage
        return ModelResponse(
            response_text=response.choices[0].message.content or '',
            input_tokens=usage.prompt_tokens if usage else 0,
            output_tokens=usage.completion_tokens if usage else 0,
            total_tokens=usage.total_tokens if usage else 0,
            latency_ms=(time.perf_counter() - start) * 1000,
            model_name=model,
            provider=self.provider_name,
            finish_reason=response.choices[0].finish_reason,
            raw_response={'id': response.id, 'created': response.created},
        )
