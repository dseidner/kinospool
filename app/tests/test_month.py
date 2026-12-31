"""Month render (osad.render.RenderJob) against the full synthetic clips: every output frame is identified by the
frame code it carries, every crop is measured from the position pattern, the sound is compared with the formula
it was generated from. See tests/fixtures.py for how the clips describe themselves."""
from __future__ import annotations
import subprocess, unittest

from . import base as B
from . import fixtures as FX
from . import measure as M
from osad import config as C, edits as E, media, render as R
from osad.library import get_clip

fx = B.FXS
# (pick, crop box it must show: w, h, x, y in upright source pixels). The boxes are written out by hand from the
# rule in docs/manual.md (9:16 window, zoom shrinks it, x/y place it in the free space), not taken from crop_box().
PICKS = [
    (B.pick("v_a.mov", 0, pid="A1"), (1080, 1920, 0, 0)),
    (B.pick("v_a.mov", 37, x=0.2, y=0.8, zoom=1.5, gain=-6, pid="A2"), (720, 1280, 72, 512)),
    (B.pick("v_a.mov", 100, pid="A3"), (1080, 1920, 0, 0)),           # runs 10 frames past the end of the clip
    (B.pick("h_b.mov", 15, x=0, pid="B1"), (608, 1080, 0, 0)),
    (B.pick("h_b.mov", 60, frames=45, x=1, y=0.5, zoom=2, gain=6, pid="B2"), (304, 540, 1616, 270)),
    # Continuous x is 328.5248; r5 rounds directly to an even pixel.
    (B.pick("h_b.mov", 90, frames=10, x=0.2504, pid="B3"), (608, 1080, 328, 0)),
    (B.pick("rot270_c.mov", 10, pid="C1"), (1080, 1920, 0, 0)),
    (B.pick("rot90_d.mov", 10, frames=15, pid="D1"), (1080, 1920, 0, 0)),
    (B.pick("rot180_e.mov", 5, frames=15, pid="E1"), (1080, 1920, 0, 0)),
    (B.pick("noaudio_f.mov", 20, frames=20, gain=6, pid="F1"), (1080, 1920, 0, 0)),
    (B.pick("vfr_g.mov", 12, zoom=2, pid="G1"), (540, 960, 270, 480)),
    (B.pick("fps24_h.mov", 7, x=0, y=1, zoom=3, pid="H1"), (360, 640, 0, 1280)),
    (B.pick("hlg_l.mov", 10, frames=20, pid="L1"), (1080, 1920, 0, 0)),
    (B.pick("utc_i.mp4", 5, frames=20, pid="I1"), (1080, 1920, 0, 0)),   # dated Jan 31 22:30 in the home time zone
]
SET_ASIDE = [B.pick("feb_j.mov", 3, pid="X1"), B.pick("ghost.mov", 0, pid="X2")]
ORDER = [p["id"] for p, _ in PICKS]            # filming order: by capture date and time, then start frame
BOX = {p["id"]: box for p, box in PICKS}
BY_ID = {p["id"]: p for p, _ in PICKS}
TOTAL = sum(p["frames"] for p, _ in PICKS)     # 355
FORMAT = M.MONTH_FORMAT


class S:   # what setUpModule measured
    pass


def starts(order=ORDER):
    out, at = {}, 0
    for i in order:
        out[i] = at
        at += BY_ID[i]["frames"]
    return out


