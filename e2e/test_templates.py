"""Template acceptance through the real Angular UI and Django HTTP API."""
from urllib.parse import parse_qs, urlsplit

import pytest
from playwright.sync_api import expect

from conftest import configure, draft, open_view


def current_version(page, project):
    version_id = parse_qs(urlsplit(page.url).fragment)['case'][0]
    return project.api.call('GET', f'versions/{version_id}/')


def save_case(page):
    page.get_by_role('button', name='Сохранить', exact=True).first.click()
    expect(page.get_by_role('button', name='Редактировать', exact=True)).to_be_visible()


@pytest.mark.parametrize('width', [1440, 390])
def test_owner_configures_template_and_reload_preserves_settings(page, project, width):
    page.set_viewport_size({'width': width, 'height': 1000})
    open_view(page, project)
    page.locator('[data-module="origin"] .module-name').click()
    page.get_by_role('checkbox', name='Обязателен перед ревью', exact=True).check()
    page.get_by_role('button', name='Выше: История появления', exact=True).click()
    page.get_by_role('checkbox', name='Включить: Примечания', exact=True).uncheck()
    page.get_by_role('button', name='Сохранить шаблон', exact=True).click()
    expect(page.locator('.notice').filter(has_text='Шаблон проекта сохранён')).to_be_visible()
    page.reload()
    expect(page.locator('.module-row').first).to_have_attribute('data-module', 'origin')
    expect(page.get_by_role('checkbox', name='Включить: Примечания', exact=True)).not_to_be_checked()
    page.locator('[data-module="origin"] .module-name').click()
    expect(page.get_by_role('checkbox', name='Обязателен перед ревью', exact=True)).to_be_checked()
    template = project.api.call('GET', project.template)['template']
    assert template['revision'] == 1
    assert template['modules'][0]['id'] == 'origin'
    assert page.evaluate('document.documentElement.scrollWidth <= window.innerWidth + 1')
    page.screenshot(path=f'/results/template-{width}.png', full_page=True)


def test_viewer_is_read_only_and_unrelated_user_cannot_read(page, project, role_page):
    viewer, api = role_page('viewer')
    open_view(viewer, project)
    expect(viewer.get_by_text('Вы можете просматривать шаблон.', exact=False)).to_be_visible()
    expect(viewer.get_by_role('button', name='Сохранить шаблон')).to_have_count(0)
    expect(viewer.get_by_role('checkbox', name='Включить: История появления', exact=True)).to_be_disabled()
    current = api.call('GET', project.template)['template']
    api.call('PUT', project.template, {'revision': current['revision'], 'modules': []}, status=403)
    _, outsider = role_page('outsider')
    outsider.call('GET', project.template, status=404)


def test_rich_case_required_origin_independent_review_and_run_snapshot(page, project, role_page):
    configure(project, origin={'required': True}, description={'required': True})
    open_view(page, project, 'library')
    page.get_by_role('button', name='+ Новый кейс', exact=True).click()
    page.get_by_role('textbox', name='Название кейса', exact=True).fill('Переход к связанному устройству')
    page.get_by_role('textbox', name='Описание', exact=True).fill('Оператор открывает связанный коммутатор без потери контекста.')
    action = page.get_by_placeholder('Что нужно сделать?').first
    action.fill('Открыть карточку коммутатора')
    action.press('Control+Enter')
    page.get_by_placeholder('Что должно произойти?').first.fill('Показаны соседние устройства')
    page.get_by_role('button', name='+ Добавить шаг', exact=True).click()
    page.get_by_placeholder('Что нужно сделать?').nth(1).fill('Перейти к соседнему устройству')
    page.get_by_placeholder('Что нужно сделать?').nth(1).press('Control+Enter')
    page.get_by_placeholder('Что должно произойти?').nth(1).fill('Открыта карточка выбранного соседа')
    save_case(page)
    page.get_by_role('button', name='Отправить на ревью', exact=True).click()
    expect(page.locator('.error')).to_contain_text('История появления')
    version = current_version(page, project)
    assert version['state'] == 'draft'
    page.get_by_role('button', name='Редактировать', exact=True).click()
    page.get_by_role('textbox', name='История появления', exact=True).fill('Регрессия BUG-42: переход открывал исходное устройство.')
    page.get_by_role('textbox', name='Предусловия', exact=True).fill('Два коммутатора соединены и доступны оператору.')
    save_case(page)
    version = current_version(page, project)
    assert len(version['payload']['steps']) == 4
    assert len({s['id'] for s in version['payload']['steps']}) == 4
    page.get_by_role('button', name='Отправить на ревью', exact=True).click()
    expect(page.get_by_role('button', name='Утвердить', exact=True)).to_be_disabled()
    reviewer, _ = role_page('reviewer')
    open_view(reviewer, project, 'library', version)
    reviewer.get_by_role('button', name='Утвердить', exact=True).click()
    expect(reviewer.get_by_text('Кейс готов к выполнению', exact=True)).to_be_visible()
    approved = project.api.call('GET', f'versions/{version["id"]}/')
    run = project.api.call('POST', 'runs/', {'project': project.id, 'name': 'Synthetic approved template run', 'selection': {'case_ids': [approved['case']]}}, status=201)
    before = project.api.call('GET', f'executions/?run={run["id"]}')['results'][0]
    configure(project, origin={'required': False, 'enabled': False})
    after = project.api.call('GET', f'executions/?run={run["id"]}')['results'][0]
    assert after['snapshot'] == before['snapshot']
    assert project.api.call('GET', f'versions/{version["id"]}/')['template_snapshot'] == approved['template_snapshot']


