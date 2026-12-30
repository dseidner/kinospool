"""Keyboard editing, focus, limited space and the system motion preference."""
from .ui import B, UI, expect


class Access(UI):
    def test_keyboard_pick_and_next_day(self):
        self.key("n")
        expect(self.page.locator("#pWhen")).to_contain_text("Jan 5")
        self.key("Shift+ArrowRight")
        self.key("ArrowLeft")
        expect(self.page.locator("#inpoint")).to_contain_text("f7")
        self.key("Enter")
        self.key("n")
        expect(self.page.locator("#pWhen")).to_contain_text("Jan 6")
        self.key("p")
        expect(self.rows.locator(".pl-1")).to_contain_text(["Jan 5", "Jan 6"])
        self.assertEqual([(p["source"], p["inFrame"]) for p in self.saved()],
                         [("v_a.mov", 7), ("h_b.mov", 0)], "Keyboard picks must save the nudged frame and next day")

    def test_framing_menu_fits_and_returns_focus(self):
        self.cue()
        self.pick()
        for width, height in [(1024, 640), (1150, 540)]:
            self.page.set_viewport_size({"width": width, "height": height})
            button = self.page.locator("#frameBtn")
            button.scroll_into_view_if_needed()
            # Wait for resize and any panel scroll (both dismiss open menus) before clicking.
            self.page.evaluate("() => new Promise(requestAnimationFrame)")
            button.click()
            menu = self.page.locator("#frameMenu")
            expect(menu, f"Framing menu clipped at {width}×{height}").to_be_in_viewport(ratio=1)
            expect(self.page.locator("#centerBtn")).to_be_focused()
            self.key("ArrowDown")
            expect(self.page.locator("#fitBtn")).to_be_focused()
            self.key("Escape")
            expect(menu).to_be_hidden()
            expect(button).to_be_focused()
            expect(self.page.locator("#pfDays")).to_be_in_viewport(ratio=1)

    def test_reduced_motion_keeps_completion_without_confetti(self):
        page = self.page
        page.emulate_media(reduced_motion="reduce")
        page.locator("#months").get_by_role("button", name="Feb", exact=True).click()
        self.card("feb_j.mov").locator(".pickbtn").click()
        expect(page.locator("#pfDays")).to_have_text("✓ All 1 day")
        self.assertEqual(page.locator(".confetti").count(), 0, "Reduced motion should suppress the celebration")
        self.key("Meta+z")
        expect(page.locator("#pfDays")).to_have_text("0/1 days")
        page.emulate_media(reduced_motion="no-preference")
        self.key("Meta+Shift+z")
        expect(page.locator(".confetti i").first).to_be_attached()
        self.assertEqual(self.saved(B.FEB)[0]["source"], "feb_j.mov")


class Dialogs(UI):
    def test_cancel_project_returns_to_project_button(self):
        self.key("Alt+Tab" if self.browser.browser_type.name == "webkit" else "Tab")
        button = self.page.locator("#projBtn")
        expect(button).to_be_focused()
        self.key("Enter")
        expect(self.page.locator("#projMenu")).to_be_visible()
        self.key("ArrowDown")
        self.key("Enter")
        expect(self.page.locator("#pmName")).to_be_focused()
        self.key("Escape")
        expect(self.page.locator("#projectModal")).to_be_hidden()
        expect(button, "Escape should return keyboard focus to the project menu button").to_be_focused()

    def test_help_does_not_pick(self):
        self.key("n")
        expect(self.page.locator("#previewBody")).to_have_attribute("data-mode", "cue")
        self.key("?")
        help_box = self.page.locator("#helpModal")
        expect(help_box).to_be_visible()
        self.key("p")
        expect(self.rows, "P added a pick behind Help").to_have_count(0)
        self.key("Tab")
        expect(help_box.locator("[data-close]")).to_be_focused()
        self.key("Escape")
        self.key("p")
        self.assertEqual(self.saved()[0]["source"], "v_a.mov")

    def test_help_does_not_cut(self):
        self.key("n")
        self.key("Enter")
        original = self.saved()
        self.key("x")
        self.key("?")
        expect(self.page.locator("#helpModal")).to_be_visible()
        self.key("Backspace")
        expect(self.page.locator("#cullGrid .ccard"), "Backspace cut a pick behind Help").to_have_count(1)
        self.assertEqual(self.saved(), original)


