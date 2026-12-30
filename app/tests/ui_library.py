"""What happens to existing picks when the set of clips changes."""
import json
import re
import subprocess

from .ui import B, UI, expect, http


def edit_list(month):
    return json.loads(B.E.edits_path(B.PROJ, month).read_text())


class Scan(UI):
    def seed(self):
        # Hide one synthetic source from startup's scan, then bring it back in place.
        self.source = B.SOURCE / "h_b.mov"
        self.absent = self.source.rename(B.SOURCE / ".away.mov")
        B.save_month(B.JAN, [B.pick("h_b.mov", 18), B.pick("v_a.mov", 9)], custom=True)

    def test_rescan_returns_missing_pick_in_place(self):
        expect(self.card("h_b.mov")).to_have_count(0)
        aside = self.page.locator("#orphans")
        aside.get_by_role("button", name="1 pick set aside").click()
        expect(aside.locator("li")).to_contain_text("h_b.mov")
        expect(aside.locator(".why")).to_have_text("file missing")

        self.key("3")  # Edit the remaining pick while the first one is missing.
        before = self.saved()
        self.assertEqual([(p["source"], p["inFrame"], p["frames"]) for p in before],
                         [("h_b.mov", 18, 30), ("v_a.mov", 9, 45)], "A save lost or reordered the missing pick")

        self.absent.rename(self.source)
        self.page.locator("#rescanBtn").click()
        expect(self.card("h_b.mov").get_by_text("NEW", exact=True)).to_be_visible()
        expect(aside).to_be_hidden()
        expect(self.rows.locator(".pl-1")).to_contain_text(["Jan 6", "Jan 5"])
        expect(self.rows.locator(".pl-2")).to_have_text(["@ 0.6s · 30f", "@ 0.3s · 45f"])
        self.assertEqual(self.saved(), before, "Scan changed the saved edits")


class Library(UI):
    def test_remove_and_restore_selected_range(self):
        first, last = self.card("v_a.mov"), self.card("rot270_c.mov")

        def select_range():
            first.locator(".time").click(modifiers=["Meta"])
            last.locator(".time").click(modifiers=["Shift"])
            expect(self.page.locator("#sbCount")).to_have_text("3 selected")
            expect(self.page.locator("#ovPop")).to_be_hidden()

        first.locator(".pickbtn").click()
        self.card("rot90_d.mov").locator(".pickbtn").click()
        select_range()
        self.page.locator("#sbRemove").click()
        self.assertEqual([p["source"] for p in self.saved()], ["rot90_d.mov"], "Remove must spare unselected picks")
        self.assertCountEqual(edit_list(B.JAN)["hidden"], ["v_a.mov", "h_b.mov", "rot270_c.mov"])
        expect(self.rows).to_have_count(1)
        for clip in (first, self.card("h_b.mov"), last):
            expect(clip).to_be_hidden()

        self.page.get_by_text("Show removed", exact=True).click()
        select_range()
        self.page.locator("#sbRestore").click()
        self.saved()
        self.assertEqual(edit_list(B.JAN)["hidden"], [], "Restored clips should stay on the timeline")
        self.page.get_by_text("Show removed", exact=True).click()
        for clip in (first, self.card("h_b.mov"), last):
            expect(clip).to_be_visible()

    def test_override_moves_pick_and_undo_returns_it(self):
        clip = self.card("v_a.mov")
        self.cue()
        self.pick()
        original = self.saved()
        clip.locator(".time").click()
        dialog = self.page.locator("#ovPop")
        dialog.locator('input[type="date"]').fill(f"{B.FEB}-03")
        dialog.locator('input[type="time"]').fill("17:42:06")
        dialog.get_by_role("combobox").select_option(label="Ana")
        dialog.get_by_role("button", name="Save").click()
        expect(clip).to_have_count(0)
        expect(self.rows).to_have_count(0)
        self.assertEqual(edit_list(B.JAN)["picks"], [], "Moving a pick left a duplicate in January")

        months = self.page.locator("#months")
        months.get_by_role("button", name="Feb", exact=True).click()
        expect(clip.locator(".time")).to_contain_text("17:42")
        expect(clip.locator(".who")).to_have_text("Ana")
        expect(self.rows).to_contain_text("Feb 3")
        self.assertEqual(self.saved(B.FEB), original, "The same pick must travel with the clip")

        self.page.locator("#toast").get_by_role("button", name="Undo").click()
        expect(clip).to_have_count(0)
        expect(self.rows).to_have_count(0)
        self.assertEqual(edit_list(B.FEB)["picks"], [], "Undo left a duplicate in February")
        months.get_by_role("button", name="Jan", exact=True).click()
        expect(clip.locator(".strip:not(.loading)")).to_be_visible()
        expect(clip.locator(".time")).to_have_text("10:00")
        expect(clip.locator(".who")).to_have_count(0)
        expect(self.rows).to_contain_text("Jan 5")
        self.assertEqual(self.saved(), original, "Undo failed to return the original pick")



