"""Month editor workflows, from choosing a moment through playing the finished file."""
import json
import re

from .ui import B, UI, expect


class ManualPicking(UI):
    def test_repeat_and_move_while_skimming(self):
        page = self.page
        self.cue("v_a.mov", 1.4)
        bar = self.card("h_b.mov").locator(".mini")
        bar.scroll_into_view_if_needed()
        box = bar.bounding_box()
        for second in (1, 2):
            page.mouse.move(box["x"] + box["width"] * second / 4, box["y"] + box["height"] / 2)
            expect(page.locator("#pPos")).to_have_text(f"Skimming · {second:.1f}s")
            page.wait_for_function("""t => {
                const v = document.querySelector('#video');
                return v.currentSrc.endsWith('/h_b.mov') && !v.seeking && v.muted && v.paused
                    && Math.abs(v.currentTime - t) < 1/60;
            }""", arg=second)
        self.key("Enter")
        expect(self.rows).to_contain_text("@ 1.4s")
        again = self.card("v_a.mov").locator(".pickbtn")
        expect(again).to_have_text("+ Pick again")
        again.click()
        before = self.saved()
        self.assertEqual([(p["source"], p["inFrame"]) for p in before], [("v_a.mov", 0), ("v_a.mov", 42)])

        self.cue("v_a.mov", 2.2)
        for key in ("3", "]", "Alt+ArrowRight", "Alt+ArrowUp"):
            self.key(key)
        page.get_by_role("button", name="Move #2 here").click()
        expect(self.rows.last).to_contain_text("@ 2.2s · 45f · crop")
        first, moved = self.saved()
        self.assertEqual(first, before[0])
        self.assertEqual((moved["id"], moved["inFrame"], moved["frames"]), (before[1]["id"], 66, 45))
        self.assertEqual(moved["crop"], {"x": 0.52, "y": 0.48, "zoom": 1.05})

    def test_whole_clip_skim_and_pick_backward_step(self):
        page = self.page
        video = page.locator("#video")
        card = self.card("noaudio_f.mov")
        self.cue("noaudio_f.mov", 0.9)
        card.locator(".playfull").click()
        expect(video).to_have_js_property("paused", False)
        self.skim("noaudio_f.mov", 0.4)
        self.skim("noaudio_f.mov", 0.8)
        SKIM_DWELL_MS = 200  # Twice the delay for entering a filmstrip.
        page.wait_for_timeout(SKIM_DWELL_MS)
        expect(page.locator("#pPos")).to_have_text("Whole clip")
        expect(video).to_have_js_property("paused", False)
        page.locator("#stage").click()
        expect(video).to_have_js_property("paused", True)
        self.skim("noaudio_f.mov", 0.6)
        expect(page.locator("#pPos")).to_have_text("Skimming · 0.6s")
        page.locator("#panel").hover()
        expect(page.locator("#pPos")).to_have_text("Whole clip")
        page.locator("#rail").click(position={"x": 1, "y": 5})
        self.key("Shift+ArrowRight")
        self.key("ArrowLeft")
        self.assertEqual(video.evaluate("v => Math.floor(v.currentTime * 30)"), 7)
        self.key("p")
        expect(page.locator("#inpoint")).to_contain_text("· f7")
        self.assertEqual([(p["source"], p["inFrame"]) for p in self.saved()], [("noaudio_f.mov", 7)])


