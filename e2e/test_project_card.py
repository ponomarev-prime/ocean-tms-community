"""Project passport -> product map -> author/reviewer -> manual result.

All product metadata is synthetic. API only seeds the project/users/library
folder and source; edits, creation of a case, review and execution use the UI.
"""
import json
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

from playwright.sync_api import expect
from conftest import BASE, open_view


def card(page, project):
    page.goto(BASE + f'/#project={project.id}&view=project-card')
    expect(page.locator('.product-passport-page h1')).to_be_visible()
    return page.locator('tms-project-card')


def test_project_map_manual_journey(page, project, role_page):
    out = Path('/results/project-card')
    out.mkdir(exist_ok=True)
    api = project.api
    folder = api.call('POST', 'components/', {'project': project.id, 'name': 'snapshots'}, status=201)
    api.call('POST', 'sources/', {'project': project.id, 'name': 'Synthetic Store Python Tests',
        'repository_url': 'https://gitlab.example/store/tests', 'branch': 'feature/product-map', 'directory': 'Atlas'}, status=201)
    view = card(page, project)
    view.get_by_role('button', name='Редактировать проект', exact=True).click()
    view.get_by_label('Название проекта', exact=True).fill('Synthetic Store product map')
    view.get_by_label('Назначение и описание', exact=True).fill('Учебная карта: оператор находит snapshot и проверяет его данные. Это проверка Atlas, не Store.')
    view.get_by_role('button', name='+ Ссылка', exact=True).click()
    view.get_by_label('Название ресурса 1', exact=True).fill('Synthetic product requirements')
    view.get_by_label('URL ресурса 1', exact=True).fill('https://example.com/store/requirements')
    view.get_by_role('button', name='Сохранить проект', exact=True).click()
    expect(view.get_by_role('status')).to_have_text('Карточка проекта сохранена')
    expect(view.get_by_role('link', name='Synthetic product requirements', exact=False)).to_have_attribute('href', 'https://example.com/store/requirements')

    view.get_by_role('button', name='+ Компонент', exact=True).click()
    view.get_by_label('Имя компонента', exact=True).fill('store_ui')
    view.get_by_label('Назначение компонента', exact=True).fill('Пользовательские представления и навигация')
    view.get_by_label('Репозиторий компонента', exact=True).fill('https://gitlab.example/store/ui')
    view.get_by_label('Пути в коде', exact=True).fill('src/views\nsrc/navigation')
    view.get_by_label('Compose-сервисы', exact=True).fill('store-ui')
    view.get_by_label('Источник карты / Compose', exact=True).fill('https://gitlab.example/store/deploy/-/blob/dev/compose.yaml')
    view.get_by_role('button', name='Сохранить компонент', exact=True).click()
    expect(view.get_by_role('status')).to_have_text('Компонент сохранён')
    product = api.call('GET', f'projects/{project.id}/card/')['components'][0]
    view.get_by_role('button', name='+ Компонент', exact=True).click()
    view.get_by_label('Имя компонента', exact=True).fill('snapshots')
    view.get_by_label('Назначение компонента', exact=True).fill('Каталог сохранённых состояний')
    view.locator('.folder-picker label').filter(has_text='snapshots').get_by_role('checkbox').check()
    view.get_by_role('button', name='Сохранить компонент', exact=True).click()
    expect(view.get_by_role('status')).to_have_text('Компонент сохранён')
    # Both saves show the same status. Wait for the new selection before the API read.
    expect(view.locator('.component-title h2')).to_have_text('snapshots')
    model = api.call('GET', f'projects/{project.id}/card/')
    child = next(c for c in model['components'] if c['name'] == 'snapshots')
    assert child['parent'] == product['id'] and child['folders'] == [folder['id']]
    page.reload()
    expect(view.locator('.source-list')).to_contain_text('feature/product-map')
    view.locator('.node').filter(has_text='snapshots').click()
    expect(view.locator('.component-title h2')).to_have_text('snapshots')
    page.screenshot(path=str(out/'01-product-map.png'), full_page=True, animations='disabled')
    view.get_by_role('button', name='Тесты →', exact=True).click()
    expect(page.locator('.folder-heading .breadcrumbs')).to_contain_text('snapshots')
    page.get_by_role('button', name='+ Новый кейс', exact=True).click()
    page.get_by_label('Название кейса', exact=True).fill('Synthetic snapshot lookup')
    page.get_by_role('textbox', name='Описание', exact=True).fill('Проверить переход от компонента продукта к нужной проверке.')
    action = page.get_by_placeholder('Что нужно сделать?').first
    action.fill('Открыть карту проекта и выбрать snapshots')
    action.press('Control+Enter')
    page.get_by_placeholder('Что должно произойти?').first.fill('Открыт нужный модуль и связанная папка тестов')
    page.get_by_role('button', name='Сохранить', exact=True).first.click()
    expect(page.get_by_role('button', name='Редактировать', exact=True)).to_be_visible()
    version_id = parse_qs(urlsplit(page.url).fragment)['case'][0]
    version = api.call('GET', f'versions/{version_id}/')
    assert version['components'] == [folder['id']]
    page.get_by_role('button', name='Отправить на ревью', exact=True).click()
    expect(page.get_by_role('button', name='Утвердить', exact=True)).to_be_disabled()
    reviewer, _ = role_page('reviewer')
    open_view(reviewer, project, 'library', version)
    reviewer.get_by_role('button', name='Утвердить', exact=True).click()
    expect(reviewer.get_by_text('Кейс готов к выполнению', exact=True)).to_be_visible()
    page.reload()
    with page.expect_response(lambda r: r.request.method == 'POST' and r.url.endswith('/runs/')) as created:
        page.get_by_role('button', name='▷ Запустить вручную', exact=True).click()
    assert created.value.status == 201
    run = created.value.json()
    expect(page.locator('.execution-tree .scenario-node')).to_have_count(2)
    for step in version['payload']['steps']:
        node = page.locator(f'.execution-tree .scenario-node[data-step-id="{step["id"]}"]')
        node.locator('.mark-pass').click()
        expect(node).to_have_attribute('data-status', 'PASSED')
    page.get_by_role('button', name='Завершить', exact=True).click()
    with page.expect_response(lambda r: r.url.endswith(f'/runs/{run["id"]}/transition/') and r.request.method == 'POST') as finished:
        page.get_by_role('dialog').get_by_role('button', name='Завершить прогон', exact=True).click()
    assert finished.value.status == 200
    expect(page.get_by_role('button', name='Завершить', exact=True)).to_have_count(0)
    assert api.call('GET', f'runs/{run["id"]}/')['state'] == 'completed'
    ex = api.call('GET', f'executions/?run={run["id"]}')['results'][0]
    assert ex['version'] == version_id and ex['status'] == 'PASSED'
    page.screenshot(path=str(out/'02-executed.png'), full_page=True, animations='disabled')
    page.get_by_role('button', name='Карточка проекта', exact=True).click()
    expect(view.locator('.product-tree .node')).to_have_count(2)
    expect(view.locator('.coverage')).to_contain_text('1 ручных')
    expect(view.locator('.coverage')).to_contain_text('1 утверждённых')
    view.locator('.node').filter(has_text='snapshots').click()
    view.get_by_role('button', name='Результаты →', exact=True).click()
    expect(page).to_have_url(__import__('re').compile('view=analytics'))
    page.get_by_role('button', name='Карточка проекта', exact=True).click()
    expect(view.locator('.coverage')).to_contain_text('1 ручных')
    page.screenshot(path=str(out/'03-map-after-run.png'), full_page=True, animations='disabled')
    (out/'verification.json').write_text(json.dumps({'project':model['project'], 'components':model['components'],
        'version':version_id,'run':run['id'],'execution':ex,'coverage':api.call('GET', f'projects/{project.id}/card/')['components']},ensure_ascii=False,indent=2))


