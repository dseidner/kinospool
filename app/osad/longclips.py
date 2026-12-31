"""Long clips: one source clip, trimmed, with picture fades from/to black, a title and sound fades.

They live in the project's edits/long-clips.json (human-readable, like the month edit lists) and render to exactly the
months' project format (4K, 30 fps, H.265, 48 kHz stereo), so a rendered long clip can be joined to month
renders without re-encoding. Times are frames at 30 fps counted from the start of the *source* clip, so
re-trimming never shifts a fade or the title against the picture.

    {"id": "lc_x1y2", "name": "NYE toast", "source": "IMG_1234.MOV", "inFrame": 90, "frames": 1350,
     "crop": {"x": .5, "y": .5, "zoom": 1}, "gain": 0,
     "fit": "fit",                              # only when the whole frame is shown (fit mode); absent = cropped
     "label": "",                               # any short text, drawn like the months' label in the project's style
     "fadeIn": 0,                               # picture fades in from black over this many frames
     "fadeOut": {"start": 420, "frames": 900},  # picture fades to black from this source frame; null = none
     "audioFadeIn": 0, "audioFadeOut": 90,      # sound fades at the two ends, in frames
     "title": {"text": "2026", "start": 360, "end": null, "fade": 45,
               "size": 240, "y": 0.335, "shadow": true}}   # null = no title; end null = stays to the end
"""
from __future__ import annotations
import hashlib, json, os, subprocess, threading, time, uuid
from datetime import datetime
from pathlib import Path

from PIL import Image, ImageChops, ImageDraw, ImageFilter

from . import catalog as K
from . import config as C
from . import edits as E
from .library import get_clip
from .media import (OVERLAY_TO_YUV, _save_png, _scaled, decoded_size, font_id, frame_graph, is_fit, is_smooth, label_overlay,
                    load_font, osadav_cmd, raw_input_args, run_pipe, smooth_version, upright_chain)
from .render import cutting, framing_key, label_key, probe_frames, render_version, vcodec

MAX_FRAMES = C.FPS * 60 * 20        # 20 minutes
LABEL_MAX = 40                      # characters of a long clip's label
TITLE_DEFAULTS = {"size": 240, "y": 0.335, "fade": 45, "shadow": True}
_lock = E._lock


# ---------------------------------------------------------------- the document
def _i(v, default, lo=None, hi=None) -> int:
    return int(round(E._num(v, default, lo, hi)))


def _ok_id(s: str) -> bool:
    return bool(s) and len(s) <= 40 and s.replace("_", "").isalnum() and s.isascii()


def normalise_clip(c: dict) -> dict | None:
    src = str(c.get("source", ""))
    if not src or "/" in src:
        return None
    in_f = _i(c.get("inFrame"), 0, 0)
    frames = _i(c.get("frames"), 10 * C.FPS, 1, MAX_FRAMES)
    end = in_f + frames
    crop = c.get("crop") if isinstance(c.get("crop"), dict) else {}
    label = " ".join(str(c.get("label") or "").split())[:LABEL_MAX]   # one line; what it reads is the user's
    if not label.isprintable():
        label = ""
    cid = str(c.get("id") or "")
    out = {
        "id": cid if _ok_id(cid) else "lc_" + uuid.uuid4().hex[:8],   # it names the rendered file
        "name": str(c.get("name") or "")[:80],
        "source": src,
        "inFrame": in_f,
        "frames": frames,
        "crop": {"x": round(E._num(crop.get("x", 0.5), 0.5, 0, 1), 4),
                 "y": round(E._num(crop.get("y", 0.5), 0.5, 0, 1), 4),
                 "zoom": round(E._num(crop.get("zoom", 1.0), 1.0, 1, 3), 4)},
        "gain": round(E._num(c.get("gain", 0), 0, -E.GAIN_MAX, E.GAIN_MAX), 1),
        "label": label,
        "fadeIn": _i(c.get("fadeIn"), 0, 0, frames),
        "fadeOut": None,
        "audioFadeIn": _i(c.get("audioFadeIn"), 0, 0, frames),
        "audioFadeOut": _i(c.get("audioFadeOut"), 0, 0, frames),
        "title": None,
    }
    if is_fit(c):   # the whole frame, over the project's fit background; only stored when set, like a pick's
        out["fit"] = "fit"
    if c.get("smooth") == "off":   # a Live Photo left as filmed though the project smooths them, as a pick's
        out["smooth"] = "off"
    out["audioFadeOut"] = min(out["audioFadeOut"], frames - out["audioFadeIn"])   # the two sound fades never overlap
    fo = c.get("fadeOut")
    if isinstance(fo, dict):
        out["fadeOut"] = {"start": _i(fo.get("start"), in_f, in_f, end - 1), "frames": _i(fo.get("frames"), 2 * C.FPS, 1, MAX_FRAMES)}
    t = c.get("title")
    if isinstance(t, dict):
        start = _i(t.get("start"), in_f, in_f, end - 1)
        t_end = t.get("end")
        out["title"] = {
            "text": "\n".join(s.strip() for s in str(t.get("text", "")).replace("\r", "").split("\n")[:6])[:240],
            "start": start,
            "end": None if t_end is None else _i(t_end, end, start + 1, end),
            "fade": _i(t.get("fade"), TITLE_DEFAULTS["fade"], 0, 10 * C.FPS),
            "size": _i(t.get("size"), TITLE_DEFAULTS["size"], 60, 700),
            "y": round(E._num(t.get("y", TITLE_DEFAULTS["y"]), TITLE_DEFAULTS["y"], 0.03, 0.97), 4),
            "shadow": bool(t.get("shadow", True)),
        }
    return out


