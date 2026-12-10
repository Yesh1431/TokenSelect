"""Benchmark runner: executes prompts across models and stores normalized results."""

import asyncio
import time
import uuid
from dataclasses import dataclass, field
from typing import Any, Callable, Dict, List, Optional

from sqlalchemy.orm import Session

from ..connectors import BaseConnector, ConnectorFactory, ModelResponse
from ..metrics import calculate_cost, calculate_quality_score
from ..storage import Prompt, repository

ConnectorBuilder = Callable[[Dict[str, Any]], BaseConnector]


class BenchmarkError(ValueError):
    pass


@dataclass
class PreparedRun:
    run_id: str
    configs: List[Dict[str, Any]]
    # (prompt_id, task_type, prompt dict, model config, request_id to overwrite or None)
    pairs: List[tuple] = field(default_factory=list)


class _Pacer:
    """Spaces out call starts to at most ``per_minute`` (free tiers limit requests per minute)."""

    def __init__(self, per_minute: float):
        self.interval = 60.0 / per_minute
        self.next_start = 0.0
        self.lock = asyncio.Lock()

    async def wait(self) -> None:
        async with self.lock:
            now = time.monotonic()
            delay = max(0.0, self.next_start - now)
            self.next_start = max(now, self.next_start) + self.interval
        if delay:
            await asyncio.sleep(delay)


