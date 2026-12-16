import json
import re
from playwright.sync_api import expect
from conftest import open_view, draft, BASE


def test_catalog_preview_apply_pagination_and_suite(page, project):
    source=project.api.call('POST','sources/',{'project':project.id,'name':'Store Python Tests',
        'repository_url':'https://gitlab.example/g/tests','branch':'dev','directory':'Atlas'},status=201)
    payload={'schema':1,'branch':'dev','commit':'a'*40,'profile':'nightly','complete':True,'tests':[
        {'automation_id':f'test-{i:03d}','path':f'Atlas/components/ui/test_{i:03d}.py','title':f'Catalog scenario {i:03d}','description':'Source description'} for i in range(26)]}
    open_view(page,project,'automation')
    page.locator('.catalog-panel input[type=file]').set_input_files({'name':'catalog.json','mimeType':'application/json','buffer':json.dumps(payload).encode()})
    expect(page.get_by_role('button',name='Добавить автотесты и структуру')).to_be_visible()
    assert project.api.call('GET',f'automation-tests/?project={project.id}')['count']==0
    page.get_by_role('button',name='Добавить автотесты и структуру').click()
    expect(page.get_by_text('Изменения применены. Состав и SHA сохранены.')).to_be_visible()
    page.screenshot(path='/results/catalog-preview-applied.png',full_page=True)
    open_view(page,project,'library')
    expect(page.locator('.case-table tbody tr')).to_have_count(26)
    page.locator('.pagination select').select_option(label='25')
    expect(page.locator('.case-table tbody tr')).to_have_count(25)
    page.get_by_role('checkbox',name='Выбрать '+project.api.call('GET',f'versions/?project={project.id}&latest=1&ordering=title')['results'][0]['key'],exact=True).check()
    page.get_by_role('button',name='Далее',exact=True).click()
    expect(page.locator('.case-table tbody tr')).to_have_count(1)
    page.locator('.case-table input[type=checkbox]').check()
    expect(page.get_by_text('Выбрано: 2',exact=True)).to_be_visible()
    page.get_by_role('button',name='В набор',exact=True).click()
    page.get_by_role('dialog').get_by_role('textbox').fill('Smoke selected')
    page.get_by_role('dialog').get_by_role('button').last.click()
    expect(page.locator('.notice').filter(has_text='Набор создан')).to_be_visible()
    suites=project.api.call('GET',f'suites/?project={project.id}')['results']
    assert len(next(s for s in suites if s['name']=='Smoke selected')['selection']['case_ids'])==2
    page.set_viewport_size({'width':390,'height':1000})
    expect(page.get_by_role('button',name='В набор',exact=True)).to_be_visible()
    assert page.evaluate('document.documentElement.scrollWidth <= window.innerWidth + 1')
    page.screenshot(path='/results/catalog-library-mobile.png',full_page=True)


def test_campaign_missing_version_then_mixed_versions(page,project,role_page):
    version=draft(project)
    project.api.call('POST',f'versions/{version["id"]}/transition/',{'action':'submit'})
    reviewer,api=role_page('reviewer')
    api.call('POST',f'versions/{version["id"]}/transition/',{'action':'approve'})
    component=project.api.call('POST','delivery-components/',{'project':project.id,'name':'Store UI'},status=201)
    campaign=project.api.call('POST','campaigns/',{'project':project.id,'name':'R01 browser campaign',
        'baseline':{component['id']:{'ref':'RC08'}},'required_fields':['ref']},status=201)
    page.goto(BASE+f'/#project={project.id}&view=campaigns')
    page.get_by_label('Кампания прогона',exact=True).select_option(campaign['id'])
    page.get_by_role('button',name='Начать прогон кампании').click()
    expect(page.locator('.error')).to_contain_text('Укажите фактическое поле')
    page.get_by_role('textbox',name='Фактическая сборка Store UI',exact=True).fill('RC08')
    page.get_by_role('button',name='Начать прогон кампании').click()
    page.get_by_role('button',name='Успешно 1',exact=True).click()
    expect(page.locator('.scenario-node[data-step-id="open"]')).to_have_attribute('data-status','PASSED')
    page.get_by_role('button',name='Изменить версии среды').click()
    page.get_by_role('textbox',name='Новая сборка Store UI').fill('RC09')
    page.get_by_role('textbox',name='Причина смены сборки').fill('Targeted fix deployed')
    page.get_by_label('Продолжение после смены сборки').select_option('continue')
    page.get_by_role('button',name='Сохранить смену сборки').click()
    page.locator('.scenario-node[data-step-id="check"] .mark-pass').click()
    expect(page.get_by_text('Проверено на разных сборках.',exact=False)).to_be_visible()
    page.reload()
    expect(page.get_by_text('Проверено на разных сборках.',exact=False)).to_be_visible()
    page.screenshot(path='/results/campaign-mixed-versions.png',full_page=True)
    page.get_by_role('button',name='Подготовить QA-комментарий').click()
    expect(page.get_by_role('dialog').get_by_role('textbox')).to_have_value(re.compile('RC08',re.S))
    expect(page.get_by_role('dialog').get_by_role('textbox')).to_have_value(re.compile('RC09',re.S))
    page.get_by_role('dialog').get_by_role('button',name='Готово',exact=True).click()
    page.get_by_role('button',name='Изменить версии среды').click()
    page.get_by_role('textbox',name='Новая сборка Store UI').fill('RC10')
    page.get_by_role('textbox',name='Причина смены сборки').fill('Recheck all steps on one build')
    page.get_by_label('Продолжение после смены сборки').select_option('retry')
    page.get_by_role('button',name='Сохранить смену сборки').click()
    expect(page.locator('.scenario-node[data-step-id="open"]')).to_have_attribute('data-status','NOT_RUN')
    expect(page.locator('.case-list button.selected')).to_contain_text('#2')
