"""Run a benchmark suite (see configs/suites/).

    python -m src.suite free                 # sync models from OpenRouter, then run
    python -m src.suite free --no-sync       # run with models already registered
    python -m src.suite free --retry RUN_ID  # re-run only the failed requests of a run
"""

import argparse
import asyncio
from typing import Any, Dict, List, Optional, Tuple

from dotenv import load_dotenv
from sqlalchemy.orm import Session

from .benchmarks import BenchmarkError, BenchmarkRunner
from .benchmarks.cases import build_prompts, load_suite
from .benchmarks.runner import PreparedRun
from .storage import init_db, repository


def prepare_suite(session: Session, name: str, runner_kwargs: Optional[Dict[str, Any]] = None
                  ) -> Tuple[BenchmarkRunner, PreparedRun]:
    """Register a run of the suite's prompts against its active, registered free models."""
    suite = load_suite(name)
    models = [{'model_id': m} for m in suite.get('free_models', [])
              if (row := repository.get_model(session, m)) is not None and row.active_flag]
    if not models:
        raise BenchmarkError('No free models registered for this suite: sync the catalog first')
    runner = _runner(session, suite, runner_kwargs)
    prepared = runner.prepare(suite['name'], build_prompts(suite), models, suite.get('task_type', 'general'))
    return runner, prepared


def prepare_suite_retry(session: Session, name: str, run_id: str,
                        runner_kwargs: Optional[Dict[str, Any]] = None) -> Tuple[BenchmarkRunner, PreparedRun]:
    """Re-run the failed requests of ``run_id`` with the suite's pacing and token budget."""
    runner = _runner(session, load_suite(name), runner_kwargs)
    return runner, runner.prepare_retry(run_id)


def _runner(session: Session, suite: Dict[str, Any], runner_kwargs: Optional[Dict[str, Any]]) -> BenchmarkRunner:
    return BenchmarkRunner(
        session,
        max_concurrency=suite.get('max_concurrency', 2),
        max_tokens=suite.get('max_tokens'),
        requests_per_minute=suite.get('requests_per_minute'),
        **(runner_kwargs or {}),
    )


def main(argv: Optional[List[str]] = None) -> None:
    from .catalog import sync_suite_models

    load_dotenv()
    parser = argparse.ArgumentParser(description='Run a TokenSelect benchmark suite.')
    parser.add_argument('suite', nargs='?', default='free')
    parser.add_argument('--no-sync', action='store_true', help='skip syncing models from OpenRouter')
    parser.add_argument('--retry', metavar='RUN_ID', help='re-run only the failed requests of this run')
    args = parser.parse_args(argv)

    database = init_db()
    with database.session_scope() as session:
        if not args.no_sync and not args.retry:
            result = sync_suite_models(session, load_suite(args.suite))
            print(f"Synced models: {len(result['free'])} free, {len(result['frontier'])} frontier"
                  + (f", missing: {result['missing']}" if result['missing'] else ''))
        if args.retry:
            runner, prepared = prepare_suite_retry(session, args.suite, args.retry)
        else:
            runner, prepared = prepare_suite(session, args.suite)
        print(f'Run {prepared.run_id}: {len(prepared.pairs)} requests')
        asyncio.run(runner.execute(prepared))
        run = repository.get_run(session, prepared.run_id)
        rows = repository.get_run_requests(session, prepared.run_id)
        ok = sum(r['status'] == 'success' for r in rows)
        print(f'Finished: {run.status} ({ok}/{len(rows)} succeeded)')


if __name__ == '__main__':
    main()
