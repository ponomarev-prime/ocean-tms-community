from tms.presentation import msg
"""Pinned component-map previews, independent of catalog test acceptance."""
import copy
from rest_framework.exceptions import ValidationError
from .models import Component
from .component_mapping import validate_map, ensure_declared_folders, resolve_folders
from .domain import Conflict


def structure_fingerprint(source):
    from .source_catalog import fingerprint
    nodes=list(Component.objects.filter(source=source).order_by('source_path').values(
        'source_path','source_node_id','source_name','name','parent_id','archived','local_override'))
    for node in nodes:
        node['parent_id']=str(node['parent_id'] or '')
    return fingerprint({'map':source.component_map,'parent':str(source.parent_id or ''),'nodes':nodes})


def prepare_structure(snapshot, payload):
    source=snapshot.source
    supplied=payload.get('component_map')
    if supplied is not None:
        mapping=validate_map(source,supplied)
        if mapping and mapping['commit']!=payload['commit']:
            raise ValidationError(msg('server.0a34e60626f6'))
    else:
        mapping=copy.deepcopy(source.component_map)
        snapshot.diagnostics=[*snapshot.diagnostics, {'message':
            msg('server.7ff0a7665e86')}]
    current={c.source_path:c for c in Component.objects.filter(source=source,archived=False)}
    previous={n['path']:n for n in source.component_map.get('nodes',[])}
    previous_ids={n['id']:n for n in source.component_map.get('nodes',[]) if n.get('id')}
    legacy_preview=mapping.get('schema',1)!=2 and Component.objects.filter(source=source).exclude(source_node_id='').exists()
    if legacy_preview:
        snapshot.diagnostics=[*snapshot.diagnostics, {'message':
            msg('server.9d078441c058')}]
    resolved=resolve_folders(source,mapping,allow_legacy_preview=legacy_preview)
    changes=[]
    retained=set()
    for node in mapping.get('nodes',[]):
        old=resolved[node['path']]
        before=previous_ids.get(node.get('id')) or previous.get(old.source_path if old else node['path'])
        if old:retained.add(old.source_path)
        changed=old and (old.source_path!=node['path'] or old.source_name!=node['name']
            or (before or {}).get('parent','')!=node.get('parent',''))
        changes.append({'path':node['path'],'name':node['name'],
            'kind':'new' if old is None else 'changed' if changed else 'unchanged',
            'source_node_id':node.get('id',''), 'component_id':str(old.id) if old else None,
            'before_path':old.source_path if old else '',
            'identity_migration':bool(old and node.get('id') and not old.source_node_id),
            'local_override':bool(old and old.local_override),
            'before_name':old.name if old else '', 'before_parent':str(old.parent_id or '') if old else ''})
    declared={n['path'] for n in mapping.get('nodes',[])}
    for path,node in previous.items():
        if path not in declared and path not in retained:
            changes.append({'path':path,'name':node['name'],'kind':'missing',
                'local_override':bool(current.get(path) and current[path].local_override)})
    snapshot.structure_map=mapping
    snapshot.structure_diff=changes
    snapshot.structure_before=structure_fingerprint(source)


def apply_structure(snapshot, source):
    if snapshot.structure_before and structure_fingerprint(source)!=snapshot.structure_before:
        raise Conflict(msg('server.8a7014ab859b'))
    # Old snapshots predate independent structure acceptance; retain their configured map.
    mapping=snapshot.structure_map if snapshot.structure_before else source.component_map
    if source.component_map!=mapping:
        source.component_map=copy.deepcopy(mapping)
        source.revision+=1
        source.save(update_fields=['component_map','revision','updated_at'])
        snapshot.source_revision=source.revision
    ensure_declared_folders(source)
    # Missing nodes and local children remain. They may contain reviewed manual evidence.
