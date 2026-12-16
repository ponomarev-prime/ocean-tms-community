"""UI execution -> evidence -> retry -> XLSX, with independent API/file checks."""
import hashlib
from datetime import datetime, timezone
import json
from pathlib import Path
from zipfile import ZipFile
from xml.etree import ElementTree as ET
from playwright.sync_api import expect
from conftest import BASE, draft, open_view

NS = {'s': 'http://schemas.openxmlformats.org/spreadsheetml/2006/main'}


def report_rows(path):
    # Same OOXML contract as tests/test_excel_reports.py; no extra dependencies.
    with ZipFile(path) as archive:
        sheets = ET.fromstring(archive.read('xl/workbook.xml')).find('s:sheets', NS)
        result = {}
        for i, sheet in enumerate(sheets, 1):
            xml = ET.fromstring(archive.read(f'xl/worksheets/sheet{i}.xml'))
            rows = [[''.join(cell.itertext()) for cell in row]
                    for row in xml.findall('s:sheetData/s:row', NS)]
            result[sheet.get('name')] = [dict(zip(rows[0], row)) for row in rows[1:]]
        return result


def test_case_launch_evidence_retry_excel_and_file_acl(page, project, role_page):
    output = Path('/results/execution-evidence')
    output.mkdir(exist_ok=True)
    api = project.api
    version = draft(project, description='Synthetic Atlas evidence journey. FAIL then PASS must retain both attempts.')
    api.call('POST', f'versions/{version["id"]}/transition/', {'action': 'submit'})
    _, reviewer = role_page('reviewer')
    reviewer.call('POST', f'versions/{version["id"]}/transition/', {'action': 'approve'})
    component = api.call('POST', 'delivery-components/', {'project': project.id, 'name': 'Synthetic UI'}, status=201)
    owner = api.call('GET', 'session/')['user']
    open_view(page, project, 'library', version)
    with page.expect_response(lambda r: r.request.method == 'POST' and r.url.endswith('/runs/')) as created:
        page.get_by_role('button', name='▷ Запустить вручную', exact=True).click()
    assert created.value.status == 201
    run = created.value.json()
    expect(page.locator('.execution-tree .scenario-node')).to_have_count(2)
    first = api.call('GET', f'executions/?run={run["id"]}')['results'][0]
    assert first['version'] == version['id'] and first['assignee'] == owner['id']
    assert first['snapshot']['steps'] == version['payload']['steps']

    def environment(ref):
        page.get_by_role('button', name='Изменить версии среды', exact=True).click()
        page.get_by_role('textbox', name='Новая сборка Synthetic UI', exact=True).fill(ref)
        page.get_by_role('textbox', name='Причина смены сборки').fill('Synthetic observed build before executing steps')
        page.get_by_label('Продолжение после смены сборки').select_option('continue')
        with page.expect_response(lambda r: r.url.endswith(f'/runs/{run["id"]}/environment/') and r.request.method == 'POST') as saved:
            page.get_by_role('button', name='Сохранить смену сборки', exact=True).click()
        assert saved.value.status == 200
        expect(page.get_by_role('button', name='Сохранить смену сборки', exact=True)).to_have_count(0)
        expect(page.locator('.execution-tree .scenario-node')).to_have_count(2)
        expect(page.locator('.notice').filter(has_text='Изменение среды сохранено.')).to_be_visible()

    def node(sid):
        return page.locator(f'.execution-tree .scenario-node[data-step-id="{sid}"]')

    def pass_step(sid, execution):
        with page.expect_response(lambda r: r.url.endswith(f'/executions/{execution["id"]}/step/') and r.request.method == 'PATCH') as saved:
            node(sid).locator('.mark-pass').click()
        assert saved.value.status == 200
        expect(node(sid)).to_have_attribute('data-status', 'PASSED')

    environment('synthetic-RC1')
    page.screenshot(path=str(output/'01-started.png'), full_page=True, animations='disabled')
    pass_step('open', first)
    actual = 'Synthetic failure: expected linked device is absent.'
    node('check').locator('.mark-fail').click()
    with page.expect_response(lambda r: r.url.endswith(f'/executions/{first["id"]}/step/') and r.request.method == 'PATCH') as saved:
        node('check').get_by_role('textbox').fill(actual)
    assert saved.value.status == 200
    data = b'Synthetic proof only\nExpected linked device: absent\n' + bytes(range(256))
    node('check').get_by_label('Другой результат или доказательства').click()
    with page.expect_response(lambda r: r.url.endswith('/attachments/') and r.request.method == 'POST') as uploaded:
        node('check').locator('input[type=file]').set_input_files({'name': 'synthetic-proof.bin', 'mimeType': 'application/octet-stream', 'buffer': data})
    assert uploaded.value.status == 201
    attachment = uploaded.value.json()
    assert attachment['execution'] == first['id'] and attachment['step_id'] == 'check'
    assert attachment['version'] is None and attachment['sha256'] == hashlib.sha256(data).hexdigest()
    page.reload()
    expect(node('check')).to_have_attribute('data-status', 'FAILED')
    expect(node('check').get_by_role('textbox')).to_have_value(actual)
    expect(node('check').get_by_role('link', name='▧ synthetic-proof.bin')).to_be_visible()
    page.screenshot(path=str(output/'02-failed-after-reload.png'), full_page=True, animations='disabled')

    with page.expect_response(lambda r: r.url.endswith(f'/executions/{first["id"]}/retry/') and r.request.method == 'POST') as retried:
        page.get_by_role('button', name='Новая попытка этого кейса', exact=True).click()
    assert retried.value.status == 201
    second = retried.value.json()
    expect(node('check')).to_have_attribute('data-status', 'NOT_RUN')
    assert second['attempt'] == 2 and second['results'] == {}
    environment('synthetic-RC2')
    pass_step('open', second)
    pass_step('check', second)
    page.screenshot(path=str(output/'03-retry-passed.png'), full_page=True, animations='disabled')
    page.get_by_role('button', name='Завершить', exact=True).click()
    with page.expect_response(lambda r: r.url.endswith(f'/runs/{run["id"]}/transition/') and r.request.method == 'POST') as finished:
        page.get_by_role('dialog').get_by_role('button', name='Завершить прогон', exact=True).click()
    assert finished.value.status == 200
    page.reload()
    expect(page.get_by_role('button', name='Завершить', exact=True)).to_have_count(0)
    completed = api.call('GET', f'runs/{run["id"]}/')
    assert completed['state'] == 'completed'
    page.locator(f'.execution-nav [data-execution-id="{first["id"]}"]').click()
    expect(node('check')).to_have_attribute('data-status', 'FAILED')
    expect(node('check').get_by_role('textbox')).to_have_value(actual)
    with page.expect_download() as downloaded:
        node('check').get_by_role('link', name='▧ synthetic-proof.bin').click()
    proof = output/'downloaded-proof.bin'
    downloaded.value.save_as(proof)
    assert proof.read_bytes() == data
    page.screenshot(path=str(output/'04-completed-original-failure.png'), full_page=True, animations='disabled')
    attempts = [api.call('GET', f'executions/{item["id"]}/') for item in (first, second)]
    assert [a['status'] for a in attempts] == ['FAILED', 'PASSED']
    for attempt, ref in zip(attempts, ('synthetic-RC1', 'synthetic-RC2')):
        assert attempt['version'] == version['id']
        for result in attempt['results'].values():
            assert result['environment']['components'][component['id']]['ref'] == ref
            assert result['actor'] == owner['id'] and result['at']

    page.locator('.global-nav').get_by_role('button', name='Дашборд', exact=True).click()
    page.get_by_role('button', name='Excel', exact=False).first.click()
    panel = page.get_by_role('region', name='Выгрузка результатов в Excel')
    expect(panel).to_contain_text(run['name'])
    with page.expect_response(lambda r: r.url.endswith('/exports/') and r.request.method == 'POST') as queued:
        panel.get_by_role('button', name='Сформировать Excel', exact=True).click()
    assert queued.value.status == 202
    job = queued.value.json()
    link = panel.get_by_role('link', name='Скачать .xlsx', exact=True)
    expect(link).to_be_visible()
    page.screenshot(path=str(output/'05-report-ready.png'), full_page=True, animations='disabled')
    with page.expect_download() as downloaded:
        link.click()
    xlsx = output/'run-report.xlsx'
    downloaded.value.save_as(xlsx)
    rows = report_rows(xlsx)
    assert len(rows['Прогоны']) == 1 and rows['Прогоны'][0]['ID прогона'] == run['id']
    assert rows['Прогоны'][0]['Состояние'] == 'Завершён'
    def assert_excel_time(serial, iso):
        seconds = (datetime.fromisoformat(iso.replace('Z', '+00:00')) - datetime(1899, 12, 30, tzinfo=timezone.utc)).total_seconds()
        assert abs(float(serial) * 86400 - seconds) < 0.001
    assert_excel_time(rows['Прогоны'][0]['Создан (UTC)'], completed['created_at'])
    assert_excel_time(rows['Прогоны'][0]['Завершён (UTC)'], completed['completed_at'])
    tests = sorted(rows['Тесты'], key=lambda r: int(r['Попытка']))
    assert len(tests) == 2 and [r['Результат'] for r in tests] == ['Провален', 'Успешен']
    for row, attempt in zip(tests, attempts):
        assert row['ID версии'] == version['id'] and row['Версия кейса'] == '1'
        assert row['ID попытки'] == attempt['id'] and row['Назначен'] == owner['username']
        assert row['Кейс / automation ID'] == attempt['snapshot']['key']
        assert_excel_time(row['Создано (UTC)'], attempt['created_at'])
    assert len(rows['Шаги']) == 4
    for row in rows['Шаги']:
        attempt = next(a for a in attempts if a['id'] == row['ID попытки'])
        result = attempt['results'][row['ID шага']]
        assert row['Результат'] == {'PASSED': 'Успешен', 'FAILED': 'Провален'}[result['status']]
        assert row['Фактический результат'] == result.get('actual', '')
        assert row['Кто отметил'] == owner['username'] and row['Время отметки (UTC)'] == result['at']
    assert len(rows['Версии']) == 4
    for row in rows['Версии']:
        assert json.loads(row['Факт'])['ref'] == ('synthetic-RC1' if row['ID попытки'] == first['id'] else 'synthetic-RC2')
    assert len(rows['Вложения']) == 1
    assert rows['Вложения'][0]['ID попытки'] == first['id']
    assert rows['Вложения'][0]['Шаг'] == 'check'
    assert rows['Вложения'][0]['Добавил'] == owner['username']
    assert rows['Вложения'][0]['SHA-256'] == attachment['sha256']
    _, outsider = role_page('outsider')
    denied = {}
    for kind, url in {'attachment': f'attachments/{attachment["id"]}/download/', 'excel': f'exports/{job["id"]}/download/'}.items():
        response = outsider.request.get(BASE + '/api/v1/' + url)
        assert response.status in (403, 404), response.status
        assert response.body() not in (data, xlsx.read_bytes())
        denied[kind] = response.status
    (output/'verification.json').write_text(json.dumps({'run': run['id'], 'version': version['id'],
        'attempts': [{'id': a['id'], 'attempt': a['attempt'], 'status': a['status']} for a in attempts],
        'attachment': attachment, 'denied': denied, 'sheets': rows, 'status': 'PASS'}, ensure_ascii=False, indent=2), encoding='utf-8')
