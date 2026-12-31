"""Segment cache: a re-render reuses every cut whose source, start, length, crop, gain, label and render quality
are unchanged, and cuts again exactly the ones that changed (render.segment_key / month_key / render_version)."""
from __future__ import annotations
import dataclasses, json
from pathlib import Path
from unittest.mock import patch

from . import base as B
from . import measure as M
from osad import config as C, edits as E, media as V, project as P, render as R
from osad.library import get_clip


def segments() -> dict:
    return {p.name: p.stat().st_mtime_ns for p in C.SEGMENT_DIR.glob("*.mov")}


def setUpModule():
    B.setup_library("all")
    B.save_month(B.JAN, [B.pick("v_a.mov", 3, frames=6, pid="a"), B.pick("h_b.mov", 9, frames=6, x=0.3, pid="b"),
                         B.pick("noaudio_f.mov", 0, frames=5, pid="c"), B.pick("fps24_h.mov", 12, frames=6, pid="d")])


class Cache(B.Case):
    def render(self, new: int, why: str):
        """Render January; exactly `new` segments must have been cut, and no existing one rewritten."""
        before = segments()
        job = B.render_month(B.JAN)
        self.assertEqual(job.status()["state"], "done")
        after = segments()
        self.assertEqual({k: v for k, v in after.items() if k in before}, before, f"{why}: an existing segment was rewritten or removed")
        self.assertEqual(len(after) - len(before), new, f"{why}: {len(after) - len(before)} new segments, expected {new}")

    def edit(self, pid: str, **change):
        doc = E.load(B.PROJ, B.JAN)
        for p in doc["picks"]:
            if p["id"] == pid:
                for k, v in change.items():
                    if k in ("x", "y", "zoom"):
                        p["crop"][k] = v
                    elif v is None:
                        p.pop(k, None)
                    else:
                        p[k] = v
        E.save(B.PROJ, B.JAN, doc)

    def test_01_first_render_cuts_every_pick(self):
        self.render(4, "first render")
        self.assertEqual(len(M.video_pts(B.PROJ.renders_dir / f"{B.JAN}.mp4")), 23)
        self.assertEqual(list(C.TMP_DIR.glob("*.mov")) + list(C.TMP_DIR.glob("concat_*")), [], "temporary files left behind")

    def test_02_unchanged_picks_are_reused(self):
        self.render(0, "same edit list")

    def test_03_note_and_order_do_not_recut(self):
        self.edit("a", note="hello")
        doc = E.load(B.PROJ, B.JAN)
        doc["customOrder"] = True
        for p in doc["picks"]:
            p["order"] = 10 - p["order"]
        E.save(B.PROJ, B.JAN, doc)
        self.render(0, "note, order")
        self.assertEqual(R.month_render_state(B.PROJ, B.JAN)["current"], True)

    def test_04_a_changed_crop_recuts_only_that_pick(self):
        self.edit("b", x=0.31)
        self.assertEqual(R.month_render_state(B.PROJ, B.JAN)["current"], False, "the month file no longer matches its picks")
        self.render(1, "crop x of one pick")
        self.edit("b", zoom=1.2)
        self.render(1, "zoom of one pick")
        self.edit("b", zoom=1.0)
        self.render(0, "back to a crop already cut")

    def test_05_gain(self):
        self.edit("a", gain=0.04)            # rounds to 0.0 dB: the same cut
        self.render(0, "gain below 0.05 dB")
        self.edit("a", gain=3)
        self.render(1, "gain 3 dB")
        self.edit("c", gain=3)               # gain cannot change pixels or sound for a silent clip
        self.render(0, "gain on a silent clip")

    def test_06_start_and_length(self):
        self.edit("d", inFrame=13)
        self.render(1, "start frame")
        self.edit("d", frames=7)
        self.render(1, "length")
        self.assertEqual(len(M.video_pts(B.PROJ.renders_dir / f"{B.JAN}.mp4")), 24)

    def test_07_quality_recuts_everything_and_back_reuses(self):
        self.assertEqual(R.render_version(B.PROJ.render_quality), "r5-vt-q80")
        B.set_video(renderQuality=75)
        try:
            self.assertEqual(R.render_version(B.PROJ.render_quality), "r5-vt-q75")
            self.assertEqual(R.month_render_state(B.PROJ, B.JAN)["current"], False)
            self.render(4, "render quality 75")
            self.assertEqual(R.month_render_state(B.PROJ, B.JAN)["current"], True)
        finally:
            B.set_video(renderQuality=80)
        self.render(0, "render quality back to 80")

    def test_07b_target_and_new_pick_length_recut_nothing(self):
        """picksPerDay and video.defaultFrames are not part of any key: changing either leaves every segment, the
        month's key and its render as they are."""
        picks = E.load(B.PROJ, B.JAN)["picks"]
        key = R.month_key(B.PROJ, picks)
        self.assertTrue(R.month_render_state(B.PROJ, B.JAN)["current"])
        was = (B.PROJ.picks_per_day, B.PROJ.default_frames)
        try:
            for change in ({"picksPerDay": 0}, {"picksPerDay": 3}, {"video": {"defaultFrames": 90}}, {"picksPerDay": 5, "video": {"defaultFrames": 15}}):
                B.PROJ = P.update(B.PID, change)
                B.PROJECTS[:] = [B.PROJ]
                self.assertEqual((R.month_key(B.PROJ, picks), R.month_render_state(B.PROJ, B.JAN)["current"]), (key, True), change)
                self.assertEqual(E.load(B.PROJ, B.JAN)["picks"], picks, "saved picks keep their own length")
                self.render(0, str(change))
        finally:
            B.PROJ = P.update(B.PID, {"picksPerDay": was[0], "video": {"defaultFrames": was[1]}})
            B.PROJECTS[:] = [B.PROJ]

    def test_08_keys(self):
        picks = E.load(B.PROJ, B.JAN)["picks"]
        p = picks[0]
        clip = get_clip(p["source"])
        k = R.segment_key(p, "Jan", clip, B.PROJ.fmt)
        self.assertEqual(len(k), 20)
        self.assertTrue((C.SEGMENT_DIR / f"{k}.mov").exists(), "the segment file is named by its key")
        self.assertEqual(R.segment_key({**p, "id": "x", "note": "n", "order": 9, "in": 99}, "Jan", clip, B.PROJ.fmt), k)
        self.assertNotEqual(R.segment_key(p, "Feb", clip, B.PROJ.fmt), k, "label")
        # the label is in the key as what it reads and how it looks; with no label the look is not in it
        self.assertEqual(R.segment_key(p, "Jan", clip, B.fmt(label={**B.PROJ.label, "pattern": "{d}"})), k, "the pattern is not the look: the text is keyed")
        off = R.segment_key(p, "", clip, B.PROJ.fmt)
        self.assertNotEqual(off, k)
        for change in ({"position": "top-right"}, {"size": 180}, {"color": "#ff0000"}, {"shadow": True}, {"outline": True}):
            self.assertNotEqual(R.segment_key(p, "Jan", clip, B.fmt(label={**B.PROJ.label, **change})), k, change)
            self.assertEqual(R.segment_key(p, "", clip, B.fmt(label={**B.PROJ.label, **change})), off, f"no label: {change} changes nothing")
        self.assertNotEqual(R.segment_key(p, "Jan", clip, B.fmt(quality=75)), k, "quality")
        self.assertEqual(R.segment_key(p, "Jan", clip, B.fmt(quality=80)), k)
        self.assertNotEqual(R.segment_key(p, "Jan", dataclasses.replace(clip, mtime=clip.mtime + 1), B.PROJ.fmt), k, "source file changed")
        self.assertNotEqual(R.segment_key({**p, "crop": {**p["crop"], "y": 0.51}}, "Jan", clip, B.PROJ.fmt), k)
        self.assertEqual(R.segment_key({**p, "gain": 0}, "Jan", clip, B.PROJ.fmt), R.segment_key({k2: v for k2, v in p.items() if k2 != "gain"}, "Jan", clip, B.PROJ.fmt),
                         "no gain and gain 0 are the same cut")
        # fit mode: a cropped cut's key says nothing of it, so the fit background never re-cuts a cropped pick;
        # a cut shown whole is keyed by the background and not by the crop it keeps
        self.assertEqual(R.segment_key(p, "Jan", clip, B.fmt(fit_bg="black")), k)
        self.assertEqual(R.segment_key({**p, "fit": "crop"}, "Jan", clip, B.PROJ.fmt), k)
        whole = R.segment_key({**p, "fit": "fit"}, "Jan", clip, B.PROJ.fmt)
        self.assertNotEqual(whole, k)
        self.assertNotEqual(R.segment_key({**p, "fit": "fit"}, "Jan", clip, B.fmt(fit_bg="black")), whole)
        self.assertEqual(R.segment_key({**p, "fit": "fit", "crop": {"x": 0, "y": 1, "zoom": 3}}, "Jan", clip, B.PROJ.fmt), whole)
        # smoothing (video.smoothLive) is in the key of the Live Photos it applies to, and of nothing else
        on, live = B.fmt(smooth_live=True), dataclasses.replace(clip, live=True)
        self.assertEqual(R.segment_key(p, "Jan", clip, on), k, "not a Live Photo")
        self.assertEqual(R.segment_key(p, "Jan", live, B.PROJ.fmt), k, "the setting is off")
        self.assertNotEqual(R.segment_key(p, "Jan", live, on), k)
        self.assertEqual(R.segment_key({**p, "smooth": "off"}, "Jan", live, on), k, "a pick that opted out is the cut it was before")
        wide = dataclasses.replace(live, stored_w=live.stored_h, stored_h=live.stored_w)
        self.assertGreater(live.stored_h, live.stored_w)
        self.assertNotEqual(R.segment_key(p, "Jan", live, on), R.segment_key(p, "Jan", wide, on),
                            "a smoothed cut of tall frames is not one from when its made-up frames were dark")
        mk = R.month_key(B.PROJ, picks)
        self.assertEqual(R.month_key(B.PROJ, [{**q, "id": "z"} for q in picks]), mk)
        self.assertNotEqual(R.month_key(B.PROJ, picks[::-1]), mk, "order is part of the month")
        self.assertNotEqual(R.month_key(B.PROJ, picks[:-1]), mk)
        self.assertNotEqual(R.month_key(dataclasses.replace(B.PROJ, render_quality=75), picks), mk)

    def test_09_render_state(self):
        st = R.month_render_state(B.PROJ, B.JAN)
        self.assertEqual((st["exists"], st["current"], st["frames"]), (True, True, 24))
        side = B.PROJ.renders_dir / f"{B.JAN}.json"
        self.assertEqual(json.loads(side.read_text()), {"key": R.month_key(B.PROJ, E.load(B.PROJ, B.JAN)["picks"]), "frames": 24})
        side.unlink()      # a file rendered before renders were tracked counts as changed
        self.assertEqual(R.month_render_state(B.PROJ, B.JAN), {"exists": True, "mtime": st["mtime"], "current": False, "frames": 0})
        self.assertEqual(R.month_render_state(B.PROJ, B.FEB), {"exists": False, "mtime": None, "current": False, "frames": 0})

    def test_11_label_changes_recut_what_they_change(self):
        """the label's style re-cuts the project; a per-day label re-cuts a clip whose date is corrected, and only
        that one; changing the pattern to one that reads the same on every pick, the range or the name re-cuts nothing."""
        from osad import project as P
        try:
            self.render(0, "start")
            B.set_video(label={"position": "top-left"})
            self.assertFalse(R.month_render_state(B.PROJ, B.JAN)["current"])
            self.render(4, "label moved to the top")
            B.set_video(label={"position": "bottom-left"})
            self.render(0, "label style back")
            B.set_video(label={"pattern": "{MMM}{yy}"})
            self.assertEqual({R.pick_label(B.PROJ, p) for p in E.load(B.PROJ, B.JAN)["picks"]}, {"Jan31"})
            self.render(4, "another text on every pick")
            B.set_video(label={"pattern": "Jan{yy}"})
            self.render(0, "another pattern that reads the same")
            B.set_video(label={"pattern": ""})
            self.render(4, "label off")
            B.set_video(label={"pattern": "", "size": 90, "color": "#00ff00"})
            self.render(0, "the style of a label that is off")
            B.set_video(label={"pattern": "{MMM} {d}", "size": 202, "color": "#ffffff"})
            before = {p["id"]: R.pick_label(B.PROJ, p) for p in E.load(B.PROJ, B.JAN)["picks"]}
            self.assertEqual(before["b"], "Jan 6")
            self.assertGreater(len(set(before.values())), 1, "the picks are from different days")
            self.render(4, "a label for each day")
            B.PROJECTS[:] = [B.PROJ]
            r = E.apply_overrides(B.PROJECTS, ["h_b.mov"], {"date": f"{B.Y}-01-07"})
            try:
                after = {p["id"]: R.pick_label(B.PROJ, p) for p in E.load(B.PROJ, B.JAN)["picks"]}
                self.assertEqual(after, {**before, "b": "Jan 7"})
                self.assertFalse(R.month_render_state(B.PROJ, B.JAN)["current"])
                self.render(1, "one clip's date corrected under a per-day label")
            finally:
                E.apply_overrides(B.PROJECTS, restore=r["previous"])
            self.render(0, "date put back")
            renamed = P.update(B.PID, {"name": "Other name", "end": f"{B.Y}-06-30"})
            self.assertEqual(R.month_key(renamed, E.load(B.PROJ, B.JAN)["picks"]), R.month_key(B.PROJ, E.load(B.PROJ, B.JAN)["picks"]))
        finally:
            P.update(B.PID, {"name": B.PID, "end": f"{B.Y}-12-31"})
            B.set_video(label=P.LEGACY_LABEL)
        self.render(0, "back to the month label")

    def test_12_a_date_corrected_while_the_month_renders_leaves_it_changed(self):
        """The sidecar's key is made from the cuts in the file. With a label for each day, a date corrected after the
        job read its labels gives a file that reads the old day: it must not count as current."""
        from osad import project as P
        real = R.render_segment
        state = {}

        def cut_then_correct(pick, label, fmt, progress=None):
            seg = real(pick, label, fmt, progress)
            if pick["id"] == "b" and "undo" not in state:
                state["label"] = label
                state["undo"] = E.apply_overrides(B.PROJECTS, ["h_b.mov"], {"date": f"{B.Y}-01-07"})["previous"]
            return seg
        try:
            B.set_video(label={"pattern": "{d}"})
            B.PROJECTS[:] = [B.PROJ]
            R.render_segment = cut_then_correct
            job = B.render_month(B.JAN)
            R.render_segment = real
            self.assertEqual((job.status()["state"], state["label"]), ("done", "6"))
            self.assertEqual(R.pick_label(B.PROJ, next(p for p in E.load(B.PROJ, B.JAN)["picks"] if p["id"] == "b")), "7")
            self.assertFalse(R.month_render_state(B.PROJ, B.JAN)["current"], "the file says 6, the clip is now on the 7th")
            self.render(1, "the corrected clip")
            self.assertTrue(R.month_render_state(B.PROJ, B.JAN)["current"])
        finally:
            R.render_segment = real
            if "undo" in state:
                E.apply_overrides(B.PROJECTS, restore=state["undo"])
            B.set_video(label=P.LEGACY_LABEL)
        self.render(0, "back to the month label")

    def test_13_fit_mode_recuts_what_it_changes(self):
        self.render(0, "before")
        self.edit("b", fit="fit")
        self.assertEqual(R.month_render_state(B.PROJ, B.JAN)["current"], False)
        self.render(1, "one pick shown whole")
        self.edit("b", x=0.77, zoom=2.5)
        self.render(0, "the crop of a pick shown whole is kept, not used")
        try:
            B.set_video(fitBackground="black")
            self.assertEqual(R.month_render_state(B.PROJ, B.JAN)["current"], False)
            self.render(1, "the fit background re-cuts the pick shown whole and no other")
        finally:
            B.set_video(fitBackground="blur")
        self.render(0, "back to the blurred background")
        self.edit("b", fit=None)
        self.render(1, "cropped again, with the crop it kept")
        self.edit("b", x=0.3, zoom=1.0)

    def test_10_segment_key_includes_dimensions(self):
        p = E.load(B.PROJ, B.JAN)["picks"][0]
        clip = get_clip(p["source"])
        portrait = R.segment_key(p, "Jan", clip, B.fmt(size=(2160, 3840)))
        landscape = R.segment_key(p, "Jan", clip, B.fmt(size=(3840, 2160)))
        self.assertNotEqual(portrait, landscape)


