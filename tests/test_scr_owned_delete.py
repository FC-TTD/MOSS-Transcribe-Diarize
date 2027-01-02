from urllib.parse import urlparse

import pytest

from test_scr_episode_queue import SITE, TRIAL


def test_own_project_and_task_deletion_from_workspace(tmp_path):
    play = pytest.importorskip('playwright.sync_api').sync_playwright
    own_id, task_id, shared_id = ('00000000-0000-4000-8000-00000000000'+n for n in '123')
    own = dict(id=own_id, name='自建项目', role='owner', has_units=True, can_delete=True)
    task = dict(id=task_id, name='自建第一集', parent_id=own_id, unit_kind='task', role='owner', can_delete=True)
    assigned = dict(id=shared_id, name='分配给我的项目', role='editor', has_units=True)
    rows = [own, task, assigned]
    operations = []

    def serve(route):
        path = urlparse(route.request.url).path
        endpoint = path.split('/')[-1]
        if not endpoint:
            return route.fulfill(path=TRIAL/'scr-workspace.html')
        if endpoint.endswith(('.css', '.js')):
            file = TRIAL/endpoint
            return route.fulfill(path=file if file.exists() else SITE/endpoint)
        if endpoint == 'projects':
            return route.fulfill(json=dict(projects=rows, name='测试员工', account='employee', series_support=True))
        if endpoint == 'delete':
            target = path.split('/')[-2]
            assert route.request.method == 'POST'
            operations.append(target)
            rows[:] = [item for item in rows if item['id'] != target]
            return route.fulfill(json=dict(deleted=[target]))
        if endpoint == 'bulletin':
            return route.fulfill(json=dict(project=path.split('/')[-2], sections=[]))
        return route.fulfill(json=dict(ready=False, state=None, items=[], notes={}, rows=[], versions=[],
                                       scope=dict(director=True, rate='25', origin='00:00:00:00', submitted=0)))

    with play() as p:
        browser = p.chromium.launch(channel='chrome', headless=True)
        page = browser.new_page(viewport=dict(width=1350, height=850))
        page.set_default_timeout(5000)
        page.route('**/*', serve)
        page.goto('https://fixture.test/?task='+task_id)
        gear = page.get_by_role('button', name='设置与操作')
        menu = page.locator('#projectActionsPanel')
        delete_project = page.locator('#deleteProject')
        delete_task = page.locator('#deleteTask')
        confirm = page.locator('#projectDeleteConfirm')
        cancel = page.locator('#projectDeleteCancel')
        dialog = page.locator('#projectDeleteDialog')
        gear.wait_for()
        page.locator('#reviewSummary').filter(has_text='待导入对白轨').wait_for()
        page.locator('#taskBoardSummary').filter(has_text='暂无公告内容').wait_for()
        assert page.get_by_role('button', name='刷新', exact=True).count() == 0
        assert menu.is_hidden()
        gear.press('Enter')
        assert delete_project.is_visible() and delete_task.is_visible()
        assert gear.get_attribute('aria-expanded') == 'true'
        page.screenshot(path=tmp_path/'scr-project-actions.png')
        delete_project.focus()
        delete_project.press('Escape')
        assert menu.is_hidden()
        assert gear.evaluate('button => button === document.activeElement')
        page.set_viewport_size(dict(width=390, height=850))
        page.emulate_media(color_scheme='dark')
        gear.click()
        assert menu.evaluate('e => e.getBoundingClientRect().right <= innerWidth')
        page.screenshot(path=tmp_path/'scr-project-actions-narrow.png')
        page.get_by_role('heading', name='项目管理').click()
        assert menu.is_hidden()
        gear.click()
        delete_task.click()
        assert menu.is_hidden()
        assert '自建第一集' in dialog.inner_text()
        assert cancel.evaluate('button => button === document.activeElement')
        cancel.click()
        assert gear.evaluate('button => button === document.activeElement')
        assert not operations
        gear.click()
        delete_task.click()
        confirm.click()
        page.locator('#tasks').get_by_text('自建第一集').wait_for(state='detached')
        gear.click()
        assert delete_task.is_hidden()
        delete_project.click()
        assert '自建项目' in dialog.inner_text()
        confirm.click()
        page.locator('#projects').get_by_text('自建项目').wait_for(state='detached')
        page.locator('#projects').get_by_text('分配给我的项目').click()
        assert gear.is_hidden()
        assert operations == [task_id, own_id]
        browser.close()