class ManualPreview(UI):
    def seed(self):
        B.save_month(B.JAN, [B.pick("v_a.mov", 30, 15), B.pick("h_b.mov", 24, 45, zoom=1.1)])

    def test_review_resize_and_keep_edits_on_reload(self):
        page = self.page
        self.rows.last.click()
        expect(page.locator("#pPos")).to_have_text("#2 of 2")
        self.key("ArrowUp")
        expect(page.locator("#pPos")).to_have_text("#1 of 2")
        expect(page.locator("#video")).to_have_attribute("src", "/api/proxy/v_a.mov")
        # Observe a wrap inside the selected half-second of an audio-bearing source.
        result = page.wait_for_function("""() => {
            const v = document.querySelector('#video');
            if (v.seeking || v.paused || v.muted || v.readyState < 2) return false;
            if (v.currentTime > 1.6) return 'overran';
            if (v.currentTime > 1.3) window.sawEnd = true;
            return window.sawEnd && v.currentTime >= 1 && v.currentTime < 1.2 && 'looped';
        }""").json_value()
        self.assertEqual(result, "looped")
        self.scroll_up(-1400)
        expect(self.card("v_a.mov")).not_to_be_in_viewport()
        self.key("f")
        expect(self.card("v_a.mov")).to_be_in_viewport(ratio=1)
        # The handles move with the top bar until the page has stopped scrolling.
        page.wait_for_function("""() => {
            const y = document.querySelector('#psplit').getBoundingClientRect().y + scrollY;
            window.still = window.lastY === y ? window.still + 1 : 0;
            window.lastY = y;
            return window.still > 15;
        }""")

        for handle, target, axis, dx, dy in [
            ("#psplit", ".stage-wrap", "height", 0, -60),
            ("#pwsplit", "#panel", "width", -70, 0),
        ]:
            splitter = page.locator(handle)
            splitter.hover()
            box = splitter.bounding_box()
            before = page.locator(target).bounding_box()[axis]
            page.mouse.down()
            page.mouse.move(box["x"] + box["width"] / 2 + dx, box["y"] + box["height"] / 2 + dy, steps=4)
            page.mouse.up()
            self.assertAlmostEqual(page.locator(target).bounding_box()[axis], before + dy - dx, delta=2)

        self.rows.last.click()
        self.key("o")
        expect(page.locator("#frameBtnLabel")).to_have_text("Output only")
        expect(page.locator("#stage.output")).to_be_visible()
        self.key("o")
        expect(page.locator("#stage.output")).to_have_count(0)
        held = []
        url = f"{self.url}/api/p/{B.PID}/edits/{B.JAN}"
        page.route(url, lambda r: held.append(r), times=1)
        with page.expect_request(url):
            for key in ("Shift+ArrowLeft", "1", "["):
                self.key(key)
        try:
            with page.expect_event("dialog") as warning:
                page.evaluate("() => { setTimeout(() => location.reload(), 0); }")
            self.assertEqual(warning.value.type, "beforeunload")
            warning.value.dismiss()
            expect(page.locator("#inpoint")).to_contain_text("· f16")
            expect(page.locator("#zoomVal")).to_have_text("1.05×")
            expect(page.locator("#lenFrames")).to_have_value("30")
        finally:
            held[0].continue_()
        self.assertEqual([(p["inFrame"], p["frames"], p["crop"]["zoom"]) for p in self.saved()],
                         [(30, 15, 1), (16, 30, 1.05)])


class ManualLibrary(UI):
    def test_correct_then_remove_selected_clips(self):
        page = self.page
        clip = self.card("v_a.mov")
        other = self.card("h_b.mov")
        dialog = page.locator("#ovPop")
        save = dialog.get_by_role("button", name="Save")
        person = dialog.get_by_role("combobox")
        when = page.locator("#pWhen")
        self.cue()
        when.click()
        expect(dialog).to_contain_text("phone's local time")
        dialog.locator('[type="date"]').fill(f"{B.JAN}-06")
        dialog.locator('[type="time"]').fill("17:42:06")
        person.select_option(label="Ana")
        save.click()
        expect(when).to_contain_text("Jan 6 · 17:42")
        clip.locator(".who").click()
        expect(dialog.locator('[type="time"]')).to_have_value("17:42:06")
        dialog.get_by_role("button", name="Reset to file's date").click()
        expect(when).to_have_text("Jan 5 · 10:00")
        expect(clip.locator(".who")).to_have_text("Ana")
        clip.locator(".who").click()
        person.select_option(label="Nobody")
        with page.expect_request(f"{self.url}/api/p/{B.PID}/overrides") as change:
            save.click()
        self.assertEqual(change.value.post_data_json["set"], {"who": None})
        expect(clip.locator(".who")).to_have_count(0)

        # Use Control last, since macOS may deliver it as a context-menu gesture.
        other.locator(".selbox").click()
        clip.locator(".time").click(modifiers=["Control"])
        count = page.locator("#sbCount")
        expect(count).to_have_text("2 selected")
        expect(dialog).to_be_hidden()
        self.cue("h_b.mov", 0.6)
        expect(count).to_have_text("2 selected")
        self.pick()
        expect(count).to_have_text("2 selected")
        original = self.saved()
        self.assertEqual([(p["source"], p["inFrame"]) for p in original], [("h_b.mov", 18)])
        page.locator("#sbRemove").click()
        self.assertEqual(self.saved(), [])
        self.assertCountEqual(B.E.load(B.PROJ, B.JAN)["hidden"], ["v_a.mov", "h_b.mov"])
        for card in (clip, other):
            expect(card).to_be_hidden()
        self.key("Meta+z")
        self.assertEqual(self.saved(), original)
        self.assertEqual(B.E.load(B.PROJ, B.JAN)["hidden"], [])
        for card in (clip, other):
            expect(card).to_be_visible()


