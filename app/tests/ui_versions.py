"""An earlier version is one undo step. The tab's version and the backup must both still exist."""
import json

from .ui import B, UI, expect
from osad import longclips, year


class EarlierVersions(UI):
    def seed(self):
        self.month = B.E.edits_path(B.PROJ, B.JAN)
        self.old_picks = B.save_month(B.JAN, [B.pick("lost.mov", 8), B.pick("h_b.mov", 12, 45)], custom=True)
        self.now = B.save_month(B.JAN, [B.pick("v_a.mov", 12)])
        self.snapshot = next(B.PROJ.history_dir.glob(B.JAN + ".*.json"))
        # Also exercise the earlier naming scheme, without microseconds.
        self.snapshot = self.snapshot.rename(B.PROJ.history_dir / f"{B.JAN}.20250102-123456.json")
        longclips.save(B.PROJ, {"clips": [{"id": "lc_earlier", "name": "Earlier", "source": "h_b.mov", "frames": 45}]})
        longclips.save(B.PROJ, {"clips": [{"id": "lc_now", "name": "Now", "source": "v_a.mov", "frames": 60}]})
        year.save(B.PROJ, {"longClips": [{"id": "lc_now", "after": "start"}], "skip": [B.JAN], "musicGain": -13})
        year.save(B.PROJ, {"longClips": [{"id": "lc_now", "after": "start"}], "musicGain": -9})

    def expected_console_error(self, msg):
        return (msg.location.get("url") == f"{self.url}/api/p/{B.PID}/history/{B.JAN}"
                and msg.text.startswith("Failed to load resource:") and ("409" in msg.text or "400" in msg.text))

    def choose(self, editor="month"):
        self.page.locator(f"#{editor}Versions").click()
        self.listing = self.page.locator("#versionsList")
        if editor == "month":
            expect(self.listing).to_contain_text("12:34:56")
            expect(self.listing).to_contain_text("2 picks")
        self.listing.get_by_role("button", name="Restore…", exact=True).last.click()
        self.confirm = self.listing.get_by_role("button", name="Restore", exact=True)
        expect(self.confirm).to_be_visible()

    def restore(self, editor):
        self.choose(editor)
        self.confirm.click()
        expect(self.page.locator("#versionsModal")).to_be_hidden()

    def backed_up(self, path, before):
        self.assertIn(before, [f.read_bytes() for f in B.PROJ.history_dir.glob(f"{path.stem}.*.json")])

    def test_restore_cancel_and_undo(self):
        before = self.month.read_bytes()
        self.choose()
        self.listing.get_by_role("button", name="Cancel").click()
        expect(self.confirm).to_be_hidden()
        self.key("Escape")
        self.assertEqual(self.month.read_bytes(), before)
        self.assertEqual(len(list(B.PROJ.history_dir.glob(B.JAN + ".*.json"))), 1)
        self.restore("month")
        expect(self.rows).to_contain_text("45f")
        expect(self.page.locator("#orphans")).to_contain_text("1 pick set aside")
        self.assertEqual(self.saved(), self.old_picks["picks"])
        self.backed_up(self.month, before)
        self.key("Meta+z")
        expect(self.page.locator("#orphans")).to_be_hidden()
        self.assertEqual(self.saved(), self.now["picks"])

    def test_long_restore_and_undo(self):
        before = B.PROJ.long_clips_file.read_bytes()
        self.key("l")
        name = self.page.locator("#lcName")
        expect(name).to_have_value("Now")
        self.restore("lc")
        expect(name).to_have_value("Earlier")
        self.wait_saved("#lcSave")
        self.assertEqual(longclips.load(B.PROJ)["clips"][0]["source"], "h_b.mov")
        self.backed_up(B.PROJ.long_clips_file, before)
        self.key("Meta+z")
        expect(name).to_have_value("Now")
        self.wait_saved("#lcSave")
        self.assertEqual(longclips.load(B.PROJ)["clips"][0]["source"], "v_a.mov")

    def test_full_restore_and_undo(self):
        before = B.PROJ.year_file.read_bytes()
        self.key("y")
        lane = self.page.locator("#yrLaneVid .nm")
        expect(lane).to_have_text(["Now", "Jan"])
        self.restore("yr")
        expect(lane).to_have_text(["Now"])
        self.wait_saved("#yrSave")
        self.assertEqual(year.load(B.PROJ)["musicGain"], -13)
        self.backed_up(B.PROJ.year_file, before)
        self.key("Meta+z")
        expect(lane).to_have_text(["Now", "Jan"])
        self.wait_saved("#yrSave")
        self.assertEqual(year.load(B.PROJ)["musicGain"], -9)

    def test_changed_backup_and_recovery(self):
        before = self.month.read_bytes()
        raw = self.snapshot.read_bytes()
        self.choose()
        self.snapshot.write_text(json.dumps(B.E.empty(B.JAN)))  # valid, but not the edit shown
        self.confirm.click()
        expect(self.listing.get_by_role("alert")).to_be_visible()
        self.assertEqual(self.month.read_bytes(), before)
        self.key("Escape")
        self.snapshot.write_bytes(raw)
        self.restore("month")
        self.assertEqual(self.saved(), self.old_picks["picks"])

    def test_stale_restore(self):
        self.choose()
        other = self.context.new_page()
        other.goto(self.page.url)
        other.locator('#days .clip[data-name="h_b.mov"] .pickbtn').click()
        self.wait_saved("#saveState", other)
        latest = self.month.read_bytes()
        self.page.bring_to_front()
        self.confirm.click()
        expect(self.listing.get_by_role("alert")).to_be_visible()
        self.key("Escape")
        self.assertEqual(self.month.read_bytes(), latest)
        self.page.locator("#monthConflict").get_by_role("button", name="Load latest version").click()
        expect(self.rows).to_have_count(2)
        self.assertEqual(self.saved(), json.loads(latest)["picks"])

    def test_damaged_and_linked_backups(self):
        bad = B.PROJ.history_dir / f"{B.JAN}.20240102-123456.json"
        bad.write_text('{"picks":[{}]}')
        linked = B.PROJ.history_dir / f"{B.JAN}.20240103-123456.json"
        linked.symlink_to(self.month)
        self.page.locator("#monthVersions").click()
        box = self.page.locator("#versionsList")
        expect(box.get_by_role("button", name="Restore…", exact=True)).to_have_count(1)
        expect(box.get_by_role("alert")).to_contain_text("could not be read")

    def test_restore_oldest_after_lost_reply(self):
        before = self.month.read_bytes()
        for day in range(3, 3 + B.E.HISTORY_KEEP - 1):
            (B.PROJ.history_dir / f"{B.JAN}.202501{day:02d}-123456.json").write_text(json.dumps(B.E.empty(B.JAN)))
        self.choose()

        def lose_reply(route):
            result = route.fetch()
            self.assertEqual(result.status, 200)
            route.fulfill(status=400, json={"error": "Could not retrieve version."})

        self.page.route(f"{self.url}/api/p/{B.PID}/history/{B.JAN}", lose_reply, times=1)
        self.confirm.click()
        expect(self.listing.get_by_role("alert")).to_contain_text("Could not retrieve")
        self.assertEqual(self.month.read_bytes(), before)
        self.backed_up(self.month, before)
        self.assertTrue(self.snapshot.exists(), "Preparing a restore must keep the file being restored")
        self.key("Escape")
        self.restore("month")
        self.assertEqual(self.saved(), self.old_picks["picks"])
        files = list(B.PROJ.history_dir.glob(B.JAN + ".*.json"))
        self.assertEqual(len(files), B.E.HISTORY_KEEP)
        self.assertEqual(sum(f.read_bytes() == before for f in files), 1)


