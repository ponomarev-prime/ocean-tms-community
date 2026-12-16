import copy
import pytest
from tms.models import DeliveryComponent, Run, Execution, Project, TestPlan, Campaign

def setup_policy(world, fields=None):
    c=DeliveryComponent.objects.create(project=world.project,name='Store UI')
    world.project.run_policy={'components':[str(c.id)],'required_fields':fields or ['ref']}
    world.project.save()
    return str(c.id)


def test_suggestions_separate_ci_revision_from_actual_and_project_defaults(world, scenario):
    cid = setup_policy(world)
    sha = 'a' * 40
    run = Run.objects.create(project=world.project, author=world.users['owner'], kind='auto',
                             metadata={'components': {'store-ui': sha, 'store-test-shell': sha}})
    shell = str(DeliveryComponent.objects.create(project=world.project, name='Store Shell').pk)
    world.project.run_policy['components'].append(shell)
    world.project.save()
    url = f'/api/v1/projects/{world.project.id}/run-policy/'
    suggestion = world.clients['owner'].get(url).data['suggestions']
    assert set(suggestion) == {cid}
    assert suggestion[cid]['values'] == {'ref': sha, 'sha': sha}
    assert suggestion[cid]['run'] == str(run.pk)
    assert start(world, scenario).status_code == 400
    world.project.run_policy['defaults'] = {cid: {'ref': 'RC-project'}}
    world.project.save()
    response = world.clients['owner'].get(url).data
    assert response['suggestions'][cid] == {'values': {'ref': 'RC-project'}, 'source': 'project'}
    assert response['policy']['baseline'][cid] == {}

def start(world,scenario,**extra):
    return world.clients['owner'].post('/api/v1/runs/',{'project':str(world.project.id),
        'selection':{'case_ids':[str(scenario['case'])]},**extra},format='json')

@pytest.mark.parametrize('environment',[{},None,[],{'components':[]},{'components':{'wrong':{'ref':'RC1'}}}])
def test_required_passport_cannot_be_bypassed(world,scenario,environment):
    setup_policy(world)
    before=(Run.objects.count(),Execution.objects.count())
    response=start(world,scenario,environment=environment)
    assert response.status_code==400,response.data
    assert (Run.objects.count(),Execution.objects.count())==before

def test_full_passport_and_frozen_rules_on_environment_change(world,scenario):
    cid=setup_policy(world,['ref','sha','digest','evidence','observed_at'])
    env={'components':{cid:{'ref':'RC1','sha':'a'*40,'digest':'sha256:'+'b'*64,
                          'evidence':'Shell build screen','observed_at':'2026-10-29T12:00:00+03:00'}}}
    response=start(world,scenario,environment=env)
    assert response.status_code==201,response.data
    run=Run.objects.get(pk=response.data['id']);ex=run.executions.get()
    saved=world.clients['owner'].patch(f'/api/v1/executions/{ex.id}/step/',
        {'revision':ex.revision,'step_id':'open','status':'PASSED'},format='json')
    assert saved.status_code==200,saved.data
    world.project.run_policy={};world.project.save()
    bad=world.clients['owner'].post(f'/api/v1/runs/{run.id}/environment/',
        {'revision':1,'mode':'continue','reason':'New build','environment':{}},format='json')
    assert bad.status_code==400
    env2=copy.deepcopy(env);env2['components'][cid]['ref']='RC2'
    good=world.clients['owner'].post(f'/api/v1/runs/{run.id}/environment/',
        {'revision':1,'mode':'continue','reason':'New build','environment':env2},format='json')
    assert good.status_code==200,good.data
    ex.refresh_from_db();run.refresh_from_db()
    assert ex.results['open']['environment']==env
    assert run.environment==env2
    assert run.metadata['passport_policy']['required_fields']==['ref','sha','digest','evidence','observed_at']

def test_project_and_campaign_rules_are_both_required_without_baseline_fallback(world,scenario):
    cid=setup_policy(world)
    other=DeliveryComponent.objects.create(project=world.project,name='Backend')
    campaign=Campaign.objects.create(project=world.project,name='Release',baseline={str(other.id):{'sha':'c'*40}},required_fields=['sha'])
    response=start(world,scenario,campaign=str(campaign.id),environment={'components':{cid:{'ref':'RC1'}}})
    assert response.status_code==400
    assert not Run.objects.exists()

def test_plan_keeps_passport_and_selection_metadata(world,scenario):
    cid=setup_policy(world)
    plan=TestPlan.objects.create(project=world.project,owner=world.users['owner'],name='Smoke',configuration={'selection':{'case_ids':[str(scenario['case'])]}})
    client=world.clients['owner'];url=f'/api/v1/plans/{plan.id}/execute/'
    assert client.post(url,{},format='json').status_code==400
    res=client.post(url,{'environment':{'components':{cid:{'ref':'RC2'}}}},format='json')
    assert res.status_code==201,res.data
    assert res.data['metadata']['selection']['case_ids']==[str(scenario['case'])]
    assert res.data['metadata']['passport_policy']['baseline']=={cid:{}}
    assert res.data['metadata']['plan']==str(plan.id)

def test_stale_policy_rejected_and_original_run_not_rewritten(world,scenario):
    cid=setup_policy(world)
    res=start(world,scenario,environment={'components':{cid:{'ref':'RC1'}}})
    assert res.status_code==201
    world.project.revision+=1;world.project.save()
    assert start(world,scenario,passport_revision=world.project.revision-1,environment={'components':{cid:{'ref':'RC2'}}}).status_code==409
    assert Run.objects.count()==1
    assert Run.objects.get().metadata['passport_policy']['revision']==1

@pytest.mark.parametrize('role,status',[('editor',403),('viewer',403),('outsider',404)])
def test_policy_owner_and_project_acl(world,role,status):
    client=world.clients[role]
    res=client.put(f'/api/v1/projects/{world.project.id}/card/',{'revision':1,'name':'X','description':'','resources':[],
        'run_policy':{'components':[],'required_fields':[]}},format='json')
    assert res.status_code==status
    assert world.clients['outsider'].get(f'/api/v1/projects/{world.project.id}/run-policy/').status_code==404

def test_policy_rejects_foreign_ids_invalid_fields_and_conflict(world):
    cid=setup_policy(world);client=world.clients['owner'];url=f'/api/v1/projects/{world.project.id}/card/'
    foreign=Project.objects.create(key='OTHER',name='Other')
    c=DeliveryComponent.objects.create(project=foreign,name='Foreign')
    base={'revision':1,'name':'X','description':'','resources':[]}
    for policy in ({'components':[str(c.id)],'required_fields':['ref']},{'components':[cid],'required_fields':[]},
                   {'components':[cid,cid],'required_fields':['ref']},{'components':[cid],'required_fields':['unknown']}):
        assert client.put(url,{**base,'run_policy':policy},format='json').status_code==400
    res=client.put(url,{**base,'run_policy':{'components':[cid],'required_fields':['ref','sha']}},format='json')
    assert res.status_code==200,res.data
    assert client.put(url,base,format='json').status_code==409
