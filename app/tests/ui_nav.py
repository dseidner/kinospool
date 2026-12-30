"""Moving between days and months without losing the context of an edit."""
from .ui import B, UI, expect


NO_LATE_UPDATE_MS = 350  # A stale reply must not replace March, including on the next paint.


class FooterKeys(UI):
    def seed(self):
        # Start on the silent fixture. Space should work without a headless audio device.
        B.save_month(B.JAN, [], hidden=["v_a.mov", "h_b.mov", "rot270_c.mov", "rot90_d.mov", "rot180_e.mov"])

    def test_footer_mouse_and_tab(self):
        days = self.page.locator("#pfDays")
        when = self.page.locator("#pWhen")
        video = self.page.locator("#video")
        days.click()
        expect(when).to_contain_text("Jan 10")
        expect(video).to_have_js_property("paused", False)
        self.key("Space")
        expect(video, "Space after a click should pause the preview").to_have_js_property("paused", True)
        self.key("Space")
        expect(video, "Space should resume the same cue").to_have_js_property("paused", False)
        self.key("Enter")
        expect(self.rows).to_have_count(1)
        expect(self.rows).to_contain_text("Jan 10")

        # Leave another unpicked cue ready, so a stolen Enter would add a second pick.
        days.click()
        expect(when).to_contain_text("Jan 11")
        # On macOS, WebKit uses Option+Tab to include buttons in keyboard navigation.
        tab = "Alt+Tab" if self.browser.browser_type.name == "webkit" else "Tab"
        days.press("Shift+" + tab)
        self.key(tab)
        expect(days).to_be_focused()
        for key, day in [("Enter", 12), ("Space", 13)]:
            self.key(key)
            expect(when, f"{key} should press the tabbed-to Days button").to_contain_text(f"Jan {day}")
            expect(self.rows).to_have_count(1)
        self.assertEqual([p["source"] for p in self.saved()], ["noaudio_f.mov"])


class Navigation(UI):
    def test_top_bar_and_footer(self):
        def controls(top):
            for header, footer in [("#cullBtn", "#pfCull"), ("#renderBtn", "#pfRender")]:
                bar, foot = self.page.locator(header), self.page.locator(footer)
                if top:
                    expect(bar).to_be_visible()
                    expect(bar).to_be_in_viewport(ratio=1)
                    expect(foot).to_be_hidden()
                else:
                    expect(bar).not_to_be_in_viewport()
                    expect(foot).to_be_visible()
                    expect(foot).to_be_in_viewport(ratio=1)

        strip = self.page.locator("#daystrip")
        controls(top=True)
        self.scroll_up(-1400)
        expect(strip).not_to_be_in_viewport()
        controls(top=False)
        self.scroll_up(70)
        expect(strip).to_be_in_viewport(ratio=1)
        controls(top=False)
        # Two short pulls in succession must count together.
        self.scroll_up(90)
        self.scroll_up(90)
        controls(top=True)
        self.scroll_up(-300)
        expect(strip).not_to_be_in_viewport()
        controls(top=False)

        # The jump is much longer than a manual pull, but stops below the top of the page.
        self.scroll_up(60)
        expect(strip).to_be_in_viewport(ratio=1)
        start = self.page.evaluate("scrollY")
        strip.locator(f'[data-date="{B.JAN}-05"]').click()
        expect(self.page.locator(f"#d-{B.JAN}-05"), "a day-strip click jumps up to its clips").to_be_in_viewport(ratio=1)
        self.page.wait_for_function("""id => {
            const day = document.getElementById(id);
            return Math.abs(day.getBoundingClientRect().top - parseFloat(getComputedStyle(day).scrollMarginTop)) < 1;
        }""", arg=f"d-{B.JAN}-05")
        end = self.page.evaluate("scrollY")
        self.assertGreater(start - end, 150, "the day jump must cross the manual scroll threshold")
        self.assertGreater(end, 60, "at the page start the header would be on screen anyway")
        controls(top=False)


class MonthSwitch(UI):
    def seed(self):
        B.save_month(B.MAR, [B.pick("filetime_k.mp4", 9)])

    def test_late_month(self):
        # Hold February's real answer until March is on screen.
        page = self.page
        nav = page.locator("#months")
        url = f"{self.url}/api/p/{B.PID}/month/{B.FEB}"

        def delay_february(route):
            response = route.fetch(max_redirects=0)
            self.card("filetime_k.mp4").wait_for()
            route.fulfill(response=response)

        page.route(url, delay_february)
        with page.expect_request(url):
            nav.get_by_role("button", name="Feb", exact=True).click()
        expect(nav.locator(".on")).to_have_text("Feb")
        with page.expect_request_finished(lambda req: req.url == url) as late:
            nav.get_by_role("button", name="Mar", exact=True).click()
        self.assertTrue(late.value.response().ok, "February should have arrived successfully but late")
        page.wait_for_timeout(NO_LATE_UPDATE_MS)
        expect(nav.locator(".on")).to_have_text("Mar")
        expect(page.locator("#days .clip")).to_have_count(1)
        expect(self.card("filetime_k.mp4")).to_be_visible()
        expect(self.rows).to_have_count(1)
        expect(self.rows).to_contain_text("Mar 15")
        expect(page.locator("#daystrip .picked")).to_have_attribute("data-date", f"{B.MAR}-15")
        expect(page.locator("#pfDays")).to_have_text("✓ All 1 day")
        expect(page.locator("#ringNum")).to_have_text("✓")
        expect(page.locator("#renderBtn")).to_have_attribute("title", "Render Mar")
        expect(page.locator("#renderBtn .rb-what")).to_have_text("Mar")
        expect(page.locator("#pfRender")).to_have_text("Render Mar")


