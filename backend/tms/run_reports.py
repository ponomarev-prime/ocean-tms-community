from tms.presentation import msg
"""Project-scoped, historical run reports. No CI secrets or credentials are read."""
import json
import re
from collections import Counter
from urllib.parse import urlencode
from django.conf import settings
from django.contrib.auth import get_user_model
from django.core.exceptions import ValidationError as ModelValidationError
from django.db.models import Count, Func, IntegerField, Sum
from django.utils import timezone
from rest_framework.exceptions import ValidationError
from .models import Attachment, Component, DeliveryComponent, Execution, Run
from .xlsx import Workbook, Link

LABELS = {'PASSED':msg('server.f835ce7192b6'),'FAILED':msg('server.996aa8ede33e'),'ERROR':msg('server.bf22dfeeba8b'),'BLOCKED':msg('server.78157ae0c597'),
          'SKIPPED':msg('server.6662621fbab6'),'NOT_RUN':msg('server.620f30e76aac'),'XFAIL':msg('server.434f2518f524'),'XPASS':msg('server.0f511ec07d65'),
          'running':msg('server.59a28f1b11df'),'paused':msg('server.7c68889f13eb'),'completed':msg('server.44e2df8d3e17'),'manual':msg('server.2a3fe0963579'),'auto':msg('server.eca7c7216380')}
SENSITIVE = re.compile(r'password|passwd|secret|token|authorization|cookie|credential|private.?key', re.I)


def safe(value):
    if isinstance(value, dict): return {k: msg('server.5b886e5539fe') if SENSITIVE.search(k) else safe(v) for k,v in value.items()}
    if isinstance(value, list): return [safe(v) for v in value]
    return value


def text(value):
    return json.dumps(safe(value), ensure_ascii=False, sort_keys=True) if isinstance(value, (dict,list)) else str(value if value is not None else '')


def fields(value, prefix):
    """Keep versions and parameters readable/filterable instead of one JSON blob."""
    if isinstance(value,dict) and value:
        for key,item in value.items():
            yield from fields(msg('server.5b886e5539fe') if SENSITIVE.search(key) else item,prefix+' / '+key)
    elif isinstance(value,list) and value:
        for i,item in enumerate(value):yield from fields(item,prefix+f' / {i+1}')
    else:yield prefix,text(value)


def report_options(project, supplied):
    if not isinstance(supplied, dict) or set(supplied) - {'scope','run'}:
        raise ValidationError(msg('server.88d9924c9622'))
    if supplied.get('run'):
        if supplied.get('scope'): raise ValidationError(msg('server.eb5585faf07f'))
        try: run = Run.objects.filter(project=project, id=supplied['run']).first()
        except (ValueError, TypeError, ModelValidationError) as exc:
            raise ValidationError(msg('server.936358fedb77')) from exc
        if not run: raise ValidationError(msg('server.3c2204387845'))
    else:
        scope = supplied.get('scope', 'latest')
        if scope not in ['latest','all']: raise ValidationError(msg('server.673c212b225b'))
        run = Run.objects.filter(project=project).order_by('-created_at','-id').first() if scope=='latest' else None
        if scope=='latest' and run is None: raise ValidationError(msg('server.757d20490850'))
    return {'scope':'run' if run else 'all','run':str(run.id) if run else None,'cutoff':timezone.now().isoformat()}


def report_runs(project, options):
    qs = Run.objects.filter(project=project, created_at__lte=options['cutoff'])
    if options.get('run'): qs = qs.filter(id=options['run'])
    return qs.order_by('-created_at','-id')


def estimate(project, options):
    runs = report_runs(project, options)
    executions = Execution.objects.filter(run__in=runs)
    counts = executions.aggregate(attempts=Count('id'), steps=Sum(Func('snapshot__steps',function='jsonb_array_length',output_field=IntegerField())))
    return {'runs':runs.count(),'attempts':counts['attempts'],'steps':counts['steps'] or 0,
            'large':runs.count()>=100 or counts['attempts']>=10000 or (counts['steps'] or 0)>=100000,
            'latest_name':runs.first().name if options.get('run') and runs.exists() else '',
            'latest_id':options.get('run')}


