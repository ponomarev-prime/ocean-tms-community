"""A large synthetic run keeps navigation bounded and observations durable."""
from playwright.sync_api import expect

from conftest import BASE


def test_large_run_search_scroll_and_pending_navigation(page, project, role_page):
    _, reviewer = role_page('reviewer')
    cases = []
    for number in range(1, 102):
        version = project.api.call('POST', 'versions/', {
            'project': project.id,
            'title': f'Synthetic navigation scenario {number:03d}',
            'payload': {'description': 'Synthetic runner navigation regression, not a product check.',
                        'steps': [
                            {'id': 'open', 'kind': 'action', 'action': 'Open the synthetic item', 'required': True},
                            {'id': 'check', 'kind': 'expected', 'parent_id': 'open',
                             'action': 'The synthetic item is visible', 'required': True},
                        ]},
        }, status=201)
        project.api.call('POST', f'versions/{version["id"]}/transition/', {'action': 'submit'})
        reviewer.call('POST', f'versions/{version["id"]}/transition/', {'action': 'approve'})
        cases.append(version['case'])
    run = project.api.call('POST', 'runs/', {
        'project': project.id, 'name': 'Synthetic navigation with 101 cases',
        'selection': {'case_ids': cases},
    }, status=201)
    first_page = project.api.call('GET', f'executions/?run={run["id"]}&limit=100')
    tail = project.api.call('GET', f'executions/?run={run["id"]}&limit=100&offset=100')['results'][0]
    source, neighbor = first_page['results'][69:71]
    page.goto(BASE + f'/#project={project.id}&view=runs&run={run["id"]}')
    nav = page.get_by_role('complementary', name='Навигация по тестам прогона')
    listing = nav.get_by_label('Список тестов прогона', exact=True)
    search = nav.get_by_role('textbox', name='Поиск тестов в прогоне')
    status = nav.get_by_role('combobox', name='Результат теста в прогоне')
    expect(listing.locator('button')).to_have_count(100)
    assert listing.evaluate('(el) => el.clientHeight <= 481 && el.scrollHeight > el.clientHeight')

    # Search reaches the unloaded page; the next-unchecked action does too.
    search.fill(tail['snapshot']['title'])
    expect(listing.locator('button')).to_have_count(1)
    listing.locator('button').click()
    expect(page.locator('.runner .section-heading h2')).to_have_text(tail['snapshot']['title'])
    expect(nav).to_contain_text('из 1 найденных · всего 101')
    search.fill('')
    expect(listing.locator('button')).to_have_count(100)
    last_loaded = first_page['results'][-1]
    listing.locator(f'[data-execution-id="{last_loaded["id"]}"]').click()
    nav.get_by_role('button', name='Следующий непроверенный ↓', exact=True).click()
    expect(page.locator('.runner .section-heading h2')).to_have_text(tail['snapshot']['title'])
    expect(listing.locator('button')).to_have_count(100)
    nav.get_by_role('button', name='Загрузить следующие тесты', exact=True).click()
    expect(listing.locator('button')).to_have_count(101)

    # Selecting a case keeps the independent list in place.
    source_button = listing.locator(f'[data-execution-id="{source["id"]}"]')
    source_button.scroll_into_view_if_needed()
    before = listing.evaluate('(el) => el.scrollTop')
    source_button.click()
    expect(source_button).to_have_attribute('aria-current', 'true')
    assert abs(listing.evaluate('(el) => el.scrollTop') - before) < 2
    check = page.locator('.execution-tree .scenario-node[data-step-id="check"]')
    check.locator('.mark-fail').click()
    actual = 'Synthetic observation saved while switching between large-run cases'
    check.get_by_role('textbox').fill(actual)
    # Switch immediately, without waiting for autosave's debounce.
    listing.locator(f'[data-execution-id="{neighbor["id"]}"]').click()
    expect(page.locator('.runner .section-heading h2')).to_have_text(neighbor['snapshot']['title'])
    stored = project.api.call('GET', f'executions/{source["id"]}/')
    assert stored['results']['check']['actual'] == actual
    assert stored['results']['check']['status'] == 'FAILED'

    # Filtering changes the list, never the currently open execution.
    status.select_option('FAILED')
    expect(listing.locator('button')).to_have_count(1)
    expect(page.locator('.runner .section-heading h2')).to_have_text(neighbor['snapshot']['title'])
    expect(nav).to_contain_text('Открытый тест остаётся справа')
    listing.locator('button').click()
    status.select_option('unchecked')
    expect(nav).to_contain_text('из 101 найденных')  # FAILED still has an unchecked action.
    nav.get_by_role('button', name='Следующий непроверенный ↓', exact=True).click()
    expect(page.locator('.runner .section-heading h2')).to_have_text(neighbor['snapshot']['title'])
    page.reload()
    expect(page.locator('.runner .section-heading h2')).to_have_text(neighbor['snapshot']['title'])
    search.fill(source['snapshot']['key'])
    query = source['snapshot']['key'].casefold()
    matching = [ex for ex in [*first_page['results'], tail] if query in
                f'{ex["snapshot"]["key"]} {ex["snapshot"]["title"]}'.casefold()]
    expect(listing.locator('button')).to_have_count(len(matching))
    listing.locator(f'[data-execution-id="{source["id"]}"]').click()
    expect(check.get_by_role('textbox')).to_have_value(actual)

    # Identify a selection by case key, not just a familiar-looking title. Choosing
    # a distant row must reveal it in the compact list and focus the scenario.
    search.fill('')
    expect(listing.locator('button')).to_have_count(100)
    nav.get_by_role('button', name='Открыть тесты прогона').click()
    identity_dialog = page.get_by_role('dialog', name='Тесты прогона', exact=True)
    target = first_page['results'][46]
    target_row = identity_dialog.locator(f'tr[data-execution-id="{target["id"]}"]')
    target_row.locator('td').first.click()  # The ID cell is selectable too.
    expect(identity_dialog).to_have_count(0)
    heading = page.locator('#runner-current-heading')
    expect(heading).to_have_attribute('data-current-execution-id', target['id'])
    expect(heading.locator('.runner-case-key')).to_have_text(target['snapshot']['key'])
    expect(heading.locator('h2')).to_have_text(target['snapshot']['title'])
    expect(heading).to_contain_text('Попытка #1')
    expect(heading).to_be_focused()
    current = listing.locator('[aria-current="true"]')
    expect(current).to_have_attribute('data-execution-id', target['id'])
    expect(current).to_contain_text('Сейчас открыт')
    assert current.evaluate('(el)=>{const a=el.getBoundingClientRect(),b=el.parentElement.getBoundingClientRect();return a.top>=b.top&&a.bottom<=b.bottom;}')
    assert target['id'] in page.url
    # Returning to the picker shows the current identity and recenters its row.
    nav.get_by_role('button', name='Открыть тесты прогона').click()
    expect(identity_dialog.locator('.runner-picker-current')).to_contain_text(target['snapshot']['key'])
    expect(identity_dialog.locator('#runner-picker-list')).to_have_attribute('aria-busy', 'false')
    expect(target_row).to_have_attribute('aria-current', 'true')
    assert target_row.evaluate('(el)=>{const a=el.getBoundingClientRect(),b=el.closest(".runner-picker-viewport").getBoundingClientRect();return a.top>=b.top&&a.bottom<=b.bottom;}')
    # A title click selects a different attempt and reload keeps precisely that ID.
    identity_dialog.locator(f'tr[data-execution-id="{source["id"]}"] .runner-picker-title').click()
    expect(identity_dialog).to_have_count(0)
    expect(heading).to_have_attribute('data-current-execution-id', source['id'])
    page.reload()
    expect(heading.locator('.runner-case-key')).to_have_text(source['snapshot']['key'])
    expect(heading.locator('h2')).to_have_text(source['snapshot']['title'])
    expect(heading).to_have_attribute('data-current-execution-id', source['id'])
    expect(listing.locator('[aria-current="true"]')).to_have_attribute('data-execution-id', source['id'])

    # The expanded picker keeps shared filters, scroll and focus without losing work.
    search.fill('')
    expect(listing.locator('button')).to_have_count(100)
    opener = nav.get_by_role('button', name='Открыть тесты прогона')
    opener.click()
    dialog = page.get_by_role('dialog', name='Тесты прогона', exact=True)
    picker = dialog.locator('#runner-picker-list')
    expect(picker).to_have_attribute('aria-busy', 'false')
    expect(dialog.get_by_role('textbox', name='Поиск в развёрнутом списке')).to_be_focused()
    source_row = dialog.locator(f'tr[data-execution-id="{source["id"]}"]')
    expect(source_row).to_have_attribute('aria-current', 'true')
    expect(source_row).to_be_in_viewport()
    assert source_row.evaluate('(el) => {const a=el.getBoundingClientRect(),b=el.closest(".runner-picker-viewport").getBoundingClientRect();return a.top>=b.top && a.bottom<=b.bottom;}')
    expect(source_row).to_contain_text('1 / 2')
    page.screenshot(path='/results/run-picker-desktop.png', full_page=False)
    assert source_row.evaluate('(el) => {const a=el.getBoundingClientRect(),b=el.closest(".runner-picker-viewport").getBoundingClientRect();return a.top>=b.top && a.bottom<=b.bottom;}')
    picker.evaluate('(el) => {el.scrollTop=650;}')
    saved_scroll = picker.evaluate('(el) => el.scrollTop')
    page.keyboard.press('Escape')
    expect(dialog).to_have_count(0)
    expect(opener).to_be_focused()
    opener.click()
    expect(dialog).to_be_visible()
    expect(picker).to_have_attribute('aria-busy', 'false')
    page.wait_for_function('() => Math.abs(document.querySelector("#runner-picker-list").scrollTop - 650) < 2')
    assert abs(picker.evaluate('(el) => el.scrollTop') - saved_scroll) < 2
    modal_search = dialog.get_by_role('textbox', name='Поиск в развёрнутом списке')
    modal_search.fill(neighbor['snapshot']['title'])
    expect(dialog.locator('tbody tr')).to_have_count(1)
    endpoint = '**/api/v1/executions/' + neighbor['id'] + '/'
    page.route(endpoint, lambda route: route.fulfill(status=503, json={'detail': 'Synthetic execution load unavailable'}))
    dialog.locator('tbody button').click()
    expect(dialog.get_by_role('alert')).to_contain_text('Synthetic execution load unavailable')
    expect(page.locator('.runner .section-heading h2')).to_have_text(source['snapshot']['title'])
    page.unroute(endpoint)
    dialog.locator('tbody button').click()
    expect(dialog).to_have_count(0)
    expect(page.locator('.runner .section-heading h2')).to_have_text(neighbor['snapshot']['title'])
    expect(search).to_have_value(neighbor['snapshot']['title'])
    expect(heading.locator('.runner-case-key')).to_have_text(neighbor['snapshot']['key'])
    expect(heading).to_be_focused()

    page.set_viewport_size({'width': 390, 'height': 844})
    search.fill('')
    expect(listing.locator('button')).to_have_count(100)
    assert listing.evaluate('(el) => el.clientHeight <= 211 && el.scrollHeight > el.clientHeight')
    assert nav.evaluate('(el) => el.getBoundingClientRect().right <= window.innerWidth + 1')
    opener.click()
    expect(dialog).to_be_visible()
    expect(picker).to_have_attribute('aria-busy', 'false')
    assert dialog.evaluate('(el) => {const r=el.getBoundingClientRect();return r.width>=389 && r.width<=391 && r.height>=840;}')
    page.screenshot(path='/results/run-picker-mobile.png', full_page=False)
    mobile_target = first_page['results'][20]
    dialog.locator(f'tr[data-execution-id="{mobile_target["id"]}"] .runner-picker-title').click()
    expect(dialog).to_have_count(0)
    expect(heading).to_have_attribute('data-current-execution-id', mobile_target['id'])
    expect(heading.locator('.runner-case-key')).to_have_text(mobile_target['snapshot']['key'])
    expect(heading.locator('h2')).to_have_text(mobile_target['snapshot']['title'])
    expect(heading).to_be_in_viewport()
    expect(heading).to_be_focused()
    page.screenshot(path='/results/run-current-mobile.png', full_page=False)
