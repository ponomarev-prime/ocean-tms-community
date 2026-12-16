import re
from playwright.sync_api import expect
from conftest import BASE, draft, open_view

def approved(project,role_page,count=1):
    _,reviewer=role_page('reviewer');versions=[]
    for i in range(count):
        v=draft(project)
        v=project.api.call('PATCH',f'versions/{v["id"]}/',{'revision':v['revision'],'title':f'Passport scenario {i+1:02d}','payload':v['payload']})
        project.api.call('POST',f'versions/{v["id"]}/transition/',{'action':'submit'})
        versions.append(reviewer.call('POST',f'versions/{v["id"]}/transition/',{'action':'approve'}))
    return versions

def configure_ui(page,project,default_ref=None):
    c=project.api.call('POST','delivery-components/',{'project':project.id,'name':'Store UI'},status=201)
    page.goto(BASE+f'/#project={project.id}&view=project-card')
    page.get_by_role('button',name='Редактировать проект',exact=True).click()
    page.get_by_role('checkbox',name='Требовать версию Store UI',exact=True).check()
    if default_ref:
        page.get_by_role('textbox',name='Версия проекта Сборка / ref Store UI',exact=True).fill(default_ref)
    page.get_by_role('button',name='Сохранить проект',exact=True).click()
    expect(page.get_by_text('Карточка проекта сохранена',exact=True)).to_be_visible()
    assert project.api.call('GET',f'projects/{project.id}/run-policy/')['policy']['baseline']=={c['id']:{}}
    return c

def test_quick_case_passport_cancel_network_retry_and_snapshot(page,project,role_page):
    v=approved(project,role_page)[0];c=configure_ui(page,project)
    open_view(page,project,'library',v)
    page.get_by_role('button',name='▷ Запустить вручную',exact=True).click()
    dialog=page.get_by_role('dialog')
    expect(dialog.get_by_role('button',name='Создать и начать',exact=True)).to_be_disabled()
    assert project.api.call('GET',f'runs/?project={project.id}')['count']==0
    page.screenshot(path='/results/passport-required.png',full_page=True,animations="disabled")
    dialog.get_by_role('button',name='Отмена',exact=True).click()
    assert project.api.call('GET',f'runs/?project={project.id}')['count']==0
    page.get_by_role('button',name='▷ Запустить вручную',exact=True).click()
    dialog.get_by_role('textbox',name='Сборка / ref Store UI',exact=True).fill('RC actual 1')
    page.route('**/api/v1/runs/',lambda route:route.abort() if route.request.method=='POST' else route.continue_())
    dialog.get_by_role('button',name='Создать и начать',exact=True).click()
    expect(dialog.get_by_role('alert')).to_be_visible()
    expect(dialog.get_by_role('textbox',name='Сборка / ref Store UI',exact=True)).to_have_value('RC actual 1')
    page.unroute('**/api/v1/runs/')
    dialog.get_by_role('button',name='Создать и начать',exact=True).click()
    expect(page.locator('.scenario-node[data-step-id="open"]')).to_be_visible()
    page.get_by_role('button',name='Успешно 1',exact=True).click()
    expect(page.locator('.scenario-node[data-step-id="open"]')).to_have_attribute('data-status','PASSED')
    page.reload()
    expect(page.locator('.scenario-node[data-step-id="open"]')).to_have_attribute('data-status','PASSED')
    run=project.api.call('GET',f'runs/?project={project.id}')['results'][0]
    ex=project.api.call('GET',f'executions/?run={run["id"]}')['results'][0]
    assert run['environment']['components'][c['id']]['ref']=='RC actual 1'
    assert ex['results']['open']['environment']==run['environment']
    assert run['metadata']['passport_policy']['baseline']=={c['id']:{}}
    page.screenshot(path='/results/passport-run-saved.png',full_page=True,animations="disabled")

def test_twelve_selected_cases_require_passport_on_mobile(page,project,role_page):
    versions=approved(project,role_page,12);c=configure_ui(page,project,'RC-project')
    open_view(page,project,'library')
    for v in versions:page.get_by_role('checkbox',name='Выбрать '+v['key'],exact=True).check()
    page.get_by_role('button',name='Ручной прогон',exact=True).click()
    page.set_viewport_size({'width':390,'height':844})
    dialog=page.get_by_role('dialog')
    expect(dialog.get_by_text('Из карточки проекта',exact=True)).to_be_visible()
    expect(dialog.get_by_role('textbox',name='Сборка / ref Store UI',exact=True)).to_have_value('RC-project')
    expect(dialog.get_by_role('button',name='Создать и начать',exact=True)).to_be_enabled()
    dialog.get_by_role('textbox',name='Сборка / ref Store UI',exact=True).fill('RC12')
    assert page.evaluate('document.documentElement.scrollWidth <= innerWidth + 1')
    page.screenshot(path='/results/passport-mobile.png',full_page=True,animations="disabled")
    dialog.get_by_role('button',name='Создать и начать',exact=True).click()
    expect(page.locator('.scenario-node[data-step-id="open"]')).to_be_visible()
    run=project.api.call('GET',f'runs/?project={project.id}')['results'][0]
    executions=project.api.call('GET',f'executions/?run={run["id"]}')
    assert executions['count']==12
    assert {x['version'] for x in executions['results']}=={v['id'] for v in versions}
    assert run['environment']['components'][c['id']]['ref']=='RC12'
