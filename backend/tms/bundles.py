from tms.presentation import msg
"""Read-only bundle import. Never execute or render uploaded HTML."""
import hashlib
import json
import pathlib
import tempfile
import zipfile
import xml.etree.ElementTree as ET
from django.core.files import File
from django.db import transaction
from django.utils import timezone
from .models import *
from .domain import notify, audit, aggregate_steps

MAX_BYTES=2*1024**3

def unpack(path,directory):
    with zipfile.ZipFile(path) as archive:
        total=0;names=set()
        for entry in archive.infolist():
            name=entry.filename
            parts=pathlib.PurePosixPath(name)
            total+=entry.file_size
            if '\\' in name or parts.is_absolute() or '..' in parts.parts or ':' in name or name in names or (entry.external_attr>>16)&0o170000==0o120000:
                raise ValueError(msg('diagnostic.72080d4ebbfc'))
            if total>MAX_BYTES or len(names)>20000:raise ValueError(msg('diagnostic.84a1dc793fe3'))
            names.add(name)
        archive.extractall(directory)

def file_hash(path):
    digest=hashlib.sha256()
    with open(path,'rb') as f:
        while chunk:=f.read(1024*1024):digest.update(chunk)
    return digest.hexdigest()

def legacy(directory,job):
    """Keep source verdicts; absence of step IDs is explicit, never inferred."""
    runs=list(pathlib.Path(directory).rglob('run.json'))
    meta=json.loads(runs[0].read_text()) if runs else {}
    dispatch_files=list(pathlib.Path(directory).rglob('dispatch.json'))
    dispatch=json.loads(dispatch_files[0].read_text()) if dispatch_files else {}
    records=[{**r,'suite':suite.get('name','')} for suite in meta.get('suites',[]) for r in suite.get('cases',[])]
    if not records:
        for path in pathlib.Path(directory).rglob('results.jsonl'):
            for line in path.read_text().splitlines():
                if line.strip():records.append(json.loads(line))
    if not records:
        for path in pathlib.Path(directory).rglob('junit.xml'):
            raw=path.read_bytes()
            if b'<!DOCTYPE' in raw.upper() or b'<!ENTITY' in raw.upper():raise ValueError(msg('diagnostic.ae3fd9ac278d'))
            for index,node in enumerate(ET.fromstring(raw).iter('testcase')):
                outcome='passed'
                if node.find('failure') is not None:outcome='failed'
                elif node.find('error') is not None:outcome='error'
                elif node.find('skipped') is not None:outcome='skipped'
                records.append({'nodeid':node.get('classname','')+'::'+node.get('name',''),'outcome':outcome,'duration':node.get('time',0),'source':str(path.relative_to(directory)),'index':index})
    controller=meta.get('controller_pipeline_id') or meta.get('pipeline_id') or dispatch.get('child_pipeline')
    identity=f'pipeline:{controller}' if controller else f'archive:{job.checksum}'
    attempt=meta.get('job_id') or job.remote_job or 'legacy'
    name=meta.get('name') or f'GitLab · {job.metadata.get("job_name", "CI")} · #{controller or job.metadata.get("pipeline_id", "?")}'
    return {'schema':1,'run':{'id':identity,'name':name,'tests_sha':meta.get('test_revision',''),'metadata':meta,'dispatch':dispatch,'legacy':True},'results':[{'id':f'{attempt}:{r.get("suite", "")}:{r.get("test_id") or r.get("nodeid",index)}','automation_id':r.get('nodeid',''),'nodeid':r.get('nodeid',''),'parameters':{'suite':r.get('suite',''),**r.get('parameters',{})},'status':r.get('status',r.get('outcome','unknown')),'raw':r,'duration':r.get('duration',r.get('seconds',0)),'case_key':r.get('case'),'steps':[]} for index,r in enumerate(records)],'files':[]}

