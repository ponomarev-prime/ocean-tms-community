import copy

import pytest
from rest_framework.test import APIClient


def save(client, ex, step, status, actual=''):
    return client.patch(f'/api/v1/executions/{ex["id"]}/step/', {
        'revision': ex['revision'], 'step_id': step, 'status': status, 'actual': actual,
    }, format='json')


def finish(client, run, **values):
    return client.post(f'/api/v1/runs/{run["id"]}/transition/', {'state': 'completed', **values}, format='json')


def test_failed_partial_run_survives_reopen_and_completion(world, run, execution):
    client = world.clients['owner']
    ex = save(client, execution, 'open', 'PASSED').data
    ex = save(client, ex, 'open-check', 'FAILED', 'Observed error').data
    fresh_client = APIClient()
    fresh_client.force_authenticate(world.users['owner'])
    reopened = fresh_client.get(f'/api/v1/executions/{ex["id"]}/').data
    assert reopened['results'] == ex['results']
    summary = fresh_client.get(f'/api/v1/runs/{run["id"]}/completion/').data
    assert summary['missing_required_steps'] == 2
    assert finish(fresh_client, run).status_code == 400
    assert finish(fresh_client, run, reason='Stopped after failure').status_code == 200
    final = fresh_client.get(f'/api/v1/executions/{ex["id"]}/').data
    assert final['status'] == 'FAILED'
    assert final['results'] == ex['results']
    assert 'navigate' not in final['results']
    assert save(fresh_client, final, 'navigate', 'PASSED').status_code == 409


@pytest.mark.parametrize('status', ['FAILED', 'BLOCKED', 'SKIPPED'])
@pytest.mark.parametrize('actual', ['', '   '])
def test_explanation_is_required_without_partial_writes(world, execution, status, actual):
    client = world.clients['owner']
    assert save(client, execution, 'open-check', status, actual).status_code == 400
    unchanged = client.get(f'/api/v1/executions/{execution["id"]}/').data
    assert unchanged['revision'] == execution['revision']
    assert unchanged['results'] == {}


@pytest.mark.parametrize('status', ['PASSED', 'FAILED', 'BLOCKED', 'SKIPPED'])
def test_fully_executed_run_can_finish_without_rewriting_verdict(world, run, execution, status):
    client = world.clients['owner']
    ex = execution
    for step in ex['snapshot']['steps']:
        response = save(client, ex, step['id'], status, 'Explicit observation')
        assert response.status_code == 200
        ex = response.data
    assert finish(client, run).status_code == 200
    final = client.get(f'/api/v1/executions/{ex["id"]}/').data
    assert final['status'] == status
    assert final['results'] == ex['results']
    assert finish(client, run).status_code == 409


def test_stale_revision_cannot_overwrite_another_tester(world, execution):
    client = world.clients['owner']
    accepted = save(client, execution, 'open', 'PASSED', 'First editor').data
    assert save(client, execution, 'open', 'FAILED', 'Stale editor').status_code == 409
    current = client.get(f'/api/v1/executions/{execution["id"]}/').data
    assert current['results'] == accepted['results']
    assert current['revision'] == accepted['revision']


def test_paused_run_blocks_edits_then_resumes_same_attempt(world, run, execution):
    client = world.clients['owner']
    ex = save(client, execution, 'open', 'PASSED').data
    url = f'/api/v1/runs/{run["id"]}/transition/'
    assert client.post(url, {'state': 'paused'}, format='json').status_code == 200
    assert save(client, ex, 'open-check', 'PASSED').status_code == 409
    assert client.post(url, {'state': 'running'}, format='json').status_code == 200
    response = save(client, ex, 'open-check', 'PASSED')
    assert response.status_code == 200
    assert response.data['attempt'] == 1
    assert response.data['results']['open']['status'] == 'PASSED'


