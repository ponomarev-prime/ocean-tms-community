"""Catalog visibility is a view preference; importing structure is not importing tests."""
import json
import re

from playwright.sync_api import expect

from conftest import draft, open_view
from test_library_information import import_catalog


def test_hide_auto_keeps_linked_manual_and_empty_tree_with_history(page, project, role_page):
    import_catalog(project, count=2)
    manual = draft(project, description='Manual-only scenario')
    linked = draft(project, description='Manual scenario linked to an automation')
    project.api.call('POST', f'versions/{linked["id"]}/transition/', {'action': 'submit'})
    _, reviewer = role_page('reviewer')
    reviewer.call('POST', f'versions/{linked["id"]}/transition/', {'action': 'approve'})
    auto = project.api.call('GET', f'automation-tests/?project={project.id}')['results'][0]
    project.api.call('POST', f'automation-tests/{auto["id"]}/link/', {'version': linked['id']})
    project.api.call('POST', 'components/', {'project': project.id, 'name': 'Empty manual component'}, status=201)
    open_view(page, project, 'library')
    switch = page.get_by_role('switch', name='Показывать автотесты', exact=True)
    expect(switch).to_have_attribute('aria-checked', 'true')
    expect(page.locator('.case-table tbody tr')).to_have_count(3)
    switch.click()
    expect(switch).to_have_attribute('aria-checked', 'false')
    expect(page.locator('.case-table tbody tr')).to_have_count(2)
    expect(page.locator('.case-table')).to_contain_text(manual['key'])
    expect(page.locator('.case-table')).to_contain_text(linked['key'])
    expect(page.locator('.case-table')).to_contain_text('Ручной + автоматизация')
    expect(page.locator('.tree-name').filter(has_text='Empty manual component')).to_be_visible()
    expect(page).to_have_url(re.compile('show_auto=0'))
    page.reload()
    expect(switch).to_have_attribute('aria-checked', 'false')
    expect(page.locator('.case-table tbody tr')).to_have_count(2)
    # A fresh URL without query preference still uses this user's saved choice.
    open_view(page, project, 'library')
    expect(switch).to_have_attribute('aria-checked', 'false')
    expect(page.locator('.case-table tbody tr')).to_have_count(2)
    switch.click()
    expect(page.locator('.case-table tbody tr')).to_have_count(3)
    page.get_by_role('button', name='Развернуть Store Backend', exact=True).click()
    page.locator('.tree-name').filter(has_text='REST API').click()
    expect(page.locator('.case-table tbody tr')).to_have_count(1)
    switch.click()
    expect(page.locator('.case-table tbody tr')).to_have_count(0)
    expect(page.locator('.tree-row.selected')).to_contain_text('REST API')
    expect(page.locator('.tree-row.selected .tree-name small')).to_have_text('0')
    expect(page.locator('.tree-name').filter(has_text='Empty manual component')).to_be_visible()
    assert all('Git' not in text for text in page.locator('.tree-name').all_inner_texts())
    page.go_back()
    expect(switch).to_have_attribute('aria-checked', 'true')
    expect(page.locator('.case-table tbody tr')).to_have_count(1)
    expect(page.locator('.tree-row.selected')).to_contain_text('REST API')
    page.go_forward()
    expect(switch).to_have_attribute('aria-checked', 'false')
    expect(page.locator('.case-table tbody tr')).to_have_count(0)
    expect(page.locator('.tree-row.selected')).to_contain_text('REST API')
    page.screenshot(path='/results/library-hide-auto-empty-component.png', full_page=True)


def test_structure_only_then_tests_uses_same_snapshot_and_keeps_empty_nodes(page, project):
    commit = 'c' * 40
    source = project.api.call('POST', 'sources/', {
        'project': project.id, 'name': 'Structure First Python Tests',
        'repository_url': 'https://gitlab.example/team/structure-tests',
        'branch': 'dev', 'directory': 'Atlas',
        'component_map': {
            'schema': 1, 'commit': commit,
            'evidence': f'https://gitlab.example/team/structure-tests/-/blob/{commit}/components.json',
            'nodes': [
                {'path': 'Atlas/components/backend', 'name': 'Backend'},
                {'path': 'Atlas/components/backend/api', 'name': 'API', 'parent': 'Atlas/components/backend'},
                {'path': 'Atlas/components/ui', 'name': 'UI without tests'},
            ],
        },
    }, status=201)
    catalog = {'schema': 1, 'branch': 'dev', 'commit': commit, 'profile': 'nightly',
               'complete': True, 'tests': [{
                   'automation_id': 'api-health', 'title': 'Health endpoint contract',
                   'path': 'Atlas/components/backend/api/test_health.py',
                   'description': 'Health reports readiness.',
               }]}
    open_view(page, project, 'automation')
    page.get_by_role('button', name='Настроить', exact=True).click()
    page.get_by_role('textbox', name='Файл карты компонентов', exact=True).fill('metadata/components.json')
    page.get_by_role('button', name='Сохранить настройки', exact=True).click()
    expect(page.locator('.catalog-source-form')).to_have_count(0)
    expect(page.locator('.notice').filter(has_text='Источник сохранён')).to_be_visible()
    saved_source = project.api.call('GET', f'sources/{source["id"]}/')
    assert saved_source['component_manifest'] == 'metadata/components.json'
    page.locator('.catalog-panel input[type=file]').set_input_files({
        'name': 'structure-catalog.json', 'mimeType': 'application/json',
        'buffer': json.dumps(catalog).encode(),
    })
    structure = page.get_by_role('button', name='Добавить только структуру', exact=True)
    tests = page.get_by_role('button', name='Добавить автотесты и структуру', exact=True)
    expect(structure).to_be_enabled()
    expect(tests).to_be_enabled()
    expect(page.locator('.catalog-structure-preview')).to_contain_text('UI without tests')
    snapshots = project.api.call('GET', f'catalog-snapshots/?project={project.id}&source={source["id"]}')['results']
    snapshot_id = snapshots[0]['id']
    structure.click()
    expect(page.get_by_text('Структура добавлена без автотестов.', exact=False)).to_be_visible()
    expect(tests).to_be_enabled()
    assert project.api.call('GET', f'automation-tests/?project={project.id}')['count'] == 0
    assert project.api.call('GET', f'versions/?project={project.id}&latest=1')['count'] == 0
    components = project.api.call('GET', f'components/?project={project.id}')['results']
    assert {c['name'] for c in components} == {'Backend', 'API', 'UI without tests'}
    tests.click()
    expect(page.get_by_text('Изменения применены. Состав и SHA сохранены.', exact=True)).to_be_visible()
    expect(tests).to_have_count(0)
    snapshot = project.api.call('GET', f'catalog-snapshots/{snapshot_id}/')
    assert snapshot['commit'] == commit
    assert snapshot['applied_mode'] == 'tests'
    assert project.api.call('GET', f'automation-tests/?project={project.id}')['count'] == 1
    open_view(page, project, 'library')
    expect(page.locator('.case-table tbody tr')).to_have_count(1)
    expect(page.locator('.tree-name').filter(has_text='UI without tests')).to_be_visible()
    toast = page.locator('.workspace-page > .notice')
    expect(toast).to_be_visible()
    page.get_by_role('switch', name='Показывать автотесты', exact=True).click()
    expect(page.locator('.case-table tbody tr')).to_have_count(0)
    expect(page.locator('.tree-name').filter(has_text='UI without tests')).to_be_visible()
    toast.get_by_role('button', name='Закрыть', exact=True).click()
    expect(toast).to_have_count(0)
