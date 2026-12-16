from tms.presentation import msg
"""Explicit source-to-library map. Filesystem folders are not product components."""
import copy
import re
from django.db import transaction
from rest_framework.exceptions import ValidationError
from .models import AutomationSource, AutomationTest, Component, CaseVersion
from .domain import audit, Conflict


def validate_map(source, value):
    from .source_catalog import valid_path
    if value == {}:
        return {}
    if not isinstance(value, dict) or type(value.get('schema')) is not int or value['schema'] not in (1, 2):
        raise ValidationError(msg('server.44d0cd8162b2'))
    if not re.fullmatch('[a-f0-9]{40}|[a-f0-9]{64}', str(value.get('commit', ''))):
        raise ValidationError(msg('server.c3107fbd2079'))
    if not isinstance(value.get('evidence'), str) or not value['evidence'].startswith('https://'):
        raise ValidationError(msg('server.fe8f815a94ba'))
    nodes = value.get('nodes')
    if not isinstance(nodes, list) or not nodes or len(nodes) > 1000:
        raise ValidationError(msg('server.65becbc58540'))
    value = copy.deepcopy(value)
    nodes = value['nodes']
    if value['schema'] == 2:
        # IDs are scoped to one source. Paths and labels are not identities.
        by_id = {}; paths = set(); aliases = set()
        for node in nodes:
            if not isinstance(node, dict):
                raise ValidationError(msg('server.bc3a241b7754'))
            identity = node.get('id'); path = node.get('path'); parent_id = node.get('parent_id', '')
            legacy = node.get('legacy_path', '')
            if (not isinstance(identity, str) or not re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9_.:-]{0,127}', identity)
                    or identity in by_id or not isinstance(parent_id, str)
                    or not valid_path(path) or not path.startswith(source.directory + '/') or path in paths
                    or not isinstance(node.get('name'), str) or not 0 < len(node['name'].strip()) <= 180
                    or not isinstance(legacy, str) or (legacy and (not valid_path(legacy)
                    or not legacy.startswith(source.directory + '/') or legacy in aliases))):
                raise ValidationError(msg('server.56b1b9cb5ccc'))
            by_id[identity] = node; paths.add(path)
            if legacy: aliases.add(legacy)
        ordered = []; visiting = set(); visited = set()
        def visit(identity, depth=0):
            if identity in visiting or depth >= 32:
                raise ValidationError(msg('server.2623f43bdff3'))
            if identity in visited: return
            visiting.add(identity)
            node = by_id[identity]; parent_id = node.get('parent_id', '')
            if parent_id:
                if parent_id not in by_id:
                    raise ValidationError(msg('server.1e43a5577cbd'))
                visit(parent_id, depth + 1)
                parent = by_id[parent_id]['path']
                if not node['path'].startswith(parent + '/'):
                    raise ValidationError(msg('server.6662e0e7e9aa'))
            else: parent = ''
            if 'parent' in node and node['parent'] != parent:
                raise ValidationError(msg('server.b45ddeda01bf'))
            node['parent'] = parent
            visiting.remove(identity); visited.add(identity); ordered.append(node)
        for identity in by_id: visit(identity)
        nodes = value['nodes'] = ordered
    paths = set(); depths = {}
    for node in nodes:
        if not isinstance(node, dict):
            raise ValidationError(msg('server.bc3a241b7754'))
        path = node.get('path'); parent = node.get('parent', '')
        if (not valid_path(path) or not path.startswith(source.directory + '/') or path in paths
                or not isinstance(node.get('name'), str) or not 0 < len(node['name'].strip()) <= 180
                or not isinstance(parent, str)
                or (parent and (parent not in paths or not path.startswith(parent + '/')))):
            raise ValidationError(msg('server.9c6c7b39b834'))
        paths.add(path)
        depths[path] = depths.get(parent, 0) + 1
        if depths[path] > 32:
            raise ValidationError(msg('server.1bc9dabc72dc'))
    return copy.deepcopy(value)


def resolve_folders(source, mapping, allow_legacy_preview=False):
    """Resolve explicitly, fail before mutation on collisions or effective local cycles."""
    folders = list(Component.objects.filter(source=source))
    by_path = {f.source_path: f for f in folders}
    by_id = {f.source_node_id: f for f in folders if f.source_node_id}
    if mapping.get('schema', 1) != 2 and by_id and not allow_legacy_preview:
        raise ValidationError(msg('server.9727db89a695'))
    result = {}; claimed = set()
    for node in mapping.get('nodes', []):
        if mapping.get('schema') == 2:
            folder = by_id.get(node['id'])
            if folder is None and node.get('legacy_path'):
                folder = by_path.get(node['legacy_path'])
                if folder and folder.source_node_id:
                    raise ValidationError(msg('server.61d054792494'))
            occupant = by_path.get(node['path'])
            if occupant and occupant != folder:
                raise ValidationError(msg('server.24e6263935c9'))
        else:
            folder = by_path.get(node['path'])
        if folder:
            if folder.id in claimed or folder.redirect_to_id:
                raise ValidationError(msg('server.e1c5094c3721'))
            claimed.add(folder.id)
        result[node['path']] = folder
    # Include manual descendants and preserved local parents, not just the manifest.
    parents = {str(f.id): str(f.parent_id) if f.parent_id else None
               for f in Component.objects.filter(project=source.project)}
    keys = {path: str(f.id) if f else '@new:' + path for path, f in result.items()}
    for node in mapping.get('nodes', []):
        folder = result[node['path']]
        if not folder or not folder.local_override:
            parents[keys[node['path']]] = keys[node['parent']] if node.get('parent') else (
                str(source.parent_id) if source.parent_id else None)
    done = set()
    for key in parents:
        seen = set(); cursor = key
        while cursor and cursor not in done:
            if cursor in seen: raise ValidationError(msg('server.4ab128333f2a'))
            seen.add(cursor); cursor = parents.get(cursor)
        done.update(seen)
    return result


