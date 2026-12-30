"""Project setup, copies and live timeline changes."""
from .ui import B, UI, expect


class FirstRun(UI):
    first_run = True

    def test_create_trip_and_add_folder(self):
        page = self.page
        expect(page.get_by_label("Data folder")).to_have_value(str(B.C.DATA))
        page.locator("#frCreate").click()
        form = page.get_by_role("dialog", name="New project")
        form.get_by_text("A trip", exact=True).click()
        form.get_by_label("Name").fill("Winter break")
        form.get_by_label("First day").fill(f"{B.FEB}-10")
        form.get_by_label("Last day").fill(f"{B.FEB}-11")
        form.get_by_role("button", name="Create and open").click()

        expect(page.locator("#projName")).to_have_text("Winter break")
        library = page.locator("#setLibrary")
        library.get_by_label("Folder path").fill(str(B.SOURCE))
        library.get_by_role("button", name="Add", exact=True).click()
        strip = self.card("feb_j.mov").locator(".strip:not(.loading)")
        expect(strip, "Adding a folder should open the trip's first filmstrip").to_be_visible()
        expect(page.locator("#daystrip .ds")).to_have_text(["10", "11"])
        self.key("Escape")
        page.reload()
        expect(page.locator("#projName")).to_have_text("Winter break")
        expect(page.locator("#months .on")).to_have_text("Feb")
        expect(strip).to_be_visible()


class Projects(UI):
    def seed(self):
        B.save_month(B.JAN, [B.pick("v_a.mov", 15, 45)])

    def test_duplicate_and_switch_projects(self):
        page = self.page
        project = page.locator("#projName")
        menu = page.locator("#projMenu")
        page.locator("#projBtn").click()
        menu.get_by_role("menuitem", name=f"Duplicate “{B.PID}”…").click()
        page.locator("#pmName").fill("Recut")
        page.get_by_role("button", name="Duplicate and open").click()
        expect(project).to_have_text("Recut")
        expect(self.rows.locator(".pl-2")).to_have_text("@ 0.5s · 45f")

        self.key("2")
        expect(self.rows.locator(".pl-2")).to_have_text("@ 0.5s · 60f")
        for name, length in [(B.PID, 45), ("Recut", 60)]:
            page.locator("#projBtn").click()
            menu.get_by_text(name, exact=True).click()
            expect(project).to_have_text(name)
            expect(self.rows.locator(".pl-2"), f"{name} must keep its own edits").to_have_text(f"@ 0.5s · {length}f")

    def test_day_start_updates_open_month(self):
        # The January 5 clip was filmed at 10 am. With an 11 am start it belongs to January 4.
        page = self.page
        picked = page.locator("#daystrip .picked")
        expect(picked).to_have_attribute("data-date", f"{B.JAN}-05")
        page.locator("#settingsBtn").click()
        page.get_by_role("button", name="Timeline", exact=True).click()
        page.get_by_label("Day starts at").select_option("11")
        expect(picked).to_have_attribute("data-date", f"{B.JAN}-04")
        expect(page.get_by_role("dialog", name="Settings")).to_be_visible()
        expect(page.locator(f"#d-{B.JAN}-04 .clip")).to_have_attribute("data-name", "v_a.mov")
        expect(self.rows).to_contain_text("Jan 4")
        expect(self.rows).to_contain_text("10:00")
        self.key("Escape")
        page.reload()
        expect(picked).to_have_attribute("data-date", f"{B.JAN}-04")
