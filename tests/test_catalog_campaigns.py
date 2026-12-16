"""Behavioral regression for source drift, pinned suites and version evidence."""
import pytest
from unittest.mock import patch
from tms.models import AutomationSource, AutomationTest, Component, CaseVersion, Run, WebhookEvent, Connection, Credential
from tms.source_catalog import discover_python


@pytest.fixture
def source(world):
    response=world.clients['owner'].post('/api/v1/sources/',{
        'project':str(world.project.id),'name':'Store Python Tests',
        'repository_url':'https://gitlab.example/group/tests','branch':'dev','directory':'Atlas',
        'component_map':{'schema':1,'commit':'a'*40,'evidence':'https://gitlab.example/group/tests/-/blob/'+('a'*40)+'/components.json',
                         'nodes':[{'path':'Atlas/components/ui','name':'UI'}]}},format='json')
    assert response.status_code==201,response.data
    return response.data


def catalog(source,tests=None,**extra):
    return {'schema':1,'branch':'dev','commit':'a'*40,'profile':'nightly','complete':True,'tests':tests if tests is not None else [
        {'automation_id':'stable-1','path':'Atlas/components/ui/test_snapshots.py','title':'Snapshots','description':'Check pages'}],**extra}


def preview(world,source,data):
    r=world.clients['owner'].post(f'/api/v1/sources/{source["id"]}/preview/',{'revision':source['revision'],'catalog':data},format='json')
    assert r.status_code==201,r.data
    return r.data


def apply(world,snapshot,**data):
    return world.clients['owner'].post(f'/api/v1/catalog-snapshots/{snapshot["id"]}/apply/',data,format='json')


def test_source_parse_never_executes():
    code='raise RuntimeError("must never execute")\nimport pytest\n@pytest.mark.tms("snapshot.pages")\ndef test_pages():\n    """Observe pages."""\n    assert True\n'
    result=discover_python('Atlas/test_pages.py',code)
    assert result[0]['automation_id']=='snapshot.pages'
    assert result[0]['description']=='Observe pages.'
    assert not result[0]['provisional']


def test_catalog_preview_apply_idempotence_and_manual_neighbors(world,source):
    snap=preview(world,source,catalog(source))
    assert not AutomationTest.objects.exists()
    assert apply(world,snap).status_code==200
    test=AutomationTest.objects.get();assert test.case.versions.get().state=='catalog'
    folder=Component.objects.get(source_id=source['id'],source_path='Atlas/components/ui')
    local=Component.objects.create(project=world.project,parent=folder,name='Manual scenarios')
    r=world.clients['owner'].patch(f'/api/v1/components/{folder.id}/',{'name':'My UI'},format='json')
    assert r.status_code==200
    second=preview(world,source,catalog(source,commit='b'*40))
    assert second['changes'][0]['kind']=='unchanged'
    assert apply(world,second).status_code==200
    assert apply(world,second).status_code==200
    assert AutomationTest.objects.count()==1
    assert CaseVersion.objects.count()==1
    folder.refresh_from_db();assert folder.name=='My UI' and folder.local_override
    local.refresh_from_db();assert local.parent_id==folder.id
    suite=world.clients['owner'].get('/api/v1/suites/',{'project':str(world.project.id)}).data['results'][0]
    assert suite['name']=='Автотесты · Store Python Tests'
    assert world.clients['owner'].patch(f'/api/v1/suites/{suite["id"]}/',{'name':'Bad'},format='json').status_code==400


def test_catalog_deletion_requires_complete_matching_scope(world,source):
    assert apply(world,preview(world,source,catalog(source))).status_code==200
    for extra in [{'complete':False},{'profile':'smoke'},{'profile':'static'}]:
        snap=preview(world,source,catalog(source,[],**extra))
        assert snap['changes']==[]
        assert apply(world,snap).status_code==200
        assert not AutomationTest.objects.get().missing
    snap=preview(world,source,catalog(source,[]))
    assert snap['changes'][0]['kind']=='missing'
    assert apply(world,snap).status_code==200
    assert AutomationTest.objects.get().missing
    assert CaseVersion.objects.count()==1


def test_catalog_stale_preview_and_branch_change(world,source):
    first=preview(world,source,catalog(source))
    rival=preview(world,source,catalog(source))
    assert apply(world,first).status_code==200
    assert apply(world,rival).status_code==409
    fresh=preview(world,source,catalog(source))
    r=world.clients['owner'].patch(f'/api/v1/sources/{source["id"]}/',{'revision':1,'branch':'other'},format='json')
    assert r.status_code==200
    assert apply(world,fresh).status_code==409


