"""Catalog provenance and repairs must preserve test identity and historical evidence."""
import copy
import pytest
from rest_framework.exceptions import ValidationError
from tms.models import AutomationSource, AutomationTest, Component, CaseVersion, CatalogSnapshot, Execution
from tms.source_catalog import prepare, apply_snapshot
from tms.component_mapping import repair_source, validate_map
from tms.serializers import VersionSerializer


PATH = 'Atlas/components/store_backend/rest_api/ptt/api/test_status.py'
ROOT = 'Atlas/components/store_backend'
LEAF = ROOT + '/rest_api'


def mapping():
    return {'schema': 1, 'commit': 'a' * 40, 'evidence': 'https://gitlab.example/team/tests/-/blob/' + 'a' * 40 + '/components.json',
            'status': 'provisional', 'nodes': [{'path': ROOT, 'name': 'Store Backend'},
            {'path': LEAF, 'parent': ROOT, 'name': 'REST API'}]}


@pytest.fixture
def imported(world):
    source = AutomationSource.objects.create(project=world.project, name='Store Python Tests',
        repository_url='https://gitlab.example/team/tests', branch='dev', directory='Atlas',
        updated_by=world.users['owner'])
    snapshot = CatalogSnapshot.objects.create(source=source, author=world.users['owner'],
        source_revision=source.revision, branch='dev')
    prepare(snapshot, {'schema': 1, 'branch': 'dev', 'commit': 'a' * 40, 'profile': 'static', 'complete': False,
        'tests': [{'automation_id': 'status.runtime', 'path': PATH, 'title': 'test_status',
                   'description': 'Status includes runtime data.', 'provisional': False}]})
    apply_snapshot(snapshot.id, world.users['owner'])
    return source, AutomationTest.objects.get(source=source), snapshot


def legacy_tree(source, test):
    parent = None
    for path, name in [('Atlas', 'Atlas'), ('Atlas/components', 'components'), (ROOT, 'store_backend'),
                       (LEAF, 'rest_api'), (LEAF + '/ptt', 'ptt'), (LEAF + '/ptt/api', 'api')]:
        parent = Component.objects.create(project=source.project, source=source, source_path=path,
                                          source_name=name, name=name, parent=parent)
    version = test.case.versions.get()
    version.components.set([parent]); test.case.components.set([parent])
    return version, parent


def test_unmapped_paths_do_not_invent_components(imported):
    source, test, _ = imported
    assert list(Component.objects.filter(source=source).values_list('source_path', flat=True)) == ['@unmapped']
    data = VersionSerializer(test.case.versions.get()).data
    assert data['execution_kind'] == 'auto'
    assert data['automation_info']['component_status'] == 'unmapped'
    assert data['automation_info']['discovery'] == 'static'
    assert not data['automation_info']['complete']


def test_provenance_keeps_original_branch_sha_and_docstring(imported):
    source, test, snapshot = imported
    version = test.case.versions.get()
    # Simulate records predating the richer payload. Their accepted snapshot remains the evidence.
    version.payload['automation'] = {k: v for k, v in version.payload['automation'].items()
                                     if k in ('source', 'automation_id', 'commit', 'path', 'provisional')}
    version.save()
    source.branch = 'new-branch'; source.save()
    test.commit = 'b' * 40; test.data['description'] = 'New meaning'; test.save()
    info = VersionSerializer(version).data['automation_info']
    assert info['branch'] == 'dev'
    assert info['commit'] == 'a' * 40
    assert info['description'] == 'Status includes runtime data.'
    assert info['source_url'] == source.repository_url + '/-/blob/' + 'a' * 40 + '/' + PATH
    assert info['automation_id'] == 'status.runtime'


def test_repair_preview_is_read_only(imported, world):
    source, test, _ = imported
    old, folder = legacy_tree(source, test)
    before = list(Component.objects.values('id', 'parent_id', 'name', 'archived'))
    report = repair_source(source.id, mapping(), world.users['owner'])
    assert report['tests'][0]['new_version']
    assert report['tests'][0]['component_path'] == LEAF
    assert list(Component.objects.values('id', 'parent_id', 'name', 'archived')) == before
    assert test.case.versions.count() == 1
    source.refresh_from_db(); assert source.component_map == {}


