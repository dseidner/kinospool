"""The browser repeats some of the render's maths for its previews: the crop window (month editor cropRect and
placeCropped), the fit rectangle of a pick shown whole (fitRect, placeFit), the long clip's fades (web/clipedit.js lcEnv) and the music layout
(web/yearedit.js yrMusicLayout). The functions are cut out of the real .js files and run in node on the same
inputs as the Python. Skipped, with a note, when node is not installed (the crop table in tests/crop_table.json
is still checked against Python by the logic suite).
The label is not among them any more: the browser shows the server's picture (label.png), and a test here asserts that
no label geometry is left in web/."""
from __future__ import annotations
import json, re, shutil, subprocess, tempfile, unittest
from pathlib import Path

from . import base as B
from osad import config as C, media, year as Y

FX_YEAR = int(B.PID)

WEB = C.APP_DIR / "web"
NODE = shutil.which("node")


def web_source(file: str) -> str:
    """Treat app.js as the whole month editor, in page order, for the existing source checks."""
    if file != "app.js":
        return (WEB / file).read_text()
    scripts = re.findall(r'<script src="/static/([^"]+\.js)"', (WEB / "index.html").read_text())
    return "\n".join((WEB / name).read_text() for name in scripts[:scripts.index("clipedit.js")])


def js_source(file: str, name: str) -> str:
    """The text of `function name(...) {...}` (or `async function`) or of a one-line `const name = ...;` in a web file."""
    src = web_source(file)
    m = re.search(rf"^[ \t]*(?:async )?function {re.escape(name)}\(", src, re.M)
    if not m:
        m = re.search(rf"^const {re.escape(name)} = .*$", src, re.M)
        if not m:
            raise AssertionError(f"{name} is no longer in web/{file}: the parity test needs updating with it")
        return m.group(0)
    i, depth = src.index("{", m.end()), 0
    for j in range(i, len(src)):
        depth += {"{": 1, "}": -1}.get(src[j], 0)
        if depth == 0:
            return src[m.start():j + 1]
    raise AssertionError(f"could not find the end of {name} in web/{file}")


def run_js(program: str):
    r = subprocess.run([NODE, "-e", program], capture_output=True, text=True, timeout=60)
    if r.returncode != 0:
        raise AssertionError("node failed:\n" + r.stderr[-1500:])
    return json.loads(r.stdout)


