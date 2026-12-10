"""Catalog sync, suite cases, context utilization and the live API."""

import asyncio

import httpx
import pytest
from fastapi.testclient import TestClient

from src import catalog
from src.api.app import app
from src.benchmarks.cases import build_prompts, list_suites, load_suite, needle_case
from src.connectors import ConnectorFactory, GenericHTTPConnector
from src.storage import Database, init_db, repository
from src.storage import db as global_db
from src.suite import prepare_suite

from .conftest import make_transport, openai_body

CATALOG = [
    {'id': 'vendor/small:free', 'name': 'Small (free)', 'context_length': 1000,
     'pricing': {'prompt': '0', 'completion': '0'}},
    {'id': 'big/frontier', 'name': 'Frontier', 'context_length': 1_000_000,
     'pricing': {'prompt': '0.000003', 'completion': '0.000015'}},
]
SUITE = {'name': 'test', 'free_models': ['vendor/small:free'], 'frontier_models': ['big/frontier', 'gone/model'],
         'max_tokens': 16, 'qa': [{'case_id': 'q1', 'prompt': 'Capital of France?', 'expected': 'Paris'}],
         'needle_sizes': [1000]}


def catalog_client():
    return httpx.Client(transport=httpx.MockTransport(lambda r: httpx.Response(200, json={'data': CATALOG})))


def fake_connectors(monkeypatch, prompt_tokens=250):
    monkeypatch.setenv('OPENROUTER_API_KEY', 'test-key')
    def for_model(config):
        transport = make_transport(lambda p, r: httpx.Response(200, json=openai_body('Paris', prompt_tokens, 2)))
        return GenericHTTPConnector(config, client=httpx.AsyncClient(transport=transport))
    monkeypatch.setattr(ConnectorFactory, 'for_model', staticmethod(for_model))


def test_needle_case_hides_code_word_near_target_size():
    case = needle_case(8000)
    assert case['case_id'] == 'needle-8k' and case['context_size'] == 8000
    assert case['expected_output'] in case['prompt_text']
    assert 7000 * 4 < len(case['prompt_text']) < 8200 * 4


def test_build_prompts_and_bundled_suite():
    prompts = build_prompts(SUITE)
    assert [p['case_id'] for p in prompts] == ['q1', 'needle-1k']
    assert 'free' in list_suites() and load_suite('free')['free_models']
    with pytest.raises(ValueError):
        load_suite('nope')


def test_catalog_sync_free_active_frontier_specs_only(session):
    result = catalog.sync_suite_models(session, SUITE, client=catalog_client())
    assert result == {'free': ['vendor/small:free'], 'frontier': ['big/frontier'], 'missing': ['gone/model']}
    free = repository.get_model(session, 'vendor/small:free')
    frontier = repository.get_model(session, 'big/frontier')
    assert free.active_flag and free.endpoint_url == catalog.OPENROUTER_CHAT_URL
    assert free.auth_env_var == 'OPENROUTER_API_KEY' and free.context_window == 1000
    assert not frontier.active_flag and frontier.endpoint_url is None
    assert frontier.pricing_input_per_1k == pytest.approx(0.003)


def test_suite_run_records_context_utilization(session, monkeypatch):
    fake_connectors(monkeypatch, prompt_tokens=250)
    catalog.sync_suite_models(session, SUITE, client=catalog_client())
    monkeypatch.setattr('src.suite.load_suite', lambda name: SUITE)
    runner, prepared = prepare_suite(session, 'test')
    assert len(prepared.pairs) == 2  # 2 prompts x 1 free model; frontier is never called
    asyncio.run(runner.execute(prepared))
    rows = repository.get_run_requests(session, prepared.run_id)
    assert {r['status'] for r in rows} == {'success'}
    assert {r['context_utilization'] for r in rows} == {0.25}  # 250 / 1000
    assert repository.get_run(session, prepared.run_id).total_requests == 2


def test_prepare_suite_without_models_fails(session, monkeypatch):
    monkeypatch.setattr('src.suite.load_suite', lambda name: SUITE)
    with pytest.raises(ValueError):
        prepare_suite(session, 'test')


@pytest.fixture
def live_client(global_memory_db, monkeypatch):
    fake_connectors(monkeypatch)
    monkeypatch.setattr(catalog, 'fetch_catalog', lambda client=None: CATALOG)
    monkeypatch.setattr('src.suite.load_suite', lambda name: SUITE)
    monkeypatch.setattr('src.api.routes_live.load_suite', lambda name: SUITE)
    with TestClient(app) as c:
        yield c


