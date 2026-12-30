"""Save failures must stay visible and recover without losing edits."""
from .ui import B, UI, expect


class SaveCase(UI):
    expected_failure = "No failure expected"

    def seed(self):
        B.save_month(B.JAN, [B.pick("v_a.mov", 15)])

    @property
    def edits_url(self):
        return f"{self.url}/api/p/{B.PID}/edits/{B.JAN}"

    def expected_console_error(self, msg):
        return (msg.location.get("url") == self.edits_url and msg.text.startswith("Failed to load resource:")
                and self.expected_failure in msg.text)


class InterruptedSave(SaveCase):
    def test_failed_save_retries(self):
        self.expected_failure = "503"
        self.page.route(self.edits_url, lambda route: route.fulfill(status=503, body="Busy"), times=1)
        self.key("3")
        status = self.page.locator("#saveState")
        expect(status).to_have_attribute("aria-label", "Not saved, retrying")
        expect(self.rows).to_contain_text("45f")
        self.assertEqual(B.E.load(B.PROJ, B.JAN)["picks"][0]["frames"], 30, "Failed write changed disk")
        self.assertEqual(self.saved()[0]["frames"], 45, "Retry did not save the changed length")

    def test_saving_month_warns_on_close(self):
        pending = []
        self.page.route(self.edits_url, lambda r: pending.append(r), times=1)
        with self.page.expect_request(self.edits_url):
            self.key("3")
        expect(self.page.locator("#saveState")).to_have_attribute("data-state", "saving")
        self.cancel_close()
        expect(self.rows).to_contain_text("45f")
        self.assertEqual(B.E.load(B.PROJ, B.JAN)["picks"][0]["frames"], 30)
        pending[0].continue_()
        self.assertEqual(self.saved()[0]["frames"], 45, "Canceling close should let the save finish")

    def test_stopped_server_warns_before_leaving(self):
        self.key("3")
        self.assertEqual(self.saved()[0]["frames"], 45)
        self.expected_failure = ("Could not connect to the server" if self.browser.browser_type.name == "webkit"
                                 else "ERR_CONNECTION_REFUSED")
        self.stop_server()
        self.key("2")
        expect(self.page.locator("#saveState")).to_have_attribute("data-state", "error")
        self.cancel_close()
        expect(self.rows, "Cancelling must keep the unsaved change").to_contain_text("60f")
        self.assertEqual(B.E.load(B.PROJ, B.JAN)["picks"][0]["frames"], 45)


class MonthWrites(SaveCase):
    def seed(self):
        super().seed()
        B.save_month(B.FEB, [B.pick("feb_j.mov", 3)])

    def test_switch_cancels_old_autosave(self):
        page = self.page
        url = f"{self.url}/api/p/{B.PID}/month/{B.FEB}"
        held, writes = [], []
        page.route(url, lambda r: held.append(r))
        page.on("request", lambda r: writes.append(r.url) if r.method == "PUT" else None)
        feb = page.locator("#months").get_by_role("button", name="Feb", exact=True)
        self.key("3")
        with page.expect_request(url):
            feb.click()
        try:
            expect(page.locator("#months .on")).to_have_text("Feb")
            NO_SECOND_SAVE_MS = 600  # More than two 250 ms debounce intervals.
            page.wait_for_timeout(NO_SECOND_SAVE_MS)
            self.assertEqual(writes, [self.edits_url], "A January timer wrote to the month being opened")
        finally:
            held[0].continue_()
        expect(self.rows).to_contain_text("Feb 10")
        self.assertEqual(self.saved(B.FEB)[0]["source"], "feb_j.mov")
        self.assertEqual(B.E.load(B.PROJ, B.JAN)["picks"][0]["frames"], 45)

    def test_failed_switch_keeps_unsaved_month(self):
        page = self.page
        self.expected_failure = "503"
        page.route(self.edits_url, lambda r: r.fulfill(status=503, body="Busy"))
        self.key("3")
        expect(page.locator("#saveState")).to_have_attribute("data-state", "error")
        feb = page.locator("#months").get_by_role("button", name="Feb", exact=True)
        with page.expect_response(self.edits_url):
            feb.click()
        expect(page.locator("#toast")).to_contain_text("could not be saved")
        expect(page.locator("#months .on")).to_have_text("Jan")
        expect(self.rows).to_contain_text("45f")
        page.unroute(self.edits_url)
        feb.click()
        expect(self.rows).to_contain_text("Feb 10")
        self.assertEqual(B.E.load(B.PROJ, B.JAN)["picks"][0]["frames"], 45,
                         "Switching after recovery lost the edited length")