class BenchmarkRunner:
    """Runs every prompt against every model and records one ``ModelRequest`` per pair.

    Every pair produces a row: connector/config failures are stored as ``status='error'``
    rows instead of being silently dropped. Rows are saved as each call finishes, so a
    run in progress can be watched live.
    """

    def __init__(
        self,
        db_session: Session,
        connector_builder: Optional[ConnectorBuilder] = None,
        max_concurrency: int = 8,
        max_tokens: Optional[int] = None,
        requests_per_minute: Optional[float] = None,
    ):
        self.session = db_session
        self.connector_builder = connector_builder or ConnectorFactory.for_model
        self.max_concurrency = max_concurrency
        self.max_tokens = max_tokens
        self.requests_per_minute = requests_per_minute

    # ------------------------------------------------------------ model resolution

    def resolve_models(self, models: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
        """Return full configs. Inline configs (with provider + model_name) are upserted
        into the registry; bare ``{'model_id': ...}`` entries must already be registered.

        Inactive models (frontier models are synced inactive) are refused, and an inline
        config can't reactivate one: every run and retry passes through here."""
        resolved = []
        for entry in models:
            model_id = entry.get('model_id')
            if not model_id:
                raise BenchmarkError('Each model needs a model_id')
            model = repository.get_model(self.session, model_id)
            if (model is not None and not model.active_flag) or entry.get('active_flag') is False:
                raise BenchmarkError(f'Model is inactive and is never benchmarked: {model_id}')
            if entry.get('provider') and entry.get('model_name'):
                model = repository.upsert_model(self.session, entry)
            elif model is None:
                raise BenchmarkError(f'Model not registered: {model_id}')
            resolved.append(repository.model_to_dict(model))
        return resolved

    # ------------------------------------------------------------ execution

    def prepare(
        self,
        benchmark_name: str,
        prompts: List[Dict[str, Any]],
        models: List[Dict[str, Any]],
        task_type: str = 'general',
        created_by: str = 'system',
    ) -> PreparedRun:
        """Validate inputs, register the run and its prompts. Returns before any model call."""
        if not prompts:
            raise BenchmarkError('At least one prompt is required')
        if not models:
            raise BenchmarkError('At least one model is required')

        configs = self.resolve_models(models)
        run = repository.create_run(self.session, benchmark_name, task_type, created_by,
                                    total_requests=len(prompts) * len(configs))
        prepared = PreparedRun(run_id=run.run_id, configs=configs)
        for p in prompts:
            prompt_task = p.get('task_type') or task_type
            prompt = repository.add_prompt(
                self.session,
                prompt_text=p['prompt_text'],
                task_type=prompt_task,
                name=f"{benchmark_name}_{p.get('case_id') or uuid.uuid4().hex[:8]}",
                expected_output=p.get('expected_output'),
                prompt_id=p.get('prompt_id'),
                case_id=p.get('case_id'),
                context_size=p.get('context_size'),
            )
            for cfg in configs:
                prepared.pairs.append((prompt.prompt_id, prompt_task, p, cfg, None))
        return prepared

    def prepare_retry(self, run_id: str) -> PreparedRun:
        """Set up a re-run of a run's failed pairs; their rows are overwritten in place."""
        run = repository.get_run(self.session, run_id)
        if run is None:
            raise BenchmarkError(f'Run not found: {run_id}')
        if run.status == 'running':  # two retries at once would overwrite each other's rows
            raise BenchmarkError('This run is already running: wait for it to finish before retrying')
        failed = [r for r in repository.get_run_requests(self.session, run_id) if r['status'] != 'success']
        if not failed:
            raise BenchmarkError('This run has no failed requests to retry')
        model_ids = sorted({r['model_id'] for r in failed})
        configs = {c['model_id']: c for c in self.resolve_models([{'model_id': m} for m in model_ids])}
        prepared = PreparedRun(run_id=run_id, configs=list(configs.values()))
        for r in failed:
            prompt = self.session.get(Prompt, r['prompt_id'])
            p = {'prompt_text': prompt.prompt_text, 'expected_output': prompt.expected_output}
            prepared.pairs.append((r['prompt_id'], r['task_type'], p, configs[r['model_id']], r['request_id']))
        repository.finish_run(self.session, run_id, 'running')  # sets the status; finished again by execute()
        return prepared

    def _row(self, run_id: str, prompt_id: str, task_type: str, p: Dict[str, Any],
             cfg: Dict[str, Any], resp: ModelResponse) -> Dict[str, Any]:
        ok = resp.status == 'success'
        window = cfg.get('context_window')
        return {
            'run_id': run_id,
            'prompt_id': prompt_id,
            'model_id': cfg['model_id'],
            'task_type': task_type,
            'input_tokens': resp.input_tokens,
            'output_tokens': resp.output_tokens,
            'total_tokens': resp.total_tokens,
            'tokens_estimated': resp.tokens_estimated,
            'context_utilization': resp.input_tokens / window if ok and window else None,
            'latency_ms': resp.latency_ms,
            'cost': calculate_cost(
                resp.input_tokens, resp.output_tokens,
                cfg.get('pricing_input_per_1k') or 0, cfg.get('pricing_output_per_1k') or 0,
            ) if ok else 0.0,
            # Only score when there is a reference answer; a length heuristic is not quality.
            'quality_score': calculate_quality_score(resp.response_text, p['expected_output'])
            if ok and p.get('expected_output') else None,
            'response_text': resp.response_text,
            'status': resp.status,
            'error_message': resp.error_message,
        }

    async def execute(self, prepared: PreparedRun) -> str:
        """Call every pair, saving each result as it finishes. Returns the run_id."""
        connectors: Dict[str, Optional[BaseConnector]] = {}
        setup_errors: Dict[str, str] = {}
        for cfg in prepared.configs:
            try:
                connectors[cfg['model_id']] = self.connector_builder(cfg)
            except Exception as exc:
                connectors[cfg['model_id']] = None
                setup_errors[cfg['model_id']] = str(exc)

        sem = asyncio.Semaphore(self.max_concurrency)
        pacer = _Pacer(self.requests_per_minute) if self.requests_per_minute else None
        statuses: List[str] = []

        async def run_pair(prompt_id, task_type, p, cfg, request_id):
            connector = connectors[cfg['model_id']]
            if connector is None:
                resp = ModelResponse.error(cfg['model_name'], cfg['provider'],
                                           setup_errors.get(cfg['model_id']) or 'No connector')
            else:
                async with sem:
                    if pacer:
                        await pacer.wait()
                    try:
                        resp = await connector.generate(prompt=p['prompt_text'], model=cfg['model_name'],
                                                        max_tokens=self.max_tokens)
                    except Exception as exc:  # connectors should not raise, but never lose a row
                        resp = ModelResponse.error(cfg['model_name'], cfg['provider'],
                                                   f'{type(exc).__name__}: {exc}')
            # No await between building and committing the row, so concurrent tasks don't interleave.
            row = self._row(prepared.run_id, prompt_id, task_type, p, cfg, resp)
            if request_id:
                repository.replace_request(self.session, request_id, row)
            else:
                repository.add_requests(self.session, [row])
            statuses.append(resp.status)

        try:
            await asyncio.gather(*[run_pair(*pair) for pair in prepared.pairs])
        finally:
            done = len(statuses) == len(prepared.pairs)
            # Status over every row of the run, so a retry of some pairs is judged with the rest.
            rows = repository.get_run_requests(self.session, prepared.run_id)
            successes = sum(r['status'] == 'success' for r in rows)
            total = repository.get_run(self.session, prepared.run_id).total_requests
            if not done:
                status = 'failed'
            elif total and len(rows) < total:  # an interrupted run's never-started pairs have no row
                status = 'interrupted'
            else:
                status = ('completed' if successes == len(rows) else
                          'completed_with_errors' if successes else 'failed')
            repository.finish_run(self.session, prepared.run_id, status)
        return prepared.run_id

    async def run_benchmark(
        self,
        benchmark_name: str,
        prompts: List[Dict[str, Any]],
        models: List[Dict[str, Any]],
        task_type: str = 'general',
        created_by: str = 'system',
    ) -> str:
        """Prepare and execute in one call. Returns the run_id.

        prompts: dicts with ``prompt_text`` and optional ``task_type``, ``expected_output``,
        ``case_id``, ``context_size``.
        models: inline configs or ``{'model_id': ...}`` references to the registry.
        """
        prepared = self.prepare(benchmark_name, prompts, models, task_type, created_by)
        return await self.execute(prepared)

    def get_results(self, run_id: str) -> List[Dict[str, Any]]:
        return repository.get_run_requests(self.session, run_id)
