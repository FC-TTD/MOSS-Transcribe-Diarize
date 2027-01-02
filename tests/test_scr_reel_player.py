"""Chrome smoke test with silent synthetic video and a fixture-only page origin."""

from pathlib import Path
from urllib.parse import urlparse
import shutil
import subprocess
import pytest


def test_local_reels_and_one_click_delivery(tmp_path):
    sync_playwright = pytest.importorskip("playwright.sync_api").sync_playwright
    if not shutil.which("ffmpeg") or not (
        shutil.which("google-chrome")
        or Path("/Applications/Google Chrome.app").exists()
    ):
        pytest.skip("Needs Chrome and ffmpeg")
    scr = Path(__file__).resolve().parents[1] / "dialogue_cue" / "site"
    trial = scr / "trial21412"
    D = tmp_path
    (D / "clocks").mkdir()
    for i in range(1, 13):
        first = f"{i - 1:02}:59:{50 - i:02}:{i:02}"
        timecode = [] if i == 3 else ["-timecode", first]
        subprocess.run(
            [
                "ffmpeg",
                "-loglevel",
                "error",
                "-f",
                "lavfi",
                "-i",
                "color=c=teal:size=240x130:rate=25",
                "-t",
                str(13 + i),
                "-c:v",
                "libx264",
                "-preset",
                "ultrafast",
                "-pix_fmt",
                "yuv420p",
                *timecode,
                str(D / f"clocks/R{i}.mp4"),
            ],
            check=True,
        )
    rows = [
        dict(
            cue_id=f"line-{n}",
            role="示例角色",
            status="ready",
            line=n - 1,
            a=0,
            b=5,
            corrected_text=f"第{n}本台词",
            **{"in": f"{n:02}:00:00:12", "out": f"{n:02}:00:01:12"},
        )
        for n in range(1, 13)
    ]
    data = dict(
        id="a" * 32,
        kind="document",
        title="合本测试",
        revision=3,
        origin="01:00:00:00",
        rate="25",
        pace=5,
        timing="auto",
        scr_director_confirmation=True,
        scr_account="test",
        scr_role="editor",
        scr_delivery=dict(project="mock"),
        open_frame=None,
        segments=[],
        rows=rows,
        lines=[r["corrected_text"] for r in rows],
        intervals=[[90000 * i + 12, 90000 * i + 37] for i in range(12)],
    )
    posts = []

    def route(r):
        path = urlparse(r.request.url).path.split("/")[-1]
        if path == "document":
            return r.fulfill(
                content_type="text/html",
                body=(trial / "document.html")
                .read_text()
                .replace(
                    '<template id="scrCastPlaceholder"></template>',
                    (scr / "scr-cast-panel.html").read_text(),
                )
                .replace(
                    "<title>", '<meta name="ttd-scr-workspace" content="1"><title>'
                ),
            )
        if not path and "embed=notify" in r.request.url:
            return r.fulfill(content_type="text/html", body=(
                '<button onclick="parent.postMessage(\'scr-notify-close\',location.origin)">关闭</button>'
                '<script>parent.postMessage("scr-notify-ready",location.origin)</script>'
            ))
        if path == "rec-receipt":
            return r.fulfill(json=dict(project="mock",submitted=3,adopted=3,
                adoption=dict(version=3,name="录音乙",at=1797312000)) if posts else dict(project="mock"))
        if path == "projects":
            return r.fulfill(json=dict(projects=[
                dict(id="mock", parent_id="series", name="第 1 集", ready=True, job="a"*32),
                dict(id="next", parent_id="series", name="第 2 集", ready=True, job="c"*32),
                dict(id="elsewhere", parent_id="another", name="其他剧集", ready=True, job="b"*32),
            ]))
        if path == "workspace":
            result = dict(data, id="c"*32, title="另一集台本",
                          scr_delivery=dict(project="next")) if "/"+("c"*32)+"/" in r.request.url else data
            return r.fulfill(json=result)
        if path == "submissions" and r.request.method == "POST":
            posts.append(r.request.post_data_json)
            return r.fulfill(
                json=dict(revision=3, delivery=dict(project="mock", submitted=3))
            )
        if path.endswith((".js", ".css")) and (scr / path).is_file():
            return r.fulfill(path=(trial / path) if (trial / path).is_file() else scr / path)
        return r.fulfill(
            json=dict(
                scope=dict(
                    project="mock", rate="25", origin="01:00:00:00", director=True
                ),
                notes={},
                items=[],
                versions=[],
                rows=[],
            )
        )

    with sync_playwright() as p:
        b = p.chromium.launch(
            channel="chrome",
            headless=True,
            args=["--autoplay-policy=no-user-gesture-required"],
        )
        page = b.new_page(viewport=dict(width=1300, height=900))
        page.set_default_timeout(10000)
        errors = []
        page.on("pageerror", lambda e: errors.append(str(e)) or print("ERROR", e))
        page.route("**/*", route)
        page.goto("http://fixture.test/document?panel=media#" + "a" * 32)
        assert page.locator("#sourceHeader button, #sourceHeader a").count() == 0
        page.evaluate("if(!qcImportDialog.open)openReviewTools()")
        for n in (5, 12):
            page.locator("#qcVideoFile").set_input_files(
                [str(D / f"clocks/R{i}.mp4") for i in range(n, 0, -1)]
            )
            page.wait_for_function(
                f"document.querySelectorAll('#qcReelStarts input').length==={n}"
            )
            assert page.evaluate("qcAssets.video===null")
            assert (
                page.locator("#qcReelStarts input").nth(1).input_value()
                == "01:59:48:02"
            )
            page.locator("#qcReelStarts input").nth(2).fill("02:59:47:03")
            page.wait_for_function(
                f"qcAssets.video?.items?.length==={n} && qcSeek===null"
            )
            for reel in range(n, 0, -1):
                if page.locator("#qcImportDialog").is_visible():
                    page.locator("#closeQC").click()
                page.locator(f'mark[data-cue-index="{reel - 1}"]').first.click()

                page.wait_for_function(
                    f"qcSeek===null&&media.readyState>=2&&qcAssets.video.number==={reel}&&!media.seeking"
                )
                assert page.evaluate("stamp(now())") == f"{reel:02}:00:00:12", (
                    page.evaluate("[now(),stamp(now()),media.currentTime,media.src]")
                )
                assert (
                    abs(
                        page.evaluate("media.currentTime")
                        - (10 + reel + (12 - reel) / 25)
                    )
                    < 0.022
                )
            page.evaluate("if(!qcImportDialog.open)openReviewTools()")
            page.screenshot(path=D / f"play{n}.png")
            page.set_viewport_size(dict(width=390, height=820))
            page.screenshot(path=D / f"narrow{n}.png")
            assert page.locator("#qcImportDialog").evaluate(
                "(x)=>x.scrollWidth<=x.clientWidth+1"
            )
            page.set_viewport_size(dict(width=1300, height=900))
            page.locator("#qcReelStarts input").nth(1).fill("00:59:49:01")
            assert page.evaluate("qcAssets.video===null")
            page.locator("#qcReelStarts input").nth(1).fill("01:59:48:25")
            assert page.evaluate("qcAssets.video===null")
            page.locator("#qcReelStarts input").nth(1).fill("01:59:49:02")
            page.locator("#qcReelStarts input").nth(1).press("Tab")
            page.locator("#closeQC").click()
            page.evaluate("gotoFrame(90012)")
            page.wait_for_function("qcSeek===null && !media.seeking")
            assert abs(page.evaluate("media.currentTime") - 11.4) < 0.022
            page.evaluate("if(!qcImportDialog.open)openReviewTools()")

        page.locator("#closeQC").click()
        page.evaluate("gotoFrame(74);run()")
        page.wait_for_function(
            "qcAssets.video.number===2&&qcSeek===null&&!media.paused"
        )
        # Exercise a real pointer seek while video is rolling, and again while stopped.
        axis = page.locator("#docRange .rangeAxis")
        axis.wait_for(timeout=2500)
        page.evaluate("gotoFrame(90005);run()")
        page.wait_for_function("qcSeek===null && !media.paused")
        page.evaluate("window.unexpectedPauses=0;media.addEventListener('pause',()=>window.unexpectedPauses++)")
        for fraction in (.65,.42,.57):
            axis.click(position={"x":axis.bounding_box()["width"]*fraction,"y":5})
            page.wait_for_function("!media.paused && !media.seeking",timeout=3000)
            t = page.evaluate("media.currentTime")
            page.wait_for_function("t=>media.currentTime>t+.04",arg=t,timeout=2000)
        assert page.evaluate("window.unexpectedPauses") == 0
        page.wait_for_function("anchor!==null && !media.paused && !media.seeking",timeout=3000)
        page.evaluate("pause()")
        axis.click(position={"x":axis.bounding_box()["width"]*.55,"y":5})
        assert page.evaluate("anchor===null && media.paused")
        page.evaluate("openRecordingExport()")
        page.locator("#submitEdition").wait_for()
        page.locator("input[value=work_note]:visible").first.check()
        for w in (1300, 420):
            page.set_viewport_size(dict(width=w, height=850))
            page.screenshot(path=D / f"scr{w}.png")
        assert page.locator("#confirmRecording").count() == 0
        page.evaluate("""()=>{
         window.backupRequest=request;
         request=async(path,opts)=>{
          if(!path.endsWith('/submissions'))return backupRequest(path,opts);
          await new Promise(resolve=>window.allowFailure=resolve);
          throw Object.assign(Error('版本已更新'),{status:409});
         }
        }""")
        page.locator("#submitEdition").click()
        page.wait_for_function("!!window.allowFailure")
        assert page.locator("#submitEdition").is_disabled()
        assert "正在保存" in page.locator("#recordingExportStatus").inner_text()
        page.evaluate("allowFailure()")
        page.wait_for_function("recordingExportStatus.textContent.includes('提交失败')")
        assert "版本已更新" in page.locator("#recordingExportStatus").inner_text()
        page.evaluate("request=backupRequest")
        page.locator("#submitEdition").click()
        page.wait_for_function("d.submitted_revision===3")
        assert len(posts) == 1 and posts[0]["share_work_notes"]
        assert "已送达 REC" in page.locator("#recordingExportStatus").inner_text()
        for w in (1300,420):
            page.set_viewport_size(dict(width=w,height=850))
            assert page.locator("#recordingExportStatus").evaluate("el=>getComputedStyle(el).display===`block`&&el.scrollWidth<=el.clientWidth+1")
            page.screenshot(path=D / f"receipt{w}.png")
        page.wait_for_function("document.getElementById('scrDeliveryStatus').textContent.includes('录音乙')", timeout=8500)
        assert "已采纳 v3" in page.locator("#recordingExportStatus").inner_text()
        assert len(posts)==1
        for width in (420,1300):
            page.set_viewport_size(dict(width=width,height=850))
            page.screenshot(path=D / f"adopted{width}.png")
        # An assigned list uses the same reel clock inputs and can switch without reimporting.
        def assigned(r):
            path = urlparse(r.request.url).path.split("/")[-1]
            if path == "shared-media":
                return r.fulfill(json={"choices": [
                    dict(kind="video", name=f"R{i}.mp4", origin=f"0{i}:00:00:00",
                         clockLabel="25 fps", reel=i, available=True, id=str(i))
                    for i in (2, 1)]})
            if path == "reel-video":
                from urllib.parse import parse_qs
                i = int(parse_qs(urlparse(r.request.url).query)["asset"][0])
                return r.fulfill(path=D / f"clocks/R{i}.mp4")
            return route(r)

        page.route("**/*", assigned)
        page.goto("http://fixture.test/document?panel=media#" + "a" * 32)
        second = page.locator("#qcReelStarts input").nth(1)
        second.wait_for()
        second.fill("02000012")
        second.press("Tab")
        page.locator("#closeQC").click()
        page.reload()
        page.locator("#mediaMenuToggle").click()
        page.locator("#mediaEpisodeTree").get_by_role("button",name="R2 · R2.mp4",exact=False).click()
        page.wait_for_function("qcSeek===null && stamp(now())==='02:00:00:12'")
        assert page.locator('#qcSourceChoice input[value="original"]').is_checked()
        assert page.locator("#sourceHeader button,#sourceHeader a").count() == 0
        page.locator("#mediaMenuToggle").click()
        for scheme, width in (("light", 1360), ("dark", 390)):
            page.emulate_media(color_scheme=scheme)
            page.set_viewport_size(dict(width=width, height=900))
            assert page.locator("#mediaMenuName").inner_text() == "R2.mp4"
            assert page.locator("#mediaEpisodeTree button[aria-current=true]").inner_text().startswith("R2 · R2.mp4")
            assert page.locator("#qcImportDialog").is_hidden()
            assert page.locator("#mediaFileMenu").evaluate("el=>{const r=el.getBoundingClientRect();return r.left>=0&&r.right<=innerWidth&&r.bottom<=innerHeight}")
            assert page.locator("#mediaSettingsEntry").is_visible()
            page.screenshot(path=D / f"playlist-{scheme}.png")
        assert page.locator("#mediaEpisodeTree summary").all_text_contents() == ["第 1 集", "第 2 集"]
        page.locator("#mediaEpisodeTree summary").last.click()
        second_episode=page.locator("#mediaEpisodeTree details").last
        second_episode.get_by_role("button",name="R2 · R2.mp4",exact=False).wait_for()
        page.keyboard.press("Escape")
        page.locator("#mediaFileMenu").wait_for(state="hidden")
        page.locator("#mediaMenuToggle").click()
        page.locator("#mediaSettingsEntry").click()
        assert page.locator("#qcImportDialog #qcReviewFiles").is_visible()
        assert page.locator("#openProjectMaterials").get_attribute("href")=="./?task=mock&panel=material-settings"
        menu_writes = []
        page.on("request",lambda req:menu_writes.append(req.url) if req.method!="GET" else None)
        alias = D/"R2-local.mp4"
        shutil.copyfile(D/"clocks/R2.mp4",alias)
        page.locator("#menuMediaFile").set_input_files(str(alias))
        page.locator("#mediaMenuStatus").filter(has_text="未上传").wait_for()
        page.wait_for_function("media.src.startsWith('blob:') && !media.seeking")
        assert page.evaluate("stamp(now())") == "02:00:00:12"
        assert page.locator("#mediaMenuName").inner_text() == "R2-local.mp4"
        assert page.locator("#qcVideoSource").is_checked()
        page.locator("#restoreMenuMedia").click()
        page.wait_for_function("media.src.includes('reel-video?asset=2') && !media.seeking")
        assert page.evaluate("stamp(now())") == "02:00:00:12"
        assert not menu_writes
        page.locator("#qcImportDialog").press("Escape")
        assert page.locator("#mediaMenuToggle").evaluate("el=>el===document.activeElement")
        page.locator("#mediaMenuToggle").click()
        if second_episode.get_attribute("open") is None:
            second_episode.locator("summary").click()
        second_episode.get_by_role("button",name="R2 · R2.mp4",exact=False).click()
        page.wait_for_url("**/document?reel=2#"+ "c"*32)
        page.wait_for_function("key==='c'.repeat(32)&&media.readyState>=2&&stamp(now())==='02:00:00:00'")
        assert page.locator("#name").inner_text()=="另一集台本"
        page.goto("http://fixture.test/document#"+"a"*32)
        assert page.locator('#scrNotify').is_visible()
        workspace_url = page.url
        page.locator('#scrNotify').click()
        assert page.get_by_role('dialog',name='通知协作').is_visible()
        assert page.locator('#scrNotifyFrame').get_attribute('src')=='http://fixture.test/?task=mock&panel=notify&embed=notify'
        assert page.url==workspace_url
        page.frame_locator('#scrNotifyFrame').get_by_role('button',name='关闭').click()
        page.get_by_role('dialog',name='通知协作').wait_for(state='hidden')
        assert page.locator('#scrNotify').evaluate('e=>e===document.activeElement')
        # A watermarked local encode uses the project clock even if its own
        # name, length and embedded first frame differ. No server write.
        data.update(media="server-master.mov",duration=200)
        watermark=D/"导演水印版-仅审阅.mp4"
        shutil.copyfile(D/"clocks/R2.mp4",watermark)
        writes=[]
        page.on("request",lambda req:writes.append(req.url) if req.method!="GET" else None)
        page.goto("http://fixture.test/document?panel=local#"+"a"*32)
        page.locator("#qcImportDialog").wait_for(state="visible")
        page.locator("#qcVideoFile").set_input_files(str(watermark))
        page.wait_for_function("qcAssets.video?.items?.length===1 && qcKind==='video'")
        assert page.locator("#qcReelStarts input").input_value()=="01:00:00:00"
        assert "时长" in page.locator("#qcVideoError").inner_text()
        assert page.evaluate("d.media==='server-master.mov' && media.src.startsWith('blob:')")
        assert not writes
        for w in [1360,390]:
            page.set_viewport_size(dict(width=w,height=870))
            page.locator('#qcImportDialog').screenshot(path=D/f'local-{w}.png')
        page.evaluate('media.play()')
        page.wait_for_function("media.currentTime>0 && !media.paused")
        local_length=page.evaluate('()=>{media.pause();return media.duration}')
        page.locator('#resetVideo').click()
        assert page.evaluate("!qcAssets.video && d.media==='server-master.mov'")
        data['duration']=local_length
        page.reload()
        page.locator('#qcImportDialog').wait_for(state='visible')
        page.locator('#qcVideoFile').set_input_files(str(watermark))
        page.locator('#qcVideoError').filter(has_text='项目原片不变').wait_for()
        assert page.locator('#qcReelStarts input').input_value()=='01:00:00:00'
        assert not writes
        page.locator('#qcImportDialog').screenshot(path=D/'local-equal.png')
        page.locator("#closeQC").click()
        page.set_viewport_size(dict(width=1300, height=900))
        page.evaluate("switchView('source')")
        page.wait_for_function("media.readyState>=2 && !media.seeking")
        page.evaluate("d.rows[0].source=0")
        assert page.evaluate("reviewOpen && hasPlayback()")
        page.evaluate("previewDialogue(d.rows[0].source, 720, 620, document.getElementById('play'))")
        popup = page.locator(".cue-video-popover")
        popup.wait_for()
        assert popup.evaluate("e => getComputedStyle(e).outlineColor") == "rgb(27, 81, 71)"
        assert popup.bounding_box()["y"] + popup.bounding_box()["height"] < 620
        popup.wait_for(state="detached")
        del data['media'],data['duration']
        # Without video SCR uses its own paper and inline annotations instead of the iframe.
        page.unroute("**/*", assigned)
        page.goto("about:blank")
        data["intervals"][1] = None
        data["timing"] = "tap"
        page.goto("http://fixture.test/document#" + "a" * 32)
        for scheme, width in (("dark", 1420), ("light", 390)):
            page.emulate_media(color_scheme=scheme)
            page.set_viewport_size(dict(width=width, height=900))
            for selector in ("#scrOriginalPage mark.scrOriginalPending", "#scrOriginalPage mark.scrOriginalMatched", "#scrReviewDetail strong"):
                node = page.locator(selector).first
                node.wait_for(state="visible")
                assert node.evaluate("el=>getComputedStyle(el).color") == "rgb(32, 54, 46)"
            page.screenshot(path=D / f"paper-{scheme}.png")
        # Synthetic slow writes must not disable the range or replay the same cue twice.
        result = page.evaluate("""async()=>{
          const original=request, writes=[];
          const first=document.createElement('button'),second=document.createElement('button');
          let unlock;const delayed=new Promise(resolve=>unlock=resolve);
          d.rows[0].source=0;d.rows[1].source=1;d.rows[1].status="review";
          request=async(path,options)=>{
            if(options?.method!=='PATCH')return original(path,options);
            const body=JSON.parse(options.body);
            writes.push([body.action,body.cue_id,body.revision]);
            await delayed;
            return {json:async()=>({revision:body.revision+1,cue_id:body.cue_id})};
          };
          const prev=hasMedia;hasMedia=()=>true;
          const initial=d.revision;
          const job=queueTimeline(0,first,true);
          queueTimeline(0,first,true);
          queueTimeline(1,second,false);
          hasMedia=prev;
          const immediate=first.disabled&&second.disabled&&!$('docRange').inert;
          await new Promise(resolve=>setTimeout(resolve,100));
          const pending=writes.length;
          unlock();await job;request=original;
          return {immediate,pending,writes,initial};
        }""")
        assert result["immediate"] and result["pending"]==1, result
        assert result["writes"]==[["foreign_review","line-1",result["initial"]],
                                   ["accept_match","line-2",result["initial"]+1]]
        page.locator("#mediaMenuToggle").click()
        page.locator("#mediaEpisodeTree").get_by_text("第 2 集",exact=True).click()
        page.locator("#mediaEpisodeTree").get_by_role("button",name="打开第 2 集",exact=True).click()
        page.locator("#name").filter(has_text="另一集台本").wait_for()
        assert page.evaluate("key") == "c"*32
        assert not errors, errors
