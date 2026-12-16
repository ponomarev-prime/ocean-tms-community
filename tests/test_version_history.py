"""Historical inspection/restoration cannot rewrite approval or execution evidence."""
import copy

import pytest

from tms.models import Attachment, Audit, Case, CaseVersion, Component, Execution, Project, ProjectTemplate, Suite, SuiteRevision


def url(version, action):
    return f'/api/v1/versions/{version["id"]}/{action}/'


def restore_body(client, version):
    response = client.get(url(version, 'history'))
    assert response.status_code == 200, response.data
    return {'revision': version['revision'], 'latest_version_id': response.data['latest_version_id'],
            'latest_revision': response.data['latest_revision']}


def approved_successor(world, scenario):
    owner = world.clients['owner']
    created = owner.post(url(scenario, 'transition'), {'action': 'clone'}, format='json')
    assert created.status_code == 200, created.data
    version = created.data
    payload = copy.deepcopy(version['payload'])
    payload['description'] = 'Later observed behavior'
    payload['steps'][1]['action'] = 'Updated expected page'
    changed = owner.patch(f'/api/v1/versions/{version["id"]}/', {
        'revision': version['revision'], 'title': 'New approved scenario', 'payload': payload}, format='json')
    assert changed.status_code == 200, changed.data
    assert owner.post(url(version, 'transition'), {'action': 'submit'}, format='json').status_code == 200
    approved = world.clients['editor'].post(url(version, 'transition'), {'action': 'approve'}, format='json')
    assert approved.status_code == 200, approved.data
    return approved.data


def test_history_contains_case_versions_and_review_events_without_list_filters(world, scenario):
    successor = approved_successor(world, scenario)
    response = world.clients['viewer'].get(url(scenario, 'history'), {'latest': '1'})
    assert response.status_code == 200
    history = response.data
    assert history['latest_approved_id'] == successor['id']
    assert history['latest_version_id'] == successor['id']
    assert history['selected_version_id'] == scenario['id']
    assert history['latest_draft_id'] is None and history['unfinished_version_id'] is None
    assert [v['number'] for v in history['versions']] == [2, 1]
    assert all(not v['can_restore'] and v['restore_block_reason'] == 'read_only' for v in history['versions'])
    assert history['versions'][0]['reviewer']['username'] == 'pytest-editor'
    assert history['versions'][0]['author']['username'] == 'pytest-owner'
    assert history['versions'][0]['events'][-1]['action'] == 'version.approve'
    assert not history['can_edit'] and not history['archived']


def test_rejection_reason_is_in_history(world, scenario):
    owner = world.clients['owner']
    draft = owner.post(url(scenario, 'transition'), {'action': 'clone'}, format='json').data
    owner.post(url(draft, 'transition'), {'action': 'submit'}, format='json')
    rejected = world.clients['editor'].post(url(draft, 'transition'),
                                           {'action': 'reject', 'comment': 'Expected result lacks evidence'}, format='json')
    assert rejected.status_code == 200
    history = owner.get(url(scenario, 'history')).data
    assert history['latest_draft_id'] == draft['id']
    row = history['versions'][0]
    assert row['can_edit'] and row['events'][-1]['comment'] == 'Expected result lacks evidence'
    assert history['versions'][1]['restore_block_reason'] == 'unfinished_version'


def test_compare_reports_stable_step_edits_moves_and_distinguishes_absent_from_null(world, scenario):
    original = CaseVersion.objects.get(pk=scenario['id'])
    payload = copy.deepcopy(original.payload)
    payload['description'] = 'Specific observation'
    payload['nullable'] = None
    a, ae, b, be = payload['steps']
    ae['action'] = 'Changed expected result'
    payload['steps'] = [b, be, a, ae, {'id': 'new-action', 'kind': 'action', 'action': 'Record evidence'}]
    newer = CaseVersion.objects.create(case=original.case, number=2, author=world.users['owner'],
                                       title='Reordered', payload=payload, template_snapshot=original.template_snapshot)
    response = world.clients['viewer'].get(f'/api/v1/versions/{newer.id}/compare/', {'other': str(original.id)})
    assert response.status_code == 200
    data = response.data
    assert data['before']['id'] == str(original.id) and data['after']['id'] == str(newer.id)
    assert not data['identical']
    assert {'field': 'payload.nullable', 'kind': 'added', 'before': None, 'after': None} in data['fields']
    assert data['steps']['added'][0]['id'] == 'new-action'
    assert data['steps']['changed'][0]['id'] == 'open-check'
    assert {s['id'] for s in data['steps']['moved']} == {'open', 'open-check', 'navigate', 'navigate-check'}
    assert data['steps']['removed'] == []


