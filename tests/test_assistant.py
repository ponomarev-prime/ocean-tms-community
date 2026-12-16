"""No inference traffic. All keys, projects and provider responses are synthetic."""
from unittest.mock import MagicMock
import json
import secrets

import pytest

from tms import assistant
from tms.models import Audit, Membership, Project


@pytest.fixture
def lab(world, monkeypatch):
    spec = {'url': 'https://example.invalid/v1/chat/completions',
            'model': 'sample/writer', 'effort': 'low', 'key_env': 'TMS_AI_KEY_SAMPLE'}
    world.secret = secrets.token_urlsafe(32)
    monkeypatch.setenv('TMS_AI_KEY_SAMPLE', world.secret)
    world.table = {str(world.project.pk): {'author': spec, 'reviewer': dict(spec, model='sample/review', effort='high')}}
    monkeypatch.setenv('TMS_AI_ROLES', json.dumps(world.table))
    world.url = f'/api/v1/projects/{world.project.pk}/assistant/'
    world.client = world.clients['owner']
    world.post = lambda **data: world.client.post(world.url, data, format='json')
    world.transport = MagicMock()
    monkeypatch.setattr(assistant, 'build_opener', lambda handler: world.transport)
    response = world.transport.open.return_value.__enter__.return_value
    response.read.return_value = json.dumps({'choices': [
        {'message': {'content': 'Draft only'}, 'finish_reason': 'stop'}
    ]}).encode()
    return world


def test_preview_only_and_independent_approval(lab):
    assert set(lab.client.get(lab.url).json()) == {'author', 'reviewer'}
    for role, question, effort in [('author', 'A synthetic requirement', 'low'), ('reviewer', 'Edited draft', 'high')]:
        body = dict(role=role, text=question)
        draft = lab.post(**body).json()
        assert lab.secret not in str(draft)
        before = lab.transport.open.call_count
        assert before == (0 if role == 'author' else 1)
        assert lab.post(**body, ticket=draft['ticket']).json() == {'answer': 'Draft only'}
        sent = lab.transport.open.call_args.args[0]
        assert sent.data == draft['payload'].encode()
        assert json.loads(sent.data)['reasoning_effort'] == effort
        assert json.loads(sent.data)['messages'][1]['content'] == question
        assert sent.get_header('Authorization') == 'Bearer ' + lab.secret
        assert lab.post(**body, ticket=draft['ticket']).status_code == 400
        assert lab.transport.open.call_count == before + 1
    events = list(Audit.objects.filter(action='assistant.confirm').values())
    assert len(events) == 2 and 'Edited draft' not in str(events) and lab.secret not in str(events)


def test_confirmation_is_scoped(lab, monkeypatch):
    for name in ['viewer', 'outsider']:
        assert lab.clients[name].get(lab.url).status_code == 403
    body = dict(role='author', text='A requirement')
    body['ticket'] = lab.post(**body).json()['ticket']
    for edits in [dict(text='Modified'), dict(role='reviewer'), dict(url='https://example.invalid')]:
        assert lab.post(**dict(body, **edits)).status_code == 400
    assert lab.clients['editor'].post(lab.url, body, format='json').status_code == 400
    other = Project.objects.create(name='Other', key='OTHER')
    Membership.objects.create(project=other, user=lab.users['owner'], role='owner')
    lab.table[str(other.pk)] = lab.table[str(lab.project.pk)]
    monkeypatch.setenv('TMS_AI_ROLES', json.dumps(lab.table))
    assert lab.client.post(f'/api/v1/projects/{other.pk}/assistant/', body, format='json').status_code == 400
    lab.table[str(lab.project.pk)]['author']['model'] = 'updated'
    monkeypatch.setenv('TMS_AI_ROLES', json.dumps(lab.table))
    assert lab.post(**body).status_code == 400
    Membership.objects.filter(user=lab.users['owner']).update(role='viewer')
    assert lab.post(**body).status_code == 403
    lab.transport.open.assert_not_called()


def test_disabled_and_failure_handling(lab, monkeypatch):
    assert lab.post(role='author', text='private@example.invalid').status_code == 400
    body = dict(role='reviewer', text='Example')
    body['ticket'] = lab.post(**body).json()['ticket']
    lab.transport.open.side_effect = TimeoutError(lab.secret)
    result = lab.post(**body)
    assert result.status_code == 502 and lab.secret not in str(result.content)
    assert lab.post(**body).status_code == 400
    assert lab.transport.open.call_count == 1
    monkeypatch.delenv('TMS_AI_KEY_SAMPLE')
    assert lab.client.get(lab.url).json() == {}
    monkeypatch.delenv('TMS_AI_ROLES')
    assert lab.client.get(lab.url).json() == {}
    assert lab.post(**body).status_code == 400


def test_chat_project_instruction_is_in_preview(lab, monkeypatch):
    roles = lab.table[str(lab.project.pk)]
    roles['chat'] = dict(roles['author'], instructions='Ask about boundary values.', effort='default')
    monkeypatch.setenv('TMS_AI_ROLES', json.dumps(lab.table))
    body = dict(role='chat', text='How to check pagination?')
    preview = lab.post(**body).json()
    payload = json.loads(preview['payload'])
    assert 'reasoning_effort' not in payload
    assert payload['messages'][0]['content'].endswith(roles['chat']['instructions'])
    assert payload['messages'][1] == {'role': 'user', 'content': body['text']}
    lab.transport.open.assert_not_called()
    roles['chat']['instructions'] = 'Different instruction'
    monkeypatch.setenv('TMS_AI_ROLES', json.dumps(lab.table))
    assert lab.post(**body, ticket=preview['ticket']).status_code == 400
    lab.transport.open.assert_not_called()


def test_expired_preview(lab, monkeypatch):
    body = dict(role='author', text='Test request')
    ticket = lab.post(**body).json()['ticket']
    monkeypatch.setattr(assistant, 'TTL', -1)
    assert lab.post(**body, ticket=ticket).status_code == 400
    lab.transport.open.assert_not_called()


@pytest.mark.parametrize('choice', [
    None, {'message': []}, {'message': {'content': 'Partial'}, 'finish_reason': 'length'},
    {'message': {'content': 'No tool', 'tool_calls': [{}]}, 'finish_reason': 'stop'},
])
def test_bad_provider_response(lab, choice):
    body = dict(role='reviewer', text='Test case')
    ticket = lab.post(**body).json()['ticket']
    response = lab.transport.open.return_value.__enter__.return_value
    response.read.return_value = json.dumps({'choices': [choice]}).encode()
    assert lab.post(**body, ticket=ticket).status_code == 502
    assert lab.transport.open.call_count == 1
