import copy
import pytest
from tms.models import CaseVersion, CaseComment, Project, Execution, Audit


def endpoint(world):
    return f'/api/v1/projects/{world.project.id}/case-template/'


def configure(world, changes=None):
    client=world.clients['owner'];url=endpoint(world)
    current=client.get(url).data['template']
    modules=[{k:m[k] for k in ('id','enabled','required')} for m in current['modules']]
    for m in modules:m.update((changes or {}).get(m['id'],{}))
    response=client.put(url,{'revision':current['revision'],'modules':modules},format='json')
    assert response.status_code==200,response.data
    return response.data['template']


def draft(world, **extra):
    response=world.clients['owner'].post('/api/v1/versions/',{'project':str(world.project.id),'title':'Synthetic modular test','payload':{'steps':[{'id':'s','kind':'action','action':'Check module'}]},**extra},format='json')
    assert response.status_code==201,response.data
    return response.data


def test_registry_permissions_isolation_and_revision(world):
    url=endpoint(world);c=world.clients
    initial=c['owner'].get(url).data
    assert len(initial['template']['modules'])==10
    assert initial['can_edit'] is True
    body={'revision':0,'modules':[{k:m[k] for k in ('id','enabled','required')} for m in initial['template']['modules']]}
    assert c['outsider'].get(url).status_code==404
    assert c['viewer'].get(url).data['can_edit'] is False
    for role in ('viewer','editor'):assert c[role].put(url,body,format='json').status_code==403
    body['modules'].reverse()
    assert c['owner'].put(url,body,format='json').status_code==200
    assert c['owner'].get(url).data['template']['modules'][0]['id']=='comments'
    assert c['owner'].put(url,body,format='json').status_code==409
    other=Project.objects.create(name='Other synthetic',key='OTHR')
    from tms.case_templates import snapshot
    assert snapshot(other)['revision']==0
    assert Audit.objects.filter(action='template.update',project=world.project).count()==1


@pytest.mark.parametrize('bad', ['unknown','duplicate','disabled_steps','optional_steps','required_disabled','required_comments','injected_kind','string_bool'])
def test_reject_invalid_module_configuration(world,bad):
    url=endpoint(world);c=world.clients['owner']
    modules=[{k:m[k] for k in ('id','enabled','required')} for m in c.get(url).data['template']['modules']]
    by={m['id']:m for m in modules}
    if bad=='unknown':modules[0]['id']='python.module'
    if bad=='duplicate':modules[-1]['id']=modules[0]['id']
    if bad=='disabled_steps':by['steps']['enabled']=False
    if bad=='optional_steps':by['steps']['required']=False
    if bad=='required_disabled':by['origin'].update(enabled=False,required=True)
    if bad=='required_comments':by['comments']['required']=True
    if bad=='injected_kind':modules[0]['kind']='html'
    if bad=='string_bool':modules[0]['enabled']='false'
    assert c.put(url,{'revision':0,'modules':modules},format='json').status_code==400


def test_required_blocks_allow_draft_but_block_review(world):
    configure(world,{'origin':{'required':True},'description':{'required':True},'sources':{'required':True}})
    v=draft(world);c=world.clients['owner'];url=f'/api/v1/versions/{v["id"]}/'
    assert c.post(url+'transition/',{'action':'submit'},format='json').status_code==400
    v['payload'].update(origin='Found during an incident',description='User can navigate to a related object',links=[{'url':'https://example.test/BUG-1','title':'Synthetic bug'}])
    saved=c.patch(url,{'revision':v['revision'],'payload':v['payload']},format='json')
    assert saved.status_code==200
    assert c.post(url+'transition/',{'action':'submit'},format='json').status_code==200
    assert c.post(url+'transition/',{'action':'approve'},format='json').status_code==403
    assert world.clients['editor'].post(url+'transition/',{'action':'approve'},format='json').status_code==200


def test_templates_pin_versions_and_run_snapshots(world,scenario,execution):
    original=CaseVersion.objects.get(pk=scenario['id']);snapshot=copy.deepcopy(original.template_snapshot)
    run_snapshot=copy.deepcopy(Execution.objects.get(pk=execution['id']).snapshot)
    configure(world,{'origin':{'required':True},'data':{'enabled':False}})
    original.refresh_from_db();assert original.template_snapshot==snapshot
    assert Execution.objects.get(pk=execution['id']).snapshot==run_snapshot
    url=f'/api/v1/versions/{original.id}/'
    assert world.clients['owner'].patch(url,{'revision':original.revision,'adopt_template':True,'template_revision':1},format='json').status_code==409
    clone=world.clients['owner'].post(url+'transition/',{'action':'clone'},format='json')
    assert clone.status_code==200
    assert clone.data['template_snapshot']['revision']==1
    assert clone.data['payload']==scenario['payload']


