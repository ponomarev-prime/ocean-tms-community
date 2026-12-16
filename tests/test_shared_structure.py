"""Shared manual/auto folders and separately accepted pinned source structure."""
import copy
import base64
import json
from unittest.mock import patch
import pytest
from tms.models import AutomationTest, Case, CaseVersion, Component, Suite, AutomationSource
from test_catalog_campaigns import source, catalog, preview, apply


def test_structure_only_then_tests_same_snapshot(world,source):
    snap=preview(world,source,catalog(source))
    response=apply(world,snap,mode='structure')
    assert response.status_code==200,response.data
    assert response.data['applied_mode']=='structure'
    assert Component.objects.filter(source_id=source['id']).count()==1
    assert not AutomationTest.objects.exists() and not Case.objects.exists() and not Suite.objects.exists()
    assert apply(world,snap,mode='structure').status_code==200
    assert apply(world,snap,mode='tests').status_code==200
    assert AutomationTest.objects.count()==1
    assert Component.objects.filter(source_id=source['id']).count()==1
    assert apply(world,snap,mode='tests').status_code==200
    assert CaseVersion.objects.count()==1


def test_structure_drift_uses_new_sha_preserves_manual_children_and_missing_nodes(world,source):
    initial=preview(world,source,catalog(source))
    assert apply(world,initial,mode='structure').status_code==200
    ui=Component.objects.get(source_id=source['id'])
    manual=Component.objects.create(project=world.project,parent=ui,name='Manual data')
    mapping=copy.deepcopy(source['component_map'])
    mapping['commit']='b'*40
    mapping['nodes']=[{'path':'Atlas/components/backend','name':'Backend'}]
    changed=preview(world,source,catalog(source,commit='b'*40,component_map=mapping))
    assert {r['kind'] for r in changed['structure_diff']}=={'new','missing'}
    response=apply(world,changed,mode='structure')
    assert response.status_code==200,response.data
    ui.refresh_from_db();manual.refresh_from_db()
    assert not ui.archived and manual.parent_id==ui.id
    assert not AutomationTest.objects.exists()
    source['revision']=response.data['source_revision']
    again=preview(world,source,catalog(source,commit='b'*40,component_map=mapping))
    assert [r['kind'] for r in again['structure_diff']]==['unchanged']


def test_structure_preview_rejects_concurrent_folder_change(world,source):
    assert apply(world,preview(world,source,catalog(source)),mode='structure').status_code==200
    snap=preview(world,source,catalog(source))
    folder=Component.objects.get(source_id=source['id'])
    world.clients['owner'].patch(f'/api/v1/components/{folder.id}/',{'name':'Local UI'},format='json')
    assert apply(world,snap,mode='structure').status_code==409
    folder.refresh_from_db();assert folder.name=='Local UI'


def test_local_override_survives_source_rename(world,source):
    assert apply(world,preview(world,source,catalog(source)),mode='structure').status_code==200
    folder=Component.objects.get(source_id=source['id'])
    world.clients['owner'].patch(f'/api/v1/components/{folder.id}/',{'name':'Team name'},format='json')
    mapping=copy.deepcopy(source['component_map']);mapping['commit']='c'*40;mapping['nodes'][0]['name']='New source name'
    snap=preview(world,source,catalog(source,commit='c'*40,component_map=mapping))
    assert snap['structure_diff'][0]['local_override']
    assert apply(world,snap,mode='structure').status_code==200
    folder.refresh_from_db();assert folder.name=='Team name' and folder.source_name=='New source name'


@pytest.mark.parametrize('mode',['invalid',None,[]])
def test_import_mode_validated(world,source,mode):
    snap=preview(world,source,catalog(source))
    assert apply(world,snap,mode=mode).status_code==400
    assert not Component.objects.filter(source_id=source['id']).exists()


