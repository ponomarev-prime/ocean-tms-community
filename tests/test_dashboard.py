"""Project summaries keep their own sampling window and never leak neighbours."""
from collections import Counter

from tms.models import Case, CaseVersion, Execution, ImportJob, Membership, Project, Run


def dashboard(world, project=None, user='owner'):
    response = world.clients[user].get('/api/v1/dashboard/', {'project': str(project.id)} if project else {})
    assert response.status_code == 200, response.data
    return response.data


def make_run(world, project, status, **kwargs):
    run = Run.objects.create(project=project, author=world.users['owner'], name='Synthetic run', **kwargs)
    Execution.objects.create(run=run, status=status)
    return run


def test_project_scope_has_no_neighbour_counts_or_results(world, scenario):
    other = Project.objects.create(key='SECOND', name='Second synthetic project')
    Membership.objects.create(project=other, user=world.users['owner'], role='owner')
    make_run(world, world.project, 'FAILED', state='paused')
    make_run(world, other, 'PASSED', state='completed', kind='auto')
    ImportJob.objects.create(project=other, author=world.users['owner'], state='error')
    scoped = dashboard(world, world.project)
    assert len(scoped['projects']) == 1
    assert scoped['results'] == {'FAILED': 1}
    assert scoped['summary']['runs'] == scoped['summary']['active_runs'] == 1
    assert scoped['summary']['auto_runs'] == scoped['delivery_errors'] == 0
    assert all(item['project'] == world.project.id for item in scoped['runs'])
    summary = dashboard(world)
    assert summary['results'] == {'FAILED': 1, 'PASSED': 1}
    assert summary['summary']['runs'] == 2
    assert summary['summary']['auto_runs'] == summary['summary']['completed_runs'] == 1
    assert summary['delivery_errors'] == 1


def test_each_project_keeps_twenty_runs_despite_busy_neighbour(world):
    quiet = Project.objects.create(key='QUIET', name='Quiet synthetic project')
    Membership.objects.create(project=quiet, user=world.users['owner'], role='editor')
    quiet_run = make_run(world, quiet, 'FAILED')
    for index in range(25):
        make_run(world, world.project, 'ERROR' if index < 5 else 'PASSED', state='completed')
    all_data = dashboard(world)
    cards = {p['id']: p for p in all_data['projects']}
    assert cards[world.project.id]['runs'] == 25
    assert cards[world.project.id]['sampled_runs'] == 20
    assert cards[world.project.id]['results'] == {'PASSED': 20}
    assert cards[quiet.id]['sampled_runs'] == 1
    assert cards[quiet.id]['results'] == {'FAILED': 1}
    assert all_data['results'] == {'PASSED': 20, 'FAILED': 1}
    assert all_data['result_count'] == all_data['summary']['sampled_runs'] == 21
    assert len(all_data['runs']) == 20
    assert quiet_run.id not in [r['id'] for r in all_data['runs']]
    assert dashboard(world, quiet)['results'] == cards[quiet.id]['results']


def test_retries_and_not_run_are_explicit_not_unique_case_coverage(world, scenario):
    run = Run.objects.create(project=world.project, author=world.users['owner'], name='Retries')
    for attempt, status in [(1, 'FAILED'), (2, 'PASSED'), (3, 'NOT_RUN')]:
        Execution.objects.create(run=run, case_id=scenario['case'], version_id=scenario['id'], attempt=attempt, status=status)
    data = dashboard(world, world.project)
    assert data['summary']['cases'] == data['summary']['ready'] == 1
    assert data['result_count'] == 3
    assert data['results'] == {'FAILED': 1, 'PASSED': 1, 'NOT_RUN': 1}
    assert data['summary']['first_attempts'] == 1
    assert data['summary']['retries'] == data['runs'][0]['retries'] == 2


def test_latest_version_states_do_not_double_count_cases_or_remove_ready_version(world, scenario):
    case = Case.objects.get(id=scenario['case'])
    CaseVersion.objects.create(case=case, number=2, author=world.users['owner'], state='review', title='New review')
    draft_case = Case.objects.create(project=world.project, key='REG-DRAFT')
    CaseVersion.objects.create(case=draft_case, number=1, author=world.users['owner'], title='Draft')
    archived = Case.objects.create(project=world.project, key='REG-ARCHIVED', archived=True)
    CaseVersion.objects.create(case=archived, number=1, author=world.users['owner'], state='approved', title='Archived')
    data = dashboard(world, world.project)['summary']
    assert data['cases'] == 2
    assert data['ready'] == data['review'] == data['drafts'] == 1


def test_global_counters_equal_sum_of_scoped_project_counters(world):
    second = Project.objects.create(key='S2', name='Second')
    Membership.objects.create(project=second, user=world.users['owner'], role='viewer')
    make_run(world, world.project, 'BLOCKED')
    make_run(world, second, 'XFAIL', state='completed', kind='auto')
    all_data = dashboard(world)
    scoped = [dashboard(world, p) for p in [world.project, second]]
    for key, value in all_data['summary'].items():
        assert value == sum(d['summary'][key] for d in scoped), key
    results = Counter()
    for data in scoped:
        results.update(data['results'])
    assert dict(results) == all_data['results']


def test_permissions_and_empty_project(world):
    foreign = Project.objects.create(key='PRIVATE', name='Private')
    make_run(world, foreign, 'FAILED')
    ImportJob.objects.create(project=foreign, author=world.users['outsider'], state='error')
    for role in ['owner', 'viewer']:
        data = dashboard(world, user=role)
        assert data['result_count'] == data['summary']['runs'] == data['delivery_errors'] == 0
        assert len(data['projects']) == 1
        assert world.clients[role].get('/api/v1/dashboard/', {'project': str(foreign.id)}).status_code == 404
    assert dashboard(world, user='outsider')['projects'] == []


def test_result_counter_keeps_all_outcomes(world):
    statuses = ['PASSED', 'FAILED', 'ERROR', 'BLOCKED', 'SKIPPED', 'XFAIL', 'XPASS', 'NOT_RUN']
    run = Run.objects.create(project=world.project, author=world.users['owner'], name='Outcomes')
    for status in statuses:
        Execution.objects.create(run=run, status=status)
    data = dashboard(world)
    assert data['results'] == dict.fromkeys(statuses, 1)
    assert data['result_count'] == 8
