from tms.presentation import msg
"""Local, reviewable QA drafts. This module never publishes to a tracker."""
from .run_reports import text
from .models import Attachment


def result_draft(execution, kind):
    snapshot=execution.snapshot
    lines=[(msg('server.207aa68d080a') if kind=='defect' else msg('server.b344412d3e6f')),
        msg('server.f4dccbfc1f6a', p0=snapshot.get('key', msg('server.9d43b7c6f8c4')), p1=snapshot.get('title', '')),
        msg('server.c65680a485b7', p0=execution.run.name, p1=execution.attempt, p2=snapshot.get('version', msg('server.78c7bca2a012'))),
        msg('server.5c53a00f062e', p0=execution.status),
        msg('server.35472ae0fbb2')+text(snapshot.get('sources') or snapshot.get('links') or msg('server.1267201c9613')),
        msg('server.77edf06b3351')+text(snapshot.get('preconditions',msg('server.b031b5ad07ae'))),
        msg('server.186839d53202')+text(snapshot.get('setup',msg('server.f16cbd327049'))),
        '', msg('server.7a254621ed29')]
    for n,step in enumerate(snapshot.get('steps',[]),1):
        result=execution.results.get(step['id'],{})
        lines.extend([f"{n}. [{step['id']}] {step.get('action','')}",
            msg('server.e9644ded3811')+text(step.get('action') if step.get('kind')=='expected' else step.get('expected',msg('server.79bbdffff7c6'))),
            msg('server.badc97d3b036')+result.get('status','NOT_RUN'),
            msg('server.c5d4dc08d7e8')+text(result.get('actual',msg('server.d7a7bf8d3542'))),
            msg('server.33bb239a242d')+text(result.get('environment',msg('server.a1a8ce8db654'))),
            msg('server.49b7bf25b1a6')+text(result.get('at',''))+' / '+text(result.get('actor',''))])
    if not snapshot.get('steps'):lines.append(msg('server.055cbde6477a'))
    lines.extend(['',msg('server.1775e5c2ef67')])
    files=list(Attachment.objects.filter(execution=execution).order_by('created_at'))
    lines.extend(msg('server.922e81acc720', p0=a.name, p1=a.id) for a in files)
    if not files:lines.append(msg('server.b1152012a6b4'))
    lines.extend(['',msg('server.fe150f24e1a5'),
        msg('server.b8d55756bfac')])
    return '\n'.join(lines)
