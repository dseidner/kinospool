"""Long clips (osad/longclips.py): trim, picture fade in, fade to black, title timing, sound fades, and the same
output format as the months. Brightness is read off the picture: the fixture pattern has a constant mean, so the
mean luma of a region gives the fade level, and the luma under the title's letters gives the title's opacity."""
from __future__ import annotations
import dataclasses, json

from PIL import Image, ImageStat

from . import base as B
from . import fixtures as FX
from . import measure as M
from osad import longclips as LC

fx = B.FXS
MAIN = {"id": "lc_main", "name": "Main clip", "source": "v_a.mov", "inFrame": 20, "frames": 80,
        "crop": {"x": 0.5, "y": 0.5, "zoom": 1.25}, "gain": -3, "label": "Jan",
        "fadeIn": 15, "fadeOut": {"start": 70, "frames": 20}, "audioFadeIn": 10, "audioFadeOut": 12,
        "title": {"text": "TEST\nTITLE", "start": 40, "end": 85, "fade": 10, "size": 240, "y": 0.335, "shadow": False}}
MAIN_BOX = (864, 1536, 108, 192)      # 9:16 of 1080x1920 at zoom 1.25, centred (by hand)
# a fade to black longer than what is left of the clip, no label, no title, horizontal source
LATE = {"id": "lc_late", "name": "", "source": "h_b.mov", "inFrame": 30, "frames": 24, "crop": {"x": 1, "y": 0.5, "zoom": 1},
        "fadeOut": {"start": 40, "frames": 60}}
LATE_BOX = (608, 1080, 1312, 0)


class S:
    pass


def setUpModule():
    B.setup_library("all")
    doc = LC.save(B.PROJ, {"clips": [MAIN, LATE]})
    S.main, S.late = doc["clips"]
    S.jobs = {}
    for c in doc["clips"]:
        S.jobs[c["id"]] = j = LC.LongJob(B.PROJ, c["id"])
        j.run()
    S.out, S.out_late = LC.out_path(B.PROJ, "lc_main"), LC.out_path(B.PROJ, "lc_late")
    S.means, S.means_late = M.frame_means(S.out), M.frame_means(S.out_late)
    S.luma = M.luma_frames(S.out, [17, 20, 23, 25, 28, 30, 45, 55, 58, 60, 63, 65, 75])
    S.luma_late = M.luma_frames(S.out_late, [5])


def pic_alpha(means, ref):
    y0 = means[ref][0]
    return [(m[0] - 16) / (y0 - 16) for m in means]


