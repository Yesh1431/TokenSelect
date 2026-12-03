"""Export benchmark results to static JSON for the report website (``site/``).

    python -m src.export --out site/data                 # all runs
    python -m src.export --out site/data --run RUN_ID    # selected runs
    python -m src.export --out site/data --include-responses

By default the export leaves out endpoint URLs, API-key env var names, prompt text
and model responses, because the published site may be public.
"""

import argparse
import json
import math
import shutil
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional

from dotenv import load_dotenv
from sqlalchemy.orm import Session

from .analytics import create_comparison_table
from .metrics import recommend_best_model
from .storage import Prompt, init_db, repository

PRIVATE_MODEL_FIELDS = ('endpoint_url', 'auth_env_var', 'request_template')


def _jsonable(value: Any) -> Any:
    if isinstance(value, datetime):
        return value.isoformat()
    if isinstance(value, float) and (math.isnan(value) or math.isinf(value)):
        return None
    if isinstance(value, dict):
        return {k: _jsonable(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [_jsonable(v) for v in value]
    return value


def _write(path: Path, data: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(_jsonable(data), indent=2) + '\n', encoding='utf-8')


def export_models(session: Session, include_private: bool = False) -> List[Dict[str, Any]]:
    models = []
    for m in repository.list_models(session):
        d = repository.model_to_dict(m)
        if not include_private:
            for field in PRIVATE_MODEL_FIELDS:
                d.pop(field, None)
        models.append(d)
    return models


def export_run(session: Session, run_id: str, include_responses: bool = False) -> Dict[str, Any]:
    run = repository.get_run(session, run_id)
    if run is None:
        raise ValueError(f'Run not found: {run_id}')
    rows = repository.get_run_requests(session, run_id)

    prompts = {}
    for row in rows:
        if row['prompt_id'] not in prompts:
            p = session.get(Prompt, row['prompt_id'])
            prompts[row['prompt_id']] = {
                'prompt_id': row['prompt_id'],
                'task_type': p.task_type if p else None,
                'has_expected_output': bool(p and p.expected_output),
                **({'prompt_text': p.prompt_text if p else None} if include_responses else {}),
            }
    if not include_responses:
        rows = [{k: v for k, v in r.items() if k != 'response_text'} for r in rows]

    comparison = create_comparison_table(rows).reset_index().to_dict('records')
    recommendation = recommend_best_model(rows, task_type=run.task_type or 'general')
    return {
        'run': {'run_id': run.run_id, 'benchmark_name': run.benchmark_name, 'task_type': run.task_type,
                'status': run.status, 'created_at': run.created_at},
        'prompts': list(prompts.values()),
        'results': rows,
        'comparison': comparison,
        'recommendation': None if 'error' in recommendation else recommendation,
    }


def export_all(
    session: Session,
    out_dir: Path,
    run_ids: Optional[List[str]] = None,
    include_responses: bool = False,
    label: Optional[str] = None,
) -> Dict[str, Any]:
    """Write ``index.json``, ``models.json`` and ``runs/<id>.json`` under ``out_dir``."""
    out_dir = Path(out_dir)
    runs_dir = out_dir / 'runs'
    if runs_dir.exists():
        shutil.rmtree(runs_dir)  # drop runs that are no longer exported

    selected = [r for r in repository.list_runs(session) if not run_ids or r.run_id in run_ids]
    summaries = []
    for run in selected:
        data = export_run(session, run.run_id, include_responses)
        _write(runs_dir / f'{run.run_id}.json', data)
        ok = [r for r in data['results'] if r['status'] == 'success']
        summaries.append({
            **data['run'],
            'requests': len(data['results']),
            'successful': len(ok),
            'models': sorted({r['model_id'] for r in data['results']}),
            'total_cost': round(sum(r['cost'] or 0 for r in ok), 6),
            'total_tokens': sum(r['total_tokens'] or 0 for r in ok),
            'best_balanced': (data['recommendation'] or {}).get('recommendations', {})
            .get('best_balanced', {}).get('model_id'),
        })

    index = {
        'generated_at': datetime.now(timezone.utc),
        'label': label,
        'includes_responses': include_responses,
        'runs': summaries,
    }
    _write(out_dir / 'index.json', index)
    _write(out_dir / 'models.json', {'models': export_models(session)})
    return index


def main(argv: Optional[List[str]] = None) -> None:
    load_dotenv()
    parser = argparse.ArgumentParser(description='Export TokenSelect results for the report site.')
    parser.add_argument('--out', default='site/data', help='output directory (default: site/data)')
    parser.add_argument('--run', action='append', dest='runs', help='run_id to export (repeatable)')
    parser.add_argument('--include-responses', action='store_true',
                        help='include prompt text and model responses (they become public if you publish)')
    parser.add_argument('--label', help='optional label shown on the site, e.g. "demo data"')
    args = parser.parse_args(argv)

    database = init_db()
    with database.session_scope() as session:
        index = export_all(session, Path(args.out), args.runs, args.include_responses, args.label)
    print(f"Exported {len(index['runs'])} run(s) to {args.out}")


if __name__ == '__main__':
    main()