class BackgroundFocus(UI):
    def seed(self):
        B.save_month(B.JAN, [B.pick("v_a.mov", 12)])

    def test_enter_cannot_remove_a_pick_behind_help(self):
        tab = "Alt+Shift+Tab" if self.browser.browser_type.name == "webkit" else "Shift+Tab"
        trash = self.rows.locator(".ptrash")
        for _ in range(40):
            self.key(tab)
            if self.page.locator(".ptrash:focus").count():
                break
        expect(trash, "The removal button must be reachable by keyboard").to_be_focused()
        self.key("?")
        expect(self.page.locator("#helpModal")).to_be_visible()
        self.key("Enter")
        expect(self.rows, "Enter activated the removal button behind Help").to_have_count(1)
        self.assertEqual(self.saved()[0]["source"], "v_a.mov")

    def test_full_tab_stays_in_editor(self):
        self.key("y")
        expect(self.page.locator("#yrLaneVid .nm")).to_have_text(["Jan"])
        self.key("Alt+Tab" if self.browser.browser_type.name == "webkit" else "Tab")
        expect(self.page.locator("#yr :focus"), "Tab left Full for a hidden month control").to_have_count(1)


class EditorControls(UI):
    def seed(self):
        from osad import longclips
        B.save_month(B.JAN, [B.pick("v_a.mov", 6)])
        B.save_month(B.FEB, [B.pick("feb_j.mov", 6)])
        longclips.save(B.PROJ, {"clips": [{"id": "lc_demo", "name": "Demo", "source": "v_a.mov",
                                          "inFrame": 0, "frames": 120}]})

    def tab_to(self, selector, backwards=False):
        tab = "Shift+Tab" if backwards else "Tab"
        if self.browser.browser_type.name == "webkit":
            tab = "Alt+" + tab
        for _ in range(75):
            self.key(tab)
            if self.page.locator(selector + ":focus").count():
                return
        self.fail(f"Could not reach {selector} by keyboard")

    def test_zoom_slider_does_not_nudge_pick(self):
        self.tab_to("#zoom", backwards=True)
        self.key("ArrowRight")
        pick, = self.saved()
        self.assertEqual((pick["inFrame"], pick["crop"]["zoom"]), (6, 1.01),
                         "Right on the zoom slider should zoom, leaving the start frame alone")

    def test_gain_slider_in_cull(self):
        self.key("x")
        expect(self.page.locator("#lvGain")).to_be_enabled()
        self.tab_to("#lvGain")
        self.key("ArrowRight")
        expect(self.page.locator("#lvGain"), "Right should increase the focused gain slider").to_have_value("0.5")
        self.assertEqual(self.saved()[0].get("gain"), 0.5)

    def test_zoom_slider_in_long(self):
        from osad import longclips
        self.key("l")
        expect(self.page.locator("#lcTlInfo")).to_contain_text("4.0 s kept")
        self.tab_to('#lcInsp input[type="range"]')
        self.key("ArrowRight")
        expect(self.page.locator("#lcInsp input[type=range]").first, "Long zoom").to_have_value("1.01")
        expect(self.page.locator("#lcSave")).to_have_attribute("data-state", "saved")
        self.assertEqual(longclips.load(B.PROJ)["clips"][0]["crop"]["zoom"], 1.01)

    def test_zoom_slider_in_full(self):
        self.key("y")
        expect(self.page.locator("#yrLaneVid .nm")).to_have_text(["Jan", "Feb"])
        self.tab_to("#yrZoom")
        clock = self.page.locator("#yrTime")
        before = clock.inner_text()
        self.key("ArrowRight")
        expect(self.page.locator("#yrZoom"), "Right should zoom the timeline").to_have_value("1.5")
        self.assertEqual(clock.inner_text(), before, "Zooming moved the playhead")

    def test_enter_levels_in_cull(self):
        self.key("x")
        expect(self.page.locator("#lvLevel")).to_be_enabled()
        self.tab_to("#lvTarget")
        self.key("Meta+a")
        self.key("0")
        self.tab_to("#lvLevel")
        self.key("Enter")
        expect(self.page.locator("#cull"), "Enter opened the pick instead of leveling").to_be_visible()
        self.assertEqual(self.saved()[0].get("gain"), 11, "Level all must apply the peak-limited boost")

    def test_space_toggles_long_framing(self):
        from osad import longclips
        self.key("l")
        whole = self.page.locator("#lcInsp").get_by_role("checkbox", name="Whole frame")
        expect(whole).not_to_be_checked()
        self.tab_to('#lcInsp input[type="checkbox"]')
        expect(whole).to_be_focused()
        self.key("Space")
        expect(whole, "Space should turn on Whole frame").to_be_checked()
        expect(self.page.locator("#lcSave")).to_have_attribute("data-state", "saved")
        self.assertEqual(longclips.load(B.PROJ)["clips"][0].get("fit"), "fit")

    def test_space_excludes_month_in_full(self):
        from osad import year
        self.key("y")
        labels = self.page.locator("#yrLaneVid .nm")
        expect(labels).to_have_text(["Jan", "Feb"])
        self.tab_to("#yrMonths input")
        expect(self.page.locator("#yrMonths .yr-mrow").filter(has_text="January").locator("input")).to_be_focused()
        self.key("Space")
        expect(labels, "Space should remove January from Full").to_have_text(["Feb"])
        expect(self.page.locator("#yrSave")).to_have_attribute("data-state", "saved")
        self.assertEqual(year.load(B.PROJ)["skip"], [B.JAN])

    def test_return_focus_month_dialogs(self):
        page = self.page
        self.tab_to("#renderBtn")
        for selector, modal, key in [("#renderBtn", "#renderModal", "Enter"),
                                     ("#settingsBtn", "#settingsModal", "Space"),
                                     ("#settingsBtn", "#helpModal", "?")]:
            if not page.locator(selector + ":focus").count():
                self.tab_to(selector)
            self.key(key)
            expect(page.locator(modal)).to_be_visible()
            self.key("Escape")
            expect(page.locator(selector), modal).to_be_focused()

    def test_return_focus_editors_and_nested_help(self):
        page = self.page
        for opener, editor, control in [("#months .yearbtn", "#yr", "#yrBack"),
                                         ("#cullBtn", "#cull", "#cullClose"),
                                         ("#longBtn", "#lc", "#lcAdd")]:
            self.tab_to(opener)
            self.key("Enter")
            expect(page.locator(editor)).to_be_visible()
            if editor == "#yr":
                expect(page.locator("#yrLaneVid .nm")).to_have_text(["Jan", "Feb"])
            if editor == "#lc":
                expect(page.locator("#lcTlInfo")).to_contain_text("4.0 s kept")
            self.tab_to(control)
            self.key("?")
            expect(page.locator("#helpModal")).to_be_visible()
            self.key("Escape")
            expect(page.locator(control), editor).to_be_focused()
            if editor == "#lc":
                self.key("Enter")
                expect(page.locator("#lcAddModal")).to_be_visible()
                self.key("Escape")
                expect(page.locator(control)).to_be_focused()
            if editor == "#yr":
                with page.expect_response(self.url + f"/api/p/{B.PID}/months"):
                    self.key("Escape")
            else:
                self.key("Escape")
            expect(page.locator(editor)).to_be_hidden()
            expect(page.locator(opener), editor).to_be_focused()

    def test_return_focus_after_mouse_click(self):
        self.cue("noaudio_f.mov", 0.4)
        page = self.page
        page.locator("#settingsBtn").click()
        expect(page.locator("#settingsModal")).to_be_visible()
        self.key("Escape")
        if not self.safari:                      # which does not focus a button that is clicked
            expect(page.locator("#settingsBtn")).to_be_focused()
        video = page.locator("#video")
        expect(video).to_have_js_property("paused", False)
        self.key("Space")
        expect(video).to_have_js_property("paused", True)
        self.key("Enter")
        expect(page.locator("#settingsModal")).to_be_hidden()
        self.assertIn("noaudio_f.mov", [p["source"] for p in self.saved()])