def normalise(doc: dict) -> dict:
    clips, seen = [], set()
    raw = doc.get("clips") if isinstance(doc, dict) else None
    for c in raw if isinstance(raw, list) else []:
        n = normalise_clip(c) if isinstance(c, dict) else None
        if n and n["id"] not in seen:
            seen.add(n["id"])
            clips.append(n)
    return {"format": "osad-long-clips/1", "fps": C.FPS, "clips": clips}


def load(proj) -> dict:
    f = proj.long_clips_file
    with _lock:
        if not f.exists():
            return normalise({})
        return normalise(json.loads(f.read_text()))


def save(proj, doc: dict) -> dict:
    with _lock:
        doc = normalise(doc)
        doc["updated"] = datetime.now().isoformat(timespec="seconds")
        p = C.assert_not_source(proj.long_clips_file)
        p.parent.mkdir(parents=True, exist_ok=True)
        E.snapshot(proj, p)
        tmp = E._tmp(p)
        with open(tmp, "w") as f:
            json.dump(doc, f, indent=2)
            f.write("\n")
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, p)
        return doc


def find(proj, lc_id: str) -> dict | None:
    return next((c for c in load(proj)["clips"] if c["id"] == lc_id), None)


def candidates(min_seconds: float = 0) -> list[dict]:
    """Every catalogued clip at least this long, newest first (for the "add a clip" list). The same for every
    project: it is only a list to choose from, so it shows the wall-clock date. The videos brought in from outside
    the library folders are among them ("outside": true): a long clip is the one thing they can be used for."""
    out = []
    for e in K.entries(include_outside=True):
        d = float(e.get("duration") or 0)
        if d >= min_seconds:
            ov = e.get("overrides") or {}
            out.append({"name": e["id"], "date": K.eff_date(e), "time": ov.get("time") or e["time"], "duration": round(d, 2),
                        **({"outside": True} if e.get("outside") else {})})
    out.sort(key=lambda x: (x["date"], x["time"]), reverse=True)
    return out


# ---------------------------------------------------------------- title image
def _title_key(t: dict, fmt) -> str:
    blob = json.dumps({"v": 2, "out": list(fmt.size), "font": font_id(fmt.label["font"]), "text": t["text"], "size": t["size"],
                       "y": t["y"], "shadow": t["shadow"]}, sort_keys=True)
    return hashlib.sha1(blob.encode()).hexdigest()[:16]