def verified_manifest(directory,job):
    manifests=list(pathlib.Path(directory).rglob('tms-manifest.json'))
    if not manifests:return legacy(directory,job),pathlib.Path(directory)
    if len(manifests)!=1:raise ValueError(msg('diagnostic.8edb72969a39'))
    root=manifests[0].parent
    manifest=json.loads(manifests[0].read_text())
    if manifest.get('schema')!=1:raise ValueError(msg('diagnostic.a7e6ef06c8da'))
    listed=set()
    for item in manifest.get('files',[]):
        path=root/item['path']
        if not path.resolve().is_relative_to(root.resolve()) or not path.is_file():raise ValueError(msg('diagnostic.233cd7d3c508'))
        if item['path'] in listed:raise ValueError(msg('diagnostic.1326b0b13ab9'))
        listed.add(item['path'])
        if path.stat().st_size!=item['size'] or file_hash(path)!=item['sha256']:raise ValueError(msg('diagnostic.d0a83db25acb'))
    results_path=manifest.get('results','results.json')
    if results_path not in listed:raise ValueError(msg('diagnostic.0c99b63d1b89'))
    manifest['results']=json.loads((root/results_path).read_text())
    if not isinstance(manifest['results'],list):raise ValueError(msg('diagnostic.d67b54a7aebd'))
    if not manifest.get('run',{}).get('id'):raise ValueError(msg('diagnostic.84d4ba4e01e1'))
    ids=[str(r.get('id','')) for r in manifest['results']]
    if len(ids)!=len(set(ids)) or '' in ids:raise ValueError(msg('diagnostic.31e51f5cf1cf'))
    # Controller diagnostics accompany the checksum-verified test files in the
    # retained GitLab archive. They explain infrastructure, never replace results.
    report=root.parent/'run.json'
    if root.name=='atlas-import' and report.is_file():
        if report.stat().st_size>16*1024*1024:raise ValueError(msg('diagnostic.3ed51719555b'))
        meta=json.loads(report.read_text());info=manifest['run']
        pairs=[('run_id','id'),('test_revision','sha'),('pipeline_id','pipeline_id'),('job_id','job_id')]
        if any(not meta.get(a) or str(meta[a])!=str(info.get(b,'')) for a,b in pairs):
            raise ValueError(msg('diagnostic.7f95b00ded11'))
        info['controller_report']={k:meta[k] for k in ('infrastructure','cleanup','status','reason','error_type','test_branch','controller_revision') if k in meta}
        selection=meta.get('selection',{})
        if isinstance(selection,dict):
            url=selection.get('upstream_pipeline_url','')
            if isinstance(url,str) and url.startswith(('https://','http://')):
                info['controller_report']['upstream_pipeline_url']=url
    return manifest,root

STATUS={'pass':'PASSED','passed':'PASSED','ok':'PASSED','fail':'FAILED','failed':'FAILED','error':'ERROR','broken':'ERROR','skip':'SKIPPED','skipped':'SKIPPED','blocked':'BLOCKED','not_run':'NOT_RUN','xfailed':'XFAIL','xpassed':'XPASS'}

