"""Suite composition must be honest, project scoped and identical to launch."""
import uuid

import pytest


def save_suite(world, selection):
    response = world.clients['owner'].post('/api/v1/suites/', {
        'project': str(world.project.id), 'name': 'Synthetic suite', 'selection': selection,
    }, format='json')
    assert response.status_code == 201, response.data
    return response.data


def preview(world, selection, query=''):
    return world.clients['owner'].post('/api/v1/suites/preview/' + query, {
        'project': str(world.project.id), 'selection': selection,
    }, format='json')


def test_preview_matches_execution_snapshot(world, scenario):
    from tms.models import Execution
    suite = save_suite(world, {'case_ids': [scenario['case']]})
    detail = world.clients['owner'].get(f'/api/v1/suites/{suite["id"]}/preview/')
    draft = preview(world, suite['selection'])
    assert detail.status_code == draft.status_code == 200
    assert detail.data == draft.data
    assert detail.data['count'] == 1
    assert detail.data['results'][0]['id'] == str(scenario['id'])
    run = world.clients['owner'].post('/api/v1/runs/', {
        'project': str(world.project.id), 'name': 'From suite', 'suite': suite['id'],
    }, format='json')
    assert run.status_code == 201, run.data
    executions = Execution.objects.filter(run_id=run.data['id'])
    assert {str(e.version_id) for e in executions} == {v['id'] for v in detail.data['results']}
    assert executions.get().snapshot['title'] == detail.data['results'][0]['title']


def test_empty_static_selection_never_falls_back_to_all(world, scenario):
    from tms.models import Run
    suite = save_suite(world, {'case_ids': []})
    assert preview(world, suite['selection']).data['count'] == 0
    run = world.clients['owner'].post('/api/v1/runs/', {
        'project': str(world.project.id), 'suite': suite['id'],
    }, format='json')
    assert run.status_code == 400
    assert Run.objects.count() == 0


@pytest.mark.parametrize('selection', [[], {'case_ids': 'bad'}, {'case_ids': ['bad']},
    {'case_ids': [str(uuid.uuid4())]}, {'component': str(uuid.uuid4())},
    {'component': 'invalid'}, {'type': 'unknown'}, {'search': []}, {'unexpected': True}])
def test_invalid_selection_cannot_be_saved_or_previewed(world, selection):
    from tms.models import Suite
    assert preview(world, selection).status_code == 400
    response = world.clients['owner'].post('/api/v1/suites/', {
        'project': str(world.project.id), 'name': 'Invalid', 'selection': selection,
    }, format='json')
    assert response.status_code == 400
    assert Suite.objects.count() == 0


def test_preview_access_and_write_permissions(world, scenario):
    suite = save_suite(world, {})
    url = f'/api/v1/suites/{suite["id"]}/preview/'
    assert world.clients['viewer'].get(url).status_code == 200
    assert world.clients['outsider'].get(url).status_code == 404
    data = {'project': str(world.project.id), 'name': 'Forbidden', 'selection': {}}
    for route in ('/api/v1/suites/', '/api/v1/suites/preview/'):
        assert world.clients['viewer'].post(route, data, format='json').status_code == 403


def test_descendants_archives_revisions_and_pagination(world, scenario):
    from tms.models import Component, Case, CaseVersion
    parent = Component.objects.create(project=world.project, name='Backend')
    child = Component.objects.create(project=world.project, parent=parent, name='SNMP')
    current = CaseVersion.objects.get(id=scenario['id'])
    current.components.add(child)
    # Explicit synthetic approved fixtures exercise selection, not the review workflow.
    case = Case.objects.create(project=world.project, key='REG-OTHER')
    other = CaseVersion.objects.create(case=case, number=1, state='approved', title='Zebra',
        author=world.users['owner'], payload={'type': 'ui', 'links': [{'external_id': 'QA-1'}]})
    other.components.add(parent)
    CaseVersion.objects.create(case=current.case, number=2, state='draft', title='Unapproved edit', author=world.users['owner'])
    selection = {'component': str(parent.id)}
    assert preview(world, selection).data['count'] == 2
    pages = [preview(world, selection, f'?limit=1&offset={n}').data for n in (0, 1)]
    assert all(p['count'] == 2 and len(p['results']) == 1 for p in pages)
    assert {p['results'][0]['id'] for p in pages} == {str(current.id), str(other.id)}
    assert preview(world, {'case_ids': [str(current.case_id)]}).data['count'] == 1
    assert preview(world, {'type': 'ui', 'external_id': 'QA-1'}).data['results'][0]['id'] == str(other.id)
    assert preview(world, {'search': 'no such case'}).data['count'] == 0
    case.archived = True
    case.save(update_fields=['archived'])
    assert preview(world, selection).data['count'] == 1
    assert preview(world, selection, '?offset=bad').status_code == 400


def test_foreign_project_ids_and_invalid_patch(world, scenario):
    from tms.models import Project, Component, Case
    other = Project.objects.create(key='OTHER', name='Other project')
    component = Component.objects.create(project=other, name='Private')
    case = Case.objects.create(project=other, key='OTHER-1')
    for selection in ({'component': str(component.id)}, {'case_ids': [str(case.id)]}):
        assert preview(world, selection).status_code == 400
    suite = save_suite(world, {})
    response = world.clients['owner'].patch(f'/api/v1/suites/{suite["id"]}/',
        {'selection': {'component': str(component.id)}}, format='json')
    assert response.status_code == 400
    assert world.clients['owner'].get(f'/api/v1/suites/{suite["id"]}/').data['selection'] == {}
