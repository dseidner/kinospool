"""A split changes the clip list and Full together."""
from .ui import B, UI, expect
from osad import longclips, year


class SplitSave(UI):
    def seed(self):
        longclips.save(B.PROJ, {"clips": [{"id": "scene", "source": "v_a.mov", "name": "Shot", "frames": 90}]})
        year.save(B.PROJ, {"longClips": [{"id": "scene", "after": "start"}]})
        self.year_path = f"/api/p/{B.PID}/year"

    def expected_console_error(self, msg):
        return (msg.location.get("url") == self.url + self.year_path and msg.text.startswith("Failed to load resource:")
                and ("409" in msg.text or "ERR_FAILED" in msg.text))

    def open_clip(self):
        self.key("y")
        lane = self.page.locator("#yrLaneVid")
        expect(lane.locator(".nm")).to_have_text(["Shot"])
        lane.locator(".long").click()
        self.key("Home")
        self.key("ArrowRight")
        return lane

    def test_stale_timeline_leaves_long_intact(self):
        lane = self.open_clip()
        year.save(B.PROJ, {"longClips": [{"id": "scene", "after": "end"}]})
        before = B.PROJ.long_clips_file.read_bytes(), B.PROJ.year_file.read_bytes()
        self.key("s")
        expect(self.page.locator("#yearConflict")).to_be_visible()
        self.assertEqual((B.PROJ.long_clips_file.read_bytes(), B.PROJ.year_file.read_bytes()), before)
        for which in ("long", "year"):
            self.page.locator(f"#{which}Conflict button").click()
            expect(self.page.locator(f"#{which}Conflict")).to_be_hidden()
        expect(lane.locator(".nm")).to_have_text(["Shot"])
        lane.locator(".long").click()
        self.key("s")
        self.wait_saved("#yrSave")
        clips = longclips.load(B.PROJ)["clips"]
        self.assertEqual(len(clips), 2)
        self.assertEqual([c["id"] for c in clips], [c["id"] for c in year.load(B.PROJ)["longClips"]])

    def test_lost_split_reply_while_undoing(self):
        lane = self.open_clip()
        held = []

        def hold(route):
            if route.request.method != "PUT" or held:
                return route.continue_()
            held.append(route)
            self.page.evaluate("window.splitHeld = true")

        self.page.route(self.url + self.year_path, hold)
        self.key("s")
        self.page.wait_for_function("window.splitHeld")
        request, = held
        self.assertEqual(len(longclips.load(B.PROJ)["clips"]), 1, "Before the timeline write both halves must still be unsaved")
        self.assertEqual(request.fetch(max_redirects=0).status, 200)
        self.assertEqual(len(year.load(B.PROJ)["longClips"]), 2)
        self.assertEqual(len(longclips.load(B.PROJ)["clips"]), 2)
        self.key("Meta+z")
        expect(lane.locator(".nm")).to_have_text(["Shot"])
        request.abort()
        self.wait_saved("#yrSave")
        clip, = longclips.load(B.PROJ)["clips"]
        self.assertEqual((clip["id"], clip["frames"]), ("scene", 90))
        self.assertEqual(year.load(B.PROJ)["longClips"], [{"id": "scene", "after": "start"}])

    def test_cancelled_close_with_stale_clip_rejects_both(self):
        self.open_clip()
        longclips.save(B.PROJ, {"clips": [{"id": "scene", "source": "v_a.mov", "name": "New", "frames": 45}]})
        before = B.PROJ.long_clips_file.read_bytes(), B.PROJ.year_file.read_bytes()
        self.key("s")
        with self.page.expect_response(lambda r: r.url == self.url + self.year_path and r.request.method == "POST") as sent:
            self.cancel_close()
        self.assertEqual(sent.value.status, 409)
        expect(self.page.locator("#longConflict")).to_be_visible()
        expect(self.page.locator("#yearConflict")).to_be_visible()
        self.assertEqual((B.PROJ.long_clips_file.read_bytes(), B.PROJ.year_file.read_bytes()), before)
