import copy
import hashlib
import io
import json
import tempfile
import uuid
import zipfile
import os
import subprocess
import sys
from pathlib import Path
from unittest.mock import patch
from cryptography.fernet import Fernet
from django.contrib.auth import get_user_model
from django.test import TestCase, override_settings
from django.core.files.uploadedfile import SimpleUploadedFile
from rest_framework.test import APIClient
from rest_framework.exceptions import APIException
from .models import *
from .domain import *
from .bundles import import_bundle, unpack

class Acceptance(TestCase):
    def test_expected_nodes_have_independent_results_and_preserve_snapshot(self):
        payload={'steps':[{'id':'a','kind':'action','action':'Open catalog','parent_id':None},
                          {'id':'b','kind':'action','action':'Choose page','parent_id':'a'},
                          {'id':'c','kind':'expected','action':'Exactly 50 records','parent_id':'b'}]}
        v=create_case(self.p,self.a,{'title':'Scenario units','payload':payload})
        version_action(v.id,self.a,'submit');v=version_action(v.id,self.b,'approve')
        run=create_run(self.p,self.a,{'selection':{'case_ids':[str(v.case_id)]}});ex=run.executions.get()
        for sid in ['a','b']:
            ex=save_step(ex.id,self.a,{'revision':ex.revision,'step_id':sid,'status':'PASSED'})
            self.assertEqual(ex.status,'NOT_RUN')
        ex=save_step(ex.id,self.a,{'revision':ex.revision,'step_id':'c','status':'FAILED','actual':'Only 49 records'})
        self.assertEqual(ex.status,'FAILED');self.assertEqual(ex.results['b']['status'],'PASSED')
        clone=version_action(v.id,self.a,'clone');changed=copy.deepcopy(payload);changed['steps'][-1]['action']='Exactly 100 records'
        change_version(clone.id,self.a,{'revision':clone.revision,'payload':changed})
        ex.refresh_from_db();self.assertEqual(ex.snapshot['steps'][-1]['action'],'Exactly 50 records')
        self.assertEqual(ex.results['c']['actual'],'Only 49 records')
    def test_expected_nodes_reject_invalid_parent_and_children(self):
        for steps in [[{'id':'e','kind':'expected','action':'Expected'}],
                      [{'id':'a','kind':'action','action':'Action'},{'id':'e','kind':'expected','parent_id':'a','action':'Expected'},{'id':'x','kind':'action','parent_id':'e','action':'Invalid child'}]]:
            with self.assertRaises(APIException):validate_payload({'steps':steps})
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.settings=override_settings(MEDIA_ROOT=self.tmp.name,TMS_ENCRYPTION_KEY=Fernet.generate_key().decode())
        self.settings.enable();self.addCleanup(self.settings.disable)
        self.a=get_user_model().objects.create_user('author',password='Author-secure-298!')
        self.b=get_user_model().objects.create_user('reviewer',password='Reviewer-secure-298!')
        self.viewer=get_user_model().objects.create_user('viewer')
        self.outsider=get_user_model().objects.create_user('outsider')
        self.p=Project.objects.create(name='Store',key='SHOP')
        for user,role in [(self.a,'owner'),(self.b,'editor'),(self.viewer,'viewer')]:Membership.objects.create(project=self.p,user=user,role=role)
        self.client=APIClient();self.client.force_authenticate(self.a)
        self.payload={'steps':[{'id':'connect','action':'Connect','expected':'Connected'},{'id':'navigate','action':'Navigate','expected':'Target open'}]}
    def case(self):return create_case(self.p,self.a,{'title':'Topology','payload':copy.deepcopy(self.payload)})
    def approved(self):
        v=self.case();version_action(v.id,self.a,'submit');return version_action(v.id,self.b,'approve')
    def manual_run(self):
        self.approved();return create_run(self.p,self.a,{'name':'Regression'})
    def test_independent_review_immutable_versions(self):
        v=self.case();v=version_action(v.id,self.a,'submit')
        with self.assertRaises(APIException):version_action(v.id,self.a,'approve')
        v=version_action(v.id,self.b,'approve')
        with self.assertRaises(APIException):change_version(v.id,self.a,{'revision':v.revision,'title':'mutated'})
        clone=version_action(v.id,self.a,'clone');self.assertNotEqual(v.id,clone.id)
        clone=change_version(clone.id,self.b,{'revision':clone.revision,'title':'Together'})
        version_action(clone.id,self.b,'submit')
        with self.assertRaises(APIException):version_action(clone.id,self.a,'approve')
    def test_project_isolation_and_viewer(self):
        v=self.approved()
        for user in [self.outsider,self.viewer]:
            self.client.force_authenticate(user)
            r=self.client.post('/api/v1/versions/',{'project':str(self.p.id),'title':'Unauthorized'},format='json')
            self.assertEqual(r.status_code,403)
        self.client.force_authenticate(self.outsider)
        self.assertEqual(self.client.get(f'/api/v1/versions/{v.id}/').status_code,404)
        self.assertEqual(self.client.get(f'/api/v1/export/?project={self.p.id}').status_code,403)
    def test_component_cycle_and_foreign_components(self):
        x=Component.objects.create(project=self.p,name='Backend');y=Component.objects.create(project=self.p,name='SNMP',parent=x)
        self.assertEqual(self.client.patch(f'/api/v1/components/{x.id}/',{'parent':str(y.id)},format='json').status_code,400)
        foreign=Project.objects.create(name='Warehouse',key='WH');c=Component.objects.create(project=foreign,name='Foreign')
        with self.assertRaises(APIException):create_case(self.p,self.a,{'title':'Invalid','components':[str(c.id)]})
    def test_manual_status_reason_conflict_pause_resume_snapshot_retry(self):
        run=self.manual_run();ex=run.executions.get()
        with self.assertRaises(APIException):save_step(ex.id,self.a,{'revision':1,'step_id':'connect','status':'FAILED'})
        ex=save_step(ex.id,self.a,{'revision':1,'step_id':'connect','status':'PASSED'});self.assertEqual(ex.status,'NOT_RUN')
        with self.assertRaises(Conflict):save_step(ex.id,self.a,{'revision':1,'step_id':'navigate','status':'PASSED'})
        ex=save_step(ex.id,self.a,{'revision':ex.revision,'step_id':'navigate','status':'BLOCKED','actual':'Switch offline'});self.assertEqual(ex.status,'BLOCKED')
        self.client.post(f'/api/v1/runs/{run.id}/transition/',{'state':'paused'},format='json')
        with self.assertRaises(Conflict):save_step(ex.id,self.a,{'revision':ex.revision,'step_id':'navigate','status':'PASSED'})
        self.client.post(f'/api/v1/runs/{run.id}/transition/',{'state':'running'},format='json')
        self.assertEqual(Execution.objects.get(pk=ex.id).results['navigate']['actual'],'Switch offline')
        clone=version_action(ex.version_id,self.a,'clone');change_version(clone.id,self.a,{'revision':clone.revision,'title':'Changed'})
        ex.refresh_from_db();self.assertEqual(ex.snapshot['title'],'Topology')
        response=self.client.post(f'/api/v1/executions/{ex.id}/retry/',{},format='json');self.assertEqual(response.status_code,201)
        self.assertEqual(response.data['attempt'],2);self.assertEqual(response.data['results'],{})
    def test_attachment_access_and_no_media_url(self):
        v=self.case();r=self.client.post('/api/v1/attachments/',{'project':str(self.p.id),'version':str(v.id),'file':SimpleUploadedFile('evidence.html',b'<script>alert(1)</script>')})
        self.assertEqual(r.status_code,201);self.assertNotIn('file',r.data)
        aid=r.data['id'];r=self.client.get(f'/api/v1/attachments/{aid}/download/')
        self.assertIn('attachment',r['Content-Disposition']);self.assertEqual(r['Content-Type'],'application/octet-stream');self.assertEqual(b''.join(r.streaming_content),b'<script>alert(1)</script>')
        self.client.force_authenticate(self.outsider);self.assertEqual(self.client.get(f'/api/v1/attachments/{aid}/download/').status_code,404)
    def test_tokens_encrypted_and_never_returned(self):
        secret='synthetic-fixture-token-not-valid'
        r=self.client.post('/api/v1/credentials/',{'name':'Personal','base_url':'https://gitlab.example.com','token':secret},format='json')
        self.assertEqual(r.status_code,201);self.assertNotIn(secret,json.dumps(r.data))
        obj=Credential.objects.get();self.assertNotIn(secret,obj.ciphertext)
        self.client.force_authenticate(self.b);self.assertEqual(self.client.get(f'/api/v1/credentials/{obj.id}/').status_code,404)
    def test_login_csrf_required(self):
        c=APIClient(enforce_csrf_checks=True)
        self.assertEqual(c.post('/api/v1/session/',{'username':'author','password':'Author-secure-298!'},format='json').status_code,403)
        c.get('/api/v1/session/');r=c.post('/api/v1/session/',{'username':'author','password':'Author-secure-298!'},format='json',HTTP_X_CSRFTOKEN=c.cookies['csrftoken'].value)
        self.assertEqual(r.status_code,200)
    def bundle(self,v=None,status='passed',corrupt=False):
        record={'id':'result-1','automation_id':'topology','status':status,'steps':[{'step_id':'connect','status':'passed'}]}
        if v:record.update(version_id=str(v.id),case_id=str(v.case_id))
        raw=json.dumps([record]).encode()
        manifest={'schema':1,'run':{'id':'logical-1','planned':['topology']},'files':[{'path':'results.json','size':len(raw),'sha256':'bad' if corrupt else hashlib.sha256(raw).hexdigest()}]}
        path=Path(self.tmp.name)/f'{uuid.uuid4()}.zip'
        with zipfile.ZipFile(path,'w') as z:z.writestr('tms-manifest.json',json.dumps(manifest));z.writestr('results.json',raw)
        return path
    def test_import_idempotence_unknown_steps_not_passed(self):
        v=self.approved();path=self.bundle(v)
        job=ImportJob.objects.create(project=self.p,author=self.a)
        run=import_bundle(job,path);import_bundle(job,path)
        self.assertEqual(run.executions.count(),1)
        ex=run.executions.get();self.assertNotIn('navigate',ex.results)
        self.assertEqual(aggregate_steps(ex.snapshot['steps'],ex.results),'NOT_RUN')
    def test_corruption_and_traversal(self):
        job=ImportJob.objects.create(project=self.p,author=self.a)
        with self.assertRaises(ValueError):import_bundle(job,self.bundle(corrupt=True))
        path=Path(self.tmp.name)/'unsafe.zip'
        for name in ['../outside','/absolute','foo\\bar','C:/unsafe']:
            with zipfile.ZipFile(path,'w') as z:z.writestr(name,'x')
            with self.assertRaises(ValueError):unpack(path,Path(self.tmp.name)/'extract')
        self.assertEqual(Run.objects.count(),0)
    def test_legacy_results_without_steps(self):
        path=Path(self.tmp.name)/'legacy.zip'
        with zipfile.ZipFile(path,'w') as z:z.writestr('results.jsonl',json.dumps({'nodeid':'old.py::test_a','outcome':'passed','steps':[{'n':1,'verdict':'PASS'}]}))
        run=import_bundle(ImportJob.objects.create(project=self.p,author=self.a),path)
        ex=run.executions.get();self.assertIsNone(ex.version);self.assertEqual(ex.results,{})
    def test_shared_steps_do_not_mutate_approved_snapshot(self):
        v=self.approved();s=SharedSteps.objects.create(project=self.p,author=self.a,name='Login',steps=copy.deepcopy(self.payload['steps']))
        s.steps[0]['expected']='changed';s.save();v.refresh_from_db();self.assertEqual(v.payload['steps'][0]['expected'],'Connected')
    def test_no_false_pass(self):
        for state in ['FAILED','BLOCKED','SKIPPED','NOT_RUN']:
            self.assertNotEqual(aggregate_steps(self.payload['steps'],{'connect':{'status':'PASSED'},'navigate':{'status':state}}),'PASSED')
        self.assertEqual(aggregate_steps(self.payload['steps'],{s['id']:{'status':'PASSED'} for s in self.payload['steps']}),'PASSED')

    def test_import_archive_permissions_and_metadata(self):
        path=self.bundle();job=ImportJob.objects.create(project=self.p,author=self.a)
        from django.core.files import File
        with path.open('rb') as f:job.source.save('result.zip',File(f))
        response=self.client.get('/api/v1/imports/');self.assertEqual(response.status_code,200)
        self.assertTrue(response.data['results'][0]['has_source'])
        self.client.force_authenticate(self.outsider);self.assertEqual(self.client.get(f'/api/v1/imports/{job.id}/download/').status_code,404)

    def test_full_package_integrity_and_large_archive(self):
        from .evidence import download_full
        # Incompressible data makes the archive genuinely exceed 100 MB.
        root=Path(self.tmp.name);archive=root/'source.zip'
        with zipfile.ZipFile(archive,'w',zipfile.ZIP_STORED) as z:
            with z.open('nightly-results/large.bin','w') as f:
                for _ in range(101):f.write(b'evidence'*131072)
        parts=[]
        with archive.open('rb') as f:
            while data:=f.read(8*1024*1024):
                name=f'evidence.zip.part{len(parts):05d}';(root/name).write_bytes(data);parts.append({'name':name,'bytes':len(data),'sha256':hashlib.sha256(data).hexdigest()})
        from .bundles import file_hash
        manifest={'schema':1,'project':90001,'pipeline':10,'job':11,'parts':parts,'archive_bytes':archive.stat().st_size,'archive_sha256':file_hash(archive),'files':1}
        class Fake:
            def json(self,path):return {'pipeline':{'id':10}} if '/jobs/' in path else manifest
            def download(self,path,target,limit):
                data=(root/path.rsplit('/',1)[1]).read_bytes();target.write_bytes(data);return hashlib.sha256(data).hexdigest()
        from types import SimpleNamespace
        dest=root/'download';dest.mkdir()
        full=download_full(Fake(),SimpleNamespace(remote_project=90001),manifest,dest)
        self.assertGreater(full.stat().st_size,100*1024*1024)
        self.assertEqual(file_hash(full),manifest['archive_sha256'])
        broken=copy.deepcopy(manifest);broken['parts'][0]['sha256']='bad'
        with self.assertRaises(ValueError):download_full(Fake(),SimpleNamespace(remote_project=90001),broken,dest)
        (root/parts[0]['name']).unlink()
        with self.assertRaises(FileNotFoundError):download_full(Fake(),SimpleNamespace(remote_project=90001),manifest,dest)

    def test_missing_report_creates_visible_failed_delivery(self):
        from .tasks import process_import
        from .gitlab import encrypt
        cred=Credential.objects.create(owner=self.a,name='GitLab',base_url='https://gitlab.example.com',ciphertext=encrypt('unit-token'))
        conn=Connection.objects.create(project=self.p,credential=cred,remote_project=90001,consent_by=self.a,webhook_hash='unused')
        job=ImportJob.objects.create(project=self.p,author=self.a,connection=conn,remote_job=11)
        with patch('tms.tasks.GitLab') as client:
            client.return_value.json.return_value={'id':11,'pipeline':{'id':10},'status':'failed'}
            client.return_value.download.side_effect=OSError('unavailable')
            process_import(str(job.id))
        job.refresh_from_db();self.assertEqual(job.state,'error');self.assertEqual(job.run.state,'incomplete');self.assertEqual(job.run.executions.count(),0)

    def test_component_bindings_are_versioned(self):
        old=Component.objects.create(project=self.p,name='Original');new=Component.objects.create(project=self.p,name='Changed')
        v=create_case(self.p,self.a,{'title':'Scoped case','components':[str(old.id)],'payload':copy.deepcopy(self.payload)})
        version_action(v.id,self.a,'submit');version_action(v.id,self.b,'approve');draft=version_action(v.id,self.a,'clone')
        change_version(draft.id,self.a,{'revision':draft.revision,'components':[str(new.id)]})
        self.assertEqual(list(v.components.values_list('id',flat=True)),[old.id])
        self.assertEqual(len(selected_versions(self.p,{'component':str(old.id)})),1)
        self.assertEqual(len(selected_versions(self.p,{'component':str(new.id)})),0)

    def test_coverage_matrix_union_and_plans(self):
        v=self.approved()
        for aid,step in [('one','connect'),('two','navigate')]:AutomationBinding.objects.create(project=self.p,automation_id=aid,version=v,step_ids=[step])
        response=self.client.get(f'/api/v1/analytics/?project={self.p.id}')
        self.assertEqual(response.status_code,200);self.assertEqual(response.data['coverage']['automated'],1)
        matrix=self.client.get(f'/api/v1/analytics/?project={self.p.id}&matrix=1');self.assertEqual(matrix.data['count'],1)
        plan=self.client.post('/api/v1/plans/',{'project':str(self.p.id),'name':'Release plan','configuration':{'selection':{'case_ids':[str(v.case_id)]}}},format='json')
        self.assertEqual(plan.status_code,201)
        run=self.client.post(f'/api/v1/plans/{plan.data["id"]}/execute/',{},format='json')
        self.assertEqual(run.status_code,201);self.assertEqual(Execution.objects.filter(run_id=run.data['id']).count(),1)

    def test_migration_preview_idempotence_and_review(self):
        from .migration import import_cases
        item={'title':'Imported','payload':{**copy.deepcopy(self.payload),'source':{'identity':'source-1','url':'https://gitlab.example.com/case'}}}
        result=import_cases(self.p,self.a,[item],True);self.assertEqual(result['rows'][0]['status'],'ready');self.assertEqual(Case.objects.count(),0)
        result=import_cases(self.p,self.a,[item],False);self.assertEqual(result['rows'][0]['status'],'draft')
        result=import_cases(self.p,self.a,[item],False);self.assertEqual(result['rows'][0]['status'],'skipped');self.assertEqual(Case.objects.count(),1)
        self.assertEqual(CaseVersion.objects.get().state,'draft')

    def test_background_export_and_revoked_project_access(self):
        from .exporting import generate_export
        run=self.manual_run();job=ExportJob.objects.create(project=self.p,author=self.a,format='html',options={'run':str(run.id)})
        generate_export(str(job.id));job.refresh_from_db();self.assertEqual(job.state,'completed')
        with job.file.open('rb') as f:html=f.read().decode();self.assertIn('Connected',html);self.assertIn('NOT_RUN',html)
        self.client.force_authenticate(self.outsider);self.assertEqual(self.client.get(f'/api/v1/exports/{job.id}/download/').status_code,404)

    def test_api_no_cache_and_invalid_uuid(self):
        response=self.client.get('/api/v1/executions/?run=invalid')
        self.assertEqual(response.status_code,400);self.assertIn('no-store',response['Cache-Control'])

    def test_latest_approved_version_is_selected_before_filtering(self):
        v=self.approved();old=Component.objects.create(project=self.p,name='Old');v.components.add(old)
        draft=version_action(v.id,self.a,'clone');change_version(draft.id,self.a,{'revision':draft.revision,'title':'Replacement','components':[]})
        version_action(draft.id,self.a,'submit');version_action(draft.id,self.b,'approve')
        self.assertEqual(selected_versions(self.p,{'search':'Topology'}),[])
        self.assertEqual(selected_versions(self.p,{'component':str(old.id)}),[])
        self.assertEqual(selected_versions(self.p,{})[0].id,draft.id)

    def test_completion_requires_reason_for_unrun_steps_in_failed_case(self):
        run=self.manual_run();ex=run.executions.get()
        save_step(ex.id,self.a,{'revision':ex.revision,'step_id':'connect','status':'FAILED','actual':'Offline'})
        url=f'/api/v1/runs/{run.id}/transition/'
        self.assertEqual(self.client.post(url,{'state':'completed'},format='json').status_code,400)
        retried=self.client.post(f'/api/v1/executions/{ex.id}/retry/',{},format='json')
        new=Execution.objects.get(pk=retried.data['id'])
        for sid in ['connect','navigate']:new=save_step(new.id,self.a,{'revision':new.revision,'step_id':sid,'status':'PASSED'})
        self.assertEqual(self.client.post(url,{'state':'completed'},format='json').status_code,200)
        self.assertEqual(Execution.objects.get(pk=ex.id).status,'FAILED')

    def test_completion_summary_counts_unrun_units_even_after_failure(self):
        run=self.manual_run();ex=run.executions.get()
        ex=save_step(ex.id,self.a,{'revision':ex.revision,'step_id':'connect','status':'FAILED','actual':'Offline'})
        url=f'/api/v1/runs/{run.id}/completion/'
        result=self.client.get(url)
        self.assertEqual(result.status_code,200)
        self.assertEqual(result.data,{'cases':1,'missing_required_steps':1,'incomplete_cases':1,'empty_cases':0,'incomplete':True})
        response=self.client.post(f'/api/v1/runs/{run.id}/transition/',{'state':'completed','reason':'Stopped after connection failure'},format='json')
        self.assertEqual(response.status_code,200)
        ex.refresh_from_db();self.assertEqual(ex.status,'FAILED');self.assertNotIn('navigate',ex.results)
        run.refresh_from_db();self.assertEqual(run.reason,'Stopped after connection failure')
        self.client.force_authenticate(self.outsider)
        self.assertEqual(self.client.get(url).status_code,404)

    def test_completion_summary_latest_attempt_parameters_optional_and_empty(self):
        run=self.manual_run();first=run.executions.get()
        first.snapshot['parameters']={'browser':'A'};first.save()
        second=Execution.objects.create(run=run,case=first.case,version=first.version,assignee=self.a,
            attempt=2,snapshot={**copy.deepcopy(first.snapshot),'steps':first.snapshot['steps']+[{'id':'optional','required':False}]},
            results={'connect':{'status':'PASSED'},'navigate':{'status':'PASSED'}},status='PASSED')
        other=Execution.objects.create(run=run,case=first.case,version=first.version,assignee=self.a,
            snapshot={**copy.deepcopy(first.snapshot),'parameters':{'browser':'B'}})
        url=f'/api/v1/runs/{run.id}/completion/'
        self.assertEqual(self.client.get(url).data,{'cases':2,'missing_required_steps':2,'incomplete_cases':1,'empty_cases':0,'incomplete':True})
        other.snapshot['steps']=[];other.save()
        self.assertEqual(self.client.get(url).data,{'cases':2,'missing_required_steps':0,'incomplete_cases':1,'empty_cases':1,'incomplete':True})

    def test_last_owner_cannot_be_demoted(self):
        response=self.client.post(f'/api/v1/projects/{self.p.id}/members/',{'username':self.a.username,'role':'viewer'},format='json')
        self.assertEqual(response.status_code,400)

    @override_settings(EMAIL_BACKEND='django.core.mail.backends.locmem.EmailBackend', TMS_EMAIL_ENABLED=True)
    def test_password_recovery_link_is_single_use(self):
        from django.core import mail
        from urllib.parse import urlsplit,parse_qs
        self.a.email='author@example.test';self.a.save()
        self.assertEqual(self.client.post('/api/v1/password-reset/',{'email':self.a.email},format='json').status_code,200)
        query=parse_qs(urlsplit(mail.outbox[-1].body).query)
        data={'uid':query['reset'][0],'token':query['token'][0],'password':'Replaced-secure-298!'}
        self.assertEqual(self.client.post('/api/v1/password-reset/',data,format='json').status_code,200)
        self.assertEqual(self.client.post('/api/v1/password-reset/',data,format='json').status_code,400)
        self.a.refresh_from_db();self.assertTrue(self.a.check_password(data['password']))

    def test_import_auth_failure_and_recovery_queue(self):
        from .tasks import process_import,reconcile
        from .gitlab import encrypt
        from urllib.error import HTTPError
        from datetime import timedelta
        credential=Credential.objects.create(owner=self.a,name='GitLab',base_url='https://gitlab.example.com',ciphertext=encrypt('test-only'))
        connection=Connection.objects.create(project=self.p,credential=credential,remote_project=90001,consent_by=self.a,webhook_hash='test')
        job=ImportJob.objects.create(project=self.p,author=self.a,connection=connection,remote_job=7)
        with patch('tms.tasks.GitLab') as client:
            client.return_value.json.side_effect=HTTPError('https://gitlab.example.com',401,'Unauthorized',{},None)
            process_import(str(job.id))
        job.refresh_from_db();credential.refresh_from_db();self.assertEqual(job.state,'error');self.assertEqual(credential.state,'invalid')
        self.assertNotIn('test-only',job.error);self.assertEqual(Notification.objects.filter(project=self.p,text__contains='недействителен').count(),3)
        ImportJob.objects.filter(pk=job.id).update(state='running',updated_at=timezone.now()-timedelta(minutes=31))
        with patch('tms.tasks.process_import.delay') as dispatch,patch('tms.tasks.reconcile_connection.delay'):
            reconcile();dispatch.assert_called_with(str(job.id))
        job.refresh_from_db();self.assertEqual(job.state,'queued')

    def test_component_explorer_latest_versions_subtrees_and_tasks(self):
        root=Component.objects.create(project=self.p,name='Backend');child=Component.objects.create(project=self.p,parent=root,name='Feeder')
        card={'provider':'jira','external_id':'QA-1','url':'https://tracker.example/QA-1'}
        v=create_case(self.p,self.a,{'title':'Alpha','components':[str(child.id)],'payload':{**copy.deepcopy(self.payload),'links':[card]}})
        version_action(v.id,self.a,'submit');version_action(v.id,self.b,'approve')
        AutomationBinding.objects.create(project=self.p,automation_id='a',version=v,step_ids=['connect','navigate'])
        other=create_case(self.p,self.a,{'title':'Zulu','payload':copy.deepcopy(self.payload)})
        catalog=self.client.get(f'/api/v1/catalog/?project={self.p.id}').data
        self.assertEqual(catalog['total'],2);self.assertEqual(catalog['unassigned'],1);self.assertEqual(catalog['tasks'][0]['count'],1)
        self.assertEqual(next(c['count'] for c in catalog['components'] if c['id']==root.id),1)
        url=f'/api/v1/versions/?project={self.p.id}&latest=1&ordering=title'
        rows=self.client.get(url).data['results'];self.assertEqual([r['title'] for r in rows],['Alpha','Zulu']);self.assertEqual(rows[0]['automation_state'],'automated')
        rows=self.client.get(url+f'&component={root.id}&subtree=1').data['results'];self.assertEqual(len(rows),1)
        from urllib.parse import quote
        self.assertEqual(self.client.get(url+'&task='+quote(card['url'])).data['count'],1)
        draft=version_action(v.id,self.a,'clone');change_version(draft.id,self.a,{'revision':draft.revision,'title':'Updated','components':[]})
        self.assertEqual(self.client.get(url+f'&component={root.id}&subtree=1').data['count'],0)
        self.assertEqual(self.client.get(url).data['count'],2)
        self.assertEqual(self.client.get(url).data['results'][0]['automation_state'],'stale')
        self.client.force_authenticate(self.outsider)
        self.assertEqual(self.client.get(f'/api/v1/catalog/?project={self.p.id}').status_code,403)

    def test_dashboard_counts_runs_and_project_isolation(self):
        run=self.manual_run();ex=run.executions.get();save_step(ex.id,self.a,{'revision':1,'step_id':'connect','status':'FAILED','actual':'Observed failure'})
        foreign=Project.objects.create(name='Private',key='PRIV')
        Run.objects.create(project=foreign,author=self.outsider,name='Hidden')
        response=self.client.get('/api/v1/dashboard/');self.assertEqual(response.status_code,200)
        self.assertEqual(len(response.data['projects']),1);self.assertEqual(len(response.data['runs']),1)
        self.assertEqual(response.data['results']['FAILED'],1)
        self.assertEqual(self.client.get(f'/api/v1/dashboard/?project={foreign.id}').status_code,404)
        self.client.force_authenticate(self.outsider);self.assertEqual(self.client.get('/api/v1/dashboard/').data['projects'],[])

    def test_folder_can_hold_ten_independent_manual_cases(self):
        parent=Component.objects.create(project=self.p,name='Backend');sibling=Component.objects.create(project=self.p,parent=parent,name='Feeder')
        response=self.client.post('/api/v1/components/',{'project':str(self.p.id),'parent':str(parent.id),'name':'Manual checks'},format='json');self.assertEqual(response.status_code,201)
        folder=response.data['id']
        for number in range(10):
            create_case(self.p,self.a,{'title':f'Manual {number:02}','components':[folder],'payload':copy.deepcopy(self.payload)})
        response=self.client.get(f'/api/v1/versions/?project={self.p.id}&component={folder}&latest=1&subtree=1&ordering=title')
        self.assertEqual(response.data['count'],10);self.assertEqual(len({r['case'] for r in response.data['results']}),10)
        self.assertTrue(all(r['automation_state']=='manual' and r['state']=='draft' for r in response.data['results']))
        self.assertEqual(self.client.get(f'/api/v1/versions/?component={sibling.id}&latest=1&subtree=1').data['count'],0)

    def test_parent_controller_and_job_retry_identity(self):
        def archive(job_id,dispatch=False):
            path=Path(self.tmp.name)/f'legacy-{job_id}-{dispatch}.zip'
            meta={'pipeline_id':42,'job_id':job_id,'suites':[{'name':'api','cases':[{'nodeid':'test_snmp','status':'FAIL','seconds':1}]}]}
            with zipfile.ZipFile(path,'w') as z:
                z.writestr('nightly-results/run.json',json.dumps(meta))
                if dispatch:z.writestr('nightly-results/dispatch.json',json.dumps({'parent_pipeline':40,'parent_job':41,'child_pipeline':42}))
            return path
        parent=ImportJob.objects.create(project=self.p,author=self.a,remote_job=41)
        controller=ImportJob.objects.create(project=self.p,author=self.a,remote_job=43)
        run=import_bundle(parent,archive(43,True));same=import_bundle(controller,archive(43))
        self.assertEqual(run.id,same.id);self.assertEqual(run.executions.count(),1)
        retry=ImportJob.objects.create(project=self.p,author=self.a,remote_job=44)
        import_bundle(retry,archive(44));self.assertEqual(run.executions.count(),2)
        self.assertEqual(list(run.executions.order_by('attempt').values_list('attempt',flat=True)),[1,2])
        run.refresh_from_db();self.assertEqual(run.metadata['dispatch']['parent_pipeline'],40)

