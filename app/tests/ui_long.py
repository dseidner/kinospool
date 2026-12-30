"""Edit a long clip in source frames, then check the saved clip and rendered frames."""
from .ui import B, UI, expect
from . import fixtures as FX, measure as M
from osad import longclips, year


class LongClips(UI):
    def open_clip(self):
        self.card("v_a.mov").get_by_role("button", name="Long clip", exact=True).click()
        expect(self.page.locator("#lcTlInfo")).to_contain_text("4.0 s kept of 4.0 s")
        expect(self.page.locator("#lcMsg"), "Long clip preview should load").to_be_hidden()

    def test_trim_past_title_and_fade_then_back(self):
        self.open_clip()
        self.key("Shift+ArrowRight")
        self.key("Shift+ArrowRight")
        self.key("t")
        title = self.page.get_by_placeholder("Title text")
        title.fill("Under the stars")
        self.key("Escape")  # Leave the title field.
        self.key("Shift+ArrowRight")
        self.key("f")
        expect(self.page.locator("#lcBarFout")).to_be_visible()
        expect(self.page.locator("#lcBarTtl")).to_have_text("Under the stars")

        # Move the start beyond both effects, then back to one second in the same drag.
        lanes = self.page.locator("#lcLanes").bounding_box()
        handle = self.page.locator("#lcTrimL")
        handle.hover(position={"x": 8, "y": 15})
        x = handle.bounding_box()["x"] + 8
        self.page.mouse.down()
        self.page.mouse.move(x + lanes["width"] * 0.9, lanes["y"] + 15)
        expect(self.page.locator("#lcTlInfo")).to_contain_text("0.4 s kept")
        self.page.mouse.move(x + lanes["width"] / 4, lanes["y"] + 15)
        self.page.mouse.up()

        expect(self.page.locator("#lcSave")).to_have_attribute("data-state", "saved")
        clip, = longclips.load(B.PROJ)["clips"]
        self.assertEqual((clip["inFrame"], clip["frames"]), (30, 90), "Trim should keep seconds 1 through 4")
        self.assertEqual(clip["fadeOut"], {"start": 90, "frames": 30}, "Trim moved the fade")
        self.assertEqual((clip["title"]["start"], clip["title"]["text"]), (60, "Under the stars"),
                         "Trim changed the title's source frame or text")

        self.page.reload()
        with self.page.expect_response(self.url + "/api/frame/v_a.mov?f=30") as thumbnail:
            self.page.locator("#longBtn").click()
        self.assertTrue(thumbnail.value.ok, "Reopening should show the new first frame in the clip list")
        expect(self.page.locator("#lcTlInfo")).to_contain_text("from 1.0 s to 4.0 s")
        expect(title).to_have_value("Under the stars")
        expect(self.page.locator("#lcBarFout")).to_be_visible()
        expect(self.page.locator("#lcMsg")).to_be_hidden()
        expect(self.page.locator("#lcBlack")).to_have_css("opacity", "0")
        expect(self.page.locator("#lcTitleImg")).to_have_css("opacity", "0")
        for _ in range(3):
            self.key("Shift+ArrowRight")
        expect(self.page.locator("#lcBlack")).to_have_css("opacity", "1")
        image = self.page.locator("#lcTitleImg")
        expect(image).to_be_visible()
        expect(image).to_have_css("opacity", "1")
        self.assertGreater(image.evaluate("async img => { await img.decode(); return img.naturalWidth; }"), 0,
                           "The final frame must show the title over black")

    def test_long_render_includes_end_frame(self):
        self.open_clip()
        self.key("Shift+ArrowRight")
        self.key("i")
        for _ in range(6):
            self.key("ArrowRight")
        self.key("o")
        # Render immediately. Both trims must reach the server before the render starts.
        self.page.locator("#lcRender").click()
        expect(self.page.locator("#rmFoot")).to_contain_text("Rendered", timeout=60000)
        expect(self.page.locator("#lcRState")).to_have_text("Rendered ✓")
        clip_id = self.page.locator("#lcItems .on").get_attribute("data-id")
        decoded = M.frame_codes(longclips.out_path(B.PROJ, clip_id))
        self.assertEqual([code for code, _ in decoded], FX.pick_codes(B.FXS["v_a.mov"], 30, 7),
                         "Start here at frame 30 and End here at frame 36 should render both endpoints")