def test_template_conflict_preserves_unsaved_choices(page, project, role_page):
    open_view(page, project)
    other, _ = role_page('owner')
    open_view(other, project)
    page.get_by_role('checkbox', name='Включить: Примечания', exact=True).uncheck()
    page.get_by_role('button', name='Сохранить шаблон', exact=True).click()
    expect(page.locator('.notice').filter(has_text='Шаблон проекта сохранён')).to_be_visible()
    other.get_by_role('checkbox', name='Включить: История появления', exact=True).uncheck()
    with other.expect_response(lambda r: '/case-template/' in r.url and r.request.method == 'PUT') as response:
        other.get_by_role('button', name='Сохранить шаблон', exact=True).click()
    assert response.value.status == 409
    expect(other.locator('.error')).to_be_visible()
    expect(other.get_by_role('checkbox', name='Включить: История появления', exact=True)).not_to_be_checked()
    template = project.api.call('GET', project.template)['template']
    assert next(m for m in template['modules'] if m['id'] == 'origin')['enabled']
    other.get_by_role('button', name='Обновить', exact=True).click()
    other.get_by_role('button', name='Загрузить', exact=True).click()
    expect(other.get_by_role('checkbox', name='Включить: История появления', exact=True)).to_be_checked()
    expect(other.get_by_role('checkbox', name='Включить: Примечания', exact=True)).not_to_be_checked()


def test_explicit_adoption_keeps_hidden_content_and_step_ids(page, project):
    version = draft(project, origin='Historical incident context', description='Device navigation')
    configure(project, origin={'enabled': False})
    open_view(page, project, 'library', version)
    expect(page.locator('.case-module[data-module="origin"]')).to_contain_text('Historical incident context')
    page.get_by_role('button', name='Редактировать', exact=True).click()
    page.get_by_role('button', name='Применить актуальный шаблон проекта', exact=True).click()
    expect(page.get_by_role('textbox', name='История появления', exact=True)).to_have_count(0)
    page.locator('.hidden-module-data summary').click()
    expect(page.locator('.hidden-module-data')).to_contain_text('Historical incident context')
    save_case(page)
    saved = current_version(page, project)
    assert saved['template_snapshot']['revision'] == 1
    assert saved['payload']['origin'] == 'Historical incident context'
    assert saved['payload']['steps'] == version['payload']['steps']


def test_failed_save_recovers_rich_local_draft_after_reload(page, project):
    version = draft(project, description='Original description')
    open_view(page, project, 'library', version)
    page.get_by_role('button', name='Редактировать', exact=True).click()
    page.get_by_role('textbox', name='Описание', exact=True).fill('Unsaved rich context survives a network failure')
    page.get_by_role('textbox', name='История появления', exact=True).fill('Discovered during incident BUG-88')
    page.route('**/api/v1/versions/' + version['id'] + '/', lambda route: route.abort() if route.request.method == 'PATCH' else route.continue_())
    page.get_by_role('button', name='Сохранить', exact=True).first.click()
    expect(page.locator('.error')).to_be_visible()
    page.unroute('**/api/v1/versions/' + version['id'] + '/')
    assert project.api.call('GET', f'versions/{version["id"]}/')['payload']['description'] == 'Original description'
    page.reload()
    expect(page.get_by_role('textbox', name='Описание', exact=True)).to_have_value('Unsaved rich context survives a network failure')
    expect(page.get_by_role('textbox', name='История появления', exact=True)).to_have_value('Discovered during incident BUG-88')
    save_case(page)
    assert current_version(page, project)['payload']['description'] == 'Unsaved rich context survives a network failure'


def test_failed_comment_recovers_and_does_not_edit_case(page, project):
    version = draft(project)
    open_view(page, project, 'library', version)
    comment = 'Проверить связь второго коммутатора и приложить диагностику.'
    page.get_by_role('textbox', name='Комментарий', exact=True).fill(comment)
    page.route('**/comments/', lambda route: route.abort() if route.request.method == 'POST' else route.continue_())
    page.get_by_role('button', name='Отправить комментарий', exact=True).click()
    expect(page.locator('.error')).to_be_visible()
    page.unroute('**/comments/')
    page.reload()
    expect(page.get_by_role('textbox', name='Комментарий', exact=True)).to_have_value(comment)
    page.get_by_role('button', name='Отправить комментарий', exact=True).click()
    expect(page.locator('.case-comment')).to_contain_text(comment)
    expect(page.locator('.case-comment')).to_contain_text('e2e-owner')
    expect(page.get_by_role('textbox', name='Комментарий', exact=True)).to_be_empty()
    page.reload()
    expect(page.locator('.case-comment')).to_have_count(1)
    expect(page.locator('.case-comment')).to_contain_text(comment)
    saved = current_version(page, project)
    assert saved['revision'] == version['revision']
    assert saved['payload'] == version['payload']
