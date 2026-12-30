"""Culling playback and gain adjustments on real synthetic sources."""
from playwright.sync_api import TimeoutError

from .ui import B, UI, expect


class MonthPlayer(UI):
    def seed(self):
        # Distinct cuts of the same silent source, independent of the audio device.
        B.save_month(B.JAN, [B.pick("noaudio_f.mov", 3, 30), B.pick("noaudio_f.mov", 39, 15)])

    def test_month_player_and_grid_loops(self):
        self.key("x")
        grid = self.page.locator("#cullGrid")
        loops = grid.locator("video.on")
        expect(loops).to_have_count(2)
        for loop, interval in [(loops.first, "f=3&n=30"), (loops.last, "f=39&n=15")]:
            expect(loop).to_have_attribute("src", f"/api/loop/noaudio_f.mov?{interval}&z=1")
            expect(loop).to_have_js_property("muted", True)
            expect(loop).to_have_js_property("loop", True)
            expect(loop).to_have_js_property("paused", False)

        self.key("ArrowRight")
        info = self.page.locator("#mpInfo")
        expect(info).to_contain_text("#2 of 2")
        self.page.locator("#cullFromStart").click()
        expect(info, "Play month should start at the first pick regardless of selection").to_contain_text("#1 of 2")
        player = self.page.locator("#mpStage video.on")
        expect(player).to_have_js_property("paused", False)
        expect(loops.first, "Grid loops must pause during month playback").to_have_js_property("paused", True)
        expect(info).to_contain_text("#2 of 2")
        expect(player).to_have_js_property("paused", True)
        self.assertAlmostEqual(player.evaluate("v => v.currentTime"), 54 / 30, delta=0.1,
                               msg="The player should stop at the end of the second cut")
        expect(loops.last, "Loops should resume when the month ends").to_have_js_property("paused", False)

        self.key("ArrowLeft")
        expect(grid.locator(".cur .cord")).to_have_text("1")
        self.key("Enter")
        expect(self.page.locator("#cull")).to_be_hidden()
        expect(self.page.locator("#inpoint")).to_contain_text("· f3")


class Levels(UI):
    def seed(self):
        B.save_month(B.JAN, [B.pick("v_a.mov", 6), B.pick("noaudio_f.mov", 3), B.pick("fps24_h.mov", 9)])

    def test_measured_levels_and_peak_limits(self):
        self.key("x")
        chart = self.page.locator("#lvChart")
        expect(chart.locator(".silent")).to_have_attribute("title", "#2 · silent")
        # Fixture peaks are 0.25 of full scale on the left, and 0.25 / sqrt(2) after mono to stereo.
        expect(chart.get_by_role("button").first).to_have_attribute("title", "#1 · −17.1 dB RMS · peak −12.0 dB")
        expect(chart.get_by_role("button").last).to_have_attribute("title", "#3 · −18.1 dB RMS · peak −15.1 dB")
        target = self.page.locator("#lvTarget")
        expect(target).to_have_value("-17.5")
        target.fill("0")
        target.press("Tab")
        self.page.locator("#lvLevel").click()
        badges = self.page.locator("#cullGrid .cgain")
        expect(badges).to_have_text(["+11.0 dB", "", "+12.0 dB"])
        self.assertEqual([p.get("gain") for p in self.saved()], [11, None, 12],
                         "Level all should respect the peak ceiling, skip silence and limit boost")
        self.key("Meta+z")
        expect(badges).to_have_text(["", "", ""])
        self.assertEqual([p.get("gain") for p in self.saved()], [None] * 3, "One undo should restore every gain")

        self.key("Meta+Shift+z")
        expect(badges).to_have_text(["+11.0 dB", "", "+12.0 dB"])
        self.page.locator("#lvReset").click()
        expect(badges, "Reset should clear every pick, including unselected ones").to_have_text(["", "", ""])
        self.assertEqual([p.get("gain") for p in self.saved()], [None] * 3)
        self.key("Meta+z")
        self.assertEqual([p.get("gain") for p in self.saved()], [11, None, 12], "One undo should restore all gains")

    def test_adjust_selected_gain_while_previewing_a_cue(self):
        self.cue("h_b.mov", 0.4)
        self.key("x")
        bars = self.page.locator("#lvChart button")
        expect(bars.nth(1)).to_have_attribute("title", "#2 · silent")
        bars.last.click()
        expect(self.page.locator("#mpInfo")).to_contain_text("#3 of 3")
        self.key("-")
        expect(self.page.locator("#lvGain")).to_have_value("-1")
        expect(self.page.locator("#lvGainVal")).to_have_text("−1.0 dB")
        self.assertEqual([p.get("gain") for p in self.saved()], [None, None, -1],
                         "A cued clip must not intercept changes to the selected pick")
        self.key("Meta+z")
        expect(self.page.locator("#lvGain")).to_have_value("0")
        self.assertEqual([p.get("gain") for p in self.saved()], [None] * 3)


class LastCut(UI):
    def test_undo_last_cut_reopens_pick(self):
        self.key("n")
        self.key("Enter")
        original = self.saved()
        self.key("x")
        self.key("Delete")
        self.assertEqual(self.saved(), [])
        self.key("Meta+z")
        self.assertEqual(self.saved(), original)
        expect(self.page.locator("#mpInfo")).to_contain_text("#1 of 1")
        self.key("Enter")
        expect(self.page.locator("#cull")).to_be_hidden()
        expect(self.page.locator("#pPos")).to_contain_text("#1 of 1")


class Replay(UI):
    def seed(self):
        B.save_month(B.JAN, [B.pick("noaudio_f.mov", 4, 36)])

    def test_play_month_restarts_single_pick(self):
        self.key("x")
        player = self.page.locator("#mpStage video.on")
        expect(player).to_have_js_property("paused", True)
        for play in ("first play", "replay"):
            self.page.locator("#cullFromStart").click()
            # The clock must advance inside this pick. A play event at the end is not a replay.
            try:
                self.page.wait_for_function("""() => {
                    const v = document.querySelector('#mpStage video.on');
                    return v && !v.paused && !v.seeking && v.currentTime > 0.3 && v.currentTime < 1.2;
                }""")
            except TimeoutError:
                self.fail(f"Play month did not advance through the pick on {play}, at {player.evaluate('v => v.currentTime')}s")
            expect(player).to_have_js_property("paused", True)
            self.assertAlmostEqual(player.evaluate("v => v.currentTime"), 40 / 30, delta=0.1)


class CutSelection(UI):
    def seed(self):
        B.save_month(B.JAN, [B.pick("v_a.mov", 3), B.pick("h_b.mov", 8, draft=True), B.pick("noaudio_f.mov", 5)])

    def check_cut(self, index, source):
        self.key("x")
        cards = self.page.locator(".ccard")
        cards.nth(index).click()
        current = self.page.locator(".ccard.cur")
        original = current.get_attribute("data-id")
        self.key("Delete")
        expect(cards).to_have_count(2)
        following = current.get_attribute("data-id")
        self.key("Meta+z")
        expect(current).to_have_attribute("data-id", original)
        expect(self.page.locator("#mpStage video.on")).to_have_attribute("src", "/api/proxy/" + source)
        self.assertEqual(self.saved()[index]["id"], original)
        self.key("Meta+Shift+z")
        expect(current).to_have_attribute("data-id", following)
        self.assertNotIn(original, [p["id"] for p in self.saved()])

    def test_review_cut_draft(self):
        self.check_cut(1, "h_b.mov")

    def test_review_cut_pick(self):
        self.check_cut(0, "v_a.mov")
