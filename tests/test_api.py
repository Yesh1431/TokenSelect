import httpx
import pytest
from fastapi.testclient import TestClient

from src.api.app import app
from src.connectors import ConnectorFactory, GenericHTTPConnector

from .conftest import make_transport, openai_body

MODEL = {'model_id': 'fake', 'provider': 'Fake', 'model_name': 'fake-1', 'auth_type': 'none',
         'endpoint_url': 'https://fake.local/v1/chat/completions', 'retry_count': 0,
         'pricing_input_per_1k': 0.5, 'pricing_output_per_1k': 1.5}


@pytest.fixture
def client(global_memory_db, monkeypatch):
    def for_model(config):
        transport = make_transport(lambda p, r: httpx.Response(200, json=openai_body('Paris', 10, 5)))
        return GenericHTTPConnector(config, client=httpx.AsyncClient(transport=transport))
    monkeypatch.setattr(ConnectorFactory, 'for_model', staticmethod(for_model))
    with TestClient(app) as c:
        yield c


def test_register_list_and_duplicate(client):
    assert client.post('/models', json=MODEL).status_code == 201
    assert client.post('/models', json=MODEL).status_code == 409
    models = client.get('/models').json()['models']
    assert [m['model_id'] for m in models] == ['fake']


def test_invalid_endpoint_config_is_422(client):
    bad = {**MODEL, 'request_format': 'custom_json'}  # no template
    assert client.post('/models', json=bad).status_code == 422


def test_test_endpoint_returns_normalized_response(client):
    client.post('/models', json=MODEL)
    body = client.post('/models/fake/test', json={}).json()
    assert body['status'] == 'success' and body['response_text'] == 'Paris'
    assert client.post('/models/ghost/test', json={}).status_code == 404


def test_benchmark_flow(client):
    client.post('/models', json=MODEL)
    run = client.post('/benchmark/run', json={
        'name': 'geo',
        'models': [{'model_id': 'fake'}],
        'prompts': [{'prompt_text': 'Capital of France?', 'expected_output': 'Paris'}],
    }).json()
    assert run['status'] == 'completed'

    results = client.get(f"/benchmark/{run['run_id']}").json()['results']
    assert len(results) == 1 and results[0]['quality_score'] == 1.0

    rec = client.post('/recommend', json={'run_id': run['run_id']}).json()
    assert rec['recommendations']['best_balanced']['model_id'] == 'fake'
    assert rec['quality_available'] is True

    assert client.get('/benchmarks').json()['runs'][0]['run_id'] == run['run_id']


def test_unknown_run_is_404(client):
    assert client.get('/benchmark/nope').status_code == 404
    assert client.post('/recommend', json={'run_id': 'nope'}).status_code == 404


def test_api_metadata_declares_proprietary_license(client):
    info = client.get('/openapi.json').json()['info']
    assert info['license']['name'] == 'Proprietary'