class InterruptedLongDrag(UI):
    def check_drag(self, source, handle):
        self.card(source).get_by_role("button", name="Long clip", exact=True).click()
        expect(self.page.locator("#lcMsg")).to_be_hidden()
        drag = self.page.locator(handle)
        drag.hover()
        box = drag.bounding_box()
        mouse = self.page.mouse
        mouse.down()
        y = box["y"] + box["height"] / 2
        mouse.move(box["x"] + box["width"] / 2 + 80, y, steps=4)
        saved = self.page.locator("#lcSave")
        expect(saved).to_have_attribute("data-state", "saved")
        before, = longclips.load(B.PROJ)["clips"]
        self.key("Escape")
        expect(self.page.locator("#lc")).to_be_hidden()
        mouse.move(self.page.viewport_size["width"] + 100, y, steps=3)
        mouse.up()
        self.key("l")
        expect(self.page.locator("#lc")).to_be_visible()
        expect(saved).to_have_attribute("data-state", "saved")
        after, = longclips.load(B.PROJ)["clips"]
        self.assertEqual(after, before, "Moving the pointer after closing Long clips changed the saved clip")
        return before

    def test_trim_stops_on_close(self):
        cut = self.check_drag("v_a.mov", "#lcTrimL")
        self.assertGreater(cut["inFrame"], 0)
        self.assertGreater(cut["frames"], 60)

    def test_reframe_stops_on_close(self):
        cut = self.check_drag("h_b.mov", "#lcStage")
        self.assertLess(cut["crop"]["x"], 0.5)


class FadePreview(UI):
    def seed(self):
        longclips.save(B.PROJ, {"clips": [{
            "id": "lc_fades", "source": "v_a.mov", "inFrame": 45, "frames": 16, "fadeIn": 3,
            "fadeOut": {"start": 56, "frames": 4},
            "title": {"text": "Moonrise", "start": 50, "end": 56, "fade": 2},
        }]})

        year.save(B.PROJ, {"longClips": [{"id": "lc_fades", "after": "start"}]})

    def test_full_ruler_title_uses_displayed_frame(self):
        self.key("y")
        expect(self.page.locator("#yrLive")).to_be_visible()
        self.key("Home")
        lanes = self.page.locator("#yrLanes").bounding_box()
        ruler = self.page.locator("#yrRuler").bounding_box()
        # The ruler spans a minimum of one second. Click halfway through source frame 50.
        self.page.mouse.click(lanes["x"] + 5.5 / 30 * lanes["width"], ruler["y"] + ruler["height"] / 2)
        self.page.wait_for_function("""() => {
            const v = document.querySelector('#yrC');
            return !v.seeking && Math.floor(v.currentTime * 30) === 50;
        }""")
        expect(self.page.locator("#yrTitleImg")).to_have_css("opacity", "0")

    def test_visual_fades_use_displayed_frame(self):
        self.key("l")
        expect(self.page.locator("#lcMsg")).to_be_hidden()
        self.key("Home")
        # Frame 45 starts black. Title runs from 50 to 55. Picture fades from 56 to black at 59.
        black = [1, 2/3, 1/3] + [0] * 9 + [1/3, 2/3, 1, 1]
        title = [0] * 6 + [0.5, 1, 1, 1, 0.5] + [0] * 5
        for frame, (shade, text) in enumerate(zip(black, title), start=45):
            if frame > 45:
                self.key("ArrowRight")
            self.page.wait_for_function("""f => {
                const v = document.querySelector('#lcVideo');
                return !v.seeking && v.readyState >= 2 && Math.floor(v.currentTime * 30) === f;
            }""", arg=frame)
            for selector, opacity in [("#lcBlack", shade), ("#lcTitleImg", text)]:
                expect(self.page.locator(selector), f"Wrong opacity on source frame {frame}").to_have_css(
                    "opacity", f"{opacity:.3f}".rstrip("0").rstrip("."))


