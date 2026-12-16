"""Inspect and restore historical versions through the real UI."""
import re
from playwright.sync_api import expect
from conftest import draft, open_view


def approve(project, reviewer, version):
    project.api.call('POST', f'versions/{version["id"]}/transition/', {'action': 'submit'})
    return reviewer.call('POST', f'versions/{version["id"]}/transition/', {'action': 'approve'})


def test_history_compare_and_restore_preserve_run_and_frozen_suite(page, project, role_page):
    _, reviewer = role_page('reviewer')
    v1 = approve(project, reviewer, draft(project, description='Original approved description'))
    suite = project.api.call('POST', 'suites/', {'project': project.id, 'name': 'Pinned history fixture', 'selection': {'case_ids': [v1['case']]}}, status=201)
    frozen = project.api.call('POST', f'suites/{suite["id"]}/freeze/', {}, status=201)
    run = project.api.call('POST', 'runs/', {'project': project.id, 'name': 'Old evidence', 'suite_revision': frozen['id']}, status=201)
    original = project.api.call('GET', f'executions/?run={run["id"]}')['results'][0]
    v2 = project.api.call('POST', f'versions/{v1["id"]}/transition/', {'action': 'clone'})
    v2['payload']['description'] = 'Changed approved description'
    v2 = project.api.call('PATCH', f'versions/{v2["id"]}/', {'revision': v2['revision'], 'payload': v2['payload']})
    v2 = approve(project, reviewer, v2)
    fresh = project.api.call('POST', 'runs/', {'project': project.id, 'name': 'Latest approved revision', 'selection': {'case_ids': [v1['case']]}}, status=201)
    assert project.api.call('GET', f'executions/?run={fresh["id"]}')['results'][0]['version'] == v2['id']
    pinned_run = project.api.call('POST', 'runs/', {'project': project.id, 'name': 'Frozen revision after change', 'suite_revision': frozen['id']}, status=201)
    assert project.api.call('GET', f'executions/?run={pinned_run["id"]}')['results'][0]['version'] == v1['id']
    open_view(page, project, 'library', v2)
    page.get_by_role('tab', name='История', exact=True).click()
    compare = page.get_by_role('region', name='Сравнение версий')
    expect(compare).to_contain_text('Original approved description')
    expect(compare).to_contain_text('Changed approved description')
    compare.scroll_into_view_if_needed()
    page.screenshot(path='/results/version-comparison.png', full_page=True)
    page.get_by_role('button', name='Открыть версию 1', exact=True).click()
    # The comparison already contains v1 text before navigation completes.
    expect(page).to_have_url(re.compile(r'case=' + re.escape(v1['id']) + r'(?:&|$)'))
    expect(page.get_by_role('tab', name='Сценарий', exact=True)).to_have_attribute('aria-selected', 'true')
    expect(page.locator('.case-document')).to_contain_text('Original approved description')
    page.get_by_role('tab', name='История', exact=True).click()
    page.get_by_role('button', name='Восстановить версию 1 в новый черновик', exact=True).click()
    page.get_by_role('dialog').get_by_role('button', name='Создать черновик', exact=True).click()
    expect(page.get_by_label('Версии кейса', exact=True)).to_contain_text('v3')
    versions = project.api.call('GET', f'versions/?case={v1["case"]}')['results']
    v3 = next(v for v in versions if v['number'] == 3)
    assert v3['state'] == 'draft'
    assert v3['payload'] == v1['payload']
    assert project.api.call('GET', f'executions/{original["id"]}/')['snapshot'] == original['snapshot']
    pinned = project.api.call('GET', f'suites/{suite["id"]}/revisions/')
    assert pinned[0]['versions'] == frozen['versions']
    page.reload()
    expect(page.get_by_label('Версии кейса', exact=True)).to_contain_text('v3')
    expect(page.get_by_label('Версии кейса', exact=True)).to_contain_text('v2')
    viewer, _ = role_page('viewer')
    open_view(viewer, project, 'library', v1)
    viewer.get_by_role('tab', name='История', exact=True).click()
    expect(viewer.get_by_role('button', name='Восстановить версию 1 в новый черновик', exact=True)).to_have_count(0)
