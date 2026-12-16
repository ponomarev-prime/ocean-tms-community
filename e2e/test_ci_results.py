"""User imports a controller report, inspects a failure and downloads evidence."""
import hashlib
import io
import json
import zipfile
from pathlib import Path

from playwright.sync_api import expect
from conftest import BASE


def test_ci_infrastructure_stop_is_readable_without_test_results(page,project):
    raw=b'[]'
    manifest={'schema':1,'run':{'id':'synthetic-no-vm','sha':'a'*40,'pipeline_id':101,'job_id':102,'exit_code':2},
        'results':'results.json','files':[{'path':'results.json','size':2,'sha256':hashlib.sha256(raw).hexdigest()}]}
    report={'run_id':'synthetic-no-vm','test_revision':'a'*40,'pipeline_id':101,'job_id':102,
        'infrastructure':'ERROR','cleanup':'PASS','reason':'Insufficient RAM; VM was not created; product tests did not run.'}
    stream=io.BytesIO()
    with zipfile.ZipFile(stream,'w') as z:
        z.writestr('nightly-results/run.json',json.dumps(report))
        z.writestr('nightly-results/atlas-import/tms-manifest.json',json.dumps(manifest))
        z.writestr('nightly-results/atlas-import/results.json',raw)
    page.goto(BASE+f'/#project={project.id}&view=integrations')
    page.locator('input[type=file][accept=".zip"]').set_input_files({'name':'synthetic-stop.zip','mimeType':'application/zip','buffer':stream.getvalue()})
    expect(page.locator('tbody tr')).to_have_count(1)
    run=project.api.call('GET',f'runs/?project={project.id}')['results'][0]
    assert run['state']=='incomplete'
    assert project.api.call('GET',f'executions/?run={run["id"]}')['count']==0
    page.goto(BASE+f'/#project={project.id}&view=runs&run={run["id"]}')
    expect(page.get_by_role('heading',name='Результаты тестов не получены')).to_be_visible()
    context=page.get_by_label('Состояние инфраструктуры',exact=True)
    expect(context).to_contain_text('Insufficient RAM')
    expect(context).to_contain_text('Очистка стенда: PASS')
    expect(page.get_by_role('heading',name='Выберите сценарий',exact=True)).to_have_count(0)
    with page.expect_download() as download:
        page.get_by_role('link',name='Скачать архив результатов',exact=True).click()
    assert Path(download.value.path()).read_bytes()==stream.getvalue()
    page.reload();expect(context).to_contain_text('Insufficient RAM')