class ManualSuggestions(UI):
    def seed(self):
        from osad import suggest

        # Two days. Cache only synthetic Vision samples, leaving scoring, opt-in and scan to the server.
        B.P.update(B.PID, {"start": f"{B.JAN}-05", "end": f"{B.JAN}-06", "video": {"smoothLive": True}})
        for name, t in [("v_a.mov", 1), ("h_b.mov", 1.4)]:
            source = B.SOURCE / name
            features = B.C.SUGGEST_DIR / f"{name}.{int(source.stat().st_mtime)}.v{suggest.FEATURES_VERSION}.json"
            sample = {"t": t, "faces": [], "aes": 0.82, "motion": 0,
                      "salient": [{"x": 0.8, "y": 0.5, "w": 0.2, "h": 0.2, "q": 1}]}
            features.write_text(json.dumps({"samples": [sample]}))
        self.source = B.SOURCE / "h_b.mov"
        self.away = self.source.rename(B.SOURCE / ".away.mov")

    def test_scan_suggestions_and_frame_live_pick(self):
        page = self.page
        card = self.card("h_b.mov")
        expect(card).to_have_count(0)
        page.locator("#suggestBtn").click()
        expect(self.card("v_a.mov").locator(".sgb")).to_contain_text("1s")

        # The fixtures lack a Live Photo flag. Supply just that flag for the framing menu.
        def live_clip(route):
            response = route.fetch(max_redirects=0)
            month = response.json()
            for day in month["days"]:
                for clip in day["clips"]:
                    if clip["name"] == "h_b.mov":
                        clip["live"] = True
            route.fulfill(response=response, json=month)

        url = f"{self.url}/api/p/{B.PID}/month/{B.JAN}"
        page.route(url, live_clip, times=1)
        self.away.rename(self.source)
        with page.expect_response(url) as scan:
            self.key("r")
        status = scan.value.json()["suggest"]
        self.assertEqual((status["optedIn"], status["done"], status["total"]), (True, 2, 2))
        expect(card.locator(".new")).to_be_visible()
        badge = card.locator(".sgb")
        expect(badge).to_contain_text("1.4s")
        toggle = page.locator("#sugToggle .sw")
        toggle.click()
        expect(badge).to_have_count(0)
        expect(card.locator(".sgchip")).to_have_count(0)
        toggle.click()
        expect(badge).to_be_visible()
        day = page.locator(f'.ds[data-date="{B.JAN}-06"]')
        day.hover()
        expect(day).to_have_attribute("title", re.compile("1 clip, no pick yet"))
        card.locator(".playfull").click()
        page.locator("#ring").click()
        expect(page.locator("#pWhen")).to_contain_text("Jan 5")
        expect(page.locator("#inpoint")).to_contain_text("· f30")
        self.key("Shift+n")  # Wrap to the other day, at its suggestion.
        expect(page.locator("#pWhen")).to_contain_text("Jan 6")
        expect(page.locator("#inpoint")).to_contain_text("· f42")
        self.key("z")
        expect(card.locator(".strip.dense:not(.loading) .tile")).to_have_count(60)
        self.key("Escape")
        badge.hover()
        expect(page.locator("#sugPop")).to_contain_text("No face found")
        expect(page.locator("#sugPop")).to_contain_text("0.82")
        badge.click()
        expect(page.locator("#pPos")).to_contain_text("Suggested · not picked")
        expect(page.locator("#inpoint")).to_contain_text("· f42")
        self.pick()
        expect(day).to_have_attribute("title", re.compile("1 pick · 1 clip"))
        page.locator("#frameBtn").click()
        smooth = page.locator("#smoothBtn")
        expect(smooth).to_have_attribute("aria-checked", "true")
        smooth.click()
        expect(self.rows).to_contain_text("not smoothed")
        pick, = self.saved()
        self.assertEqual((pick["source"], pick["inFrame"], pick["smooth"]), ("h_b.mov", 42, "off"))
        self.assertAlmostEqual(pick["crop"]["x"], 0.9389, delta=0.0001)


