"""Real runner recovery: pause, retries, optimistic conflicts and lost transport.

API setup prepares synthetic approved cases only. User result changes and recovery
run through the browser; the API independently verifies persisted evidence.
"""
from playwright.sync_api import expect

from test_manual_verdict_autosave import manual_run


def _step(page, step_id='open'):
    return page.locator(f'.execution-tree .scenario-node[data-step-id="{step_id}"]')


def _failed_observation(page, text):
    node = _step(page)
    node.locator('.mark-fail').click()
    node.get_by_role('textbox').fill(text)


def _step_response(page, execution, action, expected=200):
    with page.expect_response(lambda r: r.request.method == 'PATCH'
                              and r.url.endswith(f'/executions/{execution["id"]}/step/')) as pending:
        action()
    response = pending.value
    assert response.status == expected, response.text()
    return response.json()


def test_pause_reload_resume_and_retry_preserve_original_failure(page, project, role_page):
    run, execution = manual_run(page, project, role_page)
    actual = 'Synthetic failure remains on attempt one after pause and retry'
    _failed_observation(page, actual)
    # Pause must flush the debounce queue before changing the run state.
    with page.expect_response(lambda r: r.request.method == 'POST'
                              and r.url.endswith(f'/runs/{run["id"]}/transition/')) as paused:
        page.get_by_role('button', name='Пауза', exact=True).click()
    assert paused.value.status == 200
    expect(page.get_by_role('button', name='Продолжить', exact=True)).to_be_visible()
    expect(_step(page).get_by_role('textbox')).to_be_disabled()
    assert project.api.call('GET', f'runs/{run["id"]}/')['state'] == 'paused'

    page.reload()
    expect(page.get_by_role('button', name='Продолжить', exact=True)).to_be_visible()
    expect(_step(page)).to_have_attribute('data-status', 'FAILED')
    expect(_step(page).get_by_role('textbox')).to_have_value(actual)
    expect(_step(page).get_by_role('textbox')).to_be_disabled()
    with page.expect_response(lambda r: r.request.method == 'POST'
                              and r.url.endswith(f'/runs/{run["id"]}/transition/')) as resumed:
        page.get_by_role('button', name='Продолжить', exact=True).click()
    assert resumed.value.status == 200
    expect(_step(page).get_by_role('textbox')).to_be_enabled()
    with page.expect_response(lambda r: r.request.method == 'POST'
                              and r.url.endswith(f'/executions/{execution["id"]}/retry/')) as retried:
        page.get_by_role('button', name='Новая попытка этого кейса', exact=True).click()
    assert retried.value.status == 201
    new = retried.value.json()
    expect(page.locator(f'.execution-nav [data-execution-id="{new["id"]}"]')).to_have_attribute('aria-current', 'true')
    expect(_step(page)).to_have_attribute('data-status', 'NOT_RUN')
    expect(_step(page, 'check')).to_have_attribute('data-status', 'NOT_RUN')
    original = project.api.call('GET', f'executions/{execution["id"]}/')
    fresh = project.api.call('GET', f'executions/{new["id"]}/')
    assert original['status'] == 'FAILED'
    assert original['results']['open']['actual'] == actual
    assert original['results']['open']['status'] == 'FAILED'
    assert fresh['id'] != original['id'] and fresh['attempt'] == original['attempt'] + 1
    assert fresh['results'] == {} and fresh['status'] == 'NOT_RUN'
    assert fresh['snapshot'] == original['snapshot'] and fresh['version'] == original['version']
    assert project.api.call('GET', f'executions/?run={run["id"]}')['count'] == 2
    # The first attempt remains accessible through normal run navigation.
    page.locator(f'.execution-nav [data-execution-id="{original["id"]}"]').click()
    expect(_step(page)).to_have_attribute('data-status', 'FAILED')
    expect(_step(page).get_by_role('textbox')).to_have_value(actual)


