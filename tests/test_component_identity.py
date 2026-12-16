"""Stable source nodes preserve user-owned scenarios and historical executions."""
import copy
import pytest
from tms.models import AutomationSource, AutomationTest, Component, CaseVersion
from test_catalog_campaigns import source, catalog, preview, apply


def mapping(source, sha='b', **node_changes):
    return {'schema': 2, 'commit': sha * 40, 'evidence': source['component_map']['evidence'],
            'nodes': [{'id': 'product.ui', 'path': 'Atlas/components/ui', 'name': 'ui',
                       'legacy_path': 'Atlas/components/ui', **node_changes}]}


def accept(world, source, value):
    snap = preview(world, source, catalog(source, commit=value['commit'], component_map=value))
    response = apply(world, snap, mode='structure')
    assert response.status_code == 200, response.data
    source['revision'] = response.data['source_revision']
    return snap


def test_v1_migration_rename_move_preserves_manual_auto_and_history(world, source, execution):
    from tms.models import Execution
    execution = Execution.objects.get(pk=execution['id'])
    assert apply(world, preview(world, source, catalog(source))).status_code == 200
    folder = Component.objects.get(source_id=source['id'])
    local = Component.objects.create(project=world.project, parent=folder, name='manual_checks')
    execution.version.components.add(folder)
    before = copy.deepcopy(execution.snapshot)
    history = list(CaseVersion.objects.order_by('id').values())
    auto = AutomationTest.objects.get()
    accepted = accept(world, source, mapping(source))
    assert accepted['structure_diff'][0]['identity_migration'] is True
    folder.refresh_from_db()
    assert folder.source_node_id == 'product.ui'
    moved = mapping(source, sha='c', path='Atlas/components/shell/views', name='views', parent_id='product.shell')
    # Unordered input is normalized, IDs are the parent relationship.
    moved['nodes'].append({'id': 'product.shell', 'path': 'Atlas/components/shell', 'name': 'shell'})
    accepted = accept(world, source, moved)
    delta = next(n for n in accepted['structure_diff'] if n['source_node_id'] == 'product.ui')
    assert delta['kind'] == 'changed' and delta['before_path'] == 'Atlas/components/ui'
    assert delta['component_id'] == str(folder.id)
    assert not any(n['kind'] == 'missing' for n in accepted['structure_diff'])
    folder.refresh_from_db(); local.refresh_from_db(); execution.refresh_from_db(); auto.refresh_from_db()
    assert folder.name == 'views' and folder.source_path == 'Atlas/components/shell/views'
    assert folder.parent.source_node_id == 'product.shell' and local.parent_id == folder.id
    assert execution.snapshot == before
    assert execution.version.components.filter(pk=folder.pk).exists()
    assert auto.case.components.filter(pk=folder.pk).exists()
    assert list(CaseVersion.objects.order_by('id').values()) == history
    assert apply(world, accepted, mode='structure').status_code == 200
    accept(world, source, moved)
    assert Component.objects.filter(source_id=source['id']).count() == 2
    assert list(CaseVersion.objects.order_by('id').values()) == history


def test_local_override_is_kept_while_source_path_moves(world, source):
    assert apply(world, preview(world, source, catalog(source)), mode='structure').status_code == 200
    accept(world, source, mapping(source))
    folder = Component.objects.get(source_id=source['id'])
    team = Component.objects.create(project=world.project, name='team')
    assert world.clients['owner'].patch(f'/api/v1/components/{folder.id}/',
        {'name': 'manual_ui', 'parent': str(team.id)}, format='json').status_code == 200
    accept(world, source, mapping(source, sha='c', path='Atlas/components/new_ui', name='new_ui'))
    folder.refresh_from_db()
    assert folder.name == 'manual_ui' and folder.parent_id == team.id
    assert folder.source_path == 'Atlas/components/new_ui' and folder.source_name == 'new_ui'


@pytest.mark.parametrize('mutation', [
    'duplicate_id', 'duplicate_path', 'unknown_parent', 'cycle', 'wrong_parent_path',
    'unsafe_path', 'bad_id', 'bad_parent_type', 'bad_legacy', 'unknown_schema', 'bool_schema', 'parent_disagreement',
])
def test_bad_v2_manifest_rejected_without_writes(world, source, mutation):
    value = mapping(source); node = value['nodes'][0]
    if mutation == 'duplicate_id': value['nodes'].append({**node, 'path': 'Atlas/components/other', 'legacy_path': ''})
    if mutation == 'duplicate_path': value['nodes'].append({**node, 'id': 'other', 'legacy_path': ''})
    if mutation == 'unknown_parent': node['parent_id'] = 'missing'
    if mutation == 'cycle': node['parent_id'] = node['id']
    if mutation == 'wrong_parent_path':
        node['parent_id'] = 'other'; value['nodes'].append({'id': 'other', 'path': 'Atlas/components/else', 'name': 'else'})
    if mutation == 'unsafe_path': node['path'] = 'Atlas/../ui'
    if mutation == 'bad_id': node['id'] = []
    if mutation == 'bad_parent_type': node['parent_id'] = []
    if mutation == 'bad_legacy': node['legacy_path'] = 'Other/ui'
    if mutation == 'unknown_schema': value['schema'] = 3
    if mutation == 'bool_schema': value['schema'] = True
    if mutation == 'parent_disagreement': node['parent'] = 'Atlas/other'
    response = world.clients['owner'].post(f'/api/v1/sources/{source["id"]}/preview/',
        {'revision': source['revision'], 'catalog': catalog(source, commit=value['commit'], component_map=value)}, format='json')
    assert response.status_code == 400, response.data
    assert not Component.objects.filter(source_id=source['id']).exists()


