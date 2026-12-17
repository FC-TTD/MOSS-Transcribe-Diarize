"""Check the actual project view against isolated account fixtures."""
from pathlib import Path
from urllib.parse import urlparse
import pytest

SITE = Path(__file__).resolve().parents[1] / 'dialogue_cue' / 'site'


@pytest.mark.parametrize('folder', ['trial21412', '.'])
def test_stage_headings(tmp_path, folder):
    play = pytest.importorskip('playwright.sync_api').sync_playwright
    directory = SITE / folder
    tasks = [dict(id='b'*31+str(n), role='owner', name=f'海岛来信 · 第 {n} 集',
                  has_units=False, ready=False) for n in (1, 2)]
    def route(r):
        name = urlparse(r.request.url).path.split('/')[-1] or 'scr-workspace.html'
        if name == 'projects':
            return r.fulfill(json=dict(projects=tasks, account='test', name='示例管理员'))
        if name == 'bulletin':
            return r.fulfill(json=dict(project=urlparse(r.request.url).path.split('/')[-2], sections=[]))
        if name.endswith(('.html', '.css', '.js')) and (SITE / name).is_file():
            return r.fulfill(path=directory / name if (directory / name).is_file() else SITE / name)
        return r.fulfill(json=dict(ready=False, state=None, items=[], notes={}, rows=[], versions=[],
                                   scope=dict(director=True, rate='25', origin='00:00:00:00', submitted=0)))

    with play() as p:
        browser = p.chromium.launch(channel='chrome', headless=True)
        page = browser.new_page(viewport=dict(width=1320, height=850), device_scale_factor=2)
        page.set_default_timeout(5000)
        page.route('**/*', route)
        errors = []
        page.on('pageerror', lambda exc: errors.append(str(exc)))
        page.goto('http://fixture.test/?task=' + tasks[0]['id'])
        for width, theme, task in [(1320, 'light', 0), (840, 'dark', 1), (390, 'light', 0)]:
            page.set_viewport_size(dict(width=width, height=850))
            page.emulate_media(color_scheme=theme)
            page.locator('#projects button').filter(has_text=tasks[task]['name']).first.click()
            page.locator('#reviewSummary').filter(has_text='待导入对白轨').wait_for()
            if folder == 'trial21412':
                page.locator('#taskBoardSummary').filter(has_text='暂无公告内容').wait_for()
            icons = []
            for key, label in [('script', '台本审校'), ('review', '对白录音复核')]:
                title = page.locator(f'#{key}SubtaskTitle')
                title.wait_for(state='visible')
                assert title.inner_text().strip() == label
                icon = title.locator('svg[aria-hidden="true"]')
                assert icon.locator('circle').count() == (2 if key == 'review' else 0)
                rect = icon.bounding_box()
                assert rect['width'] == rect['height'] == 18
                assert title.evaluate("""e=>{
                    const text=e.cloneNode(true);
                    text.querySelector('svg').remove();
                    text.removeAttribute('id');
                    e.after(text);
                    const same=e.offsetHeight===text.offsetHeight && e.scrollWidth<=e.clientWidth;
                    text.remove();
                    return same;
                }""")
                icons.append((rect['x'], rect['y'] - title.bounding_box()['y'],
                              icon.evaluate('e=>getComputedStyle(e).stroke')))
            assert icons[0] == icons[1]
            page.locator('#taskDetail').screenshot(path=tmp_path / f'{width}-{theme}.png')
        assert not errors, errors
        browser.close()
