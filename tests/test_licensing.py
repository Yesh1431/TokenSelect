"""License keys, tiers, expiry/grace and the limits they enforce."""

from datetime import date

import pytest
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from fastapi.testclient import TestClient

from src import licensing
from src.api.app import app
from src.export import export_all
from src.licensing.__main__ import issue as cli_issue
from src.licensing.__main__ import keygen
from src.storage import repository


def model(i, active=True):
    return {'model_id': f'm{i}', 'provider': 'p', 'model_name': f'm{i}', 'auth_type': 'none',
            'endpoint_url': 'https://x.local/v1/chat/completions', 'active_flag': active}


# ------------------------------------------------------------------ keys and status

def test_no_license_is_free_tier(license_issuer):
    status = licensing.current()
    assert (status.tier, status.state, status.max_models, status.features) == ('free', 'none', 5, [])


def test_valid_pro_license(license_issuer):
    license_issuer('pro', seats=12)
    status = licensing.current(today=date(2027, 1, 1))
    assert (status.tier, status.state, status.customer, status.seats) == ('pro', 'valid', 'Test Co', 12)
    assert status.max_models == 25 and 'live_runs' in status.features


def test_enterprise_is_unlimited_unless_the_license_says_otherwise(license_issuer):
    license_issuer('enterprise')
    assert licensing.current().max_models is None
    license_issuer('enterprise', max_models=500)
    assert licensing.current().max_models == 500


def test_tampered_key_falls_back_to_free(license_issuer, monkeypatch):
    prefix, payload, signature = license_issuer('pro', activate=False).split('.')
    forged = licensing._b64decode(payload).replace(b'"pro"', b'"enterprise"')
    monkeypatch.setenv('TOKENSELECT_LICENSE', '.'.join([prefix, licensing._b64encode(forged), signature]))
    status = licensing.current()
    assert (status.tier, status.state) == ('free', 'invalid') and 'signature' in status.message


def test_key_signed_by_someone_else_is_rejected(license_issuer, monkeypatch):
    other = licensing.encode_key({'tier': 'enterprise', 'expires_at': '2099-01-01'}, Ed25519PrivateKey.generate())
    monkeypatch.setenv('TOKENSELECT_LICENSE', other)
    assert licensing.current().state == 'invalid'


@pytest.mark.parametrize('text', ['garbage', 'TS1.!!!.???', 'TS2.a.b'])
def test_malformed_keys_are_invalid_not_errors(license_issuer, monkeypatch, text):
    monkeypatch.setenv('TOKENSELECT_LICENSE', text)
    assert licensing.current().state == 'invalid'


def test_expiry_grace_period_then_free(license_issuer):
    license_issuer('pro', expires='2027-06-30', grace_days=14)
    in_grace = licensing.current(today=date(2027, 7, 5))
    assert (in_grace.tier, in_grace.state) == ('pro', 'grace')
    assert '2027-07-14' in in_grace.message and '9 days' in in_grace.message
    after = licensing.current(today=date(2027, 7, 15))
    assert (after.tier, after.state, after.licensed_tier) == ('free', 'expired', 'pro')
    assert 'expired on 2027-06-30' in after.message


def test_license_file_is_read(license_issuer, tmp_path, monkeypatch):
    path = tmp_path / 'tokenselect.lic'
    path.write_text(license_issuer('pro', activate=False))
    monkeypatch.setenv('TOKENSELECT_LICENSE_FILE', str(path))
    assert licensing.current().tier == 'pro'


def test_build_without_public_key_cannot_verify(license_issuer, tmp_path, monkeypatch):
    license_issuer('pro')
    monkeypatch.setattr(licensing, 'PUBLIC_KEY_PATH', tmp_path / 'missing.pem')
    assert licensing.current().state == 'invalid'


def test_cli_keygen_and_issue_round_trip(tmp_path, monkeypatch):
    private, public = tmp_path / 'signing.pem', tmp_path / 'public.pem'
    keygen(private, public)
    assert oct(private.stat().st_mode & 0o777) == '0o600'
    with pytest.raises(SystemExit):
        keygen(private, public)  # never overwrites a signing key
    monkeypatch.setattr(licensing, 'PUBLIC_KEY_PATH', public)
    monkeypatch.setenv('TOKENSELECT_LICENSE', cli_issue(private, 'enterprise', 'Acme', '2099-01-01', seats=40))
    status = licensing.current()
    assert (status.tier, status.customer, status.seats) == ('enterprise', 'Acme', 40)
    with pytest.raises(SystemExit):
        cli_issue(private, 'free', 'Acme', '2099-01-01')


# ------------------------------------------------------------------ enforcement

def test_model_limit_counts_only_active_models(license_issuer, session):
    for i in range(5):
        repository.create_model(session, model(i))
    repository.create_model(session, model(99, active=False))  # inactive (e.g. frontier specs) is fine
    with pytest.raises(licensing.LicenseError) as err:
        repository.create_model(session, model(5))
    assert err.value.code == 'model_limit' and '5 active models' in err.value.message
    repository.upsert_model(session, model(0))  # updating an already-active model is fine
    with pytest.raises(licensing.LicenseError):
        repository.upsert_model(session, model(99))  # activating one is not


def test_pro_license_raises_the_model_limit(license_issuer, session):
    license_issuer('pro')
    for i in range(6):
        repository.create_model(session, model(i))


def test_response_export_needs_license(license_issuer, session, tmp_path):
    with pytest.raises(licensing.LicenseError) as err:
        export_all(session, tmp_path, include_responses=True)
    assert err.value.code == 'feature_not_licensed'
    export_all(session, tmp_path)  # the public, response-free export stays free


@pytest.fixture
def client(global_memory_db, license_issuer):
    with TestClient(app) as c:
        yield c


def test_api_reports_license_and_usage(client, license_issuer):
    client.post('/models', json=model(1))
    body = client.get('/license').json()
    assert body['tier'] == 'free' and body['usage'] == {'active_models': 1}
    license_issuer('pro')
    assert client.get('/license').json()['tier'] == 'pro'


def test_api_limit_hit_is_402_with_a_clear_message(client):
    for i in range(5):
        assert client.post('/models', json=model(i)).status_code == 201
    resp = client.post('/models', json=model(5))
    assert resp.status_code == 402
    detail = resp.json()['detail']
    assert detail['code'] == 'model_limit' and detail['limit'] == 5 and detail['used'] == 5
    assert 'TOKENSELECT_LICENSE' in detail['message']


def test_api_live_runs_need_pro(client):
    resp = client.post('/suites/free/start')
    assert resp.status_code == 402
    assert resp.json()['detail']['code'] == 'feature_not_licensed'
    assert client.post('/catalog/sync').status_code == 402