class RenderSaveBarrier(SaveCase):
    def test_render_waits_for_pending_write(self):
        from . import measure as M

        page = self.page
        held, renders = [], []
        page.route(self.edits_url, lambda r: held.append(r), times=1)
        url = f"{self.url}/api/p/{B.PID}/render/{B.JAN}"
        page.on("request", lambda r: renders.append(r.url) if r.method == "POST" and r.url == url else None)
        with page.expect_request(self.edits_url):
            self.key("3")
        try:
            expect(self.rows).to_contain_text("45f")
            page.locator("#renderBtn").click()
            NO_EARLY_RENDER_MS = 500  # The save is deliberately still in flight.
            page.wait_for_timeout(NO_EARLY_RENDER_MS)
            self.assertFalse(renders, "Render started before the edited length reached disk")
        finally:
            held[0].continue_()
        expect(page.locator("#rmFoot")).to_contain_text("Rendered", timeout=60000)
        frames = M.frame_codes(B.PROJ.renders_dir / f"{B.JAN}.mp4")
        self.assertEqual(len(frames), 45, "Render used the old one-second cut")

    def fail_write(self):
        self.expected_failure = "503"
        self.page.route(self.edits_url, lambda r: r.fulfill(status=503, body="Busy"))
        self.key("3")
        expect(self.page.locator("#saveState")).to_have_attribute("data-state", "error")
        expect(self.rows).to_contain_text("45f")

    def test_failed_write_blocks_render(self):
        self.fail_write()
        self.page.locator("#renderBtn").click()
        expect(self.page.locator("#toast"), "Render should explain the failed save").to_contain_text("could not be saved")
        expect(self.page.locator("#renderModal")).to_be_hidden()
        expect(self.rows).to_contain_text("45f")

    def test_failed_write_blocks_full(self):
        self.fail_write()
        self.key("y")
        expect(self.page.locator("#toast"), "Full should explain the failed save").to_contain_text("could not be saved")
        expect(self.page.locator("#yr")).to_be_hidden()
        expect(self.page).to_have_url(self.url + "/#" + B.JAN)
        expect(self.rows).to_contain_text("45f")


class EditorWrites(UI):
    failed_url = None

    def seed(self):
        from osad import longclips, year

        B.save_month(B.JAN, [B.pick("v_a.mov", 5, 9)])
        B.save_month(B.FEB, [B.pick("feb_j.mov", 6, 12)])
        longclips.save(B.PROJ, {"clips": [{"id": "lc_demo", "name": "Demo", "source": "v_a.mov",
                                          "inFrame": 0, "frames": 120}]})
        year.save(B.PROJ, {"resolution": 720})

    def fail_editor_save(self, resource):
        self.failed_url = f"{self.url}/api/p/{B.PID}/{resource}"
        self.page.route(self.failed_url, lambda r: r.fulfill(status=503, body="Synthetic save failure")
                        if r.request.method in {"PUT", "POST"} else r.continue_())

    def expected_console_error(self, msg):
        if not self.failed_url:
            return False
        return ((msg.location.get("url") == self.failed_url and msg.text.startswith("Failed to load resource:")
                 and "503" in msg.text) or msg.text.startswith("Error: 503 Synthetic save failure"))

    def check_blocked(self, selector):
        jobs = []
        self.page.on("request", lambda r: jobs.append(r.url) if r.method == "POST" and r.url.endswith("/render") else None)
        self.page.locator(selector).click()
        expect(self.page.locator("#toast"), "Explain why the render was blocked").to_contain_text("could not be saved")
        expect(self.page.locator("#renderModal")).to_be_hidden()
        self.assertFalse(jobs, "A render started with the old edits")

    def trim_long(self):
        self.key("l")
        expect(self.page.locator("#lcTlInfo")).to_contain_text("4.0 s kept")
        expect(self.page.locator("#lcMsg")).to_be_hidden()
        self.fail_editor_save("longclips")
        self.key("Home")
        self.key("Shift+ArrowRight")
        self.key("i")
        expect(self.page.locator("#lcSave")).to_have_attribute("data-state", "error")

    def exclude_february(self):
        self.key("y")
        labels = self.page.locator("#yrLaneVid .nm")
        expect(labels).to_have_text(["Jan", "Feb"])
        self.fail_editor_save("year")
        self.page.locator("#yrMonths .yr-mrow").filter(has_text="February").locator(".sw").click()
        expect(self.page.locator("#yrSave")).to_have_attribute("data-state", "error")
        return labels


class ExportWrites(EditorWrites):
    def test_failed_exclusion_blocks_single_month_render(self):
        self.exclude_february()
        renders = []
        self.page.on("request", lambda r: renders.append(r.url)
                     if r.method == "POST" and r.url.endswith("/render/" + B.JAN) else None)
        self.page.locator("#yrMonths .yr-mrow").filter(has_text="January").get_by_role(
            "button", name="Render", exact=True).click()
        expect(self.page.locator("#toast")).to_contain_text("could not be saved")
        self.assertFalse(renders, "Full launched a render after its save failed")

    def test_failed_trim_blocks_long_render(self):
        self.trim_long()
        self.check_blocked("#lcRender")
        expect(self.page.locator("#lcTlInfo")).to_contain_text("3.0 s kept")

    def test_failed_exclusion_blocks_export(self):
        labels = self.exclude_february()
        self.check_blocked("#yrExport")
        expect(labels).to_have_text(["Jan"])