class LoadingMonth(UI):
    def seed(self):
        B.save_month(B.JAN, [B.pick("v_a.mov", 12)])
        B.save_month(B.FEB, [B.pick("feb_j.mov", 15)])

    def visit(self, name):
        self.page.locator("#months").get_by_role("button", name=name, exact=True).click()

    def hold(self, month):
        url = f"{self.url}/api/p/{B.PID}/month/{month}"
        held = []
        self.page.route(url, lambda r: held.append(r), times=1)
        with self.page.expect_request(url):
            if month == B.JAN:
                self.page.reload(wait_until="commit")
            else:
                self.visit("Feb")
        expect(self.page.locator("#days")).to_contain_text("Scanning")
        return held[0]

    def test_no_edit_before_first_month(self):
        held = self.hold(B.JAN)
        try:
            self.page.locator("#chronoBtn").click(force=True)
            self.key("ArrowDown")
            self.key("Escape")
        finally:
            held.continue_()
        expect(self.rows).to_contain_text("Jan 5")

    def test_old_list_cannot_edit_next_month(self):
        held = self.hold(B.FEB)
        try:
            self.rows.first.hover(force=True)
            self.rows.first.locator(".ptrash").click(force=True)
            self.key("ArrowDown")
            self.key("Backspace")
            NO_AUTOSAVE_MS = 600  # Keep the fetch pending beyond the debounced write.
            self.page.wait_for_timeout(NO_AUTOSAVE_MS)
            self.assertEqual([p["source"] for p in B.E.load(B.PROJ, B.JAN)["picks"]], ["v_a.mov"],
                             "A click during loading removed the January pick")
            self.assertEqual([p["source"] for p in B.E.load(B.PROJ, B.FEB)["picks"]], ["feb_j.mov"],
                             "The previous month's controls erased February")
        finally:
            held.continue_()
        expect(self.rows).to_contain_text("Feb 10")

    def test_return_to_same_month_ignores_old_answer(self):
        held = self.hold(B.FEB)
        old = held.fetch(max_redirects=0)
        self.visit("Mar")
        expect(self.card("filetime_k.mp4")).to_be_visible()
        self.visit("Feb")
        expect(self.card("feb_j.mov")).to_be_visible()
        self.key("3")
        self.assertEqual(self.saved(B.FEB)[0]["frames"], 45)
        with self.page.expect_request_finished(lambda req: req.url == held.request.url):
            held.fulfill(response=old)
        self.page.wait_for_timeout(NO_LATE_UPDATE_MS)
        expect(self.rows, "An earlier February reply replaced the latest edit").to_contain_text("45f")


    def test_undo_cannot_cross_months(self):
        self.rows.first.locator(".ptrash").click()
        self.assertEqual(self.saved(), [])
        held = self.hold(B.FEB)
        try:
            self.page.locator("#toast button").click(force=True)
            expect(self.rows, "An old Undo action changed the list while switching months").to_have_count(0)
        finally:
            held.continue_()
        expect(self.rows).to_contain_text("Feb 10")
        self.assertEqual(B.E.load(B.PROJ, B.JAN)["picks"], [])

    def test_first_edit_in_next_month_is_undoable(self):
        # Keep both deletions inside the 900 ms edit grouping window, even on a slow browser.
        self.page.clock.set_fixed_time("2031-01-01T12:00:00Z")
        self.key("Delete")
        expect(self.rows).to_have_count(0)
        self.visit("Feb")
        expect(self.rows).to_contain_text("Feb 10")
        self.key("Delete")
        expect(self.rows).to_have_count(0)
        self.key("Meta+z")
        expect(self.rows, "Undo should restore February's first cut").to_contain_text("Feb 10")
        self.assertEqual(self.saved(B.FEB)[0]["source"], "feb_j.mov")
        self.assertEqual(B.E.load(B.PROJ, B.JAN)["picks"], [])

    def test_old_undo_expires_after_loading(self):
        self.key("Delete")
        undo = self.page.locator("#toast button")
        expect(undo).to_have_text("Undo")
        self.visit("Feb")
        expect(self.rows).to_contain_text("Feb 10")
        self.key("3")
        expect(self.rows).to_contain_text("45f")
        if undo.is_visible():
            undo.click()
        self.assertEqual(self.saved(B.FEB)[0]["frames"], 45, "January's Undo reverted a February edit")
        self.assertEqual(B.E.load(B.PROJ, B.JAN)["picks"], [])
