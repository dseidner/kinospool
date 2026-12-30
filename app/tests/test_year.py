"""Year video (osad/year.py): play order with a skipped month and long clips at the start, after a month and at
the end; the music layout (trims, crossfade, start offset, fades) heard in the mix; export at 4K (video copied) and
720p (scaled). The music is two generated tones, so each track's level over time can be read out of the mix."""
from __future__ import annotations
import array, json, math, os, sys, wave

from . import base as B
from . import fixtures as FX
from . import measure as M
from osad import config as C, edits as E, longclips as LC, server as SV, year as Y

fx = B.FXS
AMP = 0.3
# sequence: long clip (12) | January (12 + 10 + 8, in filming order) | long clip (15) | March (10) | long clip (12)  = 79 frames
PARTS = [("long", "lc_start", "noaudio_f.mov", 0, 12), ("month", B.JAN, "v_a.mov", 10, 12), ("month", B.JAN, "noaudio_f.mov", 0, 10),
         ("month", B.JAN, "noaudio_f.mov", 30, 8), ("long", "lc_mid", "h_b.mov", 0, 15), ("month", B.MAR, "filetime_k.mp4", 5, 10),
         ("long", "lc_end", "v_a.mov", 50, 12)]
TOTAL = sum(p[4] for p in PARTS)
DOC = {"skip": [B.FEB, "1999-01"], "longClips": [{"id": "lc_end", "after": "end"}, {"id": "lc_start", "after": "start"},
                                                  {"id": "lc_mid", "after": B.JAN}, {"id": "lc_gone", "after": "end"},
                                                  {"id": "lc_nosuch", "after": "start"}],
       "music": [{"id": "m_a", "file": "Track A.wav", "in": 0.5, "out": 1.7, "gain": 0, "xfade": 0.4},
                 {"id": "m_b", "file": "Track B.wav", "in": 0.2, "out": 1.6, "gain": -3, "xfade": 3}],
       "musicStart": 0.3, "musicFadeIn": 0.2, "musicFadeOut": 0.5, "musicGain": -6, "clipGain": -2, "resolution": 2160}


class S:
    pass


def write_tone(path, seconds, hz_at):
    """A stereo WAV: a steady tone whose frequency at file time t is hz_at(t) (phase continuous)."""
    a, ph = array.array("h"), 0.0
    for i in range(int(seconds * 48000)):
        ph += 2 * math.pi * hz_at(i / 48000) / 48000
        v = int(round(32767 * AMP * math.sin(ph)))
        a.append(v)
        a.append(v)
    if sys.byteorder == "big":
        a.byteswap()
    with wave.open(str(path), "wb") as w:
        w.setnchannels(2)
        w.setsampwidth(2)
        w.setframerate(48000)
        w.writeframes(a.tobytes())


def setUpModule():
    B.setup_library("all")
    B.save_month(B.JAN, [B.pick(s, i, frames=n) for kind, m, s, i, n in PARTS if m == B.JAN])
    B.save_month(B.FEB, [B.pick("feb_j.mov", 0, frames=10)])
    B.save_month(B.MAR, [B.pick("filetime_k.mp4", 5, frames=10)])
    LC.save(B.PROJ, {"clips": [{"id": "lc_start", "name": "Opening", "source": "noaudio_f.mov", "inFrame": 0, "frames": 12, "fadeIn": 4},
                       {"id": "lc_mid", "name": "", "source": "h_b.mov", "inFrame": 0, "frames": 15},
                       {"id": "lc_end", "name": "Ending", "source": "v_a.mov", "inFrame": 50, "frames": 12},
                       {"id": "lc_unused", "name": "Not in the year", "source": "v_a.mov", "inFrame": 0, "frames": 5},
                       {"id": "lc_gone", "name": "Gone", "source": "ghost.mov", "inFrame": 0, "frames": 5}]})
    for name, f in (("Track A.wav", lambda t: 200 if t < 1.0 else 300), ("Track B.wav", lambda t: 400)):
        tmp = B.PROJ.music_dir / f".{name}.tmp"
        write_tone(tmp, 3.0, f)
        Y.add_music(B.PROJ, name, tmp)
    S.doc = Y.save(B.PROJ, DOC)
    S.view_before = Y.view(B.PROJ)
    S.jobs = []
    for what, res in (("months", 2160), ("export", 2160), ("export", 720)):
        j = Y.YearJob(B.PROJ, what, res, SV._start_month_render, SV._start_long_render)
        j.run()
        S.jobs.append(j.status())
    S.k4, S.p720 = Y.out_path(B.PROJ, 2160), Y.out_path(B.PROJ, 720)


