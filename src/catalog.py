"""Sync model metadata from OpenRouter's public model list into the registry.

Free models (benchmarked) get a working endpoint config. Frontier models are registered
inactive with their published context window and prices, for comparison only.

    python -m src.catalog --suite free
"""

import argparse
from typing import Any, Dict, Iterable, List, Optional

import httpx
from dotenv import load_dotenv
from sqlalchemy.orm import Session

from .storage import init_db, repository

OPENROUTER_MODELS_URL = 'https://openrouter.ai/api/v1/models'
OPENROUTER_CHAT_URL = 'https://openrouter.ai/api/v1/chat/completions'
OPENROUTER_KEY_ENV = 'OPENROUTER_API_KEY'


def fetch_catalog(client: Optional[httpx.Client] = None) -> List[Dict[str, Any]]:
    """Return OpenRouter's model list (public, no key needed)."""
    client = client or httpx.Client(timeout=30)
    resp = client.get(OPENROUTER_MODELS_URL)
    resp.raise_for_status()
    return resp.json()['data']


def _per_1k(per_token: Any) -> float:
    try:
        return round(float(per_token) * 1000, 9)
    except (TypeError, ValueError):
        return 0.0


def to_config(entry: Dict[str, Any], model_class: str) -> Dict[str, Any]:
    """Map one OpenRouter catalog entry to a model config."""
    model_id = entry['id']
    vendor = model_id.split('/', 1)[0].lstrip('~')
    config = {
        'model_id': model_id,
        'provider': vendor,
        'model_name': model_id,
        'model_family': entry.get('name'),
        'context_window': entry.get('context_length'),
        'pricing_input_per_1k': _per_1k(entry.get('pricing', {}).get('prompt')),
        'pricing_output_per_1k': _per_1k(entry.get('pricing', {}).get('completion')),
        'model_class': model_class,
        'source': 'openrouter',
    }
    if model_class == 'free':
        config.update({
            'active_flag': True,
            'endpoint_url': OPENROUTER_CHAT_URL,
            'request_format': 'openai_compatible',
            'auth_type': 'bearer',
            'auth_env_var': OPENROUTER_KEY_ENV,
            'timeout_seconds': 180,
            'retry_count': 3,
        })
    else:
        config['active_flag'] = False  # specs only: never benchmarked
    return config


def sync(session: Session, catalog: Iterable[Dict[str, Any]],
         free_ids: Iterable[str], frontier_ids: Iterable[str]) -> Dict[str, List[str]]:
    """Upsert the selected models. Returns which ids were synced and which were missing."""
    by_id = {m['id']: m for m in catalog}
    result = {'free': [], 'frontier': [], 'missing': []}
    for model_class, ids in (('free', free_ids), ('frontier', frontier_ids)):
        for model_id in ids:
            entry = by_id.get(model_id)
            if entry is None:
                result['missing'].append(model_id)
                continue
            repository.upsert_model(session, to_config(entry, model_class))
            result[model_class].append(model_id)
    return result


def sync_suite_models(session: Session, suite: Dict[str, Any],
                      client: Optional[httpx.Client] = None) -> Dict[str, List[str]]:
    return sync(session, fetch_catalog(client), suite.get('free_models', []), suite.get('frontier_models', []))


def main(argv: Optional[List[str]] = None) -> None:
    from .benchmarks.cases import load_suite

    load_dotenv()
    parser = argparse.ArgumentParser(description='Sync suite models from the OpenRouter catalog.')
    parser.add_argument('--suite', default='free')
    args = parser.parse_args(argv)
    database = init_db()
    with database.session_scope() as session:
        result = sync_suite_models(session, load_suite(args.suite))
    print(f"free: {len(result['free'])}, frontier: {len(result['frontier'])}, missing: {result['missing']}")


if __name__ == '__main__':
    main()