class LongReload(UI):
    def seed(self):
        longclips.save(B.PROJ, {"clips": [{"id": "lc_test", "source": "v_a.mov", "inFrame": 0, "frames": 120}]})

    def test_late_long_load_preserves_trim(self):
        page = self.page
        expect(page.locator("#longCount")).to_have_text("1")
        url = f"{self.url}/api/p/{B.PID}/longclips"
        held = []
        page.route(url, lambda r: r.continue_() if held else held.append(r))
        with page.expect_request(url):
            self.key("l")
        expect(page.locator("#lc")).to_be_visible()
        old = held[0].fetch(max_redirects=0)
        self.key("Escape")
        expect(page.locator("#lc")).to_be_hidden()
        self.key("l")
        timeline = page.locator("#lcTlInfo")
        expect(timeline).to_contain_text("4.0 s kept")
        expect(page.locator("#lcMsg")).to_be_hidden()
        self.key("Home")
        self.key("Shift+ArrowRight")
        self.key("i")
        expect(timeline).to_contain_text("3.0 s kept")
        expect(page.locator("#lcSave")).to_have_attribute("data-state", "saved")
        self.assertEqual(longclips.load(B.PROJ)["clips"][0]["inFrame"], 30)
        with page.expect_request_finished(lambda r: r == held[0].request):
            held[0].fulfill(response=old)
        NO_LATE_RESET_MS = 350  # The stale load must not reset the source range.
        page.wait_for_timeout(NO_LATE_RESET_MS)
        self.key("f")
        expect(page.locator("#lcBarFout")).to_be_visible()
        expect(page.locator("#lcSave")).to_have_attribute("data-state", "saved")
        self.assertEqual(longclips.load(B.PROJ)["clips"][0]["inFrame"], 30,
                         "Adding a fade after a delayed load overwrote the saved trim")


class LongHistory(UI):
    def seed(self):
        longclips.save(B.PROJ, {"clips": [{"id": "lc_demo", "name": "Demo", "source": "h_b.mov",
                                          "inFrame": 15, "frames": 90}]})

    def open_demo(self):
        self.key("l")
        expect(self.page.locator("#lcTlInfo")).to_contain_text("3.0 s kept")
        expect(self.page.locator("#lcMsg")).to_be_hidden()

    def read_clip(self):
        expect(self.page.locator("#lcSave")).to_have_attribute("data-state", "saved")
        return longclips.load(B.PROJ)["clips"][0]

    def test_long_undo_waits_for_write(self):
        self.open_demo()
        self.key("Home")
        self.key("Shift+ArrowRight")
        self.key("i")
        self.assertEqual(self.read_clip()["frames"], 60)
        held = []
        url = f"{self.url}/api/p/{B.PID}/longclips"
        self.page.route(url, lambda r: held.append(r) if r.request.method == "PUT" else r.continue_(), times=1)
        with self.page.expect_request(lambda r: r.method == "PUT" and r.url == url):
            self.key("Meta+z")
        try:
            expect(self.page.locator("#lcTlInfo")).to_contain_text("3.0 s kept")
            self.assertEqual(longclips.load(B.PROJ)["clips"][0]["frames"], 60)
            expect(self.page.locator("#lcSave"), "Undo reported Saved before its write finished").to_have_attribute(
                "data-state", "saving")
        finally:
            held[0].continue_()
        self.assertEqual(self.read_clip()["frames"], 90)

    def test_one_undo_per_slow_drag(self):
        self.open_demo()
        url = f"{self.url}/api/p/{B.PID}/longclips"
        for selector in ("#lcTrimL", "#lcStage"):
            with self.subTest(handle=selector):
                original = longclips.load(B.PROJ)["clips"][0]
                handle = self.page.locator(selector)
                handle.hover()
                box = handle.bounding_box()
                x, y = box["x"] + box["width"] / 2, box["y"] + box["height"] / 2
                self.page.mouse.down()
                # Pause longer than the automatic edit grouping window without sleeping.
                self.page.clock.set_fixed_time("2031-02-01T12:00:00Z")
                self.page.mouse.move(x + 35, y, steps=3)
                midway = self.read_clip()
                self.assertNotEqual(midway, original)
                self.page.clock.set_fixed_time("2031-02-01T12:00:02Z")
                self.page.mouse.move(x + 100, y, steps=3)
                self.page.mouse.up()
                self.assertNotEqual(self.read_clip(), midway)
                with self.page.expect_response(lambda r: r.url == url and r.request.method == "PUT"):
                    self.key("Meta+z")
                self.assertEqual(self.read_clip(), original, f"One Undo should reverse the whole {selector} drag")