def import_bundle(job,path,*,mark_complete=True):
    digest=file_hash(path)
    job.checksum=digest
    with tempfile.TemporaryDirectory() as temp:
        unpack(path,temp)
        manifest,root=verified_manifest(temp,job)
        info=manifest['run'];external=str(info['id'])
        from .result_identity import candidate, exact_version, receive_catalogs
        receive_catalogs(job,info,manifest,root)
        if job.connection_id:external=f'{job.connection_id}:{external}'
        with transaction.atomic():
            Project.objects.select_for_update().get(pk=job.project_id)
            run,_=Run.objects.get_or_create(project=job.project,external_key=external,defaults={'name':info.get('name',msg('server.da1b43520511')),'kind':'auto','author':job.author,'state':'completed','metadata':info,'completed_at':timezone.now()})
            sources=run.metadata.get('deliveries',[])
            if job.metadata not in sources:sources.append(job.metadata)
            if not info.get('dispatch') and run.metadata.get('dispatch'):info['dispatch']=run.metadata['dispatch']
            run.metadata={**run.metadata,**info,'deliveries':sources}
            for rec in manifest['results']:
                ex_key=str(rec['id'])
                existing=run.executions.filter(external_key=ex_key).first()
                if existing:
                    if existing.raw!=rec:raise ValueError(msg('diagnostic.2c575026b016'))
                    continue
                binding=AutomationBinding.objects.filter(project=job.project,automation_id=rec.get('automation_id','')).select_related('version__case').first()
                catalog_test=candidate(job,info,rec)
                version=None
                if rec.get('version_id'):
                    try:version_uuid=__import__('uuid').UUID(str(rec['version_id']))
                    except ValueError:version_uuid=None
                    version=CaseVersion.objects.filter(id=version_uuid,case__project=job.project,state='approved').select_related('case').first()
                    if version and rec.get('case_id') and str(version.case_id)!=str(rec['case_id']):raise ValueError(msg('diagnostic.60ce762ace5a'))
                elif binding and info.get('legacy'):
                    # Legacy has no exact version evidence: retain as unmatched.
                    version=None
                elif catalog_test and not catalog_test.linked_version_id:
                    version=exact_version(catalog_test,info)
                from .case_templates import effective_template
                snapshot={**version.payload,'template_snapshot':effective_template(version),'title':version.title,'key':version.case.key,'version':version.number} if version else {'title':str(rec.get('title') or rec.get('raw',{}).get('title') or rec.get('automation_id',ex_key))[:1000],'steps':[],'unmatched':True}
                mapped={};known={s['id'] for s in snapshot.get('steps',[])}
                for step in rec.get('steps',[]):
                    sid=step.get('step_id')
                    if sid in known:mapped[sid]={'status':STATUS.get(str(step.get('status','')).lower(),'NOT_RUN'),'actual':step.get('actual',''),'error':step.get('error','')}
                status=STATUS.get(str(rec.get('status','')).lower(),'NOT_RUN')
                if version and version.state!='catalog' and status=='PASSED':status=aggregate_steps(snapshot.get('steps',[]),mapped)
                if rec.get('raw',{}).get('wasxfail'):status='XFAIL' if status=='SKIPPED' else 'XPASS'
                previous=run.executions.filter(automation_id=rec.get('automation_id',''),raw__nodeid=rec.get('nodeid'),raw__parameters=rec.get('parameters',{})).order_by('-attempt').first() if rec.get('nodeid') else None
                attempt=max(1,int(rec.get('attempt',1)),previous.attempt+1 if previous else 1)
                case=version.case if version else (catalog_test.linked_version.case if catalog_test.linked_version_id else catalog_test.case) if catalog_test else None
                snapshot['parameters']=rec.get('parameters',{})
                if catalog_test and not version:snapshot.update(title=catalog_test.data.get('title',snapshot['title']),key=case.key,version_unknown=True)
                if catalog_test:snapshot['catalog_identity']={'source':str(catalog_test.source_id),'automation_id':catalog_test.automation_id,'catalog_commit':catalog_test.commit}
                ex=Execution.objects.create(run=run,case=case,version=version,snapshot=snapshot,results=mapped,status=status,attempt=attempt,automation_id=rec.get('automation_id',''),external_key=ex_key,raw=rec,duration=float(rec.get('duration') or 0))
                if status in ['FAILED','ERROR']:notify(job.project,msg('server.c0d2ad8f1275', p0=snapshot['title']),f'auto-fail:{ex.id}')
            planned=info.get('planned',[])
            reported=set(run.executions.values_list('automation_id',flat=True))
            nodes=set(run.executions.values_list('raw__nodeid',flat=True))
            if not run.executions.exists() or any((x.get('nodeid') not in nodes if isinstance(x,dict) else x not in reported) for x in planned) or info.get('exit_code',0) not in [0,1]:
                run.state='incomplete';run.reason=msg('server.0966246d578a');run.save()
                notify(job.project,run.reason,f'incomplete:{run.id}')
            else:run.state='completed';run.reason=''
            run.save()
            job.run=run;job.checksum=digest;job.save()
            audit(job.author,job.project,'import.complete',job.id,{'run':str(run.id),'sha256':digest})
        # Archive is retained as a protected ImportJob.source. Individual evidence is copied too.
        for item in manifest.get('files',[]):
            if item.get('kind')!='attachment':continue
            ex=run.executions.filter(external_key=str(item.get('result_id',''))).first()
            if not ex:continue
            if Attachment.objects.filter(execution=ex,sha256=item['sha256'],name=item['path']).exists():continue
            with (root/item['path']).open('rb') as f:
                obj=Attachment(project=job.project,execution=ex,step_id=item.get('step_id',''),name=item['path'],sha256=item['sha256'],size=item['size'],author=job.author)
                obj.file.save(str(__import__('uuid').uuid4()),File(f),save=True)
        # Completion includes evidence persistence, not only database results.
        # The GitLab worker may still have a full evidence package to retrieve.
        if mark_complete:
            job.state='completed';job.error='';job.save()
        return run