def setUpModule():
    B.setup_library("all")
    scrambled = [p for p, _ in PICKS][::-2] + SET_ASIDE + [p for p, _ in PICKS][-2::-2]      # saved out of order on purpose
    B.save_month(B.JAN, [dict(p) for p in scrambled])
    S.job = B.render_month(B.JAN)
    S.out = B.PROJ.renders_dir / f"{B.JAN}.mp4"
    S.means = M.frame_means(S.out)
    S.pts = M.video_pts(S.out)
    S.start = starts()
    want = []
    for i in ORDER:
        s, n = S.start[i], BY_ID[i]["frames"]
        want += [s + n // 2, s + n - 1]
    S.luma = M.luma_frames(S.out, want)
    S.audio = M.pcm(S.out)
    S.segs = {p["id"]: R.render_segment(p, "Jan", B.PROJ.fmt) for p in E.load(B.PROJ, B.JAN)["picks"] if p["id"] in BY_ID}   # from the cache


class T1Render(B.Case):
    def test_job_reports_done_and_the_picks_it_skipped(self):
        s = S.job.status()
        self.assertEqual(s["state"], "done")
        self.assertEqual(s["skipped"], [{"id": "X1", "source": "feb_j.mov", "why": "moved"},
                                        {"id": "X2", "source": "ghost.mov", "why": "forgotten"}])
        self.assertEqual(s["message"], f"Rendered 14 clips, {TOTAL} frames · 2 picks skipped (clip not available)")
        self.assertEqual((s["segmentsDone"], s["segmentsTotal"], s["framesDone"], s["framesTotal"]), (14, 14, TOTAL + 1, TOTAL + 1))
        self.assertEqual(s["progress"], 1)

    def test_output_format(self):
        self.assertEqual(M.video_format(S.out), FORMAT)
        self.assertEqual(M.probe(S.out)["format"]["tags"].get("title"), f"OSAD {B.JAN}")

    def test_frame_count_and_constant_30_fps(self):
        self.assertEqual(len(S.pts), TOTAL)
        self.assertEqual(len(S.means), TOTAL)
        self.assertTrue(M.is_cfr30(S.pts), "frame k is not at k/30 s")

    def test_sidecar_names_the_render(self):
        import json
        side = json.loads(S.out.with_suffix(".json").read_text())
        picks = [p for p in E.load(B.PROJ, B.JAN)["picks"] if p["id"] in BY_ID]
        self.assertEqual(side, {"key": R.month_key(B.PROJ, picks), "frames": TOTAL})
        self.assertEqual(R.month_render_state(B.PROJ, B.JAN)["current"], True)

    def test_every_frame_is_the_expected_source_frame(self):
        """Output frame k of a pick shows the source frame on screen at (inFrame + k) / 30: for 30 fps clips frame
        inFrame + k exactly, for 24 fps and variable-rate clips the latest frame at or before that time, and the
        clip's last frame once the clip has ended. Picks play in filming order."""
        for i in ORDER:
            p = BY_ID[i]
            if p["source"] == "hlg_l.mov":
                continue
            want = FX.pick_codes(fx[p["source"]], p["inFrame"], p["frames"])
            got = [FX.uv_code(u, v) for _, u, v in S.means[S.start[i]:S.start[i] + p["frames"]]]
            self.assertEqual([c for c, _ in got], want, f"pick {i} ({p['source']}) shows the wrong frames")
            self.assertLess(max(d for _, d in got), 2.0, f"pick {i}: colours between two frame codes (blended frames?)")

    def test_smooth_makes_up_only_the_skipped_frames(self):
        """osadav --smooth on a clip with gaps (frames at 0, 1 and 3 of every 6 sixtieths): every output frame whose time
        has a real frame is that frame, byte for byte; the others are new pictures. A pick cut that way is as long as any."""
        import dataclasses
        from unittest.mock import patch
        c = get_clip("vfr_g.mov")
        size, start, n = c.stored_w * c.stored_h * 3 // 2, 12 / 30, 12

        def decode(**more):
            r = subprocess.run(media.osadav_cmd(c, start=start, frames=n, **more), capture_output=True)
            self.assertEqual((r.returncode, len(r.stdout)), (0, size * n), r.stderr)
            return [r.stdout[i * size:(i + 1) * size] for i in range(n)], r.stderr.decode()
        plain, _ = decode()
        smooth, said = decode(smooth=1)
        if "no frame-rate converter" in said:
            self.assertEqual(smooth, plain, "where macOS cannot, frames are repeated as before")
            self.skipTest("this Mac has no frame-rate converter")
        self.assertIn("made 8 of 12 frames (shift 0 ms)", said)
        self.assertEqual([a == b for a, b in zip(smooth, plain)], [k % 3 == 0 for k in range(n)])
        # macOS's converter darkens frames taller than wide, as an iPhone's front camera stores them, and this clip's are:
        # by 50 or so. Within 15 is right: this test picture comes out up to 9 brighter from a wide clip too.
        self.assertGreater(c.stored_h, c.stored_w)
        luma = [sum(f[:c.stored_w * c.stored_h:97]) / len(f[:c.stored_w * c.stored_h:97]) for f in smooth]
        real = [luma[k] for k in range(0, n, 3)]
        for k, y in enumerate(luma):
            self.assertTrue(min(real) - 15 < y < max(real) + 15, f"made-up frame {k} is as bright as the real ones: {luma}")
        p = B.pick("vfr_g.mov", 12, frames=n)
        with patch.object(R, "get_clip", return_value=dataclasses.replace(c, live=True)):
            cuts = [R.render_segment(p, "", f) for f in (B.PROJ.fmt, B.fmt(smooth_live=True))]
        self.assertEqual([R.probe_frames(x) for x in cuts], [n, n])
        same = [max(abs(a - b) for a, b in zip(x, y)) < 1 for x, y in zip(*(M.frame_means(x) for x in cuts))]
        self.assertEqual([same[k] for k in range(0, n, 3)], [True] * 4, "the real frames are where they were")
        self.assertLess(sum(same), n, "the cut has the made-up frames in it")

    def test_smooth_loop(self):
        """The culling grid's loop of a smoothed Live Photo is cut from the clip itself: its own file, as long and as
        large as the one cut from the proxy."""
        import dataclasses
        c = dataclasses.replace(get_clip("vfr_g.mov"), live=True)
        media.make_proxy(c)
        plain, smooth = media.ensure_loop(c, 12, 12), media.ensure_loop(c, 12, 12, smooth=True)
        self.assertNotEqual(plain, smooth)
        self.assertEqual(*({k: v for k, v in M.video_format(x).items() if k in ("codec", "size", "r_frame_rate", "audio")} for x in (plain, smooth)))
        self.assertEqual(M.video_pts(plain), M.video_pts(smooth))
        self.assertEqual(media.ensure_loop(get_clip("vfr_g.mov"), 12, 12, smooth=True), plain, "not a Live Photo: never smoothed")

    def test_past_the_end_of_a_clip_the_last_frame_is_held(self):
        clip = fx["v_a.mov"]
        got = [FX.uv_code(u, v)[0] for _, u, v in S.means[S.start["A3"]:S.start["A3"] + 30]]
        self.assertEqual(got[20:], [FX.frame_code(clip, 119)] * 10)

    def test_hlg_clip_frames(self):
        """HLG is tone-mapped by Apple's converter, so its colours are not the generated ones. Each output frame is
        matched instead against every frame of the clip decoded from its start by osadav (frame n = n / 30 s)."""
        clip, c = fx["hlg_l.mov"], get_clip("hlg_l.mov")
        self.assertTrue(c.hdr)
        self.assertEqual(c.transfer, "arib-std-b67")
        w, h = c.stored_w, c.stored_h
        raw = subprocess.run(media.osadav_cmd(c, start=0, frames=len(clip["pts"])), capture_output=True).stdout
        size = w * h * 3 // 2
        self.assertEqual(len(raw), size * len(clip["pts"]))
        x0, y0, rw, rh = (v // 4 for v in M.CODE_REGION)     # the code region, in chroma samples of the 1080x1920 source
        ref = []
        for f in range(len(clip["pts"])):
            uv = raw[f * size + w * h:(f + 1) * size]
            su = sv = 0
            for row in range(y0, y0 + rh):
                line = uv[row * w + 2 * x0:row * w + 2 * (x0 + rw)]
                su += sum(line[0::2])
                sv += sum(line[1::2])
            ref.append((su / (rw * rh), sv / (rw * rh)))
        p = BY_ID["L1"]
        for k in range(p["frames"]):
            _, u, v = S.means[S.start["L1"] + k]
            d = sorted((max(abs(u - ru), abs(v - rv)), n) for n, (ru, rv) in enumerate(ref))
            self.assertEqual(d[0][1], p["inFrame"] + k, f"HLG output frame {k} is source frame {d[0][1]}")
            self.assertLess(d[0][0], 2.5)
            self.assertGreater(d[1][0], d[0][0] + 1.5, "the nearest source frame is not clearly the nearest")

    def test_crops_land_where_the_picks_say(self):
        """The crop window, measured from the picture: its offset on each axis to within a third of a source pixel
        and its scale to 0.3 % (HLG, whose tone curve bends the pattern, to within 0.7 pixel)."""
        for i in ORDER:
            p = BY_ID[i]
            hlg = p["source"] == "hlg_l.mov"
            for f in (S.start[i] + p["frames"] // 2, S.start[i] + p["frames"] - 1):
                ex, ey = M.measure_crop(S.luma[f], fx[p["source"]], BOX[i])
                for axis, e in (("x", ex), ("y", ey)):
                    what = f"pick {i} ({p['source']}) frame {f} {axis}: {e}"
                    self.assertGreaterEqual(e["n"], 2, what)
                    self.assertEqual((e["missing"], e["extra"]), (0, 0), what)
                    self.assertLess(abs(e["shift"]), 0.7 if hlg else 0.34, what)
                    self.assertLess(e["worst"], 4.0 if hlg else 0.9, what)
                    self.assertClose(e["scale"], 1.0, 0.004, what)

    def test_rotated_fixtures_are_what_a_player_shows(self):
        """Independent of the app: ffmpeg's own auto-rotation of the three rotated clips shows the picture the tests
        expect (tests/fixtures.upright_knots), so "upright" in the crop checks above means what a player displays."""
        for name in ("rot270_c.mov", "rot90_d.mov", "rot180_e.mov"):
            img = M.luma_frames(B.SOURCE / name, [3], size=(1080, 1920))[3]
            for e in M.measure_crop(img, fx[name], (1080, 1920, 0, 0)):
                self.assertGreaterEqual(e["n"], 6, f"{name}: {e}")
                self.assertEqual((e["missing"], e["extra"]), (0, 0), f"{name}: {e}")
                self.assertLess(e["worst"], 0.5, f"{name}: {e}")

    def test_even_crop_offsets_match_the_measured_picture(self):
        box = media.crop_box(1920, 1080, BY_ID["B3"]["crop"], 9 / 16)
        self.assertEqual(box, (608, 1080, 328, 0))
        ex, _ = M.measure_crop(S.luma[S.start["B3"] + 5], fx["h_b.mov"], box)
        self.assertClose(ex["shift"], 0.0, 0.34)

    def test_crop_measurement_would_catch_a_two_pixel_error(self):
        """The check checks itself: the same frame measured against a box 2 px off must fail the tolerance."""
        f = S.start["B1"] + 15
        cw, ch, cx, cy = BOX["B1"]
        ex, ey = M.measure_crop(S.luma[f], fx["h_b.mov"], (cw, ch, cx + 2, cy + 2))
        self.assertClose(ex["shift"], 2.0, 0.34)
        self.assertClose(ey["shift"], 2.0, 0.34)

    def test_month_label_is_where_it_was_measured(self):
        """White "Jan", Helvetica Bold 202 px, pen x = 62, baseline y = 3740. The box of the white
        pixels is recorded here as rendered today; nothing else in the frame is white."""
        for i in ("A1", "B2", "H1"):
            img = S.luma[S.start[i] + BY_ID[i]["frames"] - 1]
            box = M.bright_bbox(img, (0, 0, 2160, 3840))
            self.assertIsNotNone(box, f"no label in pick {i}")
            for got, want in zip(box, M.JAN_LABEL_BOX):
                self.assertClose(got, want, 3, f"label box {box} in pick {i}")
            # solid white inside a letter stroke (the J's stem), pattern grey just outside the label
            self.assertGreater(min(img.crop((134, 3620, 155, 3700)).tobytes()), 225)
            self.assertLess(max(img.crop((500, 3500, 900, 3800)).tobytes()), 190)


class T2Sound(B.Case):
    def seg_pcm(self, i):
        a = M.pcm(S.segs[i])
        return a[0::2], a[1::2]

    def expect(self, i, amp=FX.AMP_L):
        p = BY_ID[i]
        return FX.audio_samples(fx[p["source"]]["audio_offset"], p["inFrame"] * 1600, p["frames"] * 1600, amp)

    def test_segments_hold_exactly_1600_samples_per_frame(self):
        for i in ORDER:
            self.assertEqual(len(M.pcm(S.segs[i])), 2 * 1600 * BY_ID[i]["frames"], i)
            self.assertEqual(M.video_format(S.segs[i])["audio"], ("pcm_s16le", 48000, 2))

    def test_cut_sound_is_the_source_sample_for_sample(self):
        """Output sample n of a pick is source sample inFrame * 1600 + n, left and right kept apart."""
        for i in ("A1", "B1", "C1", "D1", "E1", "G1", "L1"):
            left, right = self.seg_pcm(i)
            self.assertLessEqual(max(abs(a - b) for a, b in zip(left, self.expect(i))), 1, f"{i} left")
            self.assertLessEqual(max(abs(a - b) for a, b in zip(right, self.expect(i, FX.AMP_R))), 1, f"{i} right")

    def test_gain_is_applied(self):
        left, _ = self.seg_pcm("A2")                       # -6 dB
        k = 10 ** (-6 / 20)
        self.assertLessEqual(max(abs(a - b * k) for a, b in zip(left, self.expect("A2"))), 1.5)
        left, _ = self.seg_pcm("B2")                       # +6 dB, through the limiter (peaks stay under its 0.89)
        want = self.expect("B2")
        self.assertClose(M.rms(left) / M.rms(want), 10 ** (6 / 20), 0.02, "+6 dB")
        self.assertEqual(M.best_lag(left[4800:14400], want[4800:14400], 24)[0], 0, "the limiter's delay is compensated")

    def test_mono_source_comes_out_on_both_channels(self):
        """Current behaviour: a mono track is put on both channels at 1/sqrt(2) of its level (3 dB lower)."""
        left, right = self.seg_pcm("H1")
        self.assertEqual(list(left), list(right))
        self.assertClose(M.rms(left) / M.rms(self.expect("H1")), 2 ** -0.5, 0.01)

    def test_no_audio_track_gives_silence(self):
        left, right = self.seg_pcm("F1")
        self.assertEqual((max(left), min(left), max(right), min(right)), (0, 0, 0, 0))

    def test_past_the_end_of_a_clip_the_sound_is_silence(self):
        left, _ = self.seg_pcm("A3")
        self.assertLessEqual(max(abs(a - b) for a, b in zip(left[:32000], self.expect("A3")[:32000])), 1)
        self.assertEqual(set(left[32000:]), {0})

    def test_aac_source_is_aligned(self):
        left, _ = self.seg_pcm("I1")
        lag, corr = M.best_lag(left[3200:12800], self.expect("I1")[3200:12800], 48)
        self.assertEqual(lag, 0)
        self.assertGreater(corr, 0.99)

    def test_month_file_sound_length_and_alignment(self):
        """The month file's AAC track decodes to exactly frames * 1600 samples, and each pick's sound starts with
        its first frame (measured in the middle of every pick: no drift across the cuts)."""
        self.assertEqual(len(S.audio), 2 * 1600 * TOTAL)
        left = S.audio[0::2]
        for i in ORDER:
            p = BY_ID[i]
            if not fx[p["source"]]["audio"]:
                continue
            a = S.start[i] * 1600 + 1600
            want = self.expect(i)[1600:1600 + 9600]
            if i == "A2":
                want = [v * 10 ** (-6 / 20) for v in want]
            lag, corr = M.best_lag(left[a:a + 9600], want, 32)
            self.assertEqual(lag, 0, f"pick {i}: sound is {lag} samples off the picture")
            self.assertGreater(corr, 0.97, i)
        s = S.start["F1"] * 1600
        self.assertLess(M.rms(left[s + 2400:s + 20 * 1600 - 2400]), 40, "the silent pick is not silent in the month file")


class T3OrderAndSettings(B.Case):
    """Runs after the measurements above: these change the edit list and the settings (all cuts are cached)."""

    def codes(self, path):
        return [FX.uv_code(u, v)[0] for _, u, v in M.frame_means(path)]

    def expected(self, order):
        out = []
        for i in order:
            p = BY_ID[i]
            if p["source"] == "hlg_l.mov":
                out += [None] * p["frames"]
            else:
                out += FX.pick_codes(fx[p["source"]], p["inFrame"], p["frames"])
        return out

    def check(self, path, order):
        got, want = self.codes(path), self.expected(order)
        self.assertEqual(len(got), len(want))
        self.assertEqual([g for g, w in zip(got, want) if w is not None], [w for w in want if w is not None])

    def test_1_custom_order_is_used_when_set(self):
        order = ["H1", "A2", "I1", "A1", "E1", "B2", "C1", "L1", "B3", "G1", "D1", "A3", "F1", "B1"]
        doc = E.load(B.PROJ, B.JAN)
        for p in doc["picks"]:
            p["order"] = order.index(p["id"]) + 1 if p["id"] in order else 99
        doc["customOrder"] = True
        E.save(B.PROJ, B.JAN, doc)
        out = C.TMP_DIR.parent / "custom.mp4"
        job = B.render_month(B.JAN, out=out)
        self.assertEqual(job.status()["state"], "done")
        self.check(out, order)
        self.assertFalse(out.with_suffix(".json").exists(), "a render to another file is not tracked")

    def test_2_command_line_render(self):
        """app/render MONTH --edits FILE --out FILE (osad.render.main): filming order again from a copy of the list."""
        doc = E.load(B.PROJ, B.JAN)
        doc["customOrder"] = False
        alt = C.TMP_DIR.parent / "alt-edits.json"
        E.save(B.PROJ, B.JAN, doc, alt)
        out = C.TMP_DIR.parent / "cli.mp4"
        from unittest.mock import patch
        with patch.object(R, "RenderJob", wraps=R.RenderJob) as job:
            self.assertEqual(R.main([B.JAN, "--edits", str(alt), "--out", str(out), "--jobs", "2"]), 0)
        self.assertEqual(job.call_args.args[-1], 2)
        self.check(out, ORDER)
        self.assertEqual(M.video_format(out), FORMAT)

    def test_render_launcher_defaults_and_project_selection(self):
        import os
        import sys

        proj = B.P.create("cli", "CLI", B.JAN + "-01", B.JAN + "-31", show="all")
        E.save(proj, B.JAN, {"picks": [B.pick("v_a.mov", 2, 5)]})
        env = dict(os.environ, OSAD_PYTHON=sys.executable, OSAD_DATA=str(C.DATA.parent / "unused"))
        run = subprocess.run([C.APP_DIR / "render", B.JAN, "--data", C.DATA, "--project", proj.id],
                             env=env, capture_output=True, text=True, timeout=60)
        self.assertEqual(run.returncode, 0, run.stderr)
        self.assertEqual(self.codes(proj.renders_dir / f"{B.JAN}.mp4"), FX.pick_codes(B.FXS["v_a.mov"], 2, 5))

    def test_3_picked_clips_render_whatever_the_project_shows(self):
        """showing vertical clips only hides the horizontal clips nobody picked. The picks of h_b render."""
        B.set_video(show="vertical")
        try:
            out = C.TMP_DIR.parent / "vertical.mp4"
            job = B.render_month(B.JAN, out=out)
            aside = {(x["id"], x["why"]) for x in job.status()["skipped"]}
            self.assertEqual(aside, {("X1", "moved"), ("X2", "forgotten")})
            self.check(out, ["H1", "A2", "I1", "A1", "E1", "B2", "C1", "L1", "B3", "G1", "D1", "A3", "F1", "B1"])   # the custom order, all of it
        finally:
            B.set_video(show="all")

    def test_4_nothing_to_render_is_an_error(self):
        E.save(B.PROJ, B.FEB, {"picks": [B.pick("ghost.mov", 0)]})
        with self.assertRaisesRegex(RuntimeError, "none of the 1 picks has its clip available") as caught:
            B.render_month(B.FEB)
        self.assertIn("ghost.mov", str(caught.exception))
        with self.assertRaisesRegex(RuntimeError, "no picks in edit list"):
            B.render_month(B.MAR)


class T4FitMode(B.Case):
    """a pick with "fit": "fit" shows its whole upright frame, scaled to fit inside the output and centred, over
    the project's fit background. Rendered from its own edit list into its own files, once for each background."""
    # by hand: 1920x1080 scaled by 2160/1920 = 1.125 is 2160 x 1215, an odd height, so 1216; centred, (3840 - 1216) / 2 = 1312
    RECT = (0, 1312, 2160, 2528)                  # left, top, right, bottom of h_b's picture in the 2160x3840 frame
    INSIDE = (600, 1500, 900, 800)                # x, y, w, h: a region of the picture
    OUTSIDE = ((600, 300, 900, 700), (1100, 2900, 900, 700))   # above and below it, clear of the label (bottom left)
    PICKS = [B.pick("v_a.mov", 0, frames=8, x=0, y=1, zoom=2, fit="fit", pid="VF"),     # the output's shape: the whole frame fills it
             B.pick("h_b.mov", 15, frames=12, x=0, fit="fit", pid="HF"),
             B.pick("rot270_c.mov", 10, frames=8, fit="fit", pid="CF")]
    START = {"VF": 0, "HF": 8, "CF": 20}

    @classmethod
    def setUpClass(cls):
        edits = C.TMP_DIR.parent / "fit-edits.json"
        E.save(B.PROJ, B.JAN, {"picks": [dict(p) for p in cls.PICKS]}, edits)
        cls.out, cls.means, cls.luma = {}, {}, {}
        try:
            for bg in ("blur", "black"):
                B.set_video(fitBackground=bg)
                cls.out[bg] = C.TMP_DIR.parent / f"fit-{bg}.mp4"
                job = B.render_month(B.JAN, edits_file=edits, out=cls.out[bg])
                assert job.status()["state"] == "done", job.status()["message"]
                cls.luma[bg] = M.luma_frames(cls.out[bg], [4, 14, 24])
        finally:
            B.set_video(fitBackground="blur")

    def test_format_and_frames(self):
        """The same file format; every frame is the source frame it should be, read off the picture itself. The codes
        reach past the RGB gamut, so they are exact only if nothing in the fit chain went through RGB."""
        for bg, out in self.out.items():
            self.assertEqual(M.video_format(out), FORMAT)
            got = [FX.uv_code(u, v) for _, u, v in M.frame_means(out, region=self.INSIDE)]
            want = [c for p in self.PICKS for c in FX.pick_codes(fx[p["source"]], p["inFrame"], p["frames"])]
            self.assertEqual([c for c, _ in got], want, bg)
            self.assertLess(max(d for _, d in got), 2.0, f"{bg}: colours between two frame codes")

    def test_the_picture_is_whole_and_sits_at_the_fit_rectangle(self):
        """The zigzag gives the whole 1920x1080 frame, from its first pixel to its last, inside the rectangle worked
        out by hand; four output pixels lower it does not fit."""
        self.assertEqual(media.fit_rect(1920, 1080, 2160, 3840), (2160, 1216, 0, 1312))
        for bg in ("blur", "black"):
            img = self.luma[bg][14]
            for e in M.measure_crop(img.crop(self.RECT), fx["h_b.mov"], (1920, 1080, 0, 0)):
                self.assertGreaterEqual(e["n"], 4, e)
                self.assertEqual((e["missing"], e["extra"]), (0, 0), e)
                self.assertLess(abs(e["shift"]), 0.34, f"{bg}: {e}")
                self.assertLess(e["worst"], 0.9, f"{bg}: {e}")
            l, t, r, b = self.RECT
            moved = M.measure_crop(img.crop((l, t + 4, r, b + 4)), fx["h_b.mov"], (1920, 1080, 0, 0))[1]
            self.assertGreater(abs(moved["shift"]), 2.0, f"{bg}: a rectangle 4 px lower must not fit ({moved})")

    def test_black_background_is_black_up_to_the_rectangle(self):
        """Everything brighter than black, the label left out, is exactly the rectangle; outside it is video black
        with neutral chroma."""
        box = M.bright_bbox(self.luma["black"][14], (0, 0, 2160, 3500), level=48)
        for got, want in zip(box, self.RECT):
            self.assertClose(got, want, 1, f"edge of the picture: {box}")
        means = M.frame_means(self.out["black"], region=self.OUTSIDE[0])[8:20] + M.frame_means(self.out["black"], region=self.OUTSIDE[1])[8:20]
        for y, u, v in means:
            self.assertClose(y, 16, 1.5, "luma of the black background")
            self.assertClose(u, 128, 1.5, "chroma of the black background")
            self.assertClose(v, 128, 1.5, "chroma of the black background")

    def test_blurred_background_is_the_same_frame_darkened_in_yuv(self):
        """The background carries the frame's own colour code, pulled towards neutral by the dimming factor (0.6) and
        nothing else: an RGB round trip would clip the saturated codes. Its luma is the pattern's mean, dimmed."""
        clip, p = fx["h_b.mov"], self.PICKS[1]
        want = FX.pick_codes(clip, p["inFrame"], p["frames"])
        for region in self.OUTSIDE:
            got = M.frame_means(self.out["blur"], region=region)[8:20]
            for k, ((y, u, v), code) in enumerate(zip(got, want)):
                cu, cv = FX.code_uv(code)
                self.assertClose(u, 128 + 0.6 * (cu - 128), 2.0, f"U of the background, frame {k}, region {region}")
                self.assertClose(v, 128 + 0.6 * (cv - 128), 2.0, f"V of the background, frame {k}, region {region}")
                self.assertClose(y, 16 + 0.6 * (FX.Y_BASE + FX.Z_HI - 16), 12, f"luma of the background, frame {k}")
        # it reaches the picture's edge: no black bar between the two
        rows = M.profiles(self.luma["blur"][14], row_band=(900, 2100))[1]
        self.assertGreater(min(rows[1250:1310] + rows[2530:2590]), 40)

    def test_a_frame_of_the_outputs_shape_fills_it_and_its_crop_is_ignored(self):
        """VF has a crop (zoom 2, a corner) and CF is rotated: shown whole, both are the entire 1080x1920 frame."""
        for bg in ("blur", "black"):
            for frame, name in ((4, "v_a.mov"), (24, "rot270_c.mov")):
                for e in M.measure_crop(self.luma[bg][frame], fx[name], (1080, 1920, 0, 0)):
                    self.assertEqual((e["missing"], e["extra"]), (0, 0), e)
                    self.assertLess(abs(e["shift"]), 0.34, f"{bg} {name}: {e}")

    def test_the_label_is_drawn_over_the_background(self):
        for bg in ("blur", "black"):
            self.assertEqual(M.bright_bbox(self.luma[bg][14], (0, 3400, 600, 3840)), M.JAN_LABEL_BOX, bg)


if __name__ == "__main__":
    unittest.main()


class T3Landscape(B.Case):
    def test_duplicate_landscape_framing_and_zero_recut(self):
        """A real 16:9 encode, with hand-calculated windows on both source axes and rotation.
        The second render must use the same cuts, and switching back must find the portrait cuts."""
        from osad import project as P
        proj = P.duplicate(B.PROJ.id, None, "Landscape check")
        proj = P.update(proj.id, {"video": {"aspect": "16:9"}})
        cases = [
            (B.pick("h_b.mov", 0, frames=6, pid="wide"), (1920, 1080, 0, 0)),
            (B.pick("v_a.mov", 10, frames=6, y=0.251, pid="tall"), (1080, 608, 0, 330)),
            (B.pick("rot270_c.mov", 10, frames=6, zoom=2, x=0.3, y=0.6, pid="rot"), (540, 304, 162, 970)),
            (B.pick("h_b.mov", 20, frames=6, zoom=2, x=0.3, y=0.25, pid="zoom"), (960, 540, 288, 136)),
        ]
        doc = E.save(proj, B.JAN, {"customOrder": True, "picks": [{**p, "order": i} for i, (p, _) in enumerate(cases)]})
        snapshot = lambda: {p.name: p.stat().st_mtime_ns for p in C.SEGMENT_DIR.glob("*.mov")}
        before = snapshot()
        job = R.RenderJob(proj, B.JAN); job.run()
        after = snapshot()
        self.assertEqual(len(set(after) - set(before)), len(cases))
        self.assertEqual({k: after[k] for k in before}, before)
        out = R.month_file(proj, B.JAN)
        self.assertEqual(M.video_format(out), {**M.MONTH_FORMAT, "size": (3840, 2160)})
        frames = M.luma_frames(out, [i * 6 + 3 for i in range(len(cases))], size=(3840, 2160))
        for i, (p, box) in enumerate(cases):
            clip = get_clip(p["source"])
            self.assertEqual(media.crop_box(clip.upright_w, clip.upright_h, p["crop"], 16 / 9), box)
            img = frames[i * 6 + 3]
            for e in M.measure_crop(img, fx[p["source"]], box):
                self.assertGreaterEqual(e["n"], 2, (p["id"], e))
                self.assertEqual((e["missing"], e["extra"]), (0, 0), (p["id"], e))
                self.assertLess(abs(e["shift"]), 0.34, (p["id"], e))
                self.assertClose(e["scale"], 1, 0.004, (p["id"], e))
            # Mutation check: both axes must detect a deliberately wrong 2-pixel offset.
            w, h, x, y = box
            for e in M.measure_crop(img, fx[p["source"]], (w, h, x + 2, y + 2)):
                self.assertClose(e["shift"], 2, 0.34, (p["id"], e))
        job = R.RenderJob(proj, B.JAN); job.run()
        self.assertEqual(snapshot(), after, "the second landscape render cut or rewrote a segment")
        self.assertTrue(R.month_render_state(proj, B.JAN)["current"])
        # Same picks and quality, shared cache: aspect alone must change the month and segment keys.
        for p in doc["picks"]:
            clip = get_clip(p["source"])
            self.assertNotEqual(R.segment_key(p, "Jan", clip, proj.fmt),
                                R.segment_key(p, "Jan", clip, B.PROJ.fmt))
        proj = P.update(proj.id, {"video": {"aspect": "9:16"}})
        self.assertFalse(R.month_render_state(proj, B.JAN)["current"])
        # Restore the original duplicate's picks: these were all cut by the portrait suite already.
        E.save(proj, B.JAN, E.load(B.PROJ, B.JAN))
        job = R.RenderJob(proj, B.JAN); job.run()
        self.assertEqual(snapshot(), after, "the portrait duplicate should reuse the original's cuts")

    def test_label_positions_measured_in_a_render(self):
        """The label's white box in a cut, for each position, against the design's rules and against the picture
        the browser shows (the same file). And a cut with no label has no white in it at all."""
        from PIL import Image
        from osad import project as P
        p = B.pick("v_a.mov", 10, frames=4, pid="lblpos")
        got = {}
        for pos in P.POSITIONS:
            fmt = B.fmt(label={**B.PROJ.label, "position": pos, "size": 150})
            img = M.luma_frames(R.render_segment(p, "Hx", fmt), [2])[2]
            box = got[pos] = M.bright_bbox(img, (0, 0, 2160, 3840))
            self.assertIsNotNone(box, pos)
            png = Image.open(media.label_png("Hx", fmt.label, fmt.size)).getchannel("A").point(lambda v: 255 if v > 128 else 0).getbbox()
            for g, w in zip(box, png):
                self.assertClose(g, w, 3, f"{pos}: rendered {box}, drawn {png}")
        for pos, (l, t, r, b) in got.items():
            self.assertClose(b if pos.startswith("bottom") else t, 3740 if pos.startswith("bottom") else 100, 3, f"{pos}: {got[pos]}")
            if pos.endswith("right"):
                self.assertClose(r, 2160 - 62, 3, pos)
            elif pos.endswith("center"):
                self.assertClose(l + r, 2160, 5, pos)
            else:
                self.assertTrue(62 - 3 <= l <= 62 + 20, f"{pos}: {got[pos]}")
        self.assertEqual(len({(b[2] - b[0], b[3] - b[1]) for b in got.values()}), 1, f"the same letters in every position: {got}")
        bare = M.luma_frames(R.render_segment(p, "", B.PROJ.fmt), [2])[2]
        self.assertIsNone(M.bright_bbox(bare, (0, 0, 2160, 3840)), "a cut with no label has white in it")
        for e in M.measure_crop(bare, fx["v_a.mov"], (1080, 1920, 0, 0)):
            self.assertLess(abs(e["shift"]), 0.34, "the picture without a label overlay is the same picture")

    def test_a_label_for_each_day_in_a_month_render(self):
        """A project whose pattern has the day: each pick carries its own day's label, drawn where the picture says."""
        from PIL import Image
        from osad import catalog as K, project as P
        proj = P.create("daily", "Daily", B.JAN + "-01", B.JAN + "-31", show="all")
        proj = P.update(proj.id, {"video": {"label": {"pattern": "{d}", "position": "top-right"}}})
        picks = [B.pick("v_a.mov", 3, frames=4, pid="d1"), B.pick("h_b.mov", 3, frames=4, pid="d2")]
        E.save(proj, B.JAN, {"customOrder": True, "picks": [{**p, "order": i} for i, p in enumerate(picks)]})
        texts = [R.pick_label(proj, p) for p in picks]
        self.assertEqual(texts, [str(int(proj.day_of(K.get(p["source"]))[8:])) for p in picks])
        self.assertEqual(len(set(texts)), 2, "the two clips are from different days")
        job = R.RenderJob(proj, B.JAN); job.run()
        self.assertEqual(job.status()["state"], "done", job.status()["message"])
        frames = M.luma_frames(R.month_file(proj, B.JAN), [2, 6])
        for f, text in zip((2, 6), texts):
            png = Image.open(media.label_png(text, proj.label, proj.out_size())).getchannel("A").point(lambda v: 255 if v > 128 else 0).getbbox()
            box = M.bright_bbox(frames[f], (0, 0, 2160, 3840))
            for g, w in zip(box, png):
                self.assertClose(g, w, 3, f"label {text!r}: rendered {box}, drawn {png}")
            self.assertClose(box[2], 2160 - 62, 3, "top right")
        self.assertTrue(R.month_render_state(proj, B.JAN)["current"])
        self.assertFalse(R.month_render_state(P.update(proj.id, {"video": {"label": {"pattern": "{dd}"}}}), B.JAN)["current"])

    def test_queued_render_keeps_snapshot_and_is_stale_after_aspect_change(self):
        from osad import project as P
        proj = P.create('snapshot', 'Snapshot', B.JAN + '-01', B.JAN + '-31', show='all')
        E.save(proj, B.JAN, {'picks': [B.pick('v_a.mov', 3, frames=4)]})
        old_job = R.RenderJob(proj, B.JAN)  # queued before the settings change
        landscape = P.update(proj.id, {'video': {'aspect': '16:9'}})
        old_job.run()
        self.assertEqual(old_job.state, 'done')
        self.assertEqual(M.video_format(old_job.out)['size'], (2160, 3840))
        self.assertTrue(R.month_render_state(proj, B.JAN)['current'])
        self.assertFalse(R.month_render_state(landscape, B.JAN)['current'])
        new_job = R.RenderJob(landscape, B.JAN); new_job.run()
        self.assertEqual(M.video_format(new_job.out)['size'], (3840, 2160))
        self.assertTrue(R.month_render_state(landscape, B.JAN)['current'])
        self.assertFalse(R.month_render_state(proj, B.JAN)['current'])


class OutputSafety(B.Case):
    def test_clip_damaged_after_scan(self):
        from osad import longclips as LC

        proj = B.P.create("damaged", "Damaged", B.JAN + "-01", B.JAN + "-31")
        folder = C.DATA.parent / "damage"
        folder.mkdir()
        source = folder / "Étoile bleue.mp4"
        subprocess.run([C.FFMPEG, "-v", "error", "-f", "lavfi", "-i", "color=blue:s=128x192:d=1",
                        "-metadata", f"creation_time={B.JAN}-10T12:00:00Z", str(source)], check=True)
        folders = B.ST.folders()
        self.addCleanup(B.ST.update, {"folders": folders})
        B.ST.update({"folders": [*folders, str(folder)]})
        B.K.scan([proj])
        clip = get_clip(source.name)  # like opening it before its bytes change
        pick = B.pick(clip.name, 3, 7, pid="lc_bad")
        E.save(proj, B.JAN, {"picks": [pick]})
        LC.save(proj, {"clips": [pick]})
        source.write_bytes(b"broken")
        month, long = R.RenderJob(proj, B.JAN), LC.LongJob(proj, "lc_bad")
        month.run(quiet=True)
        long.run()
        for job in (month, long):
            with self.subTest(job=type(job).__name__):
                self.assertEqual(job.state, "error")
                self.assertIn(source.name, job.message)
        self.assertIn(str(source), [f["path"] for f in B.K.scan([proj])["failed"]])

    def test_join_with_quotes_and_newline_in_data_path(self):
        from unittest.mock import patch
        from osad import year
        proj = B.P.create("odd-path", "Odd path", B.JAN + "-01", B.JAN + "-31")
        E.save(proj, B.JAN, {"picks": [B.pick("v_a.mov", 0, 3), B.pick("v_a.mov", 9, 5)]})
        segments = C.DATA / "D'Artagnan\n2027" / "cache" / "segments"
        segments.mkdir(parents=True)
        with patch.object(C, "SEGMENT_DIR", segments):
            month = R.RenderJob(proj, B.JAN)
            month.run()
            self.assertEqual(R.probe_frames(month.out), 8)
            full = year.YearJob(proj, "export", 2160, None)
            full.run()
            self.assertEqual(full.state, "done", full.message)
            self.assertEqual(R.probe_frames(year.out_path(proj, 2160)), 8)

    def test_existing_custom_output_and_linked_month_are_never_overwritten(self):
        proj = B.P.create("safe", "Safe", B.JAN + "-01", B.JAN + "-31")
        E.save(proj, B.JAN, {"picks": [B.pick("v_a.mov", 0, 3)]})
        external = C.DATA.parent / "outside.mp4"
        managed = R.month_file(proj, B.JAN)
        for output in (external, None):
            with self.subTest(output=output):
                external.write_bytes(b"irreplaceable")
                if output is None:
                    managed.symlink_to(external)
                job = R.RenderJob(proj, B.JAN, out=output)
                job.run(quiet=True)
                self.assertEqual(external.read_bytes(), b"irreplaceable")
                self.assertEqual(job.state, "error")
        managed.unlink()
        R.RenderJob(proj, B.JAN).run()
        self.assertTrue(managed.is_file())
