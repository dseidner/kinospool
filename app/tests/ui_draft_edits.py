"""Only a deliberate edit to a draft accepts it, and undo brings its mark back."""
from . import ui_picking
from .ui import B, expect


class DraftEdits(ui_picking.Reorder):
    def seed(self):
        B.save_month(B.JAN, [B.pick("h_b.mov", 15, draft=True), B.pick("v_a.mov", 45, draft=True)], custom=True)

    def check_edit(self):
        first, second = self.saved()
        self.assertNotIn("draft", first)
        self.assertIs(second.get("draft"), True, "The other draft was accepted by mistake")
        expect(self.rows.first).not_to_contain_text("Auto")
        expect(self.rows.last).to_contain_text("Auto")
        self.key("Meta+z")
        self.assertEqual([p.get("draft") for p in self.saved()], [True, True])
        expect(self.page.locator("#pickList li.draft")).to_have_count(2)
        return first

    def test_frame_and_framing(self):
        self.key("ArrowRight")
        self.assertEqual(self.check_edit()["inFrame"], 16)
        self.key("w")
        self.assertEqual(self.check_edit()["fit"], "fit")

    def test_gain_during_cue(self):
        self.cue("rot270_c.mov")
        self.key("x")
        self.key("ArrowRight")
        self.key("-")
        first, second = self.saved()
        self.assertIs(first.get("draft"), True)
        self.assertNotIn("draft", second)
        self.assertEqual(second["gain"], -1)
        self.key("Meta+z")
        self.assertEqual([p.get("draft") for p in self.saved()], [True, True])

    def test_preview_drags(self):
        for selector in ("#cropWin", "#railSeg"):
            with self.subTest(handle=selector):
                handle = self.page.locator(selector)
                handle.hover()
                box = handle.bounding_box()
                self.page.mouse.down()
                self.page.mouse.move(box["x"] + box["width"] / 2 + 20, box["y"] + box["height"] / 2, steps=3)
                self.page.mouse.up()
                p = self.check_edit()
                if selector == "#cropWin":
                    self.assertGreater(p["crop"]["x"], 0.5)
                else:
                    self.assertGreater(p["inFrame"], 15)

    def test_dragging_one_row_leaves_the_other_draft(self):
        self.drag_last_to_first()
        self.assertEqual(self.check_edit()["source"], "v_a.mov")
