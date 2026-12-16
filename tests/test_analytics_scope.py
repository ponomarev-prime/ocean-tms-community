from tms.models import Case, CaseVersion, Execution, Run, Suite


def test_suite_composition_is_visible_before_review_and_first_run(world, scenario):
    project = world.project
    owner = world.users['owner']
    draft = Case.objects.create(project=project, key='REG-DRAFT')
    CaseVersion.objects.create(case=draft, number=1, state='draft', title='Draft in suite', author=owner)
    suite = Suite.objects.create(project=project, name='Регресс', selection={'case_ids': [str(draft.pk)]})
    client = world.clients['viewer']
    url = '/api/v1/analytics/'
    params = {'project': str(project.pk), 'suite': str(suite.pk)}
    stats = client.get(url, params).data
    assert (stats['library_total'], stats['composition']['draft'], stats['cases']) == (1, 1, 0)
    assert stats['suite_runs'] == stats['attempts'] == stats['first_attempts'] == 0
    matrix = client.get(url, {**params, 'matrix': '1'}).data
    assert [(row['case_id'], row['state'], row['coverage']) for row in matrix['results']] == [(str(draft.pk), 'draft', 'pending')]

    auto = Case.objects.create(project=project, key='REG-AUTO')
    version = CaseVersion.objects.create(case=auto, number=1, state='catalog', title='Auto', author=owner)
    run = Run.objects.create(project=project, author=owner, name='CI', kind='auto')
    Execution.objects.create(run=run, case=auto, version=version, status='FAILED')
    all_stats = client.get(url, {'project': str(project.pk)}).data
    assert all_stats['results']['FAILED'] == all_stats['composition']['catalog'] == 1
    assert all_stats['cases'] == 1 and all_stats['tested_cases'] == 0
    assert client.get(url, params).data['attempts'] == 0
