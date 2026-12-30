"""A tab may only replace the month it actually read or last saved."""
import re

from .ui import B, UI, expect


class MonthRevisions(UI):
    def seed(self):
        B.save_month(B.JAN, [B.pick("v_a.mov", 15)])
        B.E.duplicate_project(B.PID, "recut", "Recut")

    @property
    def edits_url(self):
        return f"{self.url}/api/p/{B.PID}/edits/{B.JAN}"

    def expected_console_error(self, msg):
        url = msg.location.get("url")
        if not msg.text.startswith("Failed to load resource:"):
            return False
        if "409" in msg.text:
            return url in (self.edits_url, self.edits_url + "/check")
        return (url == self.edits_url and self.losing_reply
                and ("ERR_FAILED" in msg.text or "Load failed" in msg.text))

    losing_reply = False

    def add_in_another_tab(self):
        other = self.context.new_page()
        other.goto(self.page.url)
        expect(other.locator("#pickList li[data-id]")).to_have_count(1)
        other.locator('#days .clip[data-name="h_b.mov"] .pickbtn').click()
        expect(other.locator("#pickList li[data-id]")).to_have_count(2)
        expect(other.locator("#saveState")).to_have_attribute("data-state", "saved")
        picks = B.E.load(B.PROJ, B.JAN)["picks"]
        self.assertEqual([p["source"] for p in picks], ["v_a.mov", "h_b.mov"])
        self.page.bring_to_front()
        return picks

    def test_stale_tab_stops_until_load_latest(self):
        page = self.page
        latest = self.add_in_another_tab()
        path = B.E.edits_path(B.PROJ, B.JAN)
        before = path.read_bytes()
        writes = []
        page.on("request", lambda r: writes.append(r.url) if r.method in ("POST", "PUT") else None)
        with page.expect_response(self.edits_url) as failed:
            self.key("3")
        self.assertEqual(failed.value.status, 409)
        warning = page.locator("#monthConflict")
        expect(warning).to_be_visible()
        expect(warning).to_contain_text("another tab")
        expect(warning).to_contain_text(re.compile(r"unsaved.*(drop|discard|lost)|(drop|discard|lose).*unsaved", re.I))
        expect(self.rows).to_contain_text("45f")
        expect(page.locator("#saveState")).to_have_attribute("data-state", "error")

        page.locator("#renderBtn").click()
        self.key("y")
        expect(page).to_have_url(self.url + "/#" + B.JAN)
        page.locator("#months").get_by_role("button", name="Feb", exact=True).click()
        expect(page).to_have_url(self.url + "/#" + B.JAN)
        page.locator("#projBtn").click()
        page.locator("#projMenu").get_by_text("Recut", exact=True).click()
        self.key("2")  # Further input must not restart autosave.
        NO_RETRY_MS = 2200  # Longer than both the 250 ms debounce and the two-second retry.
        page.wait_for_timeout(NO_RETRY_MS)
        expect(page.locator("#renderModal")).to_be_hidden()
        expect(page.locator("#yr")).to_be_hidden()
        expect(page.locator("#months .on")).to_have_text("Jan")
        expect(page.locator("#projName")).to_have_text(B.PID)
        expect(warning).to_be_visible()
        self.assertEqual(writes, [self.edits_url], "A conflict must stop retries, rendering and project switches")
        self.assertEqual(path.read_bytes(), before)

        warning.get_by_role("button", name="Load latest version").click()
        expect(warning).to_be_hidden()
        expect(self.rows.locator(".pl-2")).to_have_text(["@ 0.5s · 30f", "@ 0s · 30f"])
        self.key("Meta+z")
        expect(self.rows).to_have_count(2)
        self.assertEqual(self.saved(), latest, "Undo must not resurrect the stale list")
        self.rows.first.click()
        self.key("3")
        latest[0]["frames"] = 45
        self.assertEqual(self.saved(), latest, "The recovered tab must save with the latest revision")
        page.locator("#months").get_by_role("button", name="Feb", exact=True).click()
        expect(self.card("feb_j.mov")).to_be_visible()

    def hold_reply(self):
        pending = []
        def intercept(route):
            pending.append(route)
            self.page.evaluate("window.testWriteHeld = true")

        self.page.route(self.edits_url, intercept, times=1)
        self.key("3")
        self.page.wait_for_function("window.testWriteHeld")
        route, = pending
        response = route.fetch(max_redirects=0)
        self.assertEqual(response.status, 200)
        self.assertEqual(B.E.load(B.PROJ, B.JAN)["picks"][0]["frames"], 45)
        expect(self.page.locator("#saveState")).to_have_attribute("data-state", "saving")
        return route, response

    def test_lost_reply_with_queued_edit(self):
        route, _ = self.hold_reply()
        self.losing_reply = True
        self.key("2")
        expect(self.rows).to_contain_text("60f")
        route.abort()
        self.assertEqual(self.saved()[0]["frames"], 60, "Losing the first reply must not lose the second edit")
        expect(self.page.locator("#monthConflict")).to_be_hidden()
        self.key("]")
        self.assertEqual(self.saved()[0]["crop"]["zoom"], 1.05)

    def test_lost_reply_with_intervening_save(self):
        route, _ = self.hold_reply()
        self.losing_reply = True
        latest = self.add_in_another_tab()
        self.key("2")
        route.abort()
        expect(self.page.locator("#monthConflict")).to_be_visible()
        self.assertEqual(B.E.load(B.PROJ, B.JAN)["picks"], latest,
                         "Recovery must not accept another tab's save as its own")

    def test_slow_reply_then_undo_and_redo(self):
        route, response = self.hold_reply()
        self.key("]")
        expect(self.page.locator("#zoomVal")).to_have_text("1.05×")
        route.fulfill(response=response)
        self.assertEqual(self.saved()[0]["crop"]["zoom"], 1.05)
        self.key("Meta+z")
        self.assertEqual(self.saved()[0]["crop"]["zoom"], 1)
        self.key("Meta+Shift+z")
        self.assertEqual(self.saved()[0]["crop"]["zoom"], 1.05)

    def test_lost_reply_without_new_changes(self):
        route, _ = self.hold_reply()
        self.losing_reply = True
        path = B.E.edits_path(B.PROJ, B.JAN)
        original = path.stat().st_ino
        route.abort()
        self.assertEqual(self.saved()[0]["frames"], 45)
        self.assertEqual(path.stat().st_ino, original, "A confirmed save was rewritten")
        self.key("2")
        self.assertEqual(self.saved()[0]["frames"], 60)
