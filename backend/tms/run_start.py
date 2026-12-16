from tms.presentation import msg
"""Durable manual-start receipts, serialized with the existing project lock."""
import hashlib
import json
import re
from django.db import transaction
from rest_framework.exceptions import ValidationError
from .models import Project, RunStart
from .domain import access, create_run, Conflict

@transaction.atomic
def start_manual_run(project, user, data, plan=None):
    access(user, project, write=True)
    project = Project.objects.select_for_update().get(pk=project.pk)
    access(user, project, write=True)
    payload = dict(data)
    key = payload.pop('idempotency_key', None)
    if key is not None and (not isinstance(key, str) or not re.fullmatch(r'[A-Za-z0-9_-]{16,128}', key)):
        raise ValidationError(msg('server.7b84a74332e7'))
    fingerprint = hashlib.sha256(json.dumps({'plan':str(plan.pk) if plan else None,'request':payload},
        sort_keys=True, ensure_ascii=False, separators=(',', ':')).encode()).hexdigest()
    if key:
        receipt = RunStart.objects.select_related('run').filter(project=project, author=user, key=key).first()
        if receipt:
            if receipt.fingerprint != fingerprint:
                raise Conflict(msg('server.0fd06c912689'))
            return receipt.run
    config = payload
    if plan:
        config = {**plan.configuration, **{k:payload[k] for k in ('environment','passport_revision') if k in payload},
                  'name':payload.get('name',plan.name)}
    run = create_run(project, user, config)
    if plan:
        run.metadata.update({'plan':str(plan.pk),'plan_configuration':plan.configuration})
        run.save(update_fields=['metadata'])
    if key:
        RunStart.objects.create(project=project, author=user, key=key, fingerprint=fingerprint, run=run)
    return run
