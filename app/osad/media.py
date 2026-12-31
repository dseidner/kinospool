"""Frame geometry (the crop window, the fit rectangle and the filters that frame a cut), filmstrips, proxies, and the
label: the one place that draws it."""
from __future__ import annotations
import hashlib, heapq, itertools, json, math, os, re, subprocess, threading
from pathlib import Path

from PIL import Image, ImageChops, ImageDraw, ImageFilter, ImageFont

from . import config as C
from .library import Clip, get_clip


# ---------------------------------------------------------------- geometry
def _even(x: float) -> int:
    return max(2, int(round(x / 2.0)) * 2)


def decoded_size(clip: Clip, scale_width: int | None) -> tuple[int, int]:
    """Size of the NV12 frames osadav emits (stored orientation)."""
    if not scale_width or scale_width >= clip.stored_w:
        return clip.stored_w, clip.stored_h
    w = scale_width // 2 * 2
    h = int(round(clip.stored_h * w / clip.stored_w / 2.0)) * 2
    return w, h


def upright_chain(clip: Clip, dec_w: int, dec_h: int) -> tuple[list[str], float, float]:
    """ffmpeg filters turning a decoded stored frame into the upright, clean-aperture frame.
    Returns (filters, upright_w, upright_h)."""
    f = []
    sx, sy = dec_w / clip.stored_w, dec_h / clip.stored_h
    w, h = float(dec_w), float(dec_h)
    if clip.clap:
        cw, ch = clip.clap["w"] * sx, clip.clap["h"] * sy
        x = (dec_w - cw) / 2 + clip.clap.get("hoff", 0) * sx
        y = (dec_h - ch) / 2 + clip.clap.get("voff", 0) * sy
        cwi, chi = _even(cw), _even(ch)
        f.append(f"crop={cwi}:{chi}:{int(round(x))}:{int(round(y))}")
        w, h = cwi, chi
    r = clip.rotation % 360
    if r == 270:      # ffprobe rotation -90: display = stored rotated clockwise
        f.append("transpose=clock"); w, h = h, w
    elif r == 90:
        f.append("transpose=cclock"); w, h = h, w
    elif r == 180:
        f.append("hflip,vflip")
    return f, w, h


