"""Long clips workflows, from choosing a source to reviewing a changed render."""
import re

from .ui import B, UI, expect
from . import fixtures as FX, measure as M
from osad import longclips


class ManualLong(UI):
    def clips(self):
        self.wait_saved("#lcSave")
        return longclips.load(B.PROJ)["clips"]

    def open_source(self):
        self.card("v_a.mov").get_by_role("button", name="Long clip", exact=True).click()
        expect(self.page.locator("#lcTlInfo")).to_contain_text("4.0 s kept of 4.0 s")
        expect(self.page.locator("#lcMsg")).to_be_hidden()

    def field(self, section, label):
        return self.page.locator(f'#lcInsp .lc-sec:has(h4:text-is("{section}")) '
                                 f'.lc-row:has(label:text-is("{label}")) input')

    def test_long_pick_switch_and_reopen(self):
        page = self.page
        self.key("l")
        page.locator("#lcAdd2").click()
        # All synthetic videos are shorter than the initial 20-second filter.
        expect(page.locator("#lcCands")).to_contain_text("No clips this long")
        page.locator('#lcMin [data-min="0"]').click()
        page.locator('#lcCands [title="h_b.mov"]').click()
        expect(page.locator("#lcAddModal")).to_be_hidden()
        expect(page.locator("#lcInsp")).to_contain_text("Source: h_b.mov")
        expect(page.locator("#lcMsg")).to_be_hidden()
        page.locator("#lcStage").hover()
        page.mouse.wheel(0, -100)
        zoom = self.field("Framing", "Zoom")
        expect(zoom).to_have_value("1.03")
        picture = page.locator("#lcVideo")
        cropped = picture.bounding_box()["width"]
        whole = page.locator("#lcInsp .toggle", has_text="Whole frame")
        whole.click()
        self.assertAlmostEqual(picture.bounding_box()["width"], page.locator("#lcStage").bounding_box()["width"],
                               delta=1)
        whole.click()
        self.assertEqual(picture.bounding_box()["width"], cropped)
        page.locator("#lcName").fill("Toast")
        page.locator("#lcAdd").click()
        page.locator('#lcCands [title="rot270_c.mov"]').click()
        expect(page.locator("#lcTlInfo")).to_contain_text("2.0 s kept")
        expect(page.locator("#lcMsg")).to_be_hidden()
        first, second = self.clips()
        self.assertEqual((first["source"], first["name"], first["crop"]["zoom"]), ("h_b.mov", "Toast", 1.03))
        self.assertNotIn("fit", first)
        self.assertEqual((second["source"], second["frames"]), ("rot270_c.mov", 60))

        page.locator("#lcItems .lc-item", has_text="Toast").click()
        expect(page.locator("#lcName")).to_have_value("Toast")
        expect(zoom).to_have_value("1.03")
        expect(page.locator("#lcMsg")).to_be_hidden()
        self.key("Escape")
        self.card("rot270_c.mov").get_by_role("button", name="Open its long clip").click()
        expect(page.locator("#lcItems .on")).to_have_attribute("data-id", second["id"])
        expect(page.locator("#lcInsp")).to_contain_text("Source: rot270_c.mov")
        expect(page.locator("#lcItems .lc-item")).to_have_count(2)
        self.assertEqual(self.clips(), [first, second])

    def test_long_transport_trim_and_drag_effects(self):
        self.open_source()
        page = self.page
        video = page.locator("#lcVideo")
        strip = page.locator("#lcStrip")
        width = strip.bounding_box()["width"]

        def frame(index):
            page.wait_for_function("""f => {
                const v = document.querySelector('#lcVideo');
                return v.paused && !v.seeking && v.readyState >= 2 && Math.floor(v.currentTime * 30) === f;
            }""", arg=index)

        def seek(index):
            # Whole clip shows the entire four-second source.
            strip.click(position={"x": width * index / 120, "y": 18})
            frame(index)

        def drag(selector, frames):
            handle = page.locator(selector)
            handle.hover()
            box = handle.bounding_box()
            page.mouse.down()
            page.mouse.move(box["x"] + box["width"] / 2 + width * frames / 120, box["y"] + box["height"] / 2)
            page.mouse.up()

        page.locator('#lcView [data-view="all"]').click()
        seek(90)
        self.key("ArrowLeft")
        frame(89)
        self.key("Shift+ArrowLeft")
        frame(59)
        for step, target in [(30, 89), (1, 90), (-1, 89), (-30, 59)]:
            page.locator(f'#lc [data-step="{step}"]').click()
            frame(target)
        seek(30)
        page.locator("#lcSetIn").click()
        seek(89)
        page.locator("#lcSetOut").click()
        info = page.locator("#lcTlInfo")
        expect(info).to_contain_text("from 1.0 s to 3.0 s")
        page.locator('#lcView [data-view="trim"]').click()
        bar = page.locator("#lcBarPic")
        self.assertAlmostEqual(bar.bounding_box()["width"] / width, 2 / 3, delta=0.01)
        self.key("Home")
        frame(30)
        self.key("m")
        expect(video).to_have_js_property("muted", True)
        page.locator("#lcMute").click()
        expect(video).to_have_js_property("muted", False)
        self.key("Space")
        page.wait_for_function("""() => {
            const v = document.querySelector('#lcVideo');
            return !v.paused && v.currentTime > 1.1;
        }""")
        page.locator("#lcPlay").click()
        expect(video).to_have_js_property("paused", True)
        page.locator('#lcView [data-view="all"]').click()
        self.assertAlmostEqual(bar.bounding_box()["width"] / width, 0.5, delta=0.01)
        drag("#lcTrimR", -6)
        frame(83)
        expect(info).to_contain_text("to 2.8 s")
        self.key("Meta+z")
        expect(info).to_contain_text("to 3.0 s")
        self.key("Meta+Shift+z")
        expect(info).to_contain_text("to 2.8 s")

        seek(60)
        page.locator("#lcSetFade").click()
        expect(self.field("Picture", "Starts")).to_have_value("1")
        seek(45)
        page.locator("#lcSetTitle").click()
        expect(self.field("Title", "Appears")).to_have_value("0.5")
        self.field("Picture", "Fade in").fill("0.2")
        self.key("Enter")
        drag("#lcBarFin .lc-grip", 3)
        drag("#lcBarFout", -6)
        drag("#lcBarFout .lc-grip", -9)
        # Give the title a finite end, then move both endpoints together.
        drag("#lcBarTtl .lc-grip", -12)
        drag("#lcBarTtl", 3)
        drag("#lcKnobAin", 6)
        drag("#lcKnobAout", -12)
        expect(self.field("Title", "Disappears")).to_have_value("1.5")
        expect(page.locator("#lcBarBlk")).to_be_visible()
        clip, = self.clips()
        self.assertEqual((clip["inFrame"], clip["frames"]), (30, 54))
        self.assertEqual((clip["fadeIn"], clip["fadeOut"]), (9, {"start": 54, "frames": 15}))
        self.assertEqual((clip["title"]["start"], clip["title"]["end"]), (48, 75))
        self.assertEqual((clip["audioFadeIn"], clip["audioFadeOut"]), (6, 12))

    def test_long_inspector_seconds_title_and_sound(self):
        self.open_source()
        page = self.page
        info = page.locator("#lcTlInfo")

        def number(section, label, seconds, key="Enter"):
            field = self.field(section, label)
            field.fill(str(seconds))
            self.key(key)
            expect(field).not_to_be_focused()

        start = self.field("Trim", "Starts at")
        start.fill("0.5")
        expect(info).to_contain_text("4.0 s kept")
        self.key("Enter")
        expect(start).not_to_be_focused()
        expect(info).to_contain_text("from 0.5 s")
        number("Trim", "Ends at", 3.5, "Tab")
        expect(info).to_contain_text("to 3.5 s")
        number("Trim", "Length", 2.8)
        expect(info).to_contain_text("to 3.3 s")
        number("Picture", "Fade in", 0.4)
        page.locator("#lcInsp .toggle", has_text="Fade to black").click()
        number("Picture", "Starts", 1.9)
        number("Picture", "Lasts", 0.6)
        page.locator("#lcInsp h4 .toggle").click()
        page.get_by_placeholder("Title text").fill("First snow\nJanuary")
        number("Title", "Appears", 0.3)
        number("Title", "Fades in over", 0.2)
        page.locator("#lcInsp .toggle", has_text="Stays until the end").click()
        number("Title", "Disappears", 2.1, "Tab")
        expect(self.field("Title", "Size")).to_be_focused()
        self.key("ArrowRight")
        self.key("Tab")
        expect(self.field("Title", "Height")).to_be_focused()
        self.key("ArrowLeft")
        page.locator("#lcInsp .toggle", has_text="Soft shadow").click()
        number("Sound", "Fade in", 0.7, "Shift+Tab")
        expect(page.get_by_role("button", name="0 dB", exact=True)).to_be_focused()
        self.key("Shift+Tab")
        expect(self.field("Sound", "Volume")).to_be_focused()
        self.key("ArrowLeft")
        number("Sound", "Fade out", 0.9)
        page.locator('#lcInsp [aria-label="Label"]').fill("Snow day")
        expect(page.locator("#lcBarTtl")).to_have_text("First snow January")
        expect(page.locator("#lcLabel")).to_be_visible()
        expect(page.locator("#lcTitleImg")).to_have_attribute("src", re.compile(r"size=242&y=0\.34&shadow=0"))
        clip, = self.clips()
        self.assertEqual((clip["inFrame"], clip["frames"]), (15, 84))
        self.assertEqual((clip["fadeIn"], clip["fadeOut"]), (12, {"start": 72, "frames": 18}))
        self.assertEqual(clip["title"], {"text": "First snow\nJanuary", "start": 24, "end": 78,
                                         "fade": 6, "size": 242, "y": 0.34, "shadow": False})
        self.assertEqual((clip["gain"], clip["audioFadeIn"], clip["audioFadeOut"]), (-0.5, 21, 27))
        self.assertEqual(clip["label"], "Snow day")

    def test_long_render_again_and_play_stale_file(self):
        self.open_source()
        page = self.page
        clip_id = page.locator("#lcItems .on").get_attribute("data-id")
        endpoint = f"{self.url}/api/p/{B.PID}/longclips/{clip_id}/render"
        length = self.field("Trim", "Length")
        length.fill("0.5")
        self.key("Enter")
        # Keep the first progress check pending while we change the trim and resubmit.
        # The UI stays busy regardless of how fast the encoder is on this machine.
        pending = []
        page.route(endpoint, lambda r: pending.append(r) if r.request.method == "GET" and not pending
                   else r.continue_())
        render = page.locator("#lcRender")
        with page.expect_request(lambda r: r.url == endpoint and r.method == "GET"):
            render.click()
        try:
            expect(page.locator("#rmProgress")).to_be_visible()
            self.assertEqual(self.clips()[0]["frames"], 15)
            self.key("Escape")
            length.fill("0.3")
            self.key("Enter")
            with page.expect_response(lambda r: r.url == endpoint and r.request.method == "POST") as again:
                render.click()
            self.assertTrue(again.value.ok)
            self.assertEqual(self.clips()[0]["frames"], 9)
        finally:
            pending[0].continue_()
        expect(page.locator("#rmFoot")).to_contain_text("Rendered 0.3 s", timeout=60000)
        status = page.locator("#lcRState")
        expect(status).to_have_text("Rendered ✓")
        decoded = M.frame_codes(longclips.out_path(B.PROJ, clip_id))
        self.assertEqual([code for code, _ in decoded], FX.pick_codes(B.FXS["v_a.mov"], 0, 9))
        self.key("Escape")
        length.fill("0.2")
        self.key("Enter")
        expect(status).to_have_text("Changed since the last render")
        self.assertEqual(self.clips()[0]["frames"], 6)
        movie = page.locator("#renderVideo")
        old = movie.get_attribute("src")
        page.locator("#lcPlayRender").click()
        expect(movie).to_be_visible()
        expect(movie).to_have_attribute("src", re.compile(rf"/p/{B.PID}/renders/clips/{clip_id}\.mp4\?"))
        self.assertNotEqual(movie.get_attribute("src"), old)
        page.wait_for_function("""() => {
            const v = document.querySelector('#renderVideo');
            return v.currentTime > 0.05 && Math.abs(v.duration - 0.3) < 0.05;
        }""")
