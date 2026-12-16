"""Infrastructure stops before collection must remain visible without invented results."""
import hashlib
import json
import zipfile
import pytest
from tms.bundles import import_bundle
from tms.models import ImportJob, Run


def failure_bundle(path, **overrides):
    info={'id':'gl-90002-101-102','sha':'a'*40,'pipeline_id':101,'job_id':102,'exit_code':2,'planned':[]}
    report={'run_id':info['id'],'test_revision':info['sha'],'pipeline_id':101,'job_id':102,
            'infrastructure':'ERROR','cleanup':'PASS','status':'ERROR',
            'reason':'Insufficient RAM; VM was not created; product tests did not run.',
            'selection':{'upstream_pipeline_url':'https://gitlab.example/pipelines/100'},
            'private_unrelated_field':'must-not-copy',**overrides}
    raw=b'[]'
    manifest={'schema':1,'run':info,'results':'results.json','files':[
        {'path':'results.json','size':len(raw),'sha256':hashlib.sha256(raw).hexdigest()}]}
    with zipfile.ZipFile(path,'w') as z:
        z.writestr('nightly-results/run.json',json.dumps(report))
        z.writestr('nightly-results/atlas-import/tms-manifest.json',json.dumps(manifest))
        z.writestr('nightly-results/atlas-import/results.json',raw)
    return path


def test_precollection_failure_and_redelivery_keep_zero_results(world,tmp_path):
    job=ImportJob.objects.create(project=world.project,author=world.users['owner'])
    path=failure_bundle(tmp_path/'stopped.zip')
    run=import_bundle(job,path)
    assert run.state=='incomplete' and not run.executions.exists()
    assert run.metadata['controller_report']['infrastructure']=='ERROR'
    assert 'Insufficient RAM' in run.metadata['controller_report']['reason']
    assert 'private_unrelated_field' not in run.metadata['controller_report']
    assert run.metadata['controller_report']['upstream_pipeline_url'].endswith('/100')
    assert import_bundle(job,path).pk==run.pk
    assert Run.objects.filter(project=world.project).count()==1


@pytest.mark.parametrize('field,value',[('run_id','other'),('test_revision','b'*40),('pipeline_id',999),('job_id',999)])
def test_unrelated_controller_report_cannot_explain_this_run(world,tmp_path,field,value):
    job=ImportJob.objects.create(project=world.project,author=world.users['owner'])
    with pytest.raises(ValueError,match='identity differs'):
        import_bundle(job,failure_bundle(tmp_path/'foreign.zip',**{field:value}))
    assert not Run.objects.filter(project=world.project).exists()