class LongClips(B.Case):
    def test_jobs_finish_and_write_the_files(self):
        for j in S.jobs.values():
            self.assertEqual(j.status()["state"], "done", j.status()["message"])
        self.assertEqual(S.jobs["lc_main"].status()["message"], "Rendered 2.7 s")
        self.assertEqual(S.out.name, "lc_main.mp4")
        self.assertEqual(S.out.parent.name, "clips")
        side = json.loads(S.out.with_suffix(".json").read_text())
        self.assertEqual(side, {"key": LC.render_key(S.main, LC.get_clip("v_a.mov"), B.PROJ.fmt), "name": "Main clip", "source": "v_a.mov"})

    def test_same_format_as_the_months(self):
        for out, n, title in ((S.out, 80, "Main clip"), (S.out_late, 24, "lc_late")):
            self.assertEqual(M.video_format(out), M.MONTH_FORMAT)
            pts = M.video_pts(out)
            self.assertEqual(len(pts), n)
            self.assertTrue(M.is_cfr30(pts))
            self.assertEqual(len(M.pcm(out)), 2 * 1600 * n)
            self.assertEqual(M.probe(out)["format"]["tags"].get("title"), title)

    def test_trim_shows_the_right_frames(self):
        """Output frame k is source frame inFrame + k (read where the picture is not faded)."""
        want = FX.pick_codes(fx["v_a.mov"], 20, 80)
        got = [FX.uv_code(u, v) for _, u, v in S.means]
        self.assertEqual([c for c, _ in got[15:51]], want[15:51])
        self.assertLess(max(d for _, d in got[15:51]), 2.0)
        want = FX.pick_codes(fx["h_b.mov"], 30, 24)
        self.assertEqual([FX.uv_code(u, v)[0] for _, u, v in S.means_late[:11]], want[:11])

    def test_crop(self):
        for img, clip, box in ((S.luma[17], "v_a.mov", MAIN_BOX), (S.luma_late[5], "h_b.mov", LATE_BOX)):
            for e in M.measure_crop(img, fx[clip], box):
                self.assertGreaterEqual(e["n"], 2, e)
                self.assertEqual((e["missing"], e["extra"]), (0, 0), e)
                self.assertLess(abs(e["shift"]), 0.34, e)
                self.assertLess(e["worst"], 0.9, e)

    def test_fade_in_from_black(self):
        """fadeIn 15: frame k is at k/15 of full brightness, frame 0 black, full from frame 15."""
        a = pic_alpha(S.means, 17)
        for k in range(0, 15):
            self.assertClose(a[k], k / 15, 0.02, f"frame {k}")
        for k in range(15, 51):
            self.assertClose(a[k], 1.0, 0.02, f"frame {k}")

    def test_fade_to_black(self):
        """fadeOut {start 70, frames 20} on a clip starting at 20: output frames 50..69, the 20th (69) fully black,
        black from then on (level 1 - (k - 50) / 19)."""
        a = pic_alpha(S.means, 17)
        for k in range(50, 70):
            self.assertClose(a[k], 1 - (k - 50) / 19, 0.02, f"frame {k}")
        for k in range(69, 80):
            self.assertClose(S.means[k][0], 16, 1.0, f"frame {k} is not black")
            self.assertClose(S.means[k][1], 128, 1.5)
            self.assertClose(S.means[k][2], 128, 1.5)

    def test_fade_longer_than_the_clip_ends_before_black(self):
        """fadeOut {start 40, frames 60} with 14 frames left: level 1 - (k - 10) / 59, so the last frame is at 0.78."""
        a = pic_alpha(S.means_late, 5)
        for k in range(0, 11):
            self.assertClose(a[k], 1.0, 0.02, f"frame {k}")
        for k in range(10, 24):
            self.assertClose(a[k], 1 - (k - 10) / 59, 0.02, f"frame {k}")

    def test_title_timing(self):
        """title {start 40, end 85, fade 10} on a clip starting at 20: opacity (k - 20) / 10 from frame 20, full
        30..55, then 1 - (k - 55) / 10, gone at 65. It is drawn over the faded picture, so it stays white while the
        picture goes dark."""
        mask = Image.open(LC.title_png(S.main["title"], B.PROJ.fmt)).getchannel("A").point(lambda v: 255 if v == 255 else 0)
        self.assertEqual(Image.open(LC.title_png(S.main["title"], B.PROJ.fmt)).size, (2160, 3840))
        box = mask.getbbox()
        for got, want in zip(box, (751, 1040, 1404, 1486)):      # as drawn today: centred on x = 1080, y = 0.335 * 3840
            self.assertClose(got, want, 4, f"title box {box}")
        a = pic_alpha(S.means, 17)
        bg0 = ImageStat.Stat(S.luma[17], mask).mean[0]           # the picture under the letters, before the title
        want = {17: 0, 20: 0, 23: 0.3, 25: 0.5, 28: 0.8, 30: 1, 45: 1, 55: 1, 58: 0.7, 60: 0.5, 63: 0.2, 65: 0, 75: 0}
        for k, w in want.items():
            bg = 16 + a[k] * (bg0 - 16)
            got = (ImageStat.Stat(S.luma[k], mask).mean[0] - bg) / (235 - bg)
            self.assertClose(got, w, 0.03, f"title opacity at frame {k}")
        self.assertGreater(ImageStat.Stat(S.luma[55], mask).mean[0], 228, "the title is not white over the darkening picture")

    def test_label_fades_with_the_picture(self):
        box = M.bright_bbox(S.luma[17], (0, 3000, 2160, 3840))
        for got, want in zip(box, M.JAN_LABEL_BOX):
            self.assertClose(got, want, 3, f"label box {box}")
        self.assertIsNone(M.bright_bbox(S.luma[75], (0, 0, 2160, 3840), 40), "something is still lit after the fade to black")
        self.assertIsNone(M.bright_bbox(S.luma_late[5], (0, 0, 2160, 3840)), "a clip with no label has white in it")

    def test_sound_trim_gain_and_fades_sample_for_sample(self):
        """Sound of the cut = source from inFrame * 1600, times the gain, times a straight fade in over audioFadeIn
        frames and a straight fade out over the last audioFadeOut frames. It does not follow the picture's fades."""
        left = M.pcm(LC.render_segment(S.main, B.PROJ.fmt))[0::2]
        self.assertEqual(len(left), 80 * 1600)
        want = FX.audio_samples(fx["v_a.mov"]["audio_offset"], 20 * 1600, 80 * 1600)
        g, st = 10 ** (-3 / 20), (80 - 12) * 1600
        worst = 0.0
        for n, (got, w) in enumerate(zip(left, want)):
            e = min(1.0, n / 16000) * (1 - (n - st) / 19200 if n >= st else 1.0)
            worst = max(worst, abs(got - w * g * e))
        self.assertLess(worst, 2.5)
        late = M.pcm(LC.render_segment(S.late, B.PROJ.fmt))[0::2]
        want = FX.audio_samples(fx["h_b.mov"]["audio_offset"], 30 * 1600, 24 * 1600)
        self.assertLessEqual(max(abs(a - b) for a, b in zip(late, want)), 1, "no gain, no fades: the source as it is")

    def test_render_state_follows_the_clip(self):
        self.assertEqual(LC.render_state(B.PROJ, S.main)["current"], True)
        self.assertEqual(LC.render_state(B.PROJ, {**S.main, "name": "renamed"})["current"], True, "the name is not part of the render")
        for change in ({"fadeIn": 14}, {"gain": -2}, {"label": ""}, {"inFrame": 21}, {"audioFadeOut": 11},
                       {"title": {**S.main["title"], "text": "OTHER"}}, {"crop": {"x": 0.5, "y": 0.5, "zoom": 1.3}}):
            self.assertEqual(LC.render_state(B.PROJ, {**S.main, **change})["current"], False, change)
        k = LC.render_key(S.main, LC.get_clip("v_a.mov"), B.PROJ.fmt)
        self.assertNotEqual(LC.render_key(S.main, LC.get_clip("v_a.mov"), B.fmt(quality=75)), k, "quality")
        # the label's look and the title's font are in the key of a clip that has a label or a title, and of no other
        big = B.fmt(label={**B.PROJ.label, "size": 300})
        other = B.fmt(label={**B.PROJ.label, "font": {"family": "Helvetica", "style": "Regular"}})
        self.assertNotEqual(LC.render_key(S.main, LC.get_clip("v_a.mov"), big), k, "label style")
        self.assertNotEqual(LC.render_key(S.main, LC.get_clip("v_a.mov"), other), k, "font")
        self.assertNotEqual(LC.render_key({**S.main, "label": "New Year"}, LC.get_clip("v_a.mov"), B.PROJ.fmt), k, "any text is a label")
        titled = {**S.main, "label": ""}
        self.assertEqual(LC.render_key(titled, LC.get_clip("v_a.mov"), big), LC.render_key(titled, LC.get_clip("v_a.mov"), B.PROJ.fmt), "no label: its size is nothing")
        self.assertNotEqual(LC.render_key(titled, LC.get_clip("v_a.mov"), other), LC.render_key(titled, LC.get_clip("v_a.mov"), B.PROJ.fmt), "the title is in the label's font")
        for f in (big, other):
            self.assertEqual(LC.render_key(S.late, LC.get_clip("h_b.mov"), f), LC.render_key(S.late, LC.get_clip("h_b.mov"), B.PROJ.fmt), "no label, no title")
        on, clip = B.fmt(smooth_live=True), LC.get_clip("v_a.mov")
        live = dataclasses.replace(clip, live=True)
        self.assertEqual([LC.render_key(lc, c, on) == k for lc, c in ((S.main, clip), (S.main, live), ({**S.main, "smooth": "off"}, live))],
                         [True, False, True], "smoothing re-cuts Live Photos that did not opt out")
        blank = {**S.late, "title": {**S.main["title"], "text": "  "}}
        self.assertEqual(LC.render_key(blank, LC.get_clip("h_b.mov"), B.PROJ.fmt), LC.render_key(S.late, LC.get_clip("h_b.mov"), B.PROJ.fmt),
                         "a title with no text is no title")

    def test_missing_source_is_an_error_not_a_crash(self):
        LC.save(B.PROJ, {"clips": [S.main, S.late, {"id": "lc_gone", "source": "ghost.mov", "frames": 10}]})
        j = LC.LongJob(B.PROJ, "lc_gone")
        j.run()
        self.assertEqual((j.status()["state"], j.status()["message"]), ("error", "the source clip ghost.mov is not available"))
        j = LC.LongJob(B.PROJ, "lc_nope")
        j.run()
        self.assertEqual((j.status()["state"], j.status()["message"]), ("error", "this long clip no longer exists"))


