"""Preview and accept source moves while manual versions retain their identity."""
import json
from playwright.sync_api import expect
from conftest import BASE, draft, open_view


def test_component_v2_preview_move_preserves_manual_case_and_run(page, project, role_page):
    source = project.api.call('POST', 'sources/', {
        'project': project.id, 'name': 'Synthetic structure evolution',
        'repository_url': 'https://gitlab.example/team/identity', 'branch': 'dev', 'directory': 'Atlas',
    }, status=201)
    mapping = {'schema': 1, 'commit': 'a'*40, 'evidence': 'https://gitlab.example/team/identity/components.json',
               'nodes': [{'path': 'Atlas/components/ui', 'name': 'ui'}]}
    payload = {'schema': 1, 'branch': 'dev', 'commit': 'a'*40, 'profile': 'synthetic',
               'complete': True, 'tests': [], 'component_map': mapping}
    snap = project.api.call('POST', f'sources/{source["id"]}/preview/',
        {'revision': source['revision'], 'catalog': payload}, status=201)
    project.api.call('POST', f'catalog-snapshots/{snap["id"]}/apply/', {'mode': 'structure'})
    folder = project.api.call('GET', f'components/?project={project.id}')['results'][0]
    local = project.api.call('POST', 'components/', {'project': project.id, 'parent': folder['id'], 'name': 'manual_checks'}, status=201)
    manual = draft(project, description='Manual scenario survives source restructuring')
    manual = project.api.call('PATCH', f'versions/{manual["id"]}/',
        {'revision': manual['revision'], 'components': [folder['id']]})
    project.api.call('POST', f'versions/{manual["id"]}/transition/', {'action': 'submit'})
    _, reviewer = role_page('reviewer')
    reviewer.call('POST', f'versions/{manual["id"]}/transition/', {'action': 'approve'})
    run = project.api.call('POST', 'runs/', {'project': project.id, 'name': 'Before source move',
        'selection': {'case_ids': [manual['case']]}}, status=201)
    original = project.api.call('GET', f'executions/?run={run["id"]}')['results']
    original_version = project.api.call('GET', f'versions/{manual["id"]}/')
    mapping.update(schema=2, commit='b'*40)
    mapping['nodes'][0].update(id='product.ui', legacy_path='Atlas/components/ui')
    payload.update(commit='b'*40)
    open_view(page, project, 'automation')
    upload = page.locator('.catalog-panel input[type=file]')
    upload.set_input_files({'name': 'migration.json', 'mimeType': 'application/json', 'buffer': json.dumps(payload).encode()})
    expect(page.locator('.catalog-structure-preview')).to_contain_text('Закрепить ID, сохранить папку и связи')
    page.get_by_role('button', name='Добавить только структуру', exact=True).click()
    expect(page.locator('div.notice')).to_contain_text('Структура добавлена. Автотесты не импортированы.'); expect(upload).to_be_enabled()
    mapping.update(commit='c'*40)
    mapping['nodes'] = [
        {'id': 'product.shell', 'name': 'shell', 'path': 'Atlas/components/shell'},
        {'id': 'product.ui', 'name': 'views', 'path': 'Atlas/components/shell/views', 'parent_id': 'product.shell'},
    ]
    payload.update(commit='c'*40)
    upload.set_input_files({'name': 'move.json', 'mimeType': 'application/json', 'buffer': json.dumps(payload).encode()})
    preview = page.locator('.catalog-structure-preview')
    expect(preview).to_contain_text('Atlas/components/ui →')
    expect(preview).to_contain_text('Atlas/components/shell/views')
    page.screenshot(path='/results/component-v2-preview.png', full_page=True)
    page.get_by_role('button', name='Добавить только структуру', exact=True).click()
    expect(page.locator('div.notice')).to_contain_text('Структура добавлена. Автотесты не импортированы.'); expect(upload).to_be_enabled()
    moved = project.api.call('GET', f'components/{folder["id"]}/')
    assert moved['source_node_id'] == 'product.ui' and moved['source_path'] == 'Atlas/components/shell/views'
    assert project.api.call('GET', f'components/{local["id"]}/')['parent'] == folder['id']
    assert project.api.call('GET', f'executions/?run={run["id"]}')['results'] == original
    saved = project.api.call('GET', f'versions/{manual["id"]}/')
    for key in ('id', 'number', 'payload', 'template_snapshot', 'components', 'state'):
        assert saved[key] == original_version[key]
    # Repeat upload/apply must not create another component or scenario.
    upload.set_input_files({'name': 'move-again.json', 'mimeType': 'application/json', 'buffer': json.dumps(payload).encode()})
    expect(preview).not_to_contain_text('Atlas/components/ui →')
    page.get_by_role('button', name='Добавить только структуру', exact=True).click()
    expect(page.locator('div.notice')).to_contain_text('Структура добавлена. Автотесты не импортированы.'); expect(upload).to_be_enabled()
    assert project.api.call('GET', f'components/?project={project.id}')['count'] == 3
    assert project.api.call('GET', f'versions/?project={project.id}&latest=1')['count'] == 1
    page.goto(BASE + f'/#project={project.id}&view=library&mode=components&component={folder["id"]}')
    expect(page.locator('.tree-row.selected')).to_contain_text('views')
    expect(page.locator('.case-table')).to_contain_text(manual['title'])
    page.reload()
    expect(page.locator('.tree-row.selected')).to_contain_text('views')
    expect(page.locator('.case-table')).to_contain_text(manual['key'])
    page.screenshot(path='/results/component-v2-library.png', full_page=True)