def test_two_contexts_conflict_keeps_local_text_after_reload_without_overwriting_server(page, project, role_page):
    run, execution = manual_run(page, project, role_page)
    # A distinct authorized actor and browser storage, both loaded at the same revision.
    other, _ = role_page('admin')
    other.goto(page.url)
    expect(other.locator('.execution-tree .scenario-node')).to_have_count(2)
    winner = 'First operator: the expected device was absent'
    rejected = 'Second operator: a different local observation, not yet accepted'
    saved = _step_response(page, execution, lambda: _failed_observation(page, winner))
    assert saved['revision'] == execution['revision'] + 1
    _step_response(other, execution, lambda: _failed_observation(other, rejected), expected=409)
    expect(other.locator('.error')).to_contain_text('Конфликт: результат изменён другим пользователем')
    expect(_step(other).get_by_role('textbox')).to_have_value(rejected)
    expect(other.get_by_role('button', name='Повторить сохранение', exact=True)).to_be_visible()
    stored = project.api.call('GET', f'executions/{execution["id"]}/')
    assert stored['results']['open']['actual'] == winner
    assert stored['revision'] == saved['revision']

    other.reload()
    expect(_step(other).get_by_role('textbox')).to_have_value(rejected)
    expect(other.locator('.error')).to_contain_text('Локальный текст восстановлен без перезаписи сервера')
    expect(_step(other)).to_have_attribute('data-status', 'FAILED')
    _step_response(other, execution,
                   lambda: other.get_by_role('button', name='Повторить сохранение', exact=True).click(), expected=409)
    expect(_step(other).get_by_role('textbox')).to_have_value(rejected)
    after_retry = project.api.call('GET', f'executions/{execution["id"]}/')
    assert after_retry['results'] == stored['results']
    assert after_retry['revision'] == stored['revision']
    assert project.api.call('GET', f'runs/{run["id"]}/')['state'] == 'running'


def test_step_transport_failure_reload_restores_pending_observation_then_retry_saves(page, project, role_page):
    run, execution = manual_run(page, project, role_page)
    endpoint = f'**/api/v1/executions/{execution["id"]}/step/'
    actual = 'Synthetic observation captured while step delivery was unavailable'
    page.route(endpoint, lambda route: route.abort('connectionfailed'))
    with page.expect_event('requestfailed', predicate=lambda request: request.method == 'PATCH'
                           and request.url.endswith(f'/executions/{execution["id"]}/step/')):
        _failed_observation(page, actual)
    expect(page.locator('.save-state')).to_have_text('Не сохранено')
    expect(_step(page).get_by_role('textbox')).to_have_value(actual)
    unsaved = project.api.call('GET', f'executions/{execution["id"]}/')
    assert unsaved['results'] == {} and unsaved['revision'] == execution['revision']

    # Even selecting the current row must pass the same save gate as navigation.
    page.get_by_role('button', name='Открыть тесты прогона', exact=True).click()
    dialog = page.get_by_role('dialog', name='Тесты прогона', exact=True)
    expect(dialog).to_be_visible()
    row = dialog.locator(f'[data-picker-execution-id="{execution["id"]}"]')
    with page.expect_event('requestfailed', predicate=lambda request: request.method == 'PATCH'
                           and request.url.endswith(f'/executions/{execution["id"]}/step/')):
        row.get_by_role('button').click()
    expect(dialog.get_by_role('alert')).to_be_visible()
    expect(dialog).to_be_visible()
    expect(row).to_have_attribute('aria-current', 'true')
    still_unsaved = project.api.call('GET', f'executions/{execution["id"]}/')
    assert still_unsaved['results'] == {} and still_unsaved['revision'] == execution['revision']
    # Wait until the failed save has released disableClose before Escape.
    expect(dialog.get_by_role('button', name='Закрыть', exact=True)).to_be_enabled()
    page.keyboard.press('Escape')
    expect(dialog).to_have_count(0)
    expect(_step(page).get_by_role('textbox')).to_have_value(actual)

    page.reload()
    expect(_step(page).get_by_role('textbox')).to_have_value(actual)
    expect(_step(page)).to_have_attribute('data-status', 'FAILED')
    expect(page.locator('.save-state')).to_contain_text('Восстановлена локальная копия')
    assert project.api.call('GET', f'executions/{execution["id"]}/')['results'] == {}
    page.unroute(endpoint)
    saved = _step_response(page, execution,
                           lambda: page.get_by_role('button', name='Повторить сохранение', exact=True).click())
    expect(page.locator('.save-state')).to_contain_text('Сохранено на сервере')
    expect(page.get_by_role('button', name='Повторить сохранение', exact=True)).to_have_count(0)
    assert saved['revision'] == execution['revision'] + 1
    assert saved['results']['open']['status'] == 'FAILED'
    assert saved['results']['open']['actual'] == actual
    page.reload()
    expect(_step(page)).to_have_attribute('data-status', 'FAILED')
    expect(_step(page).get_by_role('textbox')).to_have_value(actual)
    expect(page.locator('.save-state')).to_contain_text('Сохранено на сервере')
    stored = project.api.call('GET', f'executions/{execution["id"]}/')
    assert stored['results'] == saved['results'] and stored['revision'] == saved['revision']
    assert stored['results'].get('check', {'status': 'NOT_RUN'})['status'] == 'NOT_RUN'
    assert project.api.call('GET', f'runs/{run["id"]}/')['state'] == 'running'
