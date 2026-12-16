from playwright.sync_api import expect

from conftest import BASE, draft


def test_draft_suite_shows_its_cases_and_explains_empty_history(page, project):
    case = draft(project)
    project.api.call('POST', 'suites/', {'project': project.id, 'name': 'Регресс',
                     'selection': {'case_ids': [case['case']]}}, status=201)
    page.goto(BASE + f'/#project={project.id}&view=analytics')
    page.get_by_role('combobox', name='Набор', exact=True).click()
    page.get_by_role('option', name='Регресс', exact=True).click()
    page.get_by_role('button', name='Применить срез').click()
    expect(page.get_by_text('По этому набору пока не было прогонов.')).to_be_visible()
    expect(page.get_by_label('Состав среза')).to_contain_text('Черновики: 1')
    expect(page.get_by_role('row').filter(has_text=case['key'])).to_contain_text('Черновик')
    expect(page.get_by_text('Нет первых попыток')).to_be_visible()
