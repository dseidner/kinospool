"""What someone sees and can do after the auto-pick click: take it back, accept it all, leave and return."""
import re

from .ui import B, UI, expect
from .ui_drafts import suggestion

SOURCES = ["h_b.mov", "rot270_c.mov", "rot90_d.mov", "noaudio_f.mov"]


class DraftFlow(UI):
    def seed(self):
        B.save_month(B.JAN, [B.pick("v_a.mov", 20, note="mine", gain=2)])

    def setUp(self):
        super().setUp()
        self.mine = self.saved()
        results = {name: [suggestion(9, 3), suggestion(45, 1)] for name in SOURCES}
        # Every other day has been analysed with nothing to offer.
        for name in ("rot180_e.mov", "fps24_h.mov", "vfr_g.mov", "utc_i.mp4", "hlg_l.mov"):
            results[name] = []
        status = dict(optedIn=True, running=False, done=9, total=9, active=[], failed={}, results=results)
        self.page.route(f"{self.url}/api/p/{B.PID}/suggest/{B.JAN}", lambda r: r.fulfill(json=status))
        self.bar = self.page.locator("#draftSummary")
        self.month_bar = self.page.locator("#draftBar")
        self.toast = self.page.locator("#toast")

    def fill(self):
        self.page.locator("#draftMonth").click()
        expect(self.page.locator("#draftKeep")).to_be_visible()
        picks = self.saved()
        self.assertEqual([p["source"] for p in picks if p.get("draft")], SOURCES)
        return picks

    def button(self, name, bar=None):
        return (bar or self.bar).get_by_role("button", name=name, exact=True)

    def drafts(self):
        return [p["source"] for p in self.saved() if p.get("draft")]

    def test_undo_straight_after(self):
        expect(self.page.locator("#draftMonth")).to_have_text(re.compile(r"^Auto-pick \d+ days$"))
        filled = self.fill()
        expect(self.bar).to_contain_text("Added 4 auto-picks")
        expect(self.bar).to_contain_text("already in your video")
        expect(self.page.locator("#draftMonth")).to_be_hidden()
        self.button("Undo auto-pick").click()
        self.assertEqual(self.saved(), self.mine)
        expect(self.page.locator("#cull")).to_be_hidden()   # back where the button was pressed
        expect(self.page.locator("#draftMonth")).to_have_text("Auto-pick 4 days")
        self.key("Meta+z")
        self.assertEqual(self.saved(), filled)
        self.key("Meta+z")
        self.assertEqual(self.saved(), self.mine)
        expect(self.bar).to_be_hidden()

    def test_message_clears_the_bar(self):
        self.fill()
        self.key("Escape")
        expect(self.month_bar).to_be_visible()
        self.page.locator("#pickList li:not(.draft) .ptrash").click()
        expect(self.toast).to_contain_text("Pick removed")
        self.toast.evaluate("t => Promise.all(t.getAnimations().map((a) => a.finished))")
        message, bar = self.toast.bounding_box(), self.month_bar.bounding_box()
        self.assertLessEqual(message["y"] + message["height"], bar["y"], "The message covers the auto-picks bar")

    def test_take_back_the_rest_after_reviewing_some(self):
        self.fill()
        self.key("k")                                   # h_b is kept
        self.key("s")                                   # rot270_c is swapped, so still an auto-pick
        self.key("ArrowRight")
        self.key("-")                                   # rot90_d is changed, which accepts it
        before = self.saved()
        self.assertEqual(self.drafts(), ["rot270_c.mov", "noaudio_f.mov"])
        self.button("Remove 2 auto-picks").click()
        left = self.saved()
        self.assertEqual([p["source"] for p in left], ["v_a.mov", "h_b.mov", "rot90_d.mov"])
        self.assertEqual(left[0], self.mine[0])
        self.assertEqual(left[2]["gain"], -1)
        self.key("Meta+z")
        self.assertEqual(self.saved(), before)

    def test_keyboard_there_and_back(self):
        button = self.page.locator("#draftMonth")
        button.focus()
        self.key("Enter")
        expect(self.bar).to_be_focused()
        self.key("Tab")
        expect(self.button("Keep all 4")).to_be_focused()
        self.key("Tab")
        self.key("Enter")
        self.assertEqual(self.saved(), self.mine)
        expect(button).to_be_focused()

    def test_undo_takes_back_only_the_newest_fill(self):
        self.fill()
        self.key("Delete")
        self.key("Escape")
        self.page.locator("#draftMonth").click()
        expect(self.bar).to_contain_text("Added 1 auto-pick, 4 to review")
        self.key("Escape")
        # Neither a look at Full nor a redo may widen what the button removes.
        self.key("y")
        expect(self.page.locator("#yr")).to_be_visible()
        self.key("Escape")
        expect(self.page.locator("#yr")).to_be_hidden()
        self.key("Meta+z")
        self.key("Meta+Shift+z")
        self.button("Undo the last 1", self.month_bar).click()
        self.assertEqual(self.drafts(), SOURCES[1:])

    def test_not_ready_while_days_have_no_pick(self):
        self.fill()
        self.key("k")
        self.button("Remove 3 auto-picks").click()
        # Those three and the five with nothing to suggest.
        expect(self.bar).to_contain_text("8 days still have no pick")
        expect(self.bar.get_by_role("button")).to_have_count(0)

    def test_review_waits_for_a_reload(self):
        self.fill()
        self.key("Escape")
        held = []
        self.page.route(f"{self.url}/api/p/{B.PID}/month/{B.JAN}", lambda r: held.append(r), times=1)
        cull = self.page.locator("#cull")
        with self.page.expect_request(f"{self.url}/api/p/{B.PID}/month/{B.JAN}"):
            self.key("r")
            self.key("x")
        expect(cull).to_be_visible()
        expect(cull).to_have_js_property("inert", True)   # a Keep now would be lost to the reload
        held[0].continue_()
        expect(cull).to_have_js_property("inert", False)
        self.page.locator("#draftKeep").click()
        self.assertEqual(self.drafts(), SOURCES[1:])

    def test_keep_all(self):
        filled = self.fill()
        self.key("k")
        one = self.saved()
        self.button("Keep all 3").click()
        plain = [{k: v for k, v in p.items() if k != "draft"} for p in filled]
        self.assertEqual(self.saved(), plain)
        expect(self.toast).to_contain_text("Kept 3 auto-picks")
        expect(self.bar).to_contain_text("No auto-picks left to review")
        self.key("Meta+z")
        self.assertEqual(self.saved(), one)
        expect(self.toast, "Its Undo would now take back something else").to_be_hidden()
        expect(self.button("Keep all 3")).to_be_visible()

    def test_undoing_a_keep_returns_to_it(self):
        self.fill()
        first = self.page.locator(".ccard.cur").get_attribute("data-id")
        self.key("k")
        expect(self.page.locator(f'.ccard.cur[data-id="{first}"]')).to_have_count(0)
        self.key("Meta+z")
        expect(self.page.locator(f'.ccard.cur[data-id="{first}"]')).to_have_count(1)
        # Nothing else has been done since the fill, so all of it can be undone again.
        expect(self.button("Undo auto-pick")).to_be_visible()

    def test_leave_with_some_left(self):
        self.fill()
        self.key("k")
        self.key("Escape")
        for width, height in ((1440, 900), (1100, 700), (1024, 640)):
            self.page.set_viewport_size({"width": width, "height": height})
            expect(self.month_bar).to_contain_text("3 auto-picks to review. Already in your video")
            # There is room for a pick, once the preview has finished shrinking to the new size.
            self.page.wait_for_function("""() => { const [row, list] = ['#pickList li[data-id]', '#pickList'].map(
                (s) => document.querySelector(s).getBoundingClientRect().height); return row > 0 && row < list; }""", timeout=3000)
            for name in ("Review", "Keep all 3", "Remove 3 auto-picks"):
                expect(self.button(name, self.month_bar), f"{name} at {width}x{height}").to_be_in_viewport(ratio=1)
        self.page.reload()                               # the way on does not depend on this visit
        self.button("Review", self.month_bar).click()
        expect(self.page.locator("#draftKeep")).to_be_visible()
        self.key("Escape")
        before = self.saved()
        self.button("Remove 3 auto-picks", self.month_bar).click()
        self.assertEqual([p["source"] for p in self.saved()], ["v_a.mov", "h_b.mov"])
        expect(self.month_bar).to_be_hidden()
        self.key("Meta+z")
        self.assertEqual(self.saved(), before)
        self.button("Keep all 3", self.month_bar).click()
        self.assertEqual(self.drafts(), [])
        expect(self.month_bar).to_be_hidden()
        self.key("Meta+z")
        self.assertEqual(self.saved(), before)

    def test_levelling_the_month_reviews_nothing(self):
        self.fill()
        level = self.page.locator("#lvLevel")
        expect(level).to_be_enabled()
        level.click()
        self.assertTrue(any(p.get("gain") for p in self.saved() if p["source"] in SOURCES), "Nothing was levelled")
        self.assertEqual(self.drafts(), SOURCES)
        self.page.locator("#lvReset").click()
        self.assertEqual(self.drafts(), SOURCES)

    def test_next_from_an_ordinary_pick(self):
        self.fill()
        self.key("Home")                                 # the user's own pick
        expect(self.page.locator("#draftKeep")).to_be_hidden()
        self.page.locator("#draftNext").click()
        expect(self.page.locator("#draftKeep")).to_be_visible()
        self.assertEqual(self.drafts(), SOURCES)


