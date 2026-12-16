"""Source identity and revision evidence, independent of display names."""
import hashlib
import json
import zipfile
import pytest
from tms.models import AutomationSource, AutomationTest, CatalogSnapshot, CaseVersion, Execution, ImportJob, Run
from tms.source_catalog import prepare,apply_snapshot
from tms.result_identity import reconcile_results
from tms.bundles import import_bundle


@pytest.fixture
def source(world):
    return AutomationSource.objects.create(project=world.project,name='Store tests',repository_url='https://gitlab.example/team/tests',
        branch='dev',directory='Atlas',updated_by=world.users['owner'])


def accept(world,source,sha='a'*40,stable=True,**extra):
    item={'automation_id':'store:old.py::test_one' if stable else 'Atlas/components/ui/test_one.py::test_one',
          'nodeid':'Atlas/components/ui/test_one.py::test_one','path':'Atlas/components/ui/test_one.py','title':'One',
          'provisional':not stable,**({'previous_ids':['Atlas/components/ui/test_one.py::test_one'],
                                    'legacy_nodeids':['old.py::test_one[x]']} if stable else {})}
    snap=CatalogSnapshot.objects.create(source=source,author=world.users['owner'],source_revision=source.revision,branch=source.branch)
    prepare(snap,{'schema':1,'branch':'dev','commit':sha,'profile':'ptt' if stable else 'static','complete':False,'tests':[item],**extra})
    apply_snapshot(snap.pk,world.users['owner']);return snap


def archive(tmp_path,sha,aid='store:old.py::test_one',catalog=None):
    files={'results.json':json.dumps([{'id':'one','automation_id':aid,'nodeid':'old.py::test_one[x]',
           'parameters':{'x':1},'status':'failed','duration':2,'steps':[]}]).encode()}
    if catalog is not None:files['catalog.json']=json.dumps(catalog).encode()
    manifest={'schema':1,'run':{'id':'identity-test','sha':sha,'repository_url':'https://gitlab.example/team/tests'},'results':'results.json',
        'files':[{'path':k,'size':len(v),'sha256':hashlib.sha256(v).hexdigest(),**({'kind':'catalog'} if k=='catalog.json' else {})} for k,v in files.items()]}
    path=tmp_path/'result.zip'
    with zipfile.ZipFile(path,'w') as z:
        z.writestr('tms-manifest.json',json.dumps(manifest))
        for k,v in files.items():z.writestr(k,v)
    return path


def test_rekey_preserves_case_history_and_static_scan(world,source):
    accept(world,source,stable=False);test=AutomationTest.objects.get();case=test.case_id;oldversion=test.case.versions.get().pk
    snap=accept(world,source)
    assert AutomationTest.objects.count()==1 and AutomationTest.objects.get().case_id==case
    assert CaseVersion.objects.get(pk=oldversion).payload['automation']['provisional']
    assert snap.changes[0]['previous_id'].startswith('Atlas/')
    again=accept(world,source,stable=False)
    assert again.items[0]['automation_id']=='store:old.py::test_one'
    assert AutomationTest.objects.count()==1


def test_exact_sha_results_use_historical_catalog_version(world,source,tmp_path):
    snap=accept(world,source);first=AutomationTest.objects.get().case.versions.latest('number')
    accept(world,source,sha='b'*40)
    job=ImportJob.objects.create(project=world.project,author=world.users['owner'])
    path=archive(tmp_path,'a'*40);import_bundle(job,path);import_bundle(job,path)
    ex=Execution.objects.get();assert ex.case_id==first.case_id and ex.version_id==first.pk
    assert ex.status=='FAILED' and ex.results=={} and ex.attempt==1


def test_alias_link_preserves_raw_and_marks_unknown_version(world,source,tmp_path):
    job=ImportJob.objects.create(project=world.project,author=world.users['owner'])
    path=archive(tmp_path,'c'*40,aid='old.py::test_one[x]');import_bundle(job,path)
    ex=Execution.objects.get();raw=ex.raw;assert ex.case_id is None
    accept(world,source)
    preview=reconcile_results(source,world.users['owner'],source.revision)
    assert preview['matched']==1 and preview['matches'][0]['version'] is None
    ex.refresh_from_db();assert ex.case_id is None
    reconcile_results(source,world.users['owner'],source.revision,True)
    ex.refresh_from_db();assert ex.case_id==AutomationTest.objects.get().case_id and ex.version_id is None
    assert ex.raw==raw and ex.status=='FAILED' and ex.snapshot['version_unknown']
    import_bundle(job,path);assert Execution.objects.count()==1
    assert reconcile_results(source,world.users['owner'],source.revision,True)['matched']==0


def test_repository_scope_prevents_wrong_alias_link(world,source,tmp_path):
    accept(world,source)
    other=AutomationSource.objects.create(project=world.project,name='Other',repository_url='https://gitlab.example/other/tests',branch='dev',directory='Atlas',updated_by=world.users['owner'])
    accept(world,other)
    job=ImportJob.objects.create(project=world.project,author=world.users['owner'])
    import_bundle(job,archive(tmp_path,'c'*40,aid='old.py::test_one[x]'))
    assert Execution.objects.get().case_id==AutomationTest.objects.get(source=source).case_id


def test_collection_from_bundle_is_preview_and_idempotent(world,source,tmp_path):
    data={'schema':1,'branch':'dev','commit':'a'*40,'profile':'ptt','complete':False,
          'repository_url':source.repository_url,'component_map':{'schema':1,'commit':'a'*40,
              'evidence':'https://gitlab.example/team/tests/-/blob/'+('a'*40)+'/Atlas/components.json',
              'nodes':[{'path':'Atlas/components/ui','name':'ui'}]},
          'tests':[{'automation_id':'store:old.py::test_one','path':'Atlas/components/ui/test_one.py','title':'One'}]}
    job=ImportJob.objects.create(project=world.project,author=world.users['owner'])
    path=archive(tmp_path,'a'*40,catalog=data);import_bundle(job,path);import_bundle(job,path)
    assert CatalogSnapshot.objects.count()==1 and CatalogSnapshot.objects.get().state=='preview'
    assert not AutomationTest.objects.exists() and Execution.objects.get().case_id is None
    snapshot=CatalogSnapshot.objects.get()
    assert snapshot.structure_map==data['component_map']
    assert not any('настроенная карта' in d.get('message','') for d in snapshot.diagnostics)
    apply_snapshot(snapshot.pk,world.users['owner'],mode='structure')
    assert not AutomationTest.objects.exists() and Execution.objects.get().case_id is None
    source.refresh_from_db()
    apply_snapshot(CatalogSnapshot.objects.get().pk,world.users['owner'])
    reconcile_results(source,world.users['owner'],source.revision,True)
    assert Execution.objects.get().version_id is not None


@pytest.mark.parametrize('role,status',[('viewer',403),('outsider',404)])
def test_match_endpoint_acl(world,source,role,status):
    assert world.clients[role].post(f'/api/v1/sources/{source.pk}/match-results/',{'revision':1,'apply':True},format='json').status_code==status


def test_conflicting_aliases_rejected(world,source):
    from rest_framework.exceptions import ValidationError
    with pytest.raises(ValidationError):
        accept(world,source,tests=[{'automation_id':a,'path':'Atlas/test.py','title':a,'legacy_nodeids':['old::one']} for a in ['one','two']])
