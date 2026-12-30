"""An empty project distinguishes a missing folder, an empty scan and a mismatched range."""
import shutil

from .ui import B, UI, expect


class FirstDates(UI):
    first_run = True

    def add_folder(self, names):
        folder = B.SOURCE / "trip"
        folder.mkdir()
        for name in names:
            shutil.copy2(B.SOURCE / name, folder)
        page = self.page
        page.locator("#frCreate").click()
        form = page.get_by_role("dialog", name="New project")
        form.get_by_text("A trip", exact=True).click()
        form.get_by_label("Name").fill("Trip")
        form.get_by_label("First day").fill(f"{B.JAN}-01")
        form.get_by_label("Last day").fill(f"{B.JAN}-04")
        form.get_by_role("button", name="Create and open").click()
        library = page.locator("#setLibrary")
        library.get_by_label("Folder path").fill(str(folder))
        expect(page.locator("#days")).to_contain_text("does not know")
        with page.expect_request(lambda r: r.url == self.url + "/api/scan" and r.method == "POST"):
            library.get_by_role("button", name="Add", exact=True).click()
        self.key("Escape")
        expect(page.locator("#settingsModal")).to_be_hidden()
        return folder

    def test_empty_folder_then_scan(self):
        folder = self.add_folder([])
        days = self.page.locator("#days")
        expect(days).to_contain_text("No clips from")
        expect(days).not_to_contain_text("does not know")
        expect(days.get_by_role("button", name="Change the project’s dates")).to_have_count(0)
        shutil.copy2(B.SOURCE / "v_a.mov", folder)
        self.page.locator("#rescanBtn").click()
        expect(days).to_contain_text("1 clip in the library (5 Jan 2031)")

    def test_change_dates_after_first_scan(self):
        self.add_folder(["v_a.mov", "feb_j.mov"])
        page = self.page
        days = page.locator("#days")
        expect(days).to_contain_text("2 clips in the library (5 Jan 2031 to 10 Feb 2031)")
        expect(days).to_contain_text("1 Jan 2031 to 4 Jan 2031")
        expect(days).not_to_contain_text("does not know")
        page.reload()
        expect(days).to_contain_text("5 Jan 2031 to 10 Feb 2031")
        days.get_by_role("button", name="Change the project’s dates").click()
        end = page.locator("#setTimeline").get_by_label("Last day")
        expect(end).to_have_value(f"{B.JAN}-04")
        end.fill(f"{B.JAN}-05")
        expect(self.card("v_a.mov")).to_be_visible()
        self.key("Escape")
        page.reload()
        expect(self.card("v_a.mov")).to_be_visible()

    def test_review_empty_project_controls(self):
        self.add_folder(["v_a.mov"])
        page = self.page
        change = page.get_by_role("button", name="Change the project’s dates")
        expect(change).to_be_visible()
        for control in ("rescanBtn", "projBtn", "settingsBtn"):
            expect(page.locator("#" + control)).to_be_visible()
            expect(page.locator("#" + control)).to_be_enabled()
        controls = ("draftMonth", "suggestBtn", "cullBtn", "renderBtn", "thumbSize")
        for control in (*controls, "chronoBtn", "pfCull", "pfRender"):
            expect(page.locator("#" + control)).to_be_hidden()
        change.click()
        end = page.locator("#setTimeline").get_by_label("Last day")
        end.fill(f"{B.JAN}-05")
        expect(self.card("v_a.mov")).to_be_visible()
        self.key("Escape")
        for control in controls:
            expect(page.locator("#" + control)).to_be_visible()
            expect(page.locator("#" + control)).to_be_enabled()

    def test_review_set_aside_only(self):
        self.add_folder(["v_a.mov"])
        page = self.page
        page.get_by_role("button", name="Change the project’s dates").click()
        end = page.locator("#setTimeline").get_by_label("Last day")
        end.fill(f"{B.JAN}-05")
        expect(self.card("v_a.mov")).to_be_visible()
        self.key("Escape")
        self.card("v_a.mov").locator(".pickbtn").click()
        self.wait_saved("#saveState")
        page.locator("#settingsBtn").click()
        page.locator("#setNav").get_by_role("button", name="Timeline").click()
        end.fill(f"{B.JAN}-04")
        expect(page.locator("#days .clip")).to_have_count(0)
        self.key("Escape")
        expect(page.locator("#orphans")).to_contain_text("1 pick set aside")
        page.reload()
        expect(page.locator("#orphans")).to_contain_text("1 pick set aside")
        expect(page.locator("#monthVersions")).to_be_visible()
        page.locator(".orph-line").click()
        page.locator("#orphans").get_by_role("button", name="Remove").click()
        self.wait_saved("#saveState")
        change = page.get_by_role("button", name="Change the project’s dates")
        expect(change).to_be_visible()
        expect(page.locator("#draftMonth")).to_be_hidden()
        self.key("x")
        expect(page.locator("#cull")).to_be_hidden()
        self.key("Meta+z")
        expect(change).to_be_hidden()
        expect(page.locator("#orphans")).to_contain_text("1 pick set aside")
        self.wait_saved("#saveState")

    def test_undo_date_change_that_emptied_project(self):
        self.add_folder(["v_a.mov"])
        page = self.page
        change = page.get_by_role("button", name="Change the project’s dates")
        change.click()
        page.locator("#setTimeline").get_by_label("Last day").fill(f"{B.JAN}-05")
        card = self.card("v_a.mov")
        expect(card).to_be_visible()
        self.key("Escape")
        card.locator(".time").click()
        page.locator('#ovPop input[type="date"]').fill(f"{B.JAN}-06")
        page.locator("#ovPop").get_by_role("button", name="Save").click()
        expect(change).to_be_visible()
        expect(page.locator("#draftMonth")).to_be_hidden()
        page.locator("#toast").get_by_role("button", name="Undo").click()
        expect(card).to_be_visible()
        expect(page.locator("#draftMonth")).to_be_visible()

    def test_type_a_date_slowly(self):
        self.add_folder(["v_a.mov"])
        page = self.page
        page.get_by_role("button", name="Change the project’s dates").click()
        sent = []
        page.on("request", lambda r: sent.append(r.post_data_json) if r.method == "PUT" and r.url.endswith("/project") else None)
        dates = {"First day": ("12302030", "2030-12-30", "start", "Enter"),
                 "Last day": ("01052031", f"{B.JAN}-05", "end", "Escape")}   # closing Settings leaves the field too
        for label, (typed, value, key, leave) in dates.items():
            field = page.locator("#setTimeline").get_by_label(label)
            field.focus()
            before = len(sent)
            # A person's pace: every digit of the year is a valid date of its own (0002, 0020, 0203).
            # Chrome goes from day to year by itself. Safari waits for Tab or an arrow.
            for part in (typed[:2], typed[2:4], typed[4:]):
                page.keyboard.type(part, delay=120)
                if self.safari and part != typed[4:]:
                    page.keyboard.press("ArrowRight")
            expect(field).to_have_value(value)
            self.assertEqual(len(sent), before, "A half-typed date was sent")
            with page.expect_response(lambda r: r.request.method == "PUT" and r.url.endswith("/project")) as reply:
                page.keyboard.press(leave)
            self.assertEqual((reply.value.status, sent[before:]), (200, [{key: value}]))
        expect(self.card("v_a.mov")).to_be_visible()
        page.locator("#settingsBtn").click()
        page.locator("#setNav").get_by_role("button", name="Timeline").click()
        expect(page.locator("#setTimeline").get_by_label("Last day")).to_have_value(f"{B.JAN}-05")
        expect(page.locator("#setTimeline .set-err")).to_have_count(0)

    def test_open_month_is_in_the_bar_after_dates_change(self):
        self.page.set_viewport_size({"width": 1024, "height": 640})
        self.add_folder(["v_a.mov"])
        page = self.page
        page.get_by_role("button", name="Change the project’s dates").click()
        timeline = page.locator("#setTimeline")
        with page.expect_response(lambda r: r.request.method == "PUT" and r.url.endswith("/project")):
            timeline.get_by_label("First day").fill("2030-01-01")
        timeline.get_by_label("Last day").fill("2031-12-31")
        expect(self.card("v_a.mov")).to_be_visible()
        self.key("Escape")
        page.wait_for_function("""() => {
            const n = document.querySelector('#months').getBoundingClientRect();
            const o = document.querySelector('#months .on')?.getBoundingClientRect();
            return o && o.left >= n.left && o.right <= n.right;
        }""", timeout=3000)
