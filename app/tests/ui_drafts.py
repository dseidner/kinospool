"""Draft real edit lists, standing in only for the responses of the suggestion worker."""
import json

from .ui import B, UI, expect


def suggestion(frame, score, utility=False):
    return {"rank": 1, "kind": "scored", "inFrame": frame, "frames": 30,
            "crop": {"x": 0.2, "y": 0.5, "zoom": 1.25}, "scores": {"overall": score, "utility": utility}}


class DraftMonth(UI):
    def seed(self):
        # Two alternatives on the sixth. The original on the seventh is offline,
        # and must still reserve its day even though we can see another clip.
        path = B.K.path()
        data = json.loads(path.read_text())
        data["clips"]["rot90_d.mov"]["overrides"] = {"date": "2031-01-06"}
        data["clips"]["rot180_e.mov"]["overrides"] = {"date": "2031-01-07"}
        path.write_text(json.dumps(data))
        (B.SOURCE / "rot270_c.mov").rename(B.SOURCE / ".away.mov")
        B.save_month(B.JAN, [B.pick("rot270_c.mov", 4), B.pick("v_a.mov", 20, note="keep", gain=2)],
                     custom=True, hidden=["fps24_h.mov"])

    def suggestions(self, results):
        status = dict(optedIn=True, running=False, done=8, total=8, active=[], failed={}, results=results)
        self.page.route(f"{self.url}/api/p/{B.PID}/suggest/{B.JAN}", lambda r: r.fulfill(json=status))

    def test_fill_and_review(self):
        before = self.saved()
        self.suggestions({"h_b.mov": [suggestion(43, 3)], "rot90_d.mov": [suggestion(7, 1)],
                          "rot180_e.mov": [suggestion(4, 5)], "noaudio_f.mov": [suggestion(9, 2)],
                          "v_a.mov": [suggestion(5, 9)], "fps24_h.mov": [suggestion(0, 20)],
                          "vfr_g.mov": [suggestion(0, 0.7, True)], "utc_i.mp4": [suggestion(3, -1)]})
        p = self.page
        p.locator("#draftMonth").click()
        drafts = p.locator(".ccard.draft")
        expect(drafts).to_have_count(2)
        expect(p.locator("#draftSummary")).to_contain_text("January 11, 13, 31")
        picks = self.saved()
        self.assertEqual(picks[:2], before)
        self.assertEqual([(q["source"], q["inFrame"], q["draft"]) for q in picks[2:]],
                         [("h_b.mov", 43, True), ("noaudio_f.mov", 9, True)])
        self.assertEqual(picks[2]["crop"], suggestion(43, 3)["crop"])
        expect(p.locator("#ringNum")).to_contain_text("3/")
        expect(p.locator('.ds.picked[data-date="2031-01-06"]')).to_have_count(1)
        self.key("Meta+z")
        self.assertEqual(self.saved(), before)
        expect(drafts).to_have_count(0)
        self.key("Meta+Shift+z")
        self.assertEqual(self.saved(), picks)
        drafts.first.click()
        p.locator("#draftSwap").click()
        swapped = self.saved()[2]
        self.assertEqual((swapped["source"], swapped["draft"]), ("rot90_d.mov", True))
        expect(p.locator("#mpStage video.on")).to_have_attribute("src", "/api/proxy/rot90_d.mov")
        self.key("Meta+z")
        expect(p.locator("#mpStage video.on")).to_have_attribute("src", "/api/proxy/h_b.mov")
        self.assertEqual(self.saved(), picks)
        p.locator("#draftKeep").click()
        expect(drafts).to_have_count(1)
        expect(p.locator("#draftSwap")).to_be_disabled()
        p.locator("#mpRemove").click()
        self.assertEqual(self.saved(), before + [{k: v for k, v in picks[2].items() if k != "draft"}])

    def test_keyboard_and_reload(self):
        self.suggestions({"h_b.mov": [suggestion(8, 3), suggestion(51, 1)], "noaudio_f.mov": [suggestion(6, 1)]})
        self.key("d")
        expect(self.page.locator("#draftKeep")).to_be_visible()
        self.key("s")
        self.assertEqual(self.saved()[2]["inFrame"], 51)
        self.key("k")
        self.key("Delete")
        self.assertNotIn("draft", self.saved()[2])
        self.key("Meta+z")
        self.assertTrue(self.saved()[3]["draft"])
        self.page.reload()
        expect(self.page.locator("#pickList li.draft")).to_have_count(1)
        self.key("x")
        expect(self.page.locator(".ccard.draft")).to_have_count(1)

    def test_no_usable_options(self):
        before = self.saved()
        self.suggestions({"h_b.mov": [{"error": "unreadable"}], "vfr_g.mov": [suggestion(300, 9)],
                          "utc_i.mp4": [suggestion(0, -1)], "rot90_d.mov": [suggestion(0, 2, True)]})
        self.key("d")
        expect(self.page.locator("#draftStatus")).to_contain_text("January 6, 10, 11, 13, 31")
        expect(self.page.locator("#cull")).to_be_hidden()
        self.assertEqual(self.saved(), before)


