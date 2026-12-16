"""pytest-django owns isolated test database setup and rollback.

Only the dedicated test Compose project may invoke this suite. Production DBs
are never flushed. Django creates/destroys a separate test_atlas_test database.
"""
import os
from types import SimpleNamespace

import pytest


def pytest_configure(config):
    if os.environ.get('TMS_TESTING') != '1' or os.environ.get('POSTGRES_DB') != 'atlas_test':
        raise pytest.UsageError('Use compose.test.yaml; TMS_TESTING=1 and POSTGRES_DB=atlas_test required')
    os.environ.setdefault('DJANGO_SETTINGS_MODULE', 'config.settings')
    import django
    django.setup()


@pytest.fixture
def world(tmp_path, db):
    from cryptography.fernet import Fernet
    from django.contrib.auth import get_user_model
    from django.core.cache import cache
    from django.db import transaction
    from django.test import override_settings
    from rest_framework.test import APIClient
    from tms.models import Project, Membership
    cache.clear()
    with transaction.atomic(), override_settings(MEDIA_ROOT=str(tmp_path), TMS_ENCRYPTION_KEY=Fernet.generate_key().decode()):
        users = {}
        for name in ('owner', 'editor', 'viewer', 'outsider'):
            users[name] = get_user_model().objects.create_user('pytest-' + name, password='Synthetic-Test-Password-274!')
        project = Project.objects.create(key='REG', name='Synthetic regression')
        for role in ('owner', 'editor', 'viewer'):
            Membership.objects.create(project=project, user=users[role], role=role)
        clients = {}
        for name, user in users.items():
            clients[name] = APIClient()
            clients[name].force_authenticate(user)
        yield SimpleNamespace(project=project, users=users, clients=clients)
        transaction.set_rollback(True)


@pytest.fixture
def scenario(world):
    owner = world.clients['owner']
    response = owner.post('/api/v1/versions/', {
        'project': str(world.project.id), 'title': 'Independent action and expectation',
        'payload': {'steps': [
            {'id': 'open', 'kind': 'action', 'action': 'Open the page', 'required': True},
            {'id': 'open-check', 'kind': 'expected', 'parent_id': 'open', 'action': 'Page is available', 'required': True},
            {'id': 'navigate', 'kind': 'action', 'action': 'Navigate to the related object', 'required': True},
            {'id': 'navigate-check', 'kind': 'expected', 'parent_id': 'navigate', 'action': 'Correct object is open', 'required': True},
        ]}}, format='json')
    assert response.status_code == 201, response.data
    version = response.data
    assert owner.post(f'/api/v1/versions/{version["id"]}/transition/', {'action': 'submit'}, format='json').status_code == 200
    approved = world.clients['editor'].post(f'/api/v1/versions/{version["id"]}/transition/', {'action': 'approve'}, format='json')
    assert approved.status_code == 200, approved.data
    return approved.data


@pytest.fixture
def run(world, scenario):
    response = world.clients['owner'].post('/api/v1/runs/', {
        'project': str(world.project.id), 'name': 'Synthetic manual regression',
        'selection': {'case_ids': [scenario['case']]},
    }, format='json')
    assert response.status_code == 201, response.data
    return response.data


@pytest.fixture
def execution(world, run):
    response = world.clients['owner'].get('/api/v1/executions/', {'run': run['id']})
    assert response.status_code == 200
    assert response.data['count'] == 1
    return response.data['results'][0]
