"""Project repository settings through Angular and persisted Django API."""
import pytest
from playwright.sync_api import expect
from conftest import open_view

@pytest.mark.parametrize('width', [1440, 390])
def test_source_save_reload_export_and_project_scope(page, project, width):
    page.set_viewport_size({'width':width,'height':1000})
    open_view(page,project,'automation')
    page.get_by_role('textbox',name='URL репозитория автотестов').fill('https://gitlab.example/group/pytest-tests')
    page.get_by_role('textbox',name='Ветка автотестов').fill('feature/atlas-components')
    page.get_by_role('button',name='Сохранить источник',exact=True).click()
    expect(page.locator('.notice').filter(has_text='Источник автотестов сохранён')).to_be_visible()
    page.reload()
    expect(page.get_by_role('textbox',name='Ветка автотестов')).to_have_value('feature/atlas-components')
    expect(page.get_by_text('Доступ ещё не проверен',exact=True)).to_be_visible()
    expect(page.get_by_role('link',name='Открыть сохранённую ветку и каталог')).to_have_attribute('href','https://gitlab.example/group/pytest-tests/-/tree/feature%2Fatlas-components/Atlas')
    export=project.api.call('GET',f'bindings/export/?project={project.id}')
    assert export['source']['branch']=='feature/atlas-components'
    assert export['bindings']==[]
    assert page.evaluate('document.documentElement.scrollWidth <= window.innerWidth + 1')
    page.screenshot(path=f'/results/automation-{width}.png',full_page=True)

def test_viewer_and_conflicting_edit_preserve_source(page, project, role_page):
    path=f'projects/{project.id}/automation-source/'
    data={'repository_url':'https://gitlab.example/g/tests','branch':'dev','directory':'Atlas','revision':0}
    project.api.call('PUT',path,data)
    open_view(page,project,'automation')
    page.get_by_role('textbox',name='Ветка автотестов').fill('feature/local-edit')
    project.api.call('PUT',path,{**data,'branch':'main','revision':1})
    page.get_by_role('button',name='Сохранить источник',exact=True).click()
    expect(page.locator('.error')).to_contain_text('Конфликт сохранения')
    expect(page.get_by_role('textbox',name='Ветка автотестов')).to_have_value('feature/local-edit')
    viewer,api=role_page('viewer')
    open_view(viewer,project,'automation')
    expect(viewer.get_by_role('textbox',name='Ветка автотестов')).to_have_value('main')
    expect(viewer.get_by_role('textbox',name='Ветка автотестов')).to_be_disabled()
    expect(viewer.get_by_role('button',name='Сохранить источник',exact=True)).to_have_count(0)
    api.call('PUT',path,{**data,'revision':2},status=403)

def test_network_failure_keeps_unsaved_values(page, project):
    open_view(page,project,'automation')
    page.get_by_role('textbox',name='URL репозитория автотестов').fill('https://gitlab.example/g/tests')
    page.get_by_role('textbox',name='Ветка автотестов').fill('dev')
    page.route('**/automation-source/',lambda route: route.abort() if route.request.method=='PUT' else route.continue_())
    page.get_by_role('button',name='Сохранить источник',exact=True).click()
    expect(page.locator('.error')).to_be_visible()
    expect(page.get_by_role('textbox',name='Ветка автотестов')).to_have_value('dev')
    page.unroute('**/automation-source/')
    page.get_by_role('button',name='Сохранить источник',exact=True).click()
    expect(page.locator('.notice').filter(has_text='Источник автотестов сохранён')).to_be_visible()