class HiddenVersion(UI):
    def seed(self):
        self.addCleanup(B.set_video, show="all")
        B.set_video(show="vertical")
        self.old = B.save_month(B.JAN, [B.pick("h_b.mov", 12, 45)])
        self.now = B.save_month(B.JAN, [B.pick("v_a.mov", 15)])

    def test_restore_other_shape(self):
        page = self.page
        expect(self.card("h_b.mov")).to_have_count(0)
        page.locator("#monthVersions").click()
        box = page.locator("#versionsList")
        box.get_by_role("button", name="Restore…", exact=True).click()
        box.get_by_role("button", name="Restore", exact=True).click()
        expect(page.locator("#versionsModal")).to_be_hidden()
        expect(self.rows).to_contain_text("45f")
        expect(self.card("h_b.mov")).to_be_visible()
        expect(page.locator("#orphans")).to_be_hidden()
        self.assertEqual(self.saved(), self.old["picks"])
        self.key("Meta+z")
        self.assertEqual(self.saved(), self.now["picks"])
        self.key("Meta+Shift+z")
        self.assertEqual(self.saved(), self.old["picks"])
        page.reload()
        expect(self.rows).to_contain_text("45f")
        expect(page.locator("#orphans")).to_be_hidden()


class VersionDescriptions(UI):
    def seed(self):
        B.save_month(B.JAN, [B.pick("v_a.mov", 3, frames=60)])
        B.save_month(B.JAN, [B.pick("v_a.mov", 3)])
        B.E.snapshot(B.PROJ, B.E.edits_path(B.PROJ, B.JAN), force=True)
        clip = {"id": "lc_one", "source": "v_a.mov", "frames": 45}
        longclips.save(B.PROJ, {"clips": [clip]})
        longclips.save(B.PROJ, {"clips": [dict(clip, inFrame=4, gain=2, fit="fit")]})

    def test_review_month_length(self):
        self.page.locator("#monthVersions").click()
        expect(self.page.locator(".version-row").last).to_contain_text("length")

    def test_review_identical_snapshot(self):
        self.page.locator("#monthVersions").click()
        same = self.page.locator(".version-row").filter(has_text="Same as now")
        expect(same).to_be_visible()
        expect(same.get_by_role("button")).to_have_count(0)
        expect(self.page.locator("#versionsList button")).to_have_count(1)

    def test_review_long_clip_changes(self):
        self.key("l")
        self.page.locator("#lcVersions").click()
        row = self.page.locator(".version-row")
        for change in ("start", "framing", "sound"):
            expect(row).to_contain_text(change)
