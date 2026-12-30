"""Long and Full share a clip list, but the timeline has its own writer and revision."""
import re

from .ui import B, UI, expect
from osad import longclips, year


class EditorRevisions(UI):
    losing_reply = False

    def seed(self):
        B.save_month(B.JAN, [B.pick("v_a.mov", 12, 9)])
        longclips.save(B.PROJ, {"clips": [{"id": "lc_demo", "name": "Demo", "source": "v_a.mov",
                                          "inFrame": 0, "frames": 60}]})
        year.save(B.PROJ, {"longClips": [{"id": "lc_demo", "after": "start"}], "resolution": 720,
                           "musicGain": -8})

    def endpoint(self, doc):
        return f"{self.url}/api/p/{B.PID}/{doc}"

    def expected_console_error(self, msg):
        if msg.location.get("url") not in (self.endpoint("longclips"), self.endpoint("year")):
            return False
        return msg.text.startswith("Failed to load resource:") and (
            "409" in msg.text or self.losing_reply and ("ERR_FAILED" in msg.text or "Load failed" in msg.text))

    def other_tab(self):
        other = self.context.new_page()
        other.set_default_timeout(5000)
        other.goto(self.url)
        expect(other.locator("#pickList li[data-id]")).to_have_count(1)
        expect(other.locator("#longCount")).to_have_text("1")
        return other

    def open_long(self, page):
        page.keyboard.press("l")
        expect(page.locator("#lcName")).to_have_value("Demo")
        expect(page.locator("#lcMsg")).to_be_hidden()

    def open_full(self, page):
        page.keyboard.press("y")
        expect(page.locator("#yrLaneVid .nm")).to_have_text(["Demo", "Jan"])

    def exclude_january(self, page, name="Demo"):
        page.locator("#yrMonths .yr-mrow").filter(has_text="January").locator(".sw").click()
        expect(page.locator("#yrLaneVid .nm")).to_have_text([name])
        self.wait_saved("#yrSave", page)
        self.assertEqual(year.load(B.PROJ)["skip"], [B.JAN])

    def trim_in_full(self):
        self.page.locator("#yrLaneVid .yr-item").first.click()
        self.key("Home")
        self.key("ArrowRight")
        self.key("i")

    def check_warning(self, selector):
        warning = self.page.locator(selector)
        expect(warning).to_be_visible()
        expect(warning).to_contain_text(re.compile(r"unsaved.*(drop|discard|lost)|(drop|discard|lose).*unsaved", re.I))
        return warning

    def recover(self, warning):
        warning.get_by_role("button", name="Load latest version").click()
        expect(warning).to_be_hidden()

    def watch_writes(self):
        writes = []
        self.page.on("request", lambda r: writes.append(r.url) if r.method in ("POST", "PUT") else None)
        return writes

    def test_long_trim_does_not_remove_another_tabs_addition(self):
        page = self.page
        self.open_long(page)
        other = self.other_tab()
        other.locator('#days .clip[data-name="h_b.mov"]').get_by_role("button", name="Long clip", exact=True).click()
        expect(other.locator("#lcItems .lc-item")).to_have_count(2)
        self.wait_saved("#lcSave", other)
        latest = B.PROJ.long_clips_file.read_bytes()
        page.bring_to_front()
        writes = self.watch_writes()
        self.key("Home")
        self.key("Shift+ArrowRight")
        with page.expect_response(lambda r: r.request.method == "PUT" and r.url == self.endpoint("longclips")) as failed:
            self.key("i")
            page.locator("#lcRender").click()
        self.assertEqual(failed.value.status, 409)
        warning = self.check_warning("#longConflict")
        expect(page.locator("#lcTlInfo")).to_contain_text("1.0 s kept")
        self.key("Meta+z")
        self.key("t")
        NO_RETRY_MS = 2200  # Longer than either editor's debounce and the save retry interval.
        page.wait_for_timeout(NO_RETRY_MS)
        expect(warning).to_be_visible()
        expect(page.locator("#renderModal")).to_be_hidden()
        self.assertEqual(writes, [self.endpoint("longclips")])
        self.assertEqual(B.PROJ.long_clips_file.read_bytes(), latest)

        # Leaving the conflicted editor must neither discard the warning nor lock month editing.
        page.locator("#lcBack").click()
        self.rows.first.click()
        self.key("ArrowRight")
        self.assertEqual(self.saved()[0]["inFrame"], 13)
        self.key("l")
        expect(warning).to_be_visible()
        self.recover(warning)
        expect(page.locator("#lcItems .lc-item")).to_have_count(2)
        expect(page.locator("#lcTlInfo")).to_contain_text("2.0 s kept")
        self.key("Meta+z")
        page.locator("#lcName").fill("Revised")
        self.wait_saved("#lcSave", page)
        clips = longclips.load(B.PROJ)["clips"]
        self.assertEqual([c["source"] for c in clips], ["v_a.mov", "h_b.mov"])
        self.assertEqual((clips[0]["name"], clips[0]["frames"]), ("Revised", 60))

    def test_full_mix_does_not_restore_an_excluded_month(self):
        page = self.page
        self.open_full(page)
        other = self.other_tab()
        self.open_full(other)
        self.exclude_january(other)
        latest = B.PROJ.year_file.read_bytes()
        page.bring_to_front()

        # Saving Long succeeds. Its refresh of Full's render metadata must not adopt the other tab's revision.
        self.trim_in_full()
        self.wait_saved("#yrSave", page)
        self.assertEqual(longclips.load(B.PROJ)["clips"][0]["inFrame"], 30)
        writes = self.watch_writes()
        gain = page.locator('#yrMix input[type="range"]').first
        gain.click(position={"x": 1, "y": 7})
        expect(gain).to_have_value("-40")
        page.locator("#yrExport").click()
        warning = self.check_warning("#yearConflict")
        expect(page.locator("#longConflict")).to_be_hidden()
        expect(page.locator("#renderModal")).to_be_hidden()
        self.assertEqual(writes, [self.endpoint("year")])
        self.assertEqual(B.PROJ.year_file.read_bytes(), latest)
        self.recover(warning)
        expect(page.locator("#yrLaneVid .nm")).to_have_text(["Demo"])
        expect(gain).to_have_value("-8")
        self.key("Meta+z")
        page.locator('#yrRes [data-res="1080"]').click()
        self.wait_saved("#yrSave", page)
        doc = year.load(B.PROJ)
        self.assertEqual((doc["resolution"], doc["skip"], doc["musicGain"]), (1080, [B.JAN], -8))
        self.assertEqual(longclips.load(B.PROJ)["clips"][0]["inFrame"], 30)

    def test_full_clip_trim_conflicts_independently_of_timeline(self):
        page = self.page
        self.open_full(page)
        other = self.other_tab()
        self.open_long(other)
        other.locator("#lcName").fill("Other tab")
        self.wait_saved("#lcSave", other)
        latest = B.PROJ.long_clips_file.read_bytes()
        page.bring_to_front()
        self.exclude_january(page)
        self.trim_in_full()
        warning = self.check_warning("#longConflict")
        expect(page.locator("#yearConflict")).to_be_hidden()
        self.assertEqual(B.PROJ.long_clips_file.read_bytes(), latest)
        self.recover(warning)
        expect(page.locator("#yrLaneVid .nm")).to_have_text(["Other tab"])
        self.trim_in_full()
        self.wait_saved("#yrSave", page)
        clip, = longclips.load(B.PROJ)["clips"]
        self.assertEqual((clip["name"], clip["inFrame"]), ("Other tab", 30))
        self.assertEqual(year.load(B.PROJ)["skip"], [B.JAN])

    def test_stale_close_checks_both_beacons(self):
        page = self.page
        self.open_full(page)
        other = self.other_tab()
        self.open_long(other)
        other.locator("#lcName").fill("New name")
        self.wait_saved("#lcSave", other)
        other.locator("#lcBack").click()
        other.keyboard.press("y")
        expect(other.locator("#yrLaneVid .nm")).to_have_text(["New name", "Jan"])
        self.exclude_january(other, "New name")
        files = [B.PROJ.long_clips_file, B.PROJ.year_file]
        latest = [p.read_bytes() for p in files]
        page.bring_to_front()
        self.close_with_pending_edits(409)
        self.assertEqual([p.read_bytes() for p in files], latest)

    def close_with_pending_edits(self, expected_status):
        page = self.page
        # Fire Chrome's real beforeunload while both changes are still debouncing.
        # Cancel closing so we can observe the two POST replies.
        self.trim_in_full()
        page.locator('#yrRes [data-res="1080"]').click()
        with page.expect_response(lambda r: r.request.method == "POST" and r.url == self.endpoint("longclips")) as clips, \
             page.expect_response(lambda r: r.request.method == "POST" and r.url == self.endpoint("year")) as full:
            self.cancel_close()
        self.assertEqual([clips.value.status, full.value.status], [expected_status, expected_status])

    def test_beacon_arrives_between_check_and_retry(self):
        self.open_full(self.page)

        def deliver_late(route):
            result = route.fetch()
            self.assertFalse(result.json()["matched"])
            # The browser can deliver the closing beacon after the check, but
            # before a retry. Commit exactly what the check asked about.
            response = self.context.request.post(self.endpoint("year"), data=route.request.post_data_json)
            self.assertEqual(response.status, 200)
            route.fulfill(response=result)

        self.page.route(self.endpoint("year") + "/check", deliver_late, times=1)
        self.page.evaluate("""async () => {
            YR.doc.resolution = 1080;
            YR.uncertainWrite = editorBody(YR);
            YR.dirty = true;
            YR.doc.resolution = 2160;
            await yrFlush();
        }""")
        expect(self.page.locator("#yearConflict")).to_be_hidden()
        self.assertEqual(year.load(B.PROJ)["resolution"], 2160)

    def test_cancelled_close_confirms_own_beacons(self):
        page = self.page
        self.open_full(page)
        self.close_with_pending_edits(200)
        self.wait_saved("#yrSave", page)
        self.assertEqual(longclips.load(B.PROJ)["clips"][0]["inFrame"], 30)
        self.assertEqual(year.load(B.PROJ)["resolution"], 1080)
        self.key("Home")
        self.key("Alt+ArrowRight")
        self.key("i")
        page.locator('#yrRes [data-res="2160"]').click()
        self.wait_saved("#yrSave", page)
        self.assertEqual(longclips.load(B.PROJ)["clips"][0]["inFrame"], 31)
        self.assertEqual(year.load(B.PROJ)["resolution"], 2160)
        expect(page.locator("#longConflict")).to_be_hidden()
        expect(page.locator("#yearConflict")).to_be_hidden()

    def test_clean_reopen_forgets_undo_from_an_older_revision(self):
        page = self.page
        self.open_full(page)
        self.trim_in_full()
        page.locator('#yrRes [data-res="1080"]').click()
        self.wait_saved("#yrSave", page)
        page.locator("#yrBack").click()
        expect(page.locator("#yr")).to_be_hidden()

        other = self.other_tab()
        self.open_long(other)
        other.locator("#lcName").fill("New name")
        self.wait_saved("#lcSave", other)
        other.locator("#lcBack").click()
        other.keyboard.press("y")
        expect(other.locator("#yrLaneVid .nm")).to_have_text(["New name", "Jan"])
        self.exclude_january(other, "New name")
        page.bring_to_front()

        self.key("l")
        expect(page.locator("#lcName")).to_have_value("New name")
        self.key("Meta+z")
        expect(page.locator("#lcName")).to_have_value("New name")
        page.locator("#lcBack").click()
        self.key("y")
        expect(page.locator("#yrLaneVid .nm")).to_have_text(["New name"])
        self.key("Meta+z")
        page.locator('#yrRes [data-res="2160"]').click()
        self.wait_saved("#yrSave", page)
        self.assertEqual(year.load(B.PROJ)["skip"], [B.JAN])
        clip, = longclips.load(B.PROJ)["clips"]
        self.assertEqual((clip["name"], clip["frames"]), ("New name", 30))

    def hold_write(self, doc):
        url = self.endpoint(doc)
        held = []
        self.losing_reply = True

        def hold(route):
            if route.request.method != "PUT" or held:
                return route.continue_()
            held.append(route)
            self.page.evaluate("window.writeHeld = true")

        self.page.evaluate("window.writeHeld = false")
        self.page.route(url, hold)
        return held

    def sent(self, held):
        self.page.wait_for_function("window.writeHeld")
        route, = held
        response = route.fetch(max_redirects=0)
        self.assertEqual(response.status, 200)
        return route

    def test_lost_replies_and_queued_changes(self):
        page = self.page
        self.open_long(page)
        held = self.hold_write("longclips")
        page.locator("#lcName").fill("Recovered")
        route = self.sent(held)
        inode = B.PROJ.long_clips_file.stat().st_ino
        route.abort()
        self.wait_saved("#lcSave", page)
        self.assertEqual(B.PROJ.long_clips_file.stat().st_ino, inode, "A confirmed write was sent again")
        page.locator("#lcBack").click()
        self.key("y")
        expect(page.locator("#yrLaneVid .nm")).to_have_text(["Recovered", "Jan"])
        held = self.hold_write("year")
        page.locator('#yrRes [data-res="1080"]').click()
        route = self.sent(held)
        self.assertEqual(year.load(B.PROJ)["resolution"], 1080)
        page.locator('#yrRes [data-res="2160"]').click()
        route.abort()
        self.wait_saved("#yrSave", page)
        self.assertEqual(year.load(B.PROJ)["resolution"], 2160)
        expect(page.locator("#yearConflict")).to_be_hidden()

    def test_lost_long_reply_then_another_writer(self):
        page = self.page
        self.open_long(page)
        held = self.hold_write("longclips")
        page.locator("#lcName").fill("First")
        route = self.sent(held)
        other = self.other_tab()
        other.keyboard.press("l")
        expect(other.locator("#lcName")).to_have_value("First")
        other.locator("#lcName").fill("Latest")
        self.wait_saved("#lcSave", other)
        page.bring_to_front()
        page.locator("#lcName").fill("Queued")
        route.abort()
        self.check_warning("#longConflict")
        self.assertEqual(longclips.load(B.PROJ)["clips"][0]["name"], "Latest")

    def test_split_undo_redo_export_and_reopen(self):
        page = self.page
        self.open_full(page)
        page.locator("#yrLaneVid .yr-item").first.click()
        self.key("Home")
        for _ in range(8):
            self.key("Alt+ArrowRight")
        self.key("o")
        self.key("Home")
        for _ in range(4):
            self.key("Alt+ArrowRight")
        labels = page.locator("#yrLaneVid .nm")
        for key, frames in [("s", [4, 5]), ("Meta+z", [9]), ("Meta+Shift+z", [4, 5])]:
            self.key(key)
            expect(labels).to_have_text(["Demo", "Demo (2)", "Jan"] if len(frames) == 2 else ["Demo", "Jan"])
            self.wait_saved("#yrSave", page)
            clips = longclips.load(B.PROJ)["clips"]
            self.assertEqual([c["frames"] for c in clips], frames)
            self.assertEqual([c["id"] for c in clips], [c["id"] for c in year.load(B.PROJ)["longClips"]])

        page.locator("#yrExport").click()
        expect(page.locator("#rmFoot")).to_contain_text("full-720p.mp4", timeout=60000)
        self.key("Escape")
        page.locator('#yrRes [data-res="1080"]').click()
        self.wait_saved("#yrSave", page)
        page.locator("#yrBack").click()
        expect(page.locator("#yr")).to_be_hidden()
        self.card("h_b.mov").get_by_role("button", name="Long clip", exact=True).click()
        expect(page.locator("#lcItems .lc-item")).to_have_count(3)
        name = page.locator("#lcName")
        for text in ["A", "Add", "Addition"]:
            name.fill(text)
        page.locator("#lcBack").click()
        self.key("y")
        expect(page.locator("#yrClips .yr-ccard .nm")).to_have_text(["Demo", "Demo (2)", "Addition"])
        page.locator("#yrClips .yr-ccard").last.get_by_role("button", name="Add", exact=True).click()
        expect(labels).to_have_text(["Demo", "Demo (2)", "Jan", "Addition"])
        self.wait_saved("#yrSave", page)
        self.assertEqual(len(year.load(B.PROJ)["longClips"]), 3)
        self.assertEqual(longclips.load(B.PROJ)["clips"][-1]["name"], "Addition")


class LargeSave(UI):
    def seed(self):
        B.save_month(B.JAN, [B.pick("v_a.mov", 12, 9)])
        longclips.save(B.PROJ, {"clips": [{"id": "lc_demo", "name": "Demo", "source": "v_a.mov",
                                          "inFrame": 0, "frames": 60}]})

    def test_large_month(self):
        self.page.evaluate("""async () => {
            const p = S.edits.picks[0];
            S.edits.picks = Array.from({length: 700}, (_, i) => ({...p, id:'pick_'+i}));
            S.dirty = true;
            await save();
        }""")
        self.assertEqual(len(B.E.load(B.PROJ, B.JAN)["picks"]), 700)

    def test_large_long_list(self):
        self.key("l")
        expect(self.page.locator("#lcName")).to_have_value("Demo")
        self.page.evaluate("""async () => {
            const c = LC.doc.clips[0];
            LC.doc.clips = Array.from({length: 500}, (_, i) => ({...c, id:'lc_'+i}));
            LC.dirty = true;
            await lcFlush();
        }""")
        self.assertEqual(len(longclips.load(B.PROJ)["clips"]), 500)
