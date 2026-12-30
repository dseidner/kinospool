"""Checks for everyday month actions that previously survived deliberate breakage."""
import re

from .ui import B, UI, expect


class MonthActions(UI):
    def test_keep_project_menu_attached(self):
        button = self.page.locator("#projBtn")
        button.click()
        menu = self.page.locator("#projMenu")
        expect(menu).to_be_visible()
        self.scroll_up(-800)
        expect(button, "Scrolling left the project menu without its button").to_be_in_viewport(ratio=1)
        expect(menu).to_be_in_viewport(ratio=1)
        self.key("Escape")
        expect(menu).to_be_hidden()

    def test_highlight_render_only_when_complete(self):
        page = self.page
        page.locator("#months").get_by_role("button", name="Feb", exact=True).click()
        render = page.locator("#pfRender")
        primary = re.compile(r"\bprimary\b")
        self.card("feb_j.mov").locator(".pickbtn").click()
        expect(page.locator("#pfDays")).to_have_text("✓ All 1 day")
        expect(render).to_have_class(primary)
        self.key("Meta+z")
        expect(page.locator("#pfDays")).to_have_text("0/1 days")
        expect(render).not_to_have_class(primary)

    def test_complete_message_goes_when_a_pick_is_undone(self):
        page = self.page
        page.locator("#months").get_by_role("button", name="Feb", exact=True).click()
        self.card("feb_j.mov").locator(".pickbtn").click()
        self.key("Meta+z")
        self.key("Meta+Shift+z")   # picking has a message of its own; a redo leaves the month's
        toast = page.locator("#toast")
        expect(toast).to_contain_text("February is complete")
        self.key("Meta+z")
        expect(page.locator("#pfDays")).to_have_text("0/1 days")
        expect(toast, "It still says complete").to_be_hidden(timeout=1000)

    def test_cue_loops_before_clip_ends(self):
        self.cue("v_a.mov", 1)
        expect(self.page.locator("#inpoint")).to_contain_text("f30")
        # Observe a real wrap from late in the second back to its beginning.
        # A restart at the four-second file end must not pass.
        result = self.page.wait_for_function("""() => {
            const v = document.querySelector('#video');
            if (v.seeking || v.paused || v.readyState < 2) return false;
            if (v.currentTime > 2.1) return 'overran';
            if (v.currentTime >= 1.7) window.sawTail = true;
            return window.sawTail && v.currentTime >= 1 && v.currentTime < 1.3 && 'looped';
        }""").json_value()
        self.assertEqual(result, "looped", "The one-second cue kept playing past its end")

    def test_trash_one_clip_and_undo(self):
        card = self.card("v_a.mov")
        card.locator(".pickbtn").click()
        self.cue()
        self.pick()
        self.card("h_b.mov").locator(".pickbtn").click()
        original = self.saved()
        self.assertEqual([p["source"] for p in original], ["v_a.mov", "v_a.mov", "h_b.mov"])
        card.locator(".trashbtn").click()
        expect(card).to_be_hidden()
        self.assertEqual([p["source"] for p in self.saved()], ["h_b.mov"])
        expect(self.rows).to_have_count(1)
        self.key("Meta+z")
        expect(card).to_be_visible()
        self.assertEqual(self.saved(), original)

    def test_longer_pick_stays_inside_clip(self):
        self.cue("v_a.mov", 2.8)
        self.pick()
        self.assertEqual(self.saved()[0]["inFrame"], 84)
        self.key("2")
        pick, = self.saved()
        self.assertEqual((pick["inFrame"], pick["frames"]), (60, 60), "Two seconds must fit inside 120 frames")
        expect(self.page.locator("#inpoint")).to_contain_text("f60")

    def test_next_skips_picked_day(self):
        self.card("h_b.mov").locator(".pickbtn").click()  # January 6
        self.cue()
        when = self.page.locator("#pWhen")
        expect(when).to_contain_text("Jan 5")
        self.key("n")
        expect(when).to_contain_text("Jan 7")
        self.key("Shift+n")
        expect(when).to_contain_text("Jan 5")

    def test_mute_changes_media(self):
        self.cue()
        button = self.page.locator("#muteBtn")
        video = self.page.locator("#video")
        expect(video).to_have_js_property("paused", False)
        expect(video).to_have_js_property("muted", False)
        button.click()
        expect(button).to_have_attribute("aria-label", "Unmute")
        expect(video).to_have_js_property("muted", True)
        self.key("m")
        expect(button).to_have_attribute("aria-label", "Mute")
        expect(video).to_have_js_property("muted", False)


