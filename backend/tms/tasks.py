from tms.presentation import msg
import hashlib
import json
import pathlib
import tempfile
import urllib.parse
from datetime import timedelta
from celery import shared_task
from django.core.files import File
from django.db import transaction
from django.utils import timezone
from .models import Connection,ImportJob,Membership,Run,WebhookEvent,CatalogSnapshot
from .gitlab import GitLab
from .bundles import import_bundle,unpack,file_hash
from .domain import notify
from .evidence import full_manifest,download_full
from .exporting import generate_export
from .observability import emit

def enabled(conn):
    return conn.enabled and conn.credential.owner.is_active and conn.credential.state not in ['revoked','invalid'] and Membership.objects.filter(project=conn.project,user=conn.credential.owner,role__in=['owner','editor']).exists()

def enqueue(task,*args):
    """PostgreSQL owns pending work; broker failure must not lose acceptance."""
    try:
        task.delay(*args)
        return True
    except Exception as exc:
        emit('queue.publish_failed', exception=exc, task_name=task.name)
        return False

@shared_task
def process_import(job_id):
    with transaction.atomic():
        job=ImportJob.objects.select_for_update(of=('self',)).select_related('connection__credential__owner','project','author').get(pk=job_id)
        if job.state in ['completed','running']:return
        if job.connection_id and not enabled(job.connection):return
        job.state='running';job.attempts+=1;job.save()
    try:
        if job.connection_id:
            conn=job.connection
            if not enabled(conn):raise ValueError(msg('diagnostic.717e39d2fa95'))
            client=GitLab(conn.credential)
            remote=client.json(f'/projects/{conn.remote_project}/jobs/{job.remote_job}')
            if remote.get('status') not in ['success','failed','canceled','skipped']:raise ValueError(msg('diagnostic.637d4817b404'))
            if remote['id']!=job.remote_job:raise ValueError(msg('diagnostic.1df72edf4acb'))
            job.metadata={'ci_status':remote['status'],'pipeline_id':remote['pipeline']['id'],'job_id':remote['id'],'sha':remote.get('commit',{}).get('id'),'url':remote.get('web_url'),
                'job_name':remote.get('name',''),'ref':remote.get('ref',''),'started_at':remote.get('started_at'),'finished_at':remote.get('finished_at')};job.save()
            with tempfile.TemporaryDirectory() as temp:
                path=pathlib.Path(temp)/'artifact.zip'
                client.download(f'/projects/{conn.remote_project}/jobs/{job.remote_job}/artifacts',path)
                # Verify and preserve the downloaded archive before parsing.
                with path.open('rb') as f:job.source.save(f'{job.id}.zip',File(f))
        if not job.source:raise ValueError(msg('diagnostic.0ad45f23c674'))
        import_bundle(job,job.source.path,mark_complete=False)
        if job.connection_id:
            with tempfile.TemporaryDirectory() as temp:
                manifest=full_manifest(job.source.path,pathlib.Path(temp)/'compact')
                if manifest:
                    job.state='running';job.save()
                    target=download_full(client,conn,manifest,temp)
                    with target.open('rb') as stream:job.full_archive.save(f'{job.id}.zip',File(stream))
                    # Full evidence adds source results, never replaces recorded verdicts.
                    import_bundle(job,target,mark_complete=False)
                    job.checksum=file_hash(job.source.path);job.metadata['evidence_sha256']=manifest['archive_sha256'];job.metadata['evidence_complete']=True
                    job.save()
                elif job.run.metadata.get('legacy'):
                    # Older reports may include all evidence directly in artifacts.
                    job.metadata['evidence_complete']='legacy_artifact_only';job.save()
        job.state='completed';job.error='';job.save()
        emit('import.completed', job_id=str(job.id), project_id=str(job.project_id), run_id=str(job.run_id))
    except Exception as exc:
        emit('import.failed', exception=exc, job_id=str(job.id), project_id=str(job.project_id))
        # Do not include remote headers, response bodies or credentials in errors.
        if job.connection_id and getattr(exc,'code',None)==401:
            credential=job.connection.credential;credential.state='invalid';credential.save(update_fields=['state'])
            notify(job.project,msg('server.f1f309ec666a'),f'invalid-credential:{credential.id}')
        job.state='error';job.error=msg('server.1e430c78bd6b', p0=type(exc).__name__);job.save()
        if not job.run_id and job.metadata.get('pipeline_id'):
            job.run,_=Run.objects.get_or_create(project=job.project,external_key=f'{job.connection_id}:pipeline:{job.metadata["pipeline_id"]}',defaults={'author':job.author,'name':msg('server.91057553c3d3', p0=job.remote_job),'kind':'auto','state':'incomplete','reason':msg('server.cd554663a4e8'),'metadata':{'ci':job.metadata,'delivery':'error'}})
            job.save()
        notify(job.project,job.error,f'import-error:{job.id}')