def test_compare_insert_does_not_invent_reorder_and_reports_removal(world, scenario):
    original = CaseVersion.objects.get(pk=scenario['id'])
    payload = copy.deepcopy(original.payload)
    removed = payload['steps'].pop()
    payload['steps'].insert(0, {'id': 'setup', 'kind': 'action', 'action': 'Set up test'})
    newer = CaseVersion.objects.create(case=original.case, number=2, author=world.users['owner'],
                                       title=original.title, payload=payload, template_snapshot=original.template_snapshot)
    diff = world.clients['owner'].get(f'/api/v1/versions/{newer.id}/compare/', {'other': str(original.id)}).data
    assert diff['steps']['moved'] == []
    assert diff['steps']['removed'] == [removed]


def test_restore_new_draft_retains_ids_template_and_evidence_without_changing_frozen_run(world, scenario, execution):
    original = CaseVersion.objects.get(pk=scenario['id'])
    old_payload = copy.deepcopy(original.payload)
    old_template = copy.deepcopy(original.template_snapshot)
    from tms.case_templates import defaults
    new_modules = defaults()
    next(m for m in new_modules if m['id'] == 'notes')['enabled'] = False
    ProjectTemplate.objects.update_or_create(project=world.project, kind='case', defaults={
        'modules': new_modules, 'revision': 99, 'updated_by': world.users['owner']})
    component = Component.objects.create(project=world.project, name='Historic classification')
    original.components.add(component)
    original.case.components.add(component)
    component.archived = True
    component.save()
    attachment = Attachment.objects.create(project=world.project, version=original, author=world.users['owner'],
        name='Evidence.txt', file='synthetic/evidence.txt', sha256='a' * 64, size=12, step_id='open-check')
    suite = Suite.objects.create(project=world.project, name='Frozen release')
    frozen = SuiteRevision.objects.create(suite=suite, number=1, author=world.users['owner'],
                                          versions=[str(original.id)], selection={})
    successor = approved_successor(world, scenario)
    snapshot = copy.deepcopy(Execution.objects.get(pk=execution['id']).snapshot)
    client = world.clients['editor']
    response = client.post(url(scenario, 'restore'), restore_body(client, scenario), format='json')
    assert response.status_code == 201, response.data
    restored = CaseVersion.objects.get(pk=response.data['id'])
    assert restored.case_id == original.case_id and restored.number == 3 and restored.state == 'draft'
    assert restored.id not in (original.id, successor['id'])
    assert restored.payload == old_payload and restored.template_snapshot == old_template
    assert restored.reviewer_id is None and restored.approved_at is None and restored.revision == 1
    assert restored.contributors == [world.users['editor'].id]
    assert list(restored.components.all()) == [component]
    copied = Attachment.objects.get(version=restored)
    assert copied.id != attachment.id and copied.file.name == attachment.file.name
    assert copied.sha256 == attachment.sha256 and copied.step_id == attachment.step_id
    original.refresh_from_db()
    assert original.state == 'approved' and original.payload == old_payload and original.revision == scenario['revision']
    assert list(original.case.components.all()) == [component]
    frozen.refresh_from_db()
    assert frozen.versions == [str(original.id)]
    assert Execution.objects.get(pk=execution['id']).snapshot == snapshot
    assert str(Execution.objects.get(pk=execution['id']).version_id) == scenario['id']
    assert CaseVersion.objects.get(pk=successor['id']).payload != old_payload
    assert Audit.objects.get(action='version.restore', target=str(restored.id)).detail['source'] == scenario['id']
    assert client.get(url(scenario, 'history')).data['latest_approved_id'] == successor['id']


def test_restored_version_requires_independent_review(world, scenario):
    owner = world.clients['owner']
    restored = owner.post(url(scenario, 'restore'), restore_body(owner, scenario), format='json')
    assert restored.status_code == 201
    assert owner.post(url(restored.data, 'transition'), {'action': 'submit'}, format='json').status_code == 200
    assert owner.post(url(restored.data, 'transition'), {'action': 'approve'}, format='json').status_code == 403
    assert world.clients['editor'].post(url(restored.data, 'transition'), {'action': 'approve'}, format='json').status_code == 200


