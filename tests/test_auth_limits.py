"""Authentication regressions for the isolated PostgreSQL and Redis test stack."""
from concurrent.futures import ProcessPoolExecutor
from multiprocessing import get_context
import secrets
from types import SimpleNamespace
import time

import django
from django.apps import apps
from django.conf import settings
from django.contrib.auth import get_user_model
from django.core.cache import cache
from django.test import Client
import pytest
from rest_framework.exceptions import Throttled

from tms import auth_limits


@pytest.fixture
def account(db):
    cache.clear()  # Dedicated test Redis database, separate from the test web server.
    password = secrets.token_urlsafe(32)
    user = get_user_model().objects.create_user('fixture-auth', 'auth@example.invalid', password)
    return {'username': user.username, 'password': password}


def session(client, credentials, address='192.0.2.10', **headers):
    return client.post('/api/v1/session/', credentials, content_type='application/json',
                       secure=True, HTTP_ORIGIN='https://testserver', REMOTE_ADDR=address, **headers)


def test_blocked_password_then_expiry(account):
    client = Client()
    for _ in range(10):
        assert session(client, {**account, 'password': 'synthetic-invalid'}).status_code == 400
    blocked = session(client, account)
    assert blocked.status_code == 429
    assert 0 < int(blocked['Retry-After']) <= 60
    assert '_auth_user_id' not in client.session
    assert client.get('/api/v1/projects/').status_code == 403
    time.sleep(int(blocked['Retry-After']) + 1)
    assert session(client, account).status_code == 200
    assert client.get('/api/v1/projects/').status_code == 200


def test_source_and_account_budgets_and_known_device(account):
    remembered = Client()
    assert session(remembered, account).status_code == 200
    cookie = remembered.cookies[auth_limits.DEVICE_COOKIE]
    assert cookie['httponly'] and cookie['secure'] and cookie['samesite'] == 'Strict'
    assert remembered.delete('/api/v1/session/').status_code == 204
    wrong = {**account, 'password': 'synthetic-invalid'}
    unknown = session(Client(), {**wrong, 'username': 'fixture-absent'})
    for index in range(9):
        denied = session(Client(), wrong, f'192.0.2.{30 + index}')
        assert denied.status_code == unknown.status_code == 400
        assert denied.content == unknown.content
    fresh = Client()
    assert session(fresh, account, '192.0.2.50').status_code == 429
    fresh.cookies[auth_limits.DEVICE_COOKIE] = 'synthetic-invalid-signature'
    assert session(fresh, account, '192.0.2.51').status_code == 429
    assert session(remembered, wrong, '192.0.2.52').status_code == 400
    assert session(remembered, account, '192.0.2.52').status_code == 200
    assert remembered.delete('/api/v1/session/').status_code == 204
    for index in range(8):
        assert session(remembered, {**wrong, 'username': f'fixture-other-{index}'},
                       '192.0.2.52').status_code == 400
    assert session(remembered, account, '192.0.2.52').status_code == 429


def test_csrf_logout_and_replay(account):
    client = Client(enforce_csrf_checks=True)
    assert session(client, account).status_code == 403
    token = client.get('/api/v1/session/', secure=True).json()['csrf']
    entered = session(client, account, HTTP_X_CSRFTOKEN=token)
    assert entered.status_code == 200
    saved = client.cookies[settings.SESSION_COOKIE_NAME].value
    assert client.delete('/api/v1/session/', secure=True).status_code == 403
    assert client.get('/api/v1/projects/').status_code == 200
    assert client.delete('/api/v1/session/', secure=True,
                         HTTP_ORIGIN='https://testserver', HTTP_X_CSRFTOKEN=entered.json()['csrf']).status_code == 204
    replay = Client()
    replay.cookies[settings.SESSION_COOKIE_NAME] = saved
    assert replay.get('/api/v1/projects/').status_code == 403


@pytest.mark.parametrize(('peer','header','expected'), [
    ('192.0.2.1', '198.51.100.12', '198.51.100.12'),
    ('192.0.2.2', '198.51.100.12', '192.0.2.2'),
    ('192.0.2.1', 'invalid,chain', 'unresolved'),
    ('192.0.2.1', '2001:db8::42', '2001:db8::/64'),
])
def test_only_configured_peer_can_supply_address(monkeypatch, peer, header, expected):
    monkeypatch.setattr(auth_limits, 'TRUSTED_PROXY', '192.0.2.1')
    request = SimpleNamespace(META={'REMOTE_ADDR': peer, 'HTTP_X_REAL_IP': header,
                                   'HTTP_X_FORWARDED_FOR': '203.0.113.7'})
    assert auth_limits.client_ip(request) == expected


def reserve(scope):
    # Spawned interpreters do not inherit pytest-django's initialized registry.
    if not apps.ready:
        django.setup()
    request = SimpleNamespace(META={'REMOTE_ADDR': '192.0.2.40'})
    try:
        auth_limits.protect(request, scope, 'fixture', 10, 10, 60)
    except Throttled:
        return False
    return True


def test_concurrent_processes_share_budget():
    scope = 'test-' + secrets.token_hex(10)
    with ProcessPoolExecutor(4, mp_context=get_context('spawn')) as workers:
        assert sum(workers.map(reserve, [scope] * 24)) == 10


def test_store_unavailable_fails_closed(monkeypatch, account):
    def unavailable():
        raise auth_limits.RedisError()
    monkeypatch.setattr(auth_limits, 'store', unavailable)
    client = Client()
    assert session(client, account).status_code == 503
    assert client.get('/api/v1/projects/').status_code == 403


def test_reset_limits_and_disabled_mail(account, settings):
    settings.TMS_EMAIL_ENABLED = False
    client = Client()
    def reset(email, ip):
        return client.post('/api/v1/password-reset/', {'email': email},
                           content_type='application/json', REMOTE_ADDR=ip)
    known = reset('auth@example.invalid', '192.0.2.70')
    missing = reset('missing@example.invalid', '192.0.2.70')
    assert known.status_code == missing.status_code == 503
    assert known.content == missing.content
    for i in range(3):
        assert reset(f'other-{i}@example.invalid','192.0.2.70').status_code == 503
    source_block = reset('fresh@example.invalid','192.0.2.70')
    assert source_block.status_code == 429 and 0 < int(source_block['Retry-After']) <= 3600
    for i in range(4):
        assert reset('auth@example.invalid',f'192.0.2.{80+i}').status_code == 503
    account_block = reset('AUTH@example.invalid','192.0.2.90')
    assert account_block.status_code == 429 and 0 < int(account_block['Retry-After']) <= 3600