class SourceCache(B.Case):
    def setUp(self):
        self.folder = C.DATA.parent / self._testMethodName
        self.folder.mkdir()
        folders = B.ST.folders()
        B.ST.update({"folders": [*folders, str(self.folder)]})
        self.addCleanup(B.ST.update, {"folders": folders})

    def clip(self, name, color, seconds):
        import os
        import subprocess

        path = self.folder / name
        subprocess.run([C.FFMPEG, "-v", "error", "-y", "-f", "lavfi", "-i",
                        f"color={color}:s=320x480:r=30:d={seconds}", "-c:v", "libx264", str(path)], check=True)
        os.utime(path, (1900000000, 1900000000))
        B.K.scan(B.PROJECTS)
        return get_clip(name)

    def test_replaced_clip_same_timestamp(self):
        from osad import longclips as LC, media, suggest

        old = self.clip("replacement.mov", "red", 1)
        pick = B.pick(old.name, 0, frames=5)
        lc = LC.normalise_clip(pick)
        queue = media.ProxyQueue(workers=1)
        self.assertTrue(queue.submit(old.name).wait(15))
        self.assertEqual(R.probe_frames(media.proxy_path(old)), 30)
        new = self.clip(old.name, "blue", 2)
        self.assertEqual(new.mtime, old.mtime)
        self.assertNotEqual(new.size, old.size)
        self.assertNotEqual(new.public().get("cacheVersion"), old.public().get("cacheVersion"))
        self.assertTrue(queue.submit(new.name).wait(15))
        self.assertEqual(R.probe_frames(media.proxy_path(new)), 60)
        self.assertNotEqual(suggest.features_path(new), suggest.features_path(old))
        self.assertNotEqual(R.segment_key(pick, "", new, B.fmt()), R.segment_key(pick, "", old, B.fmt()))
        self.assertNotEqual(LC.render_key(lc, new, B.fmt()), LC.render_key(lc, old, B.fmt()))

    def test_long_source_name(self):
        from osad import media, suggest

        name = "x" * 238 + ".mov"
        clip = self.clip(name, "green", 1.5)
        self.assertEqual(clip.name, name)
        for preview in (media.make_proxy(clip), media.ensure_frame(clip, 1), media.ensure_strip(clip),
                        media.ensure_loop(clip, 0, 6)):
            self.assertGreater(preview.stat().st_size, 0)
        suggest.features_path(clip).write_text('{"samples":[]}')
        self.assertEqual(suggest.load_features(clip), {"samples": []})