def test_explicit_adoption_keeps_hidden_data_and_ids(world):
    v=draft(world);c=world.clients['owner'];url=f'/api/v1/versions/{v["id"]}/'
    payload={**v['payload'],'origin':'Keep this historical note','links':[{'url':'https://example.test/spec'}]}
    configure(world,{'origin':{'enabled':False},'sources':{'enabled':False}})
    stale=c.patch(url,{'revision':1,'adopt_template':True,'template_revision':0,'payload':payload},format='json')
    assert stale.status_code==409
    assert CaseVersion.objects.get(pk=v['id']).payload==v['payload']
    r=c.patch(url,{'revision':1,'adopt_template':True,'template_revision':1,'payload':payload},format='json')
    assert r.status_code==200
    assert r.data['payload']==payload
    assert r.data['template_snapshot']['revision']==1
    assert c.patch(url,{'revision':1,'payload':payload},format='json').status_code==409


def test_stale_new_form_and_spoofed_snapshot(world):
    configure(world,{'origin':{'required':True}})
    c=world.clients['owner']
    assert c.post('/api/v1/versions/',{'project':str(world.project.id),'title':'Stale','template_revision':0},format='json').status_code==409
    v=draft(world,template_snapshot={'revision':999,'modules':[]})
    assert v['template_snapshot']['revision']==1
    assert c.post(f'/api/v1/versions/{v["id"]}/transition/',{'action':'submit'},format='json').status_code==400


def test_comments_on_approved_version_do_not_edit_scenario(world,scenario,execution):
    before=CaseVersion.objects.get(pk=scenario['id']);payload=copy.deepcopy(before.payload);revision=before.revision
    url=f'/api/v1/versions/{before.id}/comments/'
    c=world.clients
    assert c['outsider'].get(url).status_code==404
    assert c['viewer'].post(url,{'text':'No write'},format='json').status_code==403
    assert c['editor'].post(url,{'text':'  Discussion of synthetic scenario  '},format='json').status_code==200
    rows=c['viewer'].get(url).data['results'];assert rows[0]['author']=='pytest-editor'
    assert rows[0]['text']=='Discussion of synthetic scenario'
    before.refresh_from_db();assert before.payload==payload and before.revision==revision and before.state=='approved'
    assert c['editor'].post(url,{'text':' '},format='json').status_code==400
    assert c['editor'].post(url,{'text':'x'*10001},format='json').status_code==400
    assert c['editor'].get(url+'?offset=bad').status_code==400
    assert CaseComment.objects.filter(version=before).count()==1


def test_comments_disabled_and_pagination(world):
    configure(world,{'comments':{'enabled':False}})
    v=draft(world);url=f'/api/v1/versions/{v["id"]}/comments/'
    assert world.clients['owner'].post(url,{'text':'No discussion'},format='json').status_code==400
    CaseComment.objects.bulk_create([CaseComment(version_id=v['id'],author=world.users['owner'],text=str(i)) for i in range(51)])
    first=world.clients['viewer'].get(url).data
    assert len(first['results'])==50 and first['next_offset']==50
    last=world.clients['viewer'].get(url+'?offset=50').data
    assert len(last['results'])==1 and last['next_offset'] is None


def test_text_fields_validated_even_if_hidden(world):
    configure(world,{'origin':{'enabled':False}})
    for value in ([],{},False,'x'*100001):
        response=world.clients['owner'].post('/api/v1/versions/',{'project':str(world.project.id),'title':'Bad','payload':{'origin':value}},format='json')
        assert response.status_code==400


def test_new_registered_text_module_is_available_without_rewriting_cases(world,monkeypatch):
    import tms.case_templates as registry
    configure(world)
    version=draft(world)
    extension={'id':'diagnostics','title':'Synthetic diagnostics','kind':'text','fields':[registry.field('diagnostics','Diagnostics','Synthetic plugin field')],'help':'Test-only registered extension'}
    monkeypatch.setattr(registry,'MODULES',[*registry.MODULES,extension])
    monkeypatch.setattr(registry,'REGISTRY',{**registry.REGISTRY,'diagnostics':extension})
    template=registry.snapshot(world.project)
    assert template['modules'][-1]['id']=='diagnostics'
    assert template['modules'][-1]['enabled'] is False
    configure(world,{'diagnostics':{'enabled':True,'required':True}})
    fresh=draft(world)
    assert fresh['template_snapshot']['modules'][-1]['enabled'] is True
    assert world.clients['owner'].post(f'/api/v1/versions/{fresh["id"]}/transition/',{'action':'submit'},format='json').status_code==400
    assert all(m['id']!='diagnostics' for m in CaseVersion.objects.get(pk=version['id']).template_snapshot['modules'])

    CaseVersion.objects.filter(pk=version['id']).update(template_snapshot={})
    legacy=world.clients['owner'].get(f'/api/v1/versions/{version["id"]}/').data
    assert all(m['id']!='diagnostics' for m in legacy['template_snapshot']['modules'])