def crop_box(uw: float, uh: float, crop: dict | None, aspect: float) -> tuple[int, int, int, int]:
    """Aspect crop window on the upright frame. crop = {x,y in 0..1 (position of the
    window within the free space; 0.5 = centred), zoom >= 1}."""
    crop = crop or {}
    zoom = max(1.0, min(3.0, float(crop.get("zoom", 1.0))))
    cx = max(0.0, min(1.0, float(crop.get("x", 0.5))))
    cy = max(0.0, min(1.0, float(crop.get("y", 0.5))))
    if uw / uh > aspect:
        bh, bw = uh, uh * aspect
    else:
        bw, bh = uw, uw / aspect
    cw, ch = bw / zoom, bh / zoom
    cwi, chi = min(int(uw) // 2 * 2, _even(cw)), min(int(uh) // 2 * 2, _even(ch))
    # Round offsets to the nearest even pixel too (ties to even, like sizes).
    # Clamp to an even bound, including odd-sized source frames.
    x = min(int(uw - cwi) // 2 * 2, int(round((uw - cwi) * cx / 2)) * 2)
    y = min(int(uh - chi) // 2 * 2, int(round((uh - chi) * cy / 2)) * 2)
    return cwi, chi, max(0, x), max(0, y)


# ---------------------------------------------------------------- fit mode
# A pick or long clip with "fit": "fit" shows its whole upright frame, scaled to fit inside the output and centred; its
# crop is ignored (and kept). What stands behind it is the project's video.fitBackground: black, or the same frame
# scaled to cover the output, shrunk, blurred, scaled back up and darkened. The browser has the same fit_rect
# (web/app.js fitRect) and only imitates the background, with these two numbers from the project payload.
FIT_BLUR = 80 / 2160    # the blur's sigma, as a fraction of the output's short side (80 px: the short side is 2160)
FIT_DIM = 0.6           # the blurred background's brightness
FIT_SHRINK = 10         # the background is blurred at a tenth of the output's size
_SCALE = "flags=lanczos+accurate_rnd+full_chroma_int"


def is_fit(item: dict) -> bool:
    """Is this pick or long clip shown whole (fit mode) rather than cropped?"""
    return item.get("fit") == "fit"


def is_smooth(item: dict, clip: Clip, fmt) -> bool:
    """Is this pick or long clip cut with the frames its Live Photo skipped made up (osadav --smooth), rather than the
    frame before repeated? The project's choice, which one item can opt out of. Only ever Live Photos: another
    camera's 24 fps is how it was meant to look."""
    return bool(fmt.smooth_live and clip.live and item.get("smooth") != "off")


def smooth_version(clip: Clip) -> int:
    """What a smoothed cut of this clip is cached under. 2 for frames stored taller than wide (an iPhone's front
    camera): the made-up ones used to come out dark, so the cuts made then must not be used again."""
    return 2 if clip.stored_h > clip.stored_w else 1


def _even_half_up(x: float) -> int:
    """The nearest even number, a tie going up: the one rounding rule fit_rect uses, the same in Python and JavaScript
    (round() and Math.round() disagree on ties)."""
    return int(math.floor(x / 2 + 0.5)) * 2


def fit_rect(uw: float, uh: float, W: int, H: int) -> tuple[int, int, int, int]:
    """Where the whole upright frame (uw x uh) sits in a W x H output: (width, height, x, y), all even. Scaled to fit
    inside, centred (on the even pixel at or before the centre)."""
    s = min(W / uw, H / uh)
    fw = min(W, max(2, _even_half_up(uw * s)))
    fh = min(H, max(2, _even_half_up(uh * s)))
    return fw, fh, (W - fw) // 4 * 2, (H - fh) // 4 * 2


def frame_graph(chain: list[str], uw: float, uh: float, item: dict, fmt, out: str) -> str:
    """The filter graph from the decoded frame ([0:v]) to the output frame as a pick or long clip frames it, ending in
    the label `out` (yuv420p at the output size). chain is upright_chain()'s filters. Cropped: the crop window scaled
    to the output. Fit: the whole frame at fit_rect over the project's fit background (fmt.fit_bg).

    The whole graph stays in YUV (limited range): padding, the blur, the darkening and the overlay all work on the
    coded values, so the picture never goes through RGB."""
    W, H = fmt.size
    if not is_fit(item):
        cw, ch, cx, cy = crop_box(uw, uh, item.get("crop"), W / H)
        return f"[0:v]{','.join(chain + [f'crop={cw}:{ch}:{cx}:{cy}', f'scale={W}:{H}:{_SCALE}', 'setsar=1', 'format=yuv420p'])}{out}"
    fw, fh, fx, fy = fit_rect(uw, uh, W, H)
    fg = [f"scale={fw}:{fh}:{_SCALE}", "setsar=1", "format=yuv420p"]
    if (fw, fh) == (W, H):   # the frame has the output's shape: there is no background to see
        return f"[0:v]{','.join(chain + fg)}{out}"
    if fmt.fit_bg == "black":
        return f"[0:v]{','.join(chain + fg + [f'pad={W}:{H}:{fx}:{fy}:color=black', 'format=yuv420p'])}{out}"
    sw, sh = W // FIT_SHRINK // 2 * 2, H // FIT_SHRINK // 2 * 2
    s = max(sw / uw, sh / uh)                                   # cover the small frame, then cut its centre out
    bw, bh = max(sw, math.ceil(uw * s / 2) * 2), max(sh, math.ceil(uh * s / 2) * 2)
    sigma = FIT_BLUR * min(W, H) / FIT_SHRINK
    dim = lambda mid: f"{mid}+(val-{mid})*{FIT_DIM}"            # noqa: E731  darker towards black: luma to 16, chroma to neutral
    bg = [f"scale={bw}:{bh}:flags=area", f"crop={sw}:{sh}", f"gblur=sigma={sigma:.3f}:steps=2", f"scale={W}:{H}:flags=bicubic",
          f"lutyuv=y={dim(16)}:u={dim(128)}:v={dim(128)}", "setsar=1", "format=yuv420p"]
    return (f"[0:v]{','.join(chain + ['format=yuv420p', 'split'])}[fitf][fitb];[fitf]{','.join(fg)}[fitfg];[fitb]{','.join(bg)}[fitbg];"
            f"[fitbg][fitfg]overlay={fx}:{fy}:format=yuv420,format=yuv420p{out}")


def osadav_cmd(clip: Clip, **kw) -> list[str]:
    cmd = [str(C.OSADAV), "decode", clip.file]
    for k, v in kw.items():
        if v is not None:
            cmd += ["--" + k.replace("_", "-"), str(v)]
    return cmd


def raw_input_args(w: int, h: int) -> list[str]:
    return ["-f", "rawvideo", "-pix_fmt", "nv12", "-s", f"{w}x{h}", "-framerate", str(C.FPS),
            "-color_range", "tv", "-colorspace", "bt709", "-color_primaries", "bt709", "-color_trc", "bt709", "-i", "pipe:0"]


def run_pipe(dec_cmd: list[str], ff_cmd: list[str], timeout: float = 1800, progress=None) -> None:
    """Run `osadav ... | ffmpeg ...`, raising with stderr on failure."""
    with subprocess.Popen(dec_cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE) as dec:
        try:
            ff = subprocess.Popen(ff_cmd, stdin=dec.stdout, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
        except BaseException:
            # No reader will drain the decoder's output. Reap it before propagating the launch error.
            dec.kill()
            raise
        dec.stdout.close()
        with ff:
            def stop():   # the timeout holds even while the progress lines are being read below
                for pr in (ff, dec):
                    if pr.poll() is None:
                        pr.kill()

            guard = threading.Timer(timeout, stop)
            guard.daemon = True
            guard.start()
            try:
                return _wait_pipe(dec, ff, timeout, progress)
            finally:
                guard.cancel()
                stop()


def _wait_pipe(dec, ff, timeout, progress) -> None:
    if progress:
        for line in ff.stdout:
            line = line.strip()
            if line.startswith("frame="):
                try:
                    progress(int(line.split("=")[1]))
                except ValueError:
                    pass
    _, ff_err = ff.communicate(timeout=timeout)
    dec_err = dec.stderr.read().decode(errors="replace")
    dec.wait(timeout=30)
    if ff.returncode != 0 or dec.returncode not in (0, None):
        raise RuntimeError(f"decode/encode failed (osadav={dec.returncode}, ffmpeg={ff.returncode})\n"
                           f"osadav: {dec_err[-800:]}\nffmpeg: {(ff_err or '')[-1500:]}")


# ---------------------------------------------------------------- filmstrips
def strip_times(duration: float) -> list[float]:
    last = max(0.0, duration - 1.0 / C.FPS)
    if duration <= 4.0:
        n = max(2, min(16, int(math.floor(last / 0.25)) + 1))
        return [round(min(last, i * 0.25), 4) for i in range(n)]
    n = 12
    return [round(i * last / n, 4) for i in range(n)]


def dense_times(duration: float) -> list[float]:
    """Detailed contact sheet for the zoomed clip view: every other frame
    (1/15 s) for short clips, capped at 120 tiles spread evenly for long ones."""
    last = max(0.0, duration - 1.0 / C.FPS)
    step = 2.0 / C.FPS
    n = int(math.floor(last / step + 1e-6)) + 1
    if n <= C.DENSE_MAX_TILES:
        return [round(i * step, 4) for i in range(max(2, n))]
    n = C.DENSE_MAX_TILES
    return [round(i * last / (n - 1), 4) for i in range(n)]


def strip_meta(clip: Clip, dense: bool = False) -> dict:
    th = C.DENSE_TILE_H if dense else C.STRIP_TILE_H
    tw = _even(th * clip.upright_w / clip.upright_h)
    times = dense_times(clip.duration) if dense else strip_times(clip.duration)
    return {"times": times, "tileW": tw, "tileH": th}


_strip_lock = threading.Semaphore(3)
_publish_lock = threading.Lock()


def _publish(tmp: Path, out: Path):
    """Put a finished strip or still in place. Two requests can make the same one at once: the first stays,
    because it may be on its way to the browser already, and a file of another size would break that answer off."""
    with _publish_lock:
        if out.exists():
            tmp.unlink(missing_ok=True)
        else:
            tmp.replace(out)


def ensure_strip(clip: Clip, dense: bool = False) -> Path:
    out = C.STRIP_DIR / f"{clip.cache_stem}{'.dense' if dense else ''}.jpg"
    if out.exists():
        return out
    meta = strip_meta(clip, dense)
    times = meta["times"]
    s = meta["tileH"] / clip.upright_h * 1.02
    stored_target = clip.stored_w * s
    dec_w, dec_h = decoded_size(clip, int(math.ceil(stored_target / 2) * 2))
    chain, _, _ = upright_chain(clip, dec_w, dec_h)
    chain += [f"scale={meta['tileW']}:{meta['tileH']}:flags=lanczos", f"tile={len(times)}x1"]
    tmp = C.TMP_DIR / f"{out.name}.{threading.get_ident()}.tmp.jpg"
    if _strip_from_proxy(clip, meta, tmp):
        _publish(tmp, out)
        return out
    dec = osadav_cmd(clip, times=",".join(f"{t:.4f}" for t in times), scale_width=dec_w)   # may convert: not while others wait
    with _strip_lock:
        if out.exists():
            return out
        run_pipe(dec,
                 [C.FFMPEG, "-v", "error", "-y", *raw_input_args(dec_w, dec_h), "-vf", ",".join(chain),
                  "-frames:v", "1", "-q:v", "4", "-update", "1", str(tmp)], timeout=120)
        _publish(tmp, out)
    return out


def _strip_from_proxy(clip: Clip, meta: dict, tmp: Path) -> bool:
    """Cut the strip out of the clip's proxy when there is one. The proxy is already upright,
    SDR and constant 30 fps (frame k = source at k/30), so this is one cheap sequential decode
    instead of one seek into the 4K original per tile: a 120-tile contact sheet of a 25 s 4K
    clip takes ~0.4 s this way against ~10 s. Returns False when the caller should use osadav."""
    px = proxy_path(clip)
    times = meta["times"]
    if not px.exists() or len(times) < 2:
        return False
    if len(times) < 40 and clip.duration > 90:    # a few tiles from a long clip: seeking the original wins
        return False
    step = (times[1] - times[0]) * C.FPS          # tiles are evenly spaced; step is >= 1 frame
    if step < 1:
        return False
    sel = f"eq(n\\,round(round(n/{step:.6f})*{step:.6f}))"   # frame round(i*step) for each tile i
    r = subprocess.run([C.FFMPEG, "-v", "error", "-y", "-i", str(px), "-an", "-vf",
                        f"select='{sel}',scale={meta['tileW']}:{meta['tileH']}:flags=lanczos,tile={len(times)}x1",
                        "-frames:v", "1", "-q:v", "4", "-update", "1", str(tmp)], capture_output=True, timeout=120)
    return r.returncode == 0 and tmp.exists() and tmp.stat().st_size > 0


def ensure_frame(clip: Clip, frame: int) -> Path:
    """One upright, full-frame still at a given output frame (30 fps timeline),
    used as the culling-grid thumbnail. The crop is applied in the browser."""
    frame = max(0, int(frame))
    out = C.FRAME_DIR / f"{clip.cache_stem}.f{frame}.jpg"
    if out.exists():
        return out
    th = C.FRAME_H
    tw = _even(th * clip.upright_w / clip.upright_h)
    t = min(frame / C.FPS + 0.25 / C.FPS, max(0.0, clip.duration - 1.0 / C.FPS))
    dec_w, dec_h = decoded_size(clip, int(math.ceil(clip.stored_w * th / clip.upright_h * 1.02 / 2) * 2))
    chain, _, _ = upright_chain(clip, dec_w, dec_h)
    chain += [f"scale={tw}:{th}:flags=lanczos"]
    tmp = C.TMP_DIR / f"{out.name}.{threading.get_ident()}.tmp.jpg"
    dec = osadav_cmd(clip, times=f"{t:.4f}", scale_width=dec_w)
    with _strip_lock:
        if out.exists():
            return out
        run_pipe(dec,
                 [C.FFMPEG, "-v", "error", "-y", *raw_input_args(dec_w, dec_h), "-vf", ",".join(chain),
                  "-frames:v", "1", "-q:v", "3", "-update", "1", str(tmp)], timeout=60)
        _publish(tmp, out)
    return out


# ---------------------------------------------------------------- loudness
SILENT_DB = -60.0
_loud_cache: dict = {}
_VD_RE = {k: re.compile(rf"{k}_volume:\s*(-?[\d.]+|-inf) dB") for k in ("mean", "max")}


def measure_loudness(clip: Clip, in_frame: int, frames: int) -> dict:
    """Mean RMS and peak (dBFS) of exactly one pick's source audio. Cached in memory."""
    key = (clip.name, clip.mtime, clip.cache_version, int(in_frame), int(frames))
    hit = _loud_cache.get(key)
    if hit:
        return hit
    if clip.audio_index is None:
        res = {"db": None, "peak": None, "silent": True}
    else:
        r = subprocess.run([C.FFMPEG, "-hide_banner", "-nostats", "-v", "info", "-ss", f"{in_frame / C.FPS:.6f}",
                            "-t", f"{frames / C.FPS:.6f}", "-i", clip.file,
                            "-map", f"0:{clip.audio_index}",
                            # same conversion as the render (mono sources come out 3 dB lower as stereo),
                            # so the number is the level the pick has in the finished video
                            "-af", "aresample=48000,aformat=sample_fmts=s16:sample_rates=48000:channel_layouts=stereo,volumedetect",
                            "-f", "null", "-"],
                           capture_output=True, text=True, timeout=60)
        vals = {}
        for k, rx in _VD_RE.items():
            m = rx.search(r.stderr)
            vals[k] = None if not m or m.group(1) == "-inf" else round(float(m.group(1)), 1)
        if r.returncode != 0 or (vals["mean"] is None and vals["max"] is None and "n_samples" not in r.stderr):
            raise RuntimeError(f"loudness failed for {clip.name}: {r.stderr[-300:]}")
        db = vals["mean"]
        res = {"db": db, "peak": vals["max"], "silent": db is None or db < SILENT_DB}
    _loud_cache[key] = res
    return res


# ---------------------------------------------------------------- proxies
def proxy_path(clip: Clip) -> Path:
    return C.PROXY_DIR / f"{clip.cache_stem}.mp4"


def make_proxy(clip: Clip, progress=None) -> Path:
    out = proxy_path(clip)
    if out.exists():
        return out
    s = C.PROXY_H / clip.upright_h
    dec_w, dec_h = decoded_size(clip, int(math.ceil(clip.stored_w * s * 1.0 / 2) * 2) + 2)
    chain, uw, uh = upright_chain(clip, dec_w, dec_h)
    pw = _even(C.PROXY_H * clip.upright_w / clip.upright_h)
    chain += [f"scale={pw}:{C.PROXY_H}:flags=bicubic", "format=yuv420p"]
    tmp = C.TMP_DIR / f"{out.name}.{threading.get_ident()}.tmp.mp4"
    src = Path(clip.file)
    ff = [C.FFMPEG, "-v", "error", "-y", "-progress", "pipe:1", "-nostats", *raw_input_args(dec_w, dec_h)]
    if clip.audio_index is not None:
        ff += ["-i", str(src)]
    ff += ["-filter_complex", f"[0:v]{','.join(chain)}[v]", "-map", "[v]"]
    if clip.audio_index is not None:
        ff += ["-map", f"1:{clip.audio_index}", "-c:a", "aac", "-b:a", "128k", "-ac", "2", "-ar", "48000"]
    ff += ["-c:v", "libx264", "-preset", "veryfast", "-crf", "23", "-g", "15", "-bf", "0", "-pix_fmt", "yuv420p",
           "-color_primaries", "bt709", "-color_trc", "bt709", "-colorspace", "bt709",
           "-t", f"{clip.duration:.4f}", "-movflags", "+faststart", str(tmp)]
    run_pipe(osadav_cmd(clip, start=0, frames=0, scale_width=dec_w), ff, progress=progress)
    tmp.replace(out)
    return out


_loop_lock = threading.Semaphore(4)


def ensure_loop(clip: Clip, in_frame: int, frames: int, zoom: float = 1.0, smooth: bool = False) -> Path:
    """What a culling-grid card plays: exactly one pick, small and silent, cut from the clip's proxy (which must
    exist). It is the full upright frame; the browser applies the crop. A pick that runs past the clip's end holds the
    last frame, as the render does. smooth (Live Photos only) is cut from the clip itself instead, the way the render
    cuts it: the proxy holds the repeated frames.

    Two things keep Chrome from losing a frame each time the loop starts over: a silent
    sound track, without which the playback clock runs on while the picture restarts, and repeating the pick until the
    file is LOOP_SECONDS long, so that it seldom does. The pick is encoded once; the repeats are copies of its packets."""
    f0, n = max(0, int(in_frame)), max(1, min(300, int(frames)))
    f0 = min(f0, max(0, int(round(clip.duration * C.FPS)) - 1))
    h = C.LOOP_H * (2 if zoom > 1.25 else 1)
    smooth = smooth and clip.live
    out = C.LOOP_DIR / f"{clip.cache_stem}.f{f0}n{n}h{h}{('s', 's2')[smooth_version(clip) - 1] if smooth else ''}.mp4"
    if out.exists():
        return out
    tmp = C.TMP_DIR / f"{out.name}.{threading.get_ident()}.tmp.mp4"
    one = tmp.with_suffix(".one.mp4")

    def ff(*args):
        r = subprocess.run([C.FFMPEG, "-v", "error", "-y", *args], capture_output=True, text=True, timeout=120)
        if r.returncode != 0:
            raise RuntimeError(f"loop failed for {clip.name}: {r.stderr[-400:]}")
    with _loop_lock:
        if out.exists():
            return out
        try:
            enc = ["-frames:v", str(n), "-c:v", "libx264", "-preset", "veryfast", "-crf", "23", "-g", str(n), "-bf", "0", "-pix_fmt", "yuv420p",
                   "-color_primaries", "bt709", "-color_trc", "bt709", "-colorspace", "bt709", str(one)]
            if smooth:
                # one decoded size whatever h is: macOS prepares its converter once per size, about 10 s the first time
                dec_w, dec_h = decoded_size(clip, int(math.ceil(clip.stored_w * 2 * C.LOOP_H / clip.upright_h / 2) * 2) + 2)
                chain, _, _ = upright_chain(clip, dec_w, dec_h)
                lw = _even(_even(C.PROXY_H * clip.upright_w / clip.upright_h) * h / C.PROXY_H)   # as wide as one cut from the proxy
                run_pipe(osadav_cmd(clip, start=f"{f0 / C.FPS:.6f}", frames=n, smooth=1, scale_width=dec_w),
                         [C.FFMPEG, "-v", "error", "-y", *raw_input_args(dec_w, dec_h), "-vf", ",".join([*chain, f"scale={lw}:{h}:flags=bicubic"]), *enc], timeout=120)
            else:
                # half a frame early: the first frame at or after that is frame f0 of the proxy, whatever the rounding
                ff("-ss", f"{max(0.0, (f0 - 0.5) / C.FPS):.6f}", "-i", str(proxy_path(clip)), "-an", "-vf",
                   f"scale=-2:{h}:flags=bicubic,tpad=stop_mode=clone:stop=-1", *enc)
            times = math.ceil(C.LOOP_SECONDS * C.FPS / n)
            ff("-stream_loop", str(times - 1), "-i", str(one), "-f", "lavfi", "-i", "anullsrc=r=48000:cl=mono", "-map", "0:v", "-map", "1:a",
               "-c:v", "copy", "-c:a", "aac", "-b:a", "16k", "-t", f"{times * n / C.FPS:.6f}", "-movflags", "+faststart", str(tmp))
            tmp.replace(out)
        finally:
            one.unlink(missing_ok=True)
            tmp.unlink(missing_ok=True)
    return out


class ProxyQueue:
    """Background proxy generator: 2 workers, on-demand requests jump the queue."""

    def __init__(self, workers: int = 2):
        self.heap: list = []
        self.cv = threading.Condition()
        self.counter = itertools.count()
        self.queued: dict[str, int] = {}
        self.active: set[str] = set()
        self.failed: dict[str, str] = {}
        self.done_events: dict[str, threading.Event] = {}
        self.batches: dict[tuple[str, str], list[str]] = {}   # (project id, month) -> its clips, one per month opened
        self.last: tuple[str, str] | None = None               # the month opened last, in whichever project
        for _ in range(workers):
            threading.Thread(target=self._worker, daemon=True).start()

    def submit(self, name: str, priority: int = 10) -> threading.Event:
        with self.cv:
            ev = self.done_events.setdefault(name, threading.Event())
            # Callers submit only if the proxy is missing. A previous successful build
            # can belong to an older version, or the proxy may have been cleared.
            if ev.is_set() and name not in self.active:
                self.failed.pop(name, None)
                ev = self.done_events[name] = threading.Event()
            if ev.is_set() or name in self.active:
                return ev
            if name in self.queued and self.queued[name] <= priority:
                return ev
            self.queued[name] = priority
            heapq.heappush(self.heap, (priority, next(self.counter), name))
            self.cv.notify()
            return ev

    def submit_month(self, pid: str, month: str, names: list[str]):
        """The clips of a month of project pid, in day order. Proxies themselves belong to no project (one per clip).
        Each (project, month) keeps its own batch, so tabs on different months or projects don't see each other's."""
        with self.cv:
            self.batches[(pid, month)] = list(names)
            self.last = (pid, month)
        for n in names:
            try:
                if proxy_path(get_clip(n)).exists():
                    with self.cv:
                        self.failed.pop(n, None)
                        self.done_events.setdefault(n, threading.Event()).set()
                    continue
            except KeyError:   # not readable: nothing to make, so it must not hold the batch open (failed: submit tries again)
                with self.cv:
                    self.failed[n] = "clip not readable"
                    self.done_events.setdefault(n, threading.Event()).set()
                continue
            self.submit(n, 10)

    def status(self, pid: str | None = None, month: str | None = None) -> dict:
        """Progress of the batch of (pid, month); without them, of the month opened last."""
        with self.cv:
            key = (pid, month) if pid and month else self.last
            names = list(self.batches.get(key, [])) if key else []
            done = sum(1 for n in names if (ev := self.done_events.get(n)) and ev.is_set())
            return {"project": key[0] if key else None, "month": key[1] if key else None, "total": len(names), "done": done,
                    "active": sorted(self.active), "failed": dict(self.failed)}

    def _worker(self):
        while True:
            with self.cv:
                while not self.heap:
                    self.cv.wait()
                prio, _, name = heapq.heappop(self.heap)
                if self.queued.get(name) != prio:
                    continue
                self.queued.pop(name, None)
                self.active.add(name)
            err = None
            try:
                make_proxy(get_clip(name))
            except Exception as e:  # keep going with the rest
                err = str(e)[-400:]
            finally:
                with self.cv:
                    if err is None:
                        self.failed.pop(name, None)
                    else:
                        self.failed[name] = err
                    self.active.discard(name)
                    self.done_events.setdefault(name, threading.Event()).set()


# ---------------------------------------------------------------- the label and its font
# This is the only place that knows how a label looks: label_png() draws it on a transparent frame of the output's
# size, the render overlays that file, and the browser shows a scaled copy of the same file. Nothing else holds a label
# position, size or margin.
#
# The defaults were measured against an earlier 2160x3840 export made with another editor: Helvetica Bold, 202 px,
# pen origin x=62, baseline 100 px above the bottom, -1 px tracking. Pixel IoU vs its "Jan"/"Feb" labels: 0.96 / 0.95.
# All of these are output pixels, which is exact because the output's short side is always 2160.
LABEL_MARGIN_X = 62     # bottom-left / top-left: from the left edge to the pen origin; right: from the ink's right edge
LABEL_MARGIN_Y = 100    # bottom: from the bottom edge up to the baseline; top: from the top edge down to the cap height
LABEL_TRACK_PER = 202   # tracking is -size / 202 px a letter: -1 px at the measured size
# How an RGBA overlay PNG (label, long-clip title) enters the filter graph: converted once to yuva420p with
# the output's BT.709 limited-range coefficients, then composited with overlay=...:format=yuv420 so the picture
# itself never goes through RGB. (Left to ffmpeg, the conversion would use BT.601; that only matters for coloured
# overlays, since neutral white/black map identically, but it keeps any future colour correct.)
OVERLAY_TO_YUV = "scale=out_color_matrix=bt709:out_range=tv,format=yuva420p"

FONT_DIRS = ("/System/Library/Fonts", "/System/Library/Fonts/Supplemental", "/Library/Fonts", "~/Library/Fonts")
FONT_FALLBACKS = ("Helvetica", "Arial")     # then Pillow's built-in face
_font_lock = threading.Lock()
_font_found: dict[tuple[str, str], tuple[str, int] | None] = {}


def _find_font(family: str, style: str) -> tuple[str, int] | None:
    """(file, face index) of an installed font by its family and style names ("Helvetica", "Bold"), None when there is
    none. The first search for a name opens font files until it is found (all of them when it is not); the answer is
    kept, and files named like the family are tried first, so the usual case opens one file."""
    key = (family.casefold(), style.casefold())
    with _font_lock:
        if key in _font_found:
            return _font_found[key]
    files = []
    for d in FONT_DIRS:
        d = Path(d).expanduser()
        if d.is_dir():
            files += sorted(f for f in d.iterdir() if f.suffix.lower() in (".ttc", ".ttf", ".otf", ".otc"))
    squash = lambda t: re.sub(r"[^a-z0-9]", "", t.casefold())   # noqa: E731
    files.sort(key=lambda f: not squash(f.stem).startswith(squash(family)))   # stable: likely files first
    found = None
    for f in files:
        for i in range(64):   # the faces of a collection, until there are no more
            try:
                name = ImageFont.truetype(str(f), 20, index=i).getname()
            except Exception:
                break
            if (str(name[0]).casefold(), str(name[1]).casefold()) == key:
                found = (str(f), i)
                break
            if f.suffix.lower() in (".ttf", ".otf"):
                break
        if found:
            break
    with _font_lock:
        _font_found[key] = found
    return found


def resolve_font(font: dict) -> dict:
    """Which face draws text asked for as {family, style}: {"file", "index", "family", "style", "exact"}. When the font
    is not installed it is Helvetica, then Arial (same style, else Bold), then Pillow's built-in face (file None);
    exact is False and the settings screen says so."""
    want = (font["family"], font["style"])
    tries = [want] + [(fam, sty) for fam in FONT_FALLBACKS for sty in dict.fromkeys((font["style"], "Bold"))]
    for fam, sty in dict.fromkeys(tries):
        hit = _find_font(fam, sty)
        if hit:
            return {"file": hit[0], "index": hit[1], "family": fam, "style": sty, "exact": (fam, sty) == want}
    return {"file": None, "index": 0, "family": "built-in", "style": "", "exact": False}


def font_id(font: dict) -> list:
    """What identifies the pixels a font gives, for cache keys: the file, the face, and the file's modification time
    (a system update can redraw a font)."""
    r = resolve_font(font)
    if not r["file"]:
        return ["built-in"]
    return [r["file"], r["index"], int(os.stat(r["file"]).st_mtime)]


def load_font(font: dict, px: int):
    r = resolve_font(font)
    if r["file"]:
        return ImageFont.truetype(r["file"], px, index=r["index"])
    return ImageFont.load_default(px)


def label_style_key(style: dict) -> str:
    """A hash of everything about a label's look except its text: part of a cut's cache key, and of the image
    URLs the browser asks for. The pattern is not in it: the text it gave is, wherever this is used."""
    d = {"v": 1, "font": font_id(style["font"]), "mx": LABEL_MARGIN_X, "my": LABEL_MARGIN_Y, "track": LABEL_TRACK_PER,
         **{k: style[k] for k in ("position", "size", "color", "shadow", "outline")}}
    return hashlib.sha1(json.dumps(d, sort_keys=True).encode()).hexdigest()[:16]


def _save_png(im: Image.Image, out: Path) -> None:
    tmp = out.with_name(f"{out.stem}.{threading.get_ident()}.tmp.png")
    im.save(tmp)
    tmp.replace(out)


def _scaled(full: Path, size: tuple[int, int], width: int | None) -> Path:
    """A copy of a full-frame overlay PNG scaled to a width the browser asked for (kept beside it), or the file itself."""
    if not width or width >= size[0]:
        return full
    width = max(90, min(1080, int(width) // 2 * 2))
    small = full.with_name(f"{full.stem}.w{width}.png")
    if not small.exists():
        with Image.open(full) as im:
            _save_png(im.resize((width, round(width * size[1] / size[0])), Image.LANCZOS), small)
    return small


def label_png(text: str, style: dict, size: tuple[int, int], width: int | None = None) -> Path | None:
    """The label as a transparent PNG of the whole output frame (size), or None when there is no text: then nothing
    is overlaid at all. style is a project's video.label (project.label_style). The render overlays this file; the
    browser shows a copy scaled to `width`, so the two cannot disagree.

    Letters are set one by one with the font's kerning and the tracking, from a pen origin on the baseline. A
    left position puts the pen origin at the margin (as measured); right and center place the ink."""
    if not text:
        return None
    W, H = size
    key = hashlib.sha1(json.dumps({"out": [W, H], "text": text, "style": label_style_key(style)}).encode()).hexdigest()[:16]
    full = C.LABEL_DIR / f"{key}.png"
    if not full.exists():
        px = style["size"]
        font = load_font(style["font"], px)
        track = -px / LABEL_TRACK_PER
        side, _, edge = style["position"].partition("-")           # bottom|top, left|center|right
        base = H - LABEL_MARGIN_Y if side == "bottom" else LABEL_MARGIN_Y - font.getbbox("H", anchor="ls")[1]
        stroke = max(2, round(px * 0.03)) if style["outline"] else 0

        def draw(x0: float, stroke_width: int = 0, canvas: tuple[int, int] = size, y: float = base) -> Image.Image:
            mask = Image.new("L", canvas, 0)
            d = ImageDraw.Draw(mask)
            x = float(x0)
            for i, ch in enumerate(text):
                d.text((x, y), ch, font=font, fill=255, anchor="ls", stroke_width=stroke_width)
                adv = font.getlength(ch)
                if i + 1 < len(text):
                    adv += font.getlength(text[i:i + 2]) - font.getlength(ch) - font.getlength(text[i + 1])  # kerning
                x += adv + track
            return mask

        x0 = LABEL_MARGIN_X
        if edge != "left":
            # Where the ink is, measured on a strip wide enough for all of it (a text wider than the frame must not be
            # measured after the frame has cut it off). The shift is whole pixels, so the letters are rasterised
            # exactly as they are on the left.
            wide = int(sum(font.getlength(ch) for ch in text)) + 2 * px + 2 * LABEL_MARGIN_X
            ink = draw(x0, canvas=(max(W, wide), 3 * px), y=2 * px).getbbox()
            if ink:
                x0 += (W - LABEL_MARGIN_X - ink[2]) if edge == "right" else round((W - ink[0] - ink[2]) / 2)
        mask = draw(x0)
        rgb = tuple(int(style["color"][i:i + 2], 16) for i in (1, 3, 5))
        im = Image.new("RGBA", size, rgb + (0,))
        im.putalpha(mask)
        if style["shadow"] or style["outline"]:   # under the letters: a soft shadow, a dark edge, or both
            under = Image.new("L", size, 0)
            if style["shadow"]:
                soft = ImageChops.offset(mask.filter(ImageFilter.GaussianBlur(px * 0.07)), 0, int(round(px * 0.025)))
                under = soft.point(lambda v: int(v * 0.75))
            if style["outline"]:
                under = ImageChops.lighter(under, draw(x0, stroke))
            back = Image.new("RGBA", size, (0, 0, 0, 0))
            back.putalpha(under)
            im = Image.alpha_composite(back, im)
        _save_png(im, full)
    return _scaled(full, size, width)


def label_overlay(text: str, style: dict, size: tuple[int, int]) -> tuple[Path, int, int] | None:
    """What the render overlays: label_png()'s picture cut down to the part that is not transparent, and where that part
    goes (x, y). None when there is no text. Blending only this gives the same frames as blending the whole picture, for
    less work. The box is even on every side, so the 4:2:0 chroma lines up exactly as it does in the whole picture. Its
    place is in the file's name, so a cached one needs no measuring."""
    full = label_png(text, style, size)
    if full is None:
        return None
    for f in full.parent.glob(f"{full.stem}.at*.png"):
        m = re.fullmatch(r"at(\d+)_(\d+)", f.name.split(".")[1]) if f.name.count(".") == 2 else None   # not a .tmp.png
        if m:
            return f, int(m[1]), int(m[2])
    with Image.open(full) as im:
        box = im.getchannel("A").getbbox()
        if not box:   # nothing to see (only spaces): the whole transparent picture will do
            return full, 0, 0
        x, y = box[0] // 2 * 2, box[1] // 2 * 2
        out = full.with_name(f"{full.stem}.at{x}_{y}.png")
        _save_png(im.crop((x, y, (box[2] + 1) // 2 * 2, (box[3] + 1) // 2 * 2)), out)
    return out, x, y
