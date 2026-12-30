"""An empty editor should be useful without touching anyone's files."""
from pathlib import Path

from .ui import B, UI, expect, http


class Welcome(UI):
    first_run = True

    def test_sample_is_temporary(self):
        page = self.page
        expect(page.locator("#frCreate")).to_be_visible()
        for control in ("#settingsBtn", "#projBtn", "#renderBtn", "#daysBar", "#panel", "#ring"):
            expect(page.locator(control)).to_be_hidden()
        page.get_by_role("button", name="Try it with sample clips").click()
        expect(page.locator("#days .clip")).to_have_count(8, timeout=60000)
        expect(page.locator("#sampleNote")).to_contain_text("temporary")
        status, d, _ = http.call("GET", "/api/projects", base=self.url)
        self.assertEqual((status, d["sample"]), (200, True))
        folder = Path(d["dataFolder"]).expanduser()
        self.assertTrue(folder.is_dir())
        self.assertFalse(B.C.POINTER.exists() or B.C.DATA.exists())
        self.assertEqual(http.call("PUT", "/api/settings", {"folders": []}, base=self.url)[0], 400)
        with page.expect_request(lambda r: r.method == "PUT" and "/edits/" in r.url) as write:
            page.locator("#days .pickbtn").first.click()
        self.assertIn("sampleSession=" + d["sampleSession"], write.value.url)
        self.wait_saved("#saveState")
        page.reload()
        expect(self.rows).to_have_count(1)
        expect(page.locator("#sampleNote")).to_be_visible()
        page.set_viewport_size({"width": 1280, "height": 720})
        note = page.locator("#sampleNote")
        self.assertLessEqual(note.evaluate("el => el.scrollWidth"), note.evaluate("el => el.clientWidth"))
        page.locator("#renderBtn").click()
        expect(page.locator("#rmFoot")).to_contain_text("Rendered 1 clip, 30 frames", timeout=60000)
        expect(page.locator("#renderVideo")).to_be_visible()
        page.goto("about:blank")
        self.stop_server()
        self.assertFalse(folder.exists() or B.C.POINTER.exists() or B.C.DATA.exists())

    def test_sample_cannot_replace_project(self):
        self.page.locator("#frCreate").click()
        expect(self.page.locator("#pmName")).to_be_visible()
        marker = B.C.DATA / B.C.DATA_MARK
        before = marker.read_bytes()
        self.assertEqual(http.call("POST", "/api/sample", {}, base=self.url)[0], 409)
        self.assertEqual(marker.read_bytes(), before)
        # An old sample tab can still have this port open after restart.
        status, _, _ = http.call("PUT", "/api/settings?sampleSession=old", {"people": [{"name": "Lost"}]}, base=self.url)
        self.assertEqual(status, 409)
        self.assertEqual(http.call("GET", "/api/settings", base=self.url)[1]["people"], [])


class StartupProblem(UI):
    first_run = True
    server_env = {"OSAD_START_ERROR": "ffprobe missing. Install <ffprobe>."}

    def test_problem_blocks_setup(self):
        expect(self.page.locator("#days")).to_contain_text("Install <ffprobe>.")
        expect(self.page.locator("#frCreate")).to_be_hidden()
        self.assertEqual(http.call("POST", "/api/data", {"path": str(B.C.DATA)}, base=self.url)[0], 503)
        self.assertFalse(B.C.DATA.exists())


class TrySetup(UI):
    first_run = True
    server_env = {"OSAD_TRY_CLIPS": str(B.SOURCE)}

    def expected_console_error(self, msg):
        return "409" in msg.text and msg.location.get("url") == self.url + "/api/sample"

    def test_try_stays_separate(self):
        other = B.SOURCE.parent / "other-data"
        self.assertEqual(http.call("POST", "/api/data", {"path": str(other)}, base=self.url)[0], 400)
        self.assertFalse(other.exists())
        self.assertEqual(http.call("POST", "/api/data", {"path": str(B.C.DATA)}, base=self.url)[0], 200)
        self.page.get_by_role("button", name="Try it with sample clips").click()
        expect(self.page.locator("#days")).to_contain_text("another tab")
        expect(self.page.locator("#pmName")).to_be_hidden()
