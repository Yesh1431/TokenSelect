"""Provider-agnostic connector that calls any configured HTTP endpoint."""

import asyncio
import json
import os
import time
from typing import Any, Dict, Optional

import httpx

from .base import BaseConnector, ModelResponse
from .response_mapper import get_int, get_path
from .token_estimator import estimate_tokens

REQUEST_FORMATS = ('openai_compatible', 'anthropic_compatible', 'custom_json')
AUTH_TYPES = ('bearer', 'api_key', 'x_api_key', 'none')

# Response-path defaults per request format, used when the config leaves them empty.
FORMAT_DEFAULTS = {
    'openai_compatible': {
        'response_text_path': 'choices.0.message.content',
        'usage_input_path': 'usage.prompt_tokens',
        'usage_output_path': 'usage.completion_tokens',
        'usage_total_path': 'usage.total_tokens',
        'finish_reason_path': 'choices.0.finish_reason',
    },
    'anthropic_compatible': {
        'response_text_path': 'content.0.text',
        'usage_input_path': 'usage.input_tokens',
        'usage_output_path': 'usage.output_tokens',
        'usage_total_path': None,
        'finish_reason_path': 'stop_reason',
    },
    'custom_json': {},
}

RETRYABLE_STATUS = {408, 409, 425, 429, 500, 502, 503, 504}
MAX_RETRY_AFTER = 60.0  # seconds; caps a server's Retry-After so a run can't stall for long


def _retry_after_seconds(resp: httpx.Response) -> Optional[float]:
    value = resp.headers.get('retry-after')
    try:
        return max(0.0, float(value)) if value is not None else None
    except ValueError:
        return None  # HTTP-date form: fall back to exponential backoff


class EndpointConfigError(ValueError):
    pass


def _render_template(template: Any, values: Dict[str, Any]) -> Any:
    """Replace ``{{name}}`` placeholders in every string of a JSON structure."""
    if isinstance(template, str):
        whole = template.strip()
        for key, value in values.items():
            if whole == '{{%s}}' % key:
                return value  # keep non-string types (e.g. max_tokens int)
        for key, value in values.items():
            template = template.replace('{{%s}}' % key, '' if value is None else str(value))
        return template
    if isinstance(template, dict):
        return {k: _render_template(v, values) for k, v in template.items()}
    if isinstance(template, list):
        return [_render_template(v, values) for v in template]
    return template