def test_project_card_conflict_roles_and_mobile(page, project, role_page):
    view = card(page, project)
    view.get_by_role('button', name='Редактировать проект', exact=True).click()
    view.get_by_label('Назначение и описание', exact=True).fill('My unsaved description')
    page.get_by_role('button', name='Тест-кейсы', exact=True).click()
    page.get_by_role('dialog').get_by_role('button', name='Остаться', exact=True).click()
    expect(view.get_by_label('Назначение и описание', exact=True)).to_have_value('My unsaved description')
    saved = project.api.call('GET', f'projects/{project.id}/card/')['project']
    project.api.call('PUT', f'projects/{project.id}/card/', {**saved, 'description':'Other editor saved first'})
    view.get_by_role('button', name='Сохранить проект', exact=True).click()
    expect(view.get_by_role('alert')).to_contain_text('Кто-то уже изменил данные')
    expect(view.get_by_label('Назначение и описание', exact=True)).to_have_value('My unsaved description')
    assert project.api.call('GET', f'projects/{project.id}/card/')['project']['description'] == 'Other editor saved first'
    viewer, _ = role_page('viewer')
    reader = card(viewer, project)
    expect(reader.get_by_role('button', name='Редактировать проект', exact=True)).to_have_count(0)
    expect(reader.get_by_role('button', name='+ Компонент', exact=True)).to_have_count(0)
    viewer.set_viewport_size({'width':390,'height':844})
    expect(reader.get_by_role('heading', name='Карта продукта')).to_be_visible()
    assert viewer.evaluate('document.documentElement.scrollWidth <= innerWidth')
    Path('/results/project-card').mkdir(exist_ok=True)
    viewer.screenshot(path='/results/project-card/04-mobile.png', full_page=True, animations='disabled')
    _, outsider = role_page('outsider')
    outsider.call('GET', f'projects/{project.id}/card/', status=404)


