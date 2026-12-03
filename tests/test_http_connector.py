import asyncio

import httpx
import pytest

from src.connectors import ConnectorFactory, EndpointConfigError, GenericHTTPConnector

from .conftest import make_transport, openai_body

BASE = {
    'model_id': 'kimi', 'provider': 'Kimi', 'model_name': 'kimi-k2',
    'endpoint_url': 'https://llm.example/v1/chat/completions',
    'auth_type': 'bearer', 'auth_env_var': 'TEST_LLM_KEY', 'retry_count': 0,
}


def run(connector, prompt='ping'):
    return asyncio.run(connector.generate(prompt=prompt))


def connector(config, handler):
    return GenericHTTPConnector(config, client=httpx.AsyncClient(transport=make_transport(handler)))


@pytest.fixture(autouse=True)
def api_key(monkeypatch):
    monkeypatch.setenv('TEST_LLM_KEY', 'secret-123')


def test_openai_compatible_request_and_usage():
    seen = {}

    def handler(payload, request):
        seen['payload'], seen['auth'] = payload, request.headers.get('authorization')
        return httpx.Response(200, json=openai_body('pong', 7, 3))

    resp = run(connector(BASE, handler))
    assert resp.status == 'success'
    assert resp.response_text == 'pong'
    assert (resp.input_tokens, resp.output_tokens, resp.total_tokens) == (7, 3, 10)
    assert resp.tokens_estimated is False
    assert resp.finish_reason == 'stop'
    assert seen['auth'] == 'Bearer secret-123'
    assert seen['payload']['model'] == 'kimi-k2'
    assert seen['payload']['messages'] == [{'role': 'user', 'content': 'ping'}]


def test_missing_usage_falls_back_to_estimate():
    resp = run(connector(BASE, lambda p, r: httpx.Response(200, json=openai_body('a b c d', usage=False))))
    assert resp.status == 'success'
    assert resp.tokens_estimated is True
    assert resp.input_tokens > 0 and resp.output_tokens > 0
    assert resp.total_tokens == resp.input_tokens + resp.output_tokens


def test_custom_json_template_and_paths():
    config = {**BASE, 'request_format': 'custom_json', 'auth_type': 'none',
              'request_template': '{"input": "{{prompt}}", "opts": {"max": "{{max_tokens}}"}}',
              'response_text_path': 'output.text', 'usage_input_path': 'meta.in',
              'usage_output_path': 'meta.out'}
    seen = {}

    def handler(payload, request):
        seen['payload'] = payload
        return httpx.Response(200, json={'output': {'text': 'ok'}, 'meta': {'in': 4, 'out': 1}})

    resp = run(connector(config, handler), prompt='hello')
    assert seen['payload'] == {'input': 'hello', 'opts': {'max': 1024}}
    assert resp.response_text == 'ok' and resp.total_tokens == 5


def test_anthropic_compatible_defaults():
    config = {**BASE, 'request_format': 'anthropic_compatible', 'auth_type': 'x_api_key'}
    seen = {}

    def handler(payload, request):
        seen['headers'] = request.headers
        return httpx.Response(200, json={'content': [{'type': 'text', 'text': 'yo'}],
                                         'usage': {'input_tokens': 5, 'output_tokens': 2},
                                         'stop_reason': 'end_turn'})

    resp = run(connector(config, handler))
    assert resp.response_text == 'yo' and resp.total_tokens == 7
    assert seen['headers']['x-api-key'] == 'secret-123'


def test_http_error_is_error_response_not_exception():
    resp = run(connector(BASE, lambda p, r: httpx.Response(401, text='bad key')))
    assert resp.status == 'error'
    assert 'HTTP 401' in resp.error_message


def test_retries_transient_errors(monkeypatch):
    real_sleep = asyncio.sleep
    monkeypatch.setattr('src.connectors.http_connector.asyncio.sleep', lambda *_: real_sleep(0))
    calls = []

    def handler(payload, request):
        calls.append(1)
        return httpx.Response(503) if len(calls) == 1 else httpx.Response(200, json=openai_body())

    resp = run(connector({**BASE, 'retry_count': 1}, handler))
    assert resp.status == 'success' and len(calls) == 2


def test_missing_key_env_var_is_error(monkeypatch):
    monkeypatch.delenv('TEST_LLM_KEY')
    resp = run(connector(BASE, lambda p, r: httpx.Response(200, json=openai_body())))
    assert resp.status == 'error' and 'API key' in resp.error_message


def test_bad_text_path_is_error():
    config = {**BASE, 'response_text_path': 'nope.here'}
    resp = run(connector(config, lambda p, r: httpx.Response(200, json=openai_body())))
    assert resp.status == 'error' and 'nope.here' in resp.error_message


@pytest.mark.parametrize('override, message', [
    ({'endpoint_url': None}, 'endpoint_url'),
    ({'request_format': 'soap'}, 'request_format'),
    ({'request_format': 'custom_json'}, 'request_template'),
    ({'request_format': 'custom_json', 'request_template': '{bad', 'response_text_path': 'x'}, 'valid JSON'),
])
def test_invalid_configs_rejected(override, message):
    with pytest.raises(EndpointConfigError, match=message):
        GenericHTTPConnector({**BASE, **override})


def test_factory_routes_endpoint_configs_to_http_connector():
    assert isinstance(ConnectorFactory.for_model(BASE), GenericHTTPConnector)
    with pytest.raises(ValueError, match='Unknown provider'):
        ConnectorFactory.for_model({'provider': 'kimi', 'model_name': 'x'})


def test_retry_after_header_is_honoured(monkeypatch):
    waits = []

    async def fake_sleep(seconds):
        waits.append(seconds)

    monkeypatch.setattr('src.connectors.http_connector.asyncio.sleep', fake_sleep)
    calls = []

    def handler(payload, request):
        calls.append(1)
        if len(calls) == 1:
            return httpx.Response(429, headers={'Retry-After': '7'}, text='rate limited')
        return httpx.Response(200, json=openai_body())

    resp = run(connector({**BASE, 'retry_count': 1}, handler))
    assert resp.status == 'success' and waits == [7.0]


def test_empty_answer_at_token_limit_is_explained():
    body = {'choices': [{'message': {'role': 'assistant', 'content': None}, 'finish_reason': 'length'}]}
    resp = run(connector(BASE, lambda p, r: httpx.Response(200, json=body)))
    assert resp.status == 'error' and 'finish_reason=length' in resp.error_message
