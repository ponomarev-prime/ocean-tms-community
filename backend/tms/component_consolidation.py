from tms.presentation import msg
"""Explicit unification of library nodes, independent of manual/auto case type."""
import hashlib
import json
import uuid
from django.db import transaction
from django.db.models import Max
from rest_framework.exceptions import NotFound, ValidationError
from .models import Component, Project, Case, CaseVersion, AutomationSource
from .domain import access, audit, Conflict


def _id(value):
    try:
        return str(uuid.UUID(str(value)))
    except (ValueError, TypeError, AttributeError):
        raise ValidationError(msg('server.54fa0f2d0e95'))


def canonical_component_map(project):
    """Resolve aliases in one project. Never follow a corrupt cross-project redirect."""
    edges = {str(key): str(target) if target else None for key, target in
             Component.objects.filter(project=project).values_list('id', 'redirect_to_id')}
    resolved = {}
    for key in edges:
        trail = set(); current = key
        while edges[current]:
            if current in trail:
                raise ValidationError(msg('server.63d4b1e5b9f2'))
            trail.add(current); current = edges[current]
            if current not in edges:
                raise ValidationError(msg('server.97c081ab8b08'))
        resolved[key] = current
    return resolved


def resolve_component_id(project, component_id):
    key = _id(component_id)
    resolved = canonical_component_map(project)
    if key not in resolved:
        raise NotFound(msg('server.013752168ce1'))
    return resolved[key]


def canonicalize_component_ids(project, ids):
    resolved = canonical_component_map(project)
    result = []
    for value in ids:
        key = _id(value)
        if key not in resolved:
            raise NotFound(msg('server.013752168ce1'))
        result.append(resolved[key])
    return list(dict.fromkeys(result))


def expand_component_ids(project, component_id, include_descendants=True):
    """IDs for filtering immutable old associations through the current library tree."""
    aliases = canonical_component_map(project)
    key = _id(component_id)
    if key not in aliases:
        raise NotFound(msg('server.013752168ce1'))
    found = {aliases[key]}
    if include_descendants:
        edges = list(Component.objects.filter(project=project, archived=False, redirect_to__isnull=True)
                     .values_list('id', 'parent_id'))
        while True:
            children = {str(child) for child, parent in edges if aliases.get(str(parent), str(parent)) in found}
            if children <= found:
                break
            found |= children
    return {key for key, canonical in aliases.items() if canonical in found}


def _validate_pairs(project, pairs, components):
    if not isinstance(pairs, list) or not pairs or len(pairs) > 1000:
        raise ValidationError(msg('server.c21640612452'))
    selected = {}
    for pair in pairs:
        if not isinstance(pair, dict) or set(pair) != {'from', 'to'}:
            raise ValidationError(msg('server.bd4ab66944e2'))
        old = _id(pair['from']); target = _id(pair['to'])
        if old in selected or old == target:
            raise ValidationError(msg('server.718c2941cf2c'))
        if old not in components or target not in components:
            raise ValidationError(msg('server.780188bdf1fa'))
        source_node = components[old]; target_node = components[target]
        if source_node.source_id:
            raise ValidationError(msg('server.04679cd48c34'))
        if target_node.archived or target_node.redirect_to_id:
            raise ValidationError(msg('server.a653712f595e'))
        if source_node.redirect_to_id and str(source_node.redirect_to_id) != target:
            raise ValidationError(msg('server.3e99ef335794'))
        if source_node.archived and not source_node.redirect_to_id:
            raise ValidationError(msg('server.c7a17f68d0fa'))
        selected[old] = target
    if set(selected) & set(selected.values()):
        raise ValidationError(msg('server.c838306bf221'))
    if AutomationSource.objects.filter(project=project, parent_id__in=selected).exists():
        raise ValidationError(msg('server.3863629cc054'))
    return selected