class DraftCelebration(UI):
    """February has a single day, so one auto-pick completes the month."""
    def test_waits_for_the_review(self):
        page = self.page
        page.locator("#months").get_by_role("button", name="Feb", exact=True).click()
        expect(self.card("feb_j.mov")).to_be_visible()
        status = dict(optedIn=True, running=False, done=1, total=1, active=[], failed={}, results={"feb_j.mov": [suggestion(0, 1)]})
        page.route(f"{self.url}/api/p/{B.PID}/suggest/{B.FEB}", lambda r: r.fulfill(json=status))
        page.locator("#draftMonth").click()
        expect(page.locator("#draftSwap")).to_have_text(re.compile("Only suggestion"))
        expect(page.locator("#pfDays")).to_have_text("✓ All 1 day")
        self.assertEqual(page.locator(".confetti").count(), 0, "Celebrated before the review")
        self.key("k")
        expect(page.locator("#toast")).to_contain_text("February is complete")
        page.route(f"{self.url}/api/p/{B.PID}/render/{B.FEB}", lambda r: r.fulfill(json={"state": "none"}))
        with page.expect_request(lambda r: r.method == "POST" and r.url.endswith("/render/" + B.FEB)):
            page.locator("#draftSummary").get_by_role("button", name="Render February").click()
        self.key("Escape")
        expect(page.locator("#renderModal")).to_be_hidden()
        self.key("x")
        self.key("Meta+z")
        expect(page.locator("#toast"), "Still says the month is complete").to_be_hidden(timeout=1000)
        page.locator("#draftSummary").get_by_role("button", name="Undo auto-pick").click()
        expect(page.locator("#cull")).to_be_hidden()     # nothing left to look at
        self.assertEqual(self.saved(B.FEB), [])