class FullTrimWrites(EditorWrites):
    def seed(self):
        from osad import longclips, year

        B.save_month(B.JAN, [B.pick("v_a.mov", 5, 9)])
        longclips.save(B.PROJ, {"clips": [{"id": "lc_demo", "name": "Demo", "source": "v_a.mov",
                                          "inFrame": 0, "frames": 60}]})
        year.save(B.PROJ, {"resolution": 720, "longClips": [{"id": "lc_demo", "after": "start"}]})

    def trim_one_second(self):
        self.key("y")
        expect(self.page.locator("#yrLaneVid .nm")).to_have_text(["Demo", "Jan"])
        self.page.locator("#yrLaneVid .yr-item").first.click()
        self.key("Home")
        self.key("ArrowRight")
        self.key("i")
        expect(self.page.locator("#yrSum")).to_contain_text("1.3")

    def test_failed_clip_save_blocks_export(self):
        self.fail_editor_save("longclips")
        self.trim_one_second()
        expect(self.page.locator("#yrSave")).to_have_attribute("data-state", "error")
        self.check_blocked("#yrExport")

    def test_export_waits_for_long_trim(self):
        from . import measure as M

        page = self.page
        url = f"{self.url}/api/p/{B.PID}/longclips"
        held, jobs = [], []
        page.on("request", lambda r: jobs.append(r.url) if r.method == "POST" and r.url.endswith("/year/render") else None)
        page.route(url, lambda r: held.append(r) if r.request.method == "PUT" and not held else r.continue_())
        with page.expect_request(lambda r: r.url == url and r.method == "PUT"):
            self.trim_one_second()
        try:
            page.locator("#yrExport").click()
            NO_EARLY_EXPORT_MS = 500  # Hold the write well past the export button's click handler.
            page.wait_for_timeout(NO_EARLY_EXPORT_MS)
            self.assertFalse(jobs, "Full started exporting while the clip trim was still in flight")
        finally:
            held[0].continue_()
        expect(page.locator("#rmFoot")).to_contain_text("full-720p.mp4", timeout=60000)
        codes = M.frame_codes(B.PROJ.renders_dir / "full-720p.mp4", size=(720, 1280))
        self.assertEqual(len(codes), 39, "Expected the trimmed 30 frames and nine January frames")


class UnsavedEditors(EditorWrites):
    def test_failed_long_save_warns_on_close(self):
        self.trim_long()
        self.cancel_close()
        expect(self.page.locator("#lcTlInfo")).to_contain_text("3.0 s kept")

    def test_failed_full_save_warns_on_close(self):
        labels = self.exclude_february()
        self.cancel_close()
        expect(labels).to_have_text(["Jan"])


class FullSaveStatus(EditorWrites):
    def seed(self):
        from osad import year
        super().seed()
        year.save(B.PROJ, {"longClips": [{"id": "lc_demo", "after": "start"}]})

    def check_error_survives(self, failed, saved):
        from osad import longclips, year

        def edit(resource):
            if resource == "year":
                self.page.locator("#yrMonths .yr-mrow").filter(has_text="February").locator(".sw").click()
            else:
                self.page.locator("#yrLaneVid .yr-item").first.click()
                self.key("Home")
                self.key("ArrowRight")
                self.key("i")

        self.key("y")
        labels = self.page.locator("#yrLaneVid .nm")
        expect(labels).to_have_text(["Demo", "Jan", "Feb"])
        self.fail_editor_save(failed)
        edit(failed)
        status = self.page.locator("#yrSave")
        expect(status).to_have_attribute("data-state", "error")
        url = f"{self.url}/api/p/{B.PID}/{saved}"
        with self.page.expect_request_finished(lambda r: r.url == url and r.method == "PUT"):
            edit(saved)
        expect(labels).to_have_text(["Demo", "Jan"])
        self.assertEqual(longclips.load(B.PROJ)["clips"][0]["frames"], 90 if saved == "longclips" else 120)
        self.assertEqual(year.load(B.PROJ)["skip"], [B.FEB] if saved == "year" else [])
        expect(status, f"Saving {saved} hid an unresolved {failed} error").to_have_attribute("data-state", "error")
        self.page.unroute(self.failed_url)
        self.key("Meta+z")
        self.key("Meta+z")
        expect(status, "Saving both edits after recovery should clear the warning").to_have_attribute("data-state", "saved")
        self.assertEqual(longclips.load(B.PROJ)["clips"][0]["frames"], 120)
        self.assertEqual(year.load(B.PROJ)["skip"], [])

    def test_full_keeps_clip_save_error(self):
        self.check_error_survives("longclips", "year")

    def test_full_keeps_month_list_save_error(self):
        self.check_error_survives("year", "longclips")