def write_report(job, path):
    runs = report_runs(job.project, job.options).select_related('author','suite','release')
    executions = Execution.objects.filter(run__in=runs).select_related('run','version','assignee').prefetch_related('version__components').order_by('run_id','created_at','id')
    users = dict(get_user_model().objects.values_list('id','username'))
    components = {str(c.id): c for c in Component.objects.filter(project=job.project)}
    def component_path(cid):
        parts=[]; seen=set()
        while str(cid) in components and str(cid) not in seen:
            seen.add(str(cid)); c=components[str(cid)];parts.append(c.name);cid=c.parent_id
        return ' / '.join(reversed(parts)) or str(cid)
    def component_names(ex):
        saved=ex.snapshot.get('component_names')
        if saved is not None:return '; '.join(saved)
        ids=ex.snapshot.get('components',[])
        if not ids and ex.version_id: ids=[c.id for c in ex.version.components.all()]
        return '; '.join(component_path(cid) for cid in ids)
    def link(run):
        return settings.TMS_PUBLIC_URL.rstrip('/')+'/#'+urlencode({'project':str(job.project_id),'view':'runs','run':str(run.id)})
    counts={}
    for row in executions.values('run_id','status').annotate(n=Count('id')).order_by():
        counts.setdefault(row['run_id'],Counter())[row['status']]=row['n']
    long_text=[]
    def rows(values):
        # Preserve unusually long logs/descriptions on a separate continuation sheet.
        for row in values:
            out=[]
            for value in row:
                if isinstance(value,str) and len(value.encode('utf-16-le',errors='replace'))//2>32000:
                    ref=f'TEXT-{len(long_text)+1}'
                    long_text.append((ref,value))
                    value=value[:180]+msg('server.fa24762a69b2', p0=ref)
                out.append(value)
            yield out
    def run_rows():
        for run in runs.iterator(chunk_size=200):
            c=counts.get(run.id,Counter())
            yield [run.name,run.created_at,run.completed_at,LABELS.get(run.state,run.state),LABELS.get(run.kind,run.kind),sum(c.values()),c['PASSED'],c['FAILED'],c['ERROR'],c['BLOCKED'],c['SKIPPED'],c['NOT_RUN'],c['XFAIL'],c['XPASS'],run.author.username,run.suite.name if run.suite else '',run.release.name if run.release else '',str(run.id),Link(msg('server.0f25052d8dce'),link(run))]
    def test_rows():
        for ex in executions.iterator(chunk_size=200):
            s=ex.snapshot
            yield [s.get('key',ex.automation_id),s.get('title',''),component_names(ex),LABELS.get(ex.status,ex.status),ex.attempt,s.get('version',ex.version.number if ex.version else ''),ex.assignee.username if ex.assignee else '',ex.run.name,ex.created_at,ex.duration,s.get('type',''),text(s.get('parameters',ex.raw.get('parameters',{}))),ex.automation_id,str(ex.version_id or ''),str(ex.id),str(ex.run_id)]
    def step_rows():
        for ex in executions.iterator(chunk_size=200):
            steps=ex.snapshot.get('steps',[])
            # Include unmatched automatic steps as evidence, never manufacture manual coverage.
            steps=steps+[{'id':sid,'kind':'technical','action':msg('server.3a5c41a8af74')} for sid in ex.results if sid not in {s['id'] for s in steps}]
            technical={}
            known={s['id'] for s in steps}
            for n,item in enumerate(ex.raw.get('steps',[])):
                sid=item.get('step_id') or f'raw-step-{n+1}'
                if sid not in known:
                    steps.append({'id':sid,'kind':'technical','action':item.get('action') or item.get('name') or msg('server.3a5c41a8af74'),'required':False})
                    technical[sid]={**item,'status':str(item.get('status','NOT_RUN')).upper()};known.add(sid)
            for index,s in enumerate(steps,1):
                result=ex.results.get(s['id'],technical.get(s['id'],{}))
                kind=s.get('kind','legacy')
                yield [ex.snapshot.get('key',ex.automation_id),index,{'action':msg('server.6b53aafe28bd'),'expected':msg('server.2c2f44a8b41d'),'legacy':msg('server.9a414920b3a3'),'technical':msg('server.b1f5676a12bf')}.get(kind,kind),s.get('action',''),s.get('expected',''),LABELS.get(result.get('status','NOT_RUN'),result.get('status')),result.get('actual',''),users.get(result.get('actor'),'ID '+str(result['actor']) if result.get('actor') else ''),result.get('at',''),s.get('required',True),s['id'],s.get('parent_id',''),ex.attempt,str(ex.id),str(ex.run_id),text(result.get('links',[])),text(result.get('error',''))]
    def metadata_rows():
        yield [msg('server.05c669ab0db1'),str(job.id),msg('server.f45edf006851'),job.project.name]
        yield [msg('server.05c669ab0db1'),str(job.id),msg('server.9275365ee40e'),msg('server.fe9da8ff521c')+job.options['cutoff']+msg('server.02e1c20ff5be')]
        yield [msg('server.05c669ab0db1'),str(job.id),msg('server.da1c01deb454'),msg('server.1083852e861a')]
        yield [msg('server.05c669ab0db1'),str(job.id),msg('server.6711f073ab8b'),msg('server.6a6cfbb911ea')]
        for run in runs.iterator(chunk_size=200):
            for name,value in [(msg('server.4a6b5ae0b0ef'),run.environment),(msg('server.dbeac68b1d1f'),run.metadata),(msg('server.4c93949dc519'),run.reason)]:
                for field,content in fields(value,name):yield [msg('server.564307b4056f'),str(run.id),field,content]
        for ex in executions.iterator(chunk_size=200):
            for key,value in ex.snapshot.items():
                if key not in ['steps','title','key']:
                    for field,content in fields(msg('server.5b886e5539fe') if SENSITIVE.search(key) else value,msg('server.795efcc67471')+key):yield [msg('server.c75e8cc55a5a'),str(ex.id),field,content]
            for field,content in fields(ex.raw,msg('server.6e77cc77cf01')):yield [msg('server.c75e8cc55a5a'),str(ex.id),field,content]
    def evidence_rows():
        for a in Attachment.objects.filter(project=job.project,execution__in=executions).select_related('execution','author').iterator(chunk_size=200):
            yield [a.execution.snapshot.get('key',''),a.step_id,a.name,a.size,a.sha256,a.author.username,a.created_at,Link(msg('server.d524d7e2babc'),settings.TMS_PUBLIC_URL.rstrip('/')+f'/api/v1/attachments/{a.id}/download/'),str(a.execution_id),str(a.execution.run_id)]
    def version_rows():
        delivery_names = dict(DeliveryComponent.objects.filter(project=job.project).values_list('id','name'))
        delivery_names = {str(k):v for k,v in delivery_names.items()}
        for run in runs.iterator(chunk_size=200):
            policy=run.metadata.get('campaign',{})
            baseline=policy.get('baseline',{})
            names={**delivery_names, **policy.get('component_names',{})}
            for ex in run.executions.all().iterator(chunk_size=200):
                steps={s['id']:s for s in ex.snapshot.get('steps',[])}
                ordered=list(steps)+sorted(set(ex.results)-set(steps))
                for index,sid in enumerate(ordered,1):
                    result=ex.results.get(sid,{})
                    if not result:continue
                    if result.get('status')=='NOT_RUN':continue
                    observed=result.get('environment',{}).get('components',{})
                    for component in sorted(set(baseline)|set(observed)):
                        expected=baseline.get(component,{})
                        actual=observed.get(component,{})
                        different=any(actual.get(k)!=v for k,v in expected.items() if v)
                        label=f"{index}. {steps[sid].get('action','')}" if sid in steps else sid
                        yield [run.name,ex.snapshot.get('key',ex.automation_id),ex.attempt,label,
                            result.get('environment_revision',msg('server.975ffdce6aa2')),names.get(component,component),text(expected),text(actual),
                            msg('server.fe2cf5ee23a2') if different else msg('server.8afa2241fd34') if expected else msg('server.52d62865fb4a'),str(ex.id),sid,component]
    def summary_rows():
        yield [msg('server.f45edf006851'),job.project.name]
        yield [msg('server.badb0e8031a4'),runs.count()]
        yield [msg('server.4b45fb4709d0'),executions.count()]
        yield [msg('server.1bcb0f9c020f'),msg('server.d4f7c94cf428')]
        for status,n in executions.values('status').annotate(n=Count('id')).values_list('status','n'):
            yield [LABELS.get(status,status),n]
    with Workbook(path) as book:
        book.sheet(msg('server.badb0e8031a4'),[msg('server.564307b4056f'),msg('server.220514a15fa2'),msg('server.0a664c5af9ba'),msg('server.ca285db3dd75'),msg('server.56e46960c104'),msg('server.ac1216035d81'),msg('server.4ad64e13c9a3'),msg('server.9ccb65655e52'),msg('server.432dad241905'),msg('server.5baa857d853d'),msg('server.4c414dbf1800'),msg('server.fe3c3a44116b'),'XFAIL','XPASS',msg('server.144d14723e6e'),msg('server.64d91defce27'),msg('server.8ef0d2876332'),msg('server.c612f5463f25'),msg('server.31888f544139')],rows(run_rows()),[42,22,22,18,18,12,12,12,12,14,14,14,12,12,22,25,25,38,55])
        book.sheet(msg('server.d15959f229ca'),[msg('server.88b8d032b852'),msg('server.c1650b444b65'),msg('server.1e8466ebebaf'),msg('server.4997a5143d9f'),msg('server.c75e8cc55a5a'),msg('server.5c985a3882ea'),msg('server.b3b8d67c9a3a'),msg('server.564307b4056f'),msg('server.b7ebe3d2e3db'),msg('server.9073a2bab01c'),msg('server.d4a6795c199f'),msg('server.75160b86a895'),'Automation ID',msg('server.40efda52c4a7'),msg('server.1acee21c9af5'),msg('server.c612f5463f25')],rows(test_rows()),[24,60,48,20,12,16,22,38,22,18,14,32,40,38,38,38])
        book.sheet(msg('server.c10e1abf211e'),[msg('server.c5668084f083'),msg('server.f7ca1ccfc66b'),msg('server.364f38915e47'),msg('server.44217e49692f'),msg('server.32633e1ddb43'),msg('server.4997a5143d9f'),msg('server.2dff2ba500b8'),msg('server.245c7ac1dc85'),msg('server.7133fca74325'),msg('server.25cba4bcfa64'),msg('server.6d95f0008f50'),msg('server.1598f5f080cb'),msg('server.c75e8cc55a5a'),msg('server.1acee21c9af5'),msg('server.c612f5463f25'),msg('server.edc0424af3e1'),msg('server.bf22dfeeba8b')],rows(step_rows()),[24,12,25,65,45,20,60,22,28,18,26,26,12,38,38,50,50])
        book.sheet(msg('server.dbeac68b1d1f'),[msg('server.cedecb919c3a'),'ID',msg('server.f1707b7e1d2b'),msg('server.f869293c6253')],rows(metadata_rows()),[18,38,38,110])
        book.sheet(msg('server.6d356a0d7273'),[msg('server.c5668084f083'),msg('server.1964891c926e'),msg('server.f242456b2273'),msg('server.6eb031176cdd'),'SHA-256',msg('server.67bcaf947e34'),msg('server.fa9b470480bf'),msg('server.b7aa9d93f429'),msg('server.1acee21c9af5'),msg('server.c612f5463f25')],rows(evidence_rows()),[24,26,45,18,68,22,22,70,38,38])
        book.sheet(msg('server.2acdbda48e58'),[msg('server.fdf0487fc4f1'),msg('server.f869293c6253')],rows(summary_rows()),[35,100])
        book.sheet(msg('server.bf92ee7c862e'),[msg('server.564307b4056f'),msg('server.c5668084f083'),msg('server.c75e8cc55a5a'),msg('server.1964891c926e'),msg('server.28b7caeea8e6'),msg('server.626cda060f0c'),msg('server.8773de145900'),msg('server.33fada49d60c'),msg('server.909116588c90'),msg('server.1acee21c9af5'),msg('server.6d95f0008f50'),msg('server.b5b6f72c0677')],rows(version_rows()),[35,25,12,65,20,38,55,55,20,38,38,38])
        if long_text:
            book.sheet(msg('server.98c352758221'),[msg('server.f4cb2c0e2410'),msg('server.cf298a8ea81c'),msg('server.3091aca226ef')],([ref,n//1800+1,value[n:n+1800]] for ref,value in long_text for n in range(0,len(value),1800)),[22,12,110])
