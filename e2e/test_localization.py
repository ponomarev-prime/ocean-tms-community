"""Real Russian UI after rebranding; existing user data and drafts stay readable."""
from playwright.sync_api import expect
from conftest import BASE, PASSWORD, API, draft


def test_ocean_brand_login_navigation_and_accessible_labels(page,project):
    # The fixture's owner session is shared by other tests. This test owns its
    # login/logout session, just like the existing full user journey.
    page.context.clear_cookies()
    API(page.context.request).login('owner')
    page.goto(BASE+f'/#project={project.id}&view=library')
    expect(page).to_have_title('Ocean TMS')
    expect(page.locator('html')).to_have_attribute('lang','ru')
    expect(page.locator('.sidebar .brand')).to_contain_text('Ocean')
    expect(page.locator('.brand-mark').first).to_have_text('O')
    page.get_by_role('button',name='Карточка проекта',exact=True).click()
    expect(page.locator('tms-project-card')).to_be_visible()
    page.get_by_role('button',name='Мой профиль',exact=True).click()
    expect(page.get_by_role('heading',name='e2e-owner',exact=True)).to_be_visible()
    page.get_by_role('button',name='Выйти',exact=True).click()
    expect(page.get_by_role('heading',name='Вход в Ocean TMS',exact=True)).to_be_visible()
    page.get_by_label('Логин',exact=True).fill('e2e-owner')
    page.get_by_label('Пароль',exact=True).fill(PASSWORD)
    page.get_by_role('button',name='Войти в систему',exact=True).click()
    expect(page.get_by_role('button',name='Выйти',exact=True)).to_be_visible()
    page.screenshot(path='/results/ocean-russian-navigation.png',full_page=True)


def test_russian_dialog_interpolation_and_user_content_are_not_translated(page,project):
    version=draft(project,description='Atlas user data <script>🐳</script>')
    page.goto(BASE+f'/#project={project.id}&view=library&case={version["id"]}')
    expect(page.locator('.case-document h1')).to_have_text(version['title'])
    expect(page.locator('.case-document')).to_contain_text('Atlas user data <script>🐳</script>')
    expect(page.locator('.case-document script')).to_have_count(0)
    page.get_by_role('button',name='Редактировать',exact=True).click()
    page.get_by_role('textbox',name='Название кейса',exact=True).fill('Ocean user draft 🐳')
    page.reload()
    expect(page.get_by_role('textbox',name='Название кейса',exact=True)).to_have_value('Ocean user draft 🐳')
    expect(page).to_have_title('Ocean TMS')
    page.screenshot(path='/results/ocean-russian-case.png',full_page=True)