def test_ci_report_import_redelivery_and_readable_result(page, project):
    report = {'pipeline_id': '101', 'job_id': '102', 'test_revision': 'a'*40,
        'name': 'Synthetic CI delivery', 'suites': [{'name': 'API', 'cases': [
            {'nodeid': 'test_api.py::test_topology', 'title': 'Topology returns the requested object',
             'status': 'FAIL', 'seconds': 1.25, 'reason': 'Expected object 123, received an empty response'}]}]}
    stream = io.BytesIO()
    with zipfile.ZipFile(stream, 'w') as archive:
        archive.writestr('nightly-results/run.json', json.dumps(report))
        archive.writestr('nightly-results/evidence/response.txt', 'Synthetic empty response')
    raw = stream.getvalue()
    page.goto(BASE+f'/#project={project.id}&view=integrations')
    section = page.locator('section').filter(has=page.get_by_role('heading', name='Интеграции', exact=True))
    upload = section.locator('input[type=file][accept=".zip"]')
    for count in range(1, 3):
        with page.expect_response(lambda r: '/api/v1/imports/' in r.url and r.request.method == 'POST') as response:
            upload.set_input_files({'name': 'synthetic-ci.zip', 'mimeType': 'application/zip', 'buffer': raw})
        assert response.value.status == 202
        expect(section.locator('tbody tr')).to_have_count(count)
    runs = project.api.call('GET', f'runs/?project={project.id}')['results']
    assert len(runs) == 1
    run = runs[0]
    executions = project.api.call('GET', f'executions/?run={run["id"]}')
    assert executions['count'] == 1
    execution = executions['results'][0]
    assert execution['status'] == 'FAILED' and execution['results'] == {} and execution['version'] is None
    page.goto(BASE+f'/#project={project.id}&view=runs&run={run["id"]}&execution={execution["id"]}')
    result = page.get_by_role('region', name='Результат автотеста')
    # Section has an accessible label and remains readable without opening raw JSON.
    expect(result).to_contain_text('Expected object 123, received an empty response')
    expect(result).to_contain_text('Пошаговых результатов в этом отчёте нет')
    expect(page.get_by_role('heading', name='Topology returns the requested object', exact=True)).to_be_visible()
    expect(page.get_by_role('button', name='Следующий непроверенный ↓')).to_have_count(0)
    expect(page.get_by_role('region', name='Доставка результатов CI')).to_contain_text('a'*40)
    with page.expect_download() as download:
        page.get_by_role('link', name='Скачать архив результатов', exact=True).first.click()
    assert hashlib.sha256(Path(download.value.path()).read_bytes()).digest() == hashlib.sha256(raw).digest()
    page.reload()
    expect(result).to_contain_text('Expected object 123')
    out = Path('/results/ci-delivery'); out.mkdir(exist_ok=True)
    page.screenshot(path=str(out/'synthetic-ci-import.png'), full_page=True, animations='disabled')


def test_collection_review_links_existing_result_without_changing_verdict(page, project):
    source=project.api.call('POST','sources/',{'project':project.id,'name':'Synthetic Store source',
        'repository_url':'https://gitlab.example/team/tests','branch':'dev','directory':'Atlas'},status=201)
    records=[{'id':'original-result','automation_id':'stable-ui','nodeid':'old.py::test_ui',
              'status':'failed','duration':0.5,'steps':[],'phases':[{'phase':'call','error':'Expected title is missing'}]}]
    raw=json.dumps(records).encode()
    manifest={'schema':1,'run':{'id':'synthetic-collection-link','sha':'a'*40},'results':'results.json',
              'files':[{'path':'results.json','size':len(raw),'sha256':hashlib.sha256(raw).hexdigest()}]}
    stream=io.BytesIO()
    with zipfile.ZipFile(stream,'w') as z:
        z.writestr('tms-manifest.json',json.dumps(manifest));z.writestr('results.json',raw)
    page.goto(BASE+f'/#project={project.id}&view=integrations')
    section=page.locator('section').filter(has=page.get_by_role('heading',name='Интеграции',exact=True))
    section.locator('input[type=file][accept=".zip"]').set_input_files({'name':'result.zip','mimeType':'application/zip','buffer':stream.getvalue()})
    expect(section.locator('tbody tr')).to_have_count(1)
    run=project.api.call('GET',f'runs/?project={project.id}')['results'][0]
    before=project.api.call('GET',f'executions/?run={run["id"]}')['results'][0]
    assert before['case'] is None
    data={'schema':1,'branch':'dev','commit':'a'*40,'profile':'ptt','complete':False,
          'tests':[{'automation_id':'stable-ui','path':'Atlas/components/ui/test_ui.py','title':'Synthetic UI scenario'}]}
    page.goto(BASE+f'/#project={project.id}&view=automation')
    expect(page.locator('.catalog-panel input[type=file]')).to_be_enabled()
    page.locator('.catalog-panel input[type=file]').set_input_files({'name':'catalog.json','mimeType':'application/json','buffer':json.dumps(data).encode()})
    page.get_by_role('button',name='Добавить автотесты и структуру',exact=True).click()
    expect(page.get_by_text('Изменения применены. Состав и SHA сохранены.',exact=True)).to_be_visible()
    page.get_by_role('button',name='Сопоставить результаты',exact=True).click()
    expect(page.get_by_text('Найдено связей: 1',exact=True)).to_be_visible()
    page.get_by_role('button',name='Применить связи',exact=True).click()
    expect(page.get_by_role('button',name='Применить связи',exact=True)).to_have_count(0)
    after=project.api.call('GET',f'executions/{before["id"]}/')
    assert after['case'] and after['version'] and after['raw']==before['raw'] and after['status']=='FAILED'
    page.goto(BASE+f'/#project={project.id}&view=runs&run={run["id"]}&execution={after["id"]}')
    expect(page.get_by_role('region',name='Результат автотеста')).to_contain_text('Expected title is missing')
    link=page.get_by_role('link',name=f'Открыть {after["snapshot"]["key"]} в библиотеке ↗',exact=True)
    expect(link).to_be_visible();link.click()
    expect(page.get_by_role('heading',name='Synthetic UI scenario',exact=True)).to_be_visible()
    page.reload();expect(page.get_by_role('heading',name='Synthetic UI scenario',exact=True)).to_be_visible()
    out=Path('/results/ci-delivery');out.mkdir(exist_ok=True)
    page.screenshot(path=str(out/'collection-linked-case.png'),full_page=True,animations='disabled')


