"""Arrange the full video, change the soundtrack and verify a real export."""
import json
import re

from .ui import B, UI, expect
from . import fixtures as FX, measure as M, test_server as http

NO_LATE_UPDATE_MS = 350  # An earlier visit must not repaint this one.


class TwoMonths(UI):
    def seed(self):
        B.save_month(B.JAN, [B.pick("v_a.mov", 12, 9)])
        B.save_month(B.FEB, [B.pick("feb_j.mov", 6, 12)])

    def saved_video(self):
        expect(self.page.locator("#yrSave")).to_have_attribute("data-state", "saved")
        return json.loads((B.PROJ.edits_dir / "year.json").read_text())


class FullVideo(TwoMonths):
    def test_no_drop_after_leaving_full(self):
        from osad import year

        self.key("y")
        labels = self.page.locator("#yrLaneVid .nm")
        expect(labels).to_have_text(["Jan", "Feb"])
        self.page.locator("#yrLaneVid .yr-item").first.hover()
        self.page.mouse.down()
        self.key("Escape")  # The pending drag has not crossed its movement threshold.
        expect(self.page.locator("#yr")).to_be_hidden()
        self.page.mouse.move(700, 100, steps=5)
        self.page.mouse.up()
        self.key("y")
        expect(self.page.locator("#yr")).to_be_visible()
        expect(labels, "Releasing after closing Full removed January").to_have_text(["Jan", "Feb"])
        self.assertEqual(year.load(B.PROJ)["skip"], [])

    def test_reorder_months_and_restore_calendar(self):
        self.key("y")
        labels = self.page.locator("#yrLaneVid .nm")
        expect(labels).to_have_text(["Jan", "Feb"])
        self.page.locator("#yrLaneVid .yr-item").last.click()
        self.key("[")
        expect(labels).to_have_text(["Feb", "Jan"])
        order = self.saved_video()["sequence"]
        self.assertEqual(order[:2], [{"month": B.FEB}, {"month": B.JAN}], "Moved month was not saved first")
        self.page.reload()
        expect(labels).to_have_text(["Feb", "Jan"])
        self.page.locator("#yrCal").click()
        expect(labels).to_have_text(["Jan", "Feb"])
        expect(self.page.locator("#yrCal")).to_be_hidden()
        self.saved_video()
        self.page.reload()
        expect(labels).to_have_text(["Jan", "Feb"])

    def test_trim_and_crossfade_tracks(self):
        self.key("y")
        tracks = [B.C.DATA / "Low.wav", B.C.DATA / "High.wav"]
        for index, path in enumerate(tracks):
            FX._write_wav(path, offset=index * 8, seconds=2, channels=1)
        with self.page.expect_file_chooser() as choose:
            self.page.get_by_role("button", name="+ Add music").click()
        choose.value.set_files(tracks)
        expect(self.page.locator(".yr-tname")).to_have_text(["Low", "High"])
        self.page.locator(".yr-tname").first.click()
        for label, value in [("Starts at", "0.5"), ("Crossfade", "0.5")]:
            field = self.page.locator("#yrMusic .lc-row").filter(has_text=label).get_by_role("spinbutton")
            field.fill(value)
            field.press("Enter")
        expect(self.page.locator(".yr-tmeta")).to_have_text(["1.5 s", "2.0 s"])
        expect(self.page.locator("#yrMixNote")).to_contain_text("2.3 s past the end")
        music = self.saved_video()["music"]
        self.assertEqual([(t["file"], t["in"], t["out"]) for t in music], [("Low.wav", 0.5, 2), ("High.wav", 0, 2)])
        self.assertEqual(music[0]["xfade"], 0.5)
        first = self.page.locator("#yrLaneA .yr-clip").bounding_box()
        second = self.page.locator("#yrLaneB .yr-clip").bounding_box()
        overlap = first["x"] + first["width"] - second["x"]
        self.assertAlmostEqual(overlap, first["width"] / 3, delta=1, msg="Half a second should overlap on the two lanes")

    def test_export_selected_month_then_change_pick(self):
        self.key("y")
        months = self.page.locator("#yrMonths .yr-mrow")
        january = months.filter(has_text="January")
        months.filter(has_text="February").locator(".sw").click()
        expect(self.page.locator("#yrLaneVid .nm")).to_have_text(["Jan"])
        self.page.locator('#yrRes [data-res="720"]').click()
        self.assertEqual(self.saved_video()["skip"], [B.FEB])
        self.page.locator("#yrExport").click()
        expect(self.page.locator("#rmFoot")).to_contain_text("full-720p.mp4", timeout=60000)
        out = B.PROJ.renders_dir / "full-720p.mp4"
        self.assertEqual(M.video_format(out)["size"], (720, 1280), "Full video ignored the selected resolution")
        frames = M.frame_codes(out, size=(720, 1280))
        self.assertEqual([c for c, _ in frames], FX.pick_codes(B.FXS["v_a.mov"], 12, 9), "Export should contain only January")
        self.key("Escape")
        status = self.page.locator("#yrRState")
        expect(status).to_have_text("Exported ✓")
        expect(january).to_contain_text("Rendered ✓")

        january.get_by_role("button", name="Open").click()
        expect(self.page.locator("#yr")).to_be_hidden()
        self.key("ArrowRight")
        self.assertEqual(self.saved()[0]["inFrame"], 13)
        self.key("y")
        expect(january).to_contain_text("Changed since its render")
        expect(status).to_have_text("Changed since the last export")
        stale = self.page.locator("#yrStale")
        expect(stale, "Reopening Full should flag the old month even before a reload").to_be_visible()
        self.page.reload()
        expect(stale).to_be_visible()
        expect(stale).to_contain_text("this is the old one")