@shared_task
def reconcile_connection(connection_id):
    conn=Connection.objects.select_related('credential__owner','project').get(pk=connection_id)
    if not enabled(conn):
        notify(conn.project,msg('server.c6a481901422'),f'connection-disabled:{conn.id}')
        return
    try:
        client=GitLab(conn.credential)
        started=timezone.now()
        # Overlap makes cursor safe against delayed delivery and queue restarts.
        since=(conn.cursor or timezone.now()-timedelta(days=2))-timedelta(minutes=10)
        page=1
        while page<=100:
            pipelines=client.json(f'/projects/{conn.remote_project}/pipelines?updated_after={urllib.parse.quote(since.isoformat())}&per_page=100&page={page}')
            if not pipelines:break
            for pipeline in pipelines:
                if conn.branches and pipeline.get('ref') not in conn.branches:continue
                # A finished job can belong to a pipeline waiting for another
                # job/manual gate. The job API, not the pipeline status, decides.
                jp=1
                while True:
                    jobs=client.json(f'/projects/{conn.remote_project}/pipelines/{pipeline["id"]}/jobs?include_retried=true&per_page=100&page={jp}')
                    for remote in jobs:
                        # Custom CI job names can be configured per connection.
                        names=conn.job_names or ['run:python','nightly:python','manual:python']
                        if remote.get('name') not in names:continue
                        if remote.get('status') not in ['success','failed','canceled','skipped']:continue
                        job,_=ImportJob.objects.get_or_create(connection=conn,remote_job=remote['id'],defaults={'project':conn.project,'author':conn.credential.owner})
                        retry_due=job.state=='error' and job.updated_at<=timezone.now()-timedelta(minutes=10)
                        if (job.state=='queued' or retry_due) and job.attempts<5:enqueue(process_import,str(job.id))
                    if len(jobs)<100:break
                    jp+=1
            if len(pipelines)<100:break
            page+=1
        if page>100:raise ValueError(msg('diagnostic.ea4369ac2ba8'))
        conn.cursor=started;conn.save(update_fields=['cursor'])
        WebhookEvent.objects.filter(connection=conn,processed_at__isnull=True,created_at__lte=started).update(processed_at=timezone.now())
    except Exception as exc:
        emit('reconcile.failed', exception=exc, project_id=str(conn.project_id))
        notify(conn.project,msg('server.a428e140b0b1'),f'connection-error:{conn.id}:{timezone.now().date()}')

@shared_task
def reconcile():
    from django.conf import settings
    if not settings.TMS_RECONCILE_ENABLED:return
    from .source_catalog import scan_source
    CatalogSnapshot.objects.filter(state='running',updated_at__lt=timezone.now()-timedelta(minutes=30)).update(state='queued')
    for snapshot in CatalogSnapshot.objects.filter(state='queued').order_by('created_at')[:100]:enqueue(scan_source,str(snapshot.id))
    ImportJob.objects.filter(state='running',updated_at__lt=timezone.now()-timedelta(minutes=30)).update(state='queued')
    # Retry persisted failures independently of the moving GitLab time window.
    # Authentication/consent failures retain work without consuming attempts.
    from django.db.models import Q
    pending=Q(state='queued') | Q(state='error',updated_at__lt=timezone.now()-timedelta(minutes=10))
    for job in ImportJob.objects.filter(pending,attempts__lt=5).order_by('updated_at')[:100]:enqueue(process_import,str(job.id))
    for conn in Connection.objects.filter(enabled=True):enqueue(reconcile_connection,str(conn.id))
    from django.conf import settings
    if settings.TMS_EMAIL_ENABLED:deliver_notifications.delay()

@shared_task
def deliver_notifications():
    from django.conf import settings
    from django.core.mail import send_mail
    from .models import Notification
    if not settings.TMS_EMAIL_ENABLED:return
    for notification in Notification.objects.filter(emailed_at__isnull=True,email_attempts__lt=5,user__is_active=True).exclude(user__email='').select_related('user','project')[:50]:
        if not Membership.objects.filter(user=notification.user,project=notification.project).exists():continue
        notification.email_attempts+=1;notification.save(update_fields=['email_attempts'])
        try:
            send_mail(f'TMS: {notification.project.name}',notification.text+'\n'+settings.TMS_PUBLIC_URL,settings.DEFAULT_FROM_EMAIL,[notification.user.email])
            notification.emailed_at=timezone.now();notification.save(update_fields=['emailed_at'])
        except Exception:pass
