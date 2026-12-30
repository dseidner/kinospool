"""Settings can reclaim generated intermediates across projects without touching finished movies."""
from .ui import B, UI, expect, http


class Storage(UI):
    def seed(self):
        other = B.P.create("trip", "Trip", f"{B.FEB}-01", f"{B.FEB}-28")
        self.movies = {B.PROJ.renders_dir / f"{B.JAN}.mp4": b"month",
                       other.clips_dir / "lc_test.mp4": b"long",
                       B.PROJ.renders_dir / "full-4k.mp4": b"published",
                       other.renders_dir / "2031-year-720p.mp4": b"legacy"}
        self.cuts = [B.C.SEGMENT_DIR / (prefix + "a" * 20 + ".mov") for prefix in ("", "lc_")]
        for path, data in self.movies.items():
            path.write_bytes(data)
        for path in self.cuts:
            path.write_bytes(b"cut")
        self.keep = B.C.SEGMENT_DIR / "other.mov"
        self.keep.write_bytes(b"other")
        self.link = B.C.SEGMENT_DIR / ("b" * 20 + ".mov")
        self.link.symlink_to(B.SOURCE / "v_a.mov")

    def expected_console_error(self, msg):
        return ("400" in msg.text or "409" in msg.text) and msg.location.get("url") == self.url + "/api/storage"

    def open_storage(self):
        self.page.locator("#settingsBtn").click()
        self.page.locator("#setNav").get_by_role("button", name="Storage").click()
        self.panel = self.page.locator("#setStorage")
        for kind, size in [("segments", 6), ("renders", 9), ("exports", 15)]:
            self.check_size(kind, size)
        for kind in ("renders", "exports"):
            expect(self.panel.locator(f'[data-kind="{kind}"] button')).to_have_count(0)

    def check_size(self, kind, size):
        row = f'[data-kind="{kind}"]'
        exact = f'[title="{size} bytes"]'
        expect(self.panel.locator(f"{row}{exact}, {row} {exact}")).to_be_visible()

    def button(self, label):
        return self.panel.get_by_role("button", name=label, exact=True)

    def check_kept(self):
        for path, data in self.movies.items():
            self.assertEqual(path.read_bytes(), data)
        self.assertEqual(self.keep.read_bytes(), b"other")
        self.assertTrue(self.link.is_symlink())
        self.assertEqual(self.link.read_bytes(), (B.FXS.dir / "v_a.mov").read_bytes())

    def test_segments_link_failure_and_retry(self):
        self.open_storage()
        self.button("Clear trimmed copies").click()
        self.button("Cancel").click()
        self.button("Clear trimmed copies").click()
        cuts = B.C.SEGMENT_DIR
        moved = cuts.rename(cuts.with_name("saved-cuts"))
        try:
            cuts.symlink_to(moved)
            self.button("Clear now").click()
            expect(self.panel.get_by_role("alert")).to_contain_text("without links")
            for path in self.cuts:
                self.assertEqual(path.read_bytes(), b"cut")
        finally:
            if cuts.is_symlink():
                cuts.unlink()
            moved.rename(cuts)
        self.button("Clear trimmed copies").click()
        self.button("Clear now").click()
        self.check_size("segments", 0)
        self.assertFalse(any(path.exists() for path in self.cuts))
        self.assertTrue(any(B.C.PROXY_DIR.iterdir()))
        for kind in ("renders", "exports", "../projects"):
            self.assertEqual(http.call("POST", "/api/storage", {"kind": kind}, base=self.url)[0], 400)
        self.check_kept()

    def test_previews_clear_and_regenerate(self):
        self.open_storage()
        folders = [B.C.PROXY_DIR, B.C.STRIP_DIR, B.C.LOOP_DIR, B.C.FRAME_DIR]
        size = sum(p.stat().st_size for folder in folders for p in folder.iterdir())
        self.assertGreater(size, 0)
        self.check_size("previews", size)
        self.button("Clear previews").click()
        self.button("Cancel").click()
        self.check_size("previews", size)

        # Simulate another tab starting a render after the usage measurement.
        def busy(route):
            route.fulfill(status=409, json={"error": "Files are in use."})

        self.page.route(self.url + "/api/storage", busy, times=1)
        self.button("Clear previews").click()
        self.button("Clear now").click()
        expect(self.panel.get_by_role("alert")).to_contain_text("Files are in use.")
        self.assertEqual(sum(p.stat().st_size for folder in folders for p in folder.iterdir()), size)
        self.button("Clear previews").click()
        self.button("Clear now").click()
        self.check_size("previews", 0)
        self.assertFalse(any(p for folder in folders for p in folder.iterdir()))
        for path in self.cuts:
            self.assertEqual(path.read_bytes(), b"cut")
        self.check_kept()
        self.page.reload()
        expect(self.card("v_a.mov").locator(".strip:not(.loading)")).to_be_visible(timeout=30000)
        self.assertTrue(any(B.C.STRIP_DIR.glob("v_a.mov.*.jpg")))
