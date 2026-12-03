import asyncio

import httpx
import pytest

from src.benchmarks import BenchmarkError, BenchmarkRunner
from src.connectors import ConnectorFactory, GenericHTTPConnector
from src.storage import repository

from .conftest import make_transport, openai_body

ENDPOINT = {'model_id': 'fake', 'provider': 'Fake', 'model_name': 'fake-1', 'auth_type': 'none',
            'endpoint_url': 'https://fake.local/v1/chat/completions', 'retry_count': 0,
            'pricing_input_per_1k': 1.0, 'pricing_output_per_1k': 2.0}


def builder(config):
    if config.get('endpoint_url'):
        transport = make_transport(lambda p, r: httpx.Response(200, json=openai_body('Paris', 1000, 500)))
        return GenericHTTPConnector(config, client=httpx.AsyncClient(transport=transport))
    return ConnectorFactory.for_model(config)


def run(session, **kwargs):
    return asyncio.run(BenchmarkRunner(session, connector_builder=builder).run_benchmark(**kwargs))


def test_successful_run_records_cost_tokens_and_quality(session):
    run_id = run(session, benchmark_name='geo', models=[ENDPOINT], prompts=[
        {'prompt_text': 'Capital of France?', 'expected_output': 'Paris'},
        {'prompt_text': 'Say something'},
    ])
    rows = repository.get_run_requests(session, run_id)
    assert repository.get_run(session, run_id).status == 'completed'
    assert len(rows) == 2 and all(r['status'] == 'success' for r in rows)
    assert all(r['cost'] == 2.0 for r in rows)  # 1k in * $1 + 0.5k out * $2
    scored = {r['quality_score'] for r in rows}
    assert scored == {1.0, None}  # only the prompt with expected_output is scored
    assert repository.get_model(session, 'fake') is not None  # inline config upserted (FK safe)


def test_unknown_provider_becomes_error_row(session):
    bad = {'model_id': 'kimi', 'provider': 'kimi', 'model_name': 'k2'}  # no endpoint, no SDK connector
    run_id = run(session, benchmark_name='mixed', models=[ENDPOINT, bad], prompts=[{'prompt_text': 'hi'}])
    rows = {r['model_id']: r for r in repository.get_run_requests(session, run_id)}
    assert rows['kimi']['status'] == 'error'
    assert 'Unknown provider' in rows['kimi']['error_message']
    assert rows['fake']['status'] == 'success'
    assert repository.get_run(session, run_id).status == 'completed_with_errors'


def test_all_failures_mark_run_failed(session):
    bad = {'model_id': 'kimi', 'provider': 'kimi', 'model_name': 'k2'}
    run_id = run(session, benchmark_name='bad', models=[bad], prompts=[{'prompt_text': 'hi'}])
    assert repository.get_run(session, run_id).status == 'failed'


def test_model_reference_must_be_registered(session):
    with pytest.raises(BenchmarkError, match='not registered'):
        run(session, benchmark_name='x', models=[{'model_id': 'ghost'}], prompts=[{'prompt_text': 'hi'}])
    repository.create_model(session, ENDPOINT)
    run_id = run(session, benchmark_name='x', models=[{'model_id': 'fake'}], prompts=[{'prompt_text': 'hi'}])
    assert repository.get_run(session, run_id).status == 'completed'
