"""Full author/reviewer/tester journey. Only project/users use API setup.

The twelve scenarios exercise Atlas itself in a second browser tab before their
results are marked. They are isolated synthetic fixtures, never product verdicts.
Negative verdict, pause/retry and offline recovery regressions remain in their
focused test files; this journey verifies the complete successful workflow.
"""
import copy
import re
from urllib.parse import parse_qs, urlsplit

from playwright.sync_api import expect

from conftest import BASE, PASSWORD, open_view


SCENARIOS = [
    ('Поиск по полному названию', 'Открыть библиотеку без поискового ограничения',
     'В списке доступны все двенадцать учебных кейсов',
     'Найти кейс по его полному уникальному названию', 'Показана только искомая карточка'),
    ('Пустой результат поиска', 'Ввести заведомо отсутствующее название',
     'Показано пустое состояние без карточек',
     'Очистить поиск и повторить поиск', 'Восстановлены все двенадцать карточек'),
    ('Видимость ручных кейсов', 'Выключить показ автотестов',
     'Все двенадцать ручных сценариев остаются видимыми',
     'Включить показ автотестов', 'Ручные карточки остаются в библиотеке без дублей'),
    ('Фильтр общего компонента', 'Выбрать компонент ui_journeys',
     'Показаны двенадцать принадлежащих компоненту кейсов',
     'Перейти во все тест-кейсы', 'Показан полный состав библиотеки проекта'),
    ('Пустой компонент', 'Выбрать компонент empty_area',
     'Показано пустое состояние, выбранная папка сохранена',
     'Вернуться к компоненту ui_journeys', 'Снова показаны двенадцать кейсов'),
    ('Размер страницы после обновления', 'Установить размер страницы 25',
     'Выбрано значение 25 и доступны все двенадцать карточек',
     'Перезагрузить страницу библиотеки', 'Размер страницы 25 восстановлен'),
    ('Контекст карточки', 'Открыть первый учебный кейс',
     'В карточке видны описание и предусловия',
     'Вернуться к списку кнопкой К списку', 'Карточка закрыта, библиотека содержит двенадцать кейсов'),
    ('Подшаги и ожидания', 'Открыть первый учебный кейс и свернуть сценарий',
     'Дочерние элементы скрыты, корневые действия остаются',
     'Развернуть сценарий', 'Восстановлены все действия, подшаг и отдельные ожидания'),
    ('История независимого ревью', 'Открыть историю первого учебного кейса',
     'В истории видны отправка на ревью и утверждение',
     'Вернуться на вкладку сценария', 'Утверждённый сценарий доступен для чтения'),
    ('Готовность набора', 'Открыть созданный учебный набор',
     'Состав содержит двенадцать утверждённых кейсов и готовность 12 из 12',
     'Открыть карточку из состава набора', 'Открыта соответствующая утверждённая версия'),
    ('Поиск внутри прогона', 'Открыть список тестов прогона и найти первый кейс',
     'В списке осталась одна нужная попытка',
     'Очистить поиск внутри прогона', 'Список снова содержит двенадцать попыток'),
    ('Сохранность текущих результатов', 'Открыть текущий прогон в дополнительной вкладке',
     'Прогон доступен по сохранённому адресу',
     'Обновить страницу и открыть список тестов',
     'Сохранены одиннадцать успешных попыток, последняя ещё не выполнена'),
]


def _library(page, project):
    open_view(page, project, 'library')
    page.get_by_role('button', name='По компонентам', exact=False).click()
    page.get_by_role('button', name=re.compile(r'^Все тест-кейсы')).click()
    page.get_by_role('textbox', name='Поиск кейсов').fill('')
    page.get_by_label('Состояние кейса', exact=True).select_option('')
    page.get_by_role('textbox', name='Фильтр по тегу', exact=True).fill('')
    page.get_by_role('button', name='Найти', exact=True).click()
    expect(page.locator('.case-table')).to_be_visible()


