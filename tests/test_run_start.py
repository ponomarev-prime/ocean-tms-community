import uuid
from concurrent.futures import ThreadPoolExecutor
from threading import Barrier
import pytest
from django.db import close_old_connections
from rest_framework.test import APIClient
from tms.models import Run, RunStart, Execution, Audit, Notification, Membership, TestPlan, Project

def payload(world,scenario,**extra):
    return {'project':str(world.project.pk),'name':'Retry-safe run',
        'selection':{'case_ids':[str(scenario['case'])]},'idempotency_key':str(uuid.uuid4()),**extra}

def post(world,data,role='owner'):
    return world.clients[role].post('/api/v1/runs/',data,format='json')

def test_replay_preserves_results_and_has_no_side_effects(world,scenario):
    data=payload(world,scenario,passport_revision=1)
    a=post(world,data);assert a.status_code==201,a.data
    counts=[m.objects.count() for m in (Run,Execution,RunStart,Audit,Notification)]
    run=Run.objects.get(pk=a.data['id']);ex=run.executions.get()
    ex.results={'open':{'status':'PASSED','actual':'preserved'}};ex.save()
    run.state='completed';run.save()
    world.project.revision+=1;world.project.run_policy={'components':[],'required_fields':['sha']};world.project.save()
    b=post(world,dict(reversed(list(data.items()))))
    assert b.status_code==201 and b.data['id']==a.data['id'] and b.data['state']=='completed'
    assert counts==[m.objects.count() for m in (Run,Execution,RunStart,Audit,Notification)]
    ex.refresh_from_db();assert ex.results['open']['actual']=='preserved'

@pytest.mark.parametrize('change',[{'name':'different'},{'environment':{'components':{}}},{'parameters':[{'x':1}]},{'selection':{}}])
def test_changed_payload_with_same_key_conflicts(world,scenario,change):
    data=payload(world,scenario);assert post(world,data).status_code==201
    assert post(world,{**data,**change}).status_code==409
    assert Run.objects.count()==1

def test_key_is_user_scoped_and_acl_rechecked(world,scenario):
    data=payload(world,scenario);a=post(world,data);b=post(world,data,'editor')
    assert a.status_code==b.status_code==201 and a.data['id']!=b.data['id']
    Membership.objects.filter(project=world.project,user=world.users['owner']).update(role='viewer')
    assert post(world,data).status_code==403
    assert post(world,data,'outsider').status_code==403

@pytest.mark.parametrize('key',['','short','x'*129,42,'not allowed key!!!!'])
def test_invalid_key_has_no_effect(world,scenario,key):
    assert post(world,payload(world,scenario,idempotency_key=key)).status_code==400
    assert not Run.objects.exists() and not RunStart.objects.exists()

def test_failed_validation_does_not_consume_key_and_legacy_starts_still_work(world,scenario):
    data=payload(world,scenario,parameters=[])
    assert post(world,data).status_code==400
    assert not Run.objects.exists() and not RunStart.objects.exists()
    data['parameters']=[{}];assert post(world,data).status_code==201
    data.pop('idempotency_key')
    assert post(world,data).status_code==201 and post(world,data).status_code==201
    assert Run.objects.count()==3 and RunStart.objects.count()==1

def test_plan_retry_uses_saved_result_after_configuration_changes(world,scenario):
    plan=TestPlan.objects.create(project=world.project,owner=world.users['owner'],name='Plan',configuration={'selection':{'case_ids':[str(scenario['case'])]}})
    client=world.clients['owner'];url=f'/api/v1/plans/{plan.pk}/execute/'
    data={'idempotency_key':str(uuid.uuid4())}
    a=client.post(url,data,format='json');assert a.status_code==201,a.data
    plan.configuration={'selection':{'case_ids':[]}};plan.save()
    b=client.post(url,data,format='json');assert b.status_code==201 and b.data['id']==a.data['id']
    assert b.data['metadata']['plan_configuration']['selection']['case_ids']==[str(scenario['case'])]
    assert post(world,{'idempotency_key':data['idempotency_key'],'project':str(world.project.id)}).status_code==409

@pytest.mark.django_db(transaction=True)
def test_parallel_requests_commit_one_run_and_one_receipt():
    from django.contrib.auth import get_user_model
    from tms.domain import create_case, version_action
    from tms.run_start import start_manual_run
    owner=get_user_model().objects.create_user('parallel-owner')
    reviewer=get_user_model().objects.create_user('parallel-reviewer')
    project=Project.objects.create(key='PARALLEL',name='Synthetic concurrent starts')
    Membership.objects.create(project=project,user=owner,role='owner')
    Membership.objects.create(project=project,user=reviewer,role='editor')
    client=APIClient();client.force_authenticate(owner)
    v=client.post('/api/v1/versions/',{'project':str(project.pk),'title':'Concurrent scenario','payload':{'steps':[{'id':'step','action':'Open page','expected':'Page is visible','required':True}]}},format='json')
    assert v.status_code==201,v.data
    assert client.post(f"/api/v1/versions/{v.data['id']}/transition/",{'action':'submit'},format='json').status_code==200
    client.force_authenticate(reviewer)
    assert client.post(f"/api/v1/versions/{v.data['id']}/transition/",{'action':'approve'},format='json').status_code==200
    data={'selection':{'case_ids':[str(v.data['case'])]},'idempotency_key':str(uuid.uuid4())}
    barrier=Barrier(2)
    def start():
        close_old_connections()
        try:
            barrier.wait(timeout=10)
            return str(start_manual_run(project,owner,data).pk)
        finally:close_old_connections()
    with ThreadPoolExecutor(max_workers=2) as pool:
        futures=[pool.submit(start) for _ in range(2)]
        ids=[f.result(timeout=25) for f in futures]
    assert len(set(ids))==1
    assert Run.objects.filter(project=project).count()==1
    assert RunStart.objects.filter(project=project).count()==1
    assert Execution.objects.filter(run__project=project).count()==1