class ControlGaps(UI):
    def test_tab_holds_top_bar_while_scrolling(self):
        self.key("Tab")
        button = self.page.locator("#projBtn")
        expect(button).to_be_focused()
        self.scroll_up(-800)
        expect(button).to_be_in_viewport(ratio=1)
        self.key("Tab")
        january = self.page.locator("#months .on")
        expect(january).to_be_focused()
        self.scroll_up(-300)
        expect(january).to_be_in_viewport(ratio=1)
        expect(self.page.locator("#projMenu")).to_be_hidden()

    def test_center_zoomed_pick_and_type_length(self):
        self.cue("h_b.mov")
        self.pick()
        for key in ("]", "Alt+ArrowLeft", "Alt+ArrowDown"):
            self.key(key)
        self.assertEqual(self.saved()[0]["crop"], {"x": .48, "y": .52, "zoom": 1.05})
        self.key("c")
        self.assertEqual(self.saved()[0]["crop"], {"x": .5, "y": .5, "zoom": 1.05})
        field = self.page.locator("#lenFrames")
        field.fill("37")
        field.press("Tab")
        expect(self.rows).to_contain_text("37f")
        self.assertEqual(self.saved()[0]["frames"], 37)
        self.key("Meta+z")
        expect(field).to_have_value("30")
        self.assertEqual(self.saved()[0]["frames"], 30)

    def test_select_day_shift_both_ways_and_reset(self):
        page = self.page
        first, second = self.card("v_a.mov"), self.card("h_b.mov")
        first.locator(".selbox").click()
        second.locator(".selbox").click()
        pop = page.locator("#ovPop")
        page.locator("#sbDay").click()
        pop.locator("input").fill("2031-01-20")
        pop.get_by_role("button", name="Set day").click()
        day = page.locator("#d-2031-01-20")
        expect(day.locator(".clip .time")).to_contain_text(["09:30", "10:00"])
        page.locator("#sbClear").click()
        expect(page.locator("#selBar")).to_be_hidden()
        day.get_by_role("button", name="Select day", exact=True).click()
        expect(page.locator("#sbCount")).to_have_text("2 selected")
        for card in (first, second):
            expect(card.locator(".selbox")).to_have_attribute("aria-checked", "true")
        for direction, date, times in [("Earlier", "19", ["23:15", "23:45"]), ("Later", "20", ["09:30", "10:00"])]:
            page.locator("#sbShift").click()
            pop.get_by_role("combobox").select_option(label=direction)
            pop.get_by_role("spinbutton").first.fill("10")
            pop.get_by_role("spinbutton").last.fill("15")
            pop.get_by_role("button", name="Shift").click()
            expect(page.locator(f"#d-2031-01-{date} .clip.chosen .time")).to_contain_text(times)
        page.locator("#sbWho").click()
        pop.get_by_role("combobox").select_option(label="Ana")
        pop.get_by_role("button", name="Set person").click()
        expect(day.locator(".clip .who")).to_have_text(["Ana", "Ana"])
        page.locator("#sbReset").click()
        expect(page.locator("#d-2031-01-05 .chosen .time")).to_contain_text("10:00")
        expect(page.locator("#d-2031-01-06 .chosen .time")).to_contain_text("09:30")
        expect(second.locator(".who")).to_have_text("Ana")
        self.key("Escape")
        expect(page.locator("#selBar")).to_be_hidden()


class SetAsideGaps(UI):
    def seed(self):
        B.save_month(B.JAN, [B.pick("lost.mov", 5), B.pick("v_a.mov", 8), B.pick("away.mov", 10)], custom=True)

    def test_remove_one_set_aside_and_undo(self):
        aside = self.page.locator("#orphans")
        aside.get_by_role("button", name="2 picks set aside").click()
        expect(aside.locator("li .mono")).to_have_text(["lost.mov", "away.mov"])
        before = self.saved()
        aside.locator("li").first.get_by_role("button", name="Remove").click()
        expect(aside.locator("li .mono")).to_have_text(["away.mov"])
        self.assertEqual([p["id"] for p in self.saved()], [p["id"] for p in before[1:]])
        self.key("Meta+z")
        self.assertEqual(self.saved(), before)
        expect(aside.locator("li .mono")).to_have_text(["lost.mov", "away.mov"])
