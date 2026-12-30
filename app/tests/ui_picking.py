"""Choosing the source frame and framing, then arranging the picks."""
from playwright.sync_api import TimeoutError as PlaywrightTimeout

from .ui import B, UI, expect


class Picking(UI):
    def test_pick_here_steps_from_playhead(self):
        self.cue("noaudio_f.mov", 0.9)
        expect(self.page.locator("#inpoint")).to_contain_text("f27")
        card = self.card("noaudio_f.mov")
        card.locator(".playfull").click()
        expect(self.page.locator("#pPos")).to_have_text("Whole clip")
        video = self.page.locator("#video")
        expect(video).to_have_js_property("paused", False)
        try:
            self.page.wait_for_function("""() => {
                const v = document.querySelector('#video');
                return !v.seeking && v.currentTime > 0.05 && v.currentTime < 0.9;
            }""")
        except PlaywrightTimeout:
            self.fail(f"Whole clip should play from the start, got {video.evaluate('v => v.currentTime')}s")
        self.key("Space")
        expect(video).to_have_js_property("paused", True)
        self.page.locator("#rail").click(position={"x": 1, "y": 5})
        # Rounding used to stick or skip a frame after a few steps.
        for frame in range(17):
            self.assertEqual(video.evaluate("v => Math.floor(v.currentTime * 30)"), frame,
                             f"Stopped playhead after {frame} forward steps")
            if frame < 16:
                self.key("ArrowRight")
        card.get_by_role("button", name="+ Pick here").click()
        expect(self.page.locator("#inpoint")).to_contain_text("f16")
        self.assertEqual([(p["source"], p["inFrame"]) for p in self.saved()], [("noaudio_f.mov", 16)],
                         "Pick here should use the stopped playhead even with another cue on the same clip")

    def test_drag_crop_and_show_whole_frame(self):
        self.cue("h_b.mov", 1.4)
        self.pick()
        win = self.page.locator("#cropWin")
        win.hover()
        self.page.mouse.wheel(0, -100)
        expect(self.page.locator("#zoomVal")).to_have_text("1.03×")
        win.hover()
        stage = self.page.locator("#stage").bounding_box()
        self.page.mouse.down()
        self.page.mouse.move(stage["x"] + stage["width"] - 1, stage["y"] + 1, steps=8)
        self.page.mouse.up()
        crop = {"x": 1, "y": 0, "zoom": 1.03}
        self.assertEqual(self.saved()[0]["crop"], crop, "Dragging to the upper right should reach both crop limits")
        before = win.bounding_box()
        self.assertAlmostEqual(before["x"] + before["width"], stage["x"] + stage["width"], delta=1)
        self.page.locator("#frameBtn").click()
        self.page.locator("#fitBtn").click()
        expect(self.rows).to_contain_text("whole frame")
        expect(self.page.locator("#zoom")).to_be_disabled()
        whole = self.saved()[0]
        self.assertEqual((whole["fit"], whole["crop"]), ("fit", crop), "Whole frame discarded the crop")
        frame = self.page.locator("#stage").bounding_box()
        picture = self.page.locator("#video").bounding_box()
        self.assertAlmostEqual(frame["width"], frame["height"] * 9 / 16, delta=1, msg="Expected portrait output")
        self.assertAlmostEqual(picture["width"], frame["width"], delta=1, msg="Whole frame should fill the width")
        self.assertAlmostEqual(picture["height"], frame["width"] * 9 / 16, delta=1, msg="Expected landscape source")
        self.key("w")
        expect(self.rows).to_contain_text("crop")
        self.assertNotIn("fit", self.saved()[0])
        self.assertEqual(win.bounding_box(), before, "The same frame should return after turning Whole frame off")

    def test_suggested_start_and_crop(self):
        # Stand in for Vision. The suggested frame is between two tile starts.
        url = f"{self.url}/api/p/{B.PID}/suggest/{B.JAN}"
        crop = {"x": 0.2, "y": 0.5, "zoom": 1}
        suggestion = {"rank": 1, "kind": "scored", "inFrame": 42, "frames": 30, "crop": crop,
                      "reasons": ["Steady picture"], "scores": {"overall": 0.8}}
        status = {"optedIn": True, "running": False, "done": 10, "total": 10, "active": [], "failed": {},
                  "results": {"h_b.mov": [suggestion]}}
        self.page.route(url, lambda route: route.fulfill(json=status))
        with self.page.expect_request(url) as request:
            self.page.locator("#suggestBtn").click()
        self.assertEqual((request.value.method, request.value.post_data_json), ("POST", {"on": True}))
        card = self.card("h_b.mov")
        expect(card.locator(".sgb")).to_contain_text("1.4s")
        chip = card.locator(".sgchip")
        chip.hover()
        expect(self.page.locator("#sugPop")).to_contain_text("Steady picture")
        chip.click()
        expect(self.page.locator("#pPos")).to_contain_text("Suggested · not picked")
        expect(self.page.locator("#inpoint")).to_contain_text("f42")
        expect(self.rows).to_have_count(0)
        self.pick()
        self.assertEqual([(p["source"], p["inFrame"], p["crop"]) for p in self.saved()],
                         [("h_b.mov", 42, crop)], "Pick lost the suggested start or framing")


