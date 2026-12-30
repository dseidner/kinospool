"""Changes to the pick list, from the preview to the finished month."""
import re

from .ui import B, UI, expect
from . import fixtures as FX, measure as M


class PickHistory(UI):
    def test_undo_and_redo(self):
        self.cue("v_a.mov", 1.4)  # Frame 42
        self.pick()

        def check(action, frames=None, zoom=1):
            picks = self.saved()
            if frames is None:
                expect(self.rows, action).to_have_count(0)
                expect(self.page.locator("#previewEmpty"), action).to_be_visible()
                self.assertEqual(picks, [], action)
                return
            expect(self.rows, action).to_have_count(1)
            expect(self.rows, action).to_contain_text(f"{frames}f")
            expect(self.page.locator("#previewBody"), action).to_be_visible()
            expect(self.page.locator("#zoomVal"), action).to_have_text(f"{zoom:.2f}×")
            expect(self.page.locator("#inpoint"), action).to_contain_text("f42")
            self.assertEqual([(p["source"], p["inFrame"], p["frames"], p["crop"]) for p in picks],
                             [("v_a.mov", 42, frames, {"x": 0.5, "y": 0.5, "zoom": zoom})], action)
            self.assertEqual(self.rows.get_attribute("data-id"), picks[0]["id"], action)

        check("Pick", 30)
        self.key("]")
        check("Zoom in", 30, 1.05)
        self.key("3")
        check("Lengthen to 1.5 seconds", 45, 1.05)
        self.key("Delete")
        check("Remove")

        for action, state in [("Remove", (45, 1.05)), ("Length", (30, 1.05)), ("Zoom", (30,)), ("Pick", ())]:
            self.key("Meta+z")
            check("Undo " + action, *state)
        for action, state in [("Pick", (30,)), ("Zoom", (30, 1.05)), ("Length", (45, 1.05)), ("Remove", ())]:
            self.key("Meta+Shift+z")
            check("Redo " + action, *state)


    def test_click_on_the_chosen_second_is_not_an_undo_step(self):
        self.card("v_a.mov").locator(".pickbtn").click()
        self.key("ArrowRight")
        self.assertEqual(self.saved()[0]["inFrame"], 1)
        self.page.locator("#railSeg").click()
        self.key("Meta+z")
        self.assertEqual(self.saved()[0]["inFrame"], 0)

    def test_undo_message_is_about_the_last_step(self):
        self.card("v_a.mov").locator(".pickbtn").click()
        undo = self.page.locator("#toast").get_by_role("button", name="Undo")
        expect(undo).to_be_visible()
        self.key("ArrowRight")
        expect(undo, "It would undo the nudge, not the pick").to_be_hidden(timeout=1000)
        self.key("Delete")
        expect(undo).to_be_visible()
        self.key("l")
        expect(self.page.locator("#lc")).to_be_visible()
        expect(undo, "It would change the month behind Long clips").to_be_hidden(timeout=1000)


class EditedMonth(UI):
    def seed(self):
        # Deliberately out of filming order, with two different in-points and lengths.
        B.save_month(B.JAN, [B.pick("h_b.mov", 15, 9), B.pick("v_a.mov", 30, 12)], custom=True)

    def test_reload_custom_order_crop_and_length(self):
        duration = self.page.locator("#picksDur")
        expect(duration).to_have_text("21 frames · 0:00.7")
        self.key("]")
        self.key("3")
        before = self.saved()
        self.assertEqual([(p["source"], p["frames"], p["crop"]["zoom"]) for p in before],
                         [("h_b.mov", 45, 1.05), ("v_a.mov", 12, 1)], "the edit must reach disk before reload")

        expect(duration).to_have_text("57 frames · 0:01.9")
        self.page.reload()
        expect(duration).to_have_text("57 frames · 0:01.9")
        expect(self.page.locator("#chronoBtn")).to_be_visible()
        expect(self.rows.locator(".pl-1")).to_contain_text(["Jan 6", "Jan 5"])
        expect(self.rows.locator(".pl-2")).to_have_text(["@ 0.5s · 45f · crop", "@ 1s · 12f"])
        expect(self.page.locator("#zoomVal")).to_have_text("1.05×")
        expect(self.page.locator("#lenFrames")).to_have_value("45")
        self.rows.last.click()
        expect(self.page.locator("#zoomVal")).to_have_text("1.00×")
        expect(self.page.locator("#lenFrames")).to_have_value("12")
        self.assertEqual(self.saved(), before, "reopening or selecting a pick changed the saved month")

    def test_cull_from_footer(self):
        self.scroll_up(-500)
        self.page.locator("#pfCull").click()
        grid = self.page.locator("#cullGrid .ccard")
        both = ["6 · 09:30", "5 · 10:00"]
        expect(self.page.locator("#cull")).to_be_visible()
        expect(grid.locator(".cwhen")).to_have_text(both)
        grid.first.hover()
        grid.first.locator(".cx").click()
        expect(grid.locator(".cwhen")).to_have_text(both[1:])
        self.assertEqual([p["source"] for p in self.saved()], ["v_a.mov"], "cut the wrong pick")
        self.key("Meta+z")
        expect(grid.locator(".cwhen")).to_have_text(both)
        self.assertEqual([p["source"] for p in self.saved()], ["h_b.mov", "v_a.mov"], "undo lost the custom order")
        self.page.locator("#cullClose").click()
        expect(self.page.locator("#cull")).to_be_hidden()
        expect(self.rows.locator(".pl-1")).to_contain_text(["Jan 6", "Jan 5"])
        expect(self.page.locator("#previewBody")).to_be_visible()

    def test_render_month(self):
        self.page.locator("#renderBtn").click()
        expect(self.page.locator("#rmFoot")).to_contain_text("Rendered 2 clips, 21 frames", timeout=60000)
        movie = self.page.locator("#renderVideo")
        expect(movie).to_be_visible()
        expect(movie).to_have_attribute("src", re.compile(rf"/p/{B.PID}/renders/{B.JAN}\.mp4\?"))
        decoded = M.frame_codes(B.PROJ.renders_dir / f"{B.JAN}.mp4")
        expected = FX.pick_codes(B.FXS["h_b.mov"], 15, 9) + FX.pick_codes(B.FXS["v_a.mov"], 30, 12)
        self.assertEqual([code for code, _ in decoded], expected, "Render cut the wrong frames or order")
        self.assertLess(max(distance for _, distance in decoded), 2, "Render blended source frames")
