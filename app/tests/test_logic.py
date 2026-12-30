"""Pure logic, no rendering: crop geometry, the filter chain for rotation and clean aperture, edit-list and
settings validation, capture-date rules, long-clip and year documents, the music layout and mix graph."""
from __future__ import annotations
import dataclasses, json, os, tempfile
from datetime import date, datetime, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

from PIL import Image

from . import base as B
from . import fixtures as FX
from osad import catalog as K, config as C, edits as E, longclips as LC, media, project as P, settings as ST, suggest, year as Y
from osad.library import get_clip

CROP_TABLE = Path(__file__).with_name("crop_table.json")


def setUpModule():
    B.setup_library("all")


class FitGeometry(B.Case):
    def test_fit_rect(self):
        """media.fit_rect: the whole frame scaled to fit inside the output and centred, sizes and offsets even. The
        expected values are worked out by hand."""
        for (uw, uh, W, H), want in (
                ((1920, 1080, 2160, 3840), (2160, 1216, 0, 1312)),   # x 1.125: 1215 high, a tie, goes up to 1216
                ((1080, 1920, 3840, 2160), (1216, 2160, 1312, 0)),
                ((1080, 1920, 2160, 3840), (2160, 3840, 0, 0)),      # the output's shape: all of it
                ((1920, 1080, 3840, 2160), (3840, 2160, 0, 0)),
                ((1440, 1080, 2160, 3840), (2160, 1620, 0, 1110)),   # 4:3
                ((1080, 1080, 2160, 3840), (2160, 2160, 0, 840)),
                ((1080, 1080, 3840, 2160), (2160, 2160, 840, 0)),
                ((606, 1080, 3840, 2160), (1212, 2160, 1314, 0)),
                ((1081, 1919, 2160, 3840), (2160, 3834, 0, 2)),      # 3834.45 high; the 6 px left over: 3 above, the even pixel at or before it is 2
                ((480, 270, 2160, 3840), (2160, 1216, 0, 1312)),     # the size of the source does not matter, only its shape
                ((4000, 10, 2160, 3840), (2160, 6, 0, 1916))):       # 5.4 high: the nearest even number
            got = media.fit_rect(uw, uh, W, H)
            self.assertEqual(got, want, (uw, uh, W, H))
            self.assertTrue(all(v % 2 == 0 for v in got) and got[0] + got[2] <= W and got[1] + got[3] <= H)

    def test_frame_graph(self):
        """The filters that frame a cut. Cropped: one chain, as before fit mode. Whole: the frame at the fit rectangle,
        padded with black or laid over its own blurred, darkened copy; nothing in it converts to RGB."""
        fmt = B.fmt()
        scale = "flags=lanczos+accurate_rnd+full_chroma_int"
        self.assertEqual(media.frame_graph(["transpose=clock"], 1080, 1920, {"crop": {"x": 0.5, "y": 0.5, "zoom": 2}}, fmt, "[v]"),
                         f"[0:v]transpose=clock,crop=540:960:270:480,scale=2160:3840:{scale},setsar=1,format=yuv420p[v]")
        self.assertEqual(media.frame_graph([], 1080, 1920, {"fit": "fit", "crop": {"x": 0, "y": 0, "zoom": 3}}, fmt, "[v]"),
                         f"[0:v]scale=2160:3840:{scale},setsar=1,format=yuv420p[v]", "the output's shape: no background at all")
        self.assertEqual(media.frame_graph([], 1920, 1080, {"fit": "fit"}, B.fmt(fit_bg="black"), "[base]"),
                         f"[0:v]scale=2160:1216:{scale},setsar=1,format=yuv420p,pad=2160:3840:0:1312:color=black,format=yuv420p[base]")
        blur = media.frame_graph(["hflip,vflip"], 1920, 1080, {"fit": "fit"}, fmt, "[base]")
        self.assertEqual(blur, "[0:v]hflip,vflip,format=yuv420p,split[fitf][fitb];"
                               f"[fitf]scale=2160:1216:{scale},setsar=1,format=yuv420p[fitfg];"
                               "[fitb]scale=684:384:flags=area,crop=216:384,gblur=sigma=8.000:steps=2,scale=2160:3840:flags=bicubic,"
                               "lutyuv=y=16+(val-16)*0.6:u=128+(val-128)*0.6:v=128+(val-128)*0.6,setsar=1,format=yuv420p[fitbg];"
                               "[fitbg][fitfg]overlay=0:1312:format=yuv420,format=yuv420p[base]")
        wide = media.frame_graph([], 1080, 1920, {"fit": "fit"}, B.fmt(size=(3840, 2160)), "[v]")
        self.assertIn("[fitb]scale=384:684:flags=area,crop=384:216,", wide)
        self.assertIn("overlay=1312:0:format=yuv420", wide)
        for g in (blur, wide):
            self.assertNotRegex(g, r"rgb|gbrp|format=(?!yuv420p?\b)")


