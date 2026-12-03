"""Benchmark runner: executes prompts across models and stores normalized results."""

import asyncio
import uuid
from typing import Any, Callable, Dict, List, Optional

from sqlalchemy.orm import Session

from ..connectors import BaseConnector, ConnectorFactory, ModelResponse
from ..metrics import calculate_cost, calculate_quality_score
from ..storage import repository

ConnectorBuilder = Callable[[Dict[str, Any]], BaseConnector]


class BenchmarkError(ValueError):
    pass


class BenchmarkRunner:
    """Runs every prompt against every model and records one ``ModelRequest`` per pair.

    Every pair produces a row: connector/config failures are stored as ``status='error'``
    rows instead of being silently dropped.
    """

    def __init__(
        self,
        db_session: Session,
        connector_builder: Optional[ConnectorBuilder] = None,
        max_concurrency: int = 8,
    ):
        self.session = db_session
        self.connector_builder = connector_builder or ConnectorFactory.for_model
        self.max_concurrency = max_concurrency

    # ------------------------------------------------------------ model resolution

    def resolve_models(self, models: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
        """Return full configs. Inline configs (with provider + model_name) are upserted
        into the registry; bare ``{'model_id': ...}`` entries must already be registered."""
        resolved = []
        for entry in models:
            model_id = entry.get('model_id')
            if not model_id:
                raise BenchmarkError('Each model needs a model_id')
            if entry.get('provider') and entry.get('model_name'):
                model = repository.upsert_model(self.session, entry)
            else:
                model = repository.get_model(self.session, model_id)
                if model is None:
                    raise BenchmarkError(f'Model not registered: {model_id}')
            resolved.append(repository.model_to_dict(model))
        return resolved

    # ------------------------------------------------------------ execution

    async def _call(self, connector: Optional[BaseConnector], config: Dict[str, Any],
                    prompt_text: str, setup_error: Optional[str], sem: asyncio.Semaphore) -> ModelResponse:
        if connector is None:
            return ModelResponse.error(config['model_name'], config['provider'], setup_error or 'No connector')
        async with sem:
            try:
                return await connector.generate(prompt=prompt_text, model=config['model_name'])
            except Exception as exc:  # connectors should not raise, but never lose a row
                return ModelResponse.error(config['model_name'], config['provider'],
                                           f'{type(exc).__name__}: {exc}')

    async def run_benchmark(
        self,
        benchmark_name: str,
        prompts: List[Dict[str, Any]],
        models: List[Dict[str, Any]],
        task_type: str = 'general',
        created_by: str = 'system',
    ) -> str:
        """Run all prompt × model pairs. Returns the run_id.

        prompts: dicts with ``prompt_text`` and optional ``task_type``, ``expected_output``.
        models: inline configs or ``{'model_id': ...}`` references to the registry.
        """
        if not prompts:
            raise BenchmarkError('At least one prompt is required')
        if not models:
            raise BenchmarkError('At least one model is required')

        configs = self.resolve_models(models)
        run = repository.create_run(self.session, benchmark_name, task_type, created_by)
        run_id = run.run_id

        connectors: Dict[str, Optional[BaseConnector]] = {}
        setup_errors: Dict[str, str] = {}
        for cfg in configs:
            try:
                connectors[cfg['model_id']] = self.connector_builder(cfg)
            except Exception as exc:
                connectors[cfg['model_id']] = None
                setup_errors[cfg['model_id']] = str(exc)

        pairs = []
        for p in prompts:
            prompt_task = p.get('task_type') or task_type
            prompt = repository.add_prompt(
                self.session,
                prompt_text=p['prompt_text'],
                task_type=prompt_task,
                name=f"{benchmark_name}_{uuid.uuid4().hex[:8]}",
                expected_output=p.get('expected_output'),
                prompt_id=p.get('prompt_id'),
            )
            for cfg in configs:
                pairs.append((prompt.prompt_id, prompt_task, p, cfg))

        sem = asyncio.Semaphore(self.max_concurrency)
        responses = await asyncio.gather(*[
            self._call(connectors[cfg['model_id']], cfg, p['prompt_text'], setup_errors.get(cfg['model_id']), sem)
            for _, _, p, cfg in pairs
        ])

        rows = []
        for (prompt_id, prompt_task, p, cfg), resp in zip(pairs, responses):
            ok = resp.status == 'success'
            rows.append({
                'run_id': run_id,
                'prompt_id': prompt_id,
                'model_id': cfg['model_id'],
                'task_type': prompt_task,
                'input_tokens': resp.input_tokens,
                'output_tokens': resp.output_tokens,
                'total_tokens': resp.total_tokens,
                'tokens_estimated': resp.tokens_estimated,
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
            })
        repository.add_requests(self.session, rows)

        successes = sum(1 for r in rows if r['status'] == 'success')
        status = 'completed' if successes == len(rows) else 'completed_with_errors' if successes else 'failed'
        repository.finish_run(self.session, run_id, status)
        return run_id

    def get_results(self, run_id: str) -> List[Dict[str, Any]]:
        return repository.get_run_requests(self.session, run_id)
