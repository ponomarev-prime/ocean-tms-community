from playwright.sync_api import expect

from test_manual_verdict_autosave import manual_run, finish_incomplete


def node(page):
    return page.locator('.execution-tree .scenario-node[data-step-id="open"]')


def confirm_reset(page, run):
    page.get_by_role('button', name='Сбросить прогон', exact=True).click()
    dialog = page.get_by_role('dialog')
    expect(dialog).to_contain_text('Все статусы, фактические результаты')
    expect(dialog).to_contain_text('файлы останутся')
    page.screenshot(path='/results/run-reset-confirmation.png', animations='disabled')
    with page.expect_response(lambda r: r.request.method == 'POST' and r.url.endswith(f'/runs/{run["id"]}/reset/')) as response:
        dialog.get_by_role('button', name='Сбросить результаты', exact=True).click()
    assert response.value.status == 200, response.value.text()
    expect(page.locator('.notice')).to_contain_text('Прогон сброшен')
    expect(node(page)).to_have_attribute('data-status', 'NOT_RUN')


def test_reset_cancel_pending_verdict_then_reset_completed_run(page, project, role_page):
    run, ex = manual_run(page, project, role_page)
    # An unconfirmed negative intention must not block reset like it blocks finish.
    node(page).locator('.mark-fail').click()
    page.get_by_role('button', name='Сбросить прогон', exact=True).click()
    dialog = page.get_by_role('dialog')
    dialog.get_by_role('button', name='Отмена', exact=True).click()
    expect(node(page).get_by_role('textbox')).to_be_visible()
    assert project.api.call('GET', f'runs/{run["id"]}/')['metadata'].get('reset_generation', 0) == 0
    confirm_reset(page, run)
    page.reload()
    expect(node(page)).to_have_attribute('data-status', 'NOT_RUN')
    expect(node(page).get_by_role('textbox')).to_have_count(0)
    node(page).locator('.mark-fail').click()
    node(page).get_by_role('textbox').fill('A failure to retain in history')
    page.get_by_role('button', name='Завершить', exact=True).click()
    finish_incomplete(page)
    assert project.api.call('GET', f'runs/{run["id"]}/')['state'] == 'completed'
    confirm_reset(page, run)
    page.reload()
    expect(node(page)).to_have_attribute('data-status', 'NOT_RUN')
    assert project.api.call('GET', f'executions/{ex["id"]}/')['results'] == {}
    assert project.api.call('GET', f'runs/{run["id"]}/')['state'] == 'running'
    history = project.api.call('GET', f'audit/?project={project.id}&target={ex["id"]}')['results']
    assert any(h['action'] == 'execution.reset' and h['detail']['results'].get('open', {}).get('actual') == 'A failure to retain in history' for h in history)
    page.screenshot(path='/results/run-reset-desktop.png', full_page=True)


def test_failed_reset_preserves_results_and_conflicting_preview_is_rejected(page, project, role_page):
    run, ex = manual_run(page, project, role_page)
    node(page).locator('.mark-pass').click()
    expect(node(page)).to_have_attribute('data-status', 'PASSED')
    endpoint = '**/api/v1/runs/' + run['id'] + '/reset/'
    def unavailable(route):
        if route.request.method == 'POST':
            route.fulfill(status=503, content_type='application/json', body='{"detail":"Synthetic reset outage"}')
        else:
            route.continue_()
    page.route(endpoint, unavailable)
    page.get_by_role('button', name='Сбросить прогон', exact=True).click()
    page.get_by_role('dialog').get_by_role('button', name='Сбросить результаты', exact=True).click()
    expect(page.locator('.error')).to_contain_text('Synthetic reset outage')
    expect(node(page)).to_have_attribute('data-status', 'PASSED')
    assert project.api.call('GET', f'executions/{ex["id"]}/')['results']['open']['status'] == 'PASSED'
    page.unroute(endpoint)
    page.get_by_role('button', name='Сбросить прогон', exact=True).click()
    expect(page.get_by_role('dialog')).to_be_visible()
    stored = project.api.call('GET', f'executions/{ex["id"]}/')
    project.api.call('PATCH', f'executions/{ex["id"]}/step/', {
        'revision': stored['revision'], 'step_id': 'check', 'status': 'PASSED', 'actual': 'Concurrent observation',
    })
    page.get_by_role('dialog').get_by_role('button', name='Сбросить результаты', exact=True).click()
    expect(page.locator('.error')).to_contain_text('Прогон изменился после открытия подтверждения')
    assert project.api.call('GET', f'executions/{ex["id"]}/')['results']['check']['actual'] == 'Concurrent observation'
    confirm_reset(page, run)



def test_reset_discards_old_local_draft_on_reload_and_is_available_on_mobile(page, project, role_page):
    run, ex = manual_run(page, project, role_page)
    # Another browser can retain old offline edits. Reset generation must invalidate them.
    other, _ = role_page('admin')
    other.goto(page.url)
    expect(node(other)).to_be_visible()
    other.route('**/executions/*/step/', lambda route: route.abort('failed'))
    node(other).locator('.mark-fail').click()
    node(other).get_by_role('textbox').fill('Old offline text')
    expect(other.get_by_role('button', name='Повторить сохранение', exact=True)).to_be_visible()
    page.set_viewport_size({'width': 390, 'height': 844})
    confirm_reset(page, run)
    page.screenshot(path='/results/run-reset-mobile.png', full_page=True)
    other.unroute('**/executions/*/step/')
    other.reload()
    expect(node(other)).to_have_attribute('data-status', 'NOT_RUN')
    expect(other.locator('.notice')).to_contain_text('Прогон был сброшен')
    expect(node(other).get_by_role('textbox')).to_have_count(0)
    assert project.api.call('GET', f'executions/{ex["id"]}/')['results'] == {}
