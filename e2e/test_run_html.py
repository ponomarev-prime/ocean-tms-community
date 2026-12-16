from playwright.sync_api import expect

from conftest import BASE, draft


def test_view_and_download_report_without_leaving_run(page, project, role_page):
    version = draft(project)
    _, reviewer = role_page('reviewer')
    transition = f'versions/{version["id"]}/transition/'
    project.api.call('POST', transition, {'action': 'submit'})
    reviewer.call('POST', transition, {'action': 'approve'})
    run = project.api.call('POST', 'runs/', {'project': project.id, 'name': 'Отчёт по ручной проверке',
                                             'selection': {'case_ids': [version['case']]}}, status=201)
    page.goto(BASE + f'/#project={project.id}&view=runs&run={run["id"]}')
    with page.context.expect_page() as opened:
        page.get_by_role('button', name='HTML-отчёт').first.click()
    report = opened.value
    expect(report.get_by_role('heading', name=run['name'], exact=True)).to_be_visible()
    expect(report.locator('.attempt')).to_have_count(1)
    report.locator('.attempt summary').first.click()
    expect(report.locator('.step').first).to_contain_text('Не выполнен')
    with report.expect_download() as saved:
        report.get_by_role('link', name='Скачать HTML').click()
    assert saved.value.suggested_filename.endswith('.html')
    assert str(run['id']) in page.url
