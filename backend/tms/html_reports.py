from tms.presentation import msg
"""Standalone HTML for a single historical run. Django templates escape user content."""
from collections import Counter
from urllib.parse import urlencode, urlsplit

from django.conf import settings
from django.db.models import Count
from django.template.loader import get_template
from django.utils import timezone

from .models import Attachment, Run
from .run_reports import LABELS, SENSITIVE, text


def http_url(value):
    try:
        url = urlsplit(value or '')
        if url.scheme in ('http', 'https') and url.hostname and not url.username and not url.password:
            return value
    except ValueError:
        pass
    return ''


def step_rows(execution):
    steps = list(execution.snapshot.get('steps') or [])
    known = {s['id'] for s in steps}
    results = dict(execution.results)
    for index, raw in enumerate(execution.raw.get('steps') or []):
        sid = raw.get('step_id') or f'raw-step-{index + 1}'
        if sid not in known:
            steps.append({'id': sid, 'action': raw.get('action') or raw.get('name') or sid, 'kind': 'technical'})
            known.add(sid)
        results.setdefault(sid, raw)
    steps.extend({'id': sid, 'action': sid, 'kind': 'technical'} for sid in results if sid not in known)
    numbers, siblings = {}, Counter()
    for step in steps:
        sid = step['id']
        parent = step.get('parent_id')
        siblings[parent] += 1
        number = f'{numbers[parent]}.' if parent in numbers else ''
        numbers[sid] = number + str(siblings[parent])
        result = results.get(sid, {})
        status = str(result.get('status') or 'NOT_RUN').upper()
        yield {'number': numbers[sid], 'kind': {'expected': msg('server.2c2f44a8b41d'), 'technical': msg('server.1dc11118fd5c')}.get(step.get('kind'), msg('server.6b53aafe28bd')),
               'action': step.get('action'), 'expected': step.get('expected'), 'status': LABELS.get(status, status),
               'actual': result.get('actual'), 'error': text(result.get('error')), 'environment': result.get('environment_revision')}


def write_html_report(job, out):
    run = Run.objects.select_related('project', 'author', 'release', 'suite').get(project=job.project, pk=job.options['run'])
    executions = run.executions.all()
    counts = dict(executions.order_by().values_list('status').annotate(total=Count('pk')))
    base = settings.TMS_PUBLIC_URL.rstrip('/')
    run_url = base + '/#' + urlencode({'project': str(run.project_id), 'view': 'runs', 'run': str(run.pk)})
    deliveries = []
    for delivery in run.importjob_set.filter(project=run.project):
        ci = delivery.metadata
        download = f'{base}/api/v1/imports/{delivery.pk}/download/'
        deliveries.append({'ci': ci, 'url': http_url(ci.get('url')), 'state': LABELS.get(delivery.state, delivery.state),
                           'error': delivery.error, 'source': download if delivery.source else '',
                           'full': download + '?full=1' if delivery.full_archive else ''})
    controller = run.metadata.get('controller_report') or {}
    components = run.metadata.get('components') or run.environment.get('components') or {}
    planned = run.metadata.get('planned')
    context = {'run': run, 'run_url': run_url, 'download': f'{base}/api/v1/exports/{job.pk}/download/',
               'total': sum(counts.values()), 'counts': [(LABELS.get(s, s), n, s) for s, n in sorted(counts.items())],
               'planned': len(planned) if isinstance(planned, list) else None,
               'kind': LABELS.get(run.kind, run.kind), 'state': LABELS.get(run.state, run.state),
               'generated': timezone.now(), 'controller': controller, 'upstream': http_url(controller.get('upstream_pipeline_url')),
               'sha': run.metadata.get('tests_sha') or run.metadata.get('sha'), 'deliveries': deliveries,
               'components': [(k, text(v)) for k, v in components.items()] if isinstance(components, dict) else [],
               'passport': [(k, text(v)) for k, v in run.environment.items() if k != 'components' and not SENSITIVE.search(k)]}
    out.write(get_template('tms/run_report.html').render(context))
    row = get_template('tms/run_report_attempt.html')
    evidence = {}
    for attachment in Attachment.objects.filter(project=run.project, execution__run=run).iterator():
        evidence.setdefault(attachment.execution_id, []).append((attachment.name, f'{base}/api/v1/attachments/{attachment.pk}/download/'))
    for ex in executions.select_related('assignee').order_by('created_at', 'id').iterator(chunk_size=200):
        snap = ex.snapshot
        out.write(row.render({'ex': ex, 'snap': snap, 'title': snap.get('title') or ex.automation_id or msg('server.130789f1c3e4'),
                              'status': LABELS.get(ex.status, ex.status), 'steps': list(step_rows(ex)),
                              'phases': ex.raw.get('phases') or [], 'failure': text(ex.raw.get('error') or ex.raw.get('message')),
                              'evidence': evidence.get(ex.pk, []), 'url': run_url + '&execution=' + str(ex.pk)}))
    out.write('</main></body></html>')
