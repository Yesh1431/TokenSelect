"""Product licensing: signed license keys verified offline, tiers, entitlements and limits.

A license key is ``TS1.<payload>.<signature>`` (base64url). The payload is JSON describing the
customer, tier, limits and expiry; the signature is Ed25519 over the payload bytes, checked
against ``public_key.pem`` next to this file. Only the holder of the private key can issue keys
(``python -m src.licensing issue``). Without a valid key TokenSelect runs as the free tier.

The key is read from ``TOKENSELECT_LICENSE`` or the file named by ``TOKENSELECT_LICENSE_FILE``.
"""

import base64
import json
import os
from dataclasses import asdict, dataclass, field
from datetime import date, timedelta
from pathlib import Path
from typing import Any, Dict, List, Optional

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives.serialization import load_pem_public_key

PUBLIC_KEY_PATH = Path(__file__).with_name('public_key.pem')
KEY_PREFIX = 'TS1'
DEFAULT_GRACE_DAYS = 14

# Entitlements per tier. None means unlimited. Licenses may override max_models and seats.
TIERS: Dict[str, Dict[str, Any]] = {
    'free': {'features': [], 'max_models': 5, 'seats': 1},
    'pro': {'features': ['live_runs', 'response_export'], 'max_models': 25, 'seats': 5},
    'enterprise': {'features': ['live_runs', 'response_export'], 'max_models': None, 'seats': None},
}
FEATURE_NAMES = {
    'live_runs': 'Starting runs and catalog syncs from the live dashboard and API',
    'response_export': 'Exporting prompts and model responses',
}
UPGRADE_HINT = 'To upgrade, set TOKENSELECT_LICENSE to a Pro or Enterprise license key.'


@dataclass
class LicenseStatus:
    tier: str                      # effective tier (free unless the key is valid or in grace)
    state: str                     # none | valid | grace | expired | invalid
    message: str
    features: List[str] = field(default_factory=list)
    max_models: Optional[int] = None
    seats: Optional[int] = None
    customer: Optional[str] = None
    license_id: Optional[str] = None
    licensed_tier: Optional[str] = None
    expires_at: Optional[str] = None
    grace_ends: Optional[str] = None

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)


class LicenseError(Exception):
    """A licensed limit or feature blocked an action. Mapped to HTTP 402 by the API."""

    def __init__(self, code: str, message: str, status: LicenseStatus, **extra: Any):
        super().__init__(message)
        self.code, self.message, self.status, self.extra = code, message, status, extra

    def to_dict(self) -> Dict[str, Any]:
        return {'code': self.code, 'message': self.message, 'tier': self.status.tier, **self.extra}


# ------------------------------------------------------------------ encoding

def _b64encode(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).decode().rstrip('=')


def _b64decode(text: str) -> bytes:
    return base64.urlsafe_b64decode(text + '=' * (-len(text) % 4))


def encode_key(payload: Dict[str, Any], private_key) -> str:
    """Sign ``payload`` with an Ed25519 private key and return the license key text."""
    body = json.dumps(payload, sort_keys=True, separators=(',', ':')).encode()
    return f'{KEY_PREFIX}.{_b64encode(body)}.{_b64encode(private_key.sign(body))}'


def decode_key(key: str, public_key) -> Dict[str, Any]:
    """Return the payload of a correctly signed key; raise ValueError otherwise."""
    parts = key.strip().split('.')
    if len(parts) != 3 or parts[0] != KEY_PREFIX:
        raise ValueError('not a TokenSelect license key')
    try:
        body, signature = _b64decode(parts[1]), _b64decode(parts[2])
    except ValueError as exc:
        raise ValueError('license key is damaged') from exc
    try:
        public_key.verify(signature, body)
    except InvalidSignature as exc:
        raise ValueError('license key signature is not valid') from exc
    return json.loads(body)


# ------------------------------------------------------------------ status

def _read_key() -> Optional[str]:
    key = os.getenv('TOKENSELECT_LICENSE')
    if key:
        return key
    path = os.getenv('TOKENSELECT_LICENSE_FILE')
    if path and Path(path).is_file():
        return Path(path).read_text(encoding='utf-8')
    return None


def _free(state: str, message: str) -> LicenseStatus:
    tier = TIERS['free']
    return LicenseStatus(tier='free', state=state, message=message, features=list(tier['features']),
                         max_models=tier['max_models'], seats=tier['seats'])


def current(today: Optional[date] = None) -> LicenseStatus:
    """The license in effect now. Never raises: problems fall back to the free tier."""
    key = _read_key()
    if not key:
        return _free('none', 'No license: running the free tier.')
    if not PUBLIC_KEY_PATH.is_file():
        return _free('invalid', 'This build has no license public key, so the license cannot be checked.')
    try:
        payload = decode_key(key, load_pem_public_key(PUBLIC_KEY_PATH.read_bytes()))
        tier_name = payload['tier']
        tier = TIERS[tier_name]
        expires = date.fromisoformat(payload['expires_at'])
    except (ValueError, KeyError, TypeError) as exc:
        return _free('invalid', f'License not accepted ({exc}); running the free tier.')

    today = today or date.today()
    grace_ends = expires + timedelta(days=int(payload.get('grace_days', DEFAULT_GRACE_DAYS)))
    common = dict(customer=payload.get('customer'), license_id=payload.get('license_id'),
                  licensed_tier=tier_name, expires_at=expires.isoformat(), grace_ends=grace_ends.isoformat())
    if today > grace_ends:
        status = _free('expired', f'The {tier_name.capitalize()} license expired on {expires.isoformat()}; '
                                  'running the free tier. Renew the license to restore it.')
        for k, v in common.items():
            setattr(status, k, v)
        return status
    if today > expires:
        state = 'grace'
        message = (f'The {tier_name.capitalize()} license expired on {expires.isoformat()}. It keeps working until '
                   f'{grace_ends.isoformat()} ({(grace_ends - today).days} days); renew it before then.')
    else:
        state, message = 'valid', f'{tier_name.capitalize()} license for {payload.get("customer") or "this install"}.'
    return LicenseStatus(
        tier=tier_name, state=state, message=message,
        features=sorted(set(tier['features']) | set(payload.get('features', []))),
        max_models=payload.get('max_models', tier['max_models']),
        seats=payload.get('seats', tier['seats']),
        **common,
    )


def require(feature: str) -> LicenseStatus:
    """Raise ``LicenseError`` unless the current license includes ``feature``."""
    status = current()
    if feature not in status.features:
        name = FEATURE_NAMES.get(feature, feature)
        raise LicenseError('feature_not_licensed',
                           f'{name} is not included in the {status.tier.capitalize()} tier. {UPGRADE_HINT}',
                           status, feature=feature)
    return status


def check_model_limit(active_models: int) -> None:
    """Raise ``LicenseError`` if one more active model would exceed the licensed limit."""
    status = current()
    if status.max_models is not None and active_models >= status.max_models:
        raise LicenseError('model_limit',
                           f'The {status.tier.capitalize()} tier allows {status.max_models} active models and '
                           f'{active_models} are registered. Deactivate a model or upgrade. {UPGRADE_HINT}',
                           status, limit=status.max_models, used=active_models)