class ManualCull(UI):
    def seed(self):
        B.save_month(B.JAN, [B.pick("v_a.mov", 6, 60)] +
                     [B.pick("h_b.mov", frame, 10) for frame in range(0, 96, 12)])

    def test_review_gain_cut_and_edit_in_grid(self):
        page = self.page
        self.key("x")
        cards = page.locator("#cullGrid .ccard")
        current = page.locator("#cullGrid .cur .cord")
        expect(cards).to_have_count(9)
        page.locator(".cull-loop .sw").click()
        expect(cards.locator("video")).to_have_count(0)
        still = cards.first.locator(".cthumb img").first
        expect(still).to_have_attribute("src", "/api/frame/v_a.mov?f=6")
        expect(still).to_be_visible()
        # Follow the actual rows of the responsive grid, including an incomplete last row.
        second = cards.evaluate_all("els => els.findIndex(el => el.offsetTop > els[0].offsetTop)")
        self.assertGreater(second, 1, "Need multiple columns and a second row")
        self.key("ArrowDown")
        expect(current).to_have_text(str(second + 1))
        self.key("ArrowUp")
        expect(current).to_have_text("1")
        self.key("=")
        expect(cards.first.locator(".cgain")).to_have_text("+1.0 dB")
        player = page.locator("#mpStage video.on")
        self.key("Space")
        expect(player).to_have_attribute("src", "/api/proxy/v_a.mov")
        expect(player).to_have_js_property("paused", False)
        # Read the actual Web Audio gain for the playing element. Chrome has audio output disabled.
        page.wait_for_function("""() => {
            const v = document.querySelector('#mpStage video.on');
            const gain = AU.gains[v.id === 'mpA' ? 0 : 1];
            return !v.paused && v.currentTime > 0.25 && gain && Math.abs(gain.gain.value - 10 ** (1/20)) < .001;
        }""")
        self.key("m")
        expect(player).to_have_js_property("muted", True)
        self.key("m")
        expect(player).to_have_js_property("muted", False)
        self.key("Space")
        expect(player).to_have_js_property("paused", True)
        expect(current).to_have_text("1")
        before = self.saved()
        self.assertEqual([p.get("gain", 0) for p in before], [1] + [0] * 8)

        self.key("ArrowDown")
        self.key("x")
        expect(cards).to_have_count(8)
        self.assertEqual([p["id"] for p in self.saved()], [p["id"] for i, p in enumerate(before) if i != second])
        self.key("e")
        expect(page.locator("#cull")).to_be_hidden()
        expect(page.locator("#inpoint")).to_contain_text(f'· f{before[second + 1]["inFrame"]}')
        self.key("x")
        cards.first.dblclick()
        expect(page.locator("#cull")).to_be_hidden()
        expect(page.locator("#inpoint")).to_contain_text("· f6")
        expect(page.locator("#pPos")).to_have_text("#1 of 8")


class ManualRender(UI):
    def seed(self):
        B.save_month(B.JAN, [B.pick("v_a.mov", 6)])

    def test_footer_render_edit_and_replay(self):
        page = self.page
        url = f"{self.url}/api/p/{B.PID}/render/{B.JAN}"
        # Delay the first poll until the next edit lands. The server renders its original snapshot.
        held = []
        page.route(url, lambda r: held.append(r) if r.request.method == "GET" and not held else r.continue_())
        self.scroll_up(-650)
        with page.expect_request(lambda r: r.url == url and r.method == "GET"):
            page.locator("#pfRender").click()
        try:
            expect(page.locator("#rmProgress")).to_be_visible()
            self.key("Escape")
            self.key("3")
            self.assertEqual(self.saved()[0]["frames"], 45)
        finally:
            held[0].continue_()

        self.scroll_up(500)
        button = page.locator("#playRenderBtn")
        movie = page.locator("#renderVideo")
        foot = page.locator("#rmFoot")
        expect(button).to_have_attribute("aria-label", "Play previous render", timeout=60000)
        expect(page.locator("#renderModal")).to_be_hidden()
        expect(page.locator("#months .on .dot.done")).to_have_count(0)
        button.click()
        expect(foot).to_contain_text("Previous render")
        expect(movie).to_have_attribute("src", re.compile(rf"/p/{B.PID}/renders/{B.JAN}\.mp4\?"))
        expect(movie).to_be_visible()
        expect(movie).to_have_js_property("paused", False)
        page.wait_for_function("() => document.querySelector('#renderVideo').currentTime > 0.05")
        self.assertAlmostEqual(movie.evaluate("v => v.duration"), 1, delta=0.05)
        self.key("Escape")
        self.key("Meta+z")
        self.assertEqual(self.saved()[0]["frames"], 30)
        expect(button).to_have_attribute("aria-label", "Play render")
        expect(page.locator("#months .on .dot.done")).to_be_visible()
        button.click()
        expect(foot).not_to_contain_text("Previous render")
        expect(movie).to_be_visible()
        expect(movie).to_have_js_property("paused", False)
