"""Repository identity, access and optimistic edits without external credentials."""
from urllib.error import HTTPError
from unittest.mock import patch
import pytest
from tms.models import AutomationSource, Credential

URL = 'https://gitlab.example/group/tests'
DATA = {'repository_url': URL, 'branch': 'feature/atlas', 'directory': 'Atlas', 'revision': 0}

def endpoint(world):
    return f'/api/v1/projects/{world.project.id}/automation-source/'

def save(world, **changes):
    return world.clients['owner'].put(endpoint(world), {**DATA, **changes}, format='json')

def credential(world, owner='owner'):
    return Credential.objects.create(owner=world.users[owner], name='Synthetic', base_url='https://gitlab.example', ciphertext='not-a-real-token')

def responses():
    return [{'id': 90002, 'web_url': URL}, {'name': 'feature/atlas', 'commit': {'id': 'a'*40}}, {'file_path': 'Atlas/__main__.py'}]

def check(world, cred, revision=1):
    return world.clients['owner'].post(endpoint(world)+'check/', {'credential': str(cred.id), 'revision': revision}, format='json')

def test_save_reload_isolate_and_export(world):
    assert save(world, repository_url=URL+'.git/').status_code == 200
    for role in ('owner', 'editor', 'viewer'):
        r = world.clients[role].get(endpoint(world))
        assert r.data['source']['repository_url'] == URL
        assert r.data['source']['branch'] == 'feature/atlas'
        assert r.data['can_edit'] == (role == 'owner')
    assert world.clients['outsider'].get(endpoint(world)).status_code == 404
    for role in ('editor', 'viewer'):
        assert world.clients[role].put(endpoint(world), DATA, format='json').status_code == 403
    export = world.clients['viewer'].get('/api/v1/bindings/export/', {'project': str(world.project.id)})
    assert export.data['source']['branch'] == 'feature/atlas'
    assert export.data['bindings'] == []
    assert 'atlas-bindings.json' in export['Content-Disposition']

@pytest.mark.parametrize('changes', [
    {'repository_url': 'https://user:token@gitlab.example/g/r'},
    {'repository_url': URL+'?private_token=secret'}, {'repository_url': URL+'/-/tree/dev'},
    {'repository_url': 'javascript:alert(1)'}, {'repository_url': 'http://gitlab.example/g/r'},
    {'branch': ''}, {'branch': '../dev'}, {'branch': 'dev; bad'}, {'branch': 'refs/foo.lock'},
    {'directory': '../../etc'}, {'directory': '/Atlas'},
])
def test_invalid_identity_not_persisted(world, changes):
    assert save(world, **changes).status_code == 400
    assert not AutomationSource.objects.exists()

def test_conflict_does_not_overwrite(world):
    assert save(world).status_code == 200
    assert save(world, branch='main').status_code == 409
    assert AutomationSource.objects.get().branch == 'feature/atlas'

def test_verify_pin_entrypoint_and_reset_on_change(world, settings):
    settings.TMS_ALLOWED_GITLAB_HOSTS = ['gitlab.example']
    save(world); c = credential(world)
    with patch('tms.automation.GitLab') as client:
        client.return_value.json.side_effect = responses()
        r = check(world, c)
        assert r.status_code == 200
        assert r.data['source']['verification']['commit'] == 'a'*40
        calls = [c.args[0] for c in client.return_value.json.call_args_list]
        assert calls[1].endswith('branches/feature%2Fatlas')
        assert calls[2].endswith('Atlas%2F__main__.py?ref='+'a'*40)
    assert save(world, branch='dev', revision=1).data['source']['verification'] == {}

def test_foreign_credentials_and_host_disallowed(world, settings):
    settings.TMS_ALLOWED_GITLAB_HOSTS = []
    save(world)
    assert check(world, credential(world, 'outsider')).status_code == 404
    with patch('tms.automation.GitLab') as client:
        assert check(world, credential(world)).status_code == 400
        client.assert_not_called()

@pytest.mark.parametrize('code', [401, 403, 404, 500])
def test_failed_remote_check_clears_previous_success_without_leaking_response(world, settings, code):
    settings.TMS_ALLOWED_GITLAB_HOSTS = ['gitlab.example']
    save(world); c=credential(world)
    AutomationSource.objects.update(verification={'state':'verified', 'commit':'a'*40})
    with patch('tms.automation.GitLab') as client:
        client.return_value.json.side_effect = HTTPError(URL,code,'secret-token',None,None)
        r=check(world,c)
    assert r.data['source']['verification']['state']=='error'
    assert 'secret-token' not in str(r.data)
    assert 'commit' not in r.data['source']['verification']

def test_slow_verification_cannot_confirm_a_different_branch(world, settings):
    settings.TMS_ALLOWED_GITLAB_HOSTS = ['gitlab.example']
    save(world); c=credential(world)
    values=iter(responses())
    def remote(path):
        result=next(values)
        if '/files/' in path:
            assert save(world, branch='dev', revision=1).status_code==200
        return result
    with patch('tms.automation.GitLab') as client:
        client.return_value.json.side_effect=remote
        assert check(world,c).status_code==409
    assert AutomationSource.objects.get().verification=={}