def _response(page, suffix, action):
    with page.expect_response(lambda r: r.request.method == 'POST' and r.url.endswith(suffix)) as pending:
        action()
    result = pending.value
    assert result.ok, (result.status, result.text())
    return result.json()


def _save(page):
    page.get_by_role('button', name='Сохранить', exact=True).first.click()
    expect(page.get_by_role('button', name='Редактировать', exact=True)).to_be_visible()


def _current(page, project):
    identifier = parse_qs(urlsplit(page.url).fragment)['case'][0]
    return project.api.call('GET', f'versions/{identifier}/')


def _create_components(page, project):
    page.goto(BASE + f'/#project={project.id}&view=components')
    for name in ('ui_journeys', 'empty_area'):
        page.get_by_role('textbox', name='Название', exact=True).fill(name)
        _response(page, '/components/', lambda: page.get_by_role('button', name='Создать компонент', exact=True).click())
        expect(page.locator('.component-row > strong').filter(has_text=re.compile(r'^' + re.escape(name) + r'$'))).to_be_visible()


def _create_case(page, project, index):
    title, action_one, expected_one, action_two, expected_two = SCENARIOS[index]
    _library(page, project)
    page.locator('.tree-name').filter(has_text='ui_journeys').click()
    page.get_by_role('button', name='+ Новый кейс', exact=True).click()
    full_title = f'UI journey {index + 1:02d} · {title}'
    page.get_by_role('textbox', name='Название кейса', exact=True).fill(full_title)
    page.locator('.edit-properties > label').filter(has_text=re.compile(r'^Тип')).locator('select').select_option('ui')
    page.get_by_role('textbox', name='Описание', exact=True).fill(f'Учебная проверка Atlas: {title}. Не является проверкой продукта Store.')
    page.get_by_role('textbox', name='Цель проверки', exact=True).fill(f'Проверить пользовательский результат: {expected_two}.')
    page.get_by_role('textbox', name='История появления', exact=True).fill('Синтетический набор сквозной приёмки author -> reviewer -> tester.')
    page.get_by_role('textbox', name='Предусловия', exact=True).fill('Изолированный проект с двенадцатью учебными кейсами. Проверки выполнять во второй вкладке Atlas.')
    page.get_by_role('button', name='+ Добавить источник', exact=True).click()
    source = page.locator('.source-card').last
    source.get_by_role('textbox', name='Система', exact=True).fill('Synthetic acceptance')
    source.get_by_role('textbox', name='ID карточки', exact=True).fill(f'UI-JOURNEY-{index + 1:02d}')
    source.get_by_role('textbox', name='Название источника', exact=True).fill(title)
    source.get_by_role('textbox', name='URL', exact=True).fill(f'https://example.invalid/atlas-ui-journey/{index + 1:02d}')
    action = page.get_by_placeholder('Что нужно сделать?').first
    action.fill(action_one)
    action.press('Control+Enter')
    expect(page.get_by_placeholder('Что должно произойти?')).to_have_count(1)
    page.get_by_placeholder('Что должно произойти?').first.fill(expected_one)
    if index == 0:
        root = page.locator('.scenario-editing .scenario-node[data-kind="action"]').first
        root.get_by_role('button', name='Добавить подшаг', exact=True).click()
        expect(page.get_by_placeholder('Что нужно сделать?')).to_have_count(2)
        child = page.get_by_placeholder('Что нужно сделать?').nth(1)
        child.fill('Проверить, что открыт именно текущий учебный проект')
        child.press('Control+Enter')
        expect(page.get_by_placeholder('Что должно произойти?')).to_have_count(2)
        # Child insertion follows the root's existing expectation.
        page.get_by_placeholder('Что должно произойти?').last.fill('Заголовок библиотеки соответствует текущему проекту')
    page.get_by_role('button', name='+ Добавить шаг', exact=True).click()
    expect(page.get_by_placeholder('Что нужно сделать?')).to_have_count(3 if index == 0 else 2)
    last_action = page.get_by_placeholder('Что нужно сделать?').last
    last_action.fill(action_two)
    last_action.press('Control+Enter')
    expect(page.get_by_placeholder('Что должно произойти?')).to_have_count(3 if index == 0 else 2)
    page.get_by_placeholder('Что должно произойти?').last.fill(expected_two)
    _save(page)
    version = _current(page, project)
    assert version['title'] == full_title
    assert len(version['payload']['steps']) == (6 if index == 0 else 4)
    assert version['payload']['type'] == 'ui'
    assert len(version['components']) == 1
    assert version['payload']['links'][0]['external_id'] == f'UI-JOURNEY-{index + 1:02d}'
    assert version['payload']['links'][0]['url'] == f'https://example.invalid/atlas-ui-journey/{index + 1:02d}'
    return version