def test_explicit_legacy_mapping_required_and_identity_cannot_be_stolen(world, source):
    assert apply(world, preview(world, source, catalog(source)), mode='structure').status_code == 200
    for value in [mapping(source, legacy_path=''), mapping(source, legacy_path='Atlas/components/unknown')]:
        response = world.clients['owner'].post(f'/api/v1/sources/{source["id"]}/preview/',
            {'revision': source['revision'], 'catalog': catalog(source, commit=value['commit'], component_map=value)}, format='json')
        assert response.status_code == 400
    accept(world, source, mapping(source))
    value = mapping(source, sha='c', id='another_identity')
    response = world.clients['owner'].post(f'/api/v1/sources/{source["id"]}/preview/',
        {'revision': source['revision'], 'catalog': catalog(source, commit=value['commit'], component_map=value)}, format='json')
    assert response.status_code == 400
    assert Component.objects.get(source_id=source['id']).source_node_id == 'product.ui'


def test_downgrade_cannot_remove_identity_and_source_change_is_forbidden(world, source):
    accept(world, source, mapping(source))
    response = world.clients['owner'].post(f'/api/v1/sources/{source["id"]}/preview/',
        {'revision': source['revision'], 'catalog': catalog(source, component_map=source['component_map'])}, format='json')
    assert response.status_code == 201, response.data
    assert 'Историческая карта v1' in str(response.data['diagnostics'])
    assert apply(world, response.data, mode='structure').status_code == 400
    response = world.clients['owner'].patch(f'/api/v1/sources/{source["id"]}/',
        {'revision': source['revision'], 'repository_url': 'https://gitlab.example/foreign/repository'}, format='json')
    assert response.status_code == 400


def test_local_cycle_and_stale_preview_are_blocked(world, source):
    accept(world, source, mapping(source))
    folder = Component.objects.get(source_id=source['id'])
    other = Component.objects.create(project=world.project, source_id=source['id'], source_node_id='other',
        source_path='Atlas/components/other', source_name='other', name='other', parent=folder, local_override=True)
    value = mapping(source, sha='c', path='Atlas/components/other/ui', parent_id='other')
    value['nodes'].append({'id': 'other', 'path': other.source_path, 'name': 'other'})
    response = world.clients['owner'].post(f'/api/v1/sources/{source["id"]}/preview/',
        {'revision': source['revision'], 'catalog': catalog(source, commit=value['commit'], component_map=value)}, format='json')
    assert response.status_code == 400
    value = mapping(source, sha='c', path='Atlas/components/renamed')
    snap = preview(world, source, catalog(source, commit=value['commit'], component_map=value))
    world.clients['owner'].patch(f'/api/v1/components/{folder.id}/', {'name': 'Local'}, format='json')
    assert apply(world, snap, mode='structure').status_code == 409
    folder.refresh_from_db(); assert folder.source_path == 'Atlas/components/ui'


def test_ids_are_source_scoped_and_unauthorized_users_cannot_apply(world, source):
    accept(world, source, mapping(source))
    second = world.clients['owner'].post('/api/v1/sources/', {
        'project': str(world.project.id), 'name': 'Other tests', 'repository_url': 'https://gitlab.example/group/other',
        'branch': 'dev', 'directory': 'Atlas'}, format='json').data
    value = mapping(source)
    snap = preview(world, second, catalog(second, commit=value['commit'], component_map=value))
    for role, status in [('viewer', 403), ('outsider', 404)]:
        response = world.clients[role].post(f'/api/v1/catalog-snapshots/{snap["id"]}/apply/', {'mode': 'structure'}, format='json')
        assert response.status_code == status
    assert apply(world, snap, mode='structure').status_code == 200
    assert Component.objects.filter(source_node_id='product.ui').count() == 2


def test_depth_limit_and_missing_node_preserve_local_data(world, source):
    accept(world, source, mapping(source))
    folder = Component.objects.get(source_id=source['id'])
    local = Component.objects.create(project=world.project, name='manual', parent=folder)
    value = mapping(source, sha='c', id='different', path='Atlas/components/new', legacy_path='')
    snap = accept(world, source, value)
    assert any(n['kind'] == 'missing' for n in snap['structure_diff'])
    folder.refresh_from_db(); local.refresh_from_db()
    assert not folder.archived and local.parent_id == folder.id
    value['nodes'] = [{'id': f'n{i}', 'name': f'n{i}', 'path': 'Atlas/' + '/'.join(['x'] * (i + 1)),
                       'parent_id': f'n{i-1}' if i else ''} for i in range(33)]
    response = world.clients['owner'].post(f'/api/v1/sources/{source["id"]}/preview/',
        {'revision': source['revision'], 'catalog': catalog(source, commit=value['commit'], component_map=value)}, format='json')
    assert response.status_code == 400


def test_historical_v1_ci_delivery_survives_v2_structure(world, source, tmp_path):
    from test_result_identity import archive
    from tms.bundles import import_bundle
    from tms.models import ImportJob, Execution, CatalogSnapshot
    src = AutomationSource.objects.get(pk=source['id'])
    src.repository_url = 'https://gitlab.example/team/tests'; src.save()
    accept(world, source, mapping(source))
    folder = Component.objects.get(source=src)
    data = catalog(source, component_map=source['component_map'])
    job = ImportJob.objects.create(project=world.project, author=world.users['owner'])
    path = archive(tmp_path, 'a'*40, catalog=data)
    import_bundle(job, path); import_bundle(job, path)
    assert Execution.objects.count() == 1 and Execution.objects.get().status == 'FAILED'
    snap = CatalogSnapshot.objects.get(commit='a'*40)
    assert snap.state == 'preview' and 'Историческая карта v1' in str(snap.diagnostics)
    folder.refresh_from_db(); assert folder.source_node_id == 'product.ui'
