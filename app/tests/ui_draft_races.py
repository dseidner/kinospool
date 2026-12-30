"""A late analysis result must never write into a different visit or replace another tab's work."""
import re

from .ui import B, UI, expect

SUGGESTION = {"kind": "scored", "rank": 1, "inFrame": 0, "frames": 30, "crop": {"x": 0.5, "y": 0.5, "zoom": 1},
              "scores": {"overall": 2}, "reasons": []}
READY = {"optedIn": True, "total": 2, "done": 2, "running": False, "active": [], "failed": {},
         "results": {"v_a.mov": [SUGGESTION]}}


class DraftRaces(UI):
    expected_failure = "No failure expected"

    def seed(self):
        self.recut = B.E.duplicate_project(B.PID, "recut", "Recut")

    @property
    def edits_url(self):
        return f"{self.url}/api/p/{B.PID}/edits/{B.JAN}"

    def expected_console_error(self, msg):
        return (msg.location.get("url") == self.edits_url and msg.text.startswith("Failed to load resource:")
                and self.expected_failure in msg.text)

    def hold_analysis(self, post=False):
        url = f"{self.url}/api/p/{B.PID}/suggest/{B.JAN}"
        held = []

        def respond(route):
            if route.request.method == "POST" and not route.request.post_data_json["on"]:
                route.fulfill(json={**READY, "optedIn": False, "results": {}})
            elif route.request.method == "POST" and not post:
                route.fulfill(json={**READY, "done": 1, "running": True, "active": ["v_a.mov"], "results": {}})
            elif not held:
                held.append(route)
            else:
                route.fulfill(json=READY)

        self.page.route(url, respond)
        with self.page.expect_request(lambda r: r.url == url and r.method == ("POST" if post else "GET")):
            self.page.locator("#draftMonth").click()
        expect(self.page.locator("#draftCancel")).to_be_visible()
        if not post:
            expect(self.page.locator("#draftStatus")).to_contain_text(re.compile(r"1\s*(?:/|of)\s*2"))
        return held[0]

    def assert_ignored(self, pending):
        pending.fulfill(json=READY)
        self.page.wait_for_timeout(500)  # twice the autosave delay
        expect(self.page.locator("#cull")).to_be_hidden()
        expect(self.page.locator("#draftCancel")).to_be_hidden()
        expect(self.rows).to_have_count(0)
        self.assertEqual(B.E.load(B.PROJ, B.JAN)["picks"], [])

    def test_cancel_before_analysis_reply(self):
        pending = self.hold_analysis(post=True)
        self.assertTrue(pending.request.post_data_json["on"])
        with self.page.expect_request(lambda r: r.url == pending.request.url and r.method == "POST"
                                      and r.post_data_json.get("on") is False):
            self.page.locator("#draftCancel").click()
            self.assert_ignored(pending)

    def test_leave_and_revisit_month_before_reply(self):
        pending = self.hold_analysis()
        nav = self.page.locator("#months")
        nav.get_by_role("button", name="Feb", exact=True).click()
        expect(self.card("feb_j.mov")).to_be_visible()
        nav.get_by_role("button", name="Jan", exact=True).click()
        expect(self.card("v_a.mov")).to_be_visible()
        self.assert_ignored(pending)
        self.assertEqual(B.E.load(B.PROJ, B.FEB)["picks"], [])

    def test_switch_project_before_reply(self):
        pending = self.hold_analysis()
        page = self.page
        url = self.url + "/api/p/recut/open"
        switching = []
        page.route(url, lambda r: switching.append(r), times=1)
        page.locator("#projBtn").click()
        with page.expect_request(url):
            page.locator("#projMenu").get_by_text("Recut", exact=True).click()
        # The old page is still alive while the new project opens.
        self.assert_ignored(pending)
        switching[0].continue_()
        expect(page.locator("#projName")).to_have_text("Recut")
        expect(self.card("v_a.mov")).to_be_visible()
        expect(self.rows).to_have_count(0)
        self.assertEqual(B.E.load(self.recut, B.JAN)["picks"], [])

    def test_failed_draft_save_retries(self):
        self.expected_failure = "503"
        self.page.route(self.edits_url, lambda r: r.fulfill(status=503, body="Busy"), times=1)
        self.hold_analysis(post=True).fulfill(json=READY)
        expect(self.page.locator("#saveState")).to_have_attribute("aria-label", "Not saved, retrying")
        expect(self.rows).to_have_count(1)
        expect(self.page.locator("#cull")).to_be_hidden()
        self.assertEqual(B.E.load(B.PROJ, B.JAN)["picks"], [])
        self.assertEqual([(p["source"], p.get("draft")) for p in self.saved()], [("v_a.mov", True)])

    def test_another_tab_saves_during_analysis(self):
        pending = self.hold_analysis()
        other = self.context.new_page()
        other.goto(self.page.url)
        other.locator('#days .clip[data-name="h_b.mov"] .pickbtn').click()
        self.wait_saved("#saveState", other)
        self.page.bring_to_front()
        path = B.E.edits_path(B.PROJ, B.JAN)
        before = path.read_bytes()
        self.expected_failure = "409"
        pending.fulfill(json=READY)
        expect(self.page.locator("#monthConflict")).to_be_visible()
        expect(self.page.locator("#cull")).to_be_hidden()
        self.page.locator("#loadLatest").click()
        expect(self.rows).to_have_count(1)
        expect(self.rows).to_contain_text("Jan 6")
        self.key("Meta+z")
        expect(self.rows).to_have_count(1)
        self.assertEqual(path.read_bytes(), before)

    def test_pick_removed_during_analysis_stays_removed(self):
        self.card("v_a.mov").locator(".pickbtn").click()
        self.wait_saved("#saveState")
        pending = self.hold_analysis()
        self.key("Delete")
        expect(self.rows).to_have_count(0)
        pending.fulfill(json=READY)
        expect(self.page.locator("#draftCancel")).to_be_hidden()
        self.assertEqual(self.saved(), [])

    def test_working_on_a_clip_is_not_interrupted(self):
        self.cue("h_b.mov")
        pending = self.hold_analysis()
        self.key("ArrowRight")                           # the same cue, adjusted
        pending.fulfill(json=READY)
        expect(self.page.locator("#draftBar")).to_contain_text("Added 1 auto-pick")
        self.assertEqual([(p["source"], p.get("draft")) for p in self.saved()], [("v_a.mov", True)])
        expect(self.page.locator("#cull")).to_be_hidden()
        expect(self.page.locator("#previewBody")).to_have_attribute("data-mode", "cue")