def title_png(t: dict, fmt, width: int | None = None) -> Path:
    """The title as a transparent PNG of the project's output size: white, in the font of the project's label (Helvetica
    Bold unless it was changed), centred lines, optional soft shadow. The render overlays this file and the editor shows
    a scaled copy of it (width=...), so they always agree."""
    size = fmt.size
    key = _title_key(t, fmt)
    full = C.TITLE_DIR / f"{key}.png"
    if not full.exists():
        W, H = size
        font_size = int(t["size"])
        font = load_font(fmt.label["font"], font_size)
        lines = t["text"].split("\n")
        line_h = font_size * 1.12
        top = t["y"] * H - line_h * len(lines) / 2
        mask = Image.new("L", (W, H), 0)
        d = ImageDraw.Draw(mask)
        for i, line in enumerate(lines):
            d.text((W / 2, top + line_h * (i + 0.5)), line, font=font, fill=255, anchor="mm")
        im = Image.new("RGBA", (W, H), (0, 0, 0, 0))
        if t["shadow"]:
            sh = ImageChops.offset(mask.filter(ImageFilter.GaussianBlur(font_size * 0.07)), 0, int(round(font_size * 0.025)))
            black = Image.new("RGBA", (W, H), (0, 0, 0, 255))
            black.putalpha(sh.point(lambda v: int(v * 0.75)))
            im = Image.alpha_composite(im, black)
        white = Image.new("RGBA", (W, H), (255, 255, 255, 255))
        white.putalpha(mask)
        im = Image.alpha_composite(im, white)
        _save_png(im, full)
    return _scaled(full, size, width)


def has_title(lc: dict) -> bool:
    return bool(lc.get("title") and lc["title"]["text"].strip())


# ---------------------------------------------------------------- render
def render_key(lc: dict, clip, fmt) -> str:
    """fmt is the project's Format (proj.fmt). The label's style and the title's font are part of the key only when
    the clip has a label or a title."""
    d = {k: v for k, v in lc.items() if k not in ("id", "name", "fit", "smooth")}
    d.update(framing_key(lc, fmt))
    d["label"] = label_key(lc["label"], fmt)
    if not has_title(lc):
        d["title"] = None
    else:
        d["titleFont"] = font_id(fmt.label["font"])
    d["out"] = list(fmt.size)
    if clip.cache_version:
        d["cacheVersion"] = clip.cache_version
    if clip.audio_index is None:
        d.pop("gain", None)
    if is_smooth(lc, clip, fmt):
        d["smooth"] = smooth_version(clip)
    blob = json.dumps({"v": "lc2-" + render_version(fmt.quality), "mtime": clip.mtime, **d}, sort_keys=True)
    return hashlib.sha1(blob.encode()).hexdigest()[:20]


def out_path(proj, lc_id: str) -> Path:
    if not _ok_id(lc_id):
        raise ValueError("bad id")
    return proj.clips_dir / f"{lc_id}.mp4"


def render_state(proj, lc: dict) -> dict:
    """Is there a rendered file, and was it made from the clip exactly as it is now?"""
    out = out_path(proj, lc["id"])
    if not out.exists():
        return {"exists": False, "mtime": None, "current": False}
    current = False
    try:
        side = json.loads(out.with_suffix(".json").read_text())
        current = side.get("key") == render_key(lc, get_clip(lc["source"]), proj.fmt)
    except Exception:
        pass
    return {"exists": True, "mtime": out.stat().st_mtime, "current": current}


