"""Project creation, shared library settings and browser preferences on synthetic footage."""
from contextlib import contextmanager
import json
import re

from .ui import B, UI, expect


class ManualFirstRun(UI):
    first_run = True

    def expected_console_error(self, msg):
        return (msg.location.get("url") == self.url + "/api/data"
                and msg.text.startswith("Failed to load resource:") and "400" in msg.text)

    def test_correct_data_folder_and_create_year(self):
        page = self.page
        path = page.get_by_label("Data folder")
        path.fill(str(B.SOURCE))  # Already contains the fixture clips.
        with page.expect_response(self.url + "/api/data") as rejected:
            page.locator("#frCreate").click()
        self.assertEqual(rejected.value.status, 400)
        expect(page.locator(".first-run [role=alert]")).to_contain_text("is not empty")
        expect(path).to_be_focused()
        self.assertFalse((B.SOURCE / B.C.DATA_MARK).exists())

        data = B.C.DATA.with_name("New data")
        path.fill(str(data))
        page.locator("#frCreate").click()
        form = page.get_by_role("dialog", name="New project")
        form.get_by_text("A trip", exact=True).click()
        form.get_by_text("A year", exact=True).click()
        form.locator("#pmYear").fill(B.PID)
        expect(form.locator("#pmName")).to_have_value(B.PID)
        form.get_by_role("button", name="Create and open").click()
        expect(page.locator("#projName")).to_have_text(B.PID)
        expect(page.locator("#setLibrary")).to_be_visible()
        project = json.loads((data / "projects" / B.PID / "project.json").read_text())
        self.assertEqual((project["start"], project["end"]), (f"{B.JAN}-01", f"{B.Y}-12-31"))
        self.assertEqual((project["picksPerDay"], project["video"]["defaultFrames"],
                          project["video"]["label"]["pattern"]), (1, 30, "{MMM}"))


class ManualProjects(UI):
    def test_custom_project_waits_for_save_and_opens_in_new_browser(self):
        page = self.page
        form = page.get_by_role("dialog", name="New project")

        def new_project():
            page.locator("#projBtn").click()
            page.get_by_role("menuitem", name="New project…").click()

        new_project()
        form.get_by_role("button", name="Close").click()
        expect(form).to_be_hidden()
        expect(page.locator("#projBtn")).to_be_focused()

        original = self.context.new_page()
        original.goto(self.url)
        expect(original.locator("#projName")).to_have_text(B.PID)
        page.bring_to_front()
        held = []
        url = f"{self.url}/api/p/{B.PID}/edits/{B.JAN}"
        page.route(url, lambda route: held.append(route), times=1)
        with page.expect_request(url):
            self.card("v_a.mov").locator(".pickbtn").click()
        try:
            new_project()
            form.get_by_text("Custom", exact=True).click()
            form.get_by_label("Name").fill("Weekend")
            form.get_by_label("First day").fill(f"{B.JAN}-05")
            form.get_by_label("Last day").fill(f"{B.JAN}-07")
            form.get_by_text("Landscape", exact=True).click()
            form.get_by_label("Label in the corner").select_option(label="Day 14")
            form.get_by_label("Picks per day", exact=True).select_option("2")
            form.get_by_label("New picks are", exact=True).select_option("45")
            create = form.get_by_role("button", name="Create and open")
            create.click()
            NO_CREATE_MS = 150  # Let several 25 ms save checks pass with the original write still held.
            page.wait_for_timeout(NO_CREATE_MS)
            expect(create).to_be_disabled()
            expect(page.locator("#saveState")).to_have_attribute("data-state", "saving")
            self.assertFalse((B.C.PROJECTS_DIR / "weekend").exists())
        finally:
            held[0].continue_()

        expect(page.locator("#projName")).to_have_text("Weekend")
        expect(page.locator("#daystrip .ds")).to_have_text(["5", "6", "7"])
        expect(page.locator("#counter")).to_have_text("0 picked · target ~6")
        expect(self.card("v_a.mov")).to_have_count(0)
        self.card("h_b.mov").locator(".pickbtn").click()
        expect(self.rows).to_contain_text("45f")
        expect(page.locator("#labelGhost")).to_have_attribute("src", re.compile(r"text=Day%202&"))
        self.wait_saved("#saveState", page)
        made = B.P.load("weekend")
        self.assertEqual((made.aspect, made.label["pattern"]), ("16:9", "Day {n}"))
        self.assertEqual([p["source"] for p in B.E.load(made, B.JAN)["picks"]], ["h_b.mov"])
        self.assertEqual([p["source"] for p in B.E.load(B.PROJ, B.JAN)["picks"]], ["v_a.mov"])

        original.bring_to_front()
        original.locator("#months").get_by_role("button", name="Feb", exact=True).click()
        expect(original.locator('#days .clip[data-name="feb_j.mov"]')).to_be_visible()
        expect(original.locator("#projName")).to_have_text(B.PID)
        # An empty browser profile has no local project choice. Keep the fixture's network guards.
        fresh = self.browser.new_context(service_workers="block")
        try:
            fresh.route("**/*", self.route)
            fresh.route_web_socket("**/*", lambda ws: ws.close())
            fresh.on("console", self.message)
            fresh.on("weberror", lambda e: self.errors.append(str(e.error)))
            tab = fresh.new_page()
            tab.goto(self.url)
            expect(tab.locator("#projName")).to_have_text("Weekend")
            expect(tab.locator("#pickList li[data-id]")).to_contain_text("45f")
        finally:
            fresh.close()


