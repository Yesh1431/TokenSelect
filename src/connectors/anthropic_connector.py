"""Anthropic SDK connector (used when a model has no endpoint_url and provider == 'anthropic')."""

import os
import time
from typing import Any, Dict, Optional

from .base import BaseConnector, ModelResponse


class AnthropicConnector(BaseConnector):
    """Connector for Anthropic models via the official SDK."""

    @property
    def provider_name(self) -> str:
        return 'anthropic'

    def __init__(self, api_key: Optional[str] = None, base_url: Optional[str] = None):
        self.api_key = api_key or os.getenv('ANTHROPIC_API_KEY')
        if not self.api_key:
            raise ValueError("Anthropic API key is required (set ANTHROPIC_API_KEY)")
        try:
            import anthropic
        except ImportError as exc:  # pragma: no cover - depends on env
            raise ValueError("The 'anthropic' package is not installed") from exc

        client_kwargs: Dict[str, Any] = {'api_key': self.api_key}
        resolved_base_url = base_url or os.getenv('ANTHROPIC_BASE_URL')
        if resolved_base_url:
            client_kwargs['base_url'] = resolved_base_url
        self.client = anthropic.AsyncAnthropic(**client_kwargs)

    async def generate(
        self,
        prompt: str,
        model: str = 'claude-sonnet-5-5',
        temperature: float = 0.7,
        max_tokens: Optional[int] = None,
        **kwargs,
    ) -> ModelResponse:
        start = time.perf_counter()
        try:
            response = await self.client.messages.create(
                model=model,
                max_tokens=max_tokens or 1024,
                temperature=temperature,
                messages=[{'role': 'user', 'content': prompt}],
                **kwargs,
            )
        except Exception as exc:  # SDK raises many error types
            return ModelResponse.error(model, self.provider_name, str(exc),
                                       (time.perf_counter() - start) * 1000)

        input_tokens = response.usage.input_tokens if response.usage else 0
        output_tokens = response.usage.output_tokens if response.usage else 0
        text = ''.join(getattr(block, 'text', '') for block in response.content)
        return ModelResponse(
            response_text=text,
            input_tokens=input_tokens,
            output_tokens=output_tokens,
            total_tokens=input_tokens + output_tokens,
            latency_ms=(time.perf_counter() - start) * 1000,
            model_name=model,
            provider=self.provider_name,
            finish_reason=response.stop_reason,
            raw_response={'id': response.id, 'type': response.type},
        )