class Geometry(B.Case):
    def test_crop_box_table(self):
        """media.crop_box over the recorded table (tests/crop_table.json: [upright w, upright h, crop, aspect, [w, h, x, y]]).
        The same table is checked against the browser's maths in the parity suite. If the geometry is changed on
        purpose, the table has to be regenerated and the change understood: every render moves with it."""
        table = json.loads(CROP_TABLE.read_text())
        self.assertEqual(len(table), 200)
        for uw, uh, crop, aspect, want in table:
            self.assertEqual(list(media.crop_box(uw, uh, crop, aspect)), want, f"crop_box({uw}, {uh}, {crop})")

    def test_crop_box_by_hand(self):
        """A few cases worked out from the rule itself, not from the code: the window is 9:16, as large as fits,
        shrunk by zoom, even-sized, and placed at x / y of the free space."""
        for (uw, uh, crop), want in [
            ((1080, 1920, None), (1080, 1920, 0, 0)),
            ((1920, 1080, {"x": 0.5}), (608, 1080, 656, 0)),              # 607.5 wide rounds to the even 608
            ((1920, 1080, {"x": 1, "y": 0.5, "zoom": 2}), (304, 540, 1616, 270)),
            ((1080, 1920, {"x": 0.2, "y": 0.8, "zoom": 1.5}), (720, 1280, 72, 512)),
            ((1440, 1920, {"x": 0, "y": 0}), (1080, 1920, 0, 0)),
            ((1000, 1000, {"x": 0.5, "y": 0.5}), (562, 1000, 220, 0)),
            ((1080, 1920, {"zoom": 99}), (360, 640, 360, 640)),           # zoom is clamped to 3
            ((1080, 1920, {"zoom": 0.1, "x": 7, "y": -7}), (1080, 1920, 0, 0)),
        ]:
            self.assertEqual(media.crop_box(uw, uh, crop, 9 / 16), want, f"{uw}x{uh} {crop}")

    def test_crop_box_properties(self):
        for uw, uh, crop, aspect, (w, h, x, y) in json.loads(CROP_TABLE.read_text()):
            self.assertEqual((w % 2, h % 2, x % 2, y % 2), (0, 0, 0, 0))
            self.assertTrue(0 <= x and x + w <= uw and 0 <= y and y + h <= uh, f"window outside the frame: {uw}x{uh} {crop}")
            self.assertLess(abs(w / h - aspect), 0.02, f"not aspect {aspect}: {w}x{h}")

    def test_upright_chain(self):
        """Rotation from the display matrix and the clean-aperture crop, as ffmpeg filters (ffprobe's -90 is what an
        iPhone held upright writes: shown rotated clockwise)."""
        c = dataclasses.replace(get_clip("h_b.mov"), stored_w=1920, stored_h=1440)
        r = lambda rot, clap, w=1920, h=1440: media.upright_chain(dataclasses.replace(c, rotation=rot, clap=clap), w, h)
        self.assertEqual(r(0, None), ([], 1920.0, 1440.0))
        self.assertEqual(r(-90, None), (["transpose=clock"], 1440.0, 1920.0))
        self.assertEqual(r(270, None), (["transpose=clock"], 1440.0, 1920.0))
        self.assertEqual(r(90, None), (["transpose=cclock"], 1440.0, 1920.0))
        self.assertEqual(r(180, None), (["hflip,vflip"], 1920.0, 1440.0))
        self.assertEqual(r(-180, None), (["hflip,vflip"], 1920.0, 1440.0))
        live = {"w": 1744, "h": 1308, "hoff": 0, "voff": 0}          # a Live Photo: 1744x1308 inside 1920x1440
        self.assertEqual(r(0, live), (["crop=1744:1308:88:66"], 1744, 1308))
        self.assertEqual(r(0, live, 960, 720), (["crop=872:654:44:33"], 872, 654))
        off = {"w": 1744.0, "h": 1308.0, "hoff": 2.0, "voff": -3.0}
        self.assertEqual(r(-90, off), (["crop=1744:1308:90:63", "transpose=clock"], 1308, 1744))

    def test_decoded_size_and_strips(self):
        c = dataclasses.replace(get_clip("h_b.mov"), stored_w=1920, stored_h=1080)
        self.assertEqual([media.decoded_size(c, s) for s in (None, 700, 701, 4000)], [(1920, 1080), (700, 394), (700, 394), (1920, 1080)])
        self.assertEqual(media.strip_times(1.0), [0.0, 0.25, 0.5, 0.75])
        self.assertEqual(len(media.strip_times(3.99)), 16)
        self.assertEqual((len(media.strip_times(10)), media.strip_times(10)[:3]), (12, [0.0, 0.8306, 1.6611]))
        self.assertEqual((len(media.dense_times(2.0)), len(media.dense_times(60)), media.dense_times(60)[-1]), (30, 120, 59.9667))
        self.assertEqual(media.raw_input_args(4, 2), ["-f", "rawvideo", "-pix_fmt", "nv12", "-s", "4x2", "-framerate", "30", "-color_range", "tv",
                                                      "-colorspace", "bt709", "-color_primaries", "bt709", "-color_trc", "bt709", "-i", "pipe:0"])

    def test_constants(self):
        self.assertEqual((C.FPS, B.PROJ.out_size()[0], B.PROJ.out_size()[1], C.SAMPLES_PER_FRAME, C.DEFAULT_FRAMES, B.PROJ.year), (30, 2160, 3840, 1600, 30, FX.YEAR))
        self.assertEqual(C.MONTHS, ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"])
        self.assertEqual((media.LABEL_MARGIN_X, media.LABEL_MARGIN_Y, media.LABEL_TRACK_PER, P.LEGACY_LABEL["size"]), (62, 100, 202, 202))
        self.assertTrue(C.OSADAV.exists(), "config finds bin/osadav next to the code, wherever the data folder is")
        self.assertEqual(C.APP_DIR, Path(__file__).resolve().parent.parent)

    def test_label_image(self):
        """The label PNG: full frame, transparent, white text whose box is recorded here (system Helvetica Bold)."""
        for name, want in (("Jan", (66, 3595, 396, 3744)), ("Feb", (77, 3594, 413, 3744)), ("Dec", (77, 3595, 425, 3744))):
            im = Image.open(media.label_png(name, B.PROJ.label, B.PROJ.out_size()))
            self.assertEqual((im.size, im.mode), ((2160, 3840), "RGBA"))
            box = im.getchannel("A").getbbox()
            for g, w in zip(box, want):
                self.assertClose(g, w, 2, f"{name} label box {box}")
            self.assertEqual(im.getpixel((box[0] + 60, 3700))[:3], (255, 255, 255))


LEGACY = P.LEGACY_LABEL
SIZES = ((2160, 3840), (3840, 2160))


def alpha_box(text, style, size=(2160, 3840)):
    return Image.open(media.label_png(text, style, size)).getchannel("A").getbbox()


class Labels(B.Case):
    """The label engine: media.label_png is the only thing that draws a label."""

    def test_default_style_is_the_old_label_byte_for_byte(self):
        """With the style every project starts with, the new engine's picture is the one the old
        code drew (tests/label_baseline.py, frozen), for every month and both shapes. The file's bytes, and the pixels."""
        from . import label_baseline
        self.assertEqual(B.PROJ.label, LEGACY)
        for size in SIZES:
            for name in C.MONTHS:
                old = label_baseline.label_png(name, size, C.TMP_DIR / f"old_{name}_{size[0]}.png")
                new = media.label_png(name, B.PROJ.label, size)
                self.assertEqual(Image.open(new).tobytes(), Image.open(old).tobytes(), f"{name} {size}: pixels")
                self.assertEqual(new.read_bytes(), old.read_bytes(), f"{name} {size}: file")
                old.unlink()

    def test_pattern_table(self):
        """Every token, on Thursday 4 June 2026, day 155 of a project that starts on 1 January."""
        day = date(2026, 6, 4)
        for pattern, want in (("", ""), ("{MMM}", "Jun"), ("{MMMM}", "June"), ("{M}", "6"), ("{yyyy}", "2026"), ("{yy}", "26"),
                              ("{d}", "4"), ("{dd}", "04"), ("{EEE}", "Thu"), ("{EEEE}", "Thursday"), ("{n}", "155"),
                              ("{MMM} {d}", "Jun 4"), ("{MMMM} {d}", "June 4"), ("{d} {MMM}", "4 Jun"), ("{M}/{d}", "6/4"),
                              ("{EEE} {MMM} {d}", "Thu Jun 4"), ("Day {n}", "Day 155"), ("{d}{d}.{yy}!", "44.26!"), ("plain", "plain")):
            self.assertEqual(P.label_text(pattern, day, 155), want, pattern)
            self.assertEqual(P.label_style({"pattern": pattern})["pattern"], pattern)
        self.assertEqual(P.label_text("{dd}", date(2026, 12, 25), 1), "25")
        self.assertEqual([P.label_text("{EEE}", date(2026, 6, d), 1) for d in range(1, 8)], ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"])
        self.assertEqual(set(P.PRESETS), {"", "{MMM}", "{MMM} {d}", "{MMMM} {d}", "{d} {MMM}", "{M}/{d}", "{EEE} {MMM} {d}", "Day {n}"})
        self.assertEqual(sorted(P.TOKENS), sorted(["MMM", "MMMM", "M", "yyyy", "yy", "d", "dd", "EEE", "EEEE", "n"]))

    def test_label_of_a_clip_is_the_pattern_on_its_project_day(self):
        """label_for: the clip's project day, and {n} counted from the project's first day."""
        def proj(pattern, **kw):
            return P.replace_label(dataclasses.replace(B.PROJ, **kw), {**LEGACY, "pattern": pattern})
        e = {"date": "2031-01-06", "time": "09:30:00"}
        self.assertEqual(B.PROJ.label_for(e), "Jan")
        self.assertEqual(proj("{EEE} {d} · {n}").label_for(e), "Mon 6 · 6")
        self.assertEqual(proj("Day {n}", start=date(2031, 1, 6)).label_for(e), "Day 1")
        self.assertEqual(proj("").label_for(e), "")
        night = {"date": "2031-02-01", "time": "01:10:00"}
        self.assertEqual((proj("{MMM} {d}").label_for(night), proj("{MMM} {d}", day_starts_at=4).label_for(night)), ("Feb 1", "Jan 31"))
        moved = {**night, "overrides": {"date": "2031-03-09", "time": "03:59:59"}}       # an overridden date rolls back too
        self.assertEqual(proj("{MMMM} {d}", day_starts_at=4).label_for(moved), "March 8")
        self.assertEqual(proj("{MMM} {d}").label_on("2031-12-31"), "Dec 31")

    def test_style_validation(self):
        self.assertEqual(P.label_style(None), LEGACY)
        self.assertEqual(P.label_style({"size": 120.4, "color": "#FFAA00", "pattern": "  {d}  ", "later": 1}),
                         {**LEGACY, "size": 120, "color": "#ffaa00", "pattern": "{d}"})
        for bad, msg in (({"pattern": "{x}"}, r"\{x\} is not one of"), ({"pattern": "a{"}, "not part of a"), ({"pattern": "}"}, "not part of a"),
                         ({"pattern": "x" * 61}, "at most 60"), ({"pattern": "a\nb"}, "one line"), ({"pattern": 3}, "one line"),
                         ({"position": "middle"}, "position must be one of bottom-left, bottom-center, bottom-right, top-left, top-right"),
                         ({"size": 39}, "size must be a number from 40 to 600"), ({"size": 601}, "size must be"), ({"size": True}, "size must be"),
                         ({"size": "202"}, "size must be"), ({"font": "Helvetica"}, "font must be"), ({"font": {"family": "A"}}, "font must be"),
                         ({"font": {"family": " ", "style": "Bold"}}, "font must be"), ({"color": "white"}, "color must be #rrggbb"),
                         ({"color": "#fff"}, "color must be"), ({"shadow": 1}, "shadow must be true or false"), ({"outline": "no"}, "outline must be"),
                         ([], "label must be an object")):
            with self.assertRaisesRegex(ValueError, msg, msg=str(bad)):
                P.label_style(bad)
        with self.assertRaisesRegex(ValueError, "cannot change: video.label.later"):
            P.label_style({"later": 1}, strict=True)
        with self.assertRaisesRegex(ValueError, "label pattern"):      # a project.json with a bad label is a broken project
            P.from_doc({**P.new_doc("x", "x", "2031-01-01", "2031-12-31"), "video": {"label": {"pattern": "{nope}"}}}, Path("/x/x"))

    def test_positions(self):
        """Left: the pen origin 62 px from the edge (as measured). Right: the ink ends 62 px from the edge. Centre: the
        ink is centred. Bottom: the baseline 100 px above the edge. Top: the capitals' top 100 px below it. The letters
        themselves are the same picture in every position."""
        for W, H in SIZES:
            box = {pos: alpha_box("Hx", {**LEGACY, "position": pos}, (W, H)) for pos in P.POSITIONS}
            self.assertEqual(sorted(box), sorted(["bottom-left", "bottom-center", "bottom-right", "top-left", "top-right"]))
            l, t, r, b = box["bottom-left"]
            self.assertTrue(62 <= l <= 62 + 20, box)
            self.assertEqual(b, H - 100)
            for pos, got in box.items():
                self.assertEqual((got[2] - got[0], got[3] - got[1]), (r - l, b - t), f"{pos}: the same letters")
                self.assertEqual(got[3] if pos.startswith("bottom") else got[1], H - 100 if pos.startswith("bottom") else 100, pos)
            self.assertEqual((box["top-left"][0], box["bottom-right"][2], box["top-right"][2]), (l, W - 62, W - 62))
            self.assertClose(box["bottom-center"][0] + box["bottom-center"][2], W, 1, "centred")
            ref = Image.open(media.label_png("Hx", LEGACY, (W, H))).getchannel("A").crop(box["bottom-left"]).tobytes()
            for pos in P.POSITIONS:
                self.assertEqual(Image.open(media.label_png("Hx", {**LEGACY, "position": pos}, (W, H))).getchannel("A").crop(box[pos]).tobytes(), ref, pos)

    def test_text_wider_than_the_frame_is_still_placed_by_all_of_its_ink(self):
        """Right and centre are measured on the whole text, not on what the frame leaves of it: twelve W at 300 px are
        wider than a portrait frame, and their right end must still be 62 px from the right edge."""
        wide = {**LEGACY, "size": 300}
        text = "W" * 12
        self.assertEqual(alpha_box(text, wide)[2], 2160, "on the left it runs off the frame")
        l, _, r, _ = alpha_box(text, {**wide, "position": "bottom-right"})
        self.assertEqual((l, r), (0, 2160 - 62))
        one = alpha_box("W", {**wide, "position": "bottom-right"})
        im = Image.open(media.label_png(text, {**wide, "position": "bottom-right"}, (2160, 3840))).getchannel("A")
        self.assertEqual(im.crop(one).tobytes(), Image.open(media.label_png("W", {**wide, "position": "bottom-right"}, (2160, 3840))).getchannel("A").crop(one).tobytes(),
                         "the last letter is where a single one would be")
        self.assertEqual(alpha_box(text, {**wide, "position": "bottom-center"})[::2], (0, 2160))
        mid = Image.open(media.label_png(text, {**wide, "position": "bottom-center"}, (2160, 3840))).getchannel("A")
        cols = [x for x in range(2160) if mid.crop((x, 3400, x + 1, 3760)).getbbox()]
        self.assertClose(cols[0] + cols[-1], 2159, 2, "cut off equally on both sides")

    def test_size_colour_shadow_outline(self):
        base = alpha_box("Jan", LEGACY)
        half = alpha_box("Jan", {**LEGACY, "size": 101})
        self.assertClose((half[3] - half[1]) / (base[3] - base[1]), 0.5, 0.02, "half the size, half the height")
        self.assertClose(half[3], base[3], 3, "the baseline stays 100 px above the bottom (the J dips a little below it)")
        self.assertEqual(alpha_box("H", {**LEGACY, "size": 101})[3], alpha_box("H", LEGACY)[3])
        im = Image.open(media.label_png("Jan", {**LEGACY, "color": "#ff8800"}, (2160, 3840)))
        self.assertEqual(im.getchannel("A").tobytes(), Image.open(media.label_png("Jan", LEGACY, (2160, 3840))).getchannel("A").tobytes())
        self.assertEqual(im.getpixel((145, 3660)), (255, 136, 0, 255), "inside the stem of the J")
        for k in ("shadow", "outline"):
            im = Image.open(media.label_png("Jan", {**LEGACY, k: True}, (2160, 3840)))
            box = im.getchannel("A").getbbox()
            self.assertTrue(box[0] < base[0] and box[2] > base[2] and box[3] > base[3], f"{k} reaches beyond the letters: {box} vs {base}")
            self.assertEqual(im.getpixel((145, 3660)), (255, 255, 255, 255), f"{k}: the letters stay as they were")
            edge = im.getpixel((box[0] + 1, (base[1] + base[3]) // 2 + 60))
            self.assertEqual(edge[:3] if edge[3] else (0, 0, 0), (0, 0, 0), f"{k} is dark")
        self.assertIsNone(media.label_png("", LEGACY, (2160, 3840)), "no text, no picture")
        self.assertIsNone(media.label_overlay("", LEGACY, (2160, 3840)), "no text, no overlay")

    def test_the_overlay_is_the_label_without_its_empty_part(self):
        for text, style, size in (("Jan", LEGACY, (2160, 3840)), ("Jan", {**LEGACY, "shadow": True, "outline": True, "color": "#ff8800"}, (3840, 2160)),
                                  ("Hx", {**LEGACY, "position": "top-right"}, (2160, 3840)), ("  ", LEGACY, (2160, 3840))):
            with self.subTest(text=text, position=style["position"], size=size):
                full = Image.open(media.label_png(text, style, size))
                path, x, y = media.label_overlay(text, style, size)
                part = Image.open(path)
                self.assertEqual([v % 2 for v in (x, y, *part.size)], [0, 0, 0, 0], "even, for 4:2:0 chroma")
                back = Image.new("L", size, 0)
                back.paste(part.getchannel("A"), (x, y))
                self.assertEqual(back.tobytes(), full.getchannel("A").tobytes(), "nothing visible is lost or moved")
                self.assertEqual(part.convert("RGBA").tobytes(), full.convert("RGBA").crop((x, y, x + part.width, y + part.height)).tobytes())
                self.assertEqual(media.label_overlay(text, style, size), (path, x, y), "the cached one says the same")

    def test_scaled_copies_and_cache_names(self):
        full = media.label_png("Jan", LEGACY, (2160, 3840))
        self.assertEqual(full.parent, C.LABEL_DIR)
        self.assertEqual(media.label_png("Jan", dict(LEGACY), (2160, 3840)), full)
        for w, want in ((480, (480, 853)), (91, (90, 160)), (5000, (2160, 3840)), (None, (2160, 3840))):
            self.assertEqual(Image.open(media.label_png("Jan", LEGACY, (2160, 3840), w)).size, want)
        self.assertEqual(Image.open(media.label_png("Jan", LEGACY, (3840, 2160), 960)).size, (960, 540))
        small = Image.open(media.label_png("Jan", LEGACY, (2160, 3840), 540)).getchannel("A").point(lambda v: 255 if v > 64 else 0).getbbox()
        for g, w in zip(small, (66, 3595, 396, 3744)):
            self.assertClose(g, w / 4, 2, f"the scaled copy is the same picture: {small}")
        others = {media.label_png("Jan", s, z) for s, z in (({**LEGACY, "size": 200}, (2160, 3840)), (LEGACY, (3840, 2160)),
                                                             ({**LEGACY, "position": "top-left"}, (2160, 3840)))}
        self.assertEqual(len(others | {full, media.label_png("Feb", LEGACY, (2160, 3840))}), 5)

    def test_style_key(self):
        """Everything that changes the look changes the key; the pattern does not (its text is keyed beside it)."""
        k = media.label_style_key(LEGACY)
        self.assertEqual(media.label_style_key({**LEGACY, "pattern": "{d}"}), k)
        for change in ({"position": "top-right"}, {"size": 200}, {"color": "#fffffe"}, {"shadow": True}, {"outline": True},
                       {"font": {"family": "Helvetica", "style": "Regular"}}):
            self.assertNotEqual(media.label_style_key({**LEGACY, **change}), k, change)

    def test_font_resolver(self):
        r = media.resolve_font({"family": "Helvetica", "style": "Bold"})
        self.assertEqual((r["file"], r["index"], r["family"], r["style"], r["exact"]), ("/System/Library/Fonts/Helvetica.ttc", 1, "Helvetica", "Bold", True))
        self.assertEqual(media.resolve_font({"family": "helvetica", "style": "bold"})["file"], r["file"], "names are matched whatever their case")
        self.assertEqual(media.font_id(LEGACY["font"]), [r["file"], 1, int(os.stat(r["file"]).st_mtime)])
        missing = {"family": "No Such Font 123", "style": "Bold"}
        m = media.resolve_font(missing)
        self.assertEqual((m["file"], m["index"], m["family"], m["exact"]), (r["file"], 1, "Helvetica", False), "Helvetica stands in")
        self.assertEqual(media.resolve_font({"family": "No Such Font 123", "style": "Wobbly"})["style"], "Bold")
        self.assertEqual(media.label_style_key({**LEGACY, "font": missing}), media.label_style_key(LEGACY), "the stand-in draws the same pixels")
        self.assertEqual(alpha_box("Jan", {**LEGACY, "font": missing}), alpha_box("Jan", LEGACY))
        dirs, found = media.FONT_DIRS, dict(media._font_found)
        try:      # no fonts at all: Pillow's own face, and still a picture
            media.FONT_DIRS = ()
            media._font_found.clear()
            none = {"family": "Nowhere", "style": "Bold"}
            self.assertEqual(media.resolve_font(none), {"file": None, "index": 0, "family": "built-in", "style": "", "exact": False})
            self.assertEqual(media.font_id(none), ["built-in"])
            self.assertIsNotNone(media.load_font(none, 150).getbbox("Jan"))
        finally:
            media.FONT_DIRS = dirs
            media._font_found.clear()
            media._font_found.update(found)


class EditLists(B.Case):
    def test_draft_survives_save_without_changing_the_movie(self):
        from osad import render

        pick = B.pick("h_b.mov", 7, x=0.25, zoom=1.5)
        kept = E.normalise({"picks": [pick]}, B.JAN)
        self.assertNotIn("draft", kept["picks"][0])
        for value in (False, "true", 1, None):
            self.assertEqual(E.normalise({"picks": [dict(pick, draft=value)]}, B.JAN), kept)
        path = C.DATA / "draft-test.json"
        E.save(B.PROJ, B.JAN, {"picks": [dict(pick, draft=True)]}, path)
        drafts = E.load(B.PROJ, B.JAN, path)["picks"]
        self.assertEqual(drafts, [dict(kept["picks"][0], draft=True)])
        self.assertEqual(render.month_key(B.PROJ, drafts), render.month_key(B.PROJ, kept["picks"]))

    def test_normalise_clamps_and_fills(self):
        doc = E.normalise({"customOrder": 1, "hidden": ["b.mov", "a.mov", "a.mov", "x/y.mov", 5, ""], "picks": [
            {"source": "h_b.mov", "inFrame": 12.6, "frames": 1000, "crop": {"x": -1, "y": 2, "zoom": 9}, "gain": 99, "order": 2, "note": "n" * 600},
            {"source": "h_b.mov", "in": 0.5, "order": 1, "id": "keep", "gain": 0.04},
            {"source": "h_b.mov", "inFrame": "junk", "frames": "junk", "crop": {"x": "junk"}, "order": 3, "gain": -99},
            {"source": "../etc/passwd"}, {"source": ""}, {"inFrame": 3}]}, B.JAN)
        self.assertEqual((doc["month"], doc["format"], doc["fps"], doc["customOrder"]), (B.JAN, "osad-edit-list/2", 30, True))
        self.assertEqual(doc["hidden"], ["a.mov", "b.mov"])
        a, b, c = doc["picks"]
        self.assertEqual(a, {"id": "keep", "source": "h_b.mov", "in": 0.5, "inFrame": 15, "frames": 30,
                             "crop": {"x": 0.5, "y": 0.5, "zoom": 1.0}, "order": 1, "note": ""})
        self.assertEqual((b["inFrame"], b["in"], b["frames"], b["crop"], b["gain"], len(b["note"])),
                         (13, 0.4333, 300, {"x": 0.0, "y": 1.0, "zoom": 3.0}, 24.0, 500))
        self.assertTrue(b["id"].startswith("p_") and len(b["id"]) == 10)
        self.assertEqual((c["inFrame"], c["frames"], c["crop"], c["gain"], c["order"]), (0, 30, {"x": 0.5, "y": 0.5, "zoom": 1.0}, -24.0, 3))

    def test_fit_is_kept_only_when_set(self):
        """The field "fit": "fit" shows the whole frame; absent means cropped, so a file from before loads and is written
        back without the key. The crop stays with a pick shown whole."""
        mk = lambda i, **more: {"id": i, "source": "h_b.mov", "inFrame": 0, "crop": {"x": 0.2, "y": 0.5, "zoom": 2}, **more}   # noqa: E731
        doc = E.normalise({"format": "osad-edit-list/1", "picks": [mk("a", fit="fit"), mk("b", fit="crop"), mk("c"), mk("d", fit=True), mk("e", fit="FIT")]}, B.JAN)
        self.assertEqual([(p["id"], p.get("fit"), "fit" in p) for p in doc["picks"]],
                         [("a", "fit", True), ("b", None, False), ("c", None, False), ("d", None, False), ("e", None, False)])
        self.assertEqual(doc["picks"][0]["crop"], {"x": 0.2, "y": 0.5, "zoom": 2.0})
        self.assertEqual(E.normalise(doc, B.JAN), doc)
        self.assertEqual((media.is_fit(doc["picks"][0]), media.is_fit(doc["picks"][1])), (True, False))

    def test_smooth_live_photos(self):
        """video.smoothLive: off unless set, true or false only. It applies to Live Photos and nothing else, and a pick
        or long clip opts out with "smooth": "off", stored only then."""
        video = B.PROJ.public()["video"]
        self.assertEqual((B.PROJ.smooth_live, video["smoothLive"], B.PROJ.fmt.smooth_live), (False, False, False))
        for bad in (1, "on", None):
            with self.assertRaisesRegex(ValueError, "smoothLive must be true or false"):
                dataclasses.replace(B.PROJ, smooth_live=bad)
        on, clip = B.fmt(smooth_live=True), get_clip("v_a.mov")
        live = dataclasses.replace(clip, live=True)
        got = [media.is_smooth(*a) for a in (({}, live, on), ({"smooth": "off"}, live, on), ({}, clip, on), ({}, live, B.PROJ.fmt))]
        self.assertEqual(got, [True, False, False, False])
        mk = lambda i, **more: {"id": i, "source": "h_b.mov", "inFrame": 0, **more}   # noqa: E731
        doc = E.normalise({"picks": [mk("a", smooth="off"), mk("b", smooth="on"), mk("c", smooth=False), mk("d")]}, B.JAN)
        self.assertEqual([(p["id"], p.get("smooth")) for p in doc["picks"]], [("a", "off"), ("b", None), ("c", None), ("d", None)])
        self.assertEqual(E.normalise(doc, B.JAN), doc)

    def test_filming_order_unless_custom(self):
        picks = [{"id": "late", "source": "fps24_h.mov", "inFrame": 0, "order": 1},      # Jan 12
                 {"id": "b2", "source": "h_b.mov", "inFrame": 20, "order": 2},           # Jan 6
                 {"id": "b1", "source": "h_b.mov", "inFrame": 5, "order": 3},
                 {"id": "nocat", "source": "zzz.mov", "inFrame": 0, "order": 4}]          # not in the catalog: sorts by its name
        self.assertEqual([p["id"] for p in E.normalise({"picks": picks}, B.JAN)["picks"]], ["b1", "b2", "late", "nocat"])
        got = E.normalise({"picks": picks, "customOrder": True}, B.JAN)["picks"]
        self.assertEqual([(p["id"], p["order"]) for p in got], [("late", 1), ("b2", 2), ("b1", 3), ("nocat", 4)])

    def test_round_trip(self):
        doc = {"customOrder": False, "hidden": ["h_b.mov"], "picks": [
            B.pick("h_b.mov", 7, frames=45, x=0.1234, y=0.9, zoom=1.75, gain=-4.5, note="hello"), B.pick("fps24_h.mov", 3)]}
        once = E.normalise(doc, B.JAN)
        self.assertEqual(E.normalise(once, B.JAN), once)
        saved = E.save(B.PROJ, B.MAR, doc)       # (nothing is dated March in the tiny set but filetime_k; the list is just stored)
        self.assertEqual({k: v for k, v in saved.items() if k != "updated"}, {**once, "month": B.MAR})
        on_disk = json.loads(E.edits_path(B.PROJ, B.MAR).read_text())
        self.assertEqual(on_disk, saved)
        self.assertEqual(E.load(B.PROJ, B.MAR), {**once, "month": B.MAR})
        self.assertEqual(E.load(B.PROJ, f"{FX.YEAR}-11"), E.empty(f"{FX.YEAR}-11"))
        self.assertEqual(list(B.PROJ.edits_dir.glob(".*.tmp")), [])

    def test_history_snapshot_of_the_previous_version(self):
        m = f"{FX.YEAR}-12"
        E.save(B.PROJ, m, {"picks": [B.pick("h_b.mov", 1)]})
        first = E.edits_path(B.PROJ, m).read_bytes()
        E.save(B.PROJ, m, {"picks": [B.pick("h_b.mov", 2)]})
        snaps = sorted(B.PROJ.history_dir.glob(f"{m}.*.json"))
        self.assertEqual(len(snaps), 1)
        self.assertEqual(snaps[0].read_bytes(), first)
        E.save(B.PROJ, m, {"picks": [B.pick("h_b.mov", 3)]})       # within 90 s of the last snapshot: no new one
        self.assertEqual(len(list(B.PROJ.history_dir.glob(f"{m}.*.json"))), 1)

    def test_bad_month_names(self):
        for m in ("2031-13", "2031-1", "31-01", "2031-00", "../x"):
            with self.assertRaises(ValueError):
                E.edits_path(B.PROJ, m)


class Settings(B.Case):
    def base(self):
        """A library with two people and a camera each (a new one has neither: test_defaults)."""
        return {**ST.defaults(), "people": [dict(p) for p in B.PEOPLE], "cameras": {"Cam 1": "ANA", "Cam 2": "BEN", "Cam 3": None}}

    def test_defaults(self):
        """A new library has no folders, nobody and no cameras, and the machine's time zone."""
        self.assertEqual(ST.defaults(), {"folders": [], "people": [], "cameras": {}, "homeTimezone": ST.system_timezone(), "convertVideos": True})
        ZoneInfo(ST.system_timezone())   # a zone zoneinfo knows, whatever this machine is set to
        with tempfile.TemporaryDirectory() as d:
            link = os.path.join(d, "localtime")
            os.symlink("/var/db/timezone/zoneinfo/Europe/Paris", link)     # where macOS points it; the target need not exist
            self.assertEqual(ST.system_timezone(link), "Europe/Paris")
            os.remove(link)
            self.assertEqual(ST.system_timezone(link), "UTC", "no such file")
            os.symlink("/usr/share/zoneinfo/Mars/Olympus", link)
            self.assertEqual(ST.system_timezone(link), "UTC", "a zone zoneinfo does not know")
            os.remove(link)
            Path(link).write_bytes(b"TZif")                               # a copy, not a link: no name to read
            self.assertEqual(ST.system_timezone(link), "UTC")

    def test_accepts(self):
        b = self.base()
        v = ST.validate
        self.assertEqual(v({}, b), b)
        self.assertEqual(v({"homeTimezone": "Europe/Paris"}, b)["homeTimezone"], "Europe/Paris")
        self.assertEqual(v({"folders": ["/a/b/", "/a/b", " /c/../d "]}, b)["folders"], ["/a/b", "/d"])
        self.assertEqual(v({"folders": ["/var/tmp", "/private/var/tmp"]}, b)["folders"], ["/var/tmp"], "symlink duplicate")
        with self.assertRaisesRegex(ValueError, "is already inside"):
            v({"folders": ["/var/tmp", "/private/var/tmp/sub"]}, b)
        got = v({"people": [{"name": "Zoë Q"}, {"id": "ANA", "name": " Ana ", "color": "#ABCDEF"}, {"name": "zoe q"}]}, b)
        self.assertEqual(got["people"], [{"id": "ZOE_Q", "name": "Zoë Q", "color": "#9aa0a6"}, {"id": "ANA", "name": "Ana", "color": "#abcdef"},
                                         {"id": "ZOE_Q_2", "name": "zoe q", "color": "#9aa0a6"}])
        # people removed in the same request lose their cameras
        self.assertEqual(got["cameras"], {"Cam 1": "ANA", "Cam 2": None, "Cam 3": None})
        self.assertEqual(v({"cameras": {"Cam": "BEN", "Other": None}}, b)["cameras"], {"Cam": "BEN", "Other": None})

    def test_rejects(self):
        b = self.base()
        root = str(C.DATA)
        for patch, msg in [
            ([], "settings must be an object"), ({"nope": 1}, "unknown settings: nope"),
            ({"folders": "x"}, "folders must be a list"), ({"folders": ["relative/path"]}, "must be an absolute path"),
            ({"folders": [""]}, "non-empty path"), ({"folders": [root]}, "cannot contain or be inside the data folder"),
            ({"folders": [root + "/cache"]}, "cannot contain or be inside"), ({"folders": ["/"]}, "cannot contain or be inside"),
            ({"folders": ["/a", "/a/b"]}, "is already inside"),
            ({"people": {}}, "people must be a list"), ({"people": ["x"]}, "each person must be an object"),
            ({"people": [{"name": ""}]}, "a new person needs a name"), ({"people": [{"id": "has space", "name": "x"}]}, "person id must be"),
            ({"people": [{"id": "A", "name": "x"}, {"id": "a", "name": "y"}]}, "duplicate person id"),
            ({"people": [{"id": "A", "name": "x", "color": "red"}]}, "color must be #rrggbb"),
            ({"cameras": []}, "cameras must be an object"), ({"cameras": {"Cam": "NOBODY"}}, "unknown person"),
            ({"cameras": {" ": None}}, "camera key cannot be empty"),
            ({"homeTimezone": "Mars/Olympus"}, "unknown timezone"), ({"convertVideos": "no"}, "convertVideos must be"), ({"orientation": "all"}, "unknown settings: orientation"),
            ({"renderQuality": 75}, "unknown settings: renderQuality"),   # both are the project's now (Projects below)
        ]:
            with self.assertRaisesRegex(ValueError, msg, msg=str(patch)):
                ST.validate(patch, b)

    def test_person_id(self):
        self.assertEqual([ST.person_id(n, t) for n, t in (("Zoë", []), ("ana", ["ANA"]), ("ana", ["ana", "ANA_2"]), ("!!!", []), ("a b-c", []))],
                         ["ZOE", "ANA_2", "ANA_3", "P", "A_B_C"])

    def test_update_writes_the_file_and_bumps_the_generation(self):
        g = ST.generation()
        ST.update({"homeTimezone": ST.get()["homeTimezone"]})   # no change: no write, same generation
        self.assertEqual(ST.generation(), g)
        ST.update({"people": ST.get()["people"] + [{"name": "Temp"}]})
        self.assertEqual(ST.generation(), g + 1)
        self.assertEqual(json.loads(ST.path().read_text()), ST.get())
        with self.assertRaises(ValueError):
            ST.update({"homeTimezone": "Mars/Olympus"})
        self.assertEqual(ST.generation(), g + 1)
        ST.update({"people": [p for p in ST.get()["people"] if p["id"] != "TEMP"]})

    def reload(self, text: str) -> dict:
        ST.path().write_text(text)
        ST._cur = None
        return ST.get()

    def test_a_bad_file_on_disk_never_wedges_get_or_update(self):
        """Unknown keys, a folder that now holds the data folder, a bad value: left out on load, so the app and the
        PUT that fixes things still work; an unparseable file is moved aside, not lost."""
        keep = ST.path().read_text()
        root = str(C.DATA.resolve())
        try:
            src = ST.get()["folders"]
            got = self.reload(json.dumps({"folders": src + [os.path.dirname(root), src[0] + "/sub"], "orientation": "all",
                                          "renderQuality": 75, "homeTimezone": "Mars/Olympus",
                                          "people": [{"id": "ME", "name": "Me"}], "cameras": {"Cam": "ME"}}))
            self.assertEqual(got["folders"], src)
            self.assertEqual((got["homeTimezone"], got["people"], got["cameras"]),
                             (ST.defaults()["homeTimezone"], [{"id": "ME", "name": "Me", "color": "#9aa0a6"}], {"Cam": "ME"}))
            new = ST.update({"homeTimezone": "Europe/Paris"})
            self.assertEqual(json.loads(ST.path().read_text()), new, "the next change writes the cleaned file")
            self.assertEqual(self.reload("{not json")["folders"], [])
            aside = list(ST.path().parent.glob("settings.json.broken-*"))
            self.assertEqual([p.read_text() for p in aside], ["{not json"])
            for p in aside:
                p.unlink()
        finally:
            self.reload(keep)


class Tools(B.Case):
    """Where ffmpeg is looked for (osad/tools.py) and the start-up check (osad/preflight.py)."""

    def test_find_tool_order(self):
        from osad.tools import find_tool
        with tempfile.TemporaryDirectory() as d:
            on_path, brew, local = (os.path.join(d, n) for n in ("path", "brew", "local"))
            for folder in (on_path, brew, local):
                os.mkdir(folder)
                Path(folder, "ffmpeg").write_text("#!/bin/sh\n")
                os.chmod(os.path.join(folder, "ffmpeg"), 0o755)
            f = lambda env, dirs=(brew, local): find_tool("ffmpeg", "OSAD_FFMPEG", env, dirs)
            self.assertEqual(f({"OSAD_FFMPEG": "/x/ffmpeg", "PATH": on_path}), "/x/ffmpeg", "the environment's, found or not")
            self.assertEqual(f({"OSAD_FFMPEG": " ", "PATH": on_path}), os.path.join(on_path, "ffmpeg"), "then PATH")
            self.assertEqual(f({"PATH": "/nowhere"}), os.path.join(brew, "ffmpeg"), "then the first folder that has it")
            self.assertEqual(f({}), os.path.join(brew, "ffmpeg"))
            os.chmod(os.path.join(brew, "ffmpeg"), 0o644)     # not a program
            self.assertEqual(f({}), os.path.join(local, "ffmpeg"))
            os.remove(os.path.join(local, "ffmpeg"))
            self.assertEqual(f({}), os.path.join(brew, "ffmpeg"), "nowhere: where it would be, for the error to name")
        self.assertEqual((C.FFMPEG, C.FFPROBE), (FX.FFMPEG, FX.FFPROBE), "the tests use the app's own ffmpeg")

    def test_launch_options(self):
        import subprocess
        import sys

        # Check the real preflight with an explicit, missing ffprobe. Never bind the editor port.
        with tempfile.TemporaryDirectory() as d:
            folder = Path(d).resolve()
            data = folder / "test data"
            env = dict(os.environ, OSAD_DATA=str(data), OSAD_POINTER=str(folder / "pointer"),
                       OSAD_PYTHON=sys.executable, OSAD_PORT="0", OSAD_FFPROBE=str(folder / "missing"))
            launcher = C.APP_DIR / "run.sh"
            check = subprocess.run([launcher, "--check"], env=env, capture_output=True, text=True, timeout=15)
            self.assertEqual(check.returncode, 2)
            self.assertIn("ffprobe: not found (looked for " + env["OSAD_FFPROBE"], check.stdout + check.stderr)

            # Record what would reach uvicorn without launching it or opening a browser.
            recorder = folder / "record"
            recorder.write_text('#!/bin/sh\nif [ "$1" = "-m" ]; then echo "$OSAD_DATA $*"; fi\n')
            recorder.chmod(0o755)
            env.update(OSAD_PYTHON=str(recorder), OSAD_DATA=str(folder / "other"))
            run = subprocess.run([launcher, "--data", data], env=env, capture_output=True, text=True, timeout=15)
            self.assertEqual(run.returncode, 0, run.stderr)
            self.assertIn(str(data) + " -m osad.preflight --quiet", run.stdout)
            self.assertIn(str(data) + " -m uvicorn osad.server:app --host 127.0.0.1 --port 0 ", run.stdout)

    def test_launch_reports_failures_to_the_page(self):
        import shutil
        import subprocess
        import sys

        # Run the real checks, but have a stand-in for uvicorn print what the page can show.
        with tempfile.TemporaryDirectory() as d:
            folder = Path(d).resolve()
            recorder = folder / "record"
            recorder.write_text('#!/bin/sh\nif [ "$2" = uvicorn ]; then echo "page=$OSAD_START_ERROR"; exit; fi\n'
                                'exec "$REAL_PYTHON" "$@"\n')
            recorder.chmod(0o755)
            env = dict(os.environ, OSAD_DATA=str(folder / "data"), OSAD_POINTER=str(folder / "pointer"), OSAD_PORT="0",
                       REAL_PYTHON=sys.executable, OSAD_PYTHON=str(recorder), OSAD_FFPROBE=str(folder / "missing"))

            def launch(launcher):
                return subprocess.run([launcher], env=env, capture_output=True, text=True, timeout=15)

            result = launch(C.APP_DIR / "run.sh")
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertIn("ffprobe: not found", result.stderr)
            self.assertIn("page=" + result.stderr.strip(), result.stdout)

            env.update(OSAD_FFPROBE=C.FFPROBE, OSAD_START_ERROR="old problem")
            self.assertIn("page=\n", launch(C.APP_DIR / "run.sh").stdout)

            # Force a rebuild in an empty scratch folder with an old SDK.
            for name in ("run.sh", "common.zsh"):
                shutil.copy(C.APP_DIR / name, folder)
            xcrun = folder / "xcrun"
            xcrun.write_text("#!/bin/sh\necho 15.4\n")
            xcrun.chmod(0o755)
            env["PATH"] = d + ":" + os.environ["PATH"]
            result = launch(folder / "run.sh")
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertIn("macOS 26 SDK", result.stderr)
            self.assertIn("page=" + result.stderr.strip(), result.stdout)

    def test_old_python_is_told_which_newer_one_to_use(self):
        import subprocess, sys

        with tempfile.TemporaryDirectory() as d:
            old, new = Path(d, "python3"), Path(d, "python3.19")
            old.write_text('#!/bin/sh\necho 3.9\nexit 1\n')
            new.write_text(f'#!/bin/sh\nexec "{sys.executable}" "$@"\n')
            for tool in (old, new):
                tool.chmod(0o755)
            env = {k: v for k, v in os.environ.items() if k != "OSAD_PYTHON"}
            result = subprocess.run(
                ["zsh", "-c", 'APP="$1/app"; source "$2"; osad_python', "test", d, C.APP_DIR / "common.zsh"],
                env=dict(env, PATH=d + ":/usr/bin:/bin"), capture_output=True, text=True)
        self.assertEqual(result.returncode, 2)
        self.assertIn("is Python 3.9; 3.11 or later is needed", result.stderr)
        self.assertTrue(result.stderr.splitlines()[-1].startswith(f"  {new} -m venv "), result.stderr)
        self.assertNotIn("#", result.stderr)      # zsh does not take a pasted # as a comment

    def test_port_in_use_is_said(self):
        import socket, subprocess, sys

        with tempfile.TemporaryDirectory() as d, socket.socket() as s:
            s.bind(("127.0.0.1", 0))
            s.listen()
            port = s.getsockname()[1]
            env = dict(os.environ, OSAD_DATA=str(Path(d, "data")), OSAD_POINTER=str(Path(d, "pointer")),
                       OSAD_PORT=str(port), OSAD_PYTHON=sys.executable)
            result = subprocess.run([C.APP_DIR / "run.sh"], env=env, capture_output=True, text=True, timeout=30)
        self.assertEqual(result.returncode, 2)
        self.assertIn(f"already running at http://127.0.0.1:{port}", result.stderr)

    def test_old_sdk_stops_before_build(self):
        import subprocess

        with tempfile.TemporaryDirectory() as d:
            for name, command in (("xcrun", "echo 15.4"), ("swiftc", "echo compiled >&2")):
                tool = Path(d, name)
                tool.write_text("#!/bin/sh\n" + command + "\n")
                tool.chmod(0o755)
            result = subprocess.run(
                ["zsh", "-c", 'APP="$1"; source "$2"; osad_build_helper', "test", d, C.APP_DIR / "common.zsh"],
                env=dict(os.environ, PATH=d + ":" + os.environ["PATH"]), capture_output=True, text=True)
            self.assertEqual(result.returncode, 2)
            self.assertNotIn("compiled", result.stderr)
            self.assertEqual(len(result.stderr.splitlines()), 1)
            self.assertIn("macOS 26 SDK", result.stderr)
            self.assertIn("Xcode", result.stderr)

    def test_preflight(self):
        from osad import preflight as PF
        self.assertEqual([what for ok, what, _ in PF.checks() if not ok], [], "this machine passes its own check")
        self.assertTrue({"hevc_videotoolbox", "libx264"} <= PF.encoders(C.FFMPEG))
        bad = lambda **kw: [(what, fix) for ok, what, fix in PF.checks(**kw) if not ok]
        (what, fix), = bad(ffmpeg="/nowhere/ffmpeg")
        self.assertEqual(what, "ffmpeg: not found (looked for /nowhere/ffmpeg)")
        self.assertIn("brew install ffmpeg", fix)
        self.assertIn("OSAD_FFMPEG", fix)
        self.assertEqual([w for w, _ in bad(ffprobe="/nowhere/ffprobe")], ["ffprobe: not found (looked for /nowhere/ffprobe)"])
        (what, fix), = bad(helper="/nowhere/osadav")
        self.assertIn("xcode-select --install", fix)
        self.assertEqual([w for w, _ in bad(macos="15.7.1")], ["macOS 15.7.1 (26 or later is needed)"])
        self.assertEqual(bad(macos="26.0"), [])
        self.assertEqual([w for w, _ in bad(arm=False)], ["not a Mac with Apple Silicon (an Intel Mac)"])
        self.assertEqual([w for w, _ in bad(system="linux")][0], "not a Mac with Apple Silicon (linux)")
        with tempfile.TemporaryDirectory() as d:      # an ffmpeg without the encoders the app needs
            fake = os.path.join(d, "ffmpeg")
            Path(fake).write_text("#!/bin/sh\necho ' ------'\necho ' V....D libx265              H.265'\n")
            os.chmod(fake, 0o755)
            self.assertEqual([w for w, _ in bad(ffmpeg=fake)], [f"ffmpeg at {fake} has no hevc_videotoolbox or libx264 encoder"])
        self.assertEqual(PF.main(["--quiet"]), 0)


class LegacyNames(B.Case):
    """The old importer's file names (YYYYMMDD_HHMMSS_WHO_...): what the name says is kept where the metadata
    disagrees. It reads any WHO, and takes it only when settings has that person; nothing is built in."""

    def test_rule(self):
        lo = lambda name, cam_who=None, fuji=False, people=("ANA", "BEN"): K._legacy_overrides(
            name, cam_who, "2031-01-21", "09:00:00", fuji, set(people))
        n = "20310120_101500_ANA_1920x1080_V.MOV"
        self.assertEqual(lo(n), {"who": "ANA", "date": "2031-01-20", "time": "10:15:00"})
        self.assertEqual(lo(n, cam_who="ANA"), {"date": "2031-01-20", "time": "10:15:00"}, "the camera already says so")
        self.assertEqual(lo(n, people=()), {"date": "2031-01-20", "time": "10:15:00"}, "nobody set up: no person taken")
        self.assertEqual(lo(n.replace("ANA", "zed"), people=("ZED",)), {"who": "ZED", "date": "2031-01-20", "time": "10:15:00"})
        self.assertEqual(lo(n, fuji=True), {"who": "ANA"}, "a native Fuji file's metadata time is right")
        self.assertEqual(lo("20310121_090000_BEN_1920x1080_V.MOV"), {"who": "BEN"}, "same date and time: nothing to keep")
        self.assertEqual(lo("20311340_101500_ANA_1920x1080_V.MOV"), {"who": "ANA"}, "a date that does not exist")
        self.assertEqual(lo("IMG_1234.MOV"), {})


class CaptureDates(B.Case):
    NY, UTC = ZoneInfo("America/New_York"), ZoneInfo("UTC")
    MT = datetime(2031, 3, 15, 17, 0, 0, tzinfo=timezone.utc).timestamp()

    def test_rules(self):
        d = lambda meta, tz=self.NY: K.derive_when(meta, self.MT, tz)
        # the phone's own wall clock wins, as written, whatever the home time zone
        self.assertEqual(d({"creationdate": "2031-07-04T23:59:58+0900", "creationTime": "2031-07-04T14:59:58Z"}), ("2031-07-04", "23:59:58", "creationdate"))
        self.assertEqual(d({"creationdate": "2031-07-04 23:59:58"}, self.UTC), ("2031-07-04", "23:59:58", "creationdate"))
        # UTC creation_time is shown in home time (date can change)
        self.assertEqual(d({"creationTime": "2031-02-01T03:30:00.000000Z"}), ("2031-01-31", "22:30:00", "utc"))
        self.assertEqual(d({"creationTime": "2031-02-01T03:30:00.000000Z"}, self.UTC), ("2031-02-01", "03:30:00", "utc"))
        self.assertEqual(d({"creationTime": "2031-07-01T12:00:00"}), ("2031-07-01", "08:00:00", "utc"))          # no zone = UTC; summer time
        self.assertEqual(d({"creationTime": "junk;2031-02-01T03:30:00Z"}), ("2031-01-31", "22:30:00", "utc"))   # first valid of several
        # placeholders and impossible values fall through to the next source, last the file's modified time
        self.assertEqual(d({"creationdate": "1970-01-01T00:00:00+0000", "creationTime": "1904-01-01T00:00:00Z"}), ("2031-03-15", "13:00:00", "filetime"))
        self.assertEqual(d({"creationdate": "2031-02-31T10:00:00+0000"}), ("2031-03-15", "13:00:00", "filetime"))
        self.assertEqual(d({"creationdate": "2031-02-11T25:00:00+0000", "creationTime": "2031-02-11T10:00:00Z"}), ("2031-02-11", "05:00:00", "utc"))
        self.assertEqual(d({}, self.UTC), ("2031-03-15", "17:00:00", "filetime"))

    def test_date_overflows_when_converted_to_home_time(self):
        bad = "9999-12-31T23:59:59-01:00"
        self.assertEqual(K.derive_when({"creationTime": bad}, self.MT, self.UTC), ("2031-03-15", "17:00:00", "filetime"))
        self.assertEqual(K.derive_when({"creationTime": bad + ";2031-03-02"}, self.MT, self.UTC), ("2031-03-02", "00:00:00", "utc"))

    def test_camera_key_and_fingerprint(self):
        self.assertEqual(K.camera_key({"model": "iPhone 17 Pro Max", "make": "Apple"}), "iPhone 17 Pro Max")
        self.assertEqual(K.camera_key({"make": "Apple"}), "Apple")
        self.assertEqual(K.camera_key({"fuji": True, "comment": "FUJIFILM DIGITAL CAMERA X-T4"}), "FUJIFILM X-T4")
        self.assertEqual(K.camera_key({"fuji": True, "comment": "something"}), "FUJIFILM")
        self.assertIsNone(K.camera_key({}))
        self.assertEqual(K.fingerprint(123, 1.23456, {"creationdate": "D", "creationTime": "T"}), "123|1.235|D")
        self.assertEqual(K.fingerprint(123, 2, {"creationTime": "T"}), "123|2.000|T")
        self.assertEqual(K.fingerprint(123, 2, {}), "123|2.000|")
        self.assertEqual([K.real_date(s) for s in ("2031-02-28", "2031-02-29", "2032-02-29", "2031-13-01", "x", None)], [True, False, True, False, False, False])


class LongClipDocs(B.Case):
    def test_normalise_clip(self):
        n = LC.normalise_clip
        self.assertIsNone(n({"source": ""}))
        self.assertIsNone(n({"source": "a/b.mov"}))
        d = n({"source": "h_b.mov"})
        self.assertTrue(d["id"].startswith("lc_"))
        self.assertEqual({k: v for k, v in d.items() if k != "id"},
                         {"name": "", "source": "h_b.mov", "inFrame": 0, "frames": 300, "crop": {"x": 0.5, "y": 0.5, "zoom": 1.0}, "gain": 0.0,
                          "label": "", "fadeIn": 0, "fadeOut": None, "audioFadeIn": 0, "audioFadeOut": 0, "title": None})
        d = n({"id": "bad id!", "source": "h_b.mov", "inFrame": 10, "frames": 50, "label": "January", "gain": -99, "fadeIn": 80,
               "audioFadeIn": 40, "audioFadeOut": 40, "fadeOut": {"start": 0, "frames": 0},
               "title": {"text": " a \r\n b \n3\n4\n5\n6\n7", "start": 500, "end": 5, "fade": 9999, "size": 5, "y": 2, "shadow": 0}})
        self.assertNotEqual(d["id"], "bad id!")
        self.assertEqual((d["label"], d["gain"], d["fadeIn"], d["audioFadeIn"], d["audioFadeOut"]), ("January", -24.0, 50, 40, 10))
        # the label is any short line of text (it was a month's short name or nothing)
        for given, want in (("  New   Year's\n Eve ", "New Year's Eve"), ("x" * 50, "x" * 40), (None, ""), (7, "7"), ("a\x00b", "")):
            self.assertEqual(n({"source": "h_b.mov", "label": given})["label"], want, repr(given))
        self.assertEqual(d["fadeOut"], {"start": 10, "frames": 1})
        self.assertEqual(d["title"], {"text": "a\nb\n3\n4\n5\n6", "start": 59, "end": 60, "fade": 300, "size": 60, "y": 0.97, "shadow": False})
        d = n({"id": "lc_ok_1", "source": "h_b.mov", "label": "Dec", "title": {"text": "x", "end": None}, "frames": 10 ** 9})
        self.assertEqual((d["id"], d["label"], d["frames"], d["title"]["end"], d["title"]["fade"], d["title"]["size"], d["title"]["y"], d["title"]["shadow"]),
                         ("lc_ok_1", "Dec", 36000, None, 45, 240, 0.335, True))

    def test_document(self):
        doc = LC.normalise({"clips": [{"id": "lc_a", "source": "h_b.mov"}, {"id": "lc_a", "source": "v_a.mov"}, "junk", {"source": ""}]})
        self.assertEqual((doc["format"], doc["fps"], [c["id"] for c in doc["clips"]]), ("osad-long-clips/1", 30, ["lc_a"]))
        self.assertEqual(LC.normalise("junk")["clips"], [])
        with self.assertRaises(ValueError):
            LC.out_path(B.PROJ, "../x")
        self.assertEqual(LC.out_path(B.PROJ, "lc_a"), B.PROJ.renders_dir / "clips" / "lc_a.mp4")
        self.assertEqual(LC.has_title({"title": {"text": " \n "}}), False)

    def test_title_image(self):
        t = LC.normalise_clip({"source": "x", "title": {"text": "Hello\nWorld"}})["title"]
        im = Image.open(LC.title_png(t, B.PROJ.fmt))
        self.assertEqual((im.size, im.mode), ((2160, 3840), "RGBA"))
        l, top, r, bot = Image.open(LC.title_png({**t, "shadow": False}, B.PROJ.fmt)).getchannel("A").getbbox()
        self.assertClose((l + r) / 2, 1080, 12, "centred")
        self.assertClose((top + bot) / 2, 0.335 * 3840, 30, "at y")
        small = Image.open(LC.title_png(t, B.PROJ.fmt, 540))
        self.assertEqual(small.size, (540, 960))
        self.assertEqual(Image.open(LC.title_png(t, B.PROJ.fmt, 91)).size, (90, 160))


class YearDocs(B.Case):
    def test_normalise(self):
        d = Y.normalise(B.PROJ, {"skip": [B.FEB, B.FEB, "2030-01", 7], "longClips": [{"id": "lc_a", "after": "nowhere"}, {"id": "lc_a"}, {"id": "bad id"},
                                                                              {"id": "lc_b", "after": B.MAR}, {"id": "lc_c", "after": "start"}],
                         "music": [{"file": "../x.mp3"}, {"file": "notes.txt"}, {"file": "gone.mp3", "in": 5, "out": 2, "gain": 99, "xfade": 99}],
                         "musicStart": -5, "musicFadeIn": 99, "musicFadeOut": "x", "musicGain": 99, "clipGain": -99, "resolution": 1440})
        self.assertEqual(d["skip"], [B.FEB])
        self.assertEqual(d["longClips"], [{"id": "lc_a", "after": "end"}, {"id": "lc_b", "after": B.MAR}, {"id": "lc_c", "after": "start"}])
        self.assertEqual(len(d["music"]), 1)
        m = d["music"][0]
        self.assertTrue(m["id"].startswith("m_"))
        # a missing file keeps its numbers (only "out" is kept half a second after "in")
        self.assertEqual({k: v for k, v in m.items() if k != "id"}, {"file": "gone.mp3", "in": 5.0, "out": 5.5, "gain": 12.0, "xfade": 30.0})
        self.assertEqual((d["musicStart"], d["musicFadeIn"], d["musicFadeOut"], d["musicGain"], d["clipGain"], d["resolution"]), (0.0, 30.0, 4.0, 6.0, -40.0, 2160))
        self.assertEqual(Y.normalise(B.PROJ, None), {"format": "osad-year/1", "year": FX.YEAR, "skip": [], "longClips": [], "music": [],
                                             "musicStart": 0.0, "musicFadeIn": 0.0, "musicFadeOut": 4.0, "musicGain": -8.0, "clipGain": 0.0, "resolution": 2160})
        self.assertEqual(B.PROJ.months()[0], B.JAN)

    def test_play_order(self):
        """order(): a document without "sequence" plays as it always did; a stored one is followed, and what it does
        not list is placed (a month after the nearest earlier month, a clip by its "after")."""
        ms = [f"{FX.YEAR}-{m:02d}" for m in range(1, 7)]
        J, F, M, A, MY, JN = ms
        mo, lc = (lambda m: ("month", m)), (lambda c: ("long", c))
        clips = [{"id": "lc_end", "after": "end"}, {"id": "lc_s", "after": "start"}, {"id": "lc_f", "after": F}, {"id": "lc_f2", "after": F}]
        old = {"longClips": clips}
        self.assertEqual(Y.order(ms, old), [lc("lc_s"), mo(J), mo(F), lc("lc_f"), lc("lc_f2"), mo(M), mo(A), mo(MY), mo(JN), lc("lc_end")])
        # a moved month: March first; everything else as stored
        seq = [{"month": M}, {"clip": "lc_s"}, {"month": J}, {"month": F}, {"clip": "lc_f"}, {"month": A}, {"month": MY}, {"month": JN}, {"clip": "lc_end"}]
        moved = {"longClips": clips, "sequence": seq}
        self.assertEqual(Y.order(ms, moved), [mo(M), lc("lc_s"), mo(J), mo(F), lc("lc_f"), lc("lc_f2"), mo(A), mo(MY), mo(JN), lc("lc_end")])   # lc_f2 was not placed: behind lc_f
        # months that appear later (the range was widened, or the order was stored without them)
        some = {"longClips": clips[:1], "sequence": [{"month": A}, {"clip": "lc_end"}, {"month": F}]}
        # January has no earlier month there: before the nearest later one, February. March: after February. May and June: after April.
        self.assertEqual(Y.order(ms, some), [mo(A), mo(MY), mo(JN), lc("lc_end"), mo(J), mo(F), mo(M)])
        self.assertEqual(Y.order(ms, {"longClips": [], "sequence": [{"month": A}, {"month": F}]}), [mo(A), mo(MY), mo(JN), mo(J), mo(F), mo(M)])
        self.assertEqual(Y.order(ms, {"longClips": clips[1:2], "sequence": []}), [lc("lc_s"), *map(mo, ms)])
        self.assertEqual(Y.order(ms, {"longClips": clips[:2], "sequence": [{"clip": "lc_end"}]}), [lc("lc_end"), lc("lc_s"), *map(mo, ms)])   # behind the clip already at the start
        # the stored order is cleaned on the way in: only the project's months and the included clips, once each
        d = Y.normalise(B.PROJ, {"longClips": [{"id": "lc_a"}], "sequence": [{"month": B.MAR}, {"clip": "lc_a"}, {"clip": "lc_no"}, {"month": "1999-01"},
                                                                         {"month": B.MAR}, "x", {"month": 7}, {"clip": ["a"]}, {"month": B.JAN}]})
        self.assertEqual(d["sequence"], [{"month": B.MAR}, {"clip": "lc_a"}, {"month": B.JAN}])
        self.assertNotIn("sequence", Y.normalise(B.PROJ, {"sequence": "calendar"}))
        self.assertEqual(Y.normalise(B.PROJ, {"sequence": []})["sequence"], [])

    def test_sizes_and_names(self):
        self.assertEqual([Y.out_size(B.PROJ, r) for r in (720, 1080, 2160)], [(720, 1280), (1080, 1920), (2160, 3840)])
        self.assertEqual([Y.out_path(B.PROJ, r) for r in (720, 1080, 2160)], [B.PROJ.renders_dir / f"full-{n}.mp4" for n in ("720p", "1080p", "4k")])
        # the name a person gets when saving one is the project's, made safe for a file name
        from osad import server as SV
        for parts, want in ((("Italy trip", "4K"), "Italy trip 4K.mp4"), (("2031", "Jan"), "2031 Jan.mp4"), (("a/b: \"c\"\\d\n", "Mar 2031"), "a b c d Mar 2031.mp4"),
                            ((" .. ", ""), "video.mp4"), (("Été à Paris.", "720p"), "Été à Paris. 720p.mp4")):
            self.assertEqual(SV.download_name(*parts), want)
        self.assertEqual(Y.clean_name("C:\\Music\\My: Song?.MP3"), "My  Song?.mp3")   # the colon becomes a space, next to the one already there
        for bad in ("song.txt", "song", "", "  .wav"):
            with self.assertRaises(ValueError):
                Y.clean_name(bad)
        for bad in ("", "a/b.mp3", ".hidden.mp3", "x.txt"):
            with self.assertRaises(ValueError):
                Y.music_path(B.PROJ, bad)

    def test_mix_graph(self):
        """The ffmpeg audio graph of the export, recorded as it is today."""
        doc = {"musicGain": -6, "clipGain": 0, "musicFadeOut": 0.5, "musicStart": 0, "musicFadeIn": 0}
        clips = "[0:a]aresample=48000,aformat=sample_fmts=fltp:channel_layouts=stereo,volume=+0.0dB[clips]"
        self.assertEqual(Y.mix_filters(doc, 60, []), ([clips, "[clips]aformat=sample_fmts=fltp,apad,atrim=end_sample=96000,asetpts=N/SR/TB[a]"], False))
        parts, limit = Y.mix_filters({**doc, "clipGain": 3}, 60, [])
        self.assertEqual((parts[1], limit), ("[clips]alimiter=limit=0.89:level=false:latency=true,aformat=sample_fmts=fltp,apad,atrim=end_sample=96000,asetpts=N/SR/TB[a]", True))
        tracks = [{"src": 0.5, "len": 1.2, "full": 1.2, "fin": 0.2, "fout": 0.4, "gain": 0, "start": 0.3},
                  {"src": 0.25, "len": 0.75, "full": 1.5, "fin": 0.4, "fout": 0.5, "gain": -3, "start": 1.25}]   # cut off by the end of the video
        self.assertEqual(Y.mix_filters(doc, 60, tracks), ([
            clips,
            "[1:a]aresample=48000,aformat=sample_fmts=fltp:channel_layouts=stereo,atrim=start=0.5000:end=1.7000,asetpts=PTS-STARTPTS,"
            "afade=t=in:st=0:d=0.2000:curve=qsin,afade=t=out:st=0.8000:d=0.4000:curve=qsin,adelay=14400S:all=1[m1]",
            "[2:a]aresample=48000,aformat=sample_fmts=fltp:channel_layouts=stereo,atrim=start=0.2500:end=1.0000,asetpts=PTS-STARTPTS,"
            "volume=-3.0dB,afade=t=in:st=0:d=0.4000:curve=qsin,adelay=60000S:all=1[m2]",
            "[m1][m2]amix=inputs=2:normalize=0:dropout_transition=0:duration=longest,volume=-6.0dB,afade=t=out:st=1.5000:d=0.5000:curve=qsin[music]",
            "[clips][music]amix=inputs=2:normalize=0:dropout_transition=0:duration=first,alimiter=limit=0.89:level=false:latency=true:attack=5:release=80,"
            "apad,atrim=end_sample=96000,asetpts=N/SR/TB[a]"], True))

    def test_music_layout_rules(self):
        """Tracks follow one another, overlapping by the crossfade (at most half of either track); a track that
        would start after the video ends is left out, one that runs past the end is cut there."""
        import array, wave
        for name in ("a.wav", "b.wav", "c.wav"):
            with wave.open(str(B.PROJ.music_dir / name), "wb") as w:
                w.setnchannels(1)
                w.setsampwidth(2)
                w.setframerate(8000)
                w.writeframes(array.array("h", [1000] * 80000).tobytes())      # 10 s
        self.assertEqual(Y.music_info(B.PROJ, "a.wav")["duration"], 10.0)
        self.assertIsNone(Y.music_info(B.PROJ, "missing.wav"))
        t = lambda f, i, o, x: {"id": f, "file": f, "in": i, "out": o, "gain": 0, "xfade": x}
        doc = {"music": [t("a.wav", 1, 5, 3), t("missing.wav", 0, 9, 1), t("b.wav", 0, 2, 0.5), t("c.wav", 0, 10, 0)],
               "musicStart": 2, "musicFadeIn": 1, "musicFadeOut": 4}
        lay = Y.music_layout(B.PROJ, doc, 9.0)
        self.assertEqual([(x["file"], x["start"], x["len"], x["full"], x["src"], x["fin"], x["fout"]) for x in lay],
                         [("a.wav", 2, 4, 4, 1, 1, 1.0),          # crossfade 3 is limited to half of b (1.0)
                          ("b.wav", 5.0, 2, 2, 0, 1.0, 0.5),      # starts 1.0 before a ends; fades in over a's crossfade
                          ("c.wav", 6.5, 2.5, 10, 0, 0.5, 4)])    # cut by the end of the video at 9.0
        self.assertEqual([x["file"] for x in Y.music_layout(B.PROJ, doc, 6.0)], ["a.wav", "b.wav"])
        self.assertEqual(Y.peaks(B.PROJ, "a.wav")["perSec"], 25)
        self.assertEqual(len(Y.peaks(B.PROJ, "a.wav")["peaks"]), 250)
        for name in ("a.wav", "b.wav", "c.wav"):
            (B.PROJ.music_dir / name).unlink()


class Projects(B.Case):
    """project.py: project.json, the project's folders, and how the data folder is found (no rendering)."""

    def doc(self, **over):
        return {**P.new_doc("trip", "A trip", "2031-03-15", "2032-03-14"), **over}

    def test_folders_and_files(self):
        p, d = B.PROJ, C.DATA / "projects" / B.PID
        self.assertEqual((p.dir, p.file, p.edits_dir, p.renders_dir, p.music_dir), (d, d / "project.json", d / "edits", d / "renders", d / "music"))
        self.assertEqual((p.history_dir, p.long_clips_file, p.year_file, p.optin_file, p.clips_dir),
                         (d / "edits" / ".history", d / "edits" / "long-clips.json", d / "edits" / "year.json",
                          d / "edits" / "suggest-optin.json", d / "renders" / "clips"))
        self.assertEqual((C.LIBRARY_DIR, C.CACHE_DIR, C.SEGMENT_DIR, C.TITLE_DIR, C.PEAK_DIR, C.SUGGEST_DIR),
                         (C.DATA / "library", C.DATA / "cache", C.DATA / "cache" / "segments", C.DATA / "cache" / "titles",
                          C.DATA / "cache" / "music", C.DATA / "cache" / "suggest"))
        self.assertEqual(json.loads((C.DATA / "osad-data.json").read_text()), {"format": "osad-data/1", "lastProject": B.PID})
        self.assertEqual((P.last_project(), [x.id for x in P.load_all()]), (B.PID, [B.PID]))

    def test_new_project_file_is_the_designs(self):
        self.assertEqual(P.new_doc("2026", "2026", "2026-01-01", "2026-12-31"), {
            "format": "osad-project/1", "id": "2026", "name": "2026", "start": "2026-01-01", "end": "2026-12-31", "dayStartsAt": 0,
            "picksPerDay": 1,
            "video": {"aspect": "9:16", "show": "auto", "fitBackground": "blur", "renderQuality": 80, "defaultFrames": 30, "smoothLive": False,
                      "label": {"pattern": "{MMM}", "position": "bottom-left", "size": 202, "font": {"family": "Helvetica", "style": "Bold"},
                                "color": "#ffffff", "shadow": False, "outline": False}}})

    def test_from_doc(self):
        p = P.from_doc(self.doc(), Path("/x/projects/trip"))
        self.assertEqual((p.id, p.name, p.start.isoformat(), p.end.isoformat(), p.day_starts_at, p.aspect, p.show, p.render_quality, p.year),
                         ("trip", "A trip", "2031-03-15", "2032-03-14", 0, "9:16", "auto", 80, 2031))
        self.assertEqual((p.months()[0], p.months()[-1], len(p.months())), ("2031-03", "2032-03", 13))
        self.assertEqual(p.public(), {"id": "trip", "name": "A trip", "start": "2031-03-15", "end": "2032-03-14", "dayStartsAt": 0, "picksPerDay": 1, "width": 2160, "height": 3840,
                                      "video": {"aspect": "9:16", "show": "auto", "renderQuality": 80, "fitBackground": "blur", "defaultFrames": 30, "smoothLive": False, "label": P.LEGACY_LABEL}, "orientation": "vertical",
                                      "folder": "/x/projects/trip", "rendersFolder": "/x/projects/trip/renders"})
        self.assertEqual(p.fmt, P.Format((2160, 3840), 80, P.LEGACY_LABEL, "blur"))
        black = P.from_doc(self.doc(video={**self.doc()["video"], "fitBackground": "black"}), Path("/x/trip"))
        self.assertEqual((black.fit_background, black.fmt.fit_bg, black.public()["video"]["fitBackground"]), ("black", "black", "black"))
        with self.assertRaisesRegex(ValueError, "fitBackground must be one of blur, black"):
            P.from_doc(self.doc(video={"fitBackground": "white"}), Path("/x/trip"))
        self.assertEqual(P.from_doc(self.doc(video={"label": {"pattern": "{d}", "size": 90}}), Path("/x/trip")).label, {**P.LEGACY_LABEL, "pattern": "{d}", "size": 90})
        video = self.doc()["video"]
        for show, aspect, want in (("auto", "9:16", "vertical"), ("auto", "16:9", "horizontal"), ("all", "9:16", "all"), ("horizontal", "9:16", "horizontal")):
            self.assertEqual(P.from_doc(self.doc(video={**video, "show": show, "aspect": aspect}), Path("/x/trip")).orientation, want)
        self.assertEqual(P.from_doc({k: v for k, v in self.doc().items() if k != "video"}, Path("/x/trip")).render_quality, 80, "video is optional")
        for bad, msg in ((self.doc(format="osad-project/9"), "not a project file"), ([], "not a project file"),
                         (self.doc(id="other"), "is not its folder's name"), (self.doc(name=" "), "name must be text"),
                         (self.doc(start="2031-02-30"), "start must be YYYY-MM-DD"), (self.doc(start="2031-3-15"), "start must be YYYY-MM-DD"),
                         (self.doc(end=None), "end must be YYYY-MM-DD"),
                         (self.doc(end="2031-01-01"), "start must not be after its end"), (self.doc(end="2034-03-15"), "at most 36 calendar months"),
                         (self.doc(dayStartsAt=12), "dayStartsAt must be"), (self.doc(dayStartsAt=True), "dayStartsAt must be"),
                         (self.doc(video=[]), "video must be an object"), (self.doc(video={"aspect": "4:3"}), "aspect must be one of 9:16, 16:9"),
                         (self.doc(video={"show": "some"}), "show must be one of"), (self.doc(video={"renderQuality": "80"}), "renderQuality must be one of 80, 75"),
                         (self.doc(video={"renderQuality": True}), "renderQuality must be"),
                         (self.doc(picksPerDay=21), "picksPerDay must be a whole number, 0 to 20"), (self.doc(picksPerDay=-1), "picksPerDay must be"),
                         (self.doc(picksPerDay=1.5), "picksPerDay must be"), (self.doc(picksPerDay=True), "picksPerDay must be"),
                         (self.doc(picksPerDay="2"), "picksPerDay must be"), (self.doc(picksPerDay=None), "picksPerDay must be"),
                         (self.doc(video={"defaultFrames": 0}), "defaultFrames must be a whole number of frames, 1 to 300"),
                         (self.doc(video={"defaultFrames": 301}), "defaultFrames must be"), (self.doc(video={"defaultFrames": 45.5}), "defaultFrames must be"),
                         (self.doc(video={"defaultFrames": True}), "defaultFrames must be"), (self.doc(video={"defaultFrames": "30"}), "defaultFrames must be")):
            with self.assertRaisesRegex(ValueError, msg, msg=str(bad)[:80]):
                P.from_doc(bad, Path("/x/trip"))

    def test_target_and_new_pick_length(self):
        """picksPerDay and video.defaultFrames: both optional, with defaults that are what every project did
        before they existed; neither is part of the Format, so neither can change a cache key."""
        old = {k: v for k, v in self.doc().items() if k != "picksPerDay"}          # a project.json from before
        old["video"] = {k: v for k, v in old["video"].items() if k != "defaultFrames"}
        p = P.from_doc(old, Path("/x/trip"))
        self.assertEqual((p.picks_per_day, p.default_frames, p.public()["picksPerDay"], p.public()["video"]["defaultFrames"]), (1, 30, 1, 30))
        for ppd, frames in ((0, 1), (20, 300), (3, 45)):
            q = P.from_doc({**old, "picksPerDay": ppd, "video": {**old["video"], "defaultFrames": frames}}, Path("/x/trip"))
            self.assertEqual((q.picks_per_day, q.default_frames, q.public()["picksPerDay"], q.public()["video"]["defaultFrames"]), (ppd, frames, ppd, frames))
            self.assertEqual(q.fmt, p.fmt)
            self.assertNotEqual(q, p)
        # defaultFrames was in every project.json before anything read it: a whole number written as a float still loads,
        # as the number it says, and the file is not rewritten for it
        for raw, n in ((30.0, 30), (45.0, 45)):
            q = P.from_doc({**old, "picksPerDay": 2.0, "video": {**old["video"], "defaultFrames": raw}}, Path("/x/trip"))
            self.assertEqual((q.default_frames, type(q.default_frames), q.picks_per_day, type(q.picks_per_day)), (n, int, 2, int))
        # a pick saved without a length is still one second, whatever the project says now (edits.normalise): a file
        # is not read differently when a setting changes. Only the editor's new picks take the project's length.
        self.assertEqual(E.normalise({"picks": [{"id": "p_1", "source": "a.mov", "inFrame": 0}]}, B.JAN)["picks"][0]["frames"], 30)

    def test_an_old_project_file_is_written_back_as_it_was(self):
        """A project.json from before picksPerDay loads, and a change to something else adds neither new field."""
        f = B.PROJ.file
        before = f.read_bytes()
        doc = json.loads(before)
        old = {k: v for k, v in doc.items() if k != "picksPerDay"}
        old["video"] = {k: v for k, v in doc["video"].items() if k != "defaultFrames"}
        f.write_text(json.dumps(old, indent=2) + "\n")
        try:
            self.assertEqual((P.load(B.PID).picks_per_day, P.load(B.PID).default_frames), (1, 30))
            # and one that has defaultFrames as older versions wrote it (30), or as a float: loaded, never rewritten for it
            for raw in (30, 30.0):
                kept = {**old, "video": {**old["video"], "defaultFrames": raw}}
                f.write_text(json.dumps(kept, indent=2) + "\n")
                text = f.read_text()
                self.assertEqual(P.load(B.PID).default_frames, 30)
                P.update(B.PID, {"video": {"defaultFrames": 30}})
                self.assertEqual(f.read_text(), text)
                P.update(B.PID, {"name": "Renamed"})
                self.assertEqual(json.loads(f.read_text()), {**kept, "name": "Renamed"})
            f.write_text(json.dumps(old, indent=2) + "\n")
            stamp = f.stat().st_mtime_ns
            P.update(B.PID, {"picksPerDay": 1, "video": {"defaultFrames": 30}})   # what it already is: nothing is written
            self.assertEqual((f.stat().st_mtime_ns, json.loads(f.read_text())), (stamp, old))
            P.update(B.PID, {"name": "Renamed"})
            self.assertEqual(json.loads(f.read_text()), {**old, "name": "Renamed"})
            p = P.update(B.PID, {"name": old["name"], "picksPerDay": 0, "video": {"defaultFrames": 60}})
            self.assertEqual((p.picks_per_day, p.default_frames), (0, 60))
            self.assertEqual(json.loads(f.read_text()), {**old, "picksPerDay": 0, "video": {**old["video"], "defaultFrames": 60}})
            for bad, msg in (({"picksPerDay": 21}, "picksPerDay must be a whole number, 0 to 20"), ({"picksPerDay": "1"}, "picksPerDay must be"),
                             ({"video": {"defaultFrames": 0}}, "defaultFrames must be a whole number of frames, 1 to 300"),
                             ({"video": {"defaultFrames": 30.5}}, "defaultFrames must be")):
                with self.assertRaisesRegex(ValueError, msg):
                    P.update(B.PID, bad)
            self.assertEqual(json.loads(f.read_text())["picksPerDay"], 0, "a refused change writes nothing")
        finally:
            f.write_bytes(before)
        self.assertEqual(P.load(B.PID), B.PROJ)

    def test_create_with_settings(self):
        """create() takes what a project starts with, valid exactly when update() would take it; nothing is left
        behind by one that is refused."""
        import shutil
        try:
            p = P.create(None, "Trip", "2031-06-01", "2031-06-14",
                         {"picksPerDay": 0, "dayStartsAt": 4, "video": {"aspect": "16:9", "defaultFrames": 60, "label": {"pattern": "{MMM} {d}"}}})
            self.assertEqual((p.id, p.picks_per_day, p.day_starts_at, p.aspect, p.default_frames, p.label), ("trip", 0, 4, "16:9", 60, {**P.LEGACY_LABEL, "pattern": "{MMM} {d}"}))
            self.assertEqual(json.loads(p.file.read_text()), {**P.new_doc("trip", "Trip", "2031-06-01", "2031-06-14"), "picksPerDay": 0, "dayStartsAt": 4,
                             "video": {**P.new_doc("trip", "Trip", "2031-06-01", "2031-06-14")["video"], "aspect": "16:9", "defaultFrames": 60, "label": p.label}})
            self.assertEqual(P.load("trip"), p)
            for bad, msg in (({"picksPerDay": 99}, "picksPerDay must be"), ({"video": {"defaultFrames": 999}}, "defaultFrames must be"),
                             ({"video": {"aspect": "1:1"}}, "aspect must be one of"), ({"video": {"label": {"pattern": "{x}"}}}, "label pattern"),
                             ({"video": {"label": {"nope": 1}}}, "cannot change: video.label.nope"), ({"video": {"show": "all"}}, "cannot set: video.show"),
                             ({"video": {"renderQuality": 75}}, "cannot set: video.renderQuality"), ({"name": "x"}, "cannot set: name"),
                             ({"video": []}, "video must be an object"), ({"dayStartsAt": 12}, "dayStartsAt must be")):
                with self.assertRaisesRegex(ValueError, msg, msg=str(bad)):
                    P.create("refused", "Refused", "2031-06-01", "2031-06-14", bad)
                self.assertFalse((C.PROJECTS_DIR / "refused").exists(), bad)
        finally:
            shutil.rmtree(C.PROJECTS_DIR / "trip", ignore_errors=True)

    def test_update_changes_settings_and_keeps_the_rest_of_the_file(self):
        f = B.PROJ.file
        doc = json.loads(f.read_text())
        doc["video"]["fitBackground"], doc["note"] = "black", "kept"     # things the app does not read yet
        f.write_text(json.dumps(doc))
        try:
            B.set_video(renderQuality=75, show="horizontal")
            self.assertEqual((B.PROJ.render_quality, B.PROJ.orientation, B.Q), (75, "horizontal", 75))
            self.assertEqual(json.loads(f.read_text()), {**doc, "video": {**doc["video"], "renderQuality": 75, "show": "horizontal"}})
            self.assertEqual(P.load(B.PID), B.PROJ)
            stamp = f.stat().st_mtime_ns
            B.set_video(renderQuality=75)                       # no change: no write
            self.assertEqual(f.stat().st_mtime_ns, stamp)
            for bad, msg in (({"video": {"show": "x"}}, "show must be one of"), ({"video": {"renderQuality": 90}}, "renderQuality must be one of 80, 75"),
                             ({"video": {"aspect": "4:3"}}, "aspect must be one of 9:16, 16:9"), ({"id": "other"}, "cannot change: id"),
                             ({"start": "2032-01-01"}, "start must not be after its end"), ({"end": "2031-02-30"}, "end must be YYYY-MM-DD"),
                             ({"end": "2034-01-01"}, "at most 36 calendar months"), ({"dayStartsAt": 12}, "dayStartsAt must be a whole hour, 0 to 11"),
                             ({"dayStartsAt": "4"}, "dayStartsAt must be"), ({"name": "  "}, "name must be text"),
                             ({"video": 3}, "must be an object"), ("x", "must be an object")):
                with self.assertRaisesRegex(ValueError, msg):
                    P.update(B.PID, bad)
            self.assertEqual(f.stat().st_mtime_ns, stamp, "a refused change writes nothing")
            # the name, the range and the day start can change too; the id never
            p = P.update(B.PID, {"name": " Trip ", "start": "2031-03-15", "end": "2032-03-14", "dayStartsAt": 4})
            self.assertEqual((p.name, p.start.isoformat(), p.end.isoformat(), p.day_starts_at, len(p.months())), ("Trip", "2031-03-15", "2032-03-14", 4, 13))
            disk = json.loads(f.read_text())
            self.assertEqual((disk["name"], disk["start"], disk["end"], disk["dayStartsAt"], disk["note"], disk["id"]), ("Trip", "2031-03-15", "2032-03-14", 4, "kept", B.PID))
            P.update(B.PID, {"name": B.PID, "start": doc["start"], "end": doc["end"], "dayStartsAt": 0})
            # the label: a change names only what changes, and the file then holds the whole, normalised label
            p = P.update(B.PID, {"video": {"label": {"pattern": " {MMM} {d} ", "size": 150.2}}})
            self.assertEqual(p.label, {**P.LEGACY_LABEL, "pattern": "{MMM} {d}", "size": 150})
            self.assertEqual(json.loads(f.read_text())["video"]["label"], p.label)
            self.assertEqual(P.update(B.PID, {"video": {"label": {"color": "#00FF00"}}}).label, {**p.label, "color": "#00ff00"})
            stamp = f.stat().st_mtime_ns
            for bad, msg in (({"video": {"label": {"pattern": "{nope}"}}}, "is not one of"), ({"video": {"label": {"where": "top"}}}, "cannot change: video.label.where"),
                             ({"video": {"label": "Jan"}}, "label must be an object"), ({"video": {"label": {"size": 1000}}}, "size must be")):
                with self.assertRaisesRegex(ValueError, msg):
                    P.update(B.PID, bad)
            self.assertEqual(f.stat().st_mtime_ns, stamp, "a refused label writes nothing")
            P.update(B.PID, {"video": {"label": P.LEGACY_LABEL}})
        finally:
            doc["video"]["fitBackground"] = "blur"
            del doc["note"]
            f.write_text(json.dumps({**doc, "video": {**doc["video"], "renderQuality": 80, "show": "all"}}, indent=2) + "\n")
            B.set_video(show="all")
        self.assertEqual(B.Q, 80)
        self.assertEqual(list(B.PROJ.dir.glob(".*.tmp")), [])

    def test_unknown_and_broken_projects(self):
        for bad in ("nope", "../x", "UPPER", "", "-lead", "trail\n"):
            with self.assertRaises(KeyError):
                P.load(bad)
        with self.assertRaisesRegex(ValueError, "already a project"):
            P.create(B.PID, "again", "2031-01-01", "2031-12-31")
        for bad_id in ("Bad Id", "-lead", "trail\n"):
            with self.assertRaisesRegex(ValueError, "bad project id"):
                P.create(bad_id, "x", "2031-01-01", "2031-12-31")
        with self.assertRaisesRegex(ValueError, "start must not be after"):
            P.create("backwards", "x", "2031-12-31", "2031-01-01")
        with self.assertRaisesRegex(ValueError, "start must be YYYY-MM-DD"):
            P.create("unpadded", "x", "2031-1-5", "2031-12-31")
        self.assertFalse((C.PROJECTS_DIR / "backwards").exists(), "a refused project leaves no folder")
        import shutil
        # an id whose name is already used in the projects folder is refused whatever is there (a folder with old
        # edits and no project.json, a file, a dangling link): a new project never adopts what it did not make
        left, afile, link = C.PROJECTS_DIR / "leftover", C.PROJECTS_DIR / "afile", C.PROJECTS_DIR / "alink"
        (left / "edits").mkdir(parents=True)
        (left / "edits" / "2031-01.json").write_text("{}")
        afile.write_text("x")
        link.symlink_to(C.PROJECTS_DIR / "nowhere")
        try:
            for taken in ("leftover", "afile", "alink"):
                with self.assertRaisesRegex(ValueError, f"already something called '{taken}' in the projects folder"):
                    P.create(taken, "x", "2031-01-01", "2031-12-31")
            self.assertEqual(sorted(f.name for f in left.rglob("*")), ["2031-01.json", "edits"])
            made = P.create(None, "Leftover", "2031-01-01", "2031-12-31")      # by name: the next free id
            self.assertEqual(made.id, "leftover-2")
            shutil.rmtree(made.dir)
        finally:
            shutil.rmtree(left)
            afile.unlink()
            link.unlink()
        # a project that cannot be written leaves no folder, so the same name gives the same id next time
        real = P._write_json

        def failing(*a):
            raise OSError("disk full")
        P._write_json = failing
        try:
            with self.assertRaisesRegex(OSError, "disk full"):
                P.create(None, "Half made", "2031-01-01", "2031-12-31")
        finally:
            P._write_json = real
        self.assertFalse((C.PROJECTS_DIR / "half-made").exists())
        # a numbered id never has two hyphens in a row, and stays within 40 characters
        long_name = "a" * 37 + " bc"
        first = P.create(None, long_name, "2031-01-01", "2031-12-31")
        second = P.create(None, long_name, "2031-01-01", "2031-12-31")
        try:
            self.assertEqual((first.id, second.id), ("a" * 37 + "-bc", "a" * 37 + "-2"))
        finally:
            shutil.rmtree(first.dir)
            shutil.rmtree(second.dir)
        pr = P.create("norm-test", "  Padded  ", "2031-01-01", "2031-12-31")
        try:
            self.assertEqual(json.loads(pr.file.read_text())["name"], "Padded")
            shutil.rmtree(pr.music_dir)
            self.assertEqual(Y.music_files(pr), [])
            shutil.rmtree(pr.history_dir)
            E.save(pr, B.JAN, {"picks": []})
            E.save(pr, B.JAN, {"picks": [B.pick("h_b.mov", 1)]})
            self.assertTrue(pr.history_dir.is_dir())
        finally:
            shutil.rmtree(pr.dir)
        job = LC.LongJob(B.PROJ, "lc_a")
        p75 = dataclasses.replace(B.PROJ, render_quality=75)
        self.assertTrue(job.rerun(p75))
        self.assertEqual(job.proj.render_quality, 75)
        d, bad_slug = C.PROJECTS_DIR / "broken", C.PROJECTS_DIR / "Bad Slug"
        d.mkdir()
        bad_slug.mkdir()
        try:
            (d / "project.json").write_text("{not json")
            (bad_slug / "project.json").write_text("{}")
            good, bad = P.scan()
            self.assertEqual(([p.id for p in good], [b["id"] for b in bad]), ([B.PID], ["Bad Slug", "broken"]))
            self.assertEqual(bad[0]["error"], "bad project id: 'Bad Slug'")
            self.assertIn("not JSON", bad[1]["error"])
            with self.assertRaises(ValueError):
                P.load("broken")
        finally:
            for x in (d, bad_slug):
                (x / "project.json").unlink(missing_ok=True)
                x.rmdir()

    def test_finding_the_data_folder(self):
        tmp = C.TMP_DIR
        ptr, none = tmp / "location.json", tmp / "no-such-pointer.json"
        try:
            ptr.write_text(json.dumps({"data": "/from/pointer"}))
            self.assertEqual(C.find_data({"OSAD_DATA": "/from/env"}, ptr), Path("/from/env"), "the environment wins")
            self.assertEqual(C.find_data({"OSAD_DATA": "  /from/env  "}, ptr), Path("/from/env"))
            self.assertEqual(C.find_data({}, ptr), Path("/from/pointer"))
            self.assertEqual(C.find_data({"OSAD_DATA": ""}, ptr), Path("/from/pointer"))
            self.assertEqual(C.find_data({"OSAD_DATA": "   "}, ptr), Path("/from/pointer"))
            self.assertEqual(C.find_data({"OSAD_DATA": "~/x"}, none), Path.home() / "x")
            self.assertIsNone(C.find_data({}, none), "no data folder is a valid answer")
            for junk in ("{not json", "[]", '{"data": 3}', '{"data": " "}'):
                ptr.write_text(junk)
                self.assertIsNone(C.find_data({}, ptr), junk)
        finally:
            ptr.unlink(missing_ok=True)
        self.assertEqual(C.short(Path.home() / "a" / "b"), "~/a/b")
        self.assertEqual(C.short("/elsewhere/x"), "/elsewhere/x")
        old_data = C.DATA
        try:
            C.use_data("~/x")
            self.assertEqual(C.DATA, (Path.home() / "x").resolve())
            C.use_data(None)
            self.assertEqual(ST.norm_folder("/a/b"), "/a/b")
        finally:
            C.use_data(old_data)
        self.assertTrue(C.ready())
        mark = C.DATA / C.DATA_MARK
        keep = mark.read_text()
        try:
            mark.write_text(json.dumps({"format": "other/1", "lastProject": B.PID}))
            self.assertFalse(C.ready())
            self.assertIsNone(P.last_project())
            mark.write_text(json.dumps({"format": C.DATA_FORMAT, "lastProject": 123}))
            self.assertTrue(C.ready())
            self.assertIsNone(P.last_project())
        finally:
            mark.write_text(keep)
        import subprocess
        r = subprocess.run([str(C.APP_DIR / "run.sh"), "--data", "--open"], capture_output=True, text=True)
        self.assertEqual(r.returncode, 2)
        self.assertIn("--data needs a folder", r.stderr)


class ProxyBatches(B.Case):
    def test_batches_are_per_project_and_month(self):
        """Each (project, month) has its own batch; a clip that can't be read doesn't hold its batch open."""
        q = media.ProxyQueue(workers=0)
        q.submit_month("a", "2026-01", ["no_such_clip.mov"])
        q.submit_month("b", "2026-02", [])
        s = q.status("a", "2026-01")
        self.assertEqual((s["project"], s["month"], s["total"], s["done"]), ("a", "2026-01", 1, 1))
        self.assertIn("no_such_clip.mov", s["failed"])
        self.assertEqual(q.status()["project"], "b", "without a project and month: the month opened last")
        self.assertEqual(q.status("b", "2026-01")["total"], 0)
        self.assertFalse(q.submit("no_such_clip.mov").is_set(), "asked for again: it is tried again")
        self.assertNotIn("no_such_clip.mov", q.status("a", "2026-01")["failed"], "retry clears stale failure")


class SuggestBatches(B.Case):
    def test_poll_finishes_with_failed_clip_until_retry_or_new_batch(self):
        for cancel in (False, True):
            q = suggest.SuggestQueue(workers=0)
            name = "v_a.mov"
            with q.cv:   # as a worker leaves a failed clip
                q.batches[("a", B.JAN)] = [name]
                q.failed[name] = "unreadable"
            q.submit_month("a", B.JAN, [name])
            s = q.status("a", B.JAN)
            self.assertEqual((s["running"], s["done"], s["failed"], q.heap), (False, 1, {name: "unreadable"}, []))
            if cancel:
                q.cancel_month("a", B.JAN)
                q.submit_month("a", B.JAN, [name])
            else:
                q.submit_month("a", B.JAN, [name], retry=True)
            self.assertEqual((q.queued, q.failed), ({name}, {}))

    def test_cancel_keeps_clips_another_project_still_waits_for(self):
        q = suggest.SuggestQueue(workers=0)
        with q.cv:   # as submit_month leaves it for clips that still need analysing
            q.batches = {("a", B.JAN): ["x", "y"], ("b", B.JAN): ["y", "z"]}
            q.queued = {"x", "y", "z"}
            q.heap = [(10, i, n) for i, n in enumerate("xyz")]
        q.cancel_month("a", B.JAN)
        self.assertEqual((q.queued, sorted(n for _, _, n in q.heap), list(q.batches)), ({"y", "z"}, ["y", "z"], [("b", B.JAN)]))
        q.cancel_month("b", B.JAN)
        self.assertEqual((q.queued, q.heap), (set(), []))

    def test_retry_clears_stale_failed_and_optin_is_clean(self):
        q = suggest.SuggestQueue(workers=0)
        clip_name = next(iter(B.FXS.clips))
        with q.cv:
            q.failed[clip_name] = "boom"
        q.submit_month("a", B.JAN, [clip_name])
        s = q.status("a", B.JAN)
        self.assertEqual((s["running"], s["done"], s["failed"]), (True, 0, {}))
        suggest.set_opt_in(B.PROJ, B.JAN, True)
        suggest.set_opt_in(B.PROJ, B.JAN, False)
        self.assertEqual(list(B.PROJ.optin_file.parent.glob(".*.tmp")), [])


class AspectSuggestions(B.Case):
    def test_suggestion_flags_a_mostly_document_like_second(self):
        for live in (False, True):
            clip = dataclasses.replace(get_clip("v_a.mov"), live=live, duration=1)
            for count in (2, 3):
                samples = [{"t": i / 5, "faces": [], "salient": [], "motion": 0, "utility": i < count} for i in range(5)]
                result = suggest.score_clip(clip, {"samples": samples, "stillTime": 0}, 9 / 16)
                self.assertIs(result[0]["scores"]["utility"], count > 2)

    def test_crop_tracks_subject_on_the_cropped_axis(self):
        sample = [{"faces": [{"x": 0.8, "y": 0.2, "w": 0.1, "h": 0.1, "q": 1}], "salient": []}]
        wide, tall = get_clip("h_b.mov"), get_clip("v_a.mov")
        self.assertEqual(suggest._crop(wide, sample, 16 / 9)[0], {"x": 0.5, "y": 0.5, "zoom": 1})
        self.assertEqual(suggest._crop(tall, sample, 9 / 16)[0], {"x": 0.5, "y": 0.5, "zoom": 1})
        # (0.8*1920 - 607.5/2) / (1920-607.5), and its vertical counterpart.
        self.assertEqual(suggest._crop(wide, sample, 9 / 16)[0], {"x": 0.9389, "y": 0.5, "zoom": 1})
        self.assertEqual(suggest._crop(tall, sample, 16 / 9)[0], {"x": 0.5, "y": 0.0611, "zoom": 1})
        sample[0]["salient"], sample[0]["faces"] = sample[0]["faces"], []
        self.assertEqual(suggest._crop(tall, sample, 16 / 9)[0]["y"], 0.0611)

    def test_scored_cache_separates_aspects_and_reuses_shared_features(self):
        from unittest.mock import patch
        path = C.SUGGEST_DIR / "aspect-test.json"
        path.write_text('{}')
        clip = dataclasses.replace(get_clip("v_a.mov"), live=True)
        features = {"stillTime": 0, "samples": [{"t": 0, "faces": [{"x": 0.8, "y": 0.2, "w": 0.1, "h": 0.1, "q": 1}]}]}
        landscape = dataclasses.replace(B.PROJ, aspect="16:9")
        with patch.object(suggest, "get_clip", return_value=clip), patch.object(suggest, "features_path", return_value=path), patch.object(suggest, "load_features", return_value=features) as load:
            portrait = suggest.suggestions_for(B.PROJ, clip.name)
            wide = suggest.suggestions_for(landscape, clip.name)
            self.assertEqual(portrait[0]["crop"]["y"], 0.5)
            self.assertEqual(wide[0]["crop"]["y"], 0.0611)
            self.assertIs(suggest.suggestions_for(B.PROJ, clip.name), portrait)
            self.assertIs(suggest.suggestions_for(landscape, clip.name), wide)
            self.assertEqual(load.call_count, 2)


class Runner(B.Case):
    def test_two_failed_subtests_count_as_one_failed_method(self):
        import contextlib
        import io
        import unittest
        from unittest.mock import patch
        from . import run

        class Broken(unittest.TestCase):
            def test_both(self):
                for name in ("first", "second"):
                    with self.subTest(name=name):
                        self.fail(name)

        output = io.StringIO()
        suite = unittest.defaultTestLoader.loadTestsFromTestCase(Broken)
        with patch.object(unittest.TestLoader, "loadTestsFromName", return_value=suite), contextlib.redirect_stdout(output):
            self.assertEqual(run.child("probe"), 1)
        log, summary = output.getvalue().rsplit("SUMMARY ", 1)
        self.assertIn("AssertionError: first", log)
        self.assertIn("AssertionError: second", log)
        self.assertEqual(json.loads(summary)["failed"], 1, "Two failures in one method must not produce negative passes")


class RunnerProgress(B.Case):
    @staticmethod
    def step(n, total, failed=False):
        return "PROGRESS " + json.dumps({"total": total, "test": f"test_{n}", "failed": failed}) + "\n"

    def test_reports_about_every_tenth(self):
        from tests import run
        shown, times = [], iter([0, *(4 * n for n in range(1, 21))])
        lines = [(n % 3, x) for n in range(1, 21) for x in (f"test_{n} ... ok\n", self.step(n, 20, n == 3))]
        out = run.follow("ui", lines, shown.append, lambda: next(times))
        self.assertEqual(shown[:3], ["ui          10%  2/20 tests  8 s", "ui         FAILED test_3",
                                     "ui          20%  4/20 tests  16 s  1 failed"])
        self.assertEqual(len(shown), 10, "nine tenths and the failure, the end left to the result line")
        self.assertEqual(out[0], "".join(f"test_{n} ... ok\n" for n in range(3, 21, 3)), "each process keeps its own output")

    def test_short_or_uncounted_suite_stays_quiet(self):
        from tests import run
        for total in (10, 0):
            shown = []
            run.follow("logic", [(0, self.step(n, total)) for n in range(1, 11)], shown.append, lambda: 0)
            self.assertEqual(shown, [])

    def test_parts_add_up_or_fail(self):
        from tests import run
        part = lambda n, failed=0: "noise\nSUMMARY " + json.dumps({"total": 10, "run": n, "failed": failed, "skipped": []}) + "\n"
        self.assertEqual(run.summary([part(4), part(3), part(3)]), {"run": 10, "failed": 0, "skipped": []})
        self.assertEqual(run.summary([part(4), part(3, 1), part(3)])["failed"], 1)
        self.assertEqual(run.summary([part(4), part(3), "crashed"])["failed"], 1)
        self.assertEqual(run.summary([part(4), part(3), part(2)])["failed"], 1, "a case nobody ran")


class HistorySafety(B.Case):
    def test_snapshot_does_not_write_through_existing_links(self):
        from unittest.mock import patch
        import shutil
        proj = P.create("history", "History", "2031-01-01", "2031-01-31")
        self.addCleanup(shutil.rmtree, proj.dir)
        source = C.DATA.parent / "outside.mov"
        now = datetime.now()
        for kind, save in (("2031-01", lambda: E.save(proj, B.JAN, E.empty(B.JAN))),
                           ("year", lambda: Y.save(proj, {})), ("long-clips", lambda: LC.save(proj, {}))):
            with self.subTest(kind=kind):
                save()
                source.write_bytes(b"original")
                os.utime(source, (1, 1))
                link = proj.history_dir / f"{kind}.{now:%Y%m%d-%H%M%S}.json"
                link.hardlink_to(source)
                with patch.object(E, "datetime") as clock, patch.object(LC, "datetime") as long, patch.object(Y, "datetime") as year:
                    clock.now.return_value = long.now.return_value = year.now.return_value = now
                    save()
                self.assertEqual(source.read_bytes(), b"original")
