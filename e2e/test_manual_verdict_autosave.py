"""A negative verdict must not silently become a NOT_RUN note."""
import pytest
from playwright.sync_api import expect

from conftest import BASE, draft


def manual_run(page, project, role_page):
    version = draft(project, description='Synthetic negative-verdict autosave regression')
    project.api.call('POST', f'versions/{version["id"]}/transition/', {'action': 'submit'})
    _, reviewer = role_page('reviewer')
    reviewer.call('POST', f'versions/{version["id"]}/transition/', {'action': 'approve'})
    run = project.api.call('POST', 'runs/', {
        'project': project.id, 'name': 'Synthetic verdict persistence',
        'selection': {'case_ids': [version['case']]},
    }, status=201)
    execution = project.api.call('GET', f'executions/?run={run["id"]}')['results'][0]
    page.goto(BASE + f'/#project={project.id}&view=runs&run={run["id"]}')
    expect(page.locator('.execution-tree .scenario-node')).to_have_count(2)
    return run, execution


def finish_incomplete(page):
    dialog = page.get_by_role('dialog')
    expect(dialog).to_be_visible()
    dialog.get_by_role('textbox').fill('Stopped after this synthetic result; the other step was not checked.')
    dialog.get_by_role('button', name='Завершить с непроверенными шагами', exact=True).click()
    expect(page.locator('.notice')).to_contain_text('Прогон завершён. Результаты сохранены.')


@pytest.mark.parametrize('status,button', [('FAILED', 'Неуспешно 1'), ('BLOCKED', 'Заблокирован'), ('SKIPPED', 'Пропущен')])
def test_negative_reason_then_immediate_finish_persists_verdict(page, project, role_page, status, button):
    run, execution = manual_run(page, project, role_page)
    node = page.locator('.execution-tree .scenario-node[data-step-id="check"]')
    if status != 'FAILED':
        node.get_by_label('Другой результат или доказательства').click()
    if status == 'FAILED':
        node.locator('.mark-fail').click()
    else:
        node.get_by_role('button', name=button, exact=True).click()
    actual = f'Synthetic observation for {status}'
    node.get_by_role('textbox').fill(actual)
    # No click on a second confirmation and no wait for the debounce timer.
    page.get_by_role('button', name='Завершить', exact=True).click()
    finish_incomplete(page)
    page.reload()
    expect(page.locator('.execution-tree .scenario-node[data-step-id="check"]')).to_have_attribute('data-status', status)
    expect(page.locator('.execution-tree .scenario-node[data-step-id="open"]')).to_have_attribute('data-status', 'NOT_RUN')
    stored = project.api.call('GET', f'executions/{execution["id"]}/')
    assert stored['results']['check']['status'] == status
    assert stored['results']['check']['actual'] == actual
    assert stored['results'].get('open', {'status': 'NOT_RUN'})['status'] == 'NOT_RUN'
    assert project.api.call('GET', f'runs/{run["id"]}/')['state'] == 'completed'


def test_missing_reason_blocks_finish_and_restores_intention_after_reload(page, project, role_page):
    run, execution = manual_run(page, project, role_page)
    page.get_by_role('button', name='Неуспешно 1', exact=True).click()
    page.get_by_role('button', name='Завершить', exact=True).click()
    expect(page.locator('.error')).to_contain_text('Для выбранного результата шага нужна причина')
    expect(page.get_by_role('dialog')).to_have_count(0)
    assert project.api.call('GET', f'runs/{run["id"]}/')['state'] == 'running'
    page.reload()
    expect(page.get_by_role('textbox', name='Фактический результат 1', exact=True)).to_be_visible()
    page.get_by_role('textbox', name='Фактический результат 1', exact=True).fill('Reason supplied after restoring the draft')
    page.get_by_role('button', name='Завершить', exact=True).click()
    finish_incomplete(page)
    stored = project.api.call('GET', f'executions/{execution["id"]}/')
    assert stored['results']['open']['status'] == 'FAILED'
    assert stored['results']['open']['actual'] == 'Reason supplied after restoring the draft'


def test_rejected_save_keeps_verdict_and_reason_until_retry(page, project, role_page):
    run, execution = manual_run(page, project, role_page)
    endpoint = '**/api/v1/executions/' + execution['id'] + '/step/'
    page.route(endpoint, lambda route: route.fulfill(status=400, json={'detail': 'Synthetic validation rejection'}))
    page.get_by_role('button', name='Неуспешно 1', exact=True).click()
    actual = 'The expected device was not shown'
    page.get_by_role('textbox', name='Фактический результат 1', exact=True).fill(actual)
    page.get_by_role('button', name='Завершить', exact=True).click()
    expect(page.locator('.error')).to_contain_text('Synthetic validation rejection')
    expect(page.get_by_role('dialog')).to_have_count(0)
    expect(page.locator('.execution-tree .scenario-node[data-step-id="open"]')).to_have_attribute('data-status', 'FAILED')
    expect(page.get_by_role('textbox', name='Фактический результат 1', exact=True)).to_have_value(actual)
    assert project.api.call('GET', f'runs/{run["id"]}/')['state'] == 'running'
    page.unroute(endpoint)
    page.get_by_role('button', name='Завершить', exact=True).click()
    finish_incomplete(page)
    page.reload()
    stored = project.api.call('GET', f'executions/{execution["id"]}/')
    assert stored['results']['open']['status'] == 'FAILED'
    assert stored['results']['open']['actual'] == actual