class PendingDate(UI):
    def seed(self):
        B.save_month(B.FEB, [B.pick("feb_j.mov", 0)])

    def hold_date_change(self):
        self.cue()
        self.pick()
        original = self.saved()
        self.card("v_a.mov").locator(".time").click()
        dialog = self.page.locator("#ovPop")
        dialog.locator('input[type="date"]').fill(f"{B.FEB}-03")
        url = f"{self.url}/api/p/{B.PID}/overrides"
        held = []
        self.page.route(url, lambda route: held.append(route), times=1)
        with self.page.expect_request(url):
            dialog.get_by_role("button", name="Save").click()
        return held[0], original

    def test_pick_while_saving_date(self):
        held, original = self.hold_date_change()
        try:
            self.card("h_b.mov").locator(".pickbtn").click()
            expect(self.page.locator("#toast")).to_contain_text("saving the date change")
            self.assertEqual(edit_list(B.JAN)["picks"], original, "The date change is still pending")
        finally:
            held.continue_()
        expect(self.rows).to_have_count(0)
        self.card("h_b.mov").locator(".pickbtn").click()
        self.assertEqual([p["source"] for p in self.saved()], ["h_b.mov"], "Retry should add just one pick")
        self.assertEqual(edit_list(B.FEB)["picks"][0], original[0], "The moved pick should be preserved")

    def test_switch_during_date_change(self):
        date, original = self.hold_date_change()
        url = f"{self.url}/api/p/{B.PID}/month/{B.FEB}"
        held = []
        self.page.route(url, lambda r: r.continue_() if held else held.append(r))
        with self.page.expect_request(url):
            self.page.locator("#months").get_by_role("button", name="Feb", exact=True).click()
        expect(self.page.locator("#days")).to_contain_text("Scanning")
        date.continue_()
        expect(self.page.locator("#toast")).to_contain_text("Moved")
        with self.page.expect_request_finished(lambda r: r == held[0].request):
            held[0].continue_()
        expect(self.page.locator("#months .on"), "The date save took us back to January").to_have_text("Feb")
        expect(self.rows.locator(".pl-1")).to_contain_text(["Feb 3", "Feb 10"])
        self.assertEqual(self.saved(B.FEB)[0]["id"], original[0]["id"])


class PendingDateDrag(UI):
    def seed(self):
        B.save_month(B.JAN, [B.pick("v_a.mov", 15), B.pick("h_b.mov", 6)])

    def test_date_save_blocks_pick_drags(self):
        self.rows.last.click()
        self.card("v_a.mov").locator(".time").click()
        dialog = self.page.locator("#ovPop")
        dialog.locator('input[type="date"]').fill(f"{B.FEB}-03")
        held = []
        url = f"{self.url}/api/p/{B.PID}/overrides"
        self.page.route(url, lambda r: held.append(r), times=1)
        with self.page.expect_request(url):
            dialog.get_by_role("button", name="Save").click()
        try:
            for selector in ("#railSeg", "#cropWin"):
                with self.subTest(handle=selector):
                    handle = self.page.locator(selector)
                    handle.hover()
                    box = handle.bounding_box()
                    self.page.mouse.down()
                    self.page.mouse.move(box["x"] + box["width"] / 2 + 50, box["y"] + box["height"] / 2, steps=4)
                    self.page.mouse.up()
                    self.assertAlmostEqual(handle.bounding_box()["x"], box["x"], delta=1,
                                           msg=f"{selector} appeared to accept an edit that cannot be saved")
            expect(self.page.locator("#toast")).to_contain_text("saving the date change")
        finally:
            held[0].continue_()
        expect(self.page.locator("#toast")).to_contain_text("Moved")
        pick, = self.saved()
        self.assertEqual((pick["source"], pick["inFrame"], pick["crop"]["x"]), ("h_b.mov", 6, 0.5))


