"""A drag belongs to the pick where the mouse went down."""
from .ui import B, UI, expect


class InterruptedDrag(UI):
    def seed(self):
        B.save_month(B.JAN, [B.pick("h_b.mov", 15), B.pick("v_a.mov", 45)], custom=True)

    def interrupt_drag(self, selector, key):
        handle = self.page.locator(selector)
        handle.hover()
        box = handle.bounding_box()
        x, y = box["x"] + box["width"] / 2, box["y"] + box["height"] / 2
        mouse = self.page.mouse
        mouse.down()
        mouse.move(x + 12, y, steps=3)
        self.key(key)
        mouse.move(self.page.viewport_size["width"] + 60, y, steps=3)
        mouse.up()

    def test_crop_drag_stays_with_first_pick(self):
        self.interrupt_drag("#cropWin", "ArrowDown")
        expect(self.page.locator("#pPos")).to_contain_text("#2 of 2")
        first, second = self.saved()
        self.assertGreater(first["crop"]["x"], 0.5, "The first pick lost its crop adjustment")
        self.assertEqual(second["crop"]["x"], 0.5, "The old crop drag reframed the next pick")

    def test_rail_drag_stays_with_first_pick(self):
        self.interrupt_drag("#railSeg", "ArrowDown")
        expect(self.page.locator("#pPos")).to_contain_text("#2 of 2")
        first, second = self.saved()
        self.assertGreater(first["inFrame"], 15, "The first pick lost its start adjustment")
        self.assertEqual(second["inFrame"], 45, "The old timeline drag moved the next pick's start")

    def test_escape_during_drag(self):
        for selector in ("#cropWin", "#railSeg"):
            self.interrupt_drag(selector, "Escape")
            expect(self.page.locator("#previewBody")).to_be_hidden()
            self.rows.first.click()
            expect(self.page.locator("#pPos")).to_contain_text("#1 of 2")

    def cover_during_drag(self, selector, key, cover, read):
        handle = self.page.locator(selector)
        handle.hover()
        box = handle.bounding_box()
        mouse = self.page.mouse
        y = box["y"] + box["height"] / 2
        mouse.down()
        mouse.move(box["x"] + box["width"] / 2 + 25, y, steps=3)
        before = read()
        self.key(key)
        expect(self.page.locator(cover)).to_be_visible()
        mouse.move(self.page.viewport_size["width"] + 30, y, steps=3)
        mouse.up()
        self.key("Escape")
        expect(self.page.locator(cover)).to_be_hidden()
        self.assertEqual(read(), before, f"Moving behind {cover} changed the pick")
        return self.saved()[0]

    def test_crop_drag_ends_at_cull(self):
        pick = self.cover_during_drag("#cropWin", "x", "#cull", lambda: self.page.locator("#cropWin").bounding_box()["x"])
        self.assertTrue(0.5 < pick["crop"]["x"] < 1, "Only the movement before Cull should be saved")

    def test_rail_drag_ends_at_help(self):
        point = self.page.locator("#inpoint")
        pick = self.cover_during_drag("#railSeg", "?", "#helpModal", point.inner_text)
        self.assertTrue(15 < pick["inFrame"] < 90, "Only the movement before Help should be saved")


class CoveredDrag(UI):
    def seed(self):
        from osad import longclips, year

        B.save_month(B.JAN, [B.pick("h_b.mov", 10), B.pick("v_a.mov", 25)], custom=True)
        B.save_month(B.FEB, [B.pick("feb_j.mov", 15)])
        longclips.save(B.PROJ, {"clips": [{"source": "h_b.mov", "id": "lc_demo", "name": "Demo",
                                          "inFrame": 15, "frames": 90}]})
        year.save(B.PROJ, {"longClips": [{"id": "lc_demo", "after": "start"}]})

    def drag(self, selector):
        handle = self.page.locator(selector).first
        handle.hover()
        box = handle.bounding_box()
        self.page.mouse.down()
        self.page.mouse.move(box["x"] + box["width"] / 2 + 55, box["y"] + box["height"] / 2, steps=4)

    def release_behind_help(self):
        self.key("?")
        expect(self.page.locator("#helpModal")).to_be_visible()
        self.page.mouse.move(self.page.viewport_size["width"] + 30, 100, steps=3)
        self.page.mouse.up()
        self.key("Escape")
        expect(self.page.locator("#helpModal")).to_be_hidden()

    def check_clip(self, selector, save):
        from osad import longclips

        def read():
            expect(self.page.locator(save)).to_have_attribute("data-state", "saved")
            clip, = longclips.load(B.PROJ)["clips"]
            return clip["frames"], clip["crop"]["x"]

        self.drag(selector)
        before = read()
        self.assertNotEqual(before, (90, 0.5), f"Drag did not start on {selector}")
        self.release_behind_help()
        self.assertEqual(read(), before, f"Drag continued behind Help on {selector}")

    def test_help_ends_long_drags(self):
        self.key("l")
        expect(self.page.locator("#lcTlInfo")).to_contain_text("3.0 s kept")
        expect(self.page.locator("#lcMsg")).to_be_hidden()
        for selector in ("#lcTrimL", "#lcStage"):
            with self.subTest(handle=selector):
                self.check_clip(selector, "#lcSave")
            self.key("Meta+z")
            expect(self.page.locator("#lcSave")).to_have_attribute("data-state", "saved")

    def test_help_ends_full_clip_trim(self):
        self.key("y")
        self.check_clip("#yrLaneVid .lc-grip.l", "#yrSave")

    def test_help_cancels_month_drop(self):
        from osad import year

        self.key("y")
        self.drag("#yrLaneVid .yr-item.month")
        expect(self.page.locator(".yr-ghost")).to_be_visible()
        self.release_behind_help()
        expect(self.page.locator("#yrLaneVid .nm")).to_have_text(["Demo", "Jan", "Feb"])
        self.assertEqual(year.load(B.PROJ)["skip"], [], "A drop behind Help excluded a month")

    def test_help_ends_music_trim(self):
        from . import fixtures as FX
        from osad import year

        def read():
            expect(self.page.locator("#yrSave")).to_have_attribute("data-state", "saved")
            return year.load(B.PROJ)["music"][0]["in"]

        self.key("y")
        song = B.C.DATA / "Tone.wav"
        FX._write_wav(song, offset=2, seconds=4, channels=1)
        with self.page.expect_file_chooser() as choice:
            self.page.get_by_role("button", name="+ Add music").click()
        choice.value.set_files(song)
        expect(self.page.locator(".yr-tname")).to_have_text("Tone")
        for selector in ("#yrLaneA .lc-grip.l", ".yr-trim .lc-trim.l"):
            with self.subTest(handle=selector):
                self.drag(selector)
                before = read()
                self.assertTrue(0 < before < 3.5, "The first movement should trim part of the track")
                self.release_behind_help()
                self.assertEqual(read(), before, "A drag behind Help trimmed the soundtrack")
            self.key("Meta+z")
            self.assertEqual(read(), 0, "Undo should restore the start of the track")
