"""Files a scan cannot add: the list that opens after it, and what can be done about each or all of them."""
import json
import subprocess

from .ui import B, UI, expect


class Rejected(UI):
    def seed(self):
        self.off = "converting" in self._testMethodName
        if self.off:
            B.ST.update({"convertVideos": False})
            self.addCleanup(B.ST.update, {"convertVideos": True})
        if "startup" in self._testMethodName:
            (B.SOURCE / "bad.mp4").write_bytes(b"not a video")

    def setUp(self):
        super().setUp()
        self.box = self.page.locator("#rejectedModal")

    def expected_console_error(self, msg):   # the clips are deleted while their strips load
        return "last_clips" in self._testMethodName and "404" in msg.text and "/api/" in msg.location.get("url", "")

    def video(self, name, second=1):
        subprocess.run([B.C.FFMPEG, "-v", "error", "-y", "-f", "lavfi", "-i", f"testsrc2=s=90x160:r=30:d={second}", "-metadata",
                        "creation_time=2031-01-25T12:00:00Z", "-c:v", "libx264", "-pix_fmt", "yuv420p", str(B.SOURCE / name)], check=True)

    def row(self, name):
        return self.box.locator(".lrow", has_text=name)

    def scan(self):
        self.page.locator("#rescanBtn").click()

    def test_list_after_scan_ignore_and_retry(self):
        bad = [B.SOURCE / "bad1.mp4", B.SOURCE / "bad2.mp4"]
        for path in bad:
            path.write_bytes(b"not a video")
        self.scan()
        expect(self.box).to_be_visible()
        expect(self.box.locator("#rjTitle")).to_have_text("2 files could not be added")
        expect(self.row("bad1.mp4")).to_contain_text("damaged or incomplete")
        self.page.keyboard.press("Escape")
        expect(self.box).to_be_hidden()

        self.scan()   # still there, so it is said again
        expect(self.box).to_be_visible()
        self.row("bad1.mp4").get_by_role("button", name="Ignore").click()
        expect(self.box.locator("#rjTitle")).to_have_text("1 file could not be added")
        expect(self.box.get_by_role("button", name="Ignore all")).to_have_count(0)

        bad[1].unlink()
        self.video("bad2.mp4")
        self.row("bad2.mp4").get_by_role("button", name="Try again").click()
        expect(self.box).to_be_hidden()
        expect(self.page.locator("#toast")).to_contain_text("Added 1 file")
        expect(self.card("bad2.mp4")).to_be_visible()

        self.scan()   # only the ignored one is left: nothing to report
        expect(self.page.locator("#toast")).to_contain_text("Scanned")
        expect(self.page.locator("#toast")).not_to_contain_text("problem")
        expect(self.box).to_be_hidden()
        self.page.locator("#settingsBtn").click()
        self.page.locator("#setNav").get_by_role("button", name="Library folders").click()
        library = self.page.locator("#setLibrary")
        expect(library).to_contain_text("1 file ignored")
        library.get_by_role("button", name="Review…").click()
        expect(self.row("bad1.mp4").get_by_role("button", name="Try again")).to_be_visible()
        self.page.keyboard.press("Escape")
        expect(self.box).to_be_hidden()
        expect(library).to_be_visible()

    def test_ignore_all(self):
        for n in (1, 2):
            (B.SOURCE / f"bad{n}.mp4").write_bytes(b"not a video")
        self.scan()
        self.box.get_by_role("button", name="Ignore all").click()
        expect(self.box).to_be_hidden()
        self.assertEqual([u["ignored"] for u in json.loads(B.K.path().read_text())["unreadable"].values()], [True, True])

    def test_converting_is_a_choice_when_switched_off(self):
        for n in (1, 2, 3):
            self.video(f"film{n}.mkv", n)
        self.scan()
        expect(self.row("film1.mkv")).to_contain_text("h264 in .mkv")
        self.row("film1.mkv").get_by_role("button", name="Convert").click()
        expect(self.box.locator("#rjTitle")).to_have_text("2 files could not be added")
        expect(self.card("film1.mkv")).to_have_count(1)
        self.box.get_by_role("button", name="Convert all").click()
        expect(self.box).to_be_hidden()
        expect(self.card("film2.mkv")).to_be_visible()
        expect(self.card("film3.mkv")).to_have_count(1)

    def test_switching_converting_on_adds_the_waiting_files(self):
        self.video("film.mkv")
        self.scan()
        self.page.keyboard.press("Escape")
        self.page.locator("#settingsBtn").click()
        self.page.locator("#setNav").get_by_role("button", name="Library folders").click()
        library = self.page.locator("#setLibrary")
        switch = library.get_by_role("checkbox")
        expect(switch).not_to_be_checked()
        library.locator(".set-row .sw").click()
        expect(switch).to_be_checked()
        expect(library.get_by_role("button", name="Review…")).to_have_count(0)
        self.page.keyboard.press("Escape")
        expect(self.card("film.mkv")).to_be_visible()

    def test_deleted_file_is_not_called_added(self):
        path = B.SOURCE / "bad.mp4"
        path.write_bytes(b"not a video")
        self.scan()
        expect(self.row("bad.mp4")).to_be_visible()
        path.unlink()
        self.row("bad.mp4").get_by_role("button", name="Try again").click()
        expect(self.box).to_be_hidden()
        expect(self.page.locator("#toast")).not_to_contain_text("Added")

    def test_focus_returns_to_review(self):
        for n in (1, 2):
            (B.SOURCE / f"bad{n}.mp4").write_bytes(b"not a video")
        self.scan()
        self.page.keyboard.press("Escape")
        self.page.locator("#settingsBtn").click()
        self.page.locator("#setNav").get_by_role("button", name="Library folders").click()
        review = self.page.locator("#setLibrary").get_by_role("button", name="Review…")
        review.click()
        self.page.keyboard.press("Escape")
        expect(review).to_be_focused()
        review.click()
        self.row("bad1.mp4").get_by_role("button", name="Ignore").click()
        expect(self.box.locator("[data-close]")).to_be_focused()

    def test_last_clips_replaced_by_a_rejected_file(self):
        for path in B.SOURCE.rglob("*"):
            if path.is_file():
                path.unlink()
        (B.SOURCE / "bad.mp4").write_bytes(b"not a video")
        self.scan()
        expect(self.row("bad.mp4")).to_be_visible()

    def test_retry_while_another_scan_is_watched(self):
        path = B.SOURCE / "bad.mp4"
        path.write_bytes(b"not a video")
        self.scan()
        expect(self.row("bad.mp4")).to_be_visible()
        path.unlink()
        self.video("bad.mp4")
        self.page.evaluate("() => { SM.watching = new Promise((r) => setTimeout(() => { SM.watching = null; r(); }, 800)); }")
        self.row("bad.mp4").get_by_role("button", name="Try again").click()
        expect(self.box).to_be_hidden()
        expect(self.page.locator("#toast")).to_contain_text("Added 1 file")

    def test_startup_scan_only_says_so(self):
        # The page opens while the scan at start-up is still running.
        done = self.page.request.get(self.url + "/api/scan").json()
        replies = iter([{**done, "state": "scanning"}] * 2)
        self.page.route(self.url + "/api/scan", lambda route: route.fulfill(json=next(replies, done)))
        self.page.reload()
        toast = self.page.locator("#toast")
        expect(toast).to_contain_text("1 problem")
        expect(self.box).to_be_hidden()
        toast.get_by_role("button", name="Show").click()
        expect(self.row("bad.mp4")).to_be_visible()
