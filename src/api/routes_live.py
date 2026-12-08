"""Live mode: run suites in the background and serve the report data from the database."""

import asyncio

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.orm import Session

from ..benchmarks import BenchmarkError
from ..benchmarks.cases import build_prompts, list_suites, load_suite
from ..catalog import sync_suite_models
from ..export import build_index, export_models, export_run, jsonable
from ..storage import db, get_db, repository

router = APIRouter(tags=['live'])
_tasks: set = set()  # keep references so background runs aren't garbage-collected


@router.get('/suites')
def suites():
    """Suites with the number of requests a run makes (prompts x free models) and its pacing."""
    out = []
    for n in list_suites():
        suite = load_suite(n)
        out.append({'id': n, 'description': suite.get('description'),
                    'requests': len(build_prompts(suite)) * len(suite.get('free_models') or []),
                    'requests_per_minute': suite.get('requests_per_minute')})
    return {'suites': out}


@router.post('/catalog/sync')
def sync_catalog(suite: str = 'free', session: Session = Depends(get_db)):
    try:
        return sync_suite_models(session, load_suite(suite))
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc))


@router.post('/suites/{name}/start', status_code=202)
async def start_suite(name: str):
    """Start a suite run in the background; poll /data/runs/{run_id}.json for progress."""
    from ..suite import prepare_suite  # local import: suite imports the runner

    return _start_in_background(lambda session: prepare_suite(session, name))


@router.post('/benchmark/{run_id}/retry-failed', status_code=202)
async def retry_failed(run_id: str, suite: str = 'free'):
    """Re-run only the failed requests of a run, in the background, with the suite's pacing."""
    from ..suite import prepare_suite_retry

    return _start_in_background(lambda session: prepare_suite_retry(session, suite, run_id))


def _start_in_background(prepare):
    session = db.get_session()
    try:
        runner, prepared = prepare(session)
    except ValueError as exc:  # unknown suite, no models, unknown run or nothing to retry
        session.close()
        raise HTTPException(status_code=400, detail=str(exc))

    async def run():
        try:
            await runner.execute(prepared)
        finally:
            session.close()

    task = asyncio.create_task(run())
    _tasks.add(task)
    task.add_done_callback(_tasks.discard)
    return {'run_id': prepared.run_id, 'requests': len(prepared.pairs)}


# The same documents the static site reads from site/data, built live from the database.

@router.get('/data/index.json')
def data_index(session: Session = Depends(get_db)):
    index, _ = build_index(session, live=True)
    return jsonable(index)


@router.get('/data/models.json')
def data_models(session: Session = Depends(get_db)):
    return jsonable({'models': export_models(session)})


@router.get('/data/runs/{run_id}.json')
def data_run(run_id: str, session: Session = Depends(get_db)):
    if repository.get_run(session, run_id) is None:
        raise HTTPException(status_code=404, detail='Run not found')
    return jsonable(export_run(session, run_id))