class ManualSettings(UI):
    def tab(self, title):
        self.page.locator("#setNav").get_by_role("button", name=title, exact=True).click()

    @contextmanager
    def project_change(self):
        # Each save redraws the section. Let it finish before touching the next control.
        heading = self.page.locator("#setMain .set-sec:visible h3").element_handle()
        with self.page.expect_response(f"{self.url}/api/p/{B.PID}/project") as saved:
            yield
        self.assertTrue(saved.value.ok)
        heading.wait_for_element_state("hidden")

    def test_timeline_filters_dates_and_new_pick_defaults(self):
        page = self.page
        self.key(",")
        self.tab("Timeline")
        timeline = page.locator("#setTimeline")
        name = timeline.get_by_label("Project name")
        name.fill("January")
        name.press("Enter")
        expect(page.locator("#projName")).to_have_text("January")
        # 03:30 UTC on February 1 is still January in the original New York time zone.
        utc = self.card("utc_i.mp4")
        expect(utc).to_be_visible()
        timeline.get_by_label("Home time zone").select_option("Europe/London")
        expect(utc).to_have_count(0)
        self.assertEqual(json.loads(B.ST.path().read_text())["homeTimezone"], "Europe/London")

        strip = page.locator("#daystrip .ds")
        timeline.get_by_label("First day").fill(f"{B.JAN}-05")
        expect(strip.first).to_have_text("5")
        timeline.get_by_label("Last day").fill(f"{B.JAN}-07")
        expect(strip).to_have_text(["5", "6", "7"])
        expect(page.locator("#counter")).to_contain_text("target ~3")
        timeline.get_by_label("Picks per day", exact=True).select_option(label="None")
        expect(page.locator("#counter")).to_have_text("0 picked")
        timeline.get_by_text("Vertical only").click()
        expect(self.card("h_b.mov")).to_have_count(0)
        expect(self.card("v_a.mov")).to_be_visible()
        timeline.get_by_text("Horizontal only").click()
        expect(self.card("v_a.mov")).to_have_count(0)
        expect(self.card("h_b.mov")).to_be_visible()
        timeline.get_by_text("All clips", exact=True).click()
        expect(page.locator("#days .clip")).to_have_count(3)
        timeline.get_by_label("New picks are", exact=True).select_option("other")
        frames = timeline.get_by_label("New picks are, frames")
        frames.fill("37")
        with self.project_change():
            frames.press("Enter")
        self.key("Escape")
        self.card("v_a.mov").locator(".pickbtn").click()
        expect(self.rows).to_contain_text("37f")
        self.assertEqual(self.saved()[0]["frames"], 37)
        p = B.P.load(B.PID)
        self.assertEqual((p.name, p.start.isoformat(), p.end.isoformat()), ("January", f"{B.JAN}-05", f"{B.JAN}-07"))
        self.assertEqual((p.picks_per_day, p.default_frames, p.show), (0, 37, "all"))

    def test_camera_badges_and_forgetting_a_removed_folder(self):
        page = self.page
        self.card("v_a.mov").locator(".pickbtn").click()
        before = self.saved()
        self.key(",")
        self.tab("People")
        people = page.locator("#setPeople")
        people.get_by_label("New person name").fill("Zoe")
        people.get_by_role("button", name="Add person").click()
        row = people.locator(".lrow").filter(has_text="id ZOE")
        expect(row.locator(".who")).to_have_text("Zoe")
        self.tab("Cameras")
        camera = page.get_by_label("Who filmed with TestCam A")
        camera.select_option(label="Zoe")
        badge = self.card("v_a.mov").locator(".who")
        expect(badge).to_have_text("Zoe")
        expect(self.card("h_b.mov").locator(".who")).to_have_count(0)

        self.tab("People")
        name = row.get_by_label("Name", exact=True)
        name.fill("Jo")
        name.press("Enter")
        expect(row.locator(".who")).to_have_text("Jo")
        row.get_by_label("Jo's colour").fill("#123456")
        expect(badge).to_have_text("Jo")
        expect(badge).to_have_css("color", "rgb(18, 52, 86)")
        expect(self.rows.locator(".who")).to_have_text("Jo")
        self.tab("Cameras")
        expect(camera).to_have_value("ZOE")
        camera.select_option(label="Nobody")
        expect(badge).to_have_count(0)
        self.tab("People")
        row.get_by_role("button", name="Delete", exact=True).click()
        row.get_by_role("button", name="Delete Jo").click()
        expect(row).to_have_count(0)
        settings = json.loads(B.ST.path().read_text())
        self.assertNotIn("ZOE", [p["id"] for p in settings["people"]])
        self.assertIsNone(settings["cameras"]["TestCam A"])

        self.tab("Library folders")
        library = page.locator("#setLibrary")
        library.get_by_role("button", name="Remove", exact=True).click()
        with page.expect_request(lambda r: r.method == "POST" and r.url == self.url + "/api/scan"):
            library.get_by_role("button", name="Remove folder").click()
        total = len(B.FXS.clips)
        forget = library.get_by_role("button", name=f"Forget {total} missing clips")
        expect(forget).to_be_visible()
        expect(page.locator("#days")).to_contain_text("No clips from")
        expect(self.card("v_a.mov")).to_have_count(0)
        with page.expect_request(self.url + "/api/catalog/forget-missing") as request:
            forget.click()
        self.assertEqual(request.value.post_data_json, {"outside": True})
        expect(page.locator("#toast")).to_contain_text(f"Forgot {total} missing clips")
        expect(forget).to_have_count(0)
        catalog = json.loads(B.K.path().read_text())
        self.assertEqual(catalog["clips"], {})
        self.assertCountEqual(catalog["forgotten"], B.FXS.clips.keys())
        self.assertTrue((B.SOURCE / "v_a.mov").is_file())
        self.assertEqual(B.E.load(B.PROJ, B.JAN)["picks"], before)

    def test_label_draft_and_landscape_render_settings(self):
        page = self.page
        self.key(",")
        self.tab("Label")
        label = page.locator("#setLabel")
        text = label.get_by_label("Label text")
        image = label.locator(".label-preview img")
        expect(image).to_be_visible()
        with self.project_change():
            text.select_option(label="Off")
        expect(image).to_be_hidden()
        expect(label).to_contain_text("No label is drawn")
        text.select_option("custom")
        pattern = label.get_by_label("Label pattern")
        pattern.fill("Walk {dd}")
        with self.project_change():
            pattern.press("Enter")
        with self.project_change():
            label.get_by_label("Label position").select_option(label="Top right")
        with self.project_change():
            label.get_by_label("Label colour").fill("#1166bb")
        for edge in ("Soft shadow", "Dark outline"):
            with self.project_change():
                label.get_by_text(edge, exact=True).click()

        # Hold the slider away from the saved size until a real draft image has loaded.
        slider = label.get_by_label("Label size")
        original = int(slider.input_value())
        slider.hover()
        with self.project_change():
            page.mouse.down()
            try:
                size = int(slider.input_value())
                self.assertNotEqual(size, original)
                expect(image).to_have_attribute("src", re.compile(rf"&style=.*%3A{size}%7D"))
                image.evaluate("img => img.decode()")
                expect(image).to_be_visible()
                self.assertEqual(B.P.load(B.PID).label["size"], original)
            finally:
                page.mouse.up()
        saved = B.P.load(B.PID).label
        self.assertEqual((saved["pattern"], saved["position"], saved["color"], saved["size"]),
                         ("Walk {dd}", "top-right", "#1166bb", size))
        self.assertTrue(saved["shadow"] and saved["outline"])
        expect(image).not_to_have_attribute("src", re.compile(r"&style="))

        self.tab("Rendering")
        render = page.locator("#setRender")
        for choice in ("Black", "On", "Smaller files"):
            with self.project_change():
                render.locator(".seg-choice label").filter(has_text=choice).click()
        with page.expect_navigation():
            render.get_by_text("Landscape", exact=True).click()
        expect(self.card("v_a.mov")).to_be_visible()
        p = B.P.load(B.PID)
        self.assertEqual((p.aspect, p.fit_background, p.smooth_live, p.render_quality), ("16:9", "black", True, 75))
        self.card("v_a.mov").locator(".pickbtn").click()
        ghost = page.locator("#labelGhost")
        expect(ghost).to_have_attribute("src", re.compile(r"text=Walk%2005&.*-16:9"))
        expect(ghost).to_be_visible()
        ghost.evaluate("img => img.decode()")
        size = ghost.bounding_box()
        self.assertAlmostEqual(size["width"] / size["height"], 16 / 9, delta=0.03)
        self.saved()


