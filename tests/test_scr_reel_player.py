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
        if path == "workspace":
            return r.fulfill(json=data)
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
        page.evaluate("pause();openRecordingExport()")
        page.locator("#submitEdition").wait_for()
        page.locator("input[value=work_note]:visible").first.check()
        for w in (1300, 420):
            page.set_viewport_size(dict(width=w, height=850))
            page.screenshot(path=D / f"scr{w}.png")
        assert page.locator("#confirmRecording").count() == 0
        page.locator("#submitEdition").click()
        page.wait_for_function("d.submitted_revision===3")
        assert len(posts) == 1 and posts[0]["share_work_notes"]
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
        page.locator("#reelPlaylist").select_option("1")
        page.wait_for_function("qcSeek===null && stamp(now())==='02:00:00:12'")
        assert page.locator("#sourceHeader button,#sourceHeader a").count() == 0
        # Transparent native selector spans both the disclosure and the whole filename.
        for scheme, width in (("light", 1360), ("dark", 390)):
            page.emulate_media(color_scheme=scheme)
            page.set_viewport_size(dict(width=width, height=900))
            page.wait_for_function("reelText.textContent.startsWith('R2')")
            assert page.locator("#reelLine").evaluate("""el=>{
                const box=el.getBoundingClientRect(), pick=el.querySelector('select');
                return box.width>30 && box.right<=innerWidth && getComputedStyle(pick).opacity==='0'
                  && [3, box.width/2, box.width-2].every(x=>document.elementFromPoint(box.x+x,box.y+box.height/2)===pick)
            }""")
            page.screenshot(path=D / f"playlist-{scheme}.png")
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
        assert not errors, errors
