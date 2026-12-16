"""Run against the pinned upstream distribution. Block all other browser requests."""
from hashlib import sha256
from pathlib import Path
from urllib.parse import urlsplit

import pytest
from playwright.sync_api import expect
from tms_pytest import attach, step

ROOT = 'https://todomvc.example.invalid/'
HASHES = {
    'index.html': '3f5e2a1f370e7326c9523fdbaf07a3d98ab11e5fb0dd243ff83d276559f1d87a',
    'app.bundle.js': '01b56caf970328499b1ea12a405bd4c03e27bc4bad6d6e36d49884fe75159fac',
    'app.css': '399c4f5ba333eabe3cd3fa4ea6c7093dc0a9440aa32ed90d71d7df485069c6c1',
    'base.js': '12d217a42e7349e522ee100e833b734471aa2d14823defa5e1bd77802cf67a9d',
}


@pytest.fixture
def app(page):
    files = {}
    for name, digest in HASHES.items():
        data = (Path('/dist') / name).read_bytes()
        assert sha256(data).hexdigest() == digest, f'Unexpected upstream asset: {name}'
        files[ROOT + name] = data

    def serve(route):
        url = route.request.url
        if url not in files:
            return route.abort()
        ext = urlsplit(url).path.rsplit('.', 1)[-1]
        mime = {'js': 'application/javascript', 'css': 'text/css', 'html': 'text/html'}[ext]
        route.fulfill(body=files[url], content_type=mime)

    page.route('**/*', serve)
    page.goto(ROOT + 'index.html')
    return page


def add(page, title):
    field = page.locator('.new-todo')
    field.fill(title)
    field.press('Enter')


@pytest.mark.tms('TM-01')
def test_new_task(app):
    """TM-01 · app-spec.md lines 86–88."""
    add(app, '   ')
    expect(app.locator('.todo-list li')).to_have_count(0)
    add(app, '  A  ')
    expect(app.locator('.todo-list label')).to_have_text(['A'])
    expect(app.locator('.new-todo')).to_have_value('')


@pytest.mark.tms('TM-02')
def test_edit_and_cancel(app):
    """TM-02 · app-spec.md lines 94–106."""
    add(app, 'A')
    label = app.locator('.todo-list label')
    label.dblclick()
    edit = app.locator('.editing .edit')
    edit.fill('B')
    edit.press('Escape')
    expect(label).to_have_text('A')
    label.dblclick()
    edit.fill('   ')
    edit.press('Enter')
    expect(app.locator('.todo-list li')).to_have_count(0)


def prepare_active(app):
    add(app, 'A')
    add(app, 'B')
    app.get_by_role('link', name='Active', exact=True).click()
    labels = app.locator('.todo-list label')
    expect(labels).to_have_count(2)
    assert sorted(labels.all_text_contents()) == ['A', 'B']
    app.locator('.todo-list li').filter(has_text='A').locator('.toggle').click()
    expect(labels).to_have_text(['B'])
    return labels


@pytest.mark.tms('TM-03')
def test_filters_survive_reload(app, tmp_path):
    """TM-03 · app-spec.md lines 116–122. Same path as the workshop draft."""
    with step('prepare', 'Complete A under Active', 'Only B remains'):
        labels = prepare_active(app)
        app.screenshot(path=tmp_path / 'before.png')
        attach(tmp_path / 'before.png', 'prepare')
    with step('reload', 'Reload the document', 'Active stays selected and B remains') as result:
        app.reload()
        app.screenshot(path=tmp_path / 'after.png')
        attach(tmp_path / 'after.png', 'reload')
        result['actual'] = str(labels.all_text_contents())
        expect(labels).to_have_text(['B'])
        expect(app.get_by_role('link', name='Active', exact=True)).to_have_class('selected')
    with step('completed', 'Switch to Completed', 'Only A remains'):
        app.get_by_role('link', name='Completed', exact=True).click()
        expect(labels).to_have_text(['A'])


@pytest.mark.tms('TM-05')
def test_switch_filters_without_reload(app):
    """TM-05 · app-spec.md lines 120–122. Control without a reload."""
    labels = prepare_active(app)
    app.get_by_role('link', name='Completed', exact=True).click()
    expect(labels).to_have_text(['A'])


@pytest.mark.tms('TM-04')
def test_clear_only_completed(app):
    """TM-04 · app-spec.md lines 108–114."""
    add(app, 'A')
    add(app, 'B')
    clear = app.locator('.clear-completed')
    expect(clear).to_be_hidden()
    app.locator('.todo-list li').filter(has_text='A').locator('.toggle').click()
    expect(app.locator('.todo-count')).to_have_text('1 item left')
    clear.click()
    expect(app.locator('.todo-list label')).to_have_text(['B'])
    expect(clear).to_be_hidden()