class PytestContract(TestCase):
    def test_actual_pytest_phases_steps_subprocess_and_attachments(self):
        with tempfile.TemporaryDirectory() as temp:
            root=Path(temp)
            (root/'test_contract.py').write_text('''import pytest,subprocess,sys
from tms_pytest import step,attach,subprocess_env
@pytest.mark.tms("pass-with-steps")
def test_pass(tmp_path):
    with step("manual-1") as s:s["actual"]="Observed"
    file=tmp_path/"proof.txt";file.write_text("evidence");attach(file,"manual-1")
    subprocess.run([sys.executable,"-c","from tms_pytest import step;\\nwith step('manual-2'): pass"],env=subprocess_env(),check=True)
def test_fail():assert False
@pytest.mark.skip(reason="unsupported")
def test_skip():pass
@pytest.mark.xfail(reason="known")
def test_xfail():assert False
@pytest.mark.xfail(reason="resolved")
def test_xpass():pass
@pytest.mark.xfail(reason="resolved strict",strict=True)
def test_xpass_strict():pass
@pytest.fixture
def bad_setup():raise RuntimeError("setup failed")
def test_setup(bad_setup):pass
@pytest.fixture
def bad_teardown():
    yield
    raise RuntimeError("teardown failed")
def test_teardown(bad_teardown):pass
@pytest.mark.parametrize("n",[1,2])
@pytest.mark.tms("parameterized")
def test_params(n):assert n>0
''')
            result=subprocess.run([sys.executable,'-m','pytest','-p','tms_pytest.plugin','--confcutdir',temp,'--tms-output',str(root/'results'),str(root/'test_contract.py'),'-q'],capture_output=True,text=True)
            self.assertEqual(result.returncode,1,result.stdout+result.stderr)
            with zipfile.ZipFile(root/'results/tms-main.zip') as z:
                records=json.loads(z.read('results.json'));manifest=json.loads(z.read('tms-manifest.json'))
                statuses=[r['status'] for r in records]
                for status in ['passed','failed','skipped','xfailed','xpassed','error']:self.assertIn(status,statuses)
                strict=next(r for r in records if r['nodeid'].endswith('test_xpass_strict'))
                self.assertEqual(strict['status'],'xpassed');self.assertTrue(any(p.get('strict_xpass') and p['outcome']=='failed' for p in strict['phases']))
                passed=next(r for r in records if r['automation_id']=='pass-with-steps')
                self.assertEqual({s['step_id'] for s in passed['steps']},{'manual-1','manual-2'})
                self.assertEqual(len([f for f in manifest['files'] if f.get('kind')=='attachment']),1)
                self.assertEqual(len([r for r in records if r['automation_id']=='parameterized']),2)