class LateReply(TwoMonths):
    def test_old_full_reply_keeps_new_exclusion(self):
        page = self.page
        url = f"{self.url}/api/p/{B.PID}/year"
        held = []
        page.route(url, lambda r: r.continue_() if held else held.append(r))
        with page.expect_request(url):
            self.key("y")
        expect(page.locator("#yr")).to_be_visible()
        old = held[0].fetch(max_redirects=0)
        self.key("Escape")
        expect(page.locator("#yr")).to_be_hidden()
        self.key("y")
        labels = page.locator("#yrLaneVid .nm")
        expect(labels).to_have_text(["Jan", "Feb"])
        page.locator("#yrMonths .yr-mrow").filter(has_text="February").locator(".sw").click()
        expect(labels).to_have_text(["Jan"])
        self.assertEqual(self.saved_video()["skip"], [B.FEB])
        with page.expect_request_finished(lambda r: r == held[0].request):
            held[0].fulfill(response=old)
        page.wait_for_timeout(NO_LATE_UPDATE_MS)
        expect(labels, "The prior visit to Full reintroduced the excluded month").to_have_text(["Jan"])

    def test_late_render_does_not_play_new_month(self):
        page = self.page
        path = f"/api/p/{B.PID}/render/{B.JAN}"
        held = []
        page.route(self.url + path, lambda r: held.append(r) if r.request.method == "GET" else r.continue_())
        with page.expect_request(lambda r: r.url == self.url + path and r.method == "GET"):
            page.locator("#renderBtn").click()
        expect(page.locator("#renderModal")).to_be_visible()
        http.wait_for(lambda: http.call("GET", path, base=self.url)[1]["state"] == "done", "January render")
        done = held[0].fetch(max_redirects=0)
        self.key("Escape")
        page.locator("#months").get_by_role("button", name="Feb", exact=True).click()
        expect(self.rows).to_contain_text("Feb 10")
        with page.expect_request_finished(lambda r: r == held[0].request):
            held[0].fulfill(response=done)
        page.wait_for_timeout(NO_LATE_UPDATE_MS)
        expect(page.locator("#playRenderBtn"), "Only January has a render").to_be_hidden()
        expect(page.locator("#renderVideo")).not_to_have_attribute("src", re.compile(".*" + B.FEB + ".*"))


