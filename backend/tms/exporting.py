from tms.presentation import msg
from .observability import emit
import csv,html,json,tempfile
from pathlib import Path
from celery import shared_task
from django.core.files import File
from django.db import transaction, connection
from .models import ExportJob,Execution,Run,Attachment
from .domain import access,selected_versions

@shared_task
def generate_export(job_id):
    job=ExportJob.objects.select_related('project','author').get(pk=job_id)
    if not ExportJob.objects.filter(pk=job_id,state__in=['queued','error']).update(state='running',error=''):return
    try:
        if not job.author.is_active:raise ValueError(msg('diagnostic.6966412087ef'))
        access(job.author,job.project)
        job.state='running'
        if job.format=='xlsx':
            from .run_reports import write_report
            with tempfile.TemporaryDirectory() as temp:
                path=Path(temp)/'report.xlsx'
                with transaction.atomic():
                    # Every sheet sees the same execution results even during active runs.
                    with connection.cursor() as cursor:
                        cursor.execute('SET TRANSACTION ISOLATION LEVEL REPEATABLE READ')
                    write_report(job,path)
                job.author.refresh_from_db()
                if not job.author.is_active:raise ValueError(msg('diagnostic.6966412087ef'))
                access(job.author,job.project)
                with path.open('rb') as stream:job.file.save(f'{job.id}.xlsx',File(stream))
            job.state='completed';job.save()
            from .domain import notify
            notify(job.project,msg('server.015a118422e4'),f'export:{job.id}',[job.author_id])
            return
        if job.format == 'html' and job.options.get('run'):
            from .html_reports import write_html_report
            with tempfile.TemporaryDirectory() as temp:
                path = Path(temp) / 'report.html'
                owns_transaction = not connection.in_atomic_block
                with transaction.atomic(), path.open('w', encoding='utf-8') as out:
                    if owns_transaction:
                        with connection.cursor() as cursor:
                            cursor.execute('SET TRANSACTION ISOLATION LEVEL REPEATABLE READ')
                    write_html_report(job, out)
                with path.open('rb') as stream:
                    job.file.save(f'{job.id}.html', File(stream), save=False)
            job.state = 'completed'
            job.save()
            return
        if job.options.get('run'):
            run=Run.objects.get(pk=job.options['run'],project=job.project)
            def records():
                for ex in run.executions.iterator(chunk_size=200):
                    yield {'id':str(ex.id),'key':ex.snapshot.get('key',''),'title':ex.snapshot.get('title',''),'version_id':str(ex.version_id),'status':ex.status,'attempt':ex.attempt,'steps':[{'step':s,'result':ex.results.get(s['id'],{'status':'NOT_RUN'})} for s in ex.snapshot.get('steps',[])],'evidence':[f'/api/v1/attachments/{a}/download/' for a in Attachment.objects.filter(execution=ex).values_list('id',flat=True)]}
        else:
            def records():
                for v in selected_versions(job.project,job.options.get('selection',{})):
                    yield {'id':str(v.case_id),'key':v.case.key,'version_id':str(v.id),'title':v.title,'payload':v.payload}
        with tempfile.TemporaryDirectory() as temp:
            path=Path(temp)/('report.'+job.format)
            with path.open('w',encoding='utf-8-sig' if job.format=='csv' else 'utf-8',newline='') as out:
                if job.format=='json':
                    out.write('{"schema":1,"items":[')
                    for i,row in enumerate(records()):out.write((',' if i else '')+json.dumps(row,ensure_ascii=False))
                    out.write(']}')
                elif job.format=='csv':
                    writer=None
                    for row in records():
                        if writer is None:writer=csv.DictWriter(out,fieldnames=list(row));writer.writeheader()
                        safe={k:json.dumps(v,ensure_ascii=False) if isinstance(v,(list,dict)) else str(v) for k,v in row.items()}
                        writer.writerow({k:"'"+v if v.startswith(('=','+','-','@')) else v for k,v in safe.items()})
                elif job.format=='html':
                    out.write(msg('server.2a7b94788a2e'))
                    for row in records():
                        out.write('<article><h2>'+html.escape(row['key']+' '+row['title'])+'</h2><p>'+html.escape(str(row.get('status',''))+' / version '+row['version_id'])+'</p>')
                        if row.get('steps'):
                            out.write(msg('server.43c95f7e0a4d'))
                            for item in row['steps']:
                                out.write('<tr>'+''.join('<td>'+html.escape(str(v))+'</td>' for v in [item['step']['action'],item['step'].get('expected',''),item['result'].get('actual',''),item['result']['status']])+'</tr>')
                            out.write('</table>')
                        for link in row.get('evidence',[]):out.write(msg('server.95773dc1cfd5')+html.escape(link)+'</p>')
                        out.write('</article>')
                    out.write('</html>')
                else:raise ValueError(msg('diagnostic.b14c1c9817d0'))
            with path.open('rb') as stream:job.file.save(f'{job.id}.{job.format}',File(stream))
        job.state='completed';job.save()
    except Exception as exc:
        emit('export.failed', exception=exc, job_id=str(job.id), project_id=str(job.project_id))
        job.state='error';job.error=msg('server.1de73566f129', p0=type(exc).__name__);job.save()
