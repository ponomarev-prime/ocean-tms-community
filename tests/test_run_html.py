from io import StringIO

from tms.html_reports import write_html_report
from tms.models import Execution, ExportJob, Run


def test_manual_report_uses_attempt_snapshot_and_independent_expectation(world, execution):
    ex = Execution.objects.get(pk=execution['id'])
    ex.results = {'open': {'status': 'PASSED'}, 'open-check': {'status': 'FAILED', 'actual': '<script>wrong page</script>'}}
    ex.status = 'FAILED'
    ex.save()
    job = ExportJob.objects.create(project=world.project, author=world.users['viewer'], format='html', options={'run': str(ex.run_id)})
    out = StringIO()
    write_html_report(job, out)
    report = out.getvalue()
    assert 'Провален · 1' in report and '1.1 · Ожидаемый результат · Провален' in report
    assert 'Не выполнен' in report and 'Page is available' in report
    assert '&lt;script&gt;wrong page&lt;/script&gt;' in report and '<script>' not in report


def test_report_waiting_error_and_access_control(world):
    run = Run.objects.create(name='Sample', author=world.users['owner'], project=world.project)
    url = f'/api/v1/runs/{run.pk}/html-report/'
    viewer, stranger = world.clients['viewer'], world.clients['outsider']
    assert stranger.post(url).status_code == 404
    response = viewer.post(url)
    assert response.status_code == 303
    report_url = response['Location']
    assert stranger.get(report_url).status_code == 404
    assert 'Готовим отчёт' in viewer.get(report_url).content.decode()
    ExportJob.objects.filter(project=world.project).update(state='error', error='Ошибка формирования')
    page = viewer.get(report_url)
    assert 'Ошибка формирования' in page.content.decode() and 'http-equiv="refresh"' not in page.content.decode()
