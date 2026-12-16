"""Offline flow and a simulated two-role review. No external API or account."""
import re

from playwright.sync_api import expect

from conftest import BASE


def workshop(page, project):
    page.goto(BASE + f'/#project={project.id}&view=dashboard')
    page.get_by_role('button', name='ИИ-мастерская').click()
    return page.locator('tms-assistant')


def test_offline_example(page, project):
    panel = workshop(page, project)
    expect(panel).to_contain_text('Модели не подключены')
    expect(panel.get_by_role('link')).to_have_attribute('href', re.compile('tastejs/todomvc/blob/'))
    panel.get_by_role('button', name='Загрузить пример').click()
    expect(panel.locator('textarea').nth(1)).to_have_value(re.compile('Completed'))
    expect(panel.get_by_role('button', name='Проверить запрос автору')).to_be_disabled()
    expect(panel.get_by_role('button', name='Проверить запрос рецензенту')).to_be_disabled()
    page.screenshot(path='/results/workshop.png')
    page.set_viewport_size({'width': 390, 'height': 850})
    assert panel.evaluate('(el) => el.scrollWidth <= el.clientWidth + 1')


def test_edit_and_approve_twice(page, project):
    confirmed = []
    roles = {
        'author': dict(model='sample/writer', effort='low', destination='example.invalid'),
        'reviewer': dict(model='sample/review', effort='high', destination='example.invalid'),
    }

    def intercept(route):
        if route.request.method == 'GET':
            return route.fulfill(json=roles)
        data = route.request.post_data_json
        role = data['role']
        if 'ticket' not in data:
            return route.fulfill(json=dict(roles[role], payload=data['text'], ticket=role))
        confirmed.append((data['ticket'], data['text']))
        route.fulfill(json={'answer': 'Черновик' if role == 'author' else '<b>Добавьте повтор</b>'})

    page.route(f'**/projects/{project.id}/assistant/', intercept)
    panel = workshop(page, project)
    panel.locator('textarea').first.fill('Один заказ')
    create = panel.get_by_role('button', name='Проверить запрос автору')
    create.click()
    dialog = panel.get_by_role('dialog')
    expect(dialog).to_contain_text('Один заказ')
    page.keyboard.press('Escape')
    expect(dialog).not_to_be_visible()
    assert not confirmed
    create.click()
    send = dialog.get_by_role('button', name='Подтвердить отправку')
    send.click()
    draft = panel.locator('textarea').nth(1)
    expect(draft).to_have_value('Черновик')
    draft.fill('Сверить номер заказа')
    panel.get_by_role('button', name='Проверить запрос рецензенту').click()
    expect(dialog).to_contain_text('sample/review')
    expect(dialog.locator('pre')).to_have_text('Сверить номер заказа')
    assert confirmed == [('author', 'Один заказ')]
    send.click()
    expect(panel.locator('.review')).to_have_text('<b>Добавьте повтор</b>')
    expect(panel.locator('.review b')).to_have_count(0)
    assert confirmed[-1] == ('reviewer', 'Сверить номер заказа')
    draft.fill('Новый кейс')
    expect(panel.locator('.review')).to_have_count(0)


def test_chat_opt_in_context(page, project):
    target = dict(model='sample/chat', effort='default', destination='example.invalid')
    sent = []

    def intercept(route):
        if route.request.method == 'GET':
            return route.fulfill(json={'chat': target})
        data = route.request.post_data_json
        if 'ticket' not in data:
            return route.fulfill(json=dict(target, payload=data['text'], ticket='chat'))
        sent.append(data['text'])
        route.fulfill(json={'answer': 'Проверьте пустой список и последнюю страницу.'})

    page.route(f'**/projects/{project.id}/assistant/', intercept)
    panel = workshop(page, project)
    panel.get_by_role('button', name='Чат с агентом').click()
    question = panel.locator('.chat textarea')
    question.fill('Как проверить пагинацию?')
    ask = panel.get_by_role('button', name='Проверить запрос агенту')
    ask.click()
    dialog = panel.get_by_role('dialog')
    dialog.get_by_role('button', name='Подтвердить отправку').click()
    expect(panel.get_by_role('log')).to_contain_text('последнюю страницу')
    question.fill('Приведи пример')
    page.screenshot(path='/results/chat.png')
    ask.click()
    expect(dialog.locator('pre')).to_have_text('Приведи пример')
    dialog.get_by_role('button', name='Отмена').click()
    panel.get_by_role('checkbox').check()
    ask.click()
    expect(dialog.locator('pre')).to_contain_text('Как проверить пагинацию?')
    expect(dialog.locator('pre')).to_contain_text('последнюю страницу')
    expect(dialog.locator('pre')).to_contain_text('Приведи пример')
    dialog.get_by_role('button', name='Отмена').click()
    assert sent == ['Как проверить пагинацию?']
    panel.get_by_role('button', name='Очистить чат').click()
    expect(panel.get_by_role('log')).to_be_empty()
    expect(question).to_have_value('')


def test_outline_requirements_without_solution(page, project):
    panel = workshop(page, project)
    panel.get_by_role('combobox').select_option('outline')
    expect(panel.get_by_role('link')).to_have_attribute('href', 'https://github.com/outline/outline/issues/9300')
    panel.get_by_role('button', name='Загрузить пример').click()
    expect(panel.locator('textarea').first).to_have_value(re.compile('команды или коллекции'))
    expect(panel.locator('textarea').nth(1)).to_have_value(re.compile('Уточнить допустимое время'))
    expect(panel.get_by_role('combobox')).to_be_disabled()
