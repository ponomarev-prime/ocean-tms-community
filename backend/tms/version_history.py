from tms.presentation import msg
"""Version inspection and explicit restoration without rewriting historical evidence."""
import copy
from uuid import UUID

from django.db import transaction
from django.shortcuts import get_object_or_404
from rest_framework.exceptions import PermissionDenied, ValidationError

from .domain import Conflict, access, audit
from .models import Attachment, Audit, Case, CaseVersion, Project


def _access(user, version, write=False):
    if not user.is_active:
        raise PermissionDenied(msg('server.fdeebbc56401'))
    return access(user, version.case.project, write=write)


def _person(user):
    return {'id': user.pk, 'username': user.username} if user else None


def summary(version):
    return {
        'id': str(version.id), 'number': version.number, 'revision': version.revision,
        'state': version.state, 'title': version.title,
        'author': _person(version.author), 'reviewer': _person(version.reviewer),
        'created_at': version.created_at, 'approved_at': version.approved_at,
    }


def history(version, user):
    role = _access(user, version)
    versions = list(version.case.versions.select_related('author', 'reviewer').order_by('-number'))
    latest = versions[0]
    unfinished = next((v for v in versions if v.state in ('draft', 'review')), None)
    events = {}
    for entry in Audit.objects.filter(project=version.case.project, target__in=[str(v.id) for v in versions],
                                      action__in=['version.submit', 'version.approve', 'version.reject', 'version.restore'])\
            .select_related('actor').order_by('created_at', 'id'):
        events.setdefault(entry.target, []).append({
            'action': entry.action, 'created_at': entry.created_at, 'actor': _person(entry.actor),
            'comment': entry.detail.get('comment', ''), 'source_version_id': entry.detail.get('source'),
            'source_number': entry.detail.get('source_number'),
        })
    rows = []
    for item in versions:
        reason = ('archived' if version.case.archived else 'read_only' if role == 'viewer'
                  else 'not_approved' if item.state != 'approved'
                  else 'unfinished_version' if unfinished else '')
        rows.append({**summary(item), 'is_latest': item.id == latest.id,
                     'is_selected': item.id == version.id, 'can_restore': not reason,
                     'can_edit': role != 'viewer' and not version.case.archived and item.state == 'draft',
                     'restore_block_reason': reason, 'events': events.get(str(item.id), [])})
    return {
        'case_id': str(version.case_id), 'key': version.case.key,
        'archived': version.case.archived, 'can_edit': role != 'viewer' and not version.case.archived,
        'selected_version_id': str(version.id), 'latest_version_id': str(latest.id),
        'latest_revision': latest.revision,
        'latest_approved_id': next((str(v.id) for v in versions if v.state == 'approved'), None),
        'latest_draft_id': next((str(v.id) for v in versions if v.state == 'draft'), None),
        'unfinished_version_id': str(unfinished.id) if unfinished else None,
        'versions': rows,
    }


def _changes(before, after, prefix=''):
    changes = []
    for field in sorted(set(before) | set(after)):
        if field in before and field in after and before[field] == after[field]:
            continue
        changes.append({'field': prefix + field,
                        'kind': 'added' if field not in before else 'removed' if field not in after else 'changed',
                        'before': before.get(field), 'after': after.get(field)})
    return changes


def _attachments(version):
    # Compare content, not row IDs: restoring creates fresh references to the same evidence.
    return list(Attachment.objects.filter(version=version, execution__isnull=True)
                .order_by('step_id', 'name', 'sha256', 'size')
                .values('step_id', 'name', 'sha256', 'size'))


