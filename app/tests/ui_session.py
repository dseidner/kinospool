"""A tab left open across restarts must never write to another library."""
from .ui import B, UI, expect, http


class EditorSession(UI):
    def test_stale_writes_and_beacons(self):
        before = B.PROJ.year_file
        self.assertFalse(before.exists())
        url = f"/api/p/{B.PID}/year"
        status, _, _ = http.call("POST", url, {"resolution": 720, "serverSession": "stale"}, base=self.url)
        self.assertEqual(status, 409)
        self.assertFalse(before.exists())
        with self.page.expect_request(lambda r: r.method == "PUT" and "/edits/" in r.url) as request:
            self.page.locator("#days .pickbtn").first.click()
        self.wait_saved("#saveState")
        self.assertTrue(request.value.headers.get("x-editor-session"))
        stale = {"x-editor-session": "old"}
        self.assertEqual(http.call("PUT", "/api/settings", {"folders": []}, headers=stale, base=self.url)[0], 409)
        self.assertEqual(http.call("GET", "/api/settings", base=self.url)[1]["folders"], [str(B.SOURCE)])
        expect(self.rows).to_have_count(1)
