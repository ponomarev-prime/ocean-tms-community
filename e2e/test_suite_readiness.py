"""A draft belongs to its suite before it is ready for execution."""
from playwright.sync_api import expect

from conftest import BASE, draft


def test_draft_is_visible_and_blocks_current_suite_but_not_frozen_revision(page, project, role_page):
    version = draft(project, description='Visible regression draft')
    suite = project.api.call('POST', 'suites/', {
        'project': project.id, 'name': 'Regression with drafts',
        'selection': {'case_ids': [version['case']]},
    }, status=201)
    page.goto(BASE + f'/#project={project.id}&view=suites')
    expect(page.locator('.suite-readiness')).to_contain_text('Готово 0 из 1')
    row = page.locator('.suite-detail .suite-case-choice')
    expect(row).to_have_count(1)
    expect(row).to_contain_text(version['key'])
    expect(row).to_contain_text('Черновик')
    expect(page.get_by_role('button', name='▷ Создать прогон', exact=True)).to_be_disabled()
    row.click()
    expect(page.locator('.case-document h1')).to_have_text(version['title'])
    project.api.call('POST', f'versions/{version["id"]}/transition/', {'action': 'submit'})
    _, reviewer = role_page('reviewer')
    reviewer.call('POST', f'versions/{version["id"]}/transition/', {'action': 'approve'})
    frozen = project.api.call('POST', f'suites/{suite["id"]}/freeze/', {}, status=201)
    second = draft(project, description='New draft added after the accepted revision')
    project.api.call('PATCH', f'suites/{suite["id"]}/', {
        'revision': suite['revision'], 'selection': {'case_ids': [version['case'], second['case']]},
    })
    page.goto(BASE + f'/#project={project.id}&view=suites')
    expect(page.locator('.suite-readiness')).to_contain_text('Готово 1 из 2')
    expect(page.locator('.suite-detail .suite-case-choice')).to_have_count(2)
    expect(page.get_by_role('button', name='▷ Создать прогон', exact=True)).to_be_disabled()
    frozen_button = page.get_by_role('button', name='Запустить редакцию 1 · 1 тестов', exact=True)
    expect(frozen_button).to_be_enabled()
    frozen_button.click()
    expect(page.locator('.execution-tree .scenario-node')).to_have_count(2)
    runs = project.api.call('GET', f'runs/?project={project.id}')['results']
    assert len(runs) == 1
    executions = project.api.call('GET', f'executions/?run={runs[0]["id"]}')['results']
    assert len(executions) == 1
    assert executions[0]['version'] == frozen['versions'][0]