class PipeFailure(B.Case):
    def test_missing_encoder_reaps_decoder(self):
        import subprocess
        import sys
        from osad import media

        # If ffmpeg cannot start, the decoder will never have a consumer.
        started = []
        launch = subprocess.Popen

        def track(*args, **kwargs):
            proc = launch(*args, **kwargs)
            started.append(proc)
            return proc

        try:
            with patch.object(subprocess, "Popen", track), self.assertRaises(FileNotFoundError):
                media.run_pipe([sys.executable, "-c", "import time; time.sleep(30)"], [str(C.DATA / "absent")])
            self.assertEqual(len(started), 1)
            self.assertIsNotNone(started[0].returncode, "decoder was left running")
            self.assertTrue(started[0].stdout.closed and started[0].stderr.closed)
        finally:
            for proc in started:
                with proc:
                    if proc.poll() is None:
                        proc.kill()


class SharedStills(B.Case):
    def test_second_worker_leaves_a_published_file_alone(self):
        """The first copy may be on its way to the browser already: another size would break that answer off."""
        clip = get_clip("v_a.mov")
        strip = C.STRIP_DIR / f"{clip.cache_stem}.jpg"
        still = C.FRAME_DIR / f"{clip.cache_stem}.f7.jpg"
        for out in (strip, still):
            out.unlink(missing_ok=True)
            self.addCleanup(out.unlink, missing_ok=True)

        def pipe(out):
            def run(_, cmd, **kw):   # the other worker finishes while this one is still at it
                out.write_bytes(b"first")
                Path(cmd[-1]).write_bytes(b"the second")
            return run

        def from_proxy(_clip, _meta, tmp):
            strip.write_bytes(b"first")
            tmp.write_bytes(b"the second")
            return True

        with patch.object(V, "_strip_from_proxy", from_proxy):
            self.assertEqual(V.ensure_strip(clip).read_bytes(), b"first")
        strip.unlink()
        with patch.object(V, "_strip_from_proxy", return_value=False), patch.object(V, "run_pipe", pipe(strip)):
            self.assertEqual(V.ensure_strip(clip).read_bytes(), b"first")
        with patch.object(V, "run_pipe", pipe(still)):
            self.assertEqual(V.ensure_frame(clip, 7).read_bytes(), b"first")
        self.assertEqual([f.name for f in C.TMP_DIR.glob(f"{clip.cache_stem}*")], [])
