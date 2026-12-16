"""Library information density and actual browser-history regression.

Fixtures are synthetic; no product repository or live demo data is touched.
"""
import re
from urllib.parse import parse_qs, urlsplit

from playwright.sync_api import expect

from conftest import draft, open_view


def import_catalog(project, count=26):
    commit = 'b' * 40
    source = project.api.call('POST', 'sources/', {
        'project': project.id, 'name': 'Store Python Browser Tests',
        'repository_url': 'https://gitlab.example/team/store-tests',
        'branch': 'feature/catalog-browser', 'directory': 'Atlas',
        'component_map': {
            'schema': 1, 'commit': commit,
            'evidence': f'https://gitlab.example/team/store-tests/-/blob/{commit}/components.json',
            'nodes': [
                {'path': 'Atlas/components/store_backend', 'name': 'Store Backend'},
                {'path': 'Atlas/components/store_backend/rest_api', 'name': 'REST API',
                 'parent': 'Atlas/components/store_backend'},
            ],
        },
    }, status=201)
    snapshot = project.api.call('POST', f'sources/{source["id"]}/preview/', {
        'revision': source['revision'], 'catalog': {
            'schema': 1, 'branch': source['branch'], 'commit': commit,
            'profile': 'nightly', 'complete': True,
            'tests': [{
                'automation_id': f'api-{i:03d}',
                'path': f'Atlas/components/store_backend/rest_api/ptt/test_{i:03d}.py',
                'title': f'API contract {i:03d}',
                'description': 'Verify runtime fields without mutating the connector.',
            } for i in range(count)],
        },
    }, status=201)
    project.api.call('POST', f'catalog-snapshots/{snapshot["id"]}/apply/', {})
    return source, commit


def test_auto_case_provenance_and_browser_back_preserve_library(page, project):
    source, commit = import_catalog(project)
    open_view(page, project, 'library')
    page.get_by_role('button', name='Развернуть Store Backend', exact=True).click()
    page.locator('.tree-name').filter(has_text='REST API').click()
    expect(page.locator('.case-table tbody tr')).to_have_count(26)
    page.get_by_role('textbox', name='Поиск кейсов').fill('API contract')
    page.get_by_role('button', name='Найти', exact=True).click()
    page.locator('.pagination select').select_option(label='25')
    expect(page.locator('.case-table tbody tr')).to_have_count(25)
    expect(page.get_by_role('button', name='Назад', exact=True)).to_be_disabled()
    page.get_by_role('button', name='Далее', exact=True).click()
    expect(page.locator('.case-table tbody tr')).to_have_count(1)
    expect(page.get_by_role('button', name='Далее', exact=True)).to_be_disabled()
    expect(page.locator('.pagination')).to_contain_text('26 - 26 из 26')
    list_url = page.url
    expected_query = parse_qs(urlsplit(list_url).fragment)
    assert expected_query['offset'] == ['25']
    assert expected_query['search'] == ['API contract']
    assert expected_query['component']
    row = page.locator('.case-table tbody tr').first
    expect(row).to_contain_text('Автоматический')
    expect(row).not_to_contain_text('0 шагов')
    expect(row).not_to_contain_text('manual')
    cells = row.locator('td')
    assert cells.nth(1).bounding_box()['width'] > cells.nth(0).bounding_box()['width'] * 4
    page.locator('.tree-resizer').focus()
    page.locator('.tree-resizer').press('ArrowRight')
    tree_width = page.locator('.explorer-tree').bounding_box()['width']
    row.click()
    expect(page.locator('.automation-provenance')).to_be_visible()
    expect(page).to_have_url(re.compile(r'case='))
    facts = page.locator('.source-facts')
    for value in [source['repository_url'], source['branch'], commit, 'api-025',
                  'Atlas/components/store_backend/rest_api/ptt/test_025.py']:
        expect(facts).to_contain_text(value)
    expect(page.get_by_role('link', name='Открыть код', exact=False)).to_have_attribute(
        'href', re.compile('/-/blob/' + commit + '/'))
    expect(page.locator('.automation-description')).to_contain_text('Verify runtime fields')
    expect(page.get_by_text('Пошаговый сценарий не импортирован', exact=True)).to_be_visible()
    expect(page.locator('.case-module')).to_have_count(0)
    expect(page.locator('.case-template-stamp')).to_have_count(0)
    expect(page.locator('.document-meta')).to_contain_text('Автоматический')
    expect(page.get_by_role('group', name='Обозначения теста')).to_have_text('GitLab')
    page.screenshot(path='/results/library-auto-provenance.png', full_page=True)
    page.go_back()
    expect(page.locator('.case-table tbody tr')).to_have_count(1)
    expect(page).to_have_url(list_url)
    expect(page.locator('.tree-row.selected')).to_contain_text('REST API')
    expect(page.get_by_role('textbox', name='Поиск кейсов')).to_have_value('API contract')
    assert abs(page.locator('.explorer-tree').bounding_box()['width'] - tree_width) < 2
    page.go_forward()
    expect(page.locator('.automation-provenance')).to_be_visible()
    page.get_by_role('button', name='К списку', exact=False).click()
    expect(page).to_have_url(list_url)
    expect(page.locator('.case-table tbody tr')).to_have_count(1)
    page.reload()
    expect(page.locator('.case-table tbody tr')).to_have_count(1)
    expect(page.locator('.tree-row.selected')).to_contain_text('REST API')
    expect(page.locator('.pagination select option:checked')).to_have_text('25')
    page.screenshot(path='/results/library-restored-context.png', full_page=True)


def test_manual_read_view_hides_empty_modules_but_editor_keeps_fields(page, project):
    version = draft(project, type='manual', description='Verify the linked device opens from its topology card.')
    open_view(page, project, 'library', version)
    expect(page.locator('.case-module[data-module="description"]')).to_contain_text('linked device')
    expect(page.locator('.case-module[data-module="origin"]')).to_have_count(0)
    expect(page.locator('.case-module[data-module="preconditions"]')).to_have_count(0)
    expect(page.locator('.scenario-node')).to_have_count(2)
    expect(page.locator('.document-meta')).to_contain_text('Ручной')
    expect(page.locator('.document-meta').get_by_text('Ручной', exact=True)).to_have_count(1)
    expect(page.get_by_role('group', name='Обозначения теста')).to_have_count(0)
    page.get_by_role('button', name='Редактировать', exact=True).click()
    expect(page.get_by_role('textbox', name='История появления', exact=True)).to_be_visible()
    page.get_by_role('textbox', name='История появления', exact=True).fill('Synthetic regression BUG-24')
    page.get_by_role('button', name='Сохранить', exact=True).first.click()
    expect(page.get_by_role('button', name='Редактировать', exact=True)).to_be_visible()
    page.reload()
    expect(page.locator('.case-module[data-module="origin"]')).to_contain_text('Synthetic regression BUG-24')
    saved = project.api.call('GET', f'versions/{version["id"]}/')
    assert saved['payload']['steps'] == version['payload']['steps']
    assert saved['payload']['origin'] == 'Synthetic regression BUG-24'