@pytest.mark.parametrize('role,status',[('viewer',403),('outsider',404)])
def test_catalog_access(world,source,role,status):
    r=world.clients[role].post(f'/api/v1/sources/{source["id"]}/preview/',{'revision':1,'catalog':catalog(source)},format='json')
    assert r.status_code==status


def test_separate_sources_same_test_id(world,source):
    other=AutomationSource.objects.create(project=world.project,name='Other multi word source',repository_url=source['repository_url'],branch='dev',directory='Atlas',updated_by=world.users['owner'])
    for s in [source,{'id':str(other.id),'revision':1}]:
        assert apply(world,preview(world,s,catalog(s))).status_code==200
    assert AutomationTest.objects.count()==2


@pytest.mark.parametrize('change',[{'schema':2},{'commit':'dev'},{'commit':'a'*41},{'branch':'other'},{'tests':[{'automation_id':'x','path':'../bad.py'}]}])
def test_catalog_rejects_invalid_contract(world,source,change):
    r=world.clients['owner'].post(f'/api/v1/sources/{source["id"]}/preview/',{'revision':1,'catalog':catalog(source,**change)},format='json')
    assert r.status_code==400


def test_no_manual_run_from_unreviewed_catalog(world,source):
    apply(world,preview(world,source,catalog(source)))
    case=AutomationTest.objects.get().case
    r=world.clients['owner'].post('/api/v1/runs/',{'project':str(world.project.id),'selection':{'case_ids':[str(case.id)]}},format='json')
    assert r.status_code==400
    assert not Run.objects.exists()


def test_pinned_suite_does_not_take_new_case_version(world,scenario):
    client=world.clients['owner']
    suite=client.post('/api/v1/suites/',{'project':str(world.project.id),'name':'Smoke sprint','selection':{'case_ids':[scenario['case']]}},format='json').data
    frozen=client.post(f'/api/v1/suites/{suite["id"]}/freeze/',{},format='json')
    assert frozen.status_code==201
    old=CaseVersion.objects.get(pk=scenario['id'])
    CaseVersion.objects.create(case=old.case,number=2,title='New edition',state='approved',author=world.users['editor'],payload=old.payload)
    run=client.post('/api/v1/runs/',{'project':str(world.project.id),'suite':suite['id'],'suite_revision':frozen.data['id']},format='json')
    assert run.status_code==201,run.data
    assert str(Run.objects.get(pk=run.data['id']).executions.get().version_id)==scenario['id']


def test_environment_change_keeps_step_versions_and_retry(world,run,execution):
    client=world.clients['owner'];rid=run['id'];eid=execution['id']
    saved=client.patch(f'/api/v1/executions/{eid}/step/',{'revision':1,'step_id':'open','status':'PASSED','actual':'Observed'},format='json')
    assert saved.status_code==200,saved.data
    change={'revision':1,'environment':{'components':{'ui':{'ref':'new'}}},'mode':'continue','reason':'Fix deployed'}
    r=client.post(f'/api/v1/runs/{rid}/environment/',change,format='json')
    assert r.status_code==200,r.data
    ex=client.get(f'/api/v1/executions/{eid}/').data
    assert ex['results']['open']['environment_revision']==1
    assert client.patch(f'/api/v1/executions/{eid}/step/',{'revision':2,'step_id':'navigate','status':'PASSED'},format='json').status_code==409
    saved=client.patch(f'/api/v1/executions/{eid}/step/',{'revision':ex['revision'],'step_id':'navigate','status':'PASSED'},format='json')
    assert saved.status_code==200 and saved.data['mixed_versions']
    assert saved.data['results']['navigate']['environment_revision']==2
    change.update(revision=2,mode='retry')
    assert client.post(f'/api/v1/runs/{rid}/environment/',change,format='json').status_code==200
    runs=Run.objects.get(pk=rid)
    assert runs.executions.count()==2
    assert runs.executions.get(attempt=2).results=={}