def render_segment(lc: dict, fmt, progress=None) -> Path:
    """Cut the long clip to a cached segment (H.265 + PCM, like the month segments)."""
    clip = get_clip(lc["source"])
    size, q = fmt.size, fmt.quality
    out = C.SEGMENT_DIR / f"lc_{render_key(lc, clip, fmt)}.mov"
    n = lc["frames"]
    if out.exists():
        if progress:
            progress(n)
        return out
    F = C.FPS
    start = lc["inFrame"] / F
    dec_w, dec_h = decoded_size(clip, None)
    chain, uw, uh = upright_chain(clip, dec_w, dec_h)
    ff = [C.FFMPEG, "-v", "error", "-y", "-progress", "pipe:1", "-nostats", *raw_input_args(dec_w, dec_h)]
    parts, cur, idx = [frame_graph(chain, uw, uh, lc, fmt, "[v0]")], "v0", 1
    if lc["label"]:   # the label is part of the picture: it fades with it
        lbl_png, lx, ly = label_overlay(lc["label"], fmt.label, size)
        ff += ["-i", str(lbl_png)]
        parts.append(f"[{idx}:v]{OVERLAY_TO_YUV}[lbl]")
        parts.append(f"[{cur}][lbl]overlay={lx}:{ly}:format=yuv420,format=yuv420p[v1]")
        cur, idx = "v1", idx + 1
    fades = []
    if lc["fadeIn"]:
        fades.append(f"fade=t=in:st=0:d={lc['fadeIn'] / F:.6f}")
    if lc["fadeOut"]:
        # d = frames - 1: the fade's last frame is fully black (frame k is at k/30, so d = frames would leave it 1/frames bright)
        fades.append(f"fade=t=out:st={(lc['fadeOut']['start'] - lc['inFrame']) / F:.6f}:d={max(1, lc['fadeOut']['frames'] - 1) / F:.6f}")
    if fades:
        parts.append(f"[{cur}]{','.join(fades)}[v2]")
        cur = "v2"
    if has_title(lc):   # drawn over the faded picture, so it stays white on black
        t = lc["title"]
        ts = (t["start"] - lc["inFrame"]) / F
        te = ((t["end"] if t["end"] is not None else lc["inFrame"] + n) - lc["inFrame"]) / F
        fd = min(t["fade"] / F, (te - ts) / 2) if t["end"] is not None else t["fade"] / F
        # exactly as many title frames as the clip has: an endless image stream can keep ffmpeg running (and
        # buffering 33 MB frames) after the picture has ended
        ff += ["-loop", "1", "-framerate", str(F), "-t", f"{n / F:.6f}", "-i", str(title_png(t, fmt))]
        tf = [OVERLAY_TO_YUV]
        if fd > 0:
            tf.append(f"fade=t=in:st={ts:.6f}:d={fd:.6f}:alpha=1")
            if t["end"] is not None:
                tf.append(f"fade=t=out:st={te - fd:.6f}:d={fd:.6f}:alpha=1")
        parts.append(f"[{idx}:v]{','.join(tf)}[tt]")
        parts.append(f"[{cur}][tt]overlay=0:0:format=yuv420:eof_action=pass:enable='between(t,{ts:.6f},{te - 0.5 / F:.6f})',format=yuv420p[v3]")
        cur, idx = "v3", idx + 1
    parts.append(f"[{cur}]null[v]")
    nsamp = n * C.SAMPLES_PER_FRAME
    if clip.audio_index is not None:
        with cutting(clip):
            ff += ["-ss", f"{start:.6f}", "-t", f"{n / F + 0.5:.6f}", "-i", clip.file]
        a_in = f"[{idx}:{clip.audio_index}]"
    else:
        ff += ["-f", "lavfi", "-i", "anullsrc=r=48000:cl=stereo"]
        a_in = f"[{idx}:a]"
    gain = lc["gain"] if clip.audio_index is not None else 0
    level = ""
    if gain:
        level = f"volume={gain:+.1f}dB,"
        if gain > 0:
            level += "alimiter=limit=0.89:level=false:latency=true,"
    a = (f"{a_in}aresample=48000,{level}aformat=sample_fmts=s16:sample_rates=48000:channel_layouts=stereo,"
         f"apad,atrim=end_sample={nsamp},asetpts=N/SR/TB")
    if lc["audioFadeIn"]:
        a += f",afade=t=in:st=0:d={lc['audioFadeIn'] / F:.6f}"
    if lc["audioFadeOut"]:
        a += f",afade=t=out:st={(n - lc['audioFadeOut']) / F:.6f}:d={lc['audioFadeOut'] / F:.6f}"
    parts.append(a + "[a]")
    tmp = C.TMP_DIR / f"{out.stem}.{threading.get_ident()}.tmp.mov"   # two long clips can be identical
    ff += ["-filter_complex", ";".join(parts), "-map", "[v]", "-map", "[a]", "-frames:v", str(n), "-r", str(F),
           *vcodec(q), "-c:a", "pcm_s16le", "-video_track_timescale", "30000", str(C.assert_not_source(tmp))]
    with cutting(clip):
        run_pipe(osadav_cmd(clip, start=f"{start:.6f}", frames=n, smooth=1 if is_smooth(lc, clip, fmt) else None), ff, timeout=6 * 3600, progress=progress)
        cnt = probe_frames(tmp)
        if cnt != n:
            raise RuntimeError(f"long clip {lc['id']} has {cnt} frames, expected {n}")
    tmp.replace(out)
    return out


