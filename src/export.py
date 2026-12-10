"""Export benchmark results to static JSON for the report website (``site/``).

    python -m src.export --out site/data                 # all runs
    python -m src.export --out site/data --run RUN_ID    # selected runs
    python -m src.export --out site/data --include-responses
    python -m src.export --out site/data --prune         # also drop runs this database doesn't have

By default the export leaves out endpoint URLs, API-key env var names, prompt text,
model responses and raw provider error bodies, because the published site may be public.
"""

import argparse
import json
import math
import re
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from dotenv import load_dotenv
from sqlalchemy.orm import Session

from .analytics import create_comparison_table
from .metrics import recommend_best_model
from .storage import Prompt, init_db, repository

PRIVATE_MODEL_FIELDS = ('endpoint_url', 'auth_env_var', 'request_template')


def jsonable(value: Any) -> Any:
    if isinstance(value, datetime):
        return value.isoformat()
    if isinstance(value, float) and (math.isnan(value) or math.isinf(value)):
        return None
    if isinstance(value, dict):
        return {k: jsonable(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [jsonable(v) for v in value]
    return value


def public_error(message: Optional[str]) -> Optional[str]:
    """Reduce an ``HTTP NNN: {json}`` error to its readable message.

    Provider error bodies can carry account details (e.g. a user id), so the raw body is
    only exported with ``--include-responses``.
    """
    match = re.match(r'(HTTP \d{3}): (\{.*)', message or '', re.S)
    if not match:
        return message
    try:
        error = json.loads(match.group(2)).get('error') or {}
        text, raw = error.get('message'), (error.get('metadata') or {}).get('raw')
    except (ValueError, AttributeError):  # bodies are stored cut at 500 chars, so often not valid JSON
        found = {k: re.search(r'"%s":"((?:[^"\\]|\\.)*)"' % k, match.group(2)) for k in ('message', 'raw')}
        text, raw = (m.group(1) if m else None for m in found.values())
    text = str(text or 'provider error').strip()
    return f'{match.group(1)}: {text}' + (f' ({str(raw).strip()[:200]})' if isinstance(raw, str) and raw else '')


def strip_responses(data: Dict[str, Any]) -> Dict[str, Any]:
    """Remove prompt text, responses and raw provider error bodies from an exported run document."""
    return {
        **data,
        'prompts': [{k: v for k, v in p.items() if k != 'prompt_text'} for p in data.get('prompts', [])],
        'results': [{**{k: v for k, v in r.items() if k != 'response_text'},
                     **({'error_message': public_error(r['error_message'])} if 'error_message' in r else {})}
                    for r in data.get('results', [])],
    }


def _write(path: Path, data: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(jsonable(data), indent=2) + '\n', encoding='utf-8')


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
                'case_id': p.case_id if p else None,
                'context_size': p.context_size if p else None,
                'task_type': p.task_type if p else None,
                'has_expected_output': bool(p and p.expected_output),
                **({'prompt_text': p.prompt_text if p else None} if include_responses else {}),
            }
    if not include_responses:
        rows = [{**{k: v for k, v in r.items() if k != 'response_text'},
                 'error_message': public_error(r['error_message'])} for r in rows]

    comparison = create_comparison_table(rows).reset_index().to_dict('records')
    recommendation = recommend_best_model(rows, task_type=run.task_type or 'general')
    return {
        'run': {'run_id': run.run_id, 'benchmark_name': run.benchmark_name, 'task_type': run.task_type,
                'status': run.status, 'created_at': run.created_at, 'total_requests': run.total_requests},
        'prompts': list(prompts.values()),
        'results': rows,
        'comparison': comparison,
        'recommendation': None if 'error' in recommendation else recommendation,
    }


def run_summary(data: Dict[str, Any]) -> Dict[str, Any]:
    """One line of ``index.json`` for an exported run."""
    ok = [r for r in data['results'] if r['status'] == 'success']
    return {
        **data['run'],
        'requests': len(data['results']),
        'successful': len(ok),
        'models': sorted({r['model_id'] for r in data['results']}),
        'total_cost': round(sum(r['cost'] or 0 for r in ok), 6),
        'total_tokens': sum(r['total_tokens'] or 0 for r in ok),
        'best_balanced': (data['recommendation'] or {}).get('recommendations', {})
        .get('best_balanced', {}).get('model_id'),
    }


def build_index(
    session: Session,
    run_ids: Optional[List[str]] = None,
    include_responses: bool = False,
    label: Optional[str] = None,
    live: bool = False,
) -> Tuple[Dict[str, Any], Dict[str, Dict[str, Any]]]:
    """Return ``(index, runs)``: the index document and each exported run by id."""
    selected = [r for r in repository.list_runs(session) if not run_ids or r.run_id in run_ids]
    runs = {r.run_id: export_run(session, r.run_id, include_responses) for r in selected}
    index = {
        'generated_at': datetime.now(timezone.utc),
        'label': label,
        'live': live,
        'includes_responses': include_responses,
        'runs': [run_summary(data) for data in runs.values()],
    }
    return index, runs


def export_all(
    session: Session,
    out_dir: Path,
    run_ids: Optional[List[str]] = None,
    include_responses: bool = False,
    label: Optional[str] = None,
    prune: bool = False,
) -> Dict[str, Any]:
    """Write ``index.json``, ``models.json`` and ``runs/<id>.json`` under ``out_dir``.

    Runs already in ``out_dir`` that this export doesn't write (e.g. published runs missing from this
    database) are kept and stay in the index, stripped like this export unless it includes responses.
    ``prune=True`` deletes them instead. The result's ``kept``
    and ``pruned`` list those run ids; neither key is written to ``index.json``.
    """
    out_dir = Path(out_dir)
    runs_dir = out_dir / 'runs'
    index, runs = build_index(session, run_ids, include_responses, label)

    old_path = out_dir / 'index.json'
    old_index = json.loads(old_path.read_text(encoding='utf-8')) if old_path.exists() else {}
    others = [r for r in old_index.get('runs', [])
              if r['run_id'] not in runs and (runs_dir / f"{r['run_id']}.json").exists()]
    pruned = []
    if prune:
        for path in sorted(runs_dir.glob('*.json')) if runs_dir.exists() else []:
            if path.stem not in runs:
                path.unlink()
                pruned.append(path.stem)
        others = []
    elif others:
        if not include_responses:  # an earlier --include-responses export may have written them
            for summary in others:
                path = runs_dir / f"{summary['run_id']}.json"
                _write(path, strip_responses(json.loads(path.read_text(encoding='utf-8'))))
        index['runs'] = sorted(jsonable(index['runs']) + others, key=lambda r: r.get('created_at') or '',
                               reverse=True)

    for run_id, data in runs.items():
        _write(runs_dir / f'{run_id}.json', data)
    _write(out_dir / 'index.json', index)
    _write(out_dir / 'models.json', {'models': export_models(session)})
    return {**index, 'kept': [r['run_id'] for r in others], 'pruned': pruned}


def main(argv: Optional[List[str]] = None) -> None:
    load_dotenv()
    parser = argparse.ArgumentParser(description='Export TokenSelect results for the report site.')
    parser.add_argument('--out', default='site/data', help='output directory (default: site/data)')
    parser.add_argument('--run', action='append', dest='runs', help='run_id to export (repeatable)')
    parser.add_argument('--include-responses', action='store_true',
                        help='include prompt text and model responses (they become public if you publish)')
    parser.add_argument('--label', help='optional label shown on the site, e.g. "demo data"')
    parser.add_argument('--prune', action='store_true',
                        help='delete runs in the output directory that this export does not write')
    args = parser.parse_args(argv)

    database = init_db()
    with database.session_scope() as session:
        result = export_all(session, Path(args.out), args.runs, args.include_responses, args.label, args.prune)
    print(f"Exported {len(result['runs']) - len(result['kept'])} run(s) to {args.out}")
    if result['kept']:
        print(f"Kept {len(result['kept'])} run(s) already there (--prune drops them): {', '.join(result['kept'])}")
    if result['pruned']:
        print(f"Deleted {len(result['pruned'])} run(s): {', '.join(result['pruned'])}")


if __name__ == '__main__':
    main()