class OtherShape(UI):
    def seed(self):
        B.set_video(show="horizontal")

    def test_show_the_clips_of_the_other_shape(self):
        """A month whose clips are all of the other shape says so at the top, not after 28 empty days."""
        self.page.evaluate("location.hash = '2031-02'")
        notice = self.page.locator("#days > :first-child")
        expect(notice).to_contain_text("all vertical. The project shows only horizontal ones")
        notice.get_by_role("button", name="Show all clips").click()
        expect(self.page.locator("#days .clip").first).to_be_visible()
        expect(self.page.locator("#days .hidden-shape")).to_have_count(0)

    def test_clip_without_usable_sound_says_so(self):
        def month(route):
            reply = route.fetch()
            body = reply.json()
            for day in body["days"]:
                for clip in day["clips"]:
                    clip["audio_unsupported"] = "apac"
            route.fulfill(response=reply, json=body)
        self.page.route(f"**/month/{B.JAN}*", month)
        self.page.reload()
        expect(self.page.locator("#days .clip .nosound").first).to_have_attribute("title", re.compile("apac.*silent in the video"))


class HiddenShape(UI):
    """A vertical project: h_b.mov (January 6) is the horizontal clip."""
    def seed(self):
        B.set_video(show="auto")
        self.addCleanup(B.set_video, show="all")

    def setUp(self):
        super().setUp()
        self.switch = self.page.locator("#shapeToggle")
        self.toast = self.page.locator("#toast")

    def film(self, name, size):
        subprocess.run([B.C.FFMPEG, "-v", "error", "-y", "-f", "lavfi", "-i", f"testsrc2=s={size}:r=30:d=1", "-metadata",
                        "creation_time=2031-01-25T12:00:00Z", "-c:v", "libx264", "-pix_fmt", "yuv420p", str(B.SOURCE / name)], check=True)

    def test_switch_shows_and_hides_them_and_keeps_undo(self):
        expect(self.switch).to_have_text("Show horizontal (1)")
        expect(self.card("h_b.mov")).to_have_count(0)
        self.card("v_a.mov").locator(".pickbtn").click()
        self.saved()
        self.switch.locator(".sw").click()
        expect(self.card("h_b.mov")).to_be_visible()
        expect(self.switch.locator("input")).to_be_checked()
        self.assertEqual(json.loads((B.PROJ.dir / "project.json").read_text())["video"]["show"], "all")
        self.key("Meta+z")
        expect(self.rows).to_have_count(0)
        self.key("Meta+Shift+z")
        expect(self.rows).to_have_count(1)

        self.card("h_b.mov").locator(".pickbtn").click()
        expect(self.rows).to_have_count(2)
        self.saved()
        self.switch.locator(".sw").click()   # a picked clip stays
        expect(self.switch.locator("input")).not_to_be_checked()
        expect(self.card("h_b.mov")).to_be_visible()
        self.page.reload()
        expect(self.card("h_b.mov")).to_be_visible()
        self.assertEqual(json.loads((B.PROJ.dir / "project.json").read_text())["video"]["show"], "auto")

    def test_hiding_drops_undo_steps_that_need_a_hidden_clip(self):
        self.switch.locator(".sw").click()
        card = self.card("h_b.mov")
        card.locator(".pickbtn").click()
        expect(self.rows).to_have_count(1)
        self.key("Meta+z")   # the redo step now picks a clip that is about to be hidden
        expect(self.rows).to_have_count(0)
        self.saved()
        self.switch.locator(".sw").click()
        expect(card).to_have_count(0)
        self.key("Meta+Shift+z")
        expect(self.rows).to_have_count(0)
        self.assertEqual(self.errors, [])

    def test_scan_says_a_new_clip_is_hidden(self):
        self.film("wide.mp4", "160x90")
        self.page.locator("#rescanBtn").click()
        expect(self.toast).to_contain_text("1 new clip is hidden because it is horizontal")
        expect(self.switch).to_have_text("Show horizontal (2)")
        self.toast.get_by_role("button", name="Show").click()
        card = self.card("wide.mp4")
        expect(card.get_by_text("NEW", exact=True)).to_be_visible()
        expect(card).to_be_in_viewport()

    def test_clip_added_while_the_page_was_closed(self):
        self.film("wide.mp4", "160x90")   # as the scan at start-up adds it, before the page opens
        http.call("POST", "/api/scan", base=self.url)
        http.wait_for(lambda: http.call("GET", "/api/scan", base=self.url)[1]["state"] == "done", "scan")
        self.page.reload()
        expect(self.toast).to_contain_text("1 new clip is hidden because it is horizontal")
        self.page.reload()   # said once
        expect(self.switch).to_have_text("Show horizontal (2)")
        expect(self.toast).to_be_hidden()

    def test_a_visible_new_clip_has_no_such_message(self):
        self.film("tall.mp4", "90x160")
        self.page.locator("#rescanBtn").click()
        expect(self.toast).to_contain_text("1 new clip")
        expect(self.toast).not_to_contain_text("hidden")
