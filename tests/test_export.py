import asyncio
import json

import httpx

from src.benchmarks import BenchmarkRunner
from src.connectors import GenericHTTPConnector
from src.export import export_all
from src.storage import repository

from .conftest import make_transport, openai_body

MODEL = {'model_id': 'fake', 'provider': 'Fake', 'model_name': 'fake-1', 'auth_type': 'bearer',
         'auth_env_var': 'SECRET_ENV_NAME', 'endpoint_url': 'https://internal.corp/v1/chat',
         'retry_count': 0, 'pricing_input_per_1k': 1.0, 'pricing_output_per_1k': 1.0}


def seed(session, monkeypatch):
    monkeypatch.setenv('SECRET_ENV_NAME', 'k')
    transport = make_transport(lambda p, r: httpx.Response(200, json=openai_body('Paris is the answer', 10, 5)))
    runner = BenchmarkRunner(session, connector_builder=lambda c: GenericHTTPConnector(
        c, client=httpx.AsyncClient(transport=transport)))
    return asyncio.run(runner.run_benchmark('geo', [
        {'prompt_text': 'Top secret prompt', 'expected_output': 'Paris'}], [MODEL]))


def test_export_shape_and_privacy_defaults(session, tmp_path, monkeypatch):
    run_id = seed(session, monkeypatch)
    index = export_all(session, tmp_path, label='demo data')

    assert index['label'] == 'demo data'
    assert index['runs'][0]['run_id'] == run_id
    assert index['runs'][0]['best_balanced'] == 'fake'

    blob = ''.join(p.read_text() for p in tmp_path.rglob('*.json'))
    for private in ('internal.corp', 'SECRET_ENV_NAME', 'Top secret prompt', 'Paris is the answer'):
        assert private not in blob

    run = json.loads((tmp_path / 'runs' / f'{run_id}.json').read_text())
    assert run['comparison'][0]['model_id'] == 'fake'
    assert run['recommendation']['recommendations']['best_quality']['model_id'] == 'fake'
    assert run['prompts'][0]['has_expected_output'] is True


def test_export_with_responses_and_run_filter(session, tmp_path, monkeypatch):
    run_id = seed(session, monkeypatch)
    seed(session, monkeypatch)
    index = export_all(session, tmp_path, run_ids=[run_id], include_responses=True)
    assert [r['run_id'] for r in index['runs']] == [run_id]
    run = json.loads((tmp_path / 'runs' / f'{run_id}.json').read_text())
    assert run['results'][0]['response_text'] == 'Paris is the answer'
    assert run['prompts'][0]['prompt_text'] == 'Top secret prompt'
    assert len(list((tmp_path / 'runs').iterdir())) == 1
    assert repository.get_model(session, 'fake') is not None


def test_public_error_drops_provider_body_details():
    from src.export import public_error
    body = ('HTTP 429: {"error":{"message":"Rate limit exceeded: free-models-per-min. ","code":429,'
            '"metadata":{"headers":{"X-RateLimit-Limit":"20"}}},"user_id":"user_abc123"}')
    assert public_error(body) == 'HTTP 429: Rate limit exceeded: free-models-per-min.'
    upstream = 'HTTP 429: {"error":{"message":"Provider returned error","metadata":{"raw":"model is rate-limited"}}}'
    assert public_error(upstream) == 'HTTP 429: Provider returned error (model is rate-limited)'
    assert public_error('HTTP 500: <html>oops</html>') == 'HTTP 500: <html>oops</html>'
    assert public_error('No answer: hit max_tokens') == 'No answer: hit max_tokens'
    assert public_error(None) is None


def test_public_error_reads_truncated_bodies():
    from src.export import public_error
    cut = 'HTTP 429: {"error":{"message":"Provider returned error","metadata":{"raw":"busy upstream"},"user_id":"us'
    assert public_error(cut) == 'HTTP 429: Provider returned error (busy upstream)'


def test_export_keeps_published_runs_missing_from_the_database(session, tmp_path, monkeypatch):
    runs_dir = tmp_path / 'runs'
    runs_dir.mkdir()
    published = {'run_id': 'published', 'benchmark_name': 'free', 'created_at': '2026-01-01T00:00:00'}
    (runs_dir / 'published.json').write_text(json.dumps({'run': published}))
    (tmp_path / 'index.json').write_text(json.dumps({'includes_responses': False, 'runs': [published]}))

    run_id = seed(session, monkeypatch)
    result = export_all(session, tmp_path)
    assert result['kept'] == ['published'] and result['pruned'] == []
    index = json.loads((tmp_path / 'index.json').read_text())
    assert [r['run_id'] for r in index['runs']] == [run_id, 'published']  # newest first
    assert 'kept' not in index and index['includes_responses'] is False
    assert sorted(p.name for p in runs_dir.iterdir()) == sorted([f'{run_id}.json', 'published.json'])

    result = export_all(session, tmp_path, prune=True)
    assert result['pruned'] == ['published'] and result['kept'] == []
    assert [r['run_id'] for r in json.loads((tmp_path / 'index.json').read_text())['runs']] == [run_id]
    assert [p.name for p in runs_dir.iterdir()] == [f'{run_id}.json']


def test_default_export_strips_kept_runs_from_a_responses_export(session, tmp_path, monkeypatch):
    old_run = seed(session, monkeypatch)
    export_all(session, tmp_path, run_ids=[old_run], include_responses=True)
    new_run = seed(session, monkeypatch)

    result = export_all(session, tmp_path, run_ids=[new_run])  # the old run is kept, not re-exported
    assert result['kept'] == [old_run] and result['includes_responses'] is False
    kept = (tmp_path / 'runs' / f'{old_run}.json').read_text()
    assert 'Paris is the answer' not in kept and 'Top secret prompt' not in kept
    assert json.loads(kept)['results'][0]['status'] == 'success'
