"""UI sharing roundtrip uses separate synthetic projects and independent API checks."""
import io
import base64
import hashlib
from pathlib import Path
import json
import zipfile
from types import SimpleNamespace
from uuid import uuid4
from playwright.sync_api import expect
from conftest import BASE, draft, configure


def test_select_export_import_cases_and_template(page, project, role_page, tmp_path):
    configure(project, origin={'enabled': False, 'required': False})
    root = project.api.call('POST', 'components/', {'project': project.id, 'name': 'store_ui'}, status=201)
    child = project.api.call('POST', 'components/', {'project': project.id, 'name': 'snapshots', 'parent': root['id']}, status=201)
    versions = []
    for number in range(2):
        v = draft(project, origin='Hidden source requirement', description='Portable description')
        v = project.api.call('PATCH', 'versions/'+v['id']+'/', {'revision': v['revision'], 'title': 'Portable scenario '+str(number), 'components': [child['id']]})
        versions.append(v)
    page.goto(BASE + f'/#project={project.id}&view=library')
    page.get_by_role('button', name='Выбрать страницу', exact=True).click()
    page.get_by_role('button', name='Поделиться', exact=True).click()
    dialog = page.get_by_role('dialog')
    expect(dialog.get_by_label('Сохранить структуру компонентов')).to_be_checked()
    with page.expect_download() as download:
        dialog.get_by_role('button', name='Скачать ZIP', exact=True).click()
    package = tmp_path / 'cases.zip'
    download.value.save_as(package)
    with zipfile.ZipFile(package) as archive:
        assert len(archive.namelist()) == 2
        assert all(n.startswith('store_ui/snapshots/') for n in archive.namelist())
        assert all(json.loads(archive.read(n))['case']['payload']['origin'] == 'Hidden source requirement' for n in archive.namelist())
    dialog.get_by_role('button', name='Закрыть обмен').click()
    page.get_by_role('button', name='Выгрузить найденные', exact=True).click()
    expect(dialog).to_contain_text('Последние сохранённые версии выбранных кейсов · 2')
    dialog.get_by_role('button', name='Закрыть обмен').click()
    # Explicit historical version export uses JSON when structure is off.
    page.goto(BASE + f'/#project={project.id}&view=library&case={versions[0]["id"]}')
    page.get_by_role('button', name='Поделиться версией', exact=True).click()
    dialog.get_by_label('Сохранить структуру компонентов').uncheck()
    with page.expect_download() as download:
        dialog.get_by_role('button', name='Скачать JSON', exact=True).click()
    json_file = tmp_path / 'case.json';download.value.save_as(json_file)
    assert json.loads(json_file.read_text())['case']['version']['id'] == versions[0]['id']
    dialog.get_by_role('button', name='Закрыть обмен').click()
    _, admin = role_page('admin')
    target = admin.call('POST', 'projects/', {'key': 'SH'+uuid4().hex[:8], 'name': 'Synthetic sharing recipient'}, status=201)
    admin.call('POST', f'projects/{target["id"]}/members/', {'username': 'e2e-owner', 'role': 'owner'})
    recipient = SimpleNamespace(id=target['id'], api=project.api, template=f'projects/{target["id"]}/case-template/')
    configure(recipient, origin={'enabled': False, 'required': False})
    page.goto(BASE + f'/?sharing={uuid4().hex}#project={target["id"]}&view=library')
    expect(page.locator('.library-page h1')).to_have_text('Synthetic sharing recipient')
    expect(page.get_by_role('button', name='Загрузить кейсы', exact=True)).to_have_count(0)
    page.locator('.global-nav').get_by_role('button', name='Дашборд', exact=True).click()
    expect(page.locator('.project-dashboard h1')).to_have_text('Synthetic sharing recipient')
    page.get_by_role('button', name='Все проекты', exact=True).click()
    expect(page.locator('.project-dashboard h1')).to_have_text('Обзор всех проектов')
    expect(page.get_by_role('button', name='Загрузить кейсы', exact=True)).to_have_count(0)
    page.get_by_role('button', name='Выбранный проект', exact=True).click()
    expect(page.locator('.project-dashboard h1')).to_have_text('Synthetic sharing recipient')
    page.screenshot(path='/results/project-case-import.png', full_page=True, animations='disabled')
    page.get_by_role('button', name='Загрузить кейсы', exact=True).click()
    dialog.get_by_label('Файл обмена Ocean TMS').set_input_files(package)
    expect(dialog.get_by_role('button', name='Импортировать выбранные (2)')).to_be_enabled()
    dialog.get_by_label('Сохранить директории как компоненты').check()
    dialog.get_by_label('Импортировать Portable scenario 1', exact=True).uncheck()
    dialog.screenshot(path='/results/sharing-preview.png')
    dialog.get_by_role('button', name='Импортировать выбранные (1)').click()
    expect(dialog.get_by_role('heading', name='Загрузка завершена')).to_be_visible()
    dialog.get_by_role('button', name='Закрыть обмен').click()
    expect(page.locator('.project-kpis strong').first).to_have_text('1')
    imported = project.api.call('GET', f'versions/?project={target["id"]}')['results']
    assert len(imported) == 1 and imported[0]['state'] == 'draft'
    assert imported[0]['payload']['origin'] == 'Hidden source requirement'
    assert not next(m for m in imported[0]['template_snapshot']['modules'] if m['id']=='origin')['enabled']
    assert imported[0]['payload']['steps'] == versions[0]['payload']['steps']
    folders = project.api.call('GET', f'components/?project={target["id"]}')['results']
    assert {c['name'] for c in folders} == {'store_ui', 'snapshots'}
    page.goto(BASE + f'/#project={project.id}&view=templates')
    page.get_by_role('button', name='Скачать шаблон', exact=True).click()
    with page.expect_download() as download:
        dialog.get_by_role('button', name='Скачать JSON', exact=True).click()
    template_file = tmp_path / 'template.json';download.value.save_as(template_file)
    dialog.get_by_role('button', name='Закрыть обмен').click()
    configure(recipient, origin={'enabled': True, 'required': False})
    page.goto(BASE + f'/#project={target["id"]}&view=templates')
    page.get_by_role('button', name='Загрузить шаблон', exact=True).click()
    dialog.get_by_label('Файл обмена Ocean TMS').set_input_files(template_file)
    dialog.get_by_role('button', name='В редактор шаблона', exact=True).click()
    # Import must not silently change the persisted project template.
    before = project.api.call('GET', recipient.template)['template']
    assert next(m for m in before['modules'] if m['id']=='origin')['enabled']
    page.get_by_role('button', name='Сохранить шаблон', exact=True).click()
    expect(page.locator('.page > .notice')).to_contain_text('Шаблон проекта сохранён.')
    after = project.api.call('GET', recipient.template)['template']
    assert not next(m for m in after['modules'] if m['id']=='origin')['enabled']
    page.set_viewport_size({'width':390,'height':844})
    page.get_by_role('button', name='Загрузить шаблон', exact=True).click()
    dialog.get_by_label('Файл обмена Ocean TMS').set_input_files(template_file)
    expect(dialog.get_by_role('button', name='В редактор шаблона')).to_be_visible()
    dialog.screenshot(path='/results/sharing-mobile.png', animations='disabled')