def test_campaign_requires_actual_versions(world,scenario):
    client=world.clients['owner'];project=str(world.project.id)
    component=client.post('/api/v1/delivery-components/',{'project':project,'name':'Store UI'},format='json').data
    campaign=client.post('/api/v1/campaigns/',{'project':project,'name':'R01','baseline':{component['id']:{'ref':'freeze'}},'required_fields':['ref']},format='json')
    assert campaign.status_code==201,campaign.data
    data={'project':project,'campaign':campaign.data['id'],'selection':{'case_ids':[scenario['case']]}}
    missing=client.post('/api/v1/runs/',data,format='json')
    assert missing.status_code==400
    assert 'Store UI' in str(missing.data) and 'сборка / ref' in str(missing.data)
    data['environment']={'components':{component['id']:{'ref':'actual'}}}
    created=client.post('/api/v1/runs/',data,format='json')
    assert created.status_code==201
    assert created.data['metadata']['campaign']['component_names'][component['id']]=='Store UI'


def test_webhook_persists_once_when_broker_is_down(world):
    import hashlib
    from rest_framework.test import APIClient
    credential=Credential.objects.create(owner=world.users['owner'],name='Synthetic',base_url='https://gitlab.example',ciphertext='unused')
    conn=Connection.objects.create(project=world.project,credential=credential,remote_project=42,consent_by=world.users['owner'],webhook_hash=hashlib.sha256(b'synthetic').hexdigest())
    client=APIClient()
    with patch('tms.tasks.reconcile_connection.delay',side_effect=ConnectionError('offline')):
        for _ in range(2):
            r=client.post(f'/api/v1/hooks/gitlab/{conn.id}/',{'job_id':1},format='json',HTTP_X_GITLAB_TOKEN='synthetic',HTTP_X_GITLAB_EVENT_UUID='one-event')
            assert r.status_code==202
    assert WebhookEvent.objects.filter(connection=conn,processed_at=None).count()==1
    assert client.post(f'/api/v1/hooks/gitlab/{conn.id}/',{},format='json',HTTP_X_GITLAB_TOKEN='wrong').status_code==403


def test_qa_draft_is_scoped_historical_and_not_published(world,execution):
    from tms.models import Execution
    ex=Execution.objects.get(pk=execution['id'])
    ex.results={'open':{'status':'FAILED','actual':'Target is unavailable','environment':{'components':{'ui':{'ref':'RC08'}}}}};ex.save()
    r=world.clients['viewer'].get(f'/api/v1/executions/{ex.id}/qa-draft/?kind=defect')
    assert r.status_code==200 and r.data['published'] is False
    assert 'Target is unavailable' in r.data['text'] and 'RC08' in r.data['text'] and 'NOT_RUN' in r.data['text']
    assert world.clients['outsider'].get(f'/api/v1/executions/{ex.id}/qa-draft/').status_code==404


def test_catalog_result_uses_observed_commit_not_latest(world,source,tmp_path):
    import hashlib,json,zipfile
    from tms.models import ImportJob
    from tms.bundles import import_bundle
    first=apply(world,preview(world,source,catalog(source))).data
    original=CaseVersion.objects.get()
    unchanged=apply(world,preview(world,source,catalog(source,commit='b'*40))).data
    changed=catalog(source,commit='c'*40);changed['tests'][0]['title']='Updated after execution'
    apply(world,preview(world,source,changed))
    raw=json.dumps([{'id':'one','automation_id':'legacy[param]','catalog_id':'stable-1','status':'passed','steps':[],'parameters':{'p':1}}]).encode()
    manifest={'schema':1,'run':{'id':'test-run','tests_sha':'b'*40},'files':[{'path':'results.json','size':len(raw),'sha256':hashlib.sha256(raw).hexdigest()}]}
    path=tmp_path/'bundle.zip'
    with zipfile.ZipFile(path,'w') as archive:
        archive.writestr('tms-manifest.json',json.dumps(manifest));archive.writestr('results.json',raw)
    run=import_bundle(ImportJob.objects.create(project=world.project,author=world.users['owner']),path)
    result=run.executions.get()
    assert result.version_id==original.id and result.snapshot['title']=='Snapshots'
    assert result.status=='PASSED' and result.results=={} and result.snapshot['parameters']=={'p':1}


def test_latest_bulk_selection_excludes_archived_and_old_filtered_versions(world,scenario):
    old=CaseVersion.objects.get(pk=scenario['id'])
    CaseVersion.objects.create(case=old.case,number=2,title='Replacement',state='draft',author=world.users['owner'],payload=old.payload)
    response=world.clients['owner'].get('/api/v1/versions/selection/',{'project':str(world.project.id),'latest':'1','search':'Independent'})
    assert response.status_code==200
    assert not response.data['case_ids']