class InterruptedFullDrag(UI):
    def seed(self):
        from osad import longclips, year

        B.save_month(B.JAN, [B.pick("h_b.mov", 15), B.pick("v_a.mov", 30)], custom=True)
        longclips.save(B.PROJ, {"clips": [{"id": "lc_drag", "source": "v_a.mov", "inFrame": 15, "frames": 90}]})
        year.save(B.PROJ, {"longClips": [{"id": "lc_drag", "after": "start"}]})

    def close_mid_drag(self, selector, read):
        handle = self.page.locator(selector)
        handle.hover()
        box = handle.bounding_box()
        y = box["y"] + box["height"] / 2
        self.page.mouse.down()
        self.page.mouse.move(box["x"] + box["width"] / 2 + 75, y, steps=4)
        expect(self.page.locator("#yrSave")).to_have_attribute("data-state", "saved")
        before = read()
        self.key("Escape")  # Clear selection, then close Full.
        self.key("Escape")
        expect(self.page.locator("#yr")).to_be_hidden()
        self.page.mouse.move(self.page.viewport_size["width"] + 100, y, steps=3)
        self.page.mouse.up()
        return before

    def test_clip_trim_ends_with_full(self):
        from osad import longclips

        def read():
            return longclips.load(B.PROJ)["clips"][0]["frames"]

        self.key("y")
        before = self.close_mid_drag("#yrLaneVid .lc-grip.l", read)
        self.assertTrue(1 < before < 90, "First drag should shorten the 90-frame clip")
        self.key("l")
        expect(self.page.locator("#lc")).to_be_visible()
        expect(self.page.locator("#lcSave")).to_have_attribute("data-state", "saved")
        self.assertEqual(read(), before, "Dragging after closing Full shortened the long clip again")

    def test_track_trim_ends_with_full(self):
        from osad import year

        def read():
            return year.load(B.PROJ)["music"][0]["in"]

        self.key("y")
        song = B.C.DATA / "Tone.wav"
        FX._write_wav(song, offset=2, seconds=4, channels=1)
        with self.page.expect_file_chooser() as choice:
            self.page.get_by_role("button", name="+ Add music").click()
        choice.value.set_files([song])
        before = self.close_mid_drag("#yrLaneA .yr-clip .lc-grip.l", read)
        self.assertTrue(0 < before < 2, "First drag should trim less than half the track")
        self.key("y")
        expect(self.page.locator(".yr-tname")).to_have_text("Tone")
        expect(self.page.locator("#yrSave")).to_have_attribute("data-state", "saved")
        self.assertEqual(read(), before, "Dragging after closing Full trimmed the music again")


class PreviewJoin(UI):
    def seed(self):
        from osad import longclips, year

        B.save_month(B.JAN, [B.pick("v_a.mov", 36, 5), B.pick("v_a.mov", 57, 6)])
        longclips.save(B.PROJ, {"clips": [{"id": "lc_join", "name": "Join", "source": "v_a.mov",
                                           "inFrame": 56, "frames": 12}]})
        year.save(B.PROJ, {"longClips": [{"id": "lc_join", "after": "start"}]})
        # Start with the month already rendered. No competing playback from the export dialog.
        job = B.render_month(B.JAN)
        self.assertEqual(job.status()["state"], "done", job.status())

    def test_frame_steps_across_join(self):
        page = self.page
        self.key("y")
        expect(page.locator("#yrLaneVid .nm")).to_have_text(["Join", "Jan"])
        decoded = M.frame_codes(B.PROJ.renders_dir / f"{B.JAN}.mp4")
        self.key("Home")
        expect(page.locator("#yrLive")).to_be_visible()
        for _ in range(12):
            self.key("Alt+ArrowRight")
        expect(page.locator("#yrLive"), "Frame 12 belongs to January, not the preceding clip").to_be_hidden()
        got = []
        for frame in range(11):
            if frame:
                self.key("Alt+ArrowRight")
            page.wait_for_function("""frame => {
                const v = document.querySelector('#yrA.on, #yrB.on');
                return v && !v.seeking && v.readyState >= 2 && Math.abs(v.currentTime * 30 - frame - .5) < .1;
            }""", arg=frame)
            # Recover the fixture's chroma code from the actual paused month frame.
            r, g, b = page.locator("#yrA.on, #yrB.on").evaluate("""v => {
                const c = document.createElement('canvas');
                c.width = c.height = 32;
                const ctx = c.getContext('2d');
                ctx.drawImage(v, 0, 0, 32, 32);
                const pixels = ctx.getImageData(0, 0, 32, 32).data, rgb = [0, 0, 0];
                for (let i = 0; i < pixels.length; i += 4)
                    for (let j = 0; j < 3; j++) rgb[j] += pixels[i + j] / 1024;
                return rgb;
            }""")
            y = .2126 * r + .7152 * g + .0722 * b
            code, _ = FX.uv_code(128 + (b - y) * 112 / (.9278 * 255), 128 + (r - y) * 112 / (.7874 * 255))
            got.append(code)
        self.assertEqual(got, [code for code, _ in decoded], "Paused month frames differ from the render")
