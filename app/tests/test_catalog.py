"""The clip catalog on a private copy of the tiny synthetic folder: what a scan finds, how capture dates are
derived, stable ids, moved / copied / deleted files, overrides and time-zone changes moving picks between months.
The tests run in order and build on one another (each scan sees what the one before left)."""
from __future__ import annotations
import dataclasses, json, os, shutil

from . import base as B
from . import fixtures as FX
from osad import catalog as K, config as C, edits as E, library as L, settings as ST

SRC = B.SOURCE


def setUpModule():
    B.copy_fixtures()
    ST.update({"folders": [str(SRC)]})
    B.set_video(show="all")


def by_path(rel: str) -> dict:
    p = str(SRC / rel)
    return next(e for e in K.entries(True) if e["path"] == p)


def ids(month: str) -> list[str]:
    return [p["source"] for p in E.load(B.PROJ, month)["picks"]]


class Catalog(B.Case):
    def test_01_scan_finds_every_video_once(self):
        res = K.scan(B.PROJECTS)
        self.assertEqual({k: res[k] for k in ("new", "changed", "reattached", "duplicates", "missing", "clips", "failed", "errors")},
                         {"new": 14, "changed": 0, "reattached": 0, "duplicates": 0, "missing": 0, "clips": 14, "failed": [], "errors": []})
        paths = {os.path.relpath(e["path"], SRC) for e in K.entries()}
        self.assertNotIn(".hidden.mov", paths)                 # dot-files and @ / # / . folders are not scanned
        self.assertNotIn("@eaDir/skipped.mov", paths)
        self.assertIn("sub/v_a.mov", paths)                    # subfolders are
        again = K.scan(B.PROJECTS)
        self.assertEqual((again["new"], again["changed"], again["clips"]), (0, 0, 14))
        disk = json.loads(K.path().read_text())
        self.assertEqual((disk["format"], len(disk["clips"]), disk["unreadable"]), ("osad-catalog/1", 14, {}))
        # a file symlink pointing into the data folder is never scanned
        fake = C.TMP_DIR / "inside_data.mov"
        link = SRC / "link_to_data.mov"
        fake.write_bytes(b"x")
        link.symlink_to(fake)
        try:
            found, _ = K.find_videos([str(SRC)])
            self.assertNotIn(str(link), found)
        finally:
            link.unlink(missing_ok=True)
            fake.unlink(missing_ok=True)

    def test_02_ids(self):
        """The id is the file name; when two files share a name the second one scanned gets a hash suffix.
        Current behaviour worth knowing: files are taken in path order, so sub/v_a.mov (in a subfolder) gets the
        plain name and the top-level v_a.mov the suffixed one."""
        self.assertEqual(by_path("sub/v_a.mov")["id"], "v_a.mov")
        self.assertRegex(by_path("v_a.mov")["id"], r"^v_a_[0-9a-f]{6}\.mov$")
        self.assertEqual(by_path("h_b.mov")["id"], "h_b.mov")
        self.assertEqual(K._new_id("Clip.MOV", "fp", {"clip.mov"}), "Clip_1e3f4f.MOV")     # case-insensitive, stable hash of the fingerprint
        self.assertEqual(K._new_id("Clip.MOV", "fp", set()), "Clip.MOV")

    def test_03_capture_dates(self):
        want = {  # file: (date, time, source of the date, camera)
            "v_a.mov": ("2031-01-05", "10:00:00", "creationdate", "TestCam A"),     # creationdate wins over creation_time (15:00:07 UTC)
            "h_b.mov": ("2031-01-06", "09:30:00", "creationdate", "TestCam B"),
            "utc_i.mp4": ("2031-01-31", "22:30:00", "utc", None),                   # 03:30 UTC on Feb 1, in New York
            "feb_j.mov": ("2031-02-10", "12:00:00", "creationdate", "TestCam B"),   # written with +0100: used as written
            "filetime_k.mp4": ("2031-03-15", "13:00:00", "filetime", None),         # no capture date: file time 17:00 UTC
            "sub/v_a.mov": ("2031-01-14", "08:00:00", "creationdate", "TestCam A"),
        }
        for rel, w in want.items():
            e = by_path(rel)
            self.assertEqual((e["date"], e["time"], e["dateSource"], e["cameraKey"]), w, rel)
        self.assertEqual(ST.get()["homeTimezone"], B.TZ)
        cams = ST.get()["cameras"]
        self.assertEqual((cams["TestCam A"], cams["TestCam B"]), (None, None), "cameras the scan found are added, unassigned")
        self.assertEqual(K.summary()["filetimeDates"], 1)
        self.assertEqual({c["key"]: c["clips"] for c in K.summary()["cameras"]}, {"TestCam A": 8, "TestCam B": 4, None: 2})

    def test_04_old_importer_names_seed_overrides(self):
        e = K.get("20310120_101500_ANA_1920x1080_V.MOV")
        self.assertEqual((e["date"], e["time"]), ("2031-01-21", "09:00:00"))            # what the file says
        self.assertEqual(e["overrides"], {"who": "ANA", "date": "2031-01-20", "time": "10:15:00"})   # what its name said
        c = L.get_clip(e["id"])
        self.assertEqual((c.date, c.time, c.who, c.overridden, c.orig), ("2031-01-20", "10:15:00", "ANA", ["date", "time", "who"],
                                                                         {"date": "2031-01-21", "time": "09:00:00", "who": None}))

    def test_05_clip_facts_from_the_probe(self):
        c = L.get_clip("rot270_c.mov")
        self.assertEqual((c.stored_w, c.stored_h, c.rotation, c.upright_w, c.upright_h, c.vertical), (480, 270, -90, 270, 480, True))
        c = L.get_clip("h_b.mov")
        self.assertEqual((c.upright_w, c.upright_h, c.vertical, c.fps, c.audio_index, c.audio_channels, c.hdr, c.live, c.clap),
                         (480, 270, False, "30/1", 1, 2, False, False, None))
        self.assertEqual((L.get_clip("noaudio_f.mov").audio_index, L.get_clip("fps24_h.mov").fps, L.get_clip("fps24_h.mov").audio_channels), (None, "24/1", 1))
        self.assertEqual((L.get_clip("hlg_l.mov").hdr, L.get_clip("hlg_l.mov").transfer), (True, "arib-std-b67"))
        self.assertEqual(L.get_clip("h_b.mov").public()["sortKey"], "2031-01-06T09:30:00_h_b.mov")
        for bad in ("../x", ".hidden.mov", "nope.mov"):
            with self.assertRaises(KeyError):
                L.get_clip(bad)

    def test_06_months(self):
        counts = {m["month"]: m["files"] for m in L.months_overview(B.PROJ)}
        self.assertEqual(len(counts), 12)
        self.assertEqual((counts[B.JAN], counts[B.FEB], counts[B.MAR], counts[f"{FX.YEAR}-04"]), (12, 1, 1, 0))
        v = L.month_view(B.PROJ, B.JAN)
        self.assertEqual((v["label"], v["total"], v["shown"], v["hiddenOrientation"], len(v["days"])), ("Jan", 12, 12, 0, 31))
        self.assertEqual([c["name"] for c in v["days"][5]["clips"]], ["h_b.mov"])          # Jan 6
        self.assertEqual((v["days"][5]["date"], v["days"][5]["weekday"]), ("2031-01-06", "Mon"))
        B.set_video(show="vertical")
        v = L.month_view(B.PROJ, B.JAN)
        self.assertEqual((v["shown"], v["hiddenOrientation"], v["hiddenNames"]), (11, 1, ["h_b.mov"]))
        B.set_video(show="horizontal")
        self.assertEqual(L.month_view(B.PROJ, B.JAN)["shown"], 1)
        B.set_video(show="all")

    def test_06b_month_view_dates_clips_by_project_day(self):
        """With the day starting at 11:00, a clip filmed at 09:30 on Jan 6 is in Jan 5 and says so (date), keeping
        its wall-clock date (wallDate) for the date/time editor."""
        p = dataclasses.replace(B.PROJ, day_starts_at=11)
        days = L.month_view(p, B.JAN)["days"]
        c = next(c for c in days[4]["clips"] if c["name"] == "h_b.mov")
        self.assertEqual((days[4]["date"], c["date"], c["wallDate"], c["time"]), ("2031-01-05", "2031-01-05", "2031-01-06", "09:30:00"))
        self.assertNotIn("h_b.mov", [c["name"] for c in days[5]["clips"]])
        c = next(c for c in L.month_view(B.PROJ, B.JAN)["days"][5]["clips"] if c["name"] == "h_b.mov")
        self.assertEqual((c["date"], c["wallDate"]), ("2031-01-06", "2031-01-06"))

    def test_07_pick_problems(self):
        """which clips the project shows is not a reason to set a pick aside. A picked clip is always rendered,
        and always shown: the horizontal clip is hidden in a month showing vertical clips only until it has a pick."""
        B.set_video(show="vertical")
        try:
            ok, aside = L.split_picks(B.PROJ, B.JAN, [B.pick("rot90_d.mov", 0, pid="ok"), B.pick("h_b.mov", 0, pid="o"), B.pick("feb_j.mov", 0, pid="m"),
                                              B.pick("nope.mov", 0, pid="f")])
            self.assertEqual([p["id"] for p in ok], ["ok", "o"])
            self.assertEqual(aside, [{"id": "m", "source": "feb_j.mov", "why": "moved"}, {"id": "f", "source": "nope.mov", "why": "forgotten"}])
            self.assertIsNone(L.pick_problem(B.PROJ, "h_b.mov", B.JAN))
            before = E.load(B.PROJ, B.JAN)
            E.save(B.PROJ, B.JAN, {"picks": []})
            v = L.month_view(B.PROJ, B.JAN)
            self.assertEqual((v["shown"], v["hiddenNames"]), (11, ["h_b.mov"]))
            E.save(B.PROJ, B.JAN, {"picks": [B.pick("h_b.mov", 0, pid="o", fit="fit")]})
            v = L.month_view(B.PROJ, B.JAN)
            self.assertEqual((v["shown"], v["hiddenOrientation"], v["hiddenNames"]), (12, 0, []))
            self.assertEqual([c["name"] for c in v["days"][5]["clips"]], ["h_b.mov"])
            self.assertEqual([c.name for c in L.month_shown(B.PROJ, B.JAN) if not c.vertical], ["h_b.mov"], "and it can get suggestions")
            E.save(B.PROJ, B.JAN, before)
        finally:
            B.set_video(show="all")

    def test_08_moved_file_keeps_its_id(self):
        (SRC / "elsewhere").mkdir()
        shutil.move(SRC / "h_b.mov", SRC / "elsewhere" / "renamed.mov")
        res = K.scan(B.PROJECTS)
        self.assertEqual((res["new"], res["reattached"], res["missing"], res["clips"]), (0, 1, 0, 14))
        e = K.get("h_b.mov")
        self.assertEqual((e["path"], e.get("missing")), (str(SRC / "elsewhere" / "renamed.mov"), None))
        self.assertEqual(L.get_clip("h_b.mov").path, e["path"])

    def test_09_identical_copy_is_one_clip(self):
        shutil.copy2(SRC / "feb_j.mov", SRC / "copy of feb.mov")
        res = K.scan(B.PROJECTS)
        self.assertEqual((res["new"], res["duplicates"], res["clips"]), (0, 1, 14))
        self.assertEqual([q["path"] for q in K.get("feb_j.mov")["duplicates"]], [str(SRC / "copy of feb.mov")])
        self.assertEqual(K.scan(B.PROJECTS)["duplicates"], 0, "a known copy is not read again")
        os.remove(SRC / "feb_j.mov")                       # the original goes: the copy takes its place, same id
        res = K.scan(B.PROJECTS)
        self.assertEqual((res["missing"], res["clips"]), (0, 14))
        self.assertEqual((K.get("feb_j.mov")["path"], "duplicates" in K.get("feb_j.mov")), (str(SRC / "copy of feb.mov"), False))

    def test_10_deleted_file_is_missing_then_forgotten_and_its_id_is_never_reused(self):
        E.save(B.PROJ, B.JAN, {"picks": [B.pick("rot180_e.mov", 2, pid="gone"), B.pick("rot90_d.mov", 2, pid="stays")]})
        keep = (SRC / "rot180_e.mov").read_bytes()
        os.remove(SRC / "rot180_e.mov")
        res = K.scan(B.PROJECTS)
        self.assertEqual((res["missing"], res["clips"]), (1, 13))
        self.assertEqual(K.get("rot180_e.mov")["missing"], True)
        self.assertNotIn("rot180_e.mov", [e["id"] for e in K.entries()])
        self.assertEqual(L.pick_problem(B.PROJ, "rot180_e.mov", B.JAN), "missing")
        self.assertEqual(ids(B.JAN), ["rot90_d.mov", "rot180_e.mov"], "the pick stays in the edit list")
        self.assertEqual(K.summary()["missing"], 1)
        self.assertEqual(K.forget_missing(), 1)
        self.assertIsNone(K.get("rot180_e.mov"))
        self.assertEqual(json.loads(K.path().read_text())["forgotten"], ["rot180_e.mov"])
        self.assertEqual(L.pick_problem(B.PROJ, "rot180_e.mov", B.JAN), "forgotten")
        (SRC / "rot180_e.mov").write_bytes(keep)           # the same file comes back: a new clip under a new id
        res = K.scan(B.PROJECTS)
        self.assertEqual(res["new"], 1)
        new = by_path("rot180_e.mov")["id"]
        self.assertRegex(new, r"^rot180_e_[0-9a-f]{6}\.mov$")
        self.assertEqual(L.pick_problem(B.PROJ, "rot180_e.mov", B.JAN), "forgotten", "the old pick is not re-attached")

    def test_11_unreadable_file(self):
        (SRC / "broken.mp4").write_bytes(b"not a video at all")
        res = K.scan(B.PROJECTS)
        self.assertEqual([f["path"] for f in res["failed"]], [str(SRC / "broken.mp4")])
        self.assertEqual([u["path"] for u in K.summary()["unreadable"]], [str(SRC / "broken.mp4")])
        self.assertEqual(K.scan(B.PROJECTS)["failed"], [], "an unreadable file is not read again until it changes")
        os.remove(SRC / "broken.mp4")
        K.scan(B.PROJECTS)
        self.assertEqual(K.summary()["unreadable"], [])

    def _made(self, name, *codecs):
        import subprocess
        path = SRC / name
        subprocess.run([C.FFMPEG, "-v", "error", "-y", "-f", "lavfi", "-i", "testsrc2=s=90x160:r=30:d=1", "-f", "lavfi",
                        "-i", "sine=440:d=1", "-metadata", "creation_time=2031-01-25T12:00:00Z", *codecs, str(path)], check=True)

        def gone():
            path.unlink(missing_ok=True)
            K.scan(B.PROJECTS)
            K.forget_missing()
        self.addCleanup(gone)
        return path

    def _clip(self, path):
        e = next(e for e in K.entries(True) if e["path"] == str(path))
        self.assertTrue(e.get("converted"))
        return L.get_clip(e["id"])

    def test_11b_video_macos_cannot_play_is_converted(self):
        from osad import media as M
        from osad import storage
        for name, codecs, codec in (("vp9.webm", ["-c:v", "libvpx-vp9", "-cpu-used", "8", "-c:a", "libopus"], "vp9"),   # same packets
                                    ("other.mkv", ["-c:v", "libx264", "-pix_fmt", "yuv420p", "-c:a", "aac"], "h264"),
                                    ("old.webm", ["-c:v", "libvpx", "-c:a", "libopus"], "hevc")):                       # encoded again
            with self.subTest(name):
                path = self._made(name, *codecs)
                before = path.read_bytes(), path.stat().st_mtime_ns
                res = K.scan(B.PROJECTS)
                self.assertEqual((res["new"], res["failed"]), (1, []))
                clip = self._clip(path)
                self.assertEqual((clip.date, clip.path), ("2031-01-25", str(path)))
                self.assertIsNotNone(clip.audio_index)
                self.assertAlmostEqual(clip.duration, 1, delta=0.05)
                self.assertEqual(L._probe(clip.file)["streams"][0]["codec_name"], codec)
                self.assertGreater(M.ensure_frame(clip, 10).stat().st_size, 0)
                self.assertFalse(M.measure_loudness(clip, 0, 20)["silent"])
                storage.clear("previews")
                self.assertFalse(any(C.CONVERTED_DIR.iterdir()))
                M.make_proxy(clip)   # the copy is made again when it is needed
                self.assertTrue(os.path.isfile(clip.file))
                self.assertEqual((path.read_bytes(), path.stat().st_mtime_ns), before)

    def test_11ba_conversion_switched_off(self):
        ST.update({"convertVideos": False})
        self.addCleanup(ST.update, {"convertVideos": True})
        path = self._made("asked.mkv", "-c:v", "libx264", "-pix_fmt", "yuv420p", "-c:a", "aac")

        def listed():
            return [(u["path"], u["convertible"], u["ignored"]) for u in K.summary()["unreadable"]]
        self.assertIn("h264 in .mkv", K.scan(B.PROJECTS)["failed"][0]["error"])
        K.rejected([str(path)], "ignore")
        K.scan(B.PROJECTS)
        self.assertEqual(listed(), [(str(path), True, True)])
        K.rejected([str(path)], "retry")   # Convert, for this file
        self.assertEqual(K.scan(B.PROJECTS)["new"], 1)
        self.assertEqual(listed(), [])
        moved = path.rename(path.with_name("asked_moved.mkv"))
        self.addCleanup(moved.unlink, missing_ok=True)
        self.assertEqual(K.scan(B.PROJECTS)["reattached"], 1, "a converted clip that moved needs no new permission")
        self._clip(moved)
        moved.unlink()
        path = self._made("later.mkv", "-c:v", "libx264", "-pix_fmt", "yuv420p", "-c:a", "aac", "-t", "0.5")
        self.assertEqual(len(K.scan(B.PROJECTS)["failed"]), 1)
        ST.update({"convertVideos": True})
        self.assertEqual(K.scan(B.PROJECTS)["new"], 1, "switched on: the ones waiting are converted")

    def test_11bb_files_an_older_version_rejected_are_tried_again(self):
        path = self._made("google.mkv", "-c:v", "libx264", "-pix_fmt", "yuv420p", "-c:a", "aac")
        st = path.stat()
        K._load()["unreadable"][str(path)] = {"size": st.st_size, "mtime": st.st_mtime, "error": "macOS cannot play this kind of video"}
        self.assertEqual(K.scan(B.PROJECTS)["new"], 1)

    def test_11bc_ignored_until_the_file_changes(self):
        path = SRC / "bad.mp4"
        path.write_bytes(b"not a video")
        self.addCleanup(lambda: (path.unlink(missing_ok=True), K.scan(B.PROJECTS)))
        K.scan(B.PROJECTS)
        K.rejected([str(path)], "ignore")
        K._load()["unreadable"][str(path)]["retry"] = True   # read again, as after a refusal, and still ignored
        self.assertEqual(K.scan(B.PROJECTS)["failed"], [])
        path.write_bytes(b"still not a video")
        self.assertEqual([f["path"] for f in K.scan(B.PROJECTS)["failed"]], [str(path)])

    def _picture(self, name, colour, *codecs, size="160x90", seconds=1):
        import subprocess
        path = SRC / name
        subprocess.run([C.FFMPEG, "-v", "error", "-y", "-f", "lavfi", "-i", f"color={colour}:s={size}:r=30:d={seconds}",
                        *(codecs or ("-c:v", "libx264", "-pix_fmt", "yuv420p")), str(path)], check=True)
        self.addCleanup(lambda: (path.unlink(missing_ok=True), K.scan(B.PROJECTS), K.forget_missing()))
        return path

    def _seen(self, clip):
        """The colour in the middle of the clip's first frame, as the app decodes it."""
        from PIL import Image
        from osad import media as M
        with Image.open(M.ensure_frame(clip, 0)) as im:
            return max(zip(im.convert("RGB").getpixel((im.width // 2, im.height // 2)), "RGB", strict=True))[1]

    def test_11bd_a_replaced_file_never_shows_an_older_conversion(self):
        big = 1 << 16
        for colour, when, want in (("red", 2_000_000_000, "R"), ("lime", 2_000_000_100, "G"), ("blue", 2_000_000_000, "B")):
            path = self._picture("same.mkv", colour)
            with open(path, "ab") as f:   # equal sizes, and the times come round again
                f.write(b"\0" * (big - path.stat().st_size))
            os.utime(path, (when, when))
            K.scan(B.PROJECTS)
            self.assertEqual(self._seen(self._clip(path)), want)

    def test_11be_a_rejected_replacement_stays_out(self):
        path = self._picture("swap.mkv", "red")
        K.scan(B.PROJECTS)
        ST.update({"convertVideos": False})
        self.addCleanup(ST.update, {"convertVideos": True})
        self._picture("swap.mkv", "blue", seconds=3)
        for _ in range(2):
            K.scan(B.PROJECTS)
            self.assertTrue(next(e for e in K.entries(True) if e["path"] == str(path)).get("missing"))

    def test_11bf_a_converted_clip_moves_without_its_copy(self):
        from osad import storage
        path = self._picture("walk.mkv", "red")
        K.scan(B.PROJECTS)
        name = self._clip(path).name
        ST.update({"convertVideos": False})
        self.addCleanup(ST.update, {"convertVideos": True})
        storage.clear("previews")
        moved = path.rename(path.with_name("walked.mkv"))
        self.addCleanup(moved.unlink)
        self.assertEqual(K.scan(B.PROJECTS)["reattached"], 1)
        self.assertEqual(self._clip(moved).name, name)

    def test_11bg_convert_asked_for_during_a_scan_is_not_lost(self):
        from unittest.mock import patch
        ST.update({"convertVideos": False})
        self.addCleanup(ST.update, {"convertVideos": True})
        path = self._picture("busy.mkv", "red")
        K.scan(B.PROJECTS)
        K._load()["unreadable"][str(path)]["reader"] = 0   # read again by the next scan
        real = K.probe

        def probe(p, convert=None):
            res = real(p, convert)
            K.rejected([p], "retry")
            return res
        with patch.object(K, "probe", probe):
            self.assertEqual(K.scan(B.PROJECTS)["new"], 0)
        self.assertEqual(K.scan(B.PROJECTS)["new"], 1)

    def test_11bh_a_file_added_by_hand_is_converted_and_leaves_the_list(self):
        ST.update({"convertVideos": False})
        self.addCleanup(ST.update, {"convertVideos": True})
        path = self._picture("byhand.mkv", "red")
        K.scan(B.PROJECTS)
        self.assertTrue(K.add_file(str(path), B.PROJECTS)["converted"])
        self.assertEqual(K.summary()["unreadable"], [])

    def test_11bi_pictures_the_app_would_misread(self):
        for name, codecs, size, want in (
                ("hev1.mp4", ("-c:v", "libx265", "-x265-params", "log-level=0", "-pix_fmt", "yuv420p", "-tag:v", "hev1"), "160x90", (160, 90)),
                ("odd.webm", ("-c:v", "libvpx-vp9", "-cpu-used", "8"), "161x91", (160, 90)),
                ("wide.mkv", ("-c:v", "libx264", "-pix_fmt", "yuv420p", "-vf", "setsar=4/3"), "144x108", (192, 108))):
            with self.subTest(name):
                path = self._picture(name, "red", *codecs, size=size)
                K.scan(B.PROJECTS)
                clip = self._clip(path)
                self.assertEqual((clip.upright_w, clip.upright_h), want)
                self.assertEqual(self._seen(clip), "R")

    def test_11bj_sound_that_starts_late_stays_in_step(self):
        import subprocess
        path = SRC / "late.mkv"
        subprocess.run([C.FFMPEG, "-v", "error", "-y", "-f", "lavfi", "-i", "color=red:s=160x90:r=30:d=2", "-itsoffset", "0.5", "-f", "lavfi",
                        "-i", "sine=440:d=1.5", "-c:v", "libx264", "-pix_fmt", "yuv420p", "-c:a", "aac", str(path)], check=True)
        self.addCleanup(lambda: (path.unlink(missing_ok=True), K.scan(B.PROJECTS), K.forget_missing()))
        K.scan(B.PROJECTS)
        pcm = subprocess.check_output([C.FFMPEG, "-v", "error", "-i", self._clip(path).file, "-map", "0:a", "-ac", "1", "-ar", "48000",
                                       "-f", "s16le", "-"])
        first = next(i for i in range(0, len(pcm), 2) if abs(int.from_bytes(pcm[i:i + 2], "little", signed=True)) > 500) / 2 / 48000
        self.assertAlmostEqual(first, 0.5, delta=0.04)

    def test_11bk_ignored_files_on_a_drive_that_is_away(self):
        drive = SRC.parent / "drive"
        drive.mkdir()
        (drive / "bad.mp4").write_bytes(b"not a video")
        ST.update({"folders": [str(SRC), str(drive)]})
        self.addCleanup(lambda: (ST.update({"folders": [str(SRC)]}), shutil.rmtree(drive, ignore_errors=True), K.scan(B.PROJECTS)))
        K.scan(B.PROJECTS)
        K.rejected([str(drive / "bad.mp4")], "ignore")
        away = drive.rename(SRC.parent / "away")
        K.scan(B.PROJECTS)
        away.rename(drive)
        self.assertEqual(K.scan(B.PROJECTS)["failed"], [])
        self.assertEqual([u["ignored"] for u in K.summary()["unreadable"]], [True])

    def test_11c_file_that_was_refused_is_read_once_allowed(self):
        path = self._made("private.mov", "-c:v", "libx264", "-pix_fmt", "yuv420p", "-c:a", "aac")
        path.chmod(0)
        failed, = K.scan(B.PROJECTS)["failed"]
        self.assertIn("Files and Folders", failed["error"])
        # As a catalog from before refusals were tried again has it.
        K._data["unreadable"][str(path)] = {**K._data["unreadable"][str(path)], "error": f"{path}: Permission denied"}
        K._data["unreadable"][str(path)].pop("retry")
        path.chmod(0o644)
        self.assertEqual(K.scan(B.PROJECTS)["new"], 1)
        self.assertEqual(K.summary()["unreadable"], [])

    def test_11d_unusual_sound_is_used_or_said_to_be_unusable(self):
        from unittest.mock import patch
        self._made("sound.mov", "-c:v", "libx264", "-pix_fmt", "yuv420p", "-c:a", "pcm_s32le")
        K.scan(B.PROJECTS)
        e = by_path("sound.mov")
        clip = L.get_clip(e["id"])
        self.assertEqual((clip.audio_index, clip.audio_unsupported), (1, None))
        index = C.INDEX_DIR / f"{e['id']}.json"
        old = json.loads(index.read_text())
        old["audio_index"] = None                 # an index from when this sound was taken for silence
        del old["audio_unsupported"]
        index.write_text(json.dumps(old))
        self.assertEqual(L._tech(e)["audio_index"], 1)
        with patch.object(L, "AUDIO_OK", set()), patch.object(L.C, "FFMPEG", "/usr/bin/false"):
            index.unlink()
            tech = L._tech(e)
        self.assertEqual((tech["audio_index"], tech["audio_unsupported"]), (None, "pcm_s32le"))

    def test_12_override_moves_a_clip_and_its_picks_to_another_month(self):
        E.save(B.PROJ, B.JAN, {"picks": [B.pick("rot90_d.mov", 2, pid="p1"), B.pick("rot90_d.mov", 9, pid="p2"), B.pick("vfr_g.mov", 1, pid="p3")],
                       "hidden": ["rot90_d.mov", "vfr_g.mov"]})
        E.save(B.PROJ, B.FEB, {"picks": [B.pick("feb_j.mov", 0, pid="f1")]})
        r = E.apply_overrides(B.PROJECTS, ["rot90_d.mov"], {"date": "2031-02-11"})
        self.assertEqual(r["clips"], [{"id": "rot90_d.mov", "overrides": {"date": "2031-02-11"}, "date": "2031-02-11", "time": "08:00:00"}])
        self.assertEqual(r["previous"], {"rot90_d.mov": {}})
        self.assertEqual(r["moved"], [{"project": B.PID, "id": "rot90_d.mov", "from": B.JAN, "to": B.FEB, "picks": 2, "hidden": True}])
        self.assertEqual([p["id"] for p in E.load(B.PROJ, B.JAN)["picks"]], ["p3"])
        self.assertEqual([p["id"] for p in E.load(B.PROJ, B.FEB)["picks"]], ["f1", "p1", "p2"])        # in filming order: Feb 10, then Feb 11
        self.assertEqual((E.load(B.PROJ, B.JAN)["hidden"], E.load(B.PROJ, B.FEB)["hidden"]), (["vfr_g.mov"], ["rot90_d.mov"]))
        self.assertEqual(L.get_clip("rot90_d.mov").date, "2031-02-11")
        self.assertEqual(json.loads(K.path().read_text())["clips"]["rot90_d.mov"]["overrides"], {"date": "2031-02-11"})
        # a browser that still has January open saves its stale copy: the moved picks must not come back
        E.save(B.PROJ, B.JAN, {"picks": [B.pick("rot90_d.mov", 2, pid="p1"), B.pick("vfr_g.mov", 1, pid="p3")], "hidden": ["rot90_d.mov", "vfr_g.mov"]})
        self.assertEqual(([p["id"] for p in E.load(B.PROJ, B.JAN)["picks"]], E.load(B.PROJ, B.JAN)["hidden"]), (["p3"], ["vfr_g.mov"]))
        # undo: restore the previous overrides
        r = E.apply_overrides(B.PROJECTS, restore=r["previous"])
        self.assertEqual(r["moved"], [{"project": B.PID, "id": "rot90_d.mov", "from": B.FEB, "to": B.JAN, "picks": 2, "hidden": True}])
        self.assertEqual([p["id"] for p in E.load(B.PROJ, B.JAN)["picks"]], ["p1", "p2", "p3"])
        self.assertEqual([p["id"] for p in E.load(B.PROJ, B.FEB)["picks"]], ["f1"])

    def test_13_override_rules(self):
        a = lambda *x, **kw: E.apply_overrides(B.PROJECTS, *x, **kw)
        cid = "rot270_c.mov"       # 2031-01-07 08:00:00, TestCam A (nobody)
        self.assertEqual(a([cid], {"date": "2031-01-07", "time": "08:00:00", "who": None})["clips"][0]["overrides"], {},
                         "values equal to the file's own are not kept as overrides")
        self.assertEqual(a([cid], {"who": "BEN", "time": "23:30:00"})["clips"][0]["overrides"], {"time": "23:30:00", "who": "BEN"})
        r = a([cid], shift=45)      # from the effective date and time, over midnight
        self.assertEqual((r["clips"][0]["date"], r["clips"][0]["time"], r["clips"][0]["overrides"]),
                         ("2031-01-08", "00:15:00", {"date": "2031-01-08", "time": "00:15:00", "who": "BEN"}))
        self.assertEqual(L.get_clip(cid).who, "BEN")
        r = a([cid], {"who": None}, clear=["date", "time"])      # clear, then set
        self.assertEqual(r["clips"][0]["overrides"], {})
        r = a([cid, cid], shift=-60 * 24 * 7)                    # back a week: December of the year before
        self.assertEqual((len(r["clips"]), r["clips"][0]["date"], r["moved"]), (1, "2030-12-31", [{"project": B.PID, "id": cid, "from": B.JAN, "to": "2030-12", "picks": 0, "hidden": False}]))
        a(restore={cid: {}})
        for kw, exc in (({"ids": [cid], "patch": {"date": "2031-02-30"}}, ValueError), ({"ids": [cid], "patch": {"time": "25:00:00"}}, ValueError),
                        ({"ids": [cid], "patch": {"who": "NOBODY"}}, ValueError), ({"ids": [cid], "patch": {"colour": 1}}, ValueError),
                        ({"ids": [cid], "clear": ["everything"]}, ValueError), ({"ids": [cid], "shift": 1.5}, ValueError),
                        ({"ids": [cid], "shift": True}, ValueError), ({"ids": ["nope.mov"], "patch": {}}, KeyError),
                        ({"restore": {cid: {"date": "x"}}}, ValueError), ({"restore": []}, ValueError)):
            with self.assertRaises(exc, msg=str(kw)):
                a(**kw)
        self.assertEqual(K.get(cid)["overrides"], {}, "a rejected request changes nothing")

    def test_14_home_time_zone_moves_utc_dated_clips(self):
        """utc_i.mp4 was filmed at 03:30 UTC on Feb 1: January 31 in New York, February 1 in London. Changing the
        home time zone (what PUT /api/settings does next) re-dates it and takes its picks along; clips dated by
        the phone's wall clock stay where they are."""
        E.save(B.PROJ, B.JAN, {"picks": [B.pick("utc_i.mp4", 4, pid="u"), B.pick("vfr_g.mov", 1, pid="p3")]})
        E.save(B.PROJ, B.FEB, {"picks": [B.pick("feb_j.mov", 0, pid="f1")]})
        ST.update({"homeTimezone": "Europe/London"})
        K.recompute_dates(B.PROJECTS)
        e = K.get("utc_i.mp4")
        self.assertEqual((e["date"], e["time"], e["dateSource"]), ("2031-02-01", "03:30:00", "utc"))
        self.assertEqual(([p["id"] for p in E.load(B.PROJ, B.JAN)["picks"]], [p["id"] for p in E.load(B.PROJ, B.FEB)["picks"]]), (["p3"], ["u", "f1"]))
        self.assertEqual((K.get("feb_j.mov")["date"], K.get("feb_j.mov")["time"]), ("2031-02-10", "12:00:00"))
        self.assertEqual((K.get("filetime_k.mp4")["date"], K.get("filetime_k.mp4")["time"]), ("2031-03-15", "17:00:00"))
        ST.update({"homeTimezone": B.TZ})
        K.recompute_dates(B.PROJECTS)
        self.assertEqual(K.get("utc_i.mp4")["date"], "2031-01-31")
        self.assertEqual([p["id"] for p in E.load(B.PROJ, B.JAN)["picks"]], ["p3", "u"])

    def test_15_file_time_change_moves_a_file_time_dated_clip(self):
        E.save(B.PROJ, B.MAR, {"picks": [B.pick("filetime_k.mp4", 1, pid="k")]})
        p = SRC / "filetime_k.mp4"
        t = p.stat().st_mtime + 40 * 86400            # 40 days later: April 24
        os.utime(p, (t, t))
        res = K.scan(B.PROJECTS)
        self.assertEqual((res["changed"], res["new"]), (1, 0))
        self.assertEqual(K.get("filetime_k.mp4")["date"], "2031-04-24")
        self.assertEqual((ids(B.MAR), ids(f"{FX.YEAR}-04")), ([], ["filetime_k.mp4"]))

    def test_16_removed_folder(self):
        ST.update({"folders": [str(SRC / "sub")]})
        res = K.scan(B.PROJECTS)
        self.assertEqual((res["clips"], res["missing"]), (1, 13))
        s = K.summary()
        self.assertEqual((s["clips"], s["missing"], s["missingOutside"], s["folders"]),
                         (1, 13, 13, [{"path": str(SRC / "sub"), "clips": 1, "missing": 0, "exists": True}]))
        ST.update({"folders": [str(SRC)]})
        res = K.scan(B.PROJECTS)
        self.assertEqual((res["clips"], res["missing"], res["new"]), (14, 0, 0), "the folder comes back: the same clips, the same ids")
        ST.update({"folders": [str(SRC), "/nonexistent/osad-check"]})
        self.assertEqual(K.scan(B.PROJECTS)["errors"], [{"folder": "/nonexistent/osad-check", "error": "folder not found"}])
        ST.update({"folders": [str(SRC)]})

    def test_16b_broken_project_aborts_catalog_wide_moves(self):
        """A broken project.json stops overrides, timezone recompute and scan before catalog.json is touched."""
        E.save(B.PROJ, B.JAN, {"picks": [B.pick("rot90_d.mov", 2, pid="p1")]})
        jan_before, feb_before = E.load(B.PROJ, B.JAN), E.load(B.PROJ, B.FEB)
        bad = C.PROJECTS_DIR / "broken"
        bad.mkdir()
        try:
            (bad / "project.json").write_text("{bad")
            cat_before = K.path().read_text()
            with self.assertRaisesRegex(ValueError, "broken"):
                E.apply_overrides(lambda: B.PROJECTS, ["rot90_d.mov"], {"date": "2031-02-11"})
            ST.update({"homeTimezone": "Europe/London"})
            try:
                with self.assertRaisesRegex(ValueError, "broken"):
                    K.recompute_dates(lambda: B.PROJECTS)
            finally:
                ST.update({"homeTimezone": B.TZ})
            with self.assertRaisesRegex(ValueError, "broken"):
                K.scan(lambda: B.PROJECTS)
            self.assertEqual(K.path().read_text(), cat_before)
            self.assertEqual(E.load(B.PROJ, B.JAN), jan_before)
            self.assertEqual(E.load(B.PROJ, B.FEB), feb_before)
        finally:
            (bad / "project.json").unlink()
            bad.rmdir()

    def test_16c_a_video_from_outside_the_library_folders(self):
        """add_file: catalogued where it is and marked outside, so no month, count or list of the library sees it,
        while a long clip can use it. A scan looks at it where it is; found in a library folder it is that same clip."""
        import subprocess
        from pathlib import Path
        from osad import longclips as LC
        out = Path(B.WORK) / "catalog" / "elsewhere on the disk"
        out.mkdir()
        src = next(e for e in K.entries() if e["meta"].get("creationdate") or e["meta"].get("creationTime"))
        for name in ("Toast.mov", "Speech.mov"):   # the same pictures in files of their own (another size: another video to the catalog)
            subprocess.run([C.FFMPEG, "-v", "error", "-y", "-i", src["path"], "-map", "0", "-c", "copy", "-map_metadata", "0",
                            "-metadata", f"comment={name * 40}", str(out / name)], check=True)
        toast, speech = out / "Toast.mov", out / "Speech.mov"
        before = (len(K.entries()), L.months_overview(B.PROJ), K.summary()["clips"], K.summary()["missingOutside"])
        e = K.add_file(str(toast), B.PROJECTS)
        self.assertEqual((e["id"], e["path"], e["outside"], e.get("missing")), ("Toast.mov", str(toast), True, None))
        self.assertEqual((len(K.entries()), L.months_overview(B.PROJ), K.summary()["clips"], K.summary()["missingOutside"]), before)
        self.assertEqual([x["id"] for x in K.entries(include_outside=True) if x.get("outside")], ["Toast.mov"])
        self.assertNotIn("Toast.mov", [c.name for m in B.PROJ.months() for c in L.month_clips(B.PROJ, m)])
        self.assertEqual(L.get_clip("Toast.mov").path, str(toast))                      # a long clip's source
        self.assertEqual([c.get("outside") for c in LC.candidates() if c["name"] == "Toast.mov"], [True])
        self.assertEqual(K.add_file(str(toast), B.PROJECTS)["id"], "Toast.mov")         # again: the same clip
        self.assertEqual(K.add_file(src["path"], B.PROJECTS)["id"], src["id"])          # a library file is the clip it already is
        self.assertNotIn("outside", K.get(src["id"]))
        self.assertEqual(len(K.entries(include_outside=True)), before[0] + 1)
        # a dropped file is known by name and size only: the catalog first, then wherever Spotlight says it is
        size = toast.stat().st_size
        self.assertEqual([x["id"] for x in K.locate("Toast.mov", size)], ["Toast.mov"])
        self.assertEqual(K.locate("Toast.mov", size + 1), [])
        self.assertEqual(K.find_dropped("Toast.mov", size, B.PROJECTS, where=lambda *a: self.fail("not asked"))["id"], "Toast.mov")
        self.assertIsNone(K.find_dropped("Speech.mov", speech.stat().st_size, B.PROJECTS, where=lambda *a: []))
        got = K.find_dropped("Speech.mov", speech.stat().st_size, B.PROJECTS, where=lambda n, s: [str(speech)])
        self.assertEqual((got["id"], got["outside"]), ("Speech.mov", True))
        self.assertIsNone(K.find_dropped("Two.mov", 5, B.PROJECTS, where=lambda n, s: [str(speech), str(toast)]))   # two different videos: no telling
        for bad in (str(out / "nope.mov"), str(out), "relative.mov", str(B.PROJ.renders_dir / "full-4k.mp4")):
            with self.assertRaises(ValueError, msg=bad):
                K.add_file(bad, B.PROJECTS)
        (out / "notes.txt").write_text("x")
        (out / "broken.mov").write_text("not a video")
        for bad in ("notes.txt", "broken.mov"):
            with self.assertRaises(ValueError, msg=bad):
                K.add_file(str(out / bad), B.PROJECTS)
        # a scan leaves it where it is, and notices when it goes
        res = K.scan(B.PROJECTS)
        self.assertEqual((res["new"], res["clips"], K.get("Toast.mov").get("missing"), K.get("Toast.mov")["outside"]), (0, before[2], None, True))
        os.remove(speech)
        K.scan(B.PROJECTS)
        self.assertEqual((K.get("Speech.mov").get("missing"), K.summary()["missingOutside"]), (True, before[3]))
        self.assertEqual(K.forget_missing(outside=True), 0)     # "left over from a removed folder" does not mean these
        with self.assertRaises(KeyError):
            L.get_clip("Speech.mov")
        # its file turns up in a library folder: the same clip, in its month like any other
        shutil.copy2(toast, SRC / "Toast in the library.mov")
        res = K.scan(B.PROJECTS)
        e = K.get("Toast.mov")
        self.assertEqual((res["new"], res["clips"], e["path"], "outside" in e), (0, before[2] + 1, str(SRC / "Toast in the library.mov"), False))
        self.assertIn("Toast.mov", [x["id"] for x in K.entries()])
        os.remove(SRC / "Toast in the library.mov")             # (and out again, for the tests after this one)
        K.scan(B.PROJECTS)
        self.assertEqual(K.forget_missing(), 2)

    def test_17_nothing_was_written_into_the_source_folder(self):
        with self.assertRaises(RuntimeError):
            C.assert_not_source(SRC / "x.json")
        with self.assertRaises(RuntimeError):
            C.assert_not_source(SRC)
        self.assertEqual(C.assert_not_source(B.PROJ.edits_dir / "x.json"), (B.PROJ.edits_dir / "x.json").resolve())
        junk = [p.name for p in SRC.rglob("*") if p.suffix in (".json", ".tmp", ".jpg")]
        self.assertEqual(junk, [])


class ScanQueue(B.Case):
    def test_second_scan_uses_latest_projects(self):
        from threading import Event
        from unittest.mock import patch

        started, release, done = Event(), Event(), Event()
        scanner = K.Scanner()
        passes = []
        def scan(projects, progress):
            passes.append(projects)
            if len(passes) == 1:
                started.set()
                release.wait(5)
            else:
                done.set()
            return dict(new=1, changed=0, reattached=0, duplicates=0)

        with patch.object(K, "scan", scan):
            scanner.start(["first"])
            try:
                self.assertTrue(started.wait(5))
                self.assertEqual(scanner.start(["second"])["state"], "scanning")
            finally:
                release.set()
            self.assertTrue(done.wait(5))
        self.assertEqual(passes, [["first"], ["second"]])


class InterruptedProbe(B.Case):
    def test_incomplete_video_headers(self):
        import subprocess

        source = SRC / "partial.mts"
        data = subprocess.check_output([C.FFMPEG, "-v", "error", "-f", "lavfi", "-i", "color=blue:s=128x192:d=1",
                                        "-c:v", "libx264", "-f", "mpegts", "pipe:1"])
        source.write_bytes(data[:3 * 188])  # transport headers, no picture
        self.addCleanup(source.unlink)
        failure = K.scan(B.PROJECTS)
        self.assertIn(str(source), [f["path"] for f in failure["failed"]])
        # A previous scan may already have catalogued this stream.
        entry = {"id": source.name, "path": str(source), "size": source.stat().st_size,
                 "mtime": source.stat().st_mtime, "date": B.JAN + "-01", "time": "00:00:00", "dateSource": "filetime"}
        self.assertIsNone(L.clip_from(entry, {}))

    def test_invalid_probe_reply_is_named_and_retried(self):
        import subprocess
        from unittest.mock import patch

        source = SRC / "incomplete.mov"
        shutil.copyfile(B.FXS.dir / "v_a.mov", source)
        self.addCleanup(source.unlink)
        with patch.object(subprocess, "run", return_value=subprocess.CompletedProcess([], 0, "{", "")):
            failure = K.scan(B.PROJECTS)
            self.assertIsNone(L.clip_from({"id": source.name, "path": str(source)}, {}))
        self.assertIn(str(source), [f["path"] for f in failure["failed"]])
        K.scan(B.PROJECTS)
        self.assertNotIn(str(source), [f["path"] for f in K.summary()["unreadable"]])

    def test_rescan_retries_after_ffprobe_dies(self):
        import subprocess
        from unittest.mock import patch

        source = SRC / "retry.mov"
        shutil.copyfile(B.FXS.dir / "v_a.mov", source)
        with patch.object(subprocess, "run", return_value=subprocess.CompletedProcess([], -9, "", "")):
            failure = K.scan(B.PROJECTS)
        self.assertIn(str(source), [f["path"] for f in failure["failed"]])
        K.scan(B.PROJECTS)
        self.assertNotIn(str(source), [f["path"] for f in K.summary()["unreadable"]])
        self.assertTrue(K.locate(source.name, source.stat().st_size))

    def test_failed_forget_does_not_discard_overrides(self):
        from unittest.mock import patch
        name = "absent.mov"
        entry = {**K.entries(include_missing=True)[0], "id": name, "path": str(C.DATA.parent / name), "missing": True,
                 "date": "2031-01-01", "time": "00:00:00", "overrides": {"date": "2031-01-02"}}
        K._load()["clips"][name] = entry
        K.save_catalog()
        with patch.object(K, "_save", side_effect=PermissionError), self.assertRaises(PermissionError):
            K.forget_missing(outside=True)
        self.assertEqual(K.get(name), entry)
        K.scan(B.PROJECTS)
        self.assertEqual(json.loads(K.path().read_bytes())["clips"][name]["overrides"], entry["overrides"])


class FirstScan(B.Case):
    def test_no_project_scan_leaves_no_journal_at_shutdown(self):
        from unittest.mock import patch

        # At first launch only the catalog can change. An exit during this
        # atomic replace must not strand a multi-file journal at the root.
        save = K._save
        seen = []

        def during_save():
            seen.append((C.DATA / ".save-journal.json").exists())
            save()

        with patch.object(K, "_save", during_save):
            K.scan([])
        self.assertEqual(seen, [False])