def _submit(page):
    page.get_by_role('button', name='Отправить на ревью', exact=True).click()
    expect(page.get_by_role('button', name='Утвердить', exact=True)).to_be_disabled()


def _approve(reviewer, project, version):
    open_view(reviewer, project, 'library', version)
    reviewer.get_by_role('button', name='Утвердить', exact=True).click()
    expect(reviewer.get_by_text('Кейс готов к выполнению', exact=True)).to_be_visible()
    approved = project.api.call('GET', f'versions/{version["id"]}/')
    assert approved['state'] == 'approved'
    assert approved['author'] != approved['reviewer']
    return approved


def _open_picker(page):
    page.get_by_role('button', name='Открыть тесты прогона', exact=True).click()
    dialog = page.get_by_role('dialog', name='Тесты прогона', exact=True)
    expect(dialog).to_be_visible()
    return dialog


def _exercise(page, project, index, versions, run_url, suite_name):
    """Actually observe each distinct UI scenario before marking its manual steps."""
    first = versions[0]
    if index < 6:
        _library(page, project)
        rows = page.locator('.case-table tbody tr')
        expect(rows).to_have_count(12)
        if index == 0:
            # The nested step is a real project-context observation.
            project_record = project.api.call('GET', f'projects/{project.id}/')
            expect(page.locator('.library-page > .page-heading')).to_contain_text(project_record['name'])
            page.get_by_role('textbox', name='Поиск кейсов').fill(first['title'])
            page.get_by_role('button', name='Найти', exact=True).click()
            expect(rows).to_have_count(1)
            expect(rows).to_contain_text(first['key'])
        elif index == 1:
            search = page.get_by_role('textbox', name='Поиск кейсов')
            search.fill('ABSENT-SYNTHETIC-' + project.id)
            page.get_by_role('button', name='Найти', exact=True).click()
            expect(rows).to_have_count(0)
            expect(page.get_by_role('heading', name='Здесь пока нет кейсов')).to_be_visible()
            search.fill('')
            page.get_by_role('button', name='Найти', exact=True).click()
            expect(rows).to_have_count(12)
        elif index == 2:
            switch = page.get_by_role('switch', name='Показывать автотесты')
            if switch.get_attribute('aria-checked') == 'true':
                switch.click()
            expect(switch).to_have_attribute('aria-checked', 'false')
            expect(rows).to_have_count(12)
            switch.click()
            expect(switch).to_have_attribute('aria-checked', 'true')
            expect(rows).to_have_count(12)
        elif index in (3, 4):
            name = 'ui_journeys' if index == 3 else 'empty_area'
            page.locator('.tree-name').filter(has_text=name).click()
            expect(page.locator('.tree-row.selected')).to_contain_text(name)
            expect(rows).to_have_count(12 if index == 3 else 0)
            if index == 3:
                page.get_by_role('button', name=re.compile(r'^Все тест-кейсы')).click()
            else:
                expect(page.locator('.tree-name').filter(has_text='empty_area')).to_be_visible()
                page.locator('.tree-name').filter(has_text='ui_journeys').click()
            expect(rows).to_have_count(12)
        else:
            page.locator('.pagination select').select_option(label='25')
            expect(page).to_have_url(re.compile(r'[&#]size=25(?:&|$)'))
            expect(rows).to_have_count(12)
            page.reload()
            expect(page.locator('.pagination select option:checked')).to_have_text('25')
            expect(rows).to_have_count(12)
    elif index in (6, 7, 8):
        open_view(page, project, 'library', first)
        if index == 6:
            expect(page.locator('.case-module[data-module="description"]')).to_contain_text('Учебная проверка Atlas')
            expect(page.locator('.case-module[data-module="preconditions"]')).to_contain_text('Изолированный проект')
            page.get_by_role('button', name='К списку', exact=False).click()
            expect(page.locator('.case-table tbody tr')).to_have_count(12)
        elif index == 7:
            expect(page.locator('.scenario-tree .scenario-node')).to_have_count(6)
            page.locator('.case-document').get_by_role('button', name='Свернуть всё', exact=True).click()
            expect(page.locator('.scenario-tree .scenario-node')).to_have_count(2)
            page.locator('.case-document').get_by_role('button', name='Развернуть всё', exact=True).click()
            expect(page.locator('.scenario-tree .scenario-node')).to_have_count(6)
            expect(page.locator('.scenario-node[data-kind="expected"]')).to_have_count(3)
        else:
            page.get_by_role('tab', name='История', exact=True).click()
            expect(page.locator('.history-entry').filter(has_text='version.submit')).not_to_have_count(0)
            expect(page.locator('.history-entry').filter(has_text='version.approve')).to_have_count(1)
            page.get_by_role('tab', name='Сценарий', exact=True).click()
            expect(page.locator('.scenario-tree .scenario-node')).to_have_count(6)
    elif index == 9:
        page.goto(BASE + f'/#project={project.id}&view=suites')
        expect(page.locator('.suite-detail h2')).to_have_text(suite_name)
        expect(page.locator('.suite-readiness')).to_contain_text('Готово 12 из 12')
        choices = page.locator('.suite-case-choice')
        expect(choices).to_have_count(12)
        choices.filter(has_text=first['title']).click()
        expect(page.locator('.case-document h1')).to_have_text(first['title'])
    else:
        page.goto(run_url)
        expect(page.locator('.runner h2')).to_be_visible()
        if index == 11:
            page.reload()
            expect(page.locator('.runner h2')).to_be_visible()
        picker = _open_picker(page)
        if index == 10:
            search = picker.get_by_role('textbox', name='Поиск в развёрнутом списке', exact=True)
            search.fill(first['title'])
            expect(picker.locator('[data-execution-id]')).to_have_count(1)
            expect(picker.locator('[data-execution-id]')).to_contain_text(first['key'])
            search.fill('')
            expect(picker.locator('[data-execution-id]')).to_have_count(12)
        else:
            expect(picker.locator('[data-execution-id]')).to_have_count(12)
            expect(picker.locator('.badge[data-status="PASSED"]')).to_have_count(11)
            expect(picker.locator('.badge[data-status="NOT_RUN"]')).to_have_count(1)
        picker.get_by_role('button', name='Закрыть', exact=True).click()


