"""Follow a moment from the filmstrip into the preview, then into the saved list."""
from playwright.sync_api import TimeoutError as PlaywrightTimeout

from .ui import B, UI, expect

GAP_REST_MS = 450  # Three times the grace period for leaving a clip.
NO_SAVE_MS = 500   # Twice the autosave delay.


class Filmstrip(UI):
    # Keep looping playback independent of the headless audio clock. The second strip
    # we skim (h_b.mov) has audio, so muting is checked on both kinds of preview.
    def assert_preview(self, name, second, *, skimming):
        video = self.page.locator("#video")
        expect(video).to_be_visible()
        expect(video).to_have_attribute("src", f"/api/proxy/{name}")
        expect(video).to_have_js_property("paused", skimming)
        expect(video).to_have_js_property("muted", skimming)
        # Mouse coordinates round to pixels. Skimming should be within half a frame.
        # A playing cue should advance beyond the seek point inside the chosen second.
        try:
            self.page.wait_for_function("""([start, skim]) => {
                const v = document.querySelector('#video');
                if (v.currentSrc !== v.src || v.readyState < 2 || v.seeking) return false;
                if (v.muted !== skim || v.paused !== skim) return false;
                return skim ? Math.abs(v.currentTime - start) < 1 / 60
                            : v.currentTime > start + 0.05 && v.currentTime < start + 1;
            }""", arg=[second, skimming])
        except PlaywrightTimeout:
            state = video.evaluate("""v => ({src: v.currentSrc, currentTime: v.currentTime,
                readyState: v.readyState, paused: v.paused, seeking: v.seeking})""")
            action = "pause at" if skimming else "play from"
            self.fail(f"The preview should {action} {second}s in {name}, got {state}")

    def assert_skim(self, name, second):
        expect(self.page.locator("#pPos")).to_be_visible()
        expect(self.page.locator("#pPos")).to_have_text(f"Skimming · {second:.1f}s")
        self.assert_preview(name, second, skimming=True)

    def assert_playing_cue(self, second):
        expect(self.page.locator("#pPos")).to_have_text("Previewing · not picked")
        expect(self.page.locator("#inpoint")).to_contain_text(f"· f{round(second * 30)}")
        self.assert_preview("noaudio_f.mov", second, skimming=False)

    def test_idle_filmstrips(self):
        # Scroll later to a strip whose tiles have been waiting outside the preview margin.
        strip = self.page.locator(".clip .strip").last
        expect(strip).to_have_class("strip loading")
        self.assertEqual(strip.evaluate("s => s.getAnimations({subtree:true}).length"), 0)
        strip.scroll_into_view_if_needed()
        expect(strip).to_have_class("strip")
        self.assertIn("/api/strip/", strip.locator(".tile").first.evaluate("t => t.style.backgroundImage"))

    def test_skim_returns_to_playing_cue(self):
        self.cue("noaudio_f.mov", 0.4)
        self.assert_playing_cue(0.4)
        self.skim("noaudio_f.mov", 0.6)  # Further along the same strip, without leaving the card.
        self.assert_skim("noaudio_f.mov", 0.6)
        self.skim("h_b.mov", 0.8)
        self.assert_skim("h_b.mov", 0.8)
        self.page.locator("#panel").hover()
        self.assert_playing_cue(0.4)

    def test_skim_survives_both_gaps_and_click(self):
        card = self.card("noaudio_f.mov")
        for gap, second in (("between frames", 0.4), ("above the bar", 0.6)):
            self.skim("noaudio_f.mov", second)
            self.assert_skim("noaudio_f.mov", second)
            # Move well away from the skimmed x. Clicking a gap should use the last moment,
            # not estimate a new one from where the mouse came to rest.
            first = card.locator(".tile").first.bounding_box()
            if gap == "between frames":
                next_tile = card.locator(".tile").nth(1).bounding_box()
                x = (first["x"] + first["width"] + next_tile["x"]) / 2
                y = first["y"] + first["height"] / 2
                target = ".strip"
            else:
                bar = card.locator(".mini").bounding_box()
                x = first["x"] + first["width"] / 2
                y = (first["y"] + first["height"] + bar["y"]) / 2
                target = ".clip"
            self.page.mouse.move(x, y)
            self.assertTrue(self.page.evaluate("([x,y,sel]) => document.elementFromPoint(x,y)?.matches(sel)",
                                               [x, y, target]), f"Pointer missed the gap {gap}")
            self.page.wait_for_timeout(GAP_REST_MS)
            self.assert_skim("noaudio_f.mov", second)
            self.page.mouse.click(x, y)
            self.assert_playing_cue(second)
        expect(self.rows).to_have_count(0)

    def test_click_only_previews_until_pick(self):
        self.cue("noaudio_f.mov", 0.4)  # Inside the tile that starts at 0.25s.
        self.assert_playing_cue(0.4)
        self.page.wait_for_timeout(NO_SAVE_MS)
        expect(self.rows, "A preview is not a pick").to_have_count(0)
        self.assertFalse(B.E.edits_path(B.PROJ, B.JAN).exists(), "Clicking a frame wrote an edit list")
        self.pick()
        expect(self.rows).to_have_count(1)
        expect(self.rows).to_contain_text("Jan 10")
        expect(self.rows).to_contain_text("@ 0.4s · 30f")
        self.assertEqual([(p["source"], p["inFrame"], p["frames"]) for p in self.saved()],
                         [("noaudio_f.mov", 12, 30)], "Pick should save precisely the interval just previewed")