class LongJob:
    def __init__(self, proj, lc_id: str):
        self.proj = proj   # held for the life of the job (its own thread)
        self.id = lc_id
        self.state, self.message = "queued", ""
        self.frames_done = self.frames_total = 0
        self.started, self.finished = time.time(), None
        self.again = False   # Render was pressed again while this ran: go round once more if the clip changed
        self.lock = threading.Lock()

    def status(self) -> dict:
        with self.lock:
            return {"id": self.id, "state": self.state, "message": self.message, "framesDone": self.frames_done,
                    "framesTotal": self.frames_total,
                    "progress": (self.frames_done / self.frames_total) if self.frames_total else 0,
                    "elapsed": round((self.finished or time.time()) - self.started, 1)}

    def rerun(self, proj=None) -> bool:
        """Ask a running job for another pass. False when it is no longer running (start a new one)."""
        with self.lock:
            if self.state not in ("queued", "rendering"):
                return False
            if proj is not None:
                self.proj = proj
            self.again = True
            return True

    def run(self):
        try:
            while True:
                with self.lock:
                    self.again = False
                    proj = self.proj
                key = self._run(proj)
                with self.lock:
                    lc = find(self.proj, self.id)
                    stale = bool(self.again and lc and render_key(lc, get_clip(lc["source"]), self.proj.fmt) != key)
                    if not stale:   # decided under the lock, so a rerun() after this starts a new job instead
                        self.frames_done = self.frames_total
                        self.state, self.message, self.finished = "done", self.message, time.time()
                        return
                    self.frames_done = 0
        except Exception as e:
            with self.lock:
                self.state, self.message, self.finished = "error", str(e)[-2000:], time.time()

    def _run(self, proj=None) -> str:
        proj = proj or self.proj
        lc = find(proj, self.id)
        if not lc:
            raise RuntimeError("this long clip no longer exists")
        try:
            clip = get_clip(lc["source"])
        except KeyError:
            raise RuntimeError(f"the source clip {lc['source']} is not available")
        with self.lock:
            self.state, self.message, self.frames_total = "rendering", "Rendering the clip", lc["frames"] + 1

        def prog(f):
            with self.lock:
                self.frames_done = min(f, lc["frames"])
        fmt = proj.fmt
        seg = render_segment(lc, fmt, prog)
        with self.lock:
            self.message = "Encoding the sound"
        out = C.assert_not_source(out_path(proj, lc["id"]))
        out.parent.mkdir(parents=True, exist_ok=True)
        tmp = out.with_name(f".{out.stem}.{threading.get_ident()}.tmp.mp4")
        r = subprocess.run([C.FFMPEG, "-v", "error", "-y", "-i", str(seg), "-map", "0:v:0", "-map", "0:a:0", "-c:v", "copy",
                            "-c:a", "aac", "-b:a", "256k", "-ar", "48000", "-ac", "2", "-tag:v", "hvc1", "-movflags", "+faststart",
                            "-video_track_timescale", "30000", "-metadata", f"title={lc['name'] or lc['id']}", str(tmp)],
                           capture_output=True, text=True)
        if r.returncode != 0:
            raise RuntimeError("encoding failed: " + r.stderr[-1500:])
        key = render_key(lc, clip, fmt)
        side = out.with_suffix(".json")
        side.unlink(missing_ok=True)   # never an old key next to a new file
        tmp.replace(out)
        stmp = side.with_name(f".{side.name}.{threading.get_ident()}.tmp")
        stmp.write_text(json.dumps({"key": key, "name": lc["name"], "source": lc["source"]}))
        stmp.replace(side)
        with self.lock:
            self.message = f"Rendered {lc['frames'] / C.FPS:.1f} s"
        return key
