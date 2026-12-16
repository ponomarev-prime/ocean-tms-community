from tms.presentation import msg
"""Explicit, audited reset of a manual run, guarded by a preview fingerprint."""
import hashlib
import json

from django.db import transaction
from rest_framework.exceptions import PermissionDenied, ValidationError

from .domain import Conflict, access, audit
from .models import Execution, Run


def authorize(run, user):
    role = access(user, run.project, write=True)
    if role != 'owner' and run.author_id != user.id:
        raise PermissionDenied(msg('server.d8e099aede8f'))
    if run.kind != 'manual':
        raise Conflict(msg('server.7c8ab2393e71'))


def preview(run, user):
    authorize(run, user)
    rows = list(run.executions.order_by('id').values('id', 'revision', 'status', 'results', 'assignee_id'))
    fingerprint = {'run': str(run.id), 'state': run.state, 'metadata': run.metadata,
                   'environment_revision': run.environment_revision,
                   'executions': [(str(e['id']), e['revision'], e['assignee_id']) for e in rows]}
    token = hashlib.sha256(json.dumps(fingerprint, sort_keys=True).encode()).hexdigest()
    return {'token': token, 'attempts': len(rows),
            'marked_steps': sum(r.get('status', 'NOT_RUN') != 'NOT_RUN'
                                for e in rows for r in e['results'].values()),
            'observations': sum(bool(r.get('actual') or r.get('links'))
                                for e in rows for r in e['results'].values())}


@transaction.atomic
def reset(run_id, user, data):
    # Same lock order as save_step, environment changes and retries.
    run = Run.objects.select_for_update().select_related('project').get(pk=run_id)
    authorize(run, user)
    if data.get('confirm') is not True:
        raise ValidationError(msg('server.b83f89806a20'))
    current = preview(run, user)
    if data.get('token') != current['token']:
        raise Conflict(msg('server.6e8d6f519276'))
    generation = run.metadata.get('reset_generation', 0) + 1
    previous_state, previous_reason = run.state, run.reason
    for ex in run.executions.select_for_update().order_by('id'):
        audit(user, run.project, 'execution.reset', ex.id, {
            'run': str(run.id), 'generation': generation, 'revision': ex.revision,
            'status': ex.status, 'results': ex.results, 'raw': ex.raw, 'duration': ex.duration,
            'attachments': [str(a) for a in ex.attachment_set.values_list('id', flat=True)],
        })
        ex.results = {}; ex.raw = {}; ex.status = 'NOT_RUN'; ex.duration = 0
        ex.revision += 1
        ex.save(update_fields=['results', 'raw', 'status', 'duration', 'revision'])
    audit(user, run.project, 'run.reset', run.id, {
        'generation': generation, 'previous_state': previous_state, 'previous_reason': previous_reason,
        'previous_completed_at': run.completed_at.isoformat() if run.completed_at else None,
        **{k: v for k, v in current.items() if k != 'token'},
    })
    run.metadata = {**run.metadata, 'reset_generation': generation}
    run.state = 'running'; run.reason = ''; run.completed_at = None
    run.save(update_fields=['metadata', 'state', 'reason', 'completed_at'])
    return run
