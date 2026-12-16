import re
import pytest
from playwright.sync_api import expect
from conftest import open_view
from test_run_passport import approved, configure_ui

@pytest.mark.parametrize('passport,reload',[(True,False),(True,True),(False,True)])
def test_response_lost_after_commit_returns_original_run(page,project,role_page,passport,reload):
    version=approved(project,role_page)[0]
    if passport:configure_ui(page,project)
    open_view(page,project,'library',version)
    observed=[]
    def lose_response(route):
        if route.request.method!='POST':return route.continue_()
        response=route.fetch()
        assert response.status==201,response.text()
        observed.append(response.json()['id'])
        route.abort('failed')
    page.route('**/api/v1/runs/',lose_response)
    page.get_by_role('button',name='▷ Запустить вручную',exact=True).click()
    if passport:
        dialog=page.get_by_role('dialog')
        dialog.get_by_role('textbox',name='Сборка / ref Store UI',exact=True).fill('RC committed')
        dialog.get_by_role('button',name='Создать и начать',exact=True).click()
        expect(dialog.get_by_role('alert')).to_be_visible()
    else:expect(page.get_by_text('Закрыть',exact=True).first).to_be_visible()
    assert len(observed)==1
    runs=project.api.call('GET',f'runs/?project={project.id}')
    assert runs['count']==1 and runs['results'][0]['id']==observed[0]
    page.unroute('**/api/v1/runs/')
    if reload:
        page.reload()
        page.get_by_role('button',name='▷ Запустить вручную',exact=True).click()
    else:
        dialog.get_by_role('button',name='Создать и начать',exact=True).click()
    expect(page.locator('.scenario-node[data-step-id="open"]')).to_be_visible()
    expect(page).to_have_url(re.compile('run='+re.escape(observed[0])))
    assert project.api.call('GET',f'runs/?project={project.id}')['count']==1
    assert project.api.call('GET',f'executions/?run={observed[0]}')['count']==1
    assert page.evaluate("Object.keys(sessionStorage).filter(k=>k.startsWith('atlas-run-start:')).length")==0
    page.screenshot(path=f'/results/run-start-replay-{passport}-{reload}.png',full_page=True,animations='disabled')
