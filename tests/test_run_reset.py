import copy

import pytest
from django.core.files.uploadedfile import SimpleUploadedFile
from tms.models import Audit, Execution, Notification, Run


def preview(world, run, role='owner'):
    response = world.clients[role].get(f'/api/v1/runs/{run["id"]}/reset/')
    assert response.status_code == 200, response.data
    return response.data


def reset(world, run, token, role='owner'):
    return world.clients[role].post(f'/api/v1/runs/{run["id"]}/reset/',
                                      {'token': token, 'confirm': True}, format='json')


@pytest.mark.parametrize('state', ['running', 'paused', 'completed'])
def test_reset_all_attempts_preserves_scenario_files_and_audit(world, run, execution, state):
    client = world.clients['owner']
    path = f'/api/v1/executions/{execution["id"]}/step/'
    response = client.patch(path, {'revision': 1, 'step_id': 'open', 'status': 'FAILED',
                                   'actual': 'Independent observed failure'}, format='json')
    assert response.status_code == 200
    original = copy.deepcopy(response.data)
    file = client.post('/api/v1/attachments/', {
        'project': str(world.project.id), 'execution': execution['id'], 'step_id': 'open',
        'file': SimpleUploadedFile('evidence.txt', b'Synthetic evidence'),
    }, format='multipart')
    assert file.status_code == 201
    # More attempts than a normal API page, including previous retries, must reset.
    Execution.objects.bulk_create([
        Execution(run_id=run['id'], case_id=execution['case'], version_id=execution['version'],
                  snapshot=execution['snapshot'], assignee=world.users['owner'], attempt=n,
                  status='BLOCKED', results={'open': {'status': 'BLOCKED', 'actual': 'Blocked'}})
        for n in range(2, 103)
    ])
    if state != 'running':
        assert client.post(f'/api/v1/runs/{run["id"]}/transition/',
                           {'state': state, 'reason': 'Synthetic stop'}, format='json').status_code == 200
    summary = preview(world, run)
    assert summary['attempts'] == 102 and summary['marked_steps'] == 102
    response = reset(world, run, summary['token'])
    assert response.status_code == 200, response.data
    assert response.data['state'] == 'running' and response.data['completed_at'] is None
    assert response.data['reason'] == '' and response.data['metadata']['reset_generation'] == 1
    ex = client.get(f'/api/v1/executions/{execution["id"]}/').data
    assert ex['results'] == {} and ex['status'] == 'NOT_RUN' and ex['reset_generation'] == 1
    for key in ('snapshot', 'version', 'case', 'attempt', 'assignee'):
        assert ex[key] == original[key]
    assert not Execution.objects.filter(run_id=run['id']).exclude(status='NOT_RUN', results={}).exists()
    archived = Audit.objects.get(target=execution['id'], action='execution.reset')
    assert archived.detail['results'] == original['results']
    assert file.data['id'] in archived.detail['attachments']
    assert client.get(f'/api/v1/attachments/{file.data["id"]}/download/').status_code == 200
    # Old tabs cannot restore pre-reset observations, and repeated reset delivery is rejected.
    assert client.patch(path, {'revision': original['revision'], 'step_id': 'open', 'status': 'PASSED'}, format='json').status_code == 409
    assert reset(world, run, summary['token']).status_code == 409
    assert Audit.objects.filter(action='run.reset', target=run['id']).count() == 1
    assert client.patch(path, {'revision': ex['revision'], 'step_id': 'open', 'status': 'FAILED', 'actual': 'New observation'}, format='json').status_code == 200
    assert Notification.objects.filter(project=world.project, text__startswith='Падение:').count() == 6


def test_preview_conflicts_with_changed_result_or_new_attempt(world, run, execution):
    token = preview(world, run)['token']
    assert world.clients['owner'].patch(f'/api/v1/executions/{execution["id"]}/step/',
        {'revision': 1, 'step_id': 'open', 'status': 'PASSED'}, format='json').status_code == 200
    assert reset(world, run, token).status_code == 409
    token = preview(world, run)['token']
    assert world.clients['owner'].post(f'/api/v1/executions/{execution["id"]}/retry/', {}, format='json').status_code == 201
    assert reset(world, run, token).status_code == 409
    assert Execution.objects.get(pk=execution['id']).results['open']['status'] == 'PASSED'


@pytest.mark.parametrize('role,code', [('viewer', 403), ('editor', 403), ('outsider', 404)])
def test_reset_permissions(world, run, execution, role, code):
    assert reset(world, run, preview(world, run)['token'], role).status_code == code
    assert not Audit.objects.filter(action='run.reset').exists()


def test_author_can_reset_but_auto_and_unconfirmed_cannot(world, run, execution):
    Run.objects.filter(pk=run['id']).update(author=world.users['editor'])
    token = preview(world, run, 'editor')['token']
    response = world.clients['editor'].post(f'/api/v1/runs/{run["id"]}/reset/', {'token': token}, format='json')
    assert response.status_code == 400
    assert reset(world, run, token, 'editor').status_code == 200
    Run.objects.filter(pk=run['id']).update(kind='auto')
    assert reset(world, run, token).status_code == 409