def expected_codes():
    out = []
    for _, _, src, start, n in PARTS:
        out += FX.pick_codes(fx[src], start, n)
    return out


class T1Sequence(B.Case):
    def test_document_is_normalised(self):
        d = S.doc
        self.assertEqual(d["skip"], [B.FEB])                      # a month outside the year is dropped
        self.assertEqual(d["longClips"], [{"id": "lc_end", "after": "end"}, {"id": "lc_start", "after": "start"},
                                          {"id": "lc_mid", "after": B.JAN}, {"id": "lc_gone", "after": "end"},
                                          {"id": "lc_nosuch", "after": "start"}])
        self.assertEqual(d["music"], DOC["music"])
        self.assertEqual((d["format"], d["year"], d["resolution"]), ("osad-year/1", FX.YEAR, 2160))
        self.assertEqual(json.loads(B.PROJ.year_file.read_text())["music"], DOC["music"])
        self.assertEqual(B.PROJ.year_file.name, "year.json")

    def test_play_order_before_anything_is_rendered(self):
        v = S.view_before
        seq = [(it["kind"], it["id"], it["frames"], it["start"]) for it in v["sequence"]]
        self.assertEqual(seq, [("long", "lc_start", 12, 0), ("month", B.JAN, 30, 12), ("long", "lc_mid", 15, 42),
                               ("month", B.MAR, 10, 57), ("long", "lc_end", 12, 67)])
        self.assertEqual(v["totalFrames"], TOTAL)
        self.assertEqual([it["label"] for it in v["sequence"]], ["Opening", "Jan", "Long clip", "Mar", "Ending"])
        self.assertTrue(all(not it["render"]["current"] for it in v["sequence"]))
        months = {m["month"]: m for m in v["months"]}
        self.assertEqual(len(months), 12)
        self.assertEqual((months[B.JAN]["picks"], months[B.JAN]["frames"], months[B.FEB]["picks"], months[f"{FX.YEAR}-04"]["picks"]), (3, 30, 1, 0))
        self.assertEqual([(s["source"], s["frame"], s["frames"]) for s in months[B.JAN]["stills"]],   # what the timeline's block shows: every pick, in play order
                         [(src, start, n) for kind, m, src, start, n in PARTS if m == B.JAN])
        self.assertEqual(months[f"{FX.YEAR}-04"]["stills"], [])
        self.assertTrue(all(set(s) == {"id", "source", "frame", "frames", "x", "y"} for s in months[B.JAN]["stills"]))
        self.assertEqual({c["id"]: c["available"] for c in v["longClips"]},
                         {"lc_start": True, "lc_mid": True, "lc_end": True, "lc_unused": True, "lc_gone": False})
        self.assertEqual([(e["name"], e["width"], e["height"], e["exists"]) for e in v["exports"]],
                         [("720p", 720, 1280, False), ("1080p", 1080, 1920, False), ("4k", 2160, 3840, False)])
        self.assertEqual([m["file"] for m in v["musicFiles"]], ["Track A.wav", "Track B.wav"])
        self.assertEqual((v["year"], v["fps"], v["width"], v["height"]), (FX.YEAR, 30, 2160, 3840))

    def test_jobs(self):
        months, k4, p720 = S.jobs
        self.assertEqual((months["state"], months["message"]), ("done", "Rendered 5 of the video's parts"))
        self.assertEqual((k4["state"], k4["message"]), ("done", "2 months, 3 s, 2160×3840, 2 music tracks"))
        self.assertEqual((p720["state"], p720["message"]), ("done", "2 months, 3 s, 720×1280, 2 music tracks"))
        self.assertEqual((S.k4, S.p720), (B.PROJ.renders_dir / "full-4k.mp4", B.PROJ.renders_dir / "full-720p.mp4"))   # no year, no name
        self.assertEqual(sorted(p.name for p in B.PROJ.renders_dir.glob("*year*")), [])

    def test_only_what_is_in_the_year_was_rendered(self):
        self.assertTrue((B.PROJ.renders_dir / f"{B.JAN}.mp4").exists())
        self.assertTrue((B.PROJ.renders_dir / f"{B.MAR}.mp4").exists())
        self.assertFalse((B.PROJ.renders_dir / f"{B.FEB}.mp4").exists(), "a skipped month was rendered")
        self.assertEqual(sorted(p.name for p in B.PROJ.clips_dir.glob("*.mp4")), ["lc_end.mp4", "lc_mid.mp4", "lc_start.mp4"])
        self.assertEqual(sorted(SV.long_jobs), [(B.PID, "lc_end"), (B.PID, "lc_mid"), (B.PID, "lc_start")])
        v = Y.view(B.PROJ)
        self.assertTrue(all(it["render"]["current"] for it in v["sequence"]))

    def test_layout_of_the_music(self):
        got = Y.music_layout(B.PROJ, S.doc, TOTAL / 30)
        want = [{"id": "m_a", "file": "Track A.wav", "start": 0.3, "len": 1.2, "full": 1.2, "src": 0.5, "fin": 0.2, "fout": 0.4, "gain": 0},
                {"id": "m_b", "file": "Track B.wav", "start": 1.1, "len": 1.4, "full": 1.4, "src": 0.2, "fin": 0.4, "fout": 0.5, "gain": -3}]
        self.assertEqual(len(got), 2)
        for g, w in zip(got, want):
            for k, v in w.items():
                if isinstance(v, str):
                    self.assertEqual(g[k], v)
                else:
                    self.assertClose(g[k], v, 1e-9, k)