class DraftRecovery(UI):
    def seed(self):
        # Use the real month and suggestion endpoints with cached frame features.
        from osad import library, suggest

        for c in library.month_clips(B.PROJ, B.JAN):
            samples = [{"t": i / 5, "faces": [], "salient": [], "motion": 0} for i in range(15)]
            suggest.features_path(c).write_text(json.dumps({"samples": samples if c.name == "v_a.mov" else []}))

    def test_stale_day_in_another_tab(self):
        self.card("h_b.mov").locator(".pickbtn").click()
        before = self.saved()
        other = self.context.new_page()
        other.goto(self.page.url)
        other.locator('.clip[data-name="v_a.mov"] .time').click()
        other.locator('#ovPop input[type="date"]').fill("2031-01-06")
        other.locator("#ovPop").get_by_role("button", name="Save").click()
        expect(other.locator('#d-2031-01-06 .clip')).to_have_count(2)
        self.page.bring_to_front()
        self.key("d")
        expect(self.page.locator("#draftStatus")).to_contain_text("Scan again")
        self.assertEqual(self.saved(), before)
        self.page.reload()
        expect(self.rows).to_have_count(1)
        self.key("d")
        expect(self.page.locator("#draftStatus")).to_contain_text("Nothing suitable found")
        self.assertEqual(self.saved(), before)

    def test_undo_last_draft_clears_player(self):
        self.page.locator("#draftMonth").click()
        player = self.page.locator("#mpStage video.on")
        expect(player).to_be_visible()
        self.key("Meta+z")
        expect(self.page.locator("#mpEmpty")).to_be_visible()
        expect(player).to_have_count(0)
        self.assertEqual(self.saved(), [])
        self.key("Meta+Shift+z")
        expect(player).to_be_visible()
        self.key("Delete")
        expect(self.page.locator("#mpEmpty")).to_be_visible()
        expect(player).to_have_count(0)


class SwapAvailability(UI):
    def seed(self):
        B.save_month(B.JAN, [B.pick("v_a.mov", 3, draft=True)])

    def test_review_updated_suggestions(self):
        # A poll can replace the options without changing the number analysed.
        page = self.page
        url = f"{self.url}/api/p/{B.PID}"
        status = dict(optedIn=True, running=True, done=1, total=2, active=[], failed={},
                      results={"v_a.mov": [suggestion(3, 3), suggestion(40, 1)]})

        def month(route):
            data = route.fetch().json()
            route.fulfill(json={**data, "suggest": status})

        pending = []
        page.route(f"{url}/month/{B.JAN}", month)
        page.route(f"{url}/suggest/{B.JAN}", lambda route: pending.append(route))
        with page.expect_request(f"{url}/suggest/{B.JAN}"):
            page.reload()
        page.locator("#cullBtn").click()
        swap = page.locator("#draftSwap")
        expect(swap).to_be_visible()
        expect(swap).to_be_enabled()
        pending.pop().fulfill(json={**status, "running": False, "total": 1, "results": {"v_a.mov": [suggestion(3, 3)]}})
        expect(page.locator("#suggestPill")).to_be_hidden()
        expect(swap).to_be_disabled()
        self.key("s")
        expect(page.locator("#toast")).not_to_contain_text("No other suggestion")
        self.assertEqual(self.saved()[0]["inFrame"], 3)
