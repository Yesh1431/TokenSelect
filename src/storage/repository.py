"""Single place for database reads/writes used by the API, runner and exporter."""

import uuid
from typing import Any, Dict, Iterable, List, Optional

from sqlalchemy import select
from sqlalchemy.orm import Session

from .models import BenchmarkRun, Model, ModelRequest, Prompt, Recommendation

# Columns of ``Model`` that make up a model/endpoint configuration.
MODEL_CONFIG_FIELDS = (
    'model_id', 'provider', 'model_name', 'model_family', 'active_flag', 'model_class', 'source',
    'endpoint_url', 'http_method', 'auth_type', 'auth_env_var',
    'request_format', 'request_template',
    'response_text_path', 'usage_input_path', 'usage_output_path', 'usage_total_path',
    'context_window', 'timeout_seconds', 'retry_count',
    'pricing_input_per_1k', 'pricing_output_per_1k',
)

REQUEST_FIELDS = (
    'request_id', 'run_id', 'prompt_id', 'model_id', 'task_type',
    'input_tokens', 'output_tokens', 'total_tokens', 'tokens_estimated', 'context_utilization',
    'latency_ms', 'cost', 'status', 'quality_score', 'response_text',
    'error_message', 'created_at',
)


class ModelAlreadyExists(Exception):
    pass


def _clean(config: Dict[str, Any]) -> Dict[str, Any]:
    """Keep only known model fields, dropping ``None`` so ORM defaults apply."""
    return {k: v for k, v in config.items() if k in MODEL_CONFIG_FIELDS and v is not None}


def model_to_dict(model: Model) -> Dict[str, Any]:
    return {f: getattr(model, f) for f in MODEL_CONFIG_FIELDS}


def request_to_dict(req: ModelRequest) -> Dict[str, Any]:
    return {f: getattr(req, f) for f in REQUEST_FIELDS}


# ---------------------------------------------------------------- models

def get_model(session: Session, model_id: str) -> Optional[Model]:
    return session.get(Model, model_id)


def list_models(session: Session, active_only: bool = False) -> List[Model]:
    stmt = select(Model).order_by(Model.model_id)
    if active_only:
        stmt = stmt.where(Model.active_flag.is_(True))
    return list(session.scalars(stmt))


def create_model(session: Session, config: Dict[str, Any]) -> Model:
    """Register a new model; raises ``ModelAlreadyExists`` on a duplicate id."""
    if get_model(session, config['model_id']) is not None:
        raise ModelAlreadyExists(config['model_id'])
    model = Model(**_clean(config))
    session.add(model)
    session.commit()
    return model


def upsert_model(session: Session, config: Dict[str, Any]) -> Model:
    """Insert the model, or update the fields given for an existing one."""
    values = _clean(config)
    model = get_model(session, values['model_id'])
    if model is None:
        model = Model(**values)
        session.add(model)
    else:
        for key, value in values.items():
            setattr(model, key, value)
    session.commit()
    return model


# ---------------------------------------------------------------- runs

def create_run(session: Session, name: str, task_type: str, created_by: str = 'system',
               total_requests: Optional[int] = None) -> BenchmarkRun:
    run = BenchmarkRun(
        run_id=str(uuid.uuid4()),
        benchmark_name=name,
        task_type=task_type,
        created_by=created_by,
        status='running',
        total_requests=total_requests,
    )
    session.add(run)
    session.commit()
    return run


def add_prompt(
    session: Session,
    prompt_text: str,
    task_type: str,
    name: str,
    expected_output: Optional[str] = None,
    prompt_id: Optional[str] = None,
    case_id: Optional[str] = None,
    context_size: Optional[int] = None,
) -> Prompt:
    prompt = Prompt(
        prompt_id=prompt_id or str(uuid.uuid4()),
        prompt_name=name,
        task_type=task_type,
        prompt_text=prompt_text,
        expected_output=expected_output,
        case_id=case_id,
        context_size=context_size,
    )
    session.add(prompt)
    session.commit()
    return prompt


def add_requests(session: Session, rows: Iterable[Dict[str, Any]]) -> None:
    for row in rows:
        session.add(ModelRequest(request_id=row.get('request_id') or str(uuid.uuid4()), **{
            k: v for k, v in row.items() if k in REQUEST_FIELDS and k != 'request_id'
        }))
    session.commit()


def replace_request(session: Session, request_id: str, row: Dict[str, Any]) -> None:
    """Overwrite an existing result row (used when retrying a failed pair)."""
    req = session.get(ModelRequest, request_id)
    for key, value in row.items():
        if key in REQUEST_FIELDS and key not in ('request_id', 'created_at'):
            setattr(req, key, value)
    session.commit()


def finish_run(session: Session, run_id: str, status: str) -> None:
    run = session.get(BenchmarkRun, run_id)
    if run is not None:
        run.status = status
        session.commit()


def mark_interrupted_runs(session: Session) -> int:
    """Mark runs still 'running' as 'interrupted'. Call at startup: no run survives a process restart."""
    runs = list(session.scalars(select(BenchmarkRun).where(BenchmarkRun.status == 'running')))
    for run in runs:
        run.status = 'interrupted'
    session.commit()
    return len(runs)


def get_run(session: Session, run_id: str) -> Optional[BenchmarkRun]:
    return session.get(BenchmarkRun, run_id)


def list_runs(session: Session) -> List[BenchmarkRun]:
    return list(session.scalars(select(BenchmarkRun).order_by(BenchmarkRun.created_at.desc())))


def get_run_requests(session: Session, run_id: str) -> List[Dict[str, Any]]:
    stmt = select(ModelRequest).where(ModelRequest.run_id == run_id)
    return [request_to_dict(r) for r in session.scalars(stmt)]


# ---------------------------------------------------------------- recommendations

def save_recommendations(session: Session, run_id: str, task_type: str, result: Dict[str, Any]) -> None:
    """Persist the output of ``metrics.recommend_best_model`` for a run."""
    for rec_type, rec in result.get('recommendations', {}).items():
        overall = result.get('all_models', {}).get(rec['model_id'], {}).get('overall_score')
        session.add(Recommendation(
            recommendation_id=str(uuid.uuid4()),
            run_id=run_id,
            task_type=task_type,
            recommended_model_id=rec['model_id'],
            recommendation_type=rec_type,
            reason=rec['reason'],
            overall_score=overall,
        ))
    session.commit()