def test_repair_preserves_ids_old_versions_local_neighbors_and_evidence(imported, world, run):
    source, test, _ = imported
    original, technical = legacy_tree(source, test)
    product = Component.objects.get(source=source, source_path=ROOT)
    leaf = Component.objects.get(source=source, source_path=LEAF)
    local = Component.objects.create(project=source.project, parent=leaf, name='Ручные проверки')
    snapshots = list(Execution.objects.values('id', 'snapshot', 'results'))
    payload = copy.deepcopy(original.payload)
    report = repair_source(source.id, mapping(), world.users['owner'], apply=True, expected_revision=1)
    current = test.case.versions.order_by('-number').first()
    assert current.id != original.id and current.number == 2
    assert list(current.components.values_list('id', flat=True)) == [leaf.id]
    original.refresh_from_db(); assert original.payload == payload
    assert list(original.components.values_list('id', flat=True)) == [technical.id]
    local.refresh_from_db(); assert local.parent_id == leaf.id
    product.refresh_from_db(); assert product.parent_id is None and product.name == 'Store Backend'
    assert AutomationTest.objects.get(pk=test.id).case_id == test.case_id
    assert list(Execution.objects.values('id', 'snapshot', 'results')) == snapshots
    technical.refresh_from_db(); assert technical.archived
    again = repair_source(source.id, mapping(), world.users['owner'], apply=True, expected_revision=2)
    assert not again['tests'][0]['new_version']
    assert test.case.versions.count() == 2


def test_repair_keeps_overrides_and_manual_child_of_technical_folder(imported, world):
    source, test, _ = imported
    original, technical = legacy_tree(source, test)
    technical.local_override = True; technical.name = 'Моя папка'; technical.save()
    neighbor = Component.objects.create(project=source.project, parent=technical, name='Свои кейсы')
    report = repair_source(source.id, mapping(), world.users['owner'], apply=True)
    assert report['tests'][0]['preserve_override']
    assert test.case.versions.count() == 1
    technical.refresh_from_db(); neighbor.refresh_from_db()
    assert technical.name == 'Моя папка' and not technical.archived
    assert neighbor.parent_id == technical.id


def test_repair_never_rewrites_approved_version(imported, world):
    source, test, _ = imported
    original, folder = legacy_tree(source, test)
    original.state = 'approved'; original.save()
    repair_source(source.id, mapping(), world.users['owner'], apply=True)
    assert test.case.versions.count() == 1
    assert list(original.components.values_list('id', flat=True)) == [folder.id]
    folder.refresh_from_db(); assert not folder.archived


def test_repair_retains_manual_classification_on_automated_case(imported, world):
    source, test, _ = imported
    original, folder = legacy_tree(source, test)
    manual = Component.objects.create(project=source.project, name='Приёмка команды')
    original.components.add(manual)
    repair_source(source.id, mapping(), world.users['owner'], apply=True)
    current = test.case.versions.order_by('-number').first()
    assert set(current.components.values_list('source_path', flat=True)) == {LEAF, ''}
    assert manual in current.components.all()
    assert manual in original.components.all()


@pytest.mark.parametrize('node', [
    {'path': '../wrong', 'name': 'Bad'},
    {'path': ROOT, 'name': 'Loop', 'parent': ROOT},
    {'path': ROOT, 'name': 'Missing', 'parent': 'Atlas/missing'},
    {'path': 'other/root', 'name': 'Outside'},
])
def test_component_contract_rejects_unsafe_or_cyclic_mapping(imported, node):
    source, _, _ = imported
    invalid = mapping(); invalid['nodes'] = [node]
    with pytest.raises(ValidationError):
        validate_map(source, invalid)


def test_source_without_docstring_does_not_fabricate_description(imported):
    _, test, _ = imported
    version = test.case.versions.get(); version.payload['description'] = ''; version.save()
    assert VersionSerializer(version).data['automation_info']['description'] == ''


def test_catalog_info_available_from_both_list_and_detail(imported, world):
    _, test, _ = imported
    version = test.case.versions.get()
    client = world.clients['owner']
    detail = client.get(f'/api/v1/versions/{version.id}/')
    listing = client.get('/api/v1/versions/', {'project': str(world.project.id)})
    assert detail.status_code == listing.status_code == 200
    row = next(x for x in listing.data['results'] if x['id'] == str(version.id))
    assert row['automation_info'] == detail.data['automation_info']
    assert row['execution_kind'] == detail.data['execution_kind'] == 'auto'