class Snappy(UI):
    """One click must stay one cheap step, however many clips the month has."""

    def test_pick_keeps_the_loaded_video(self):
        self.cue("noaudio_f.mov", 0.4)
        video = self.page.locator("#video")
        expect(video).to_have_js_property("paused", False)
        video.evaluate("v => { window.loads = 0; v.addEventListener('emptied', () => window.loads++); }")
        self.pick()
        expect(self.page.locator("#pPos")).to_have_text("#1 of 1")
        expect(self.rows).to_have_class("sel")
        self.assertEqual([p["inFrame"] for p in self.saved()], [12])
        self.assertEqual(self.page.evaluate("window.loads"), 0, "Picking the second on show loaded its video again")
        expect(video).to_have_js_property("paused", False)

    def test_refresh_lays_the_page_out_a_fixed_number_of_times(self):
        if self.safari:
            self.skipTest("only Chrome counts its layouts")
        cdp = self.context.new_cdp_session(self.page)
        cdp.send("Performance.enable")

        def styles(clips):
            """Style passes in one refresh, with a suggestion on that many clips and a day button to change for each day."""
            count = lambda: next(m["value"] for m in cdp.send("Performance.getMetrics")["metrics"] if m["name"] == "RecalcStyleCount")
            self.page.evaluate("""n => {
                const sg = { rank: 1, inFrame: 3, frames: 30, crop: { x: .5, y: .5, zoom: 1 }, scores: { overall: 1 } };
                S.sug = { optedIn: true, results: {} }; S.showSug = true; S.sel = new Set(); refresh();
                document.body.offsetWidth;
                S.sug.results = Object.fromEntries([...S.clips.keys()].slice(0, n).map((k) => [k, [sg]]));
                S.sel = new Set([...S.clips.keys()].slice(0, n));
            }""", clips)
            before = count()
            self.page.evaluate("refresh()")
            return count() - before
        # The fewest of a few tries: a filmstrip that finishes loading meanwhile can only add a pass.
        few, many = (min(styles(n) for _ in range(4)) for n in (1, 8))
        expect(self.page.locator(".sgchip")).to_have_count(8)
        self.assertLessEqual(many, few + 1, "Each clip added a style pass of its own")
        self.assertLess(many, 8, "January has ten clips: this many passes means some are taken for each one")

    def test_quick_picks_are_undone_one_by_one(self):
        self.page.evaluate("""() => {   // well inside the time in which other repeated changes count as one
            cueAt(S.clips.get('v_a.mov'), 0.5); pickCue();
            cueAt(S.clips.get('h_b.mov'), 0.5); pickCue();
        }""")
        expect(self.rows).to_have_count(2)
        self.page.locator("#toast").get_by_role("button", name="Undo").click()
        expect(self.rows).to_have_count(1)
        self.assertEqual([p["source"] for p in self.saved()], ["v_a.mov"])

    def test_restored_clip_has_its_suggestions_in_place(self):
        sg = {"rank": 1, "kind": "scored", "inFrame": 30, "frames": 30, "crop": {"x": 0.5, "y": 0.5, "zoom": 1}, "scores": {"overall": 1}}
        status = {"optedIn": True, "running": False, "done": 1, "total": 1, "active": [], "failed": {}, "results": {"h_b.mov": [sg]}}
        self.page.route(f"{self.url}/api/p/{B.PID}/suggest/{B.JAN}", lambda route: route.fulfill(json=status))
        self.page.locator("#suggestBtn").click()
        card = self.card("h_b.mov")   # the only clip of its day, so the whole day goes with it
        chip = card.locator(".sgchip")
        expect(chip).to_be_visible()
        before = chip.get_attribute("style")
        card.hover()
        card.locator(".trashbtn").click()
        expect(card).to_be_hidden()
        self.key("Meta+z")
        expect(chip).to_be_visible()
        self.assertEqual(chip.get_attribute("style"), before, "The suggestion is not under its own second any more")