@transaction.atomic
def consolidate_components(project_id, pairs, user, apply=False, expected_fingerprint=None):
    """Preview first; applying the same plan twice is a no-op. No case copies or deletes."""
    project = Project.objects.select_for_update().get(pk=project_id)
    if not user.is_active:
        raise ValidationError(msg('server.3a357bed8d79'))
    access(user, project, owner=True)
    components = {str(c.id): c for c in Component.objects.select_for_update().filter(project=project)}
    selected = _validate_pairs(project, pairs, components)
    canonical_component_map(project)  # Reject pre-existing invalid redirects before editing the graph.

    # Preserve every unmerged child, including its ID and local override. Only its parent changes.
    moves = []
    parents = {key: str(node.parent_id) if node.parent_id else None for key, node in components.items()}
    if any(parent is not None and parent not in components for parent in parents.values()):
        raise ValidationError(msg('server.ce733dda38b7'))
    for key, node in components.items():
        if key not in selected and not node.archived and parents[key] in selected:
            target_parent = selected[parents[key]]
            moves.append({'id': key, 'name': node.name, 'from_parent': parents[key], 'to_parent': target_parent})
            parents[key] = target_parent
    for start in parents:
        visited = set(); cursor = start
        while cursor is not None:
            if cursor in visited:
                raise ValidationError(msg('server.830339a9588d'))
            visited.add(cursor); cursor = parents.get(cursor)

    case_ids = Case.objects.filter(project=project, archived=False, components__id__in=selected).values('id')
    cases = list(Case.objects.select_for_update().filter(id__in=case_ids).order_by('id'))
    case_changes = []
    for case in cases:
        before = sorted(str(x) for x in case.components.values_list('id', flat=True))
        after = sorted({selected.get(x, x) for x in before})
        if before != after:
            case_changes.append({'id': str(case.id), 'before': before, 'after': after})
    latest = dict(CaseVersion.objects.filter(case__project=project, case__archived=False)
                  .values('case_id').annotate(number=Max('number')).values_list('case_id', 'number'))
    draft_ids = CaseVersion.objects.filter(case__project=project, state='draft', components__id__in=selected).values('id')
    drafts = list(CaseVersion.objects.select_for_update().filter(id__in=draft_ids).order_by('id'))
    draft_changes = []; seen = set()
    for version in drafts:
        if version.id in seen or latest.get(version.case_id) != version.number:
            continue
        seen.add(version.id)
        before = sorted(str(x) for x in version.components.values_list('id', flat=True))
        after = sorted({selected.get(x, x) for x in before})
        if before != after:
            draft_changes.append({'id': str(version.id), 'revision': version.revision, 'before': before, 'after': after})
    pair_plan = [{'from': old, 'from_name': components[old].name, 'to': target,
                  'to_name': components[target].name,
                  'already_redirected': components[old].archived and str(components[old].redirect_to_id) == target}
                 for old, target in sorted(selected.items())]
    immutable_count = CaseVersion.objects.filter(case__project=project, components__id__in=selected).exclude(
        id__in=[change['id'] for change in draft_changes]).distinct().count()
    state = {'project': str(project.id), 'pairs': pair_plan, 'moves': moves,
             'cases': case_changes, 'drafts': draft_changes,
             'tree': sorted((key, parents[key], node.name, node.archived, str(node.redirect_to_id or ''),
                            str(node.source_id or ''), node.local_override) for key, node in components.items())}
    fingerprint = hashlib.sha256(json.dumps(state, sort_keys=True, ensure_ascii=False).encode()).hexdigest()
    changed = bool(moves or case_changes or draft_changes or any(not p['already_redirected'] for p in pair_plan))
    report = {'schema': 1, 'project': str(project.id), 'fingerprint': fingerprint, 'applied': False,
              'changed': changed, 'pairs': pair_plan, 'reparented': moves, 'case_changes': case_changes,
              'draft_changes': draft_changes, 'preserved_versions': immutable_count}
    if not apply or not changed:
        return report
    if expected_fingerprint != fingerprint:
        raise Conflict(msg('server.b0ef6a4c4c8b'))
    for move in moves:
        Component.objects.filter(pk=move['id']).update(parent_id=move['to_parent'])
    for change in case_changes:
        Case.objects.get(pk=change['id']).components.set(change['after'])
    for change in draft_changes:
        version = next(v for v in drafts if str(v.id) == change['id'])
        version.components.set(change['after'])
        version.revision += 1
        version.contributors = sorted(set(version.contributors + [user.id]))
        version.save(update_fields=['revision', 'contributors'])
    for old, target in selected.items():
        Component.objects.filter(pk=old).update(archived=True, redirect_to_id=target)
    audit(user, project, 'component.consolidate', project.id,
          {'fingerprint': fingerprint, 'pairs': pair_plan, 'reparented': moves,
           'cases': len(case_changes), 'drafts': len(draft_changes), 'preserved_versions': immutable_count})
    report['applied'] = True
    return report