def test_map_commit_must_match_preview_and_branch_change_invalidates_it(world,source):
    payload=catalog(source,commit='b'*40,component_map=source['component_map'])
    r=world.clients['owner'].post(f'/api/v1/sources/{source["id"]}/preview/',{'revision':source['revision'],'catalog':payload},format='json')
    assert r.status_code==400
    snap=preview(world,source,catalog(source))
    r=world.clients['owner'].patch(f'/api/v1/sources/{source["id"]}/',{'revision':source['revision'],'branch':'new-branch'},format='json')
    assert r.status_code==200
    assert apply(world,snap,mode='structure').status_code==409


def test_hide_auto_keeps_manual_bound_scenario_and_empty_tree(world,source):
    assert apply(world,preview(world,source,catalog(source))).status_code==200
    folder=Component.objects.get(source_id=source['id'])
    empty=Component.objects.create(project=world.project,parent=folder,name='Empty capability')
    case=Case.objects.create(project=world.project,key='MANUAL-LINKED')
    version=CaseVersion.objects.create(case=case,number=1,title='Manual scenario',author=world.users['owner'],state='approved',payload={'steps':[]})
    version.components.add(folder)
    auto=AutomationTest.objects.get();auto.linked_version=version;auto.save()
    result=world.clients['owner'].get('/api/v1/versions/',{'project':world.project.id,'latest':1,'hide_auto':1})
    assert [v['key'] for v in result.data['results']]==['MANUAL-LINKED']
    selection=world.clients['owner'].get('/api/v1/versions/selection/',{'project':world.project.id,'latest':1,'hide_auto':1})
    assert selection.data['case_ids']==[str(case.id)]
    tree=world.clients['owner'].get('/api/v1/catalog/',{'project':world.project.id,'hide_auto':1})
    assert str(empty.id) in [str(c['id']) for c in tree.data['components']]


@pytest.mark.parametrize('role,status',[('viewer',403),('outsider',404)])
def test_structure_only_access_control(world,source,role,status):
    snap=preview(world,source,catalog(source))
    assert world.clients[role].post(f'/api/v1/catalog-snapshots/{snap["id"]}/apply/',{'mode':'structure'},format='json').status_code==status
    assert not Component.objects.filter(source_id=source['id']).exists()


def test_static_regression_exposes_pending_and_never_silently_omits_drafts(world,scenario):
    pending=world.clients['owner'].post('/api/v1/versions/',{'project':str(world.project.id),'title':'Pending regression',
        'payload':{'steps':[{'id':'observe','kind':'action','action':'Observe'}]}},format='json').data
    suite=Suite.objects.create(project=world.project,name='Regression',selection={'case_ids':[str(scenario['case']),str(pending['case'])]})
    url=f'/api/v1/suites/{suite.id}/preview/?include_pending=1'
    response=world.clients['owner'].get(url)
    assert response.data['count']==2 and response.data['ready_count']==1 and response.data['blocked_count']==1
    assert {r['state'] for r in response.data['results']}=={'approved','draft'}
    blocked=world.clients['owner'].post('/api/v1/runs/',{'project':str(world.project.id),'suite':str(suite.id)},format='json')
    assert blocked.status_code==400
    assert world.clients['owner'].post(f'/api/v1/versions/{pending["id"]}/transition/',{'action':'submit'},format='json').status_code==200
    assert world.clients['editor'].post(f'/api/v1/versions/{pending["id"]}/transition/',{'action':'approve'},format='json').status_code==200
    ready=world.clients['owner'].get(url)
    assert ready.data['ready_count']==2 and ready.data['blocked_count']==0
    run=world.clients['owner'].post('/api/v1/runs/',{'project':str(world.project.id),'suite':str(suite.id)},format='json')
    assert run.status_code==201,run.data