class Reorder(UI):
    def drag_last_to_first(self):
        self.rows.last.locator(".grip").hover()
        self.page.mouse.down()
        # Start the drag, enter the destination, then move within it for WebKit's dragover.
        self.rows.last.hover(position={"x": 30, "y": 10})
        self.rows.first.hover(position={"x": 30, "y": 10})
        self.rows.first.hover(position={"x": 32, "y": 8})
        self.page.mouse.up()


class PickOrder(Reorder):
    def seed(self):
        # Notes are part of the edit list but there is no note field in the editor.
        B.save_month(B.JAN, [B.pick("v_a.mov", 3, note="First"), B.pick("h_b.mov", 15, note="Second")])

    def test_drag_and_sort_keeps_notes(self):
        first, second = ("v_a.mov", "First"), ("h_b.mov", "Second")
        sort = self.page.locator("#chronoBtn")
        expect(self.rows.locator(".pl-1")).to_contain_text(["Jan 5", "Jan 6"])
        self.drag_last_to_first()
        expect(self.rows.locator(".pl-1")).to_contain_text(["Jan 6", "Jan 5"])
        self.assertEqual([(p["source"], p["note"]) for p in self.saved()], [second, first], "Dragged order on disk")
        sort.click()
        expect(sort).to_be_hidden()
        expect(self.rows.locator(".pl-1")).to_contain_text(["Jan 5", "Jan 6"])
        self.assertEqual([(p["source"], p["note"]) for p in self.saved()], [first, second], "Filming order on disk")


class CuedList(Reorder):
    def seed(self):
        B.save_month(B.JAN, [B.pick("h_b.mov", 15), B.pick("v_a.mov", 4)], custom=True)

    def check_list(self, sources):
        self.assertEqual([p["source"] for p in self.saved()], sources, "A list change was not saved during preview")
        self.key("Meta+z")
        self.assertEqual([p["source"] for p in self.saved()], ["h_b.mov", "v_a.mov"],
                         "Undo should restore the original order")

    def test_remove_during_cue(self):
        self.cue("rot270_c.mov")
        self.rows.first.locator(".ptrash").click()
        expect(self.rows).to_have_count(1)
        self.check_list(["v_a.mov"])

    def test_reorder_during_cue(self):
        self.cue("rot270_c.mov")
        self.drag_last_to_first()
        expect(self.rows.first).to_contain_text("Jan 5")
        self.check_list(["v_a.mov", "h_b.mov"])

    def test_sort_during_cue(self):
        self.cue("rot270_c.mov")
        self.page.locator("#chronoBtn").click()
        expect(self.rows.first).to_contain_text("Jan 5")
        self.check_list(["v_a.mov", "h_b.mov"])