class Landscape(B.Case):
    def test_whole_frame(self):
        """A long clip shown whole ("fit"): the picture at the fit rectangle (by hand: 2160x1216 at y 1312), black
        around it when the project says so, and its own cache key."""
        from osad import project as P
        proj = P.update(P.duplicate(B.PROJ.id, None, "Whole clips").id, {"video": {"fitBackground": "black"}})
        doc = LC.save(proj, {"clips": [{"id": "lc_fit", "source": "h_b.mov", "inFrame": 30, "frames": 8, "crop": {"x": 1, "y": 0.5, "zoom": 2}, "fit": "fit"},
                                       {"id": "lc_no", "source": "h_b.mov", "inFrame": 30, "frames": 8, "crop": {"x": 1, "y": 0.5, "zoom": 2}, "fit": "nope"}]})
        lc, plain = doc["clips"]
        self.assertEqual((lc["fit"], lc["crop"], "fit" in plain), ("fit", {"x": 1.0, "y": 0.5, "zoom": 2.0}, False))
        self.assertEqual(json.loads(proj.long_clips_file.read_text())["clips"][1], plain, "only stored when set")
        clip = LC.get_clip("h_b.mov")
        keys = {LC.render_key(lc, clip, proj.fmt), LC.render_key(lc, clip, B.PROJ.fmt), LC.render_key(plain, clip, proj.fmt)}
        self.assertEqual(len(keys), 3, "fit, its background and cropped are three different cuts")
        self.assertEqual(LC.render_key(plain, clip, proj.fmt), LC.render_key(plain, clip, B.PROJ.fmt), "a cropped clip does not depend on the background")
        self.assertEqual(LC.render_key({**lc, "crop": {"x": 0, "y": 0, "zoom": 1}}, clip, proj.fmt), LC.render_key(lc, clip, proj.fmt))
        job = LC.LongJob(proj, "lc_fit"); job.run()
        self.assertEqual(job.state, "done", job.message)
        out = LC.out_path(proj, "lc_fit")
        self.assertEqual(M.video_format(out), M.MONTH_FORMAT)
        self.assertEqual([c for c, _ in M.frame_codes(out, region=(600, 1500, 900, 800))], FX.pick_codes(fx["h_b.mov"], 30, 8))
        img = M.luma_frames(out, [4])[4]
        for got, want in zip(M.bright_bbox(img, (0, 0, 2160, 3840), level=48), (0, 1312, 2160, 2528)):
            self.assertClose(got, want, 1)
        for e in M.measure_crop(img.crop((0, 1312, 2160, 2528)), fx["h_b.mov"], (1920, 1080, 0, 0)):
            self.assertEqual((e["missing"], e["extra"]), (0, 0), e)
            self.assertLess(abs(e["shift"]), 0.34, e)
        self.assertTrue(LC.render_state(proj, lc)["current"])

    def test_landscape_crop_title_label_and_cache(self):
        from osad import project as P, config as C
        proj = P.duplicate(B.PROJ.id, None, "Landscape clips")
        proj = P.update(proj.id, {"video": {"aspect": "16:9"}})
        lc = LC.save(proj, {"clips": [{"id": "lc_wide", "source": "v_a.mov", "frames": 9,
                                      "crop": {"x": 0.5, "y": 0.251, "zoom": 1}, "label": "Jan",
                                      "title": {"text": "WIDE", "size": 160, "y": 0.25, "start": 3, "fade": 0, "shadow": False}}]})["clips"][0]
        job = LC.LongJob(proj, lc["id"]); job.run()
        self.assertEqual(job.state, "done", job.message)
        out = LC.out_path(proj, lc["id"])
        self.assertEqual(M.video_format(out), {**M.MONTH_FORMAT, "size": (3840, 2160)})
        frames = M.luma_frames(out, [1, 6], size=(3840, 2160))
        image = frames[6]
        # Measure before the title appears: white lettering distorts the zigzag profile.
        for e in M.measure_crop(frames[1], fx["v_a.mov"], (1080, 608, 0, 330)):
            self.assertEqual((e["missing"], e["extra"]), (0, 0), e)
            self.assertLess(abs(e["shift"]), 0.34, e)
        self.assertIsNotNone(M.bright_bbox(image, (0, 1850, 500, 2160)), "label must be inside the landscape frame")
        box = M.bright_bbox(image, (1000, 200, 2800, 800))
        self.assertIsNotNone(box, "title must be inside the landscape frame")
        self.assertClose((box[0] + box[2]) / 2, 1920, 3)
        self.assertClose((box[1] + box[3]) / 2, 2160 * 0.25, 30)
        self.assertEqual(Image.open(LC.title_png(lc["title"], proj.fmt, 720)).size, (720, 405))
        clip = LC.get_clip(lc["source"])
        self.assertNotEqual(LC.render_key(lc, clip, proj.fmt), LC.render_key(lc, clip, B.PROJ.fmt))
        before = {p.name: p.stat().st_mtime_ns for p in C.SEGMENT_DIR.glob('*.mov')}
        job = LC.LongJob(proj, lc["id"]); job.run()
        self.assertEqual(job.state, "done", job.message)
        self.assertEqual({p.name: p.stat().st_mtime_ns for p in C.SEGMENT_DIR.glob('*.mov')}, before)
        self.assertTrue(LC.render_state(proj, lc)["current"])
