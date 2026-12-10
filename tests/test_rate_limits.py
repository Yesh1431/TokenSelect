"""Pacing requests for rate-limited free models, and retrying only the failed pairs."""

import asyncio

import httpx
import pytest

from src.benchmarks import BenchmarkError, BenchmarkRunner
from src.connectors import GenericHTTPConnector
from src.storage import repository

from .conftest import make_transport, openai_body

MODEL = {'model_id': 'm', 'provider': 'Fake', 'model_name': 'm-1', 'auth_type': 'none',
         'endpoint_url': 'https://fake.local/v1/chat/completions', 'retry_count': 0}
PROMPTS = [{'prompt_text': f'q{i}', 'expected_output': 'Paris', 'case_id': f'c{i}'} for i in range(4)]


def flaky_builder(fail_first: int):
    """Connectors whose first ``fail_first`` calls get HTTP 429, later calls succeed."""
    calls = {'n': 0}

    def handler(payload, request):
        calls['n'] += 1
        if calls['n'] <= fail_first:
            return httpx.Response(429, json={'error': {'message': 'rate limited'}})
        return httpx.Response(200, json=openai_body('Paris'))

    def build(config):
        return GenericHTTPConnector(config, client=httpx.AsyncClient(transport=make_transport(handler)))
    return build


def test_requests_per_minute_spaces_call_starts(session, monkeypatch):
    waits = []

    async def fake_sleep(seconds):
        waits.append(seconds)
    monkeypatch.setattr('src.benchmarks.runner.time.monotonic', lambda: 100.0)
    monkeypatch.setattr('src.benchmarks.runner.asyncio.sleep', fake_sleep)
    runner = BenchmarkRunner(session, connector_builder=flaky_builder(0), max_concurrency=4, requests_per_minute=30)
    asyncio.run(runner.run_benchmark('paced', PROMPTS, [MODEL]))
    assert sorted(waits) == pytest.approx([2.0, 4.0, 6.0])  # first call immediate, then every 60/30 s


def test_retry_failed_replaces_error_rows_in_place(session):
    runner = BenchmarkRunner(session, connector_builder=flaky_builder(fail_first=2), max_concurrency=1)
    run_id = asyncio.run(runner.run_benchmark('retry', PROMPTS, [MODEL]))
    before = repository.get_run_requests(session, run_id)
    assert sorted(r['status'] for r in before) == ['error', 'error', 'success', 'success']
    assert repository.get_run(session, run_id).status == 'completed_with_errors'

    prepared = runner.prepare_retry(run_id)
    assert len(prepared.pairs) == 2
    asyncio.run(runner.execute(prepared))

    after = repository.get_run_requests(session, run_id)
    assert len(after) == 4  # still one row per prompt x model
    assert {r['request_id'] for r in after} == {r['request_id'] for r in before}
    assert {r['status'] for r in after} == {'success'}
    assert {r['quality_score'] for r in after} == {1.0}
    assert repository.get_run(session, run_id).status == 'completed'


def test_retry_without_failures_is_refused(session):
    runner = BenchmarkRunner(session, connector_builder=flaky_builder(0))
    run_id = asyncio.run(runner.run_benchmark('clean', PROMPTS[:1], [MODEL]))
    with pytest.raises(BenchmarkError):
        runner.prepare_retry(run_id)
    with pytest.raises(BenchmarkError):
        runner.prepare_retry('missing')


def test_retry_of_a_running_run_is_refused(session):
    runner = BenchmarkRunner(session, connector_builder=flaky_builder(fail_first=2), max_concurrency=1)
    run_id = asyncio.run(runner.run_benchmark('busy', PROMPTS, [MODEL]))
    runner.prepare_retry(run_id)  # first retry marks the run running
    with pytest.raises(BenchmarkError, match='already running'):
        runner.prepare_retry(run_id)


def test_retry_of_interrupted_run_with_missing_pairs_stays_interrupted(session):
    runner = BenchmarkRunner(session, connector_builder=flaky_builder(fail_first=0))
    prepared = runner.prepare('cut short', PROMPTS, [MODEL])  # 4 planned pairs
    prompt_id, task_type, p, cfg, _ = prepared.pairs[0]
    repository.add_requests(session, [{'run_id': prepared.run_id, 'prompt_id': prompt_id, 'model_id': cfg['model_id'],
                                       'task_type': task_type, 'status': 'error', 'error_message': 'boom'}])
    repository.mark_interrupted_runs(session)  # the other 3 pairs never started

    asyncio.run(runner.execute(runner.prepare_retry(prepared.run_id)))

    rows = repository.get_run_requests(session, prepared.run_id)
    assert [r['status'] for r in rows] == ['success']
    assert repository.get_run(session, prepared.run_id).status == 'interrupted'


def test_retry_of_a_model_made_inactive_is_refused(session):
    runner = BenchmarkRunner(session, connector_builder=flaky_builder(fail_first=2), max_concurrency=1)
    run_id = asyncio.run(runner.run_benchmark('paid', PROMPTS, [MODEL]))
    repository.get_model(session, 'm').active_flag = False
    session.commit()
    with pytest.raises(BenchmarkError, match='inactive'):
        runner.prepare_retry(run_id)
    assert repository.get_run(session, run_id).status == 'completed_with_errors'  # not marked running