def test_product_tree_full_row_single_click_and_commit_details(page, project):
    api=project.api
    parent=api.call('POST','delivery-components/',{'project':project.id,'name':'store_ui'},status=201)
    api.call('POST','delivery-components/',{'project':project.id,'name':'snapshots','parent':parent['id']},status=201)
    api.call('POST','delivery-components/',{'project':project.id,'name':'store_backend'},status=201)
    src=api.call('POST','sources/',{'project':project.id,'name':'Test source','repository_url':'https://gitlab.example/group/tests','branch':'dev','directory':'Atlas'},status=201)
    snap=api.call('POST',f'sources/{src["id"]}/preview/',{'revision':src['revision'],'catalog':{'schema':1,'commit':'abcdef12'+'a'*32,'branch':'dev','tests':[], 'commit_metadata':{'id':'abcdef12'+'a'*32,'title':'Snapshot import contract','author_name':'Synthetic Author','committer_name':'Synthetic Integrator','authored_date':'2026-10-01T12:00:00Z','committed_date':'2026-10-02T12:00:00Z'}}},status=201)
    api.call('POST',f'catalog-snapshots/{snap["id"]}/apply/',{})
    view=card(page,project)
    # Click row whitespace, not text, alternating selection. One click must update.
    for name in ['snapshots','store_backend','store_ui','snapshots']:
        row=view.locator('.tree-row').filter(has=page.locator('strong',has_text=__import__('re').compile('^'+name+'$')))
        row.click(position={'x':3,'y':24})
        expect(view.locator('.component-title h2')).to_have_text(name)
        expect(row).to_have_class(__import__('re').compile('selected'))
    toggle=view.get_by_role('button',name='Развернуть или свернуть store_ui',exact=True)
    toggle.click()
    expect(view.locator('.node').filter(has_text='snapshots')).to_have_count(0)
    expect(view.locator('.component-title h2')).to_have_text('snapshots')
    toggle.click()
    view.locator('.node').filter(has_text='store_backend').focus()
    page.keyboard.press('Enter')
    expect(view.locator('.component-title h2')).to_have_text('store_backend')
    commit=view.locator('.accepted-revision')
    expect(commit).to_contain_text('abcdef12')
    expect(commit).to_contain_text('Snapshot import contract')
    expect(commit).to_contain_text('Synthetic Author')
    expect(commit).to_contain_text('Synthetic Integrator')
    expect(commit).to_contain_text('01.10.2026')
    expect(commit).to_contain_text('02.10.2026')
    expect(commit.locator('a')).to_have_attribute('href','https://gitlab.example/group/tests/-/commit/'+'abcdef12'+'a'*32)


def test_recovery_panel_explains_actions_and_discards_only_local_copy(page, project):
    card(page,project)
    user=project.api.call('GET','session/')['user']
    entry={'id':'run-form:'+project.id,'project':project.id,'kind':'run-form','title':'Synthetic unsaved run','updated':'2026-10-28T10:00:00Z','data':{'name':'Synthetic unsaved run','suite':'','release':'','assignee':'','environment':'','parameters':'[{}]'}}
    page.evaluate('(v)=>localStorage.setItem("atlas-recovery-v1:"+v.user+":"+v.entry.id,JSON.stringify(v.entry))',{'user':user['id'],'entry':entry})
    page.reload()
    panel=page.locator('.recovery-panel')
    panel.locator(':scope > summary').click()
    expect(panel).to_contain_text('Серверные кейсы и результаты останутся')
    with page.expect_download() as download:
        panel.get_by_role('button',name='Скачать копию',exact=True).click()
    assert json.loads(Path(download.value.path()).read_text())['data']['name']=='Synthetic unsaved run'
    panel.get_by_role('button',name='Удалить копию',exact=True).click()
    page.get_by_role('dialog').get_by_role('button',name='Оставить',exact=True).click()
    expect(panel).to_be_visible()
    panel.get_by_role('button',name='Открыть и продолжить',exact=True).click()
    expect(page.get_by_role('textbox',name='Название',exact=True)).to_have_value('Synthetic unsaved run')
    expect(panel.get_by_role('button',name='Удалить копию',exact=True)).to_be_disabled()
    # Switch away from active form, then delete just this browser copy.
    page.get_by_role('button',name='Карточка проекта',exact=True).click()
    panel.get_by_role('button',name='Удалить копию',exact=True).click()
    page.get_by_role('dialog').get_by_role('button',name='Удалить копию',exact=True).click()
    expect(panel).to_have_count(0)
    page.reload()
    expect(panel).to_have_count(0)
    assert project.api.call('GET',f'runs/?project={project.id}')['count']==0