def test_manual_import_reuses_source_component_and_rejects_foreign_path(world,source):
    from tms.migration import import_cases
    assert apply(world,preview(world,source,catalog(source)),mode='structure').status_code==200
    item={'title':'Source-backed manual','source_id':source['id'],'component_source_paths':['Atlas/components/ui'],
          'payload':{'source':{'identity':'manual:one','url':'https://gitlab.example/manual'},'steps':[{'id':'a','kind':'action','action':'Check'}]}}
    before=Component.objects.count()
    result=import_cases(world.project,world.users['owner'],[item],False)
    assert result['rows'][0]['status']=='draft'
    v=CaseVersion.objects.get(pk=result['rows'][0]['version_id'])
    assert v.components.get().source_id==AutomationSource.objects.get(pk=source['id']).id
    assert Component.objects.count()==before
    item['payload']['source']['identity']='manual:two';item['component_source_paths']=['Atlas/components/unknown']
    assert import_cases(world.project,world.users['owner'],[item],True)['rows'][0]['status']=='error'


def test_scan_reads_component_manifest_at_resolved_branch_sha_without_executing_code(world,source):
    from tms.models import Credential, CatalogSnapshot
    from tms.source_catalog import scan_source
    src=AutomationSource.objects.get(pk=source['id'])
    src.credential=Credential.objects.create(owner=world.users['owner'],name='Synthetic',base_url='https://gitlab.example',ciphertext='never-used')
    src.consent_by=world.users['owner'];src.save()
    snapshot=CatalogSnapshot.objects.create(source=src,author=world.users['owner'],source_revision=src.revision,branch=src.branch)
    sha='d'*40
    manifest={'schema':1,'nodes':[{'path':'Atlas/components/new','name':'New empty component'}]}
    paths=[]
    def response(path):
        paths.append(path)
        if path=='/projects/group%2Ftests':return {'id':12}
        if '/branches/' in path:return {'name':'dev','commit':{'id':sha,'title':'Pinned scan','author_name':'Scanner author','committed_date':'2026-10-01T12:00:00Z'}}
        if '/tree?' in path:return [{'type':'blob','path':'Atlas/components.json'}]
        if '/files/' in path:return {'file_path':'Atlas/components.json','content':base64.b64encode(json.dumps(manifest).encode()).decode()}
        raise AssertionError(path)
    with patch('tms.source_catalog.GitLab') as gitlab:
        gitlab.return_value.json.side_effect=response
        scan_source(str(snapshot.id))
    snapshot.refresh_from_db()
    assert snapshot.state=='preview',snapshot.diagnostics
    assert snapshot.commit==sha and snapshot.structure_map['commit']==sha
    assert snapshot.commit_metadata['title']=='Pinned scan'
    assert snapshot.commit_metadata['author_name']=='Scanner author'
    assert snapshot.structure_diff[0]['name']=='New empty component'
    assert all('ref='+sha in p for p in paths if '/tree?' in p or '/files/' in p)
    assert apply(world,{'id':str(snapshot.id)},mode='structure').status_code==200
    assert Component.objects.filter(source=src,name='New empty component').exists()
    assert not Case.objects.exists()


def test_new_structure_refines_unchanged_test_without_rewriting_previous_version(world,source):
    assert apply(world,preview(world,source,catalog(source))).status_code==200
    auto=AutomationTest.objects.get();old=auto.case.versions.get()
    local=Component.objects.create(project=world.project,name='Team folder');old.components.add(local)
    mapping=copy.deepcopy(source['component_map']);mapping['commit']='e'*40
    # Start with a coarse parent map, then add its existing test directory.
    src=AutomationSource.objects.get(pk=source['id'])
    src.component_map={'schema':1,'commit':'a'*40,'evidence':mapping['evidence'],'nodes':[{'path':'Atlas/components','name':'All components'}]};src.save()
    coarse=Component.objects.create(project=world.project,source=src,source_path='Atlas/components',name='All components',source_name='All components')
    old.components.set([coarse,local]);old_ids={coarse.id,local.id}
    snap=preview(world,source,catalog(source,commit='e'*40,component_map=mapping))
    assert snap['changes'][0]['kind']=='unchanged'
    assert apply(world,snap).status_code==200
    latest=auto.case.versions.order_by('-number').first()
    assert latest.number==2 and local in latest.components.all()
    assert set(old.components.values_list('id',flat=True))==old_ids
    assert latest.components.filter(source_path='Atlas/components/ui').exists()
