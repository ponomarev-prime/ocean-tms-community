"""Project map integrity, ACL and optimistic writes on the shared product model."""
import pytest
from tms.models import Project, Component, DeliveryComponent, CaseVersion, Audit


def card_url(world):
    return f'/api/v1/projects/{world.project.pk}/card/'


def create(world, **fields):
    r = world.clients['owner'].post('/api/v1/delivery-components/', {
        'project': str(world.project.pk), 'name': 'store_ui', **fields,
    }, format='json')
    assert r.status_code == 201, r.data
    return r.data


def test_passport_preserves_key_and_conflict_and_audit(world):
    owner = world.clients['owner']
    original = owner.get(card_url(world)).data['project']
    data = {**original, 'name': 'Store product', 'key': 'MUST-NOT-CHANGE',
            'description': 'Operator workflows', 'resources': [
                {'kind': 'repository', 'title': 'Product code', 'url': 'https://gitlab.example/product/ui'}]}
    saved = owner.put(card_url(world), data, format='json')
    assert saved.status_code == 200, saved.data
    assert saved.data['project']['key'] == original['key']
    assert saved.data['project']['revision'] == original['revision'] + 1
    assert saved.data['project']['description'] == 'Operator workflows'
    assert owner.put(card_url(world), data, format='json').status_code == 409
    assert Audit.objects.filter(action='project.card.update', project=world.project).count() == 1


@pytest.mark.parametrize('role,status', [('editor',403), ('viewer',403), ('outsider',404)])
def test_passport_write_is_owner_only(world, role, status):
    c = world.clients[role]
    response = c.put(card_url(world), {'revision': 1, 'name': 'bad', 'description': '', 'resources': []}, format='json')
    assert response.status_code == status
    assert c.get(card_url(world)).status_code == (404 if role == 'outsider' else 200)
    world.project.refresh_from_db()
    assert world.project.revision == 1


@pytest.mark.parametrize('url', ['javascript:alert(1)', 'file:///tmp/secret', 'https://user:secret@example.com/path'])
def test_resource_rejects_unsafe_urls(world, url):
    r = world.clients['owner'].put(card_url(world), {'revision': 1, 'name': 'Store', 'description': '',
        'resources': [{'kind': 'documentation', 'title': 'Bad', 'url': url}]}, format='json')
    assert r.status_code == 400
    assert not Audit.objects.filter(action='project.card.update').exists()


def test_component_tree_cycle_cross_project_and_conflict(world):
    parent = create(world)
    child = create(world, name='snapshots', parent=parent['id'])
    client = world.clients['owner']
    url = f'/api/v1/delivery-components/{parent["id"]}/'
    assert client.patch(url, {'revision':1,'parent':child['id']}, format='json').status_code == 400
    foreign = Project.objects.create(name='Other', key='OTHER')
    node = DeliveryComponent.objects.create(project=foreign, name='foreign')
    folder = Component.objects.create(project=foreign, name='foreign')
    for data in [{'parent':str(node.pk)}, {'folders':[str(folder.pk)]}, {'services':'ui'}]:
        assert client.patch(url, {'revision':1, **data}, format='json').status_code == 400
    saved = client.patch(url, {'revision':1,'description':'UI delivery'}, format='json')
    assert saved.status_code == 200 and saved.data['revision'] == 2
    assert client.patch(url, {'revision':1,'description':'stale'}, format='json').status_code == 409
    assert world.clients['viewer'].patch(url, {'revision':2,'name':'no'}, format='json').status_code == 403
    assert world.clients['outsider'].get(url).status_code == 404