def test_full_archive_roundtrip_preserves_cases_files_and_is_idempotent(page, project, role_page, tmp_path):
    """Export/import through UI, independently compare every payload and file byte."""
    configure(project, origin={'enabled': False, 'required': False})
    api = project.api
    folders = {}
    for path in [('store_ui',), ('store_ui', 'Состав и связи'),
                 ('store_ui', 'navigation'), ('store_backend',), ('store_backend', 'api')]:
        folders[path] = api.call('POST', 'components/', {
            'project': project.id, 'name': path[-1],
            'parent': folders[path[:-1]]['id'] if len(path) > 1 else None,
        }, status=201)
    source = {}
    for number, paths in enumerate([
        [('store_ui', 'Состав и связи')],
        [('store_ui', 'navigation')],
        [('store_ui', 'navigation'), ('store_backend', 'api')],
    ]):
        title = f'Synthetic roundtrip {number + 1}'
        version = draft(project, description=f'Описание {number + 1}: проверка связанного устройства.',
                        origin=f'Исходное требование R01-{number + 1}', preconditions='Доступны два связанных устройства.',
                        cleanup='Вернуть исходный фильтр.', future_data={'preserve': [number, 'скрытое поле']})
        version = api.call('PATCH', f'versions/{version["id"]}/', {
            'revision': version['revision'], 'title': title,
            'components': [folders[path]['id'] for path in paths],
        })
        content = ('Доказательство ' + str(number) + '\n').encode() + bytes(range(256))
        csrf = api.call('GET', 'session/')['csrf']
        response = api.request.post(BASE + '/api/v1/attachments/',
            headers={'X-CSRFToken': csrf}, multipart={
                'project': project.id, 'version': version['id'], 'step_id': 'check' if number != 1 else '',
                'file': {'name': f'proof-{number}.bin', 'mimeType': 'application/octet-stream', 'buffer': content},
            })
        assert response.status == 201, response.text()
        source[title] = {'version': version, 'paths': {tuple(p) for p in paths}, 'bytes': content,
                         'attachment': response.json()}

    def download_selection(destination):
        page.get_by_role('button', name='Выбрать страницу', exact=True).click()
        page.get_by_role('button', name='Поделиться', exact=True).click()
        dialog = page.get_by_role('dialog')
        dialog.get_by_label('Сохранить структуру компонентов').check()
        with page.expect_download() as downloaded:
            dialog.get_by_role('button', name='Скачать ZIP', exact=True).click()
        downloaded.value.save_as(destination)
        dialog.get_by_role('button', name='Закрыть обмен').click()

    page.goto(BASE + f'/#project={project.id}&view=library')
    archive_path = tmp_path / 'full-roundtrip.zip'
    download_selection(archive_path)
    with zipfile.ZipFile(archive_path) as archive:
        assert len(archive.namelist()) == 3 and archive.testzip() is None
        assert any('Состав и связи/' in name for name in archive.namelist())
        for name in archive.namelist():
            raw = archive.read(name)
            assert raw.startswith(b'{\n')
            document = json.loads(raw)
            expected = source[document['case']['title']]
            assert document['case']['payload'] == expected['version']['payload']
            assert {tuple(p) for p in document['component_paths']} == expected['paths']
            assert base64.b64decode(document['attachments'][0]['content_base64']) == expected['bytes']

    _, admin = role_page('admin')
    target = admin.call('POST', 'projects/', {'key': 'RT'+uuid4().hex[:8], 'name': 'Synthetic full roundtrip recipient'}, status=201)
    admin.call('POST', f'projects/{target["id"]}/members/', {'username': 'e2e-owner', 'role': 'owner'})
    recipient = SimpleNamespace(id=target['id'], api=api, template=f'projects/{target["id"]}/case-template/')
    configure(recipient, origin={'enabled': False, 'required': False})
    page.goto(BASE + f'/?roundtrip={uuid4().hex}#project={target["id"]}&view=dashboard&scope=project')
    expect(page.locator('.project-dashboard h1')).to_have_text('Synthetic full roundtrip recipient')
    identities = None
    for repeat in range(2):
        page.get_by_role('button', name='Загрузить кейсы', exact=True).click()
        dialog = page.get_by_role('dialog')
        dialog.get_by_label('Файл обмена Ocean TMS').set_input_files(archive_path)
        dialog.get_by_label('Сохранить директории как компоненты').check()
        with page.expect_response(lambda r: '/sharing/import/' in r.url and r.request.method == 'POST') as imported:
            dialog.get_by_role('button', name='Импортировать выбранные (3)', exact=True).click()
        assert imported.value.status == 200
        rows = imported.value.json()['rows']
        assert len(rows) == 3
        assert {r['state'] for r in rows} == ({'draft'} if repeat == 0 else {'skipped'})
        expect(dialog.get_by_role('heading', name='Загрузка завершена')).to_be_visible()
        dialog.screenshot(path=f'/results/full-roundtrip-import-{repeat + 1}.png', animations='disabled')
        dialog.get_by_role('button', name='Закрыть обмен').click()
        expect(page.locator('.project-kpis strong').first).to_have_text('3')
        versions = api.call('GET', f'versions/?project={target["id"]}')['results']
        components = api.call('GET', f'components/?project={target["id"]}')['results']
        attachments = api.call('GET', f'attachments/?project={target["id"]}')['results']
        assert len(versions) == 3 and len(components) == 5 and len(attachments) == 3
        current = {key: sorted(row['id'] for row in values) for key, values in
                   [('versions', versions), ('components', components), ('attachments', attachments)]}
        if identities is None:
            identities = current
        assert current == identities
        by_id = {c['id']: c for c in components}

        def component_path(identifier):
            node = by_id[identifier]
            return (*component_path(node['parent']), node['name']) if node['parent'] else (node['name'],)

        for version in versions:
            expected = source[version['title']]
            assert version['state'] == 'draft'
            payload = dict(version['payload'])
            provenance = payload.pop('sharing_history')
            assert len(provenance) == 1
            assert provenance[0]['case']['version']['id'] == expected['version']['id']
            assert payload == expected['version']['payload']
            assert {component_path(c) for c in version['components']} == expected['paths']
            assert not next(m for m in version['template_snapshot']['modules'] if m['id'] == 'origin')['enabled']
            files = [a for a in attachments if a['version'] == version['id']]
            assert len(files) == 1
            file = files[0]
            for field in ('name', 'sha256', 'size', 'step_id'):
                assert file[field] == expected['attachment'][field]
            download = api.request.get(BASE + f'/api/v1/attachments/{file["id"]}/download/')
            assert download.ok and download.body() == expected['bytes']
            assert hashlib.sha256(download.body()).hexdigest() == file['sha256']

    # Another export proves the imported memberships and files remain portable.
    page.goto(BASE + f'/#project={target["id"]}&view=library')
    second_archive = tmp_path / 'recipient-export.zip'
    download_selection(second_archive)
    with zipfile.ZipFile(second_archive) as archive:
        assert len(archive.namelist()) == 3
        for name in archive.namelist():
            doc = json.loads(archive.read(name))
            expected = source[doc['case']['title']]
            assert {tuple(p) for p in doc['component_paths']} == expected['paths']
            assert doc['case']['payload']['steps'] == expected['version']['payload']['steps']
            assert base64.b64decode(doc['attachments'][0]['content_base64']) == expected['bytes']
    # No writes to original cases during export or import.
    for expected in source.values():
        saved = api.call('GET', f'versions/{expected["version"]["id"]}/')
        assert saved == expected['version']
    Path('/results/full-roundtrip-verification.json').write_text(json.dumps({
        'cases': 3, 'components': 5, 'attachments': 3, 'imports': 2,
        'repeat_skipped': 3, 'payloads_equal': True, 'downloaded_bytes_equal': True,
        'same_ids_after_repeat': True, 'source_unchanged': True,
    }, indent=2), encoding='utf-8')