class GenericHTTPConnector(BaseConnector):
    """Calls the endpoint described by a model config (a ``Model`` row as a dict)."""

    def __init__(self, config: Dict[str, Any], client: Optional[httpx.AsyncClient] = None):
        self.config = dict(config)
        self._client = client
        self.validate_config()

    @property
    def provider_name(self) -> str:
        return self.config.get('provider') or 'http'

    @property
    def request_format(self) -> str:
        return self.config.get('request_format') or 'openai_compatible'

    def _path(self, name: str) -> Optional[str]:
        return self.config.get(name) or FORMAT_DEFAULTS.get(self.request_format, {}).get(name)

    def validate_config(self) -> None:
        if not self.config.get('endpoint_url'):
            raise EndpointConfigError('endpoint_url is required')
        if self.request_format not in REQUEST_FORMATS:
            raise EndpointConfigError(f'Unsupported request_format: {self.request_format}')
        if self.request_format == 'custom_json':
            if not self.config.get('request_template'):
                raise EndpointConfigError('custom_json requires request_template')
            if not self.config.get('response_text_path'):
                raise EndpointConfigError('custom_json requires response_text_path')
            self._template()  # fail fast on invalid JSON
        auth_type = self.config.get('auth_type') or 'bearer'
        if auth_type not in AUTH_TYPES:
            raise EndpointConfigError(f'Unsupported auth_type: {auth_type}')

    def _template(self) -> Any:
        template = self.config.get('request_template')
        if isinstance(template, str):
            try:
                return json.loads(template)
            except json.JSONDecodeError as exc:
                raise EndpointConfigError(f'request_template is not valid JSON: {exc}') from exc
        return template

    # ------------------------------------------------------------ request

    def build_headers(self) -> Dict[str, str]:
        headers = {'Content-Type': 'application/json'}
        auth_type = self.config.get('auth_type') or 'bearer'
        if auth_type == 'none':
            return headers
        env_var = self.config.get('auth_env_var')
        key = os.getenv(env_var) if env_var else None
        if not key:
            raise EndpointConfigError(
                f"auth_type '{auth_type}' needs an API key: set auth_env_var and that environment variable"
            )
        if auth_type == 'bearer':
            headers['Authorization'] = f'Bearer {key}'
        elif auth_type == 'x_api_key':
            headers['x-api-key'] = key
            if self.request_format == 'anthropic_compatible':
                headers['anthropic-version'] = '2023-06-01'
        else:  # api_key
            headers['api-key'] = key
        return headers

    def build_payload(self, prompt: str, model: str, temperature: float, max_tokens: Optional[int]) -> Dict[str, Any]:
        messages = [{'role': 'user', 'content': prompt}]
        if self.request_format == 'openai_compatible':
            payload: Dict[str, Any] = {'model': model, 'messages': messages, 'temperature': temperature}
            if max_tokens:
                payload['max_tokens'] = max_tokens
            return payload
        if self.request_format == 'anthropic_compatible':
            return {'model': model, 'messages': messages, 'temperature': temperature,
                    'max_tokens': max_tokens or 1024}
        return _render_template(self._template(), {
            'prompt': prompt, 'model': model, 'temperature': temperature, 'max_tokens': max_tokens or 1024,
        })

    # ------------------------------------------------------------ response

    def normalize_response(self, raw: Any, prompt: str, model: str, latency_ms: float) -> ModelResponse:
        text = get_path(raw, self._path('response_text_path'))
        finish = get_path(raw, self._path('finish_reason_path'))
        if text is None:
            message = f"response_text_path '{self._path('response_text_path')}' not found in response"
            if finish == 'length':  # e.g. a reasoning model spent max_tokens before answering
                message = 'No answer: hit max_tokens before any output (finish_reason=length)'
            return ModelResponse.error(model, self.provider_name, message, latency_ms)
        text = text if isinstance(text, str) else json.dumps(text)

        input_tokens = get_int(raw, self._path('usage_input_path'))
        output_tokens = get_int(raw, self._path('usage_output_path'))
        total_tokens = get_int(raw, self._path('usage_total_path'))
        estimated = False
        if input_tokens is None:
            input_tokens, estimated = estimate_tokens(prompt), True
        if output_tokens is None:
            output_tokens, estimated = estimate_tokens(text), True
        if total_tokens is None or estimated:
            total_tokens = input_tokens + output_tokens

        return ModelResponse(
            response_text=text,
            input_tokens=input_tokens,
            output_tokens=output_tokens,
            total_tokens=total_tokens,
            latency_ms=latency_ms,
            model_name=model,
            provider=self.provider_name,
            tokens_estimated=estimated,
            finish_reason=finish if isinstance(finish, str) else None,
            raw_response=raw if isinstance(raw, dict) else {'response': raw},
        )

    # ------------------------------------------------------------ call

    async def generate(
        self,
        prompt: str,
        model: Optional[str] = None,
        temperature: float = 0.7,
        max_tokens: Optional[int] = None,
        **kwargs,
    ) -> ModelResponse:
        model = model or self.config.get('model_name') or ''
        start = time.perf_counter()
        try:
            headers = self.build_headers()
            payload = self.build_payload(prompt, model, temperature, max_tokens)
        except EndpointConfigError as exc:
            return ModelResponse.error(model, self.provider_name, str(exc))

        method = (self.config.get('http_method') or 'POST').upper()
        timeout = float(self.config.get('timeout_seconds') or 60)
        attempts = 1 + max(0, int(self.config.get('retry_count') or 0))
        client = self._client or httpx.AsyncClient(timeout=timeout)
        last_error = 'request not sent'
        try:
            for attempt in range(attempts):
                retry_after: Optional[float] = None
                start = time.perf_counter()
                try:
                    resp = await client.request(
                        method, self.config['endpoint_url'], json=payload, headers=headers, timeout=timeout,
                    )
                except httpx.HTTPError as exc:
                    last_error = f'{type(exc).__name__}: {exc}'
                else:
                    latency_ms = (time.perf_counter() - start) * 1000
                    if resp.is_success:
                        try:
                            raw = resp.json()
                        except ValueError:
                            return ModelResponse.error(model, self.provider_name,
                                                       'Endpoint returned non-JSON body', latency_ms)
                        return self.normalize_response(raw, prompt, model, latency_ms)
                    last_error = f'HTTP {resp.status_code}: {resp.text[:500]}'
                    if resp.status_code not in RETRYABLE_STATUS:
                        return ModelResponse.error(model, self.provider_name, last_error, latency_ms)
                    retry_after = _retry_after_seconds(resp)
                if attempt < attempts - 1:
                    backoff = min(2 ** attempt * 0.5, 8)
                    await asyncio.sleep(min(retry_after, MAX_RETRY_AFTER) if retry_after is not None else backoff)
            return ModelResponse.error(model, self.provider_name, last_error,
                                       (time.perf_counter() - start) * 1000)
        finally:
            if self._client is None:
                await client.aclose()