def test_retry_keeps_failure_and_completion_uses_latest_attempt(world, run, execution):
    client = world.clients['owner']
    first = save(client, execution, 'open', 'FAILED', 'Original failure').data
    response = client.post(f'/api/v1/executions/{first["id"]}/retry/', {}, format='json')
    assert response.status_code == 201
    retry = response.data
    assert retry['id'] != first['id'] and retry['attempt'] == 2 and retry['results'] == {}
    for step in retry['snapshot']['steps']:
        retry = save(client, retry, step['id'], 'PASSED').data
    assert finish(client, run).status_code == 200
    assert client.get(f'/api/v1/executions/{first["id"]}/').data['results'] == first['results']


def test_equal_run_names_never_mix_results(world, run, execution, scenario):
    client = world.clients['owner']
    first = save(client, execution, 'open', 'FAILED', 'Only in first run').data
    second = client.post('/api/v1/runs/', {'project': str(world.project.id), 'name': run['name'],
        'selection': {'case_ids': [scenario['case']]}}, format='json')
    assert second.status_code == 201
    assert second.data['id'] != run['id']
    second_ex = client.get('/api/v1/executions/', {'run': second.data['id']}).data['results'][0]
    assert second_ex['results'] == {} and second_ex['status'] == 'NOT_RUN'
    assert client.get(f'/api/v1/executions/{first["id"]}/').data['results'] == first['results']


@pytest.mark.parametrize('role,read_status,write_status', [('viewer', 200, 403), ('outsider', 404, 404)])
def test_project_permissions_apply_to_results_and_completion(world, run, execution, role, read_status, write_status):
    client = world.clients[role]
    assert client.get(f'/api/v1/executions/{execution["id"]}/').status_code == read_status
    assert client.get(f'/api/v1/runs/{run["id"]}/completion/').status_code == read_status
    assert save(client, execution, 'open', 'PASSED').status_code == write_status
    assert finish(client, run, reason='Unauthorized').status_code == write_status


def test_new_case_version_does_not_change_started_run(world, run, execution, scenario):
    client = world.clients['owner']
    clone = client.post(f'/api/v1/versions/{scenario["id"]}/transition/', {'action': 'clone'}, format='json').data
    payload = copy.deepcopy(clone['payload'])
    payload['steps'][1]['action'] = 'A new expected result'
    response = client.patch(f'/api/v1/versions/{clone["id"]}/', {'revision': clone['revision'], 'payload': payload}, format='json')
    assert response.status_code == 200
    current = client.get(f'/api/v1/executions/{execution["id"]}/').data
    assert current['snapshot'] == execution['snapshot']
    assert str(current['version']) == scenario['id']


def test_session_login_csrf_logout_and_result_persistence(world, execution):
    client = APIClient(enforce_csrf_checks=True)
    credentials = {'username': world.users['owner'].username, 'password': 'Synthetic-Test-Password-274!'}
    assert client.post('/api/v1/session/', credentials, format='json').status_code == 403
    csrf = client.get('/api/v1/session/').data['csrf']
    login = client.post('/api/v1/session/', credentials, format='json', HTTP_X_CSRFTOKEN=csrf)
    assert login.status_code == 200
    csrf = login.data['csrf']
    data = {'revision': 1, 'step_id': 'open', 'status': 'PASSED', 'actual': 'Session saved'}
    url = f'/api/v1/executions/{execution["id"]}/step/'
    assert client.patch(url, data, format='json').status_code == 403
    assert client.patch(url, data, format='json', HTTP_X_CSRFTOKEN=csrf).status_code == 200
    assert client.delete('/api/v1/session/', HTTP_X_CSRFTOKEN=csrf).status_code == 204
    assert client.get(f'/api/v1/executions/{execution["id"]}/').status_code in (401, 403)
    fresh = world.clients['owner'].get(f'/api/v1/executions/{execution["id"]}/').data
    assert fresh['results']['open']['actual'] == 'Session saved'