def test_twelve_ui_cases_author_review_suite_run_and_version_snapshot(page, project, role_page):
    # Detach shared fixture cookies without logging out their server session.
    # This journey owns its new UI login session, so its final logout is isolated.
    page.context.clear_cookies()
    page.goto(BASE)
    expect(page.get_by_role('button', name='Войти в систему', exact=True)).to_be_visible()
    page.get_by_role('textbox', name='Логин', exact=True).fill('e2e-owner')
    page.get_by_role('textbox', name='Пароль', exact=True).fill(PASSWORD)
    page.get_by_role('button', name='Войти в систему', exact=True).click()
    expect(page.get_by_role('button', name='Выйти', exact=True)).to_be_visible()
    reviewer, _ = role_page('reviewer')
    _create_components(page, project)
    versions = []
    rejection = 'Уточните предусловие: действия выполняются во второй вкладке этого же учебного проекта.'
    for index in range(12):
        version = _create_case(page, project, index)
        _submit(page)
        if index == 0:
            open_view(reviewer, project, 'library', version)
            reviewer.get_by_role('button', name='Вернуть', exact=True).click()
            dialog = reviewer.get_by_role('dialog')
            dialog.get_by_role('textbox', name='Замечание автору', exact=True).fill(rejection)
            dialog.get_by_role('button', name='Вернуть на доработку', exact=True).click()
            expect(reviewer.get_by_text('Следующий шаг: отправить на ревью', exact=True)).to_be_visible()
            open_view(page, project, 'library', version)
            page.get_by_role('button', name='Редактировать', exact=True).click()
            page.get_by_role('textbox', name='Предусловия', exact=True).fill(
                'Изолированный проект с двенадцатью учебными кейсами. Прогон оставить в первой вкладке, '
                'действия выполнять во второй вкладке этого же проекта. Перед поиском выбрать все кейсы и очистить фильтры.')
            _save(page)
            _submit(page)
        versions.append(_approve(reviewer, project, version))
    history = project.api.call('GET', f'audit/?project={project.id}&target={versions[0]["id"]}')['results']
    assert any(h['action'] == 'version.reject' and h['detail']['comment'] == rejection for h in history)
    _library(page, project)
    expect(page.locator('.case-table tbody tr')).to_have_count(12)
    page.get_by_role('button', name='Выбрать страницу', exact=True).click()
    expect(page.get_by_text('Выбрано: 12', exact=True)).to_be_visible()
    page.get_by_role('button', name='В набор', exact=True).click()
    dialog = page.get_by_role('dialog')
    suite_name = 'Учебный UI · 12 самостоятельных сценариев'
    dialog.get_by_role('textbox', name='Название', exact=True).fill(suite_name)
    dialog.get_by_role('button', name='Сохранить', exact=True).click()
    expect(page.locator('.notice').filter(has_text='Набор создан')).to_be_visible()
    page.get_by_role('button', name='Наборы тестов', exact=True).click()
    expect(page.locator('.suite-readiness')).to_contain_text('Готово 12 из 12')
    expect(page.locator('.suite-case-choice')).to_have_count(12)
    page.screenshot(path='/results/journey-suite-ready-12.png', full_page=True)
    page.get_by_role('button', name='▷ Создать прогон', exact=True).click()
    page.get_by_role('textbox', name='Название прогона набора', exact=True).fill('UI journey: twelve independently reviewed cases')
    run = _response(page, '/runs/', lambda: page.locator('.suite-run-form').get_by_role('button', name='Создать и перейти к выполнению', exact=True).click())
    expect(page.locator('.runner h2')).to_be_visible()
    run_url = BASE + f'/#project={project.id}&view=runs&run={run["id"]}'
    before = project.api.call('GET', f'executions/?run={run["id"]}&limit=100')['results']
    assert len(before) == 12
    approved_by_id = {v['id']: v for v in versions}
    assert {e['version'] for e in before} == set(approved_by_id)
    for execution in before:
        approved = approved_by_id[execution['version']]
        assert execution['snapshot']['title'] == approved['title']
        assert execution['snapshot']['version'] == approved['number']
        assert execution['snapshot']['steps'] == approved['payload']['steps']
    assert all(e['status'] == 'NOT_RUN' and not e['results'] for e in before)
    probe = page.context.new_page()
    observation = 'В библиотеке видны все 12 учебных кейсов; после поиска по полному названию осталась одна нужная карточка.'
    for index, version in enumerate(versions):
        _exercise(probe, project, index, versions, run_url, suite_name)
        picker = _open_picker(page)
        picker.locator('[data-execution-id]').filter(has_text=version['title']).get_by_role('button', name=version['title'], exact=True).click()
        expect(page.locator('.runner h2')).to_have_text(version['title'])
        for step in version['payload']['steps']:
            node = page.locator(f'.execution-tree .scenario-node[data-step-id="{step["id"]}"]')
            with page.expect_response(lambda r: r.request.method == 'PATCH' and r.url.endswith('/step/')) as saved:
                node.locator('.mark-pass').click()
            assert saved.value.ok, saved.value.text()
            expect(node).to_have_attribute('data-status', 'PASSED')
            if index == 0 and step['id'] == version['payload']['steps'][0]['id']:
                node.get_by_label('Другой результат или доказательства', exact=True).click()
                node.get_by_role('button', name='Комментарий', exact=True).click()
                with page.expect_response(lambda r: r.request.method == 'PATCH' and r.url.endswith('/step/')) as observed:
                    node.get_by_role('textbox').fill(observation)
                assert observed.value.ok, observed.value.text()
                node.get_by_label('Другой результат или доказательства', exact=True).click()
    probe.close()
    page.get_by_role('button', name='Завершить', exact=True).click()
    dialog = page.get_by_role('dialog')
    expect(dialog.get_by_role('textbox')).to_have_count(0)
    dialog.get_by_role('button', name='Завершить прогон', exact=True).click()
    expect(page.locator('.notice')).to_contain_text('Прогон завершён. Результаты сохранены.')
    page.reload()
    expect(page.locator('.runner h2')).to_have_text(versions[-1]['title'])
    expect(page.locator('.page-heading .eyebrow')).to_contain_text('Завершён')
    expect(page.get_by_role('button', name='Завершить', exact=True)).to_have_count(0)
    assert project.api.call('GET', f'runs/{run["id"]}/')['state'] == 'completed'
    after = project.api.call('GET', f'executions/?run={run["id"]}&limit=100')['results']
    assert len(after) == 12
    original = {e['id']: e for e in before}
    for execution in after:
        assert execution['status'] == 'PASSED'
        assert execution['snapshot'] == original[execution['id']]['snapshot']
        assert set(execution['results']) == {s['id'] for s in execution['snapshot']['steps']}
        assert all(r['status'] == 'PASSED' for r in execution['results'].values())
    first_execution = next(e for e in after if e['version'] == versions[0]['id'])
    assert first_execution['results'][versions[0]['payload']['steps'][0]['id']]['actual'] == observation
    assert first_execution['snapshot']['links'] == versions[0]['payload']['links']
    page.screenshot(path='/results/journey-run-12-completed.png', full_page=True)

    # A later, independently reviewed UI revision cannot rewrite the completed run.
    first = versions[0]
    immutable = copy.deepcopy(first)
    open_view(page, project, 'library', first)
    page.get_by_role('button', name='Новая версия', exact=True).click()
    expect(page.get_by_role('button', name='Редактировать', exact=True)).to_be_visible()
    page.get_by_role('button', name='Редактировать', exact=True).click()
    page.get_by_role('textbox', name='Описание', exact=True).fill('Новая редакция: поиск также проверяется после обновления списка.')
    _save(page)
    second = _current(page, project)
    assert second['number'] == 2 and second['id'] != first['id']
    _submit(page)
    _approve(reviewer, project, second)
    saved_original = project.api.call('GET', f'versions/{first["id"]}/')
    for field in ('payload', 'title', 'state', 'reviewer', 'approved_at', 'template_snapshot'):
        assert saved_original[field] == immutable[field]
    final = project.api.call('GET', f'executions/?run={run["id"]}&limit=100')['results']
    assert {e['id']: e['snapshot'] for e in final} == {e['id']: e['snapshot'] for e in before}
    assert all(e['version'] != second['id'] for e in final)
    page.get_by_role('button', name='Выйти', exact=True).click()
    expect(page.get_by_role('button', name='Войти в систему', exact=True)).to_be_visible()