def mapped_node(source, path):
    matches = [n for n in source.component_map.get('nodes', []) if path.startswith(n['path'] + '/')]
    return max(matches, key=lambda n: len(n['path'])) if matches else None


def ensure_mapped_folder(source, path):
    node = mapped_node(source, path)
    if node is None:
        folder, _ = Component.objects.get_or_create(source=source, source_path='@unmapped', defaults={
            'project': source.project, 'parent': source.parent, 'name': msg('server.c960261865a2'),
            'source_name': msg('server.c960261865a2')})
        return folder
    existing = Component.objects.filter(source=source, source_path=node['path']).first()
    if existing and (source.component_map.get('schema') != 2 or existing.source_node_id == node['id']):
        return existing
    ensure_declared_folders(source)
    return Component.objects.get(source=source, source_path=node['path'])


def ensure_declared_folders(source):
    resolved = resolve_folders(source, source.component_map)
    completed = {}
    for node in source.component_map.get('nodes', []):
        parent = completed[node['parent']] if node.get('parent') else source.parent
        folder = resolved[node['path']]
        if folder is None:
            folder = Component(project=source.project, source=source)
        if not folder.local_override:
            folder.name = node['name']; folder.parent = parent; folder.archived = False
        folder.source_name = node['name']; folder.source_path = node['path']
        if source.component_map.get('schema') == 2: folder.source_node_id = node['id']
        folder.save(); completed[node['path']] = folder


@transaction.atomic
def repair_source(source_id, component_map, user, apply=False, expected_revision=None):
    """Preview by default. Append catalog revisions; retain old versions and all executions."""
    from .catalog import current_versions
    source = AutomationSource.objects.select_for_update().get(pk=source_id)
    if expected_revision is not None and source.revision != expected_revision:
        raise Conflict(msg('server.88cbc213c59e'))
    mapping = validate_map(source, component_map)
    changed_map = source.component_map != mapping
    source.component_map = mapping
    existing = resolve_folders(source, mapping)
    folder_plan = []
    for node in mapping.get('nodes', []):
        folder = existing.get(node['path'])
        parent = existing.get(node.get('parent')) if node.get('parent') else source.parent
        folder_plan.append({'path': node['path'], 'id': str(folder.id) if folder else None,
            'name': node['name'], 'parent_path': node.get('parent', ''),
            'old_name': folder.name if folder else None,
            'old_parent': str(folder.parent_id) if folder and folder.parent_id else None,
            'preserve_override': bool(folder and folder.local_override),
            'action': 'create' if not folder else 'preserve_override' if folder.local_override else
                      'update' if folder.name != node['name'] or folder.parent_id != (parent.id if parent else None) or folder.archived else 'unchanged'})
    tests = list(AutomationTest.objects.filter(source=source).select_related('case'))
    if apply:
        ensure_declared_folders(source)
    plan = []
    for test in tests:
        path = test.data.get('path', '')
        node = mapped_node(source, path)
        latest = test.case.versions.order_by('-number').first()
        old_folders = list(latest.components.all()) if latest else []
        overrides = [f for f in old_folders if f.source_id == source.id and f.local_override]
        manual_folders = [f for f in old_folders if f.source_id != source.id]
        imported_folders = [f for f in old_folders if f.source_id == source.id]
        target = node['path'] if node else '@unmapped'
        needs_revision = latest and latest.state == 'catalog' and not overrides and (
            len(imported_folders) != 1 or imported_folders[0].source_path != target)
        plan.append({'case_id': str(test.case_id), 'automation_id': test.automation_id,
                     'path': path, 'component_path': target, 'mapped': node is not None,
                     'preserve_override': bool(overrides), 'new_version': bool(needs_revision)})
        if apply:
            folder = ensure_mapped_folder(source, path)
            if needs_revision:
                version = CaseVersion.objects.create(case=test.case, number=latest.number + 1,
                    author=user, state='catalog', title=latest.title, payload=copy.deepcopy(latest.payload),
                    template_snapshot=copy.deepcopy(latest.template_snapshot))
                version.components.set([folder, *manual_folders]); test.case.components.set([folder, *manual_folders])
    archived = []
    if apply:
        source.revision += int(changed_map)
        source.save(update_fields=['component_map', 'revision', 'updated_at'])
        declared = {n['path'] for n in mapping.get('nodes', [])} | {'@unmapped'}
        # Historical associations remain valid. Manual nodes/overrides and their ancestors stay visible.
        current_ids = list(current_versions().filter(case__project=source.project).values_list('id', flat=True))
        candidates = list(Component.objects.filter(source=source, archived=False, local_override=False).exclude(source_path__in=declared))
        while candidates:
            removable = [f for f in candidates if not Component.objects.filter(parent=f, archived=False).exists()
                         and not f.case_versions.filter(id__in=current_ids).exists()]
            if not removable:
                break
            for folder in removable:
                folder.archived = True; folder.save(update_fields=['archived'])
                archived.append(str(folder.id)); candidates.remove(folder)
        audit(user, source.project, 'catalog.repair-components', source.id,
              {'map_commit': mapping.get('commit'), 'new_versions': sum(p['new_version'] for p in plan),
               'archived_folders': archived})
    return {'source': str(source.id), 'revision': source.revision, 'applied': apply,
            'mapping_changed': changed_map, 'folders': folder_plan, 'tests': plan, 'archived_folders': archived}
