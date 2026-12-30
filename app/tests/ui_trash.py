"""The UI test server substitutes a private folder for the system Trash."""
import fcntl
import os
from .ui import B, UI, expect, http


class ProjectTrash(UI):
    def seed(self):
        B.save_month(B.JAN, [B.pick("v_a.mov", 15)])
        self.original = (B.SOURCE / "v_a.mov").read_bytes()
        self.copy = B.E.duplicate_project(B.PID, "recut", "Recut")
        self.before = B.E.edits_path(B.PROJ, B.JAN).read_bytes()
        self.bin = B.C.DATA / ".test-trash"

    def expected_console_error(self, msg):
        return (msg.location.get("url", "").endswith(("/trash", "/api/storage"))
                and ("400" in msg.text or "409" in msg.text))

    def confirm(self):
        page = self.page
        page.locator("#projBtn").click()
        page.locator("#projMenu").get_by_role("menuitem", name="Delete project…").click()
        dialog = page.locator("#projectModal")
        expect(dialog).to_contain_text(B.PROJ.name)
        expect(dialog).to_contain_text("Source clips")
        button = dialog.get_by_role("button", name="Move to Trash")
        expect(button).to_be_enabled()
        return button

    def test_cancel_other_tab_failure_retry(self):
        page = self.page
        self.confirm()
        page.locator("#projectModal").get_by_text("Cancel").click()
        self.assertFalse(self.bin.exists())
        other = self.context.new_page()
        other.goto(self.url)
        expect(other.locator("#pickList li[data-id]")).to_have_count(1)
        self.confirm().click()
        error = page.locator("#projectModal [role=alert]")
        expect(error).to_contain_text("another tab")
        other.close()
        self.bin.write_text("unavailable")
        button = page.get_by_role("button", name="Move to Trash")
        button.click()
        expect(error).to_contain_text("Trash")
        self.assertEqual(B.E.edits_path(B.PROJ, B.JAN).read_bytes(), self.before)
        self.bin.unlink()
        button.click()
        expect(page.locator("#projName")).to_have_text("Recut")
        self.assertFalse(B.PROJ.dir.exists())
        self.assertEqual((self.bin / B.PID / "edits" / f"{B.JAN}.json").read_bytes(), self.before)
        self.assertEqual(B.E.edits_path(self.copy, B.JAN).read_bytes(), self.before)
        self.assertEqual((B.SOURCE / "v_a.mov").read_bytes(), self.original)
        new = {"name": B.PID, "start": B.JAN + "-01", "end": B.JAN + "-31"}
        status, doc, _ = http.call("POST", "/api/projects", new, base=self.url)
        self.assertEqual(status, 201)
        self.assertNotEqual(doc["id"], B.PID)
        self.assertEqual(http.call("PUT", f"/api/p/{B.PID}/edits/{B.JAN}", {"picks": []}, base=self.url)[0], 404)
        self.assertFalse(B.PROJ.dir.exists())

    def test_project_changed_while_the_dialog_was_open(self):
        """The first click says so. The next one is about the project as it is now, not about the old one for ever."""
        button = self.confirm()
        B.save_month(B.JAN, [B.pick("v_a.mov", 20)])
        button.click()
        expect(self.page.locator("#projectModal [role=alert]")).to_contain_text("The project changed")
        self.assertTrue(B.PROJ.dir.exists())
        expect(button).to_be_enabled()
        button.click()
        expect(self.page.locator("#projName")).to_have_text("Recut")
        self.assertFalse(B.PROJ.dir.exists())

    def test_cli_render_excludes_both_actions(self):
        path = B.C.SEGMENT_DIR / ("b" * 20 + ".mov")
        path.write_bytes(b"busy")
        fd = os.open(B.C.PROJECTS_DIR, os.O_RDONLY | os.O_DIRECTORY)
        try:
            fcntl.flock(fd, fcntl.LOCK_SH)
            self.confirm().click()
            expect(self.page.locator("#projectModal [role=alert]")).to_contain_text("in use")
            self.key("Escape")
            self.page.locator("#settingsBtn").click()
            self.page.locator('[data-tab="storage"]').click()
            self.page.get_by_text("Clear trimmed copies", exact=True).click()
            self.page.get_by_text("Clear now", exact=True).click()
            expect(self.page.locator("#setStorage [role=alert]")).to_contain_text("in use")
            self.assertEqual(path.read_bytes(), b"busy")
            self.assertFalse(self.bin.exists())
        finally:
            os.close(fd)
        self.page.get_by_text("Clear trimmed copies", exact=True).click()
        self.page.get_by_text("Clear now", exact=True).click()
        expect(self.page.locator('#setStorage [data-kind="segments"]')).to_contain_text("0 bytes")
        self.assertFalse(path.exists())


class ActiveRender(UI):
    def seed(self):
        B.save_month(B.JAN, [B.pick("v_a.mov", 5)])
        # Pause a real render after cutting but before ffmpeg opens the concat list.
        wrapper = B.C.DATA / "pause-join"
        wrapper.write_text("""#!/bin/zsh
if [[ "$*" == *".ffconcat"* ]]; then
    touch "$OSAD_DATA/waiting"
    for i in {1..300}; do [[ -f "$OSAD_DATA/resume" ]] && break; sleep .1; done
fi
exec "$REAL_FFMPEG" "$@"
""")
        wrapper.chmod(0o755)
        self.server_env = {"OSAD_FFMPEG": str(wrapper), "REAL_FFMPEG": B.C.FFMPEG}

    def test_running_render_blocks_clear_and_trash(self):
        base = f"/api/p/{B.PID}"
        url = base + "/render/" + B.JAN
        self.assertEqual(http.call("POST", url, base=self.url)[0], 200)
        try:
            http.wait_for((B.C.DATA / "waiting").exists, "join to begin", 20)
            cut, = B.C.SEGMENT_DIR.glob("*.mov")
            self.assertEqual(http.call("POST", "/api/storage", {"kind": "segments"}, base=self.url)[0], 409)
            self.assertTrue(cut.exists())
            data = http.call("GET", base + "/trash", base=self.url)[1]
            self.assertEqual(http.call("POST", base + "/trash", data, base=self.url)[0], 409)
            self.assertTrue(B.PROJ.file.exists())
        finally:
            (B.C.DATA / "resume").touch()
        http.wait_for(lambda: http.call("GET", url, base=self.url)[1]["state"] == "done", "render to finish", 20)
        self.assertEqual(http.call("POST", base + "/trash", data, base=self.url)[0], 400, "confirmation is stale")
        self.assertTrue((B.PROJ.renders_dir / (B.JAN + ".mp4")).is_file())