def test_original_author_can_review_new_restored_version_but_restorer_cannot(world, scenario):
    editor = world.clients['editor']
    restored = editor.post(url(scenario, 'restore'), restore_body(editor, scenario), format='json')
    assert restored.status_code == 201
    assert editor.post(url(restored.data, 'transition'), {'action': 'submit'}, format='json').status_code == 200
    assert editor.post(url(restored.data, 'transition'), {'action': 'approve'}, format='json').status_code == 403
    assert world.clients['owner'].post(url(restored.data, 'transition'), {'action': 'approve'}, format='json').status_code == 200
    source = CaseVersion.objects.get(pk=scenario['id'])
    assert source.author_id == world.users['owner'].id and source.state == 'approved'
    assert Audit.objects.get(action='version.restore', target=restored.data['id']).detail['source'] == scenario['id']


@pytest.mark.parametrize('mutation', ['missing', 'revision', 'latest_version_id', 'latest_revision'])
def test_restore_requires_both_selected_and_latest_revision_fences(world, scenario, mutation):
    client = world.clients['owner']
    body = restore_body(client, scenario)
    if mutation == 'missing':
        body = {}
    elif mutation == 'latest_version_id':
        body[mutation] = '00000000-0000-0000-0000-000000000000'
    else:
        body[mutation] += 1
    response = client.post(url(scenario, 'restore'), body, format='json')
    assert response.status_code == 409
    assert CaseVersion.objects.filter(case_id=scenario['case']).count() == 1


@pytest.mark.parametrize('state', ['draft', 'review'])
def test_restore_conflicts_with_unfinished_version_even_with_fresh_fence(world, scenario, state):
    client = world.clients['owner']
    draft = client.post(url(scenario, 'transition'), {'action': 'clone'}, format='json').data
    if state == 'review':
        assert client.post(url(draft, 'transition'), {'action': 'submit'}, format='json').status_code == 200
    response = client.post(url(scenario, 'restore'), restore_body(client, scenario), format='json')
    assert response.status_code == 409
    assert CaseVersion.objects.filter(case_id=scenario['case']).count() == 2


def test_restore_retry_does_not_duplicate_and_old_fence_stales_after_new_approval(world, scenario):
    client = world.clients['owner']
    stale = restore_body(client, scenario)
    approved_successor(world, scenario)
    assert client.post(url(scenario, 'restore'), stale, format='json').status_code == 409
    fresh = restore_body(client, scenario)
    first = client.post(url(scenario, 'restore'), fresh, format='json')
    assert first.status_code == 201
    assert client.post(url(scenario, 'restore'), fresh, format='json').status_code == 409
    assert CaseVersion.objects.filter(case_id=scenario['case']).count() == 3


def test_history_compare_and_restore_enforce_permissions_and_same_case(world, scenario):
    owner = world.clients['owner']
    for action in ('history', 'compare'):
        assert world.clients['outsider'].get(url(scenario, action), {'other': scenario['id']}).status_code == 404
    body = restore_body(owner, scenario)
    assert world.clients['outsider'].post(url(scenario, 'restore'), body, format='json').status_code == 404
    assert world.clients['viewer'].post(url(scenario, 'restore'), body, format='json').status_code == 403
    second = owner.post('/api/v1/versions/', {'project': str(world.project.id), 'title': 'Other case'}, format='json').data
    assert owner.get(url(scenario, 'compare'), {'other': second['id']}).status_code == 404
    foreign = Project.objects.create(name='Foreign', key='FOREIGN')
    foreign_case = Case.objects.create(project=foreign, key='FOREIGN-1')
    foreign_version = CaseVersion.objects.create(case=foreign_case, number=1, author=world.users['outsider'], title='Private')
    assert owner.get(url(scenario, 'compare'), {'other': str(foreign_version.id)}).status_code == 404
    assert owner.get(url(scenario, 'compare'), {'other': 'not-a-uuid'}).status_code == 400
    assert owner.get(url(scenario, 'compare')).status_code == 400
    assert owner.get(url(scenario, 'compare'), {'other': scenario['id']}).data['identical']


def test_restore_rejects_archived_and_nonapproved_source(world, scenario):
    client = world.clients['owner']
    original = CaseVersion.objects.get(pk=scenario['id'])
    original.case.archived = True
    original.case.save()
    response = client.post(url(scenario, 'restore'), restore_body(client, scenario), format='json')
    assert response.status_code == 409
    assert client.get(url(scenario, 'history')).data['archived']
    original.case.archived = False
    original.case.save()
    original.state = 'catalog'
    original.save()
    assert client.post(url(scenario, 'restore'), restore_body(client, scenario), format='json').status_code == 409
