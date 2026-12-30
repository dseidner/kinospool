"""Do not prune a hand-made copy when preparing a restore."""
from .ui import B, UI, expect


class ManualBackup(UI):
    def seed(self):
        self.manual = B.PROJ.history_dir / f"{B.JAN}.000-my-copy.json"
        self.manual.write_bytes(b"private copy")
        B.save_month(B.JAN, [B.pick("v_a.mov", 6)])
        month = B.E.edits_path(B.PROJ, B.JAN)
        for i in range(1, B.E.HISTORY_KEEP):
            (B.PROJ.history_dir / f"{B.JAN}.202601{i:02}-010101.json").write_bytes(month.read_bytes())
        B.save_month(B.JAN, [B.pick("v_a.mov", 20)])

    def test_restore_preserves_manual_copy(self):
        self.page.locator("#monthVersions").click()
        box = self.page.locator("#versionsList")
        box.get_by_text("Restore…", exact=True).first.click()
        box.get_by_text("Restore", exact=True).click()
        expect(box).to_be_hidden()
        self.assertEqual(self.saved()[0]["inFrame"], 6)
        self.assertEqual(self.manual.read_bytes(), b"private copy")