def test_not_passed_filter_shared_by_compact_and_expanded_list(page, project):
    outcomes = ['passed', 'failed', 'blocked', 'skipped', 'error', 'not_run', 'xfailed', 'xpassed']
    records = [{'id': str(i), 'automation_id': 'test-'+status, 'title': 'Synthetic '+status,
                'status': status, 'duration': 0, 'steps': []} for i, status in enumerate(outcomes)]
    raw = json.dumps(records).encode()
    manifest = {'schema': 1, 'run': {'id': 'synthetic-mixed-filter'}, 'results': 'results.json',
                'files': [{'path': 'results.json', 'size': len(raw), 'sha256': hashlib.sha256(raw).hexdigest()}]}
    stream = io.BytesIO()
    with zipfile.ZipFile(stream, 'w') as z:
        z.writestr('tms-manifest.json', json.dumps(manifest)); z.writestr('results.json', raw)
    page.goto(BASE+f'/#project={project.id}&view=integrations')
    page.locator('input[type=file][accept=".zip"]').set_input_files({'name': 'mixed.zip', 'mimeType': 'application/zip', 'buffer': stream.getvalue()})
    expect(page.locator('tbody tr')).to_have_count(1)
    run = project.api.call('GET', f'runs/?project={project.id}')['results'][0]
    ex = project.api.call('GET', f'executions/?run={run["id"]}&status=PASSED')['results'][0]
    page.goto(BASE+f'/#project={project.id}&view=runs&run={run["id"]}&execution={ex["id"]}')
    nav = page.get_by_role('complementary', name='Навигация по тестам прогона')
    listing = nav.get_by_label('Список тестов прогона', exact=True)
    status = nav.get_by_role('combobox', name='Результат теста в прогоне')
    status.select_option(label='Все, кроме успешных')
    expect(listing.locator('button')).to_have_count(7)
    expect(listing).not_to_contain_text('Synthetic passed')
    expect(page.get_by_role('heading', name='Synthetic passed', exact=True)).to_be_visible()
    nav.get_by_role('button', name='Открыть тесты прогона').click()
    dialog = page.get_by_role('dialog', name='Тесты прогона', exact=True)
    modal_filter = dialog.get_by_role('combobox', name='Результат в развёрнутом списке')
    expect(modal_filter).to_have_value('not_passed')
    expect(dialog.locator('tbody tr')).to_have_count(7)
    modal_filter.select_option('PASSED')
    expect(dialog.locator('tbody tr')).to_have_count(1)
    page.keyboard.press('Escape')
    expect(status).to_have_value('PASSED')
    expect(listing.locator('button')).to_have_count(1)
