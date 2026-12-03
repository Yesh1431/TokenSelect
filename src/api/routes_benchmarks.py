"""Benchmark and recommendation routes."""

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.orm import Session

from ..benchmarks import BenchmarkError, BenchmarkRunner
from ..metrics import recommend_best_model
from ..storage import get_db, repository
from .schemas import BenchmarkRequest, RecommendationRequest

router = APIRouter(tags=['benchmarks'])


@router.post('/benchmark/run')
async def run_benchmark(benchmark: BenchmarkRequest, session: Session = Depends(get_db)):
    """Run every prompt against every model; returns once all calls finish."""
    runner = BenchmarkRunner(db_session=session)
    try:
        run_id = await runner.run_benchmark(
            benchmark_name=benchmark.name,
            prompts=[p.model_dump() for p in benchmark.prompts],
            models=[m.model_dump() for m in benchmark.models],
            task_type=benchmark.task_type,
        )
    except BenchmarkError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    run = repository.get_run(session, run_id)
    return {
        'run_id': run_id,
        'status': run.status,
        'prompts_count': len(benchmark.prompts),
        'models_count': len(benchmark.models),
    }


@router.get('/benchmarks')
def list_benchmarks(session: Session = Depends(get_db)):
    return {'runs': [
        {'run_id': r.run_id, 'benchmark_name': r.benchmark_name, 'task_type': r.task_type,
         'status': r.status, 'created_at': r.created_at}
        for r in repository.list_runs(session)
    ]}


@router.get('/benchmark/{run_id}')
def get_benchmark_results(run_id: str, session: Session = Depends(get_db)):
    run = repository.get_run(session, run_id)
    if run is None:
        raise HTTPException(status_code=404, detail='Benchmark run not found')
    return {'run_id': run_id, 'status': run.status,
            'results': repository.get_run_requests(session, run_id)}


@router.post('/recommend')
def get_recommendation(rec: RecommendationRequest, session: Session = Depends(get_db)):
    run = repository.get_run(session, rec.run_id)
    if run is None:
        raise HTTPException(status_code=404, detail='Benchmark run not found')
    result = recommend_best_model(
        repository.get_run_requests(session, rec.run_id),
        task_type=run.task_type or 'general',
        weights=rec.weights,
    )
    if 'error' in result:
        raise HTTPException(status_code=422, detail=result['error'])
    repository.save_recommendations(session, rec.run_id, result['task_type'], result)
    return result