def test_map_unions_descendants_and_does_not_modify_library_or_versions(world, scenario, run):
    root = Component.objects.create(project=world.project, name='store_ui')
    folder = Component.objects.create(project=world.project, parent=root, name='snapshots')
    version = CaseVersion.objects.get(pk=scenario['id'])
    version.components.add(folder)
    version.case.components.add(folder)
    parent = create(world, folders=[str(root.pk)])
    create(world, name='snapshots', parent=parent['id'], folders=[str(folder.pk)])
    before = world.clients['owner'].get(f'/api/v1/executions/?run={run["id"]}').data
    card = world.clients['owner'].get(card_url(world)).data
    assert [c['coverage']['cases'] for c in card['components']] == [1, 1]
    assert all(c['coverage']['manual'] == 1 and c['coverage']['approved'] == 1 for c in card['components'])
    assert Component.objects.get(pk=folder.pk).name == 'snapshots'
    assert world.clients['owner'].get(f'/api/v1/executions/?run={run["id"]}').data == before
    assert card['sources'] == []
    assert card['owners'][0]['user__username'] == 'pytest-owner'


def test_source_status_omits_credentials_and_distinguishes_checked_revision(world):
    from tms.models import AutomationSource, CatalogSnapshot
    source = AutomationSource.objects.create(project=world.project, name='Store Python Tests',
        repository_url='https://gitlab.example/tests', branch='dev', updated_by=world.users['owner'])
    CatalogSnapshot.objects.create(source=source, author=world.users['owner'], source_revision=1,
        state='applied', branch='dev', commit='a'*40, profile='static')
    CatalogSnapshot.objects.create(source=source, author=world.users['owner'], source_revision=1,
        state='ready', branch='dev', commit='b'*40, profile='static')
    row = world.clients['viewer'].get(card_url(world)).data['sources'][0]
    assert row['accepted_commit'] == 'a'*40 and row['checked_commit'] == 'b'*40
    assert not row['complete']
    assert 'credential' not in row and 'verification' not in row


def test_product_folder_link_survives_library_consolidation(world, scenario):
    old = Component.objects.create(project=world.project, name='old_ui')
    target = Component.objects.create(project=world.project, name='store_ui')
    version = CaseVersion.objects.get(pk=scenario['id'])
    version.components.add(old)
    product = create(world, folders=[str(old.pk)])
    old.redirect_to = target
    old.archived = True
    old.save()
    row = world.clients['owner'].get(card_url(world)).data['components'][0]
    assert row['id'] == product['id']
    assert row['folders'] == [str(target.pk)]
    assert row['coverage']['cases'] == 1
    # Approved history still retains its original association.
    assert list(version.components.values_list('pk', flat=True)) == [old.pk]


def test_commit_metadata_matches_accepted_snapshot_and_omits_private_fields(world):
    from tms.models import AutomationSource, CatalogSnapshot
    from tms.source_catalog import prepare
    from rest_framework.exceptions import ValidationError
    source = AutomationSource.objects.create(project=world.project, name='Tests', repository_url='https://gitlab.example/repo', branch='dev', updated_by=world.users['owner'])
    snap = CatalogSnapshot.objects.create(source=source, author=world.users['owner'], source_revision=1, branch='dev')
    payload = {'schema':1, 'commit':'a'*40, 'branch':'dev', 'tests':[], 'commit_metadata':{'id':'a'*40, 'title':'Readable commit', 'author_name':'Author', 'committer_name':'Merger', 'authored_date':'2026-10-01T12:00:00+03:00', 'committed_date':'2026-10-02T12:00:00+03:00', 'author_email':'private@example.com', 'token':'never expose'}}
    prepare(snap, payload)
    snap.state='applied';snap.save()
    CatalogSnapshot.objects.create(source=source, author=world.users['owner'], source_revision=1, branch='dev', commit='b'*40, state='preview', commit_metadata={'title':'Not accepted'})
    row=world.clients['viewer'].get(card_url(world)).data['sources'][0]
    assert row['commit_metadata']['title']=='Readable commit'
    assert row['commit_metadata']['author_name']=='Author'
    assert row['commit_metadata']['committer_name']=='Merger'
    assert row['commit_url'].endswith('/-/commit/'+'a'*40)
    assert 'private@example.com' not in str(row) and 'never expose' not in str(row)
    for metadata in [{'id':'b'*40}, {'id':'a'*40,'authored_date':'yesterday'}, {'id':'a'*40,'committed_date':'2026-10-02T12:00:00'}, {'id':'a'*40,'title':[]}]:
        with pytest.raises(ValidationError):
            prepare(snap,{**payload,'commit_metadata':metadata})