class ManualPreferences(UI):
    def seed(self):
        B.save_month(B.JAN, [], hidden=["v_a.mov"])

    def test_preference_switches_persist_and_disable_skim(self):
        page = self.page
        removed = self.card("v_a.mov")
        expect(removed).to_be_hidden()
        # The Suggestions switch only appears on an analysed month. Avoid running Vision.
        url = f"{self.url}/api/p/{B.PID}/suggest/{B.JAN}"
        page.route(url, lambda route: route.fulfill(json={
            "optedIn": True, "running": False, "done": 10, "total": 10, "results": {},
        }))
        page.locator("#suggestBtn").click()
        expect(page.locator("#sugToggle")).to_be_visible()
        expect(page.locator("#showSug")).to_be_checked()
        self.key(",")
        page.locator("#setNav").get_by_text("Preferences").click()
        prefs = page.locator("#settingsList")
        for option in ("Hover to skim", "✦ Show suggestions", "Show removed clips"):
            prefs.get_by_text(option, exact=True).click()
        expect(page.locator("#showSug")).not_to_be_checked()
        expect(page.locator("#showHidden")).to_be_checked()
        expect(removed).to_be_visible()
        page.locator("#settingsModal").get_by_role("button", name="Close").click()
        expect(page.locator("#settingsModal")).to_be_hidden()
        page.reload()
        expect(removed.locator(".trashbtn")).to_have_text("Restore")
        expect(removed).to_be_visible()
        expect(page.locator("#showHidden")).to_be_checked()
        expect(page.locator("#showSug")).not_to_be_checked()
        values = page.evaluate("JSON.parse(localStorage.getItem('osad.settings'))")
        self.assertEqual([values[k] for k in ("hoverSkim", "showSug", "showHidden")], [False, False, True])
        self.skim("h_b.mov", 0.8)
        NO_SKIM_MS = 300  # Three times the normal hover delay.
        page.wait_for_timeout(NO_SKIM_MS)
        expect(page.locator("#previewBody")).to_be_hidden()
        self.key("?")
        help_box = page.locator("#helpModal")
        help_box.get_by_role("button", name="✕").click()
        expect(help_box).to_be_hidden()
