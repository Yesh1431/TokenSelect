"""License tooling.

    python -m src.licensing keygen --private-key ~/tokenselect-license.pem
    python -m src.licensing issue --private-key ~/tokenselect-license.pem --tier pro \\
        --customer "Acme" --expires 2027-12-31 [--seats 10] [--max-models 50] [--grace-days 14]
    python -m src.licensing status

keygen writes the private key to the path you give (keep it out of the repository) and the
public key to src/licensing/public_key.pem, which is committed and used to verify keys.
"""

import argparse
import json
import os
import uuid
from datetime import date
from pathlib import Path
from typing import List, Optional

from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

from . import DEFAULT_GRACE_DAYS, PUBLIC_KEY_PATH, TIERS, current, encode_key


def keygen(private_key_path: Path, public_key_path: Path = PUBLIC_KEY_PATH) -> None:
    if private_key_path.exists():
        raise SystemExit(f'{private_key_path} already exists; refusing to overwrite a signing key')
    key = Ed25519PrivateKey.generate()
    private_key_path.write_bytes(key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
                                                   serialization.NoEncryption()))
    os.chmod(private_key_path, 0o600)
    public_key_path.write_bytes(key.public_key().public_bytes(serialization.Encoding.PEM,
                                                              serialization.PublicFormat.SubjectPublicKeyInfo))


def issue(private_key_path: Path, tier: str, customer: str, expires: str, seats: Optional[int] = None,
          max_models: Optional[int] = None, grace_days: int = DEFAULT_GRACE_DAYS) -> str:
    if tier not in TIERS or tier == 'free':
        raise SystemExit(f'tier must be one of: {", ".join(t for t in TIERS if t != "free")}')
    date.fromisoformat(expires)  # validate
    payload = {'license_id': str(uuid.uuid4()), 'customer': customer, 'tier': tier,
               'issued_at': date.today().isoformat(), 'expires_at': expires, 'grace_days': grace_days}
    if seats is not None:
        payload['seats'] = seats
    if max_models is not None:
        payload['max_models'] = max_models
    private_key = serialization.load_pem_private_key(private_key_path.read_bytes(), password=None)
    return encode_key(payload, private_key)


def main(argv: Optional[List[str]] = None) -> None:
    parser = argparse.ArgumentParser(description='Create and inspect TokenSelect license keys.')
    sub = parser.add_subparsers(dest='command', required=True)
    k = sub.add_parser('keygen', help='create a signing key pair')
    k.add_argument('--private-key', required=True, type=Path)
    i = sub.add_parser('issue', help='issue a signed license key')
    i.add_argument('--private-key', required=True, type=Path)
    i.add_argument('--tier', required=True)
    i.add_argument('--customer', required=True)
    i.add_argument('--expires', required=True, help='YYYY-MM-DD')
    i.add_argument('--seats', type=int)
    i.add_argument('--max-models', type=int)
    i.add_argument('--grace-days', type=int, default=DEFAULT_GRACE_DAYS)
    sub.add_parser('status', help='show the license in effect')
    args = parser.parse_args(argv)

    if args.command == 'keygen':
        keygen(args.private_key)
        print(f'Private key: {args.private_key} (keep it secret, never commit it)')
        print(f'Public key:  {PUBLIC_KEY_PATH} (commit it)')
    elif args.command == 'issue':
        print(issue(args.private_key, args.tier, args.customer, args.expires, args.seats, args.max_models,
                    args.grace_days))
    else:
        print(json.dumps(current().to_dict(), indent=2))


if __name__ == '__main__':
    main()
