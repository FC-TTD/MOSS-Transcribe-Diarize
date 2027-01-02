"""The isolated SCR prototype imports, edits and plays real frame ranges."""
import json
import math
import os
from pathlib import Path
import shutil
import subprocess
from urllib.parse import urlsplit

import pytest


def test_preview_scene_rail(tmp_path):
    playwright = pytest.importorskip("playwright.sync_api")
    if not shutil.which("ffmpeg") or not (
        shutil.which("google-chrome") or Path("/Applications/Google Chrome.app").exists()
    ):
        pytest.skip("Needs Chrome and ffmpeg")

    site = Path(__file__).resolve().parents[1] / "dialogue_cue" / "site"
    trial = site / "trial21412"
    media = tmp_path / "YD17_EP03_R01.mp4"
    subprocess.run(
        ["ffmpeg", "-loglevel", "error", "-f", "lavfi", "-i",
         "color=c=teal:size=240x130:rate=25", "-t", "8", "-c:v", "libx264", "-pix_fmt",
         "yuv420p", "-movflags", "faststart", str(media)],
        check=True,
    )
    intervals = [[0, 25], [30, 50], [90, 120], [125, 150]]
    rows = [
        dict(cue_id=f"line-{i}", line=i, a=0, b=4, role="示例角色", status="ready",
             section=section, corrected_text="对白标记", source_values=dict(role="旧称"))
        for i, section in enumerate(["01 楼道", "01 楼道", "02 车内", "02 车内"])
    ]
    job = "a" * 32
    data = dict(id=job, kind="media", title="分场体验", revision=3, origin="01:00:00:00",
                rate="25", pace=5, timing="auto", scr_account="test", scr_role="reader",
                scr_delivery=dict(project="mock"), open_frame=None, segments=[],
                rows=rows, lines=["对白标记"] * 4, intervals=intervals, duration=8,
                media=media.name, scr_analysis="off")

    chapter_items = [
        dict(start=0, end=2, summary="旧称在楼道里核对到达时间。"),
        dict(start=3.6, end=6, summary="车内交接通行证。"),
    ]

    def route(request):
        name = urlsplit(request.request.url).path.split("/")[-1]
        if name == "document":
            html = (trial / "document.html").read_text()
            html = html.replace('<template id="scrCastPlaceholder"></template>', (site / "scr-cast-panel.html").read_text())
            html = html.replace("<title>", '<meta name="ttd-scr-workspace" content="1"><title>')
            return request.fulfill(content_type="text/html", body=html)
        if name == "source-review":
            return request.fulfill(content_type="text/html", path=site / "index.html")
        if name in ("workspace", "result"):
            return request.fulfill(json=data)
        if name == "projects":
            return request.fulfill(json={"projects":[
                dict(id="studio",name="YD17 夜渡信号",job=None),
                dict(id="mock",parent_id="studio",name="EP03 第三集",ready=True,job=job),
            ]})
        if name == "chapters":
            return request.fulfill(json={"status": "done", "items": chapter_items})
        if name == "media":
            contents = media.read_bytes()
            headers = {"Accept-Ranges": "bytes"}
            byte_range = request.request.headers.get("range")
            if byte_range:
                first, _, last = byte_range.removeprefix("bytes=").partition("-")
                start, end = int(first), min(int(last) if last else len(contents)-1, len(contents)-1)
                headers["Content-Range"] = f"bytes {start}-{end}/{len(contents)}"
                return request.fulfill(status=206, content_type="video/mp4", headers=headers, body=contents[start:end+1])
            return request.fulfill(content_type="video/mp4", headers=headers, body=contents)
        if name.endswith((".js", ".css")) and (site / name).is_file():
            return request.fulfill(path=(trial / name) if (trial / name).is_file() else site / name)
        return request.fulfill(json=dict(items=[], rows=[], projects=[], versions=[], project="mock"))

    with playwright.sync_playwright() as pw:
        browser = pw.chromium.launch(channel="chrome")
        page = browser.new_page(viewport={"width": 1500, "height": 920})
        page.set_default_timeout(8000)
        page.on("pageerror", lambda error: print("Page error:", error))
        page.route("**/*", route)
        page.goto("http://fixture.test/apps/scr-wan-test/candidate/document#" + job)
        page.wait_for_function("sourceMedia.readyState >= 2 && docRange.sceneRail && !docRange.sceneRail.element.hidden")
        picture=page.locator("#stage")
        divider=page.locator("#pictureDivider")
        original_height=picture.bounding_box()["height"]
        def pull_from_edge(edge, reverse):
            rect=divider.bounding_box()
            x=rect["x"]+rect["width"]/2
            page.mouse.move(x,rect["y"]+rect["height"]/2)
            page.mouse.down()
            page.mouse.move(x,edge,steps=5)
            boundary_height=picture.bounding_box()["height"]
            page.mouse.move(x,edge+reverse)
            retreat_height=picture.bounding_box()["height"]
            page.mouse.up()
            assert abs(retreat_height-boundary_height-reverse)<=1
            return boundary_height
        minimum=pull_from_edge(4,14)
        assert minimum>=148
        maximum=pull_from_edge(916,-14)
        assert maximum>minimum
        assert page.locator("#lowerPane").bounding_box()["height"]>=180
        divider.dblclick()
        assert abs(picture.bounding_box()["height"]-original_height)<=1
        page.evaluate("docRange.zoomAt(200,100,.5)")

        def model():
            return page.evaluate("docRange.sceneRail.scenes")

        assert page.evaluate("docRange.sceneRail.segmentsFromScript([{section:'场一',scene_range:[2,61]}],[[12,48]],100)")==[
            dict(a=2,b=61,title="场一",source="script",tone=0)
        ]
        assert [(s["title"], s["a"], s["b"]) for s in model()] == [
            ("01 楼道", 0, 50), ("02 车内", 90, 150)
        ]
        scale = page.locator(".sceneScale")
        rect = scale.bounding_box()
        lane = page.locator("#docRange .rangeViewport").bounding_box()
        assert abs(rect["x"] - lane["x"]) <= 1
        assert rect["height"] == 24
        assert page.locator(".sceneRail").bounding_box()["height"] == 24
        assert page.locator("#docRange .rangeHead strong").count() == 0

        def frame_x(at):
            return scale.evaluate("(el,at)=>el.getBoundingClientRect().left+(at-docRange.lo)/docRange.span*el.clientWidth", at)

        def drag(x, y, target):
            page.mouse.move(x, y)
            page.mouse.down()
            page.mouse.move(target, y, steps=6)
            page.mouse.up()

        card = page.locator("#mediaChapters")
        header = card.locator("summary")
        scene_list = card.locator("#chapterItems")
        page.wait_for_function("document.querySelector('.sceneCurrentNote').textContent==='示例角色在楼道里核对到达时间。' && document.querySelector('.sceneCardCode').textContent==='E03·01'")
        assert not card.evaluate("e=>e.open")
        assert not scene_list.is_visible()
        switcher=page.get_by_role("button",name="场次",exact=True)
        time_label=page.locator(".sceneTimeLabel")
        assert time_label.inner_text()=="时间码"
        axis=page.locator("#docRange .rangeAxis").bounding_box()
        assert abs(axis["x"]-rect["x"])<=1
        assert time_label.bounding_box()["x"]==switcher.bounding_box()["x"]
        assert time_label.bounding_box()["y"]<switcher.bounding_box()["y"]
        assert switcher.evaluate("e=>getComputedStyle(e).fontWeight")=="400"
        assert page.locator(".sceneRail > button").count()==1
        assert not page.get_by_role("button",name="整场试听").is_visible()
        label=header.locator(".sceneCardLabel")
        assert label.inner_text()=="场景分析"
        assert label.bounding_box()["x"]<header.locator(".sceneCardCode").bounding_box()["x"]
        assert header.evaluate("e=>getComputedStyle(e).alignItems")=="baseline"
        assert header.evaluate("e=>getComputedStyle(e,'::before').alignSelf")=="center"
        assert header.locator(".sceneCardCode").inner_text()=="E03·01"
        assert header.locator(".sceneCardCode").evaluate("e=>getComputedStyle(e).fontWeight")=="400"
        assert header.locator(".sceneCardCode").evaluate("e=>getComputedStyle(e).fontSize")=="11px"
        assert header.locator(".sceneCurrentNote").evaluate("e=>getComputedStyle(e).fontWeight")=="400"
        assert page.locator(".sceneName").all_inner_texts()==["E03·01","E03·02"]
        first_block=page.locator(".sceneBlock").first
        assert first_block.evaluate("e=>getComputedStyle(e).borderRadius")== "0px"
        assert first_block.evaluate("e=>getComputedStyle(e).borderRightWidth")== "1px"
        assert abs(page.locator('#docRange .rangeAxis').bounding_box()["y"]+page.locator('#docRange .rangeAxis').bounding_box()["height"]-rect["y"])<1
        assert header.evaluate("e=>getComputedStyle(e).getPropertyValue('--scene-ink')")==page.locator(".sceneBlock").first.evaluate("e=>getComputedStyle(e).getPropertyValue('--scene-ink')")
        assert header.locator('.sceneRoleBadge').inner_text()=="示例角色"
        assert header.locator('.sceneRoleBadge').get_attribute('data-kind') is not None
        assert header.evaluate('e=>getComputedStyle(e).backgroundColor')==first_block.evaluate('e=>getComputedStyle(e).backgroundColor')
        role_badge=header.locator('.sceneRoleBadge.bookRole.castBadge')
        assert role_badge.evaluate("e=>getComputedStyle(e).backgroundColor")=="rgba(11, 65, 52, 0.91)"
        assert role_badge.evaluate("e=>getComputedStyle(e).borderRadius")=="4px"
        assert role_badge.evaluate("e=>getComputedStyle(e).fontWeight")=="600"
        assert role_badge.evaluate("e=>getComputedStyle(e).fontSize")==header.locator(".sceneCurrentNote").evaluate("e=>getComputedStyle(e).fontSize")
        assert first_block.evaluate("e=>getComputedStyle(e).boxShadow")=="none"
        assert first_block.evaluate("e=>getComputedStyle(e).borderBottomWidth")=="0px"
        switcher.click()
        assert scene_list.is_visible()
        assert switcher.get_attribute("aria-expanded")=="true"
        assert scene_list.get_by_role("button").count()==1
        assert header.get_attribute("data-playing-scene") is not None
        page.locator("#workspace > aside").screenshot(path=tmp_path / "场景列表-展开.png")
        scene_list.get_by_role("button", name="车内", exact=False).click()
        page.wait_for_function("now()===90 && document.querySelector('.sceneCardItem[aria-current=true]').textContent.includes('车内交接通行证。')")
        assert header.locator(".sceneCardCode").inner_text()=="E03·01"
        assert header.get_attribute("data-playing-scene") is None
        header.locator('.sceneCardLabel').click()
        page.wait_for_function("document.querySelector('summary .sceneCardCode').textContent==='E03·02'")
        page.evaluate("gotoFrame(88);run()")
        page.wait_for_function("!sourceMedia.paused && now()>=90 && document.querySelector('.sceneCurrentNote').textContent==='车内交接通行证。'")
        assert header.evaluate('e=>getComputedStyle(e).backgroundColor')==page.locator('.sceneBlock').nth(1).evaluate('e=>getComputedStyle(e).backgroundColor')
        page.evaluate("pause()")
        page.locator("#workspace > aside").screenshot(path=tmp_path / "场景卡-折叠.png")
        page.evaluate("gotoFrame(0);docRange.zoomAt(200,100,.5)")
        switcher.click()
        page.get_by_role("button", name="手动圈场").click()
        rect=scale.bounding_box()
        assert page.get_by_role("button", name="手动圈场").get_attribute("aria-pressed") == "true"
        drag(frame_x(58), rect["y"] + 12, frame_x(74))
        manual = model()[1]
        assert manual["source"] == "manual" and (manual["a"], manual["b"]) == (58, 74)
        assert page.locator(".sceneName").all_inner_texts()==["E03·01","E03·02","E03·03"]

        active = page.locator(".sceneBlock[data-active=true]")
        for edge, target in (("a", 54), ("b", 79)):
            hit = active.locator(f'[data-edge="{edge}"]').bounding_box()
            x, y = hit["x"] + hit["width"] / 2, hit["y"] + hit["height"] / 2
            page.mouse.click(x, y)
            original = model()[1][edge]
            assert original == (58 if edge == "a" else 74)
            drag(x, y, x + frame_x(target) - frame_x(original))
        assert (model()[1]["a"], model()[1]["b"]) == (54, 79)

        active.locator(".sceneName").click()
        try:
            page.wait_for_function("!sourceMedia.seeking && now()===54", timeout=4000)
        except playwright.TimeoutError as exc:
            state = page.evaluate("({at:now(),head,t:media.currentTime,ready:media.readyState,source:media.src,seek:media.seeking})")
            raise AssertionError(state) from exc
        page.get_by_role("button", name="整场试听").click()
        page.wait_for_function("!sourceMedia.paused && previewEnd===79")
        page.wait_for_function("sourceMedia.paused && !sourceMedia.seeking && now()===79 && previewEnd===null")

        toolbar = page.locator(".timingToolbar")
        groups = toolbar.locator(":scope > div").all()
        boxes = [group.bounding_box() for group in groups]
        for preceding, following in zip(boxes, boxes[1:]):
            assert preceding["x"] + preceding["width"] < following["x"]
            assert abs(preceding["y"] + preceding["height"] / 2 -
                       following["y"] - following["height"] / 2) <= 1
        assert groups[0].locator("button").evaluate_all("(buttons)=>buttons.map(b=>b.id)") == [
            "prevCue", "nextCue", ""
        ]
        assert groups[1].locator("button, select").evaluate_all("(controls)=>controls.map(c=>c.id)") == [
            "play", "stepBack", "step", "stepNext", "speed"
        ]
        assert groups[2].locator("#mute").count()==1
        controls=page.locator("#docRange > .railControls")
        edit=controls.locator(".railEditTools")
        view=controls.locator(".railHeadTools")
        assert view.locator(":scope > .rangeScrollFollow + .railZoom:last-child").count()==1
        assert view.locator(".rangeScrollFollow").get_attribute("aria-pressed")=="true"
        span=page.evaluate("docRange.span")
        view.locator(".rangeZoomSlider").press("t")
        assert page.evaluate("docRange.span")<span
        view.locator(".rangeZoomSlider").press("r")
        assert page.evaluate("docRange.span")==span
        assert groups[2].locator(".railHeadTools").count()==0
        assert page.locator("#docRange .rangeFoot .railEditTools").count()==0
        assert toolbar.bounding_box()["y"]<controls.bounding_box()["y"]<page.locator(".rangeAxis").bounding_box()["y"]
        assert edit.bounding_box()["x"]+edit.bounding_box()["width"]<view.bounding_box()["x"]
        undo=edit.locator(".rangeUndo").bounding_box()
        assert 12<=view.bounding_box()["x"]-undo["x"]-undo["width"]<=75
        assert groups[0].get_by_role("button",name="试听区段").locator("svg path").get_attribute("d") == (
            "M2 3v10M14 3v10M5.5 4l5.5 4-5.5 4z"
        )
        play=groups[1].locator("#play")
        assert play.bounding_box()["width"]>=90
        assert play.evaluate("e=>getComputedStyle(e,'::before').width")=="17px"
        for select in groups[1].locator("select").all():
            assert select.bounding_box()["width"]<=54
        sound=toolbar.get_by_role("button",name="音量",exact=True)
        sound.click()
        volume=page.get_by_role("slider",name="播放音量")
        assert volume.evaluate("e=>getComputedStyle(e).writingMode")=="vertical-lr"
        volume.press("Home")
        assert page.evaluate("media.muted && media.volume===0")
        volume.press("ArrowUp")
        assert page.evaluate("!media.muted && media.volume>0")
        volume.press("End")
        assert page.evaluate("!media.muted && media.volume===1")
        volume.press("Escape")
        assert not volume.is_visible()

        page.evaluate("gotoFrame(30);setSelected(1);setRangeEditor(1)")
        listen=page.get_by_role("button",name="试听区段")
        listen.click()
        page.wait_for_function("rangeLoopStart===30 && previewEnd===50 && !media.paused && now()>=43")
        page.wait_for_function("rangeLoopStart===30 && !media.paused && now()>=30 && now()<43")
        assert listen.get_attribute("aria-pressed")=="true"
        listen.click()
        page.wait_for_function("media.paused && rangeLoopStart===null && previewEnd===null")
        assert listen.get_attribute("aria-pressed")=="false"
        play.click()
        page.wait_for_function("!media.paused && now()>50")
        play.click()
        page.wait_for_function("media.paused")
        viewport=page.locator("#pictureViewport")
        seek=viewport.locator("#seek")
        page.mouse.move(0,0)
        assert seek.evaluate("e=>getComputedStyle(e).opacity")=="0"
        assert viewport.evaluate("e=>getComputedStyle(e,'::after').height")=="1px"
        assert viewport.evaluate("e=>getComputedStyle(e,'::after').opacity")=="1"
        assert viewport.evaluate("e=>Math.abs(parseFloat(e.style.getPropertyValue('--scr-played'))-100*e.querySelector('#seek').valueAsNumber/Number(e.querySelector('#seek').max))<0.01")
        viewport.hover()
        assert seek.evaluate("e=>getComputedStyle(e).opacity")=="1"
        assert viewport.evaluate("e=>getComputedStyle(e,'::after').opacity")=="0"
        page.mouse.move(0,0)
        assert seek.evaluate("e=>getComputedStyle(e).opacity")=="0"
        toolbar.screenshot(path=tmp_path / "SCR播放控制栏-宽屏.png")
        page.locator("#workspace > aside").screenshot(path=tmp_path / "SCR分场标尺-宽屏.png")
        page.set_viewport_size({"width": 390, "height": 900})
        bounds = toolbar.bounding_box()
        assert bounds["height"] < 76, [group.bounding_box() for group in groups]
        for group in groups:
            box = group.bounding_box()
            assert bounds["x"] <= box["x"] and box["x"] + box["width"] <= bounds["x"] + bounds["width"] + 1
        toolbar.screenshot(path=tmp_path / "SCR播放控制栏-窄屏.png")
        divider.focus()
        divider.press("Home")
        narrow_min=picture.bounding_box()["height"]
        assert narrow_min>=100
        divider.press("End")
        assert picture.bounding_box()["height"]>narrow_min
        assert page.locator("#lowerPane").bounding_box()["height"]>=100
        divider.dblclick()
        assert page.locator(".sceneRail").bounding_box()["height"] == 24
        page.locator("#workspace > aside").screenshot(path=tmp_path / "SCR分场标尺-窄屏.png")
        page.reload()
        page.wait_for_function("docRange.sceneRail?.scenes.length===3")
        assert (model()[1]["a"], model()[1]["b"]) == (54, 79)
        page.goto("http://fixture.test/document#" + job)
        page.wait_for_selector("#workspace", state="visible")
        assert page.locator(".sceneRail").count() == 0

        # Conversion projects may have chapter summaries and no script scene fields.
        data["scr_scenario"] = "video"
        data["rows"] = [{**row, "section": ""} for row in rows]
        fixture = os.environ.get('SCR_SCENE_ACCEPTANCE_TIMES')
        boundaries = json.loads(Path(fixture).read_text()) if fixture else [
            (frame / 25, (frame + 10) / 25) for frame in range(0,190,10)]
        chapter_items = [dict(start=start,end=end,summary=f"测试场景 {index + 1}")
                         for index,(start,end) in enumerate(boundaries)]
        if fixture:
            media = tmp_path / "timeline-reference.mp4"
            data.update(media=media.name,duration=math.ceil(boundaries[-1][1]))
            subprocess.run(
                ["ffmpeg","-loglevel","error","-f","lavfi","-i","color=size=96x56:rate=1",
                 "-t",str(data["duration"]),"-c:v","libx264","-movflags","faststart",str(media)],
                check=True,
            )
        page.set_viewport_size({"width": 1500, "height": 920})
        page.reload()
        page.wait_for_function("sourceMedia.readyState >= 2 && docRange.sceneRail?.scenes.length === 19")
        assert page.locator("#mediaChapters").is_hidden()
        assert page.locator(".sceneTimeLabel").inner_text() == "时间码"
        assert page.evaluate("""() => {
            const rail = docRange.sceneRail, key = rail.storageKey;
            d.revision++;
            rail.paint();
            return rail.storageKey === key;
        }""")
        card = page.locator("#sceneAnalysisCard")
        assert card.is_visible()
        assert not card.evaluate("(element) => element.open")
        assert card.locator("summary").inner_text().startswith("场景分析")
        page.locator(".sceneSwitch").click()
        assert card.locator(".sceneCardItem").count() == 19
        assert page.evaluate("""(ranges) => {
            const rail = docRange.sceneRail;
            return rail.scenes.every((scene, index) => {
                const block = rail.blocks.get(scene);
                const row = rail.sceneRows.get(scene);
                const ink = getComputedStyle(block.firstElementChild).color;
                return scene.a === Math.round(ranges[index][0]*25) &&
                    block.dataset.tone === row.dataset.tone &&
                    getComputedStyle(block).backgroundColor === getComputedStyle(row).backgroundColor &&
                    ink === getComputedStyle(row).color;
            });
        }""", boundaries)
        review_rows = card.locator(".sceneCardItem")
        review_rows.nth(15).click()
        page.wait_for_function("at=>Math.abs(sourceMedia.currentTime - at) < 0.041", arg=boundaries[15][0])
        assert review_rows.nth(15).get_attribute("aria-current") == "true"
        assert card.locator("#sceneAnalysisItems").evaluate("element => element.scrollTop") > 0
        page.locator(".sceneSwitch").click()
        assert "测试场景 16" in card.locator("summary").inner_text()
        if fixture:
            page.evaluate("at=>docRange.zoomAt(1600,at,.5)", round(boundaries[15][0]*25))
            page.locator(".sceneName").nth(15).click()
            page.wait_for_function("at=>Math.abs(sourceMedia.currentTime - at) < 0.041", arg=boundaries[15][0])
            page.evaluate("at=>gotoFrame(at)", round(boundaries[4][1]*25)-3)
        else:
            page.evaluate("docRange.zoomAt(200, 100, .5)")
            page.locator(".sceneName").nth(4).click()
            page.wait_for_function("Math.abs(sourceMedia.currentTime - 1.6) < 0.04")
        page.locator("#play").click()
        page.wait_for_function("at=>docRange.sceneRail.current?.a >= at", arg=round(boundaries[5][0]*25))
        assert "测试场景 5" not in card.locator("summary").inner_text()
        browser.close()
