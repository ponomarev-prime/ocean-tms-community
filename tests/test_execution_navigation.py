"""Permission-scoped search and summaries beyond the first execution page."""
from datetime import timedelta

from django.utils import timezone
from tms.models import Execution, Project, Run


def populate(run):
    now = timezone.now()
    rows = [Execution(run_id=run['id'], snapshot={'key': f'CHECK-{i:03}', 'title': f'Synthetic scenario {i:03}',
            'steps': [{'id': 'a'}, {'id': 'b'}]},
            status='PASSED' if i < 100 else 'FAILED',
            results={'a': {'status': 'PASSED'}, 'b': {'status': 'PASSED'}} if i < 100 else {'a': {'status': 'FAILED'}})
            for i in range(1, 103)]
    Execution.objects.bulk_create(rows)
    # Test deterministic ordering including equal timestamps.
    for i, row in enumerate(rows):
        Execution.objects.filter(pk=row.pk).update(created_at=now + timedelta(seconds=i))
    return rows


def test_search_and_summary_cover_the_whole_run(world, run):
    rows = populate(run)
    client = world.clients['owner']
    response = client.get('/api/v1/executions/', {'run': run['id'], 'search': 'scenario 102', 'limit': 1})
    assert response.status_code == 200
    assert response.data['count'] == 1
    assert response.data['results'][0]['id'] == str(rows[-1].id)
    response = client.get('/api/v1/executions/', {'run': run['id'], 'search': 'check-10', 'status': 'FAILED'})
    assert response.data['count'] == 3
    report = client.get('/api/v1/executions/summary/', {'run': run['id'], 'status': 'PASSED'}).data
    assert report == {'total': 103, 'statuses': {'NOT_RUN': 1, 'PASSED': 99, 'FAILED': 3}, 'unchecked': 4}


def test_unchecked_filter_and_wrapping_next(world, run):
    rows = populate(run)
    client = world.clients['viewer']
    response = client.get('/api/v1/executions/', {'run': run['id'], 'status': 'unchecked'})
    assert response.status_code == 200
    assert response.data['count'] == 4
    next_response = client.get(f'/api/v1/executions/{rows[98].id}/next-unchecked/')
    assert next_response.data['execution']['id'] == str(rows[99].id)
    original = Execution.objects.filter(run_id=run['id']).exclude(pk__in=[row.pk for row in rows]).get()
    wrapped = client.get(f'/api/v1/executions/{rows[-1].id}/next-unchecked/')
    assert wrapped.data['execution']['id'] == str(original.id)


def test_empty_scenario_is_not_an_unchecked_manual_step(world, run):
    Execution.objects.filter(run_id=run['id']).update(snapshot={'steps': []})
    client = world.clients['owner']
    ex = Execution.objects.get(run_id=run['id'])
    assert client.get('/api/v1/executions/', {'run': run['id'], 'status': 'unchecked'}).data['count'] == 0
    assert client.get(f'/api/v1/executions/{ex.pk}/next-unchecked/').data == {'execution': None}


def test_navigation_never_exposes_other_projects(world, run):
    rows = populate(run)
    stranger = world.clients['outsider']
    assert stranger.get('/api/v1/executions/', {'run': run['id']}).data['count'] == 0
    assert stranger.get('/api/v1/executions/summary/', {'run': run['id']}).status_code == 403
    assert stranger.get(f'/api/v1/executions/{rows[0].pk}/next-unchecked/').status_code == 404
    other_project = Project.objects.create(key='PRIVATE', name='Private')
    other_run = Run.objects.create(project=other_project, author=world.users['outsider'], name='Private run')
    Execution.objects.create(run=other_run, snapshot={'steps': [{'id': 'private'}]})
    assert world.clients['owner'].get('/api/v1/executions/summary/', {'run': run['id']}).data['total'] == 103


def test_bad_navigation_filters_are_rejected(world, run):
    client = world.clients['owner']
    assert client.get('/api/v1/executions/', {'status': 'unknown'}).status_code == 400
    assert client.get('/api/v1/executions/', {'search': 'x' * 241}).status_code == 400
    assert client.get('/api/v1/executions/summary/').status_code == 400


def test_not_passed_includes_every_other_status_across_pages(world, run):
    rows = populate(run)
    states = ['NOT_RUN', 'FAILED', 'BLOCKED', 'SKIPPED', 'ERROR', 'XFAIL', 'XPASS']
    for i, state in enumerate(states):
        Execution.objects.create(run_id=run['id'], status=state,
            snapshot={'key': f'MIX-{i}', 'title': 'Mixed outcomes', 'steps': []})
    client = world.clients['viewer']
    response = client.get('/api/v1/executions/', {'run': run['id'], 'status': 'not_passed', 'limit': 2})
    assert response.status_code == 200 and response.data['count'] == 11
    found = list(response.data['results'])
    while response.data['next']:
        response = client.get(response.data['next'])
        found.extend(response.data['results'])
    assert {e['status'] for e in found} == set(states)
    assert len({e['id'] for e in found}) == 11
    narrowed = client.get('/api/v1/executions/', {'run': run['id'], 'status': 'not_passed', 'search': 'MIX-'})
    assert narrowed.data['count'] == 7
    assert world.clients['outsider'].get('/api/v1/executions/', {'run': run['id'], 'status': 'not_passed'}).data['count'] == 0