def compare(version, user, other_id):
    _access(user, version)
    try:
        other_id = UUID(str(other_id))
    except (ValueError, TypeError, AttributeError):
        raise ValidationError({'other': msg('server.ba6ca362cb7a')})
    # Never expose the existence/content of a foreign case or project.
    other = get_object_or_404(CaseVersion.objects.select_related('author', 'reviewer'),
                              pk=other_id, case_id=version.case_id)
    before = {key: value for key, value in other.payload.items() if key != 'steps'}
    after = {key: value for key, value in version.payload.items() if key != 'steps'}
    fields = _changes({'title': other.title, 'template_snapshot': other.template_snapshot,
                       'components': sorted(str(c.id) for c in other.components.all()),
                       'attachments': _attachments(other)},
                      {'title': version.title, 'template_snapshot': version.template_snapshot,
                       'components': sorted(str(c.id) for c in version.components.all()),
                       'attachments': _attachments(version)}) + _changes(before, after, 'payload.')
    old = other.payload.get('steps', [])
    new = version.payload.get('steps', [])
    old_by_id = {s['id']: s for s in old}
    new_by_id = {s['id']: s for s in new}
    old_order = {s['id']: index for index, s in enumerate(old)}
    new_order = {s['id']: index for index, s in enumerate(new)}
    added = [copy.deepcopy(s) for s in new if s['id'] not in old_by_id]
    removed = [copy.deepcopy(s) for s in old if s['id'] not in new_by_id]
    changed, moved = [], []
    # Added/removed rows alone should not make every following step appear reordered.
    common_old = [s['id'] for s in old if s['id'] in new_by_id]
    common_new = [s['id'] for s in new if s['id'] in old_by_id]
    common_old_order = {sid: index for index, sid in enumerate(common_old)}
    common_new_order = {sid: index for index, sid in enumerate(common_new)}
    for sid in common_new:
        differences = _changes(old_by_id[sid], new_by_id[sid])
        if differences:
            changed.append({'id': sid, 'fields': differences})
        if (old_by_id[sid].get('parent_id') != new_by_id[sid].get('parent_id')
                or common_old_order[sid] != common_new_order[sid]):
            moved.append({'id': sid, 'before_index': old_order[sid], 'after_index': new_order[sid],
                          'before_parent_id': old_by_id[sid].get('parent_id'),
                          'after_parent_id': new_by_id[sid].get('parent_id')})
    steps = {'added': added, 'removed': removed, 'changed': changed, 'moved': moved,
             'before_order': [s['id'] for s in old], 'after_order': [s['id'] for s in new]}
    return {'case_id': str(version.case_id), 'before': summary(other), 'after': summary(version),
            'fields': fields, 'steps': steps, 'identical': not (fields or added or removed or changed or moved)}


@transaction.atomic
def restore(version_id, user, data):
    selected = get_object_or_404(CaseVersion.objects.select_related('case__project'), pk=version_id)
    _access(user, selected, write=True)
    # Same lock order as case creation/edit/clone and component consolidation.
    Project.objects.select_for_update().get(pk=selected.case.project_id)
    case = Case.objects.select_for_update().get(pk=selected.case_id)
    selected = CaseVersion.objects.select_for_update().get(pk=selected.id)
    latest = case.versions.order_by('-number').first()
    if (data.get('revision') != selected.revision
            or str(data.get('latest_version_id')) != str(latest.id)
            or data.get('latest_revision') != latest.revision):
        raise Conflict(msg('server.4fe1ec885dd4'))
    if case.archived:
        raise Conflict(msg('server.aa97c726d815'))
    if selected.state != 'approved':
        raise Conflict(msg('server.bf08545bd155'))
    if case.versions.filter(state__in=['draft', 'review']).exists():
        raise Conflict(msg('server.c9035faec2c7'))
    # Deliberately retain the old template. Adopting a current template is a separate edit.
    result = CaseVersion.objects.create(
        case=case, number=latest.number + 1, author=user, title=selected.title,
        payload=copy.deepcopy(selected.payload), template_snapshot=copy.deepcopy(selected.template_snapshot),
        # Like clone: contributors describe edits to this new version. Source
        # authorship remains on the immutable source and in the restore audit.
        contributors=[user.id],
    )
    result.components.set(selected.components.all())
    for attachment in Attachment.objects.filter(version=selected, execution__isnull=True):
        Attachment.objects.create(project=attachment.project, version=result, step_id=attachment.step_id,
                                  file=attachment.file.name, name=attachment.name, sha256=attachment.sha256,
                                  size=attachment.size, author=attachment.author)
    audit(user, case.project, 'version.restore', result.id,
          {'source': str(selected.id), 'source_number': selected.number,
           'previous_latest': str(latest.id), 'number': result.number})
    return result