class T2Export4K(B.Case):
    @classmethod
    def setUpClass(cls):
        cls.means = M.frame_means(S.k4)
        cls.left = M.pcm(S.k4)[0::2]

    def test_format_frames_and_length(self):
        self.assertEqual(M.video_format(S.k4), M.MONTH_FORMAT)
        pts = M.video_pts(S.k4)
        self.assertEqual(len(pts), TOTAL)
        self.assertTrue(M.is_cfr30(pts))
        self.assertEqual(len(self.left), 1600 * TOTAL)
        self.assertEqual(M.probe(S.k4)["format"]["tags"].get("title"), B.PROJ.name)   # the project's name alone

    def test_every_frame_in_order(self):
        want = expected_codes()
        got = [FX.uv_code(u, v) for _, u, v in self.means]
        self.assertEqual([c for c, _ in got[4:]], want[4:])          # the first 4 frames are the opening clip's fade in
        self.assertLess(max(d for _, d in got[4:]), 2.0)
        self.assertClose(self.means[0][0], 16, 1.0, "the opening long clip does not start from black")

    def test_sidecar_and_state(self):
        side = json.loads(S.k4.with_suffix(".json").read_text())
        v = Y.view(B.PROJ)
        self.assertEqual(side, {"key": Y.export_key(B.PROJ, S.doc, v["sequence"], 2160), "frames": TOTAL,
                                "parts": ["Opening", "Jan", "Long clip", "Mar", "Ending"], "music": ["Track A.wav", "Track B.wav"]})
        ex = {e["resolution"]: e for e in v["exports"]}
        self.assertEqual((ex[2160]["current"], ex[720]["current"], ex[1080]["exists"]), (True, True, False))
        changed = {**S.doc, "musicGain": -7}
        self.assertEqual(Y.export_state(B.PROJ, changed, v["sequence"], 2160)["current"], False)
        self.assertEqual(Y.export_state(B.PROJ, {**S.doc, "skip": []}, Y.sequence(B.PROJ, {**S.doc, "skip": []}), 2160)["current"], False)

    def level(self, t, hz, win=0.04):
        a = int(round((t - win / 2) * 48000))
        return M.tone(self.left[a:a + int(win * 48000)], hz) / (32767 * AMP)

    def test_music_in_the_mix(self):
        """Track A: file 0.5..1.7 s placed at 0.3 s, fades in over 0.2 s, crossfades into B over 0.4 s from 1.1 s.
        Track B: file 0.2..1.6 s at -3 dB from 1.1 s, fades out over its last 0.5 s and with the end of the video
        (last 0.5 s). Everything at musicGain -6 dB. Fades are quarter-sine. Track A's tone changes at file time
        1.0 s, which must be heard at 0.3 + (1.0 - 0.5) = 0.8 s: that pins the trim and the start offset."""
        g = 10 ** (-6 / 20)
        gb = g * 10 ** (-3 / 20)
        q = lambda x: math.sin(math.pi / 2 * x)
        total = TOTAL / 30
        want = [  # time, Hz, level relative to the file's own
            (0.15, 200, 0), (0.40, 200, g * q(0.5)), (0.62, 200, g), (0.70, 300, 0), (0.90, 200, 0), (0.95, 300, g),
            (1.30, 300, g * q(0.5)), (1.30, 400, gb * q(0.5)), (1.40, 300, g * q(0.25)), (1.60, 300, 0),
            (1.80, 400, gb), (2.30, 400, gb * q(1 - (2.30 - 2.0) / 0.5) * q(1 - (2.30 - (total - 0.5)) / 0.5)),
            (2.56, 400, 0)]
        for t, hz, w in want:
            self.assertClose(self.level(t, hz), w, 0.035, f"{hz} Hz at {t} s")
        # the change of tone, to within 10 ms
        a200 = [self.level(0.8 + d, 200, 0.02) for d in (-0.02, 0.02)]
        a300 = [self.level(0.8 + d, 300, 0.02) for d in (-0.02, 0.02)]
        self.assertGreater(a200[0], 3 * a300[0])
        self.assertGreater(a300[1], 3 * a200[1])

    def test_clip_sound_in_the_mix(self):
        """The clips' own sound is under the music at clipGain (-2 dB), aligned to the picture."""
        g = 10 ** (-2 / 20)
        for start_frame, src, in_frame, n in ((12, "v_a.mov", 10, 12), (67, "v_a.mov", 50, 12), (42, "h_b.mov", 0, 15)):
            off = fx[src]["audio_offset"]
            for k in (2, n // 2, n - 2):
                a = (start_frame + k) * 1600
                hz = FX.tone_hz(in_frame + k, off)
                got = M.tone(self.left[a + 200:a + 1400], hz) / (32767 * FX.AMP_L)
                self.assertClose(got, g, 0.06, f"{src} frame {in_frame + k} ({hz} Hz) at output frame {start_frame + k}")
                wrong = M.tone(self.left[a + 200:a + 1400], FX.tone_hz(in_frame + k + 3, off)) / (32767 * FX.AMP_L)
                self.assertLess(wrong, 0.25, "the neighbouring frames' tone is there instead")
        self.assertLess(M.rms(self.left[100:14000]), 60, "silent clip, music not started: should be silence")


class T3Export720(B.Case):
    def test_scaled_export(self):
        f = M.video_format(S.p720)
        want = {**M.MONTH_FORMAT, "size": (720, 1280)}
        self.assertEqual(f, want)
        pts = M.video_pts(S.p720)
        self.assertEqual(len(pts), TOTAL)
        self.assertTrue(M.is_cfr30(pts))
        self.assertEqual(len(M.pcm(S.p720)), 2 * 1600 * TOTAL)
        got = [FX.uv_code(u, v) for _, u, v in M.frame_means(S.p720, size=(720, 1280))]
        self.assertEqual([c for c, _ in got[4:]], expected_codes()[4:])
        self.assertLess(max(d for _, d in got[4:]), 2.0)

    def test_scaled_picture_is_the_whole_picture(self):
        """Frame 18 (the v_a pick, uncropped): the position pattern fills the 720x1280 frame exactly, and the label
        is at a third of its 4K place."""
        img = M.luma_frames(S.p720, [18], size=(720, 1280))[18]
        for e in M.measure_crop(img, fx["v_a.mov"], (1080, 1920, 0, 0)):
            self.assertGreaterEqual(e["n"], 6, e)
            self.assertEqual((e["missing"], e["extra"]), (0, 0), e)
            self.assertLess(abs(e["shift"]), 0.5, e)
        box = M.bright_bbox(img, (0, 0, 720, 1280))
        for got, want in zip(box, M.JAN_LABEL_BOX):
            self.assertClose(got, want / 3, 2.5, f"label box {box}")

    def test_same_sound_as_the_4k_export(self):
        a, b = M.pcm(S.k4)[0::2], M.pcm(S.p720)[0::2]
        lag, corr = M.best_lag(a[30000:50000], b[30000:50000], 16)
        self.assertEqual(lag, 0)
        self.assertGreater(corr, 0.995)


class T4Requests(B.Case):
    def test_start_rejects_bad_requests(self):
        for what, res in (("everything", 2160), ("export", 1440)):
            with self.assertRaises(ValueError):
                Y.start(B.PROJ, what, res, SV._start_month_render, SV._start_long_render)

    def test_nothing_to_join_is_an_error(self):
        E.save(B.PROJ, B.JAN, {"picks": []})
        try:
            self.assertEqual(Y.sequence(B.PROJ, {**S.doc, "skip": [B.FEB, B.MAR], "longClips": []}), [])
        finally:
            B.save_month(B.JAN, [B.pick(s, i, frames=n) for kind, m, s, i, n in PARTS if m == B.JAN])


class T4Landscape(B.Case):
    def test_landscape_year_exports_at_both_resolutions(self):
        from osad import project as P
        proj = P.create("wide-year", "Wide year", f"{FX.YEAR}-01-01", f"{FX.YEAR}-12-31", show="all")
        proj = P.update(proj.id, {"video": {"aspect": "16:9"}})
        E.save(proj, B.JAN, {"picks": [B.pick("h_b.mov", 0, frames=6)]})
        lc = LC.save(proj, {"clips": [{"id": "lc_wide", "source": "v_a.mov", "frames": 6, "crop": {"x": 0.5, "y": 0.251, "zoom": 1}}]})["clips"][0]
        doc = Y.save(proj, {"longClips": [{"id": lc["id"], "after": B.JAN}], "music": []})
        for res, size in ((2160, (3840, 2160)), (720, (1280, 720))):
            job = Y.YearJob(proj, "export", res, SV._start_month_render, SV._start_long_render)
            job.run()
            self.assertEqual(job.state, "done", job.message)
            out = Y.out_path(proj, res)
            self.assertEqual(M.video_format(out), {**M.MONTH_FORMAT, "size": size})
            self.assertEqual(len(M.video_pts(out)), 12)
            frames = M.luma_frames(out, [3, 9], size=size)
            for n, source, box in ((3, "h_b.mov", (1920, 1080, 0, 0)), (9, "v_a.mov", (1080, 608, 0, 330))):
                for e in M.measure_crop(frames[n], fx[source], box):
                    self.assertGreaterEqual(e["n"], 2, e)
                    self.assertEqual((e["missing"], e["extra"]), (0, 0), e)
                    self.assertLess(abs(e["shift"]), 0.8, e)
            self.assertTrue(Y.export_state(proj, doc, Y.sequence(proj, doc), res)["current"])
        before = {p.name: p.stat().st_mtime_ns for p in C.SEGMENT_DIR.glob('*.mov')}
        job = Y.YearJob(proj, "export", 2160, SV._start_month_render, SV._start_long_render); job.run()
        self.assertEqual(job.state, "done", job.message)
        self.assertEqual({p.name: p.stat().st_mtime_ns for p in C.SEGMENT_DIR.glob('*.mov')}, before)
        self.assertEqual([Y.out_size(proj, r) for r in (720, 1080, 2160)], [(1280, 720), (1920, 1080), (3840, 2160)])
        portrait = P.update(proj.id, {"video": {"aspect": "9:16"}})
        self.assertFalse(Y.export_state(portrait, doc, Y.sequence(portrait, doc), 2160)["current"])


class T5OldNames(B.Case):
    """An export from before the files were called full-<size>.mp4 (renders/<year>-year-<size>.mp4) is taken over the
    first time the export is looked at: renamed with its sidecar, and still current."""

    def state(self, res=720):
        v = Y.view(B.PROJ)
        return {e["resolution"]: e for e in v["exports"]}[res]

    def test_an_old_export_is_renamed_and_stays_current(self):
        rd = B.PROJ.renders_dir
        new, side = S.p720, S.p720.with_suffix(".json")
        before, key, data = self.state(), side.read_text(), new.stat().st_size
        self.assertEqual((before["exists"], before["current"], before["file"]), (True, True, "full-720p.mp4"))
        old = rd / f"{FX.YEAR}-year-720p.mp4"
        try:
            # as an older version left it: the export and its sidecar under the old name
            new.rename(old); side.rename(old.with_suffix(".json"))
            self.assertEqual(Y.out_path(B.PROJ, 720), new)                       # looking the path up moves nothing
            self.assertTrue(old.exists() and not new.exists())
            now = self.state()
            self.assertEqual({**now, "mtime": 0}, {**before, "mtime": 0})
            self.assertEqual((old.exists(), old.with_suffix(".json").exists(), new.stat().st_size, side.read_text()), (False, False, data, key))
            # an old file with no sidecar: taken over, and not current (a sidecar left from something else is not believed)
            new.rename(old)
            now = self.state()
            self.assertEqual((now["exists"], now["current"], old.exists(), new.exists(), side.exists()), (True, False, False, True, False))
            side.write_text(key)
            self.assertTrue(self.state()["current"])
            # the new name is there already: an old file beside it is left alone
            old.write_bytes(b"an older export")
            old.with_suffix(".json").write_text("{}")
            self.assertTrue(self.state()["current"])
            self.assertEqual((old.read_bytes(), old.with_suffix(".json").read_text(), new.stat().st_size, side.read_text()), (b"an older export", "{}", data, key))
            # two old files of one size (the range was moved between exports): the newer is taken, the other stays
            other = rd / f"{FX.YEAR - 1}-year-720p.mp4"
            old.unlink(); old.with_suffix(".json").unlink()
            new.rename(old); side.rename(old.with_suffix(".json"))
            other.write_bytes(b"older still")
            os.utime(other, (1, 1))
            self.assertTrue(self.state()["current"])
            self.assertEqual((other.read_bytes(), old.exists(), new.stat().st_size), (b"older still", False, data))
            other.unlink()
            # the video cannot be renamed: the old pair is left exactly as it was (its sidecar too), the export counts
            # as not made, and the next look takes it over
            new.rename(old); side.rename(old.with_suffix(".json"))
            from unittest import mock
            with mock.patch.object(Y.os, "replace", side_effect=PermissionError(13, "locked")):
                now = self.state()
            self.assertEqual((now["exists"], now["current"]), (False, False))
            self.assertEqual((old.stat().st_size, old.with_suffix(".json").read_text(), new.exists(), side.exists()), (data, key, False, False))
            self.assertTrue(self.state()["current"])
            self.assertEqual((old.exists(), old.with_suffix(".json").exists(), new.stat().st_size, side.read_text()), (False, False, data, key))
            # the other sizes were not touched, and the 4K export is where it was
            self.assertEqual((S.k4.exists(), self.state(2160)["current"], self.state(1080)["exists"]), (True, True, False))
        finally:
            for p in rd.glob("*-year-*"):
                p.unlink()
        self.assertTrue(new.exists() and side.exists())

    def test_the_export_job_takes_over_an_old_file_before_replacing_it(self):
        """Exporting again does not leave the old file beside the new one."""
        rd = B.PROJ.renders_dir
        old = rd / f"{FX.YEAR}-year-720p.mp4"
        S.p720.rename(old); S.p720.with_suffix(".json").rename(old.with_suffix(".json"))
        j = Y.YearJob(B.PROJ, "export", 720, SV._start_month_render, SV._start_long_render)
        j.run()
        self.assertEqual(j.status()["state"], "done", j.message)
        self.assertEqual(sorted(p.name for p in rd.glob("*720p*")), ["full-720p.json", "full-720p.mp4"])
        self.assertTrue(self.state()["current"])


class SidecarSafety(B.Case):
    def test_legacy_adoption_never_writes_through_a_link(self):
        proj = B.P.create("safe", "Safe", B.JAN + "-01", B.JAN + "-31")
        new = Y.out_path(proj, 720)
        old = proj.renders_dir / "2031-year-720p.mp4"
        source = C.DATA.parent / "original.mov"
        for kind in ("symlink_to", "hardlink_to"):
            with self.subTest(kind=kind):
                source.write_bytes(b"original")
                old.write_bytes(b"export")
                old.with_suffix(".json").write_text("{}")
                getattr(new.with_suffix(".json"), kind)(source)
                Y.export_file(proj, 720)
                self.assertEqual(source.read_bytes(), b"original")
                self.assertEqual(new.read_bytes(), b"export")
                self.assertEqual(new.with_suffix(".json").read_text(), "{}")
                new.unlink()
                new.with_suffix(".json").unlink()


class EmptyExport(B.Case):
    def test_no_available_source(self):
        proj = B.P.create("absent", "Absent", B.JAN + "-01", B.JAN + "-31")
        E.save(proj, B.JAN, {"picks": [B.pick("lost.mov", 0)]})
        LC.save(proj, {"clips": [B.pick("absent.mp4", 0, pid="lc_lost")]})
        for skip, expected in [([], "lost.mov"), ([B.JAN], "absent.mp4")]:
            Y.save(proj, {"skip": skip, "longClips": [{"id": "lc_lost", "after": "end"}]})
            job = Y.YearJob(proj, "export", 720, SV._start_month_render)
            job.run()
            self.assertEqual(job.state, "error")
            self.assertIn(expected, job.message)