@unittest.skipUnless(NODE, "node is not installed: the browser's maths was not compared with Python")
class Parity(B.Case):
    def test_crop_window(self):
        """Both aspects: quantize the browser's continuous window with Python's ties-to-even rule.
        Offsets are recalculated from the rounded window's free space, then rounded and clamped to even."""
        table = json.loads((C.APP_DIR / "tests" / "crop_table.json").read_text())
        rows = []
        for uw, uh, crop, aspect, _ in table:
            crop = crop or {}
            c = {"x": min(1, max(0, crop.get("x", 0.5))), "y": min(1, max(0, crop.get("y", 0.5))), "zoom": min(3, max(1, crop.get("zoom", 1)))}
            rows.append([uw, uh, c, aspect])
        got = run_js(js_source("app.js", "cropRect") + f"\nconst rows = {json.dumps(rows)};\n"
                     "console.log(JSON.stringify(rows.map(([w, h, crop, aspect]) => cropRect({upright_w: w, upright_h: h}, crop, aspect))));")
        for (uw, uh, crop, aspect), js, row in zip(rows, got, table):
            w = min(uw // 2 * 2, max(2, round(js["w"] / 2) * 2))
            h = min(uh // 2 * 2, max(2, round(js["h"] / 2) * 2))
            x = min((uw - w) // 2 * 2, round((js["x"] + (js["w"] - w) * crop["x"]) / 2) * 2)
            y = min((uh - h) // 2 * 2, round((js["y"] + (js["h"] - h) * crop["y"]) / 2) * 2)
            want = media.crop_box(uw, uh, crop, aspect)
            self.assertEqual((w, h, x, y), want, str(row))
            self.assertEqual(list(want), row[-1])
            self.assertClose(js["freeX"], uw - js["w"], 1e-9)
            self.assertClose(js["freeY"], uh - js["h"], 1e-9)

    def test_cropped_thumbnail_placement(self):
        """Continuous preview placement is exact on both axes, for both aspects (no pixel tolerance)."""
        for aspect in (9 / 16, 16 / 9):
            for uw, uh in ((1920, 1080), (1080, 1920), (1081, 1919)):
                crop = {"x": 0.2, "y": 0.8, "zoom": 2.2}
                prog = (f"const outputAspect = () => {aspect};\n" + js_source("app.js", "cropRect") + "\n" + js_source("app.js", "placeCropped") +
                        f"\nconst el = {{style: {{}}}}; placeCropped(el, {{clientWidth: 540}}, {{upright_w: {uw}, upright_h: {uh}}}, {json.dumps(crop)});"
                        "\nconsole.log(JSON.stringify(el.style));")
                st = {k: float(v[:-2]) for k, v in run_js(prog).items()}
                w, h = min(uw, uh * aspect) / crop["zoom"], min(uh, uw / aspect) / crop["zoom"]
                sc = 540 / w
                for k, want in (("width", uw * sc), ("height", uh * sc), ("left", -(uw - w) * crop["x"] * sc), ("top", -(uh - h) * crop["y"] * sc)):
                    self.assertClose(st[k], want, 1e-9, f"{aspect}, {uw}x{uh}, {k}")

    def test_fit_rectangle(self):
        """fitRect is media.fit_rect: the same even sizes and offsets, with no tolerance, for both shapes of output,
        odd source sizes, ties (1215 -> 1216) and extreme shapes."""
        rows = [(uw, uh, W, H) for W, H in ((2160, 3840), (3840, 2160))
                for uw, uh in ((1920, 1080), (1080, 1920), (1440, 1080), (1080, 1080), (1081, 1919), (1919, 1081), (606, 1080), (480, 270),
                               (270, 480), (3840, 2160), (4000, 10), (10, 4000), (1280, 962), (853, 480), (2, 2), (1079, 1917), (718, 1278))]
        rows += [(uw, 1080, 2160, 3840) for uw in range(1081, 2400, 7)] + [(1080, uh, 3840, 2160) for uh in range(1081, 2400, 7)]
        got = run_js(js_source("app.js", "fitRect") + f"\nconsole.log(JSON.stringify({json.dumps(rows)}.map((r) => fitRect(...r))));")
        ties = 0
        for row, js in zip(rows, got):
            self.assertEqual((js["w"], js["h"], js["x"], js["y"]), media.fit_rect(*row), str(row))
            s = min(row[2] / row[0], row[3] / row[1])
            ties += (row[0] * s) % 2 == 1 or (row[1] * s) % 2 == 1
        self.assertGreater(ties, 3, "the table must hold sizes that land exactly between two even numbers")

    def test_framed_placement(self):
        """placeFramed: a pick shown whole puts its picture at the fit rectangle, as fractions of the output-shaped
        box, and asks for the box's background; a cropped one is placed as before and switches the background off.
        isFit / setFit keep "fit" on the item only while it is set."""
        prog = '\n'.join(js_source("app.js", n) for n in ("isFit", "setFit", "fitRect", "placeFit", "placeFramed", "cropRect", "placeCropped")) + '''
const S = {project: {width: 2160, height: 3840}}, outputAspect = () => S.project.width / S.project.height;
const bgs = [], fitBackground = (box, src) => bgs.push(src ? src.name : null);
const el = {name: 'el', style: {}}, box = {clientWidth: 540}, c = {upright_w: 1920, upright_h: 1080};
const item = {crop: {x: 0, y: 0.5, zoom: 1}};
setFit(item, true); const on = {...item}; placeFramed(el, box, c, item); const whole = {...el.style};
placeFramed(el, box, c, item, false);
setFit(item, false); const off = {...item}; placeFramed(el, box, c, item); const cropped = {...el.style};
console.log(JSON.stringify({on, off, whole, cropped, bgs, fits: [isFit(on), isFit(off), isFit(null), isFit({fit: 'crop'})]}));
'''
        got = run_js(prog)
        self.assertEqual((got["on"].get("fit"), "fit" in got["off"], got["fits"]), ("fit", False, [True, False, False, False]))
        self.assertEqual(got["whole"], {"width": "100.0000%", "height": f"{1216 / 3840 * 100:.4f}%", "left": "0.0000%", "top": f"{1312 / 3840 * 100:.4f}%"})
        self.assertEqual(got["bgs"], ["el", None], "the picture is the background's source; bg = false leaves the box alone")
        for k, want in (("width", 1920 * 540 / 607.5), ("height", 960), ("left", 0), ("top", 0)):
            self.assertClose(float(got["cropped"][k][:-2]), want, 1e-9, k)

    def test_smooth_switch_and_loop_address(self):
        """isSmooth is media.is_smooth: Live Photos only, only when the project smooths, unless the pick says "off". The
        loop's address changes with it, so a card never plays the other version from the browser's cache."""
        prog = '\n'.join(js_source("app.js", n) for n in ("canSmooth", "isSmooth", "setSmooth", "loopUrl")) + '''
const S = {project: {video: {smoothLive: true}}}, live = {live: true}, other = {live: false}; let clip = live;
const clipOf = () => clip, p = {source: 'a b.mov', inFrame: 3, frames: 30, crop: {zoom: 1}};
const got = {is: [isSmooth(p, live), isSmooth(p, other), isSmooth(p, null)], on: loopUrl(p)};
setSmooth(p, false); got.off = [p.smooth, isSmooth(p, live), loopUrl(p)]; setSmooth(p, true); got.kept = 'smooth' in p;
clip = other; got.other = loopUrl(p); clip = live; S.project.video.smoothLive = false; got.none = [isSmooth(p, live), loopUrl(p)];
console.log(JSON.stringify(got));
'''
        plain = "/api/loop/a%20b.mov?f=3&n=30&z=1"
        self.assertEqual(run_js(prog), {"is": [True, False, False], "on": plain + "&s=1", "off": ["off", False, plain], "kept": False, "other": plain, "none": [False, plain]})

    def test_fit_preview_is_wired_everywhere_and_has_no_second_video(self):
        """Every preview frames through placeFramed (the cull cards, the month player, the long clip) or its own
        stage layout (the editor); the background is a canvas, and the numbers of its look come from the server."""
        app, clip, css = (web_source(n) for n in ("app.js", "clipedit.js", "styles.css"))
        self.assertEqual(len(re.findall(r"placeFramed\(", app)), 8, "its definition, three for the cull cards, two for their loops, two for the month player")
        self.assertIn("placeFramed(lcv, stage, info, c)", clip)
        self.assertEqual(len(re.findall(r"placeCropped\(", app + clip)), 2, "only its definition and placeFramed call it")
        self.assertEqual(len(re.findall(r"watchFitVideo\(", app + clip)), 4, "the editor, the month player, the long clip (and the function)")
        bg = js_source("app.js", "fitBackground")
        self.assertIn("document.createElement('canvas')", bg)
        self.assertNotIn("video", bg.replace("S.project.video", ""))
        self.assertIn("S.project.video.fitLook", bg)
        self.assertNotRegex(app + clip, r"blur\(\d|brightness\(0?\.\d")
        self.assertRegex(css, r"\.fit-bg \{ position: absolute;")
        self.assertNotIn("orientation: 'hidden by", app, "no pick is set aside for its orientation")

    def test_the_browser_draws_no_label_of_its_own(self):
        """The label over a preview is the server's picture of the whole frame (label.png). The browser has no
        label size, margin or position: not as numbers in the scripts, not as text styled to look like it."""
        app, clip, css = (web_source(n) for n in ("app.js", "clipedit.js", "styles.css"))
        html = (WEB / "index.html").read_text()
        for path in WEB.glob("*.js"):
            self.assertNotRegex(path.read_text(), r"\b202\b|--label-|fontSize[^\n]*project\.(height|width)|62 / S\.project|100 / S\.project", path.name)
        self.assertNotRegex(css, r"--label-|\.label-ghost|\.mp-label|\.lc-label")
        for el in ("labelGhost", "mpLabel", "lcLabel", "yrLabel"):
            self.assertRegex(html, rf'<img class="label-img" id="{el}"', el)
        self.assertRegex(css, r"\.label-img \{ position: absolute; inset: 0; width: 100%; height: 100%;")
        self.assertIn("class: 'label-img clabel'", app)
        self.assertEqual(len(re.findall(r"setLabelImg\(", app + clip)), 5, "the crop window, the month player, the cull cards, the long clip (and the function)")
        self.assertIn(f"const FPS = {C.FPS};", app)
        # the title is drawn in the label's font: its picture's URL follows the style key too
        self.assertIn("&v=${S.project.video.labelKey}", js_source("clipedit.js", "lcTitleUrl"))
        self.assertIn("lcTitleUrl(c)", js_source("clipedit.js", "lcSyncTitleImg"))
        # the full video plays a clip from its preview file with the same two pictures over it
        live = js_source("yearedit.js", "yrLivePaint")
        self.assertIn("setLabelImg($('#yrLabel')", live)
        self.assertIn("lcTitleUrl(c)", live)
        # the settings preview asks by day: its URL holds what decides the text
        self.assertIn("S.project.video.label.pattern", js_source("app.js", "labelPreviewUrl"))

    def test_label_image_urls(self):
        """labelUrl / setLabelImg: the project's route, the text, one of a few widths, and the style's key and the
        shape, so a picture the browser kept is never a stale one. No text hides the picture and asks for nothing."""
        prog = '\n'.join(js_source("app.js", n) for n in ("pUrl", "LABEL_WIDTHS", "labelUrl", "setLabelImg", "clipOf", "pickLabel")) + '''
const img = {dataset: {}, removeAttribute(k) { delete this[k]; }};
const out = {urls: [100, 240, 241, 480, 900, 5000].map((w) => labelUrl('Jan 6 & more', w))};
setLabelImg(img, 'Jan', 300); out.shown = {hidden: img.hidden, src: img.src};
S.project.video.labelKey = 'k2'; setLabelImg(img, 'Jan', 300); out.restyled = img.src;
setLabelImg(img, '', 300); out.none = {hidden: img.hidden, src: img.src ?? null};
setLabelImg(null, 'Jan', 300);
out.pick = [pickLabel({source: 'a.mov'}), pickLabel({source: 'gone.mov'}), pickLabel(null)];
console.log(JSON.stringify(out));
'''
        got = run_js("const S = {project: {id: 'trip', video: {labelKey: 'k1', aspect: '9:16'}}, clips: new Map([['a.mov', {label: 'Jan 6'}]])};\n" + prog)
        self.assertEqual(got["urls"], [f"/api/p/trip/label.png?text=Jan%206%20%26%20more&w={w}&v=k1-9:16" for w in (240, 240, 480, 480, 960, 960)])
        self.assertEqual(got["shown"], {"hidden": False, "src": "/api/p/trip/label.png?text=Jan&w=480&v=k1-9:16"})
        self.assertEqual(got["restyled"], "/api/p/trip/label.png?text=Jan&w=480&v=k2-9:16")
        self.assertEqual(got["none"], {"hidden": True, "src": None})
        self.assertEqual(got["pick"], ["Jan 6", "", ""])
        for path in WEB.glob("*.js"):
            self.assertNotRegex(path.read_text(), r"9\s*/\s*16|16\s*/\s*9|\b3840\b|\b2160\b", path.name)

    def test_long_clip_fades(self):
        """lcEnv (what the long-clip editor shows at a frame) against what the render does (measured in the longclips
        suite): fade in, title and sound agree exactly. Both divide the fade to black by frames - 1, so its last frame is fully black."""
        c = {"inFrame": 20, "frames": 80, "fadeIn": 15, "fadeOut": {"start": 70, "frames": 20}, "audioFadeIn": 10, "audioFadeOut": 12,
             "title": {"text": "T", "start": 40, "end": 85, "fade": 10}}
        prog = "\n".join(js_source("clipedit.js", n) for n in ("clampN", "lcEnd", "lcHasTitle", "lcEnv"))
        prog += f"\nconst c = {json.dumps(c)}; const out = []; for (let f = 20; f < 100; f++) out.push(lcEnv(c, f)); console.log(JSON.stringify(out));"
        clamp = lambda v: min(1.0, max(0.0, v))
        for k, js in enumerate(run_js(prog)):
            self.assertClose(js["pic"], clamp(k / 15) * (1 - clamp((k - 50) / 19)), 1e-9, f"picture at frame {k}")
            if k <= 50:
                self.assertClose(js["pic"], clamp(k / 15), 1e-9, f"picture at frame {k}")
            self.assertClose(js["ttl"], clamp((k - 20) / 10) * clamp((65 - k) / 10) if 20 <= k < 65 else 0, 1e-9, f"title at frame {k}")
            self.assertClose(js["snd"], clamp(k / 10) * clamp((80 - k) / 12), 1e-9, f"sound at frame {k}")

    def test_a_clip_cut_in_two(self):
        """yrSplitClip / yrSplitDoc (S in the full video): the two halves are the clip's frames exactly once, each is a
        clip the server would save unchanged, what is seen and heard at every frame is what the whole clip showed
        (the sound's fades at the outer ends, the title across the cut), and the new half plays right behind the first."""
        from osad import longclips as LC, year as Y
        whole = {"id": "lc_whole", "name": "Speech", "source": "v_a.mov", "inFrame": 20, "frames": 80, "crop": {"x": 0.3, "y": 0.6, "zoom": 1.5},
                 "gain": -3.0, "label": "Jun", "fadeIn": 15, "fadeOut": {"start": 85, "frames": 15}, "audioFadeIn": 10, "audioFadeOut": 12,
                 "title": {"text": "T", "start": 30, "end": None, "fade": 10, "size": 200, "y": 0.5, "shadow": True}, "fit": "fit"}
        self.assertEqual(LC.normalise_clip(whole), whole)
        doc = {"longClips": [{"id": "lc_x", "after": "start"}, {"id": "lc_whole", "after": "2031-03"}, {"id": "lc_y", "after": "2031-03"}],
               "sequence": [{"clip": "lc_whole"}, {"month": "2031-03"}, {"clip": "lc_y"}, {"clip": "lc_x"}]}
        prog = "\n".join(js_source(f, n) for f, n in (("clipedit.js", "clampN"), ("clipedit.js", "lcEnd"), ("clipedit.js", "lcHasTitle"), ("clipedit.js", "lcEnv"),
                                                      ("yearedit.js", "yrSplitClip"), ("yearedit.js", "yrSplitDoc")))
        prog += f"""
const whole = {json.dumps(whole)}, a = JSON.parse(JSON.stringify(whole)), b = yrSplitClip(a, 60, 'lc_half');
const doc = {json.dumps(doc)}, plain = {{ longClips: JSON.parse(JSON.stringify(doc.longClips)) }};
yrSplitDoc(doc, 'lc_whole', 'lc_half'); yrSplitDoc(plain, 'lc_whole', 'lc_half');
const env = []; for (let f = 20; f < 100; f++) env.push([lcEnv(whole, f), lcEnv(f < 60 ? a : b, f)]);
const again = yrSplitClip(JSON.parse(JSON.stringify(b)), 70, 'lc_third');
const late = JSON.parse(JSON.stringify(whole)), lateB = yrSplitClip(late, 90, 'lc_late');
console.log(JSON.stringify({{ a, b, doc, plain, env, name3: again.name, late, lateB }}));"""
        r = run_js(prog)
        a, b = r["a"], r["b"]
        self.assertEqual((a["inFrame"], a["frames"], b["inFrame"], b["frames"]), (20, 40, 60, 40))
        self.assertEqual((a["id"], b["id"], a["name"], b["name"], r["name3"]), ("lc_whole", "lc_half", "Speech", "Speech (2)", "Speech (3)"))
        for half in (a, b, r["late"], r["lateB"]):
            self.assertEqual(LC.normalise_clip(half), half, "a half is a clip as the server saves it")
            self.assertEqual({k: half[k] for k in ("source", "crop", "gain", "label", "fit")}, {k: whole[k] for k in ("source", "crop", "gain", "label", "fit")})
        self.assertEqual((a["fadeIn"], b["fadeIn"], a["audioFadeIn"], b["audioFadeIn"], a["audioFadeOut"], b["audioFadeOut"]), (15, 0, 10, 0, 0, 12))
        self.assertEqual((a["fadeOut"], b["fadeOut"]), (None, {"start": 85, "frames": 15}))                 # the fade starts in the second half
        self.assertEqual((r["late"]["fadeOut"], r["lateB"]["fadeOut"]), ({"start": 85, "frames": 15}, None))    # cut inside the fade: it stays with the first
        self.assertEqual((a["title"]["end"], b["title"]["start"], b["title"]["fade"]), (None, 60, 0))
        for k, (was, now) in enumerate(r["env"]):
            for what in ("pic", "ttl", "snd"):
                self.assertClose(now[what], was[what], 1e-9, f"{what} at frame {20 + k}")
        self.assertEqual(r["doc"]["longClips"], [{"id": "lc_x", "after": "start"}, {"id": "lc_whole", "after": "2031-03"}, {"id": "lc_half", "after": "2031-03"}, {"id": "lc_y", "after": "2031-03"}])
        self.assertEqual(r["doc"]["sequence"], [{"clip": "lc_whole"}, {"clip": "lc_half"}, {"month": "2031-03"}, {"clip": "lc_y"}, {"clip": "lc_x"}])
        self.assertNotIn("sequence", r["plain"])     # no stored order: none is made, the place in longClips is the order
        self.assertEqual([i for k, i in Y.order(["2031-03"], r["plain"]) if k == "long"], ["lc_x", "lc_whole", "lc_half", "lc_y"])
        self.assertEqual([i for k, i in Y.order(["2031-03"], r["doc"]) if k == "long"], ["lc_whole", "lc_half", "lc_y", "lc_x"])

    def test_music_layout(self):
        """yrMusicLayout against year.music_layout ("keep the two alike"). The browser also lists tracks that start
        after the end of the video (with length 0); the export leaves them out."""
        import array, wave
        for name in ("a.wav", "b.wav", "c.wav"):
            with wave.open(str(B.PROJ.music_dir / name), "wb") as w:
                w.setnchannels(1)
                w.setsampwidth(2)
                w.setframerate(8000)
                w.writeframes(array.array("h", [1000] * 80000).tobytes())
        t = lambda f, i, o, x: {"id": f, "file": f, "in": i, "out": o, "gain": 0, "xfade": x}
        doc = {"music": [t("a.wav", 1, 5, 3), t("missing.wav", 0, 9, 1), t("b.wav", 0, 2, 0.5), t("c.wav", 0.5, 10, 0)],
               "musicStart": 2, "musicFadeIn": 1, "musicFadeOut": 4}
        for total in (9.0, 6.0, 2.5, 30.0):
            prog = (f"const YR = {{doc: {json.dumps(doc)}}}; const yrTotal = () => {total}; const yrFileInfo = (f) => f !== 'missing.wav';\n"
                    + js_source("yearedit.js", "yrMusicLayout") + "\nconsole.log(JSON.stringify(yrMusicLayout().map(({t, ...rest}) => rest)));")
            js = {x["id"]: x for x in run_js(prog)}
            py = Y.music_layout(B.PROJ, doc, total)
            self.assertEqual([x["id"] for x in py], [i for i, x in js.items() if x["start"] < total], f"total {total}")
            for x in py:
                for k in ("start", "len", "full", "src", "fin", "fout", "gain"):
                    self.assertClose(js[x["id"]][k], x[k], 1e-9, f"{x['id']} {k} (total {total})")

    def test_play_order(self):
        """yrOrder against year.order ("keep the two alike"): old documents, stored orders, and what a stored order
        does not list."""
        ms = [f"{FX_YEAR}-{m:02d}" for m in range(1, 7)]
        clips = [{"id": "lc_end", "after": "end"}, {"id": "lc_s", "after": "start"}, {"id": "lc_f", "after": ms[1]}, {"id": "lc_f2", "after": ms[1]},
                 {"id": "lc_x", "after": ms[5]}]
        seqs = [None, [], [{"month": ms[2]}, {"clip": "lc_s"}, {"month": ms[0]}, {"month": ms[1]}, {"clip": "lc_f"}, {"month": ms[3]}],
                [{"month": ms[3]}, {"clip": "lc_end"}, {"month": ms[1]}], [{"clip": "lc_x"}, {"clip": "lc_end"}],
                [{"month": ms[5]}, {"month": ms[4]}, {"clip": "lc_f2"}, {"month": ms[0]}, {"clip": "nope"}, {"month": "1999-01"}, {"month": ms[5]}]]
        docs = [{"longClips": cl, **({} if sq is None else {"sequence": sq})} for sq in seqs for cl in (clips, clips[:1], [])]
        got = run_js(js_source("yearedit.js", "yrOrder") + f"\nconst ms = {json.dumps(ms)}, docs = {json.dumps(docs)};\n"
                     "console.log(JSON.stringify(docs.map((d) => yrOrder(ms, d))));")
        for doc, js in zip(docs, got):
            self.assertEqual([tuple(x) for x in js], Y.order(ms, doc), str(doc))

    def test_crop_keyboard_routes_both_axes_without_selecting_another_pick(self):
        sources = '\n'.join(js_source('app.js', n) for n in ('isFit', 'setFit', 'cropRect', 'moveCrop', 'setZoom', 'toggleFit', 'appKey'))
        program = '''
const p = {id: 'p', crop: {x: 0.5, y: 0.5, zoom: 1}};
const S = {project: {}, edits: {picks: [p, {id: 'other'}]}, sel: new Set(), selectedId: 'p'};
const LC = {open: false}, YR = {open: false}, SK = {}, document = {activeElement: {tagName: 'BODY'}};
const $ = () => ({hidden: true, contains: () => false});
const anyModal = () => false, setOpen = () => false, selPick = () => p, target = () => ({});
const outputAspect = () => 16 / 9, clipOf = () => ({upright_w: 1080, upright_h: 1920});
const changes = [], selections = [];
const mutate = (key, fn) => { changes.push(key); fn(); }, select = (id) => selections.push(id);
function key(k, altKey = false) { appKey({key: k, altKey, preventDefault() {}}); }
''' + sources + '''
key('ArrowDown', true); const down = {...p.crop};
key('ArrowUp', true); const up = {...p.crop};
key('ArrowLeft', true); const noX = {...p.crop};
key('ArrowDown');
setZoom(2.5); key('ArrowRight', true); const zoomed = {...p.crop};
setZoom(4); const max = p.crop.zoom;
setZoom(0); key('ArrowUp', true); const final = {...p.crop};
key('w'); const whole = {...p}; setZoom(2); key('ArrowUp', true); key(']'); const kept = {...p.crop};
key('W'); const back = {...p};
console.log(JSON.stringify({down, up, noX, zoomed, max, final, changes, selections, whole, kept, back}));
'''
        got = run_js(program)
        self.assertEqual(got['down'], {'x': 0.5, 'y': 0.52, 'zoom': 1})
        self.assertEqual(got['up'], got['noX'])
        self.assertEqual(got['up']['y'], 0.5)
        self.assertEqual(got['zoomed'], {'x': 0.52, 'y': 0.5, 'zoom': 2.5})
        self.assertEqual(got['max'], 3)
        self.assertEqual(got['final'], {'x': 0.52, 'y': 0.48, 'zoom': 1})
        self.assertEqual(got['selections'], ['other'])
        # W shows the whole frame: the crop is kept and cannot be changed until W switches it off again
        self.assertEqual((got['whole'].get('fit'), got['kept'], 'fit' in got['back']), ('fit', got['final'], False))
        self.assertEqual(got['changes'].count('fit'), 2)
        self.assertEqual(got['changes'].count('cropx'), 1, 'no edit when horizontal movement is impossible')
        self.assertIn('id="zoom" min="1" max="3"', (WEB / 'index.html').read_text())

    def test_vertical_crop_badge_and_suggestion_refresh(self):
        # A tiny DOM stand-in exercises the real render functions and their stored click handlers.
        sources = '\n'.join(js_source('app.js', n) for n in ('isFit', 'canSmooth', 'isSmooth', 'cropChanged', 'pickRow', 'tFrac', 'fracT', 'renderCardSuggestions', 'showSugPop'))
        program = '''
function h(tag, attrs = {}, ...kids) {
  return {tag, attrs, children: kids.flat().filter(x => x != null && x !== false), style: {},
    addEventListener() {}, append(x) { this.children.push(x); }, replaceChildren(...xs) { this.children = xs; }};
}
function text(el) { return typeof el === 'object' ? (el.children || []).map(text).join(' ') : String(el); }
const c = {name: 'a', date: '2031-01-05', time: '10:00', duration: 4};
const S = {selectedId: 'p', view: {label: 'Jan'}};
const clipOf = () => c, thumbStyle = () => ({}), whoBadge = () => null, trashIcon = () => null, fmtT = x => x + 's';
const row = h('div'), pop = h('div'); pop.offsetWidth = 200; pop.offsetHeight = 200;
const $ = s => s === '.sugrow' ? row : pop, $$ = () => [];
const FPS = 30, window = {innerWidth: 1000}, hideSugPop = () => {}, defFrames = () => 30;
const card = {_dense: false, _meta: {times: [0]}, classList: {toggle() {}}};
let sugs = [{inFrame: 0, frames: 30, rank: 1, crop: {x: 0.5, y: 0.5, zoom: 1}}], clicked;
const sugsOf = () => sugs, cueAt = (c, t, cue) => { clicked = cue.crop; };
''' + sources + '''
const badge = text(pickRow({id: 'p', in: 0, frames: 30, crop: {x: 0.5, y: 0.2, zoom: 1}}));
const wholeBadge = text(pickRow({id: 'p', in: 0, frames: 30, crop: {x: 0.5, y: 0.2, zoom: 1}, fit: 'fit'}));
renderCardSuggestions(card, c, null); const first = row.children[0];
renderCardSuggestions(card, c, null); const reused = first === row.children[0];
sugs = [{...sugs[0], crop: {...sugs[0].crop, y: 0.2}}];
renderCardSuggestions(card, c, null); row.children[0].attrs.onclick({stopPropagation() {}}); const vertical = clicked;
sugs = [{...sugs[0], crop: {...sugs[0].crop, zoom: 2.5}}];
renderCardSuggestions(card, c, null); row.children[0].attrs.onclick({stopPropagation() {}}); const zoom = clicked;
showSugPop({getBoundingClientRect: () => ({left: 50, width: 100, top: 400})}, c, sugs[0]);
// A chip sits under its own second of the filmstrip: four tiles over 4 s in a 400px row, a second from 2 s on.
card._meta.times = [0, 1, 2, 3]; row.clientWidth = 400;
sugs = [{...sugs[0], inFrame: 60}];
renderCardSuggestions(card, c, null); const placed = row.children[0].attrs.style;
// Two that are 1.5 s apart fit side by side there; in a 40px row their chips would touch, so they take two lanes.
sugs = [{...sugs[0], inFrame: 60, rank: 1}, {...sugs[0], inFrame: 15, rank: 2}];
renderCardSuggestions(card, c, null); const wide = row.children.map(x => [text(x), x.attrs.style.left, x.attrs.style.top]);
row.clientWidth = 40;
renderCardSuggestions(card, c, null); const narrow = row.children.map(x => [text(x), x.attrs.style.left, x.attrs.style.top]);
const back = [fracT(card, c, tFrac(card, c, 2.5)), fracT({...card, _dense: true}, c, 0.25)];
console.log(JSON.stringify({badge, wholeBadge, reused, vertical, zoom, pop: text(pop), placed, wide, narrow, rowH: row.style.height, back}));
'''
        got = run_js(program)
        self.assertEqual(got['placed'], {'left': '200px', 'width': '100px', 'top': '0px'})
        self.assertEqual(got['wide'], [['✦2', '50px', '0px'], ['✦1', '200px', '0px']])
        self.assertEqual(got['narrow'], [['✦2', '5px', '0px'], ['✦1', '16px', '19px']])   # the last one stops at the row's end
        self.assertEqual(got['rowH'], '35px')
        self.assertEqual(got['back'], [2.5, 1])
        self.assertIn('· crop', got['badge'])
        self.assertIn('· whole frame', got['wholeBadge'])
        self.assertNotIn('· crop', got['wholeBadge'])
        self.assertTrue(got['reused'])
        self.assertEqual(got['vertical'], {'x': 0.5, 'y': 0.2, 'zoom': 1})
        self.assertEqual(got['zoom'], {'x': 0.5, 'y': 0.2, 'zoom': 2.5})
        self.assertIn('Crop x 0.50 · y 0.20 · 2.50×', got['pop'])

    def test_click_on_a_frame_starts_at_the_skimmed_moment(self):
        """With hover-skim on, a mouse click on a tile cues the moment under the pointer; with it off, or from the
        keyboard, the tile's own start. (A 380 s clip has 12 tiles: one is over half a minute wide.)"""
        sources = '\n'.join(js_source('app.js', n) for n in ('fracT', 'skimHit', 'onTile'))
        program = '''
const FPS = 30, c = {name: 'a', duration: 380};
const times = Array.from({length: 12}, (_, i) => i * 380 / 12);
const card = {dataset: {name: 'a'}, _dense: false, _meta: {times}, contains: () => true};
const tile = {dataset: {i: '3'}, classList: {contains: () => false}, getBoundingClientRect: () => ({left: 100, width: 80})};
const S = {clips: new Map([['a', c]])};
let allowed = true, cued;
const skimAllowed = () => allowed, cueAt = (c, t) => { cued = t; };
''' + sources + '''
const ev = (over) => ({clientX: 140, detail: 1, pointerType: 'mouse', target: {closest: (q) => q === '.clip' ? card : tile}, ...over});
const out = [];
onTile(c, times[3], ev()); out.push(cued);
onTile(c, times[3], ev({detail: 0})); out.push(cued);
onTile(c, times[3], ev({pointerType: 'touch'})); out.push(cued);
allowed = false; onTile(c, times[3], ev()); out.push(cued);
onTile(c, times[3]); out.push(cued);
console.log(JSON.stringify(out));
'''
        got = run_js(program)
        self.assertAlmostEqual(got[0], 3.5 * 380 / 12)
        self.assertEqual(got[1:], [95] * 4)

    def test_cull_resize_observes_stage_and_grid(self):
        """The culling center lays itself out again when its grid or its stage changes size. (The labels need nothing:
        they are pictures stretched over their frames.)"""
        sources = '\n'.join(js_source('app.js', n) for n in ('layoutCull', 'mpLayout', 'mpFitBg', 'observeCullLayout'))
        program = '''
const p = {id: 'p', crop: {}}, grid = {}, stage = {clientHeight: 200};
const card = {_img: {naturalWidth: 10}, _box: {clientHeight: 80}};
const S = {cull: true, edits: {picks: [p]}};
const MP = {cur: 'p', vids: [{}, {}], loaded: [null, null], active: 0}, cullCards = new Map([['p', card]]), CL = {vids: new Map()};
const $ = s => ({'#cullGrid': grid, '#mpStage': stage})[s];
const clipOf = () => ({});
let placed = 0, bg = 0; const placeFramed = () => { placed++; }, isFit = () => false, fitBackground = () => { bg++; };
let callback; const observed = [];
class ResizeObserver { constructor(fn) { callback = fn; } observe(el) { observed.push(el); } }
''' + sources + '''
observeCullLayout(); callback(); callback();
console.log(JSON.stringify({placed, bg, watchesBoth: observed.includes(grid) && observed.includes(stage)}));
'''
        got = run_js(program)
        self.assertTrue(got['watchesBoth'])
        self.assertEqual(got['placed'], 2)
        self.assertEqual(got['bg'], 2, 'the month player sets its fit background again with each layout')

    def test_month_render_button_distinguishes_stale_files(self):
        """The play button joined to Render is an icon: a stale file shows in its class (a dot), its tooltip and its
        name for a screen reader. Render names the month in a span of its own, which a narrow bar hides."""
        got = run_js('''
const el = () => { const e = {attrs: {}, cls: {}, setAttribute(k, v) { e.attrs[k] = v; }, classList: {toggle(c, on) { e.cls[c] = on; }},
  snap: () => ({hidden: e.hidden, title: e.title, stale: e.cls.stale, label: e.attrs['aria-label']})}; return e; };
const S = {view: {label: 'Jan'}}, els = {'#renderBtn': el(), '#renderBtn .rb-what': el(), '#playRenderBtn': el(), '#pfRender': el()};
const $ = s => els[s];
''' + js_source('app.js', 'updateRenderButtons') + '''
updateRenderButtons({exists: true, current: false, mtime: 12}); const stale = els['#playRenderBtn'].snap();
updateRenderButtons({exists: true, current: true, mtime: 13}); const current = els['#playRenderBtn'].snap();
updateRenderButtons({exists: false, current: false});
console.log(JSON.stringify({stale, current, missing: els['#playRenderBtn'].snap(), what: els['#renderBtn .rb-what'].textContent, render: els['#renderBtn'].title}));
''')
        self.assertEqual((got['stale']['stale'], got['stale']['label'], got['stale']['hidden']), (True, 'Play previous render', False))
        self.assertIn('render again', got['stale']['title'])
        self.assertEqual((got['current']['stale'], got['current']['label'], got['current']['title']), (False, 'Play render', 'Play the render of Jan'))
        self.assertTrue(got['missing']['hidden'])
        self.assertEqual((got['what'], got['render']), (' Jan', 'Render Jan'))

    def test_top_bar_returns_on_a_long_scroll_up_by_hand(self):
        """syncHead pins the top bar after BAR_PULL px of scrolling up by hand without a pause, and lets it go on the
        way down. Short scrolls, scrolls with a pause, jumps the app makes and moves along the frames do not."""
        got = run_js('''
const cls = () => { const s = new Set(); return {add: c => s.add(c), remove: c => s.delete(c), toggle: (c, on) => (on ? s.add(c) : s.delete(c)), has: c => s.has(c)}; };
const root = {style: {setProperty(k, v) { root.head = v; }}, classList: cls()}, strip = {classList: cls(), matches: () => false};
let clock = 1000, held = false;
const window = {scrollY: 0}, document = {documentElement: root}, performance = {now: () => clock};
const $ = () => strip, SK = {movedAt: -1e9}, closeFrameMenu = () => {}, popOpen = () => false, placePop = () => {}, barHeld = () => held;
const setTimeout = () => 0, clearTimeout = () => {};
let barOn = false, barUp = 0, barUpAt = 0, barY = 0, barTimer = null, handUntil = 0, headY = 0, headShown = -1, stripHold = 0;
''' + ''.join(js_source('app.js', n) + '\n' for n in ('HEAD_H', 'headSize', 'setBar', 'pageJumped', 'syncHead')) + '''
const go = (by, {hand = true, wait = 16, n = 1} = {}) => { for (let i = 0; i < n; i++) {
  clock += wait; if (hand) handUntil = clock + 250; else handUntil = 0; window.scrollY = Math.max(0, window.scrollY + by); syncHead(); } return barOn; };
const out = {};
go(3000); out.away = [barOn, root.head, root.classList.has('bar-seen')];
out.short = go(-20, {n: 7}); out.long = go(-20); out.shown = [root.head, root.classList.has('bar-seen')];
held = true; out.held = go(100); held = false; out.down = go(20); out.stripAway = strip.classList.has('away');
out.paused = go(-100, {wait: 600, n: 4}); go(50);
out.jump = go(-500, {hand: false}); go(50);
go(-20); window.scrollY -= 500; pageJumped(); out.rebuilt = go(-20); go(50);
strip.classList.add('away');
SK.movedAt = clock + 1e6; out.skimming = go(-20, {n: 9}); out.stripStill = strip.classList.has('away');
SK.movedAt = -1e9; out.after = go(-20); out.full = go(-20, {n: 8});
go(-5000); out.top = [window.scrollY, barOn, root.head];
go(30); out.nearTop = [barOn, root.head, strip.classList.has('away')];
held = true; out.menuAtTop = [go(300), root.head]; held = false;
console.log(JSON.stringify(out));
''')
        self.assertEqual(got, {
            'away': [False, '0px', False], 'short': False, 'long': True, 'shown': ['60px', True], 'held': True, 'down': False,
            'stripAway': True, 'paused': False, 'jump': False, 'rebuilt': False, 'skimming': False, 'stripStill': True, 'after': False, 'full': True, 'top': [0, False, '60px'],
            'nearTop': [False, '30px', False], 'menuAtTop': [True, '60px']})

    def test_render_state_answers_that_come_back_late_are_dropped(self):
        """syncRenderState (asked after each save) applies an answer only while nothing newer has said what the
        render is: a later save's question, or a render that finished in between (updateRenderButtons)."""
        got = run_js('''
const el = () => { const e = {attrs: {}, cls: {}, setAttribute(k, v) { e.attrs[k] = v; }, classList: {toggle(c, on) { e.cls[c] = on; }}}; return e; };
const S = {view: {label: 'Jan'}, month: '2031-01', months: [{month: '2031-01', rendered: true}]}, els = {'#renderBtn': el(), '#renderBtn .rb-what': el(), '#playRenderBtn': el(), '#pfRender': el()};
const $ = s => els[s], pUrl = u => u, asked = []; let navs = 0;
const api = () => new Promise(res => asked.push(res)), renderMonthNav = () => { navs++; };
const tick = () => new Promise(r => setTimeout(r, 0));
''' + js_source('app.js', 'updateRenderButtons') + js_source('app.js', 'syncRenderState') + '''
(async () => {
  const out = {};
  // edit, save, undo, save: the first answer (stale) comes back last
  syncRenderState('2031-01'); syncRenderState('2031-01');
  asked[1]({state: 'idle', exists: true, current: true}); await tick();
  asked[0]({state: 'idle', exists: true, current: false}); await tick();
  out.overlap = [S.renderCurrent, S.months[0].rendered, navs];
  // an answer from before a render finished arrives after it
  syncRenderState('2031-01');
  updateRenderButtons({state: 'done', exists: true, current: true});
  asked[2]({state: 'idle', exists: true, current: false}); await tick();
  out.afterRender = S.renderCurrent;
  // the plain case: the save left the render behind
  syncRenderState('2031-01'); asked[3]({state: 'idle', exists: true, current: false}); await tick();
  out.plain = [S.renderCurrent, S.months[0].rendered, navs, els['#playRenderBtn'].cls.stale];
  // not while a render runs, and not for a month that is no longer open
  S.renderCurrent = true;
  syncRenderState('2031-01'); asked[4]({state: 'rendering', exists: true, current: false}); await tick();
  syncRenderState('2031-01'); S.month = '2031-02'; asked[5]({state: 'idle', exists: true, current: false}); await tick();
  out.guards = S.renderCurrent;
  console.log(JSON.stringify(out));
})();
''')
        self.assertEqual(got, {"overlap": [True, True, 0], "afterRender": True, "plain": [False, False, 1, True], "guards": True})


@unittest.skipUnless(NODE and (C.APP_DIR / "node_modules" / "eslint").is_dir(), "node or ESLint is not installed: the lint rule was not tried")
class LintHas(B.Case):
    def test_has_on_a_container_is_refused(self):
        """app/check lint: :has() on what holds all the clips makes the browser restyle the page at every change."""
        bad = ["body:not(.culling):has(#bar:not([hidden])) .toast", "html:has(.a)", ":root:has(.a)", "main:has(.a)", ".x #days:has(.a)",
               ".culling:has(.a)", ".bar-on:has(.a)", "body:not(:has(.a))", ":is(body, .x):has(.a)", ":has(.a)", "body :has(.a)", ".ok, .day:has(.a)",
               "section:has(.a) .b", "div:has(> .a)", "body:not(.x, :has(.a))", ".ok, :has(.a)"]
        good = [".tile:has(.line) .tl", ".strip.away:not(:has(:focus-visible))", "body .panel:has(> .foot[inert])", ".btn:has(+ .btn:not([hidden]))",
                ".daystrip:has(.a)", ".btn:not(body):has(.a)", "section.small:has(.a)",
                ".strip:not(:hover, :has(.a))", ".tile:is( :has(.a) )", "/* body:has(.a) */ .x"]
        with tempfile.TemporaryDirectory() as tmp:
            web = Path(tmp) / "web"
            web.mkdir()
            (web / "index.html").write_text('<script src="/static/a.js"></script>')
            (web / "a.js").write_text("document.body.classList.add('culling');\nconst root = document.documentElement;\nroot.classList.toggle('bar-on', true);\n")
            (web / "styles.css").write_text("".join(f"{s} {{ top: 0; }}\n" for s in good + bad))
            r = subprocess.run([NODE, str(C.APP_DIR / "lint.mjs")], cwd=tmp, capture_output=True, text=True)
        lines = [int(m) for m in re.findall(r"^web/styles\.css:(\d+):\d+ .*has-on-container", r.stderr, re.M)]
        self.assertEqual(lines, list(range(len(good) + 1, len(good) + len(bad) + 1)), r.stderr)
        self.assertEqual(r.returncode, 1)


class Wording(B.Case):
    """What the page and the code say, checked as text (no node needed)."""

    def test_the_apps_name_is_written_in_one_place(self):
        """config.APP_NAME is the only place the app's name is written: not in the other modules, the page, its
        scripts, the helper or the launchers. (Documentation may say it.) The page gets it from the server: the
        {{APP_NAME}} placeholders of index.html, and "app" in GET /api/projects (the server suite checks both)."""
        words = C.APP_NAME.split()   # one word or several
        # also split over lines, or with \n in a string. Not the pointer file's folder, which runs the words together and stays
        name = re.compile(r"(?:\\n|\W)+".join(map(re.escape, words)), re.I)
        files = [p for p in (C.APP_DIR / "osad").glob("*.py") if p.name != "config.py"]
        files += [p for p in WEB.iterdir() if p.is_file()] + list((C.APP_DIR / "swift").glob("*"))
        files += [C.APP_DIR / n for n in ("run.sh", "render", "check", "common.zsh")]
        for p in files:
            self.assertNotRegex(p.read_text(errors="replace"), name, f"{p.relative_to(C.APP_DIR)} writes the app's name: use config.APP_NAME")
        self.assertEqual(len(name.findall((C.APP_DIR / "osad" / "config.py").read_text())), 1)
        html = (WEB / "index.html").read_text()
        self.assertIn("<title>{{APP_NAME}}</title>", html)
        self.assertIn('id="appName" title="{{APP_NAME}}">{{APP_SHORT}}<', html)   # the top bar says the short form
        self.assertEqual(C.DEFAULT_DATA.name, C.APP_NAME)

    def test_the_joined_video_is_the_full_video(self):
        """What was the "year video" is the "full video" wherever a person reads it (a project can be a four-day
        trip). The code's own names stay: yearedit.js, YR, #year, /api/.../year, the yearbtn class."""
        texts = {p.name: p.read_text() for p in WEB.iterdir() if p.suffix in (".js", ".html")}
        for name, text in texts.items():
            self.assertNotRegex(text, r"(?i)year video|year's parts|New Year|ends the year|S\.year\b", name)
        app, html, yr = web_source("app.js"), texts["index.html"], texts["yearedit.js"]
        self.assertRegex(js_source("app.js", "renderMonthNav"), r"class: 'yearbtn', title: 'The full video:[^']*\(Y\)'.*'Full'\)")
        self.assertIn('<div class="keys-h">Full video</div>', html)
        self.assertIn("<dt><kbd>Y</kbd></dt><dd>Open the full video", html)
        self.assertEqual(yr.count("`${S.project.name} · full video`"), 2, "the editor's heading and the export dialog's title")
        self.assertIn("'Show in Finder'", js_source("yearedit.js", "yrShowExport"))
        # the one "Year" a person still reads is the New project dialog's field for the year of a year project
        self.assertEqual(re.findall(r"'Year'|>Year<", app + html + yr), ["'Year'"])
        self.assertIn("h('label', { for: 'pmYear' }, 'Year')", app)
        # the server's messages
        self.assertNotRegex((C.APP_DIR / "osad" / "year.py").read_text().split('"""', 2)[2], r"(?i)year video|year's parts")

    def test_a_month_is_named_so_that_two_marches_differ(self):
        """A month's name in the page's text comes from monthName() or the payload's tab ("March 2027" / "Mar 2027" when
        the range has two), not straight from the browser's own table of names."""
        app = web_source("app.js")
        uses = [ln.strip()[:40] for ln in app.splitlines() if "MONTH_NAMES[" in ln]
        self.assertEqual(len(uses), 3, uses)   # fmtDay (a date), monthName itself, and the render dialog's title, which always says the year
        self.assertTrue(uses[0].startswith("const fmtDay = ") and uses[1].startswith("const monthName = ") and "#rmTitle" in uses[2], uses)
        self.assertIn("${MONTH_NAMES[+S.month.slice(5) - 1]} ${S.month.slice(0, 4)}", app)
        got = Y.month_info(B.PROJ, B.MAR)["label"]
        self.assertEqual(got, "Mar")
        import dataclasses
        from datetime import date
        two = dataclasses.replace(B.PROJ, start=date(FX_YEAR, 3, 15), end=date(FX_YEAR + 1, 3, 14))
        self.assertEqual((Y.month_info(two, f"{FX_YEAR}-03")["label"], Y.month_info(two, f"{FX_YEAR + 1}-03")["label"], Y.month_info(two, f"{FX_YEAR}-04")["label"]),
                         (f"Mar {FX_YEAR}", f"Mar {FX_YEAR + 1}", "Apr"))
