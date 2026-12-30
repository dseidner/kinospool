"""Make a short programme, edit both lanes, then check what reached disk."""
import base64
import re

from osad import longclips, year
from . import fixtures as FX, measure as M
from .ui import B, UI, expect


def number(panel, label, value):
    field = panel.locator(".lc-row").filter(has_text=re.compile("^" + re.escape(label))).get_by_role("spinbutton")
    field.fill(str(value))
    field.press("Enter")


class ManualFull(UI):
    def seed(self):
        B.save_month(B.JAN, [B.pick("v_a.mov", 6, 15), B.pick("h_b.mov", 45, 15)])
        B.save_month(B.FEB, [B.pick("feb_j.mov", 3, 15)])
        longclips.save(B.PROJ, {"clips": [{"id": "lc_part", "source": "v_a.mov", "name": "Scene", "frames": 120}]})

    def open_full(self, include=True):
        self.key("y")
        self.lane = self.page.locator("#yrLaneVid")
        self.names = self.lane.locator(".nm")
        expect(self.names).to_have_text(["Jan", "Feb"])
        self.card_box = self.page.locator("#yrClips .yr-ccard").first
        if include:
            self.card_box.get_by_role("button", name="Add", exact=True).click()
            expect(self.names).to_have_text(["Jan", "Feb", "Scene"])

    def saved_full(self):
        self.wait_saved("#yrSave")
        return year.load(B.PROJ)

    def drag(self, item, dx, dy=0):
        item.hover()
        box = item.bounding_box()
        mouse = self.page.mouse
        mouse.down()
        mouse.move(box["x"] + box["width"]/2 + dx, box["y"] + box["height"]/2 + dy, steps=5)
        mouse.up()

    def test_place_take_out_and_open_exact_pick(self):
        self.open_full(False)
        page = self.page
        self.card_box.locator(".nm").click()
        expect(page.locator("#yrClipInsp")).to_be_visible()
        self.card_box.locator(".nm").drag_to(self.lane, target_position={"x": 5, "y": 25})
        expect(self.names).to_have_text(["Scene", "Jan", "Feb"])
        self.assertEqual(self.saved_full()["sequence"][0], {"clip": "lc_part"})
        self.key("]")
        expect(self.names).to_have_text(["Jan", "Scene", "Feb"])
        self.key("[")
        expect(self.names).to_have_text(["Scene", "Jan", "Feb"])
        self.drag(self.lane.locator(".long"), 0, -180)
        expect(self.names).to_have_text(["Jan", "Feb"])
        self.assertEqual(self.saved_full()["longClips"], [])
        self.key("Meta+z")
        self.card_box.get_by_text("Take out").click()
        expect(self.names).to_have_text(["Jan", "Feb"])
        self.lane.locator(".month").last.drag_to(self.lane, target_position={"x": 6, "y": 22})
        expect(self.names).to_have_text(["Feb", "Jan"])
        self.key("]")
        expect(self.names).to_have_text(["Jan", "Feb"])
        self.key("Delete")
        expect(self.names).to_have_text(["Jan"])
        self.assertEqual(self.saved_full()["skip"], [B.FEB])
        page.locator("#yrMonths .yr-mrow").filter(has_text="February").locator(".sw").click()
        expect(self.names).to_have_text(["Jan", "Feb"])
        self.assertEqual(self.saved_full()["skip"], [])
        picks = self.lane.locator(".month").first.locator("img.pk")
        picks.last.click()
        self.key("Enter")
        expect(page.locator("#yr")).to_be_hidden()
        expect(page.locator("#inpoint")).to_contain_text("f45")
        self.key("y")
        picks.first.dblclick()
        expect(page.locator("#yr")).to_be_hidden()
        expect(page.locator("#inpoint")).to_contain_text("f6")

    def test_clip_controls_split_and_close_up(self):
        self.open_full()
        page = self.page
        panel = page.locator("#yrClipInsp")
        panel.get_by_label("Name", exact=True).fill("Opening")
        number(panel, "Length", 3)
        panel.get_by_text("Whole frame", exact=True).click()
        number(panel.locator(".lc-sec").filter(has_text="Picture"), "Fade in", 0.3)
        panel.locator("h4").filter(has_text="Title").locator(".sw").click()
        panel.get_by_placeholder("Title text").fill("About town")
        number(panel, "Appears", .2)
        number(panel, "Fade out", .5)
        panel.locator(".lc-row").filter(has_text="Volume").get_by_role("slider").click(position={"x": 2, "y": 7})
        panel.get_by_label("Label", exact=True).fill("Arrival")
        self.key("Escape")
        self.saved_full()
        c, = longclips.load(B.PROJ)["clips"]
        self.assertEqual((c["name"], c["frames"], c.get("fit"), c["gain"], c["label"]),
                         ("Opening", 90, "fit", -24, "Arrival"))
        self.assertEqual((c["fadeIn"], c["audioFadeOut"], c["title"]["start"], c["title"]["text"]),
                         (9, 15, 6, "About town"))
        self.key("[")
        expect(self.names).to_have_text(["Jan", "Opening", "Feb"])
        self.key("Meta+z")
        expect(self.names).to_have_text(["Jan", "Feb", "Opening"])
        self.key("Meta+z")
        expect(panel.get_by_label("Label", exact=True)).to_have_value("")
        self.key("Meta+Shift+z")
        expect(panel.get_by_label("Label", exact=True)).to_have_value("Arrival")

        clip = self.lane.locator(".long").first
        self.drag(clip.locator(".lc-grip.r"), -clip.bounding_box()["width"]/3)
        expect(panel.locator(".lc-row").filter(has_text="Length").get_by_role("spinbutton")).to_have_value("2")
        clip.click()
        for command in ("Meta+b", "Split here"):
            if command == "Split here":
                panel.get_by_text(command, exact=True).click()
            else:
                self.key(command)
            expect(self.names).to_have_text(["Jan", "Feb", "Opening", "Opening (2)"])
            self.assertEqual(len(self.saved_full()["longClips"]), 2)
            self.key("Meta+z")
            expect(self.names).to_have_text(["Jan", "Feb", "Opening"])
            clip.click()
        self.key("Enter")
        expect(page.locator("#lcName")).to_have_value("Opening")
        page.locator("#lcBack").click()
        expect(panel.get_by_label("Label", exact=True)).to_have_value("Arrival")
        clip.dblclick()
        expect(page.locator("#lc")).to_be_visible()
        self.key("Escape")
        expect(page.locator("#lc")).to_be_hidden()
        self.key("Delete")
        self.assertEqual(self.saved_full()["longClips"], [])

    def test_play_seek_and_trim_from_playhead(self):
        self.open_full()
        page = self.page
        time = page.locator("#yrTime b")
        for key, at in [("Home", "0:00.0"), ("ArrowDown", "0:01.0"), ("ArrowUp", "0:00.0"),
                        ("Shift+ArrowRight", "0:05.5"), ("Shift+ArrowLeft", "0:00.0"),
                        ("End", "0:05.5"), ("ArrowLeft", "0:04.5")]:
            self.key(key)
            expect(time).to_have_text(at)
        self.key("Alt+ArrowLeft")
        page.get_by_role("button", name="End here", exact=True).click()
        self.saved_full()
        self.assertEqual(longclips.load(B.PROJ)["clips"][0]["frames"], 90)
        self.key("ArrowLeft")
        page.get_by_role("button", name="Start here", exact=True).click()
        self.saved_full()
        self.assertEqual(longclips.load(B.PROJ)["clips"][0]["inFrame"], 59)
        self.key("m")
        page.wait_for_function("() => YR.audio.master.gain.value === 0")
        page.locator("#yrMute").click()
        page.wait_for_function("() => YR.audio.master.gain.value === 1")
        self.key("Space")
        expect(page.locator("#yrC")).to_have_js_property("paused", False)
        page.locator("#yrStage").click()
        expect(page.locator("#yrC")).to_have_js_property("paused", True)
        page.locator('#yrLayout [data-layout="landscape"]').click()
        page.reload()
        expect(page.locator("#yr")).to_have_class(re.compile(r"\bland\b"))
        page.locator('#yrLayout [data-layout="vertical"]').click()
        expect(page.locator("#yr")).to_have_class(re.compile(r"\bvert\b"))

    def test_trim_move_mix_and_remove_music(self):
        music = B.PROJ.music_dir
        music.mkdir(exist_ok=True)
        FX._write_wav(music / "First.wav", offset=1, seconds=4, channels=1)
        second = B.C.DATA / "Second.wav"
        FX._write_wav(second, offset=3, seconds=4, channels=1)
        self.open_full()
        page = self.page
        page.locator(".yr-spare button").click()
        self.drop("Second.wav", second.read_bytes(), "audio/wav")
        names = page.locator(".yr-tname")
        expect(names).to_have_text(["First", "Second"])
        names.first.click()
        music_box = page.locator("#yrMusic")
        number(music_box, "Ends at", 3.5)
        number(music_box, "Crossfade", .5)
        music_box.get_by_role("slider").click(position={"x": 2, "y": 7})
        first = page.locator("#yrLaneA .yr-clip")
        later = page.locator("#yrLaneB .yr-clip")
        track = self.saved_full()["music"][0]
        self.assertEqual((track["out"], track["gain"]), (3.5, -24))
        self.drag(first, 40)
        self.assertGreater(self.saved_full()["musicStart"], .1)
        self.drag(later, -40)
        self.assertGreater(self.saved_full()["music"][0]["xfade"], .6)
        self.drag(later.locator(".lc-grip.r"), -40)
        self.assertLess(self.saved_full()["music"][1]["out"], 3.95)
        self.drag(page.locator(".yr-trim .lc-trim.r"), -40)
        self.assertLess(self.saved_full()["music"][1]["out"], 3.6)
        names.first.click()
        mix = page.locator("#yrMix")
        for field, value in [("Music starts", 1), ("Fade in", .4), ("Fade out", .8)]:
            number(mix, field, value)
        mix.get_by_role("slider").first.click(position={"x": 1, "y": 7})
        mix.get_by_role("slider").last.click(position={"x": 1, "y": 7})
        self.key("Home")
        self.key("ArrowRight")
        self.key("ArrowRight")
        self.key("i")
        self.key("ArrowRight")
        self.key("o")
        doc = self.saved_full()
        self.assertEqual([doc[k] for k in ("musicStart", "musicFadeIn", "musicFadeOut", "musicGain", "clipGain")],
                         [1, .4, .8, -40, -40])
        self.assertEqual((doc["music"][0]["in"], doc["music"][0]["out"]), (1, 2))
        self.key("Delete")
        expect(names).to_have_text(["Second"])
        self.assertEqual([t["file"] for t in self.saved_full()["music"]], ["Second.wav"])
        self.key("Meta+z")
        expect(names).to_have_text(["First", "Second"])

    def drop(self, name, data, mime, lane=False):
        # Chrome gives the page the name and bytes. A video lookup is stubbed before the native boundary.
        target = self.lane if lane else self.page.locator("#yrStage")
        transfer = self.page.evaluate_handle("""([name, bytes, type]) => {
            const dt = new DataTransfer();
            const data = Uint8Array.from(atob(bytes), c => c.charCodeAt(0));
            dt.items.add(new File([data], name, {type}));
            return dt;
        }""", [name, base64.b64encode(data).decode(), mime])
        box = target.bounding_box()
        target.dispatch_event("drop", {"dataTransfer": transfer, "clientX": box["x"] + 5, "clientY": box["y"] + 5})

    def test_library_and_dropped_video(self):
        self.open_full(False)
        page = self.page
        page.get_by_role("button", name="+ Add clip", exact=True).click()
        page.locator('#lcMin [data-min="0"]').click()
        page.locator("#lcCands .lc-cand[title='h_b.mov']").click()
        cards = page.locator("#yrClips .yr-ccard")
        expect(cards).to_have_count(2)
        self.assertEqual(longclips.load(B.PROJ)["clips"][-1]["source"], "h_b.mov")
        def found(name):
            return {"name": name, "file": name, "date": "2031-01-05", "duration": 2, "outside": True}
        seen = []
        def lookup(route):
            seen.append(route.request.post_data_json["files"][0])
            route.fulfill(json={"found": [found("rot270_c.mov")], "notFound": []} if len(seen) == 1
                          else {"found": [], "notFound": ["Missing.mov"]})
        page.route(self.url + "/api/videos/find", lookup)
        page.route(self.url + "/api/videos/choose", lambda r: r.fulfill(json={
            "status": "ok", "found": [found("rot90_d.mov")], "failed": []}))
        self.drop("Film.mov", b"fake", "video/quicktime", True)
        expect(self.names).to_have_text(["rot270_c", "Jan", "Feb"])
        self.assertEqual(seen, [{"name": "Film.mov", "size": 4}])
        self.drop("Missing.mov", b"x", "video/quicktime")
        page.locator("#toast button").filter(has_text="Choose").click()
        expect(cards).to_have_count(4)
        page.get_by_role("button", name="Add a file…", exact=True).click()
        expect(cards).to_have_count(5)
        self.assertEqual([c["source"] for c in longclips.load(B.PROJ)["clips"][-3:]],
                         ["rot270_c.mov", "rot90_d.mov", "rot90_d.mov"])

    def test_render_months_and_export_sizes(self):
        self.open_full(False)
        page = self.page
        months = page.locator("#yrMonths")
        january = months.locator(".yr-mrow").filter(has_text="January")
        february = months.locator(".yr-mrow").filter(has_text="February")
        january.get_by_role("button", name="Render", exact=True).click()
        expect(january).to_contain_text("Rendered ✓", timeout=60000)
        months.get_by_role("button", name="Render 1 month", exact=True).click()
        expect(february).to_contain_text("Rendered ✓", timeout=60000)
        for size, suffix in [(1080, "1080p"), (2160, "4k")]:
            page.locator(f'#yrRes [data-res="{size}"]').click()
            page.locator("#yrExport").click()
            expect(page.locator("#rmFoot")).to_contain_text(f"full-{suffix}.mp4", timeout=60000)
            path = B.PROJ.renders_dir / f"full-{suffix}.mp4"
            self.assertEqual(M.video_format(path)["size"], (size, size*16//9))
            self.assertEqual(len(M.video_pts(path)), 45)
            self.key("Escape")
        page.locator("#yrPlayExport").click()
        expect(page.locator("#renderVideo")).to_have_attribute("src", re.compile(r"/renders/year/4k\.mp4"))
        url = f"{self.url}/api/p/{B.PID}/year/reveal/4k"
        page.route(url, lambda r: r.fulfill(json={"status": "ok"}))
        with page.expect_request(lambda r: r.url == url and r.method == "POST"):
            page.get_by_role("button", name="Show in Finder").click()


class ManualSplitConflict(UI):
    def seed(self):
        B.save_month(B.JAN, [B.pick("v_a.mov", 6, 15)])
        longclips.save(B.PROJ, {"clips": [{"id": "lc_part", "source": "v_a.mov", "name": "Scene", "frames": 90}]})
        year.save(B.PROJ, {"longClips": [{"id": "lc_part", "after": "start"}]})
        B.E.duplicate_project(B.PID, "copy", "Copy")

    def expected_console_error(self, msg):
        return (msg.location.get("url") in {self.url + f"/api/p/{B.PID}/{doc}" for doc in ["longclips", "year"]}
                and msg.text.startswith("Failed to load resource:") and "409" in msg.text)

    def test_reopen_two_conflicts_after_split(self):
        page = self.page
        self.key("y")
        lane = page.locator("#yrLaneVid")
        expect(lane.locator(".nm")).to_have_text(["Scene", "Jan"])
        lane.locator(".long").click()
        longclips.save(B.PROJ, {"clips": [{"id": "lc_part", "source": "v_a.mov", "name": "Saved", "frames": 90}]})
        year.save(B.PROJ, {"longClips": [{"id": "lc_part", "after": "end"}]})
        self.key("s")
        warnings = page.locator("#editorConflicts [role=alert]:visible")
        expect(warnings).to_have_count(2)
        for button in ("#yrExport", "#yrMonths .yr-mrow button[title='Render this month now']"):
            self.assertTrue(page.locator(button).first.evaluate("b => !!b.closest('[inert]')"))
        self.key("Escape")
        expect(page.locator("#yr")).to_be_hidden()
        page.locator("#projBtn").click()
        page.locator("#projMenu").get_by_text("Copy", exact=True).click()
        expect(page.locator("#toast")).to_contain_text("load the latest version")
        self.key("y")
        expect(warnings).to_have_count(2)
        page.locator("#longConflict button").click()
        expect(warnings).to_have_count(1)
        page.locator("#yearConflict button").click()
        expect(warnings).to_have_count(0)
        self.key("Meta+z")
        expect(lane.locator(".nm")).to_have_text(["Jan", "Saved"])
        self.assertEqual(len(longclips.load(B.PROJ)["clips"]), 1)
        self.assertEqual(year.load(B.PROJ)["longClips"], [{"id": "lc_part", "after": "end"}])
