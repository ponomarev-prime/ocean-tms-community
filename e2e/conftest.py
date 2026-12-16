"""Real browser + HTTP sessions; never connect to the user's running instance."""
import os
from types import SimpleNamespace
from uuid import uuid4

import pytest
from playwright.sync_api import expect

BASE = 'http://frontend:8080'
PASSWORD = 'Synthetic-E2E-Only-Password-274!'


def pytest_configure(config):
    if os.getenv('TMS_TESTING') != '1' or os.getenv('TMS_E2E_BASE_URL') != BASE:
        raise pytest.UsageError('Use the isolated compose.test.yaml e2e service')
    expect.set_options(timeout=10000)


class API:
    def __init__(self, request):
        self.request = request

    def call(self, method, path, data=None, status=200):
        headers = {}
        if method != 'GET':
            session = self.request.get(BASE + '/api/v1/session/')
            assert session.ok, session.text()
            headers['X-CSRFToken'] = session.json()['csrf']
        response = self.request.fetch(BASE + '/api/v1/' + path, method=method, data=data, headers=headers)
        assert response.status == status, (path, response.status, response.text())
        return response.json() if response.body() else None

    def login(self, role):
        self.call('POST', 'session/', {'username': 'e2e-' + role, 'password': PASSWORD})
        return self


@pytest.fixture(scope='session')
def credentials(playwright):
    # Login once per role. Every test gets fresh browser context/localStorage.
    states = {}
    for role in ('admin', 'owner', 'reviewer', 'viewer', 'outsider'):
        request = playwright.request.new_context()
        API(request).login(role)
        states[role] = request.storage_state()
        request.dispose()
    return states


@pytest.fixture
def browser_context_args(browser_context_args, credentials):
    return {**browser_context_args, 'storage_state': credentials['owner'], 'viewport': {'width': 1440, 'height': 1000}}


@pytest.fixture
def role_page(new_context, credentials):
    def create(role):
        context = new_context()
        context.clear_cookies()
        context.add_cookies(credentials[role]['cookies'])
        return context.new_page(), API(context.request)
    return create


@pytest.fixture
def project(playwright, credentials, context):
    request = playwright.request.new_context(storage_state=credentials['admin'])
    admin = API(request)
    project = admin.call('POST', 'projects/', {'key': 'E' + uuid4().hex[:10], 'name': 'Synthetic browser ' + uuid4().hex[:8]}, status=201)
    for username, role in [('owner', 'owner'), ('reviewer', 'editor'), ('viewer', 'viewer')]:
        admin.call('POST', f'projects/{project["id"]}/members/', {'username': 'e2e-' + username, 'role': role})
    request.dispose()
    api = API(context.request)
    return SimpleNamespace(id=project['id'], api=api, template=f'projects/{project["id"]}/case-template/')


def open_view(page, project, view='templates', version=None):
    page.goto(BASE + f'/#project={project.id}&view={view}' + (f'&case={version["id"]}' if version else ''))
    if version:
        expect(page.locator('.case-document h1')).to_have_text(version['title'])
    elif view == 'automation':
        expect(page.get_by_role('heading', name='Репозиторий автотестов', exact=True)).to_be_visible()
    elif view == 'templates':
        expect(page.locator('.module-row')).to_have_count(10)
    else:
        expect(page.get_by_role('button', name='+ Новый кейс', exact=True)).to_be_visible()


def configure(project, **changes):
    current = project.api.call('GET', project.template)['template']
    modules = [{k: m[k] for k in ('id', 'enabled', 'required')} for m in current['modules']]
    for module in modules:
        module.update(changes.get(module['id'], {}))
    return project.api.call('PUT', project.template, {'revision': current['revision'], 'modules': modules})['template']


def draft(project, **payload):
    return project.api.call('POST', 'versions/', {
        'project': project.id, 'title': 'Synthetic modular scenario',
        'payload': {'steps': [
            {'id': 'open', 'kind': 'action', 'action': 'Open a related device', 'required': True},
            {'id': 'check', 'kind': 'expected', 'parent_id': 'open', 'action': 'Correct device is shown', 'required': True},
        ], **payload},
    }, status=201)
