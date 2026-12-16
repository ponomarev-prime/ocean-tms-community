"""Explicit step controls preserve independent action/expectation verdicts."""
from playwright.sync_api import expect
from conftest import BASE, draft


def test_explicit_step_controls_desktop_and_mobile(page, project, role_page):
    steps = []
    for i, (action, expected) in enumerate([
        ('Открыть список снимков и выбрать подготовленный снимок', 'Открыта карточка выбранного снимка с его названием'),
        ('Вернуться в список через кнопку «К списку»', 'Фильтр сохранён, выбранный снимок присутствует в списке'),
        ('Повторно открыть карточку снимка', 'Название и данные соответствуют выбранному снимку'),
    ], 1):
        steps += [dict(id=f'action{i}', kind='action', action=action, required=True),
                  dict(id=f'check{i}', kind='expected', parent_id=f'action{i}', action=expected, required=True)]
    v = draft(project, steps=steps)
    project.api.call('POST', f'versions/{v["id"]}/transition/', {'action': 'submit'})
    _, reviewer = role_page('reviewer')
    reviewer.call('POST', f'versions/{v["id"]}/transition/', {'action': 'approve'})
    run = project.api.call('POST', 'runs/', {'project': project.id, 'name': 'Synthetic step workspace', 'selection': {'case_ids': [v['case']]}}, status=201)
    page.goto(BASE + f'/#project={project.id}&view=runs&run={run["id"]}')
    tree = page.locator('.execution-tree')
    expect(tree.locator('.scenario-node')).to_have_count(6)
    action = tree.locator('[data-step-id="action1"]')
    check = tree.locator('[data-step-id="check1"]')
    expect(action.locator('.mark-pass')).to_have_text('✓')
    expect(check.locator('.mark-fail')).to_have_text('×')
    expect(check.get_by_label('Другой результат или доказательства')).to_have_text('⋯')
    expect(action.get_by_role('button', name='Успешно 1', exact=True)).to_have_attribute('title', 'Отметить этот пункт успешным')
    expect(check.locator('.execution-step-meta')).to_contain_text('Ожидаемый результат')
    expect(action.locator('.execution-step-state')).to_have_text('Не выполнен')
    action.locator('.mark-pass').click()
    expect(action.locator('.mark-pass')).to_have_attribute('aria-pressed', 'true')
    expect(action.locator('.execution-step-state')).to_have_text('Успешен')
    expect(check).to_have_attribute('data-status', 'NOT_RUN')
    check.locator('.mark-fail').click()
    expect(check.locator('.execution-step-state')).to_have_text('Нужна причина: Провален')
    check.get_by_role('textbox').fill('Synthetic: the selected snapshot has a different title')
    expect(page.locator('.save-state')).to_contain_text('Сохранено на сервере')
    page.reload()
    expect(check.locator('.execution-step-state')).to_have_text('Провален')
    expect(check.get_by_role('textbox')).to_have_value('Synthetic: the selected snapshot has a different title')
    expect(tree.locator('[data-step-id="action2"]')).to_have_attribute('data-status', 'NOT_RUN')
    page.locator('.execution-workspace').screenshot(path='/results/step-workspace-desktop.png')
    page.locator('.execution-evidence').screenshot(path='/results/step-evidence-desktop.png')
    page.set_viewport_size({'width': 390, 'height': 844})
    target = tree.locator('[data-step-id="check2"]')
    target.scroll_into_view_if_needed()
    for button in (target.locator('.mark-pass'), target.locator('.mark-fail'), target.locator('summary')):
        expect(button).to_be_visible()
        box = button.bounding_box()
        assert box['height'] >= 40
        assert box['x'] >= 0 and box['x'] + box['width'] <= 390
    target.get_by_label('Другой результат или доказательства').click()
    target.get_by_role('button', name='Заблокирован', exact=True).click()
    expect(target.locator('.execution-step-state')).to_have_text('Нужна причина: Заблокирован')
    target.get_by_role('textbox').fill('Synthetic: snapshot service is unavailable')
    expect(page.locator('.save-state')).to_contain_text('Сохранено на сервере')
    # Close the native details menu before the visual check.
    target.get_by_label('Другой результат или доказательства').click()
    target.screenshot(path='/results/step-workspace-mobile.png')
    stored = project.api.call('GET', f'executions/?run={run["id"]}')['results'][0]
    assert stored['results']['action1']['status'] == 'PASSED'
    assert stored['results']['check1']['status'] == 'FAILED'
    assert stored['results']['check2']['status'] == 'BLOCKED'
    assert stored['results'].get('action2', {'status': 'NOT_RUN'})['status'] == 'NOT_RUN'