def test_live_start_and_data_endpoints(live_client):
    assert live_client.post('/suites/test/start').status_code == 400  # nothing synced yet
    assert live_client.post('/catalog/sync?suite=test').json()['free'] == ['vendor/small:free']

    started = live_client.post('/suites/test/start')
    assert started.status_code == 202
    run_id = started.json()['run_id']

    index = live_client.get('/data/index.json').json()
    assert index['live'] is True and index['runs'][0]['run_id'] == run_id
    run = live_client.get(f'/data/runs/{run_id}.json').json()
    assert run['run']['total_requests'] == 2
    assert all('response_text' not in r for r in run['results'])  # same privacy as the static export
    models = live_client.get('/data/models.json').json()['models']
    assert {m['model_class'] for m in models} == {'free', 'frontier'}
    assert all('auth_env_var' not in m and 'endpoint_url' not in m for m in models)
    assert live_client.get('/data/runs/missing.json').status_code == 404


def test_site_is_served_at_root(live_client):
    page = live_client.get('/')
    assert page.status_code == 200 and '<html' in page.text.lower()
    assert live_client.get('/health').json()['status'] == 'healthy'


def test_retry_failed_endpoint_reruns_only_errors(live_client, monkeypatch):
    def failing(config):
        transport = make_transport(lambda p, r: httpx.Response(500, json={'error': {'message': 'down'}}))
        return GenericHTTPConnector({**config, 'retry_count': 0}, client=httpx.AsyncClient(transport=transport))
    live_client.post('/catalog/sync?suite=test')
    monkeypatch.setattr(ConnectorFactory, 'for_model', staticmethod(failing))
    run_id = live_client.post('/suites/test/start').json()['run_id']
    run = live_client.get(f'/data/runs/{run_id}.json').json()
    assert run['run']['status'] == 'failed' and len(run['results']) == 2

    fake_connectors(monkeypatch)
    retried = live_client.post(f'/benchmark/{run_id}/retry-failed?suite=test')
    assert retried.status_code == 202 and retried.json()['requests'] == 2
    run = live_client.get(f'/data/runs/{run_id}.json').json()
    assert run['run']['status'] == 'completed'
    assert [r['status'] for r in run['results']] == ['success', 'success']
    assert live_client.post(f'/benchmark/{run_id}/retry-failed?suite=test').status_code == 400  # nothing left


def test_runs_left_running_are_marked_interrupted_at_startup(tmp_path, monkeypatch):
    url = f"sqlite:///{tmp_path / 'stale.db'}"
    earlier = Database(url).connect().create_tables()  # a previous API process
    with earlier.session_scope() as session:
        stale = repository.create_run(session, 'stale', 'general', total_requests=4).run_id
    earlier.close()

    monkeypatch.setattr('src.api.app.init_db', lambda: init_db(url))
    with TestClient(app):  # startup
        pass
    global_db.close()
    later = Database(url).connect()
    with later.session_scope() as session:
        assert repository.get_run(session, stale).status == 'interrupted'
    later.close()


def test_suites_endpoint_reports_request_count_and_pacing(live_client):
    suites = live_client.get('/suites').json()['suites']
    expected = len(build_prompts(SUITE)) * len(SUITE['free_models'])
    assert suites and all(s['requests'] == expected for s in suites)
    assert all(s['requests_per_minute'] == SUITE.get('requests_per_minute') for s in suites)


def test_frontier_model_is_refused_on_every_path(live_client, monkeypatch):
    live_client.post('/catalog/sync?suite=test')
    calls = []
    monkeypatch.setattr(ConnectorFactory, 'for_model', staticmethod(lambda config: calls.append(config)))
    prompts = [{'prompt_text': 'Capital of France?'}]

    by_id = live_client.post('/benchmark/run', json={'name': 'x', 'prompts': prompts,
                                                     'models': [{'model_id': 'big/frontier'}]})
    assert by_id.status_code == 400 and 'inactive' in by_id.json()['detail']
    # An inline config must not switch the synced frontier row back on.
    inline = live_client.post('/benchmark/run', json={'name': 'x', 'prompts': prompts, 'models': [
        {'model_id': 'big/frontier', 'provider': 'Anthropic', 'model_name': 'big-frontier'}]})
    assert inline.status_code == 400
    # The test route can't take an id with a slash, so check it with a manually registered inactive model.
    live_client.post('/models', json={'model_id': 'paused', 'provider': 'Anthropic', 'model_name': 'p',
                                      'active_flag': False})
    assert live_client.post('/models/paused/test', json={}).status_code == 400
    assert calls == []
    with global_db.session_scope() as session:
        assert repository.get_model(session, 'big/frontier').active_flag is False
        assert repository.list_runs(session) == []
