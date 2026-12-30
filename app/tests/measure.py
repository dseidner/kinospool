"""Measuring rendered video and sound: decoded frames, never file bytes or sizes (the hardware encoder's output
differs from run to run). Standard library + Pillow (already used by the app) + ffmpeg/ffprobe."""
from __future__ import annotations
import array, json, math, subprocess, sys

from PIL import Image

from . import fixtures as FX

FFMPEG, FFPROBE = FX.FFMPEG, FX.FFPROBE
OUT_W, OUT_H = 2160, 3840
# where the frame code is read: a square clear of the month label (bottom left) and of a title (upper middle)
CODE_REGION = (1100, 2300, 900, 900)       # x, y, w, h in a 2160x3840 frame
# the bands the position zigzags are read from: columns over rows 400..3400, rows over columns 900..2100
COL_BAND, ROW_BAND = (400, 3400), (900, 2100)
# what every month, long clip and 4K year export must be (docs/manual.md: "Render from the command line")
MONTH_FORMAT = {"codec": "hevc", "tag": "hvc1", "profile": "Main", "size": (2160, 3840), "pix_fmt": "yuv420p",
          "r_frame_rate": "30/1", "avg_frame_rate": "30/1", "color": ("bt709", "bt709", "bt709", "tv"), "sar": "1:1",
          "time_base": "1/30000", "audio": ("aac", 48000, 2)}
# the white pixels of the month label "Jan" as rendered today (left, top, right, bottom; right/bottom exclusive)
JAN_LABEL_BOX = (67, 3595, 395, 3744)


def _run(cmd, **kw) -> subprocess.CompletedProcess:
    r = subprocess.run(cmd, capture_output=True, **kw)
    if r.returncode != 0:
        raise RuntimeError(f"{' '.join(map(str, cmd[:8]))} ... failed:\n{r.stderr.decode(errors='replace')[-1500:]}")
    return r


# ---------------------------------------------------------------- container facts
def probe(path) -> dict:
    """{"video": stream, "audio": stream | None, "format": ...} from ffprobe."""
    d = json.loads(_run([FFPROBE, "-v", "error", "-show_streams", "-show_format", "-of", "json", str(path)]).stdout)
    vs = [s for s in d["streams"] if s["codec_type"] == "video"]
    au = [s for s in d["streams"] if s["codec_type"] == "audio"]
    return {"video": vs[0] if vs else None, "audio": au[0] if au else None, "format": d["format"], "streams": d["streams"]}


def video_pts(path) -> list[float]:
    """Presentation time of every video frame, in order."""
    d = json.loads(_run([FFPROBE, "-v", "error", "-select_streams", "v:0", "-show_entries", "packet=pts_time",
                         "-of", "json", str(path)]).stdout)
    return sorted(float(p["pts_time"]) for p in d["packets"])


def video_format(path) -> dict:
    """The facts every render must share (what the manual promises)."""
    p = probe(path)
    v, a = p["video"], p["audio"]
    return {"codec": v["codec_name"], "tag": v["codec_tag_string"], "profile": v.get("profile"), "size": (v["width"], v["height"]),
            "pix_fmt": v["pix_fmt"], "r_frame_rate": v["r_frame_rate"], "avg_frame_rate": v["avg_frame_rate"],
            "color": (v.get("color_primaries"), v.get("color_transfer"), v.get("color_space"), v.get("color_range")),
            "sar": v.get("sample_aspect_ratio"), "time_base": v["time_base"],
            "audio": None if not a else (a["codec_name"], int(a["sample_rate"]), a["channels"])}


def is_cfr30(pts: list[float]) -> bool:
    return all(abs(t - k / 30) < 0.0005 for k, t in enumerate(pts))


# ---------------------------------------------------------------- pictures
def frame_means(path, region=CODE_REGION, size=(OUT_W, OUT_H)) -> list[tuple[float, float, float]]:
    """(Y, U, V) averaged over the region, for every frame. region is given for a 2160x3840 frame and scaled for
    other sizes (the 720p / 1080p year exports)."""
    sx, sy = size[0] / OUT_W, size[1] / OUT_H
    x, y, w, h = (int(region[0] * sx) // 2 * 2, int(region[1] * sy) // 2 * 2, int(region[2] * sx) // 2 * 2, int(region[3] * sy) // 2 * 2)
    raw = _run([FFMPEG, "-v", "error", "-i", str(path), "-map", "0:v:0", "-vf",
                f"crop={w}:{h}:{x}:{y},scale=8:8:flags=area,format=yuv444p", "-fps_mode", "passthrough",
                "-f", "rawvideo", "pipe:1"]).stdout
    n = len(raw) // 192
    return [tuple(sum(raw[f * 192 + p * 64: f * 192 + p * 64 + 64]) / 64 for p in range(3)) for f in range(n)]


def frame_codes(path, **kw) -> list[tuple[int, float]]:
    """(frame code, distance from the exact code) for every frame. See fixtures.uv_code."""
    return [FX.uv_code(u, v) for _, u, v in frame_means(path, **kw)]


def luma_frames(path, indices: list[int], size=(OUT_W, OUT_H)) -> dict[int, Image.Image]:
    """The luma plane (as coded, 16..235) of the given frames, full size, as Pillow "L" images."""
    sel = "+".join(f"eq(n,{i})" for i in sorted(set(indices)))
    raw = _run([FFMPEG, "-v", "error", "-i", str(path), "-map", "0:v:0", "-vf", f"select='{sel}',extractplanes=y",
                "-fps_mode", "passthrough", "-f", "rawvideo", "pipe:1"]).stdout
    n = size[0] * size[1]
    if len(raw) != n * len(set(indices)):
        raise RuntimeError(f"{path}: asked for frames {indices}, got {len(raw) / n} frames")
    return {i: Image.frombytes("L", size, raw[k * n:(k + 1) * n]) for k, i in enumerate(sorted(set(indices)))}


def profiles(img: Image.Image, col_band=COL_BAND, row_band=ROW_BAND) -> tuple[list[float], list[float]]:
    """(mean of every column over the rows in col_band, mean of every row over the columns in row_band)."""
    w, h = img.size
    f = img.convert("F")
    cols = f.crop((0, col_band[0], w, col_band[1])).resize((w, 1), Image.BOX)
    rows = f.crop((row_band[0], 0, row_band[1], h)).resize((1, h), Image.BOX)
    return list(array.array("f", cols.tobytes())), list(array.array("f", rows.tobytes()))


def _line(xs, ys):
    n = len(xs)
    mx, my = sum(xs) / n, sum(ys) / n
    sxx = sum((x - mx) ** 2 for x in xs)
    b = sum((x - mx) * (y - my) for x, y in zip(xs, ys)) / sxx
    return b, my - b * mx


def find_knots(p: list[float], smooth: int = 15, min_height: float = 6.0) -> list[tuple[float, str]]:
    """The corners of a zigzag profile: [(position, "max" | "min")], positions to a fraction of a sample. Corners are
    found roughly as the turning points of the smoothed profile, then placed where the straight lines fitted to the
    two sides cross."""
    n = len(p)
    half = smooth // 2
    pre = [0.0]
    for v in p:
        pre.append(pre[-1] + v)
    sm = [(pre[min(n, i + half + 1)] - pre[max(0, i - half)]) / (min(n, i + half + 1) - max(0, i - half)) for i in range(n)]
    # turning points with enough rise/fall on both sides
    rough, direction = [], 0
    hi_i, lo_i = 0, 0
    for i in range(1, n):
        if sm[i] > sm[hi_i]:
            hi_i = i
        if sm[i] < sm[lo_i]:
            lo_i = i
        if direction >= 0 and sm[hi_i] - sm[i] > min_height:      # fell from a high point
            if direction == 1 or sm[hi_i] - sm[0] > min_height:
                rough.append((hi_i, "max"))
            direction, lo_i = -1, i
        elif direction <= 0 and sm[i] - sm[lo_i] > min_height:    # rose from a low point
            if direction == -1 or sm[0] - sm[lo_i] > min_height:
                rough.append((lo_i, "min"))
            direction, hi_i = 1, i
    out = []
    edges = [0] + [i for i, _ in rough] + [n - 1]
    for k, (i, kind) in enumerate(rough):
        a, b = edges[k], edges[k + 2]
        lm, rm = max(4, (i - a) // 6), max(4, (b - i) // 6)       # stay clear of the rounded corners
        l0, l1, r0, r1 = a + lm, i - lm, i + rm, b - rm
        if l1 - l0 < 8 or r1 - r0 < 8:
            continue                                              # too close to the edge to place
        bl, al = _line(range(l0, l1), p[l0:l1])
        br, ar = _line(range(r0, r1), p[r0:r1])
        if abs(bl - br) < 1e-6:
            continue
        out.append(((ar - al) / (bl - br), kind))
    return out


def crop_error(obs: list[tuple[float, str]], src_knots: list[tuple[float, str]], offset: float, size: float,
               out_len: int, margin: float = 60.0) -> dict:
    """Compare the knots seen along one axis of a rendered frame with where a crop starting at source pixel `offset`
    and `size` pixels long should put them. A knot at source pixel K lands at ((K - offset + 0.5) * s - 0.5) with
    s = out_len / size. Returns {"n": knots compared, "shift": mean (seen - expected) in source pixels,
    "worst": largest |seen - expected| in source pixels, "scale": seen spacing / expected spacing, "missing", "extra"}."""
    s = out_len / size
    want = [((k - offset + 0.5) * s - 0.5, kind) for k, kind in src_knots]
    want = [(p, kind) for p, kind in want if margin <= p <= out_len - 1 - margin]
    seen = [(p, kind) for p, kind in obs if margin * 0.5 <= p <= out_len - 1 - margin * 0.5]
    pairs, missing = [], 0
    used = set()
    for p, kind in want:
        best = min(((abs(q - p), j) for j, (q, k2) in enumerate(seen) if k2 == kind and j not in used), default=None)
        if best is None or best[0] > 12 * s:
            missing += 1
            continue
        used.add(best[1])
        pairs.append((p, seen[best[1]][0]))
    extra = sum(1 for j, (q, _) in enumerate(seen) if j not in used and margin <= q <= out_len - 1 - margin)
    if not pairs:
        return {"n": 0, "shift": float("nan"), "worst": float("inf"), "scale": float("nan"), "missing": missing, "extra": extra}
    d = [(b - a) / s for a, b in pairs]
    scale = 1.0
    if len(pairs) > 1:
        scale = (pairs[-1][1] - pairs[0][1]) / (pairs[-1][0] - pairs[0][0])
    return {"n": len(pairs), "shift": sum(d) / len(d), "worst": max(abs(x) for x in d), "scale": scale,
            "missing": missing, "extra": extra}


def measure_crop(img: Image.Image, clip: dict, box: tuple[int, int, int, int]) -> tuple[dict, dict]:
    """How far a rendered frame is from showing the crop box (w, h, x, y in upright source pixels) of a fixture clip:
    (along x, along y), each as crop_error returns."""
    cw, ch, cx, cy = box
    w, h = img.size      # the bands are given for 2160x3840 and scaled for other sizes
    cols, rows = profiles(img, tuple(v * h // OUT_H for v in COL_BAND), tuple(v * w // OUT_W for v in ROW_BAND))
    kx, ky = FX.upright_knots(clip)
    m = 60.0 * w / OUT_W
    return (crop_error(find_knots(cols), kx, cx, cw, w, m), crop_error(find_knots(rows), ky, cy, ch, h, m))


def bright_bbox(img: Image.Image, area: tuple[int, int, int, int], level: int = 205):
    """Bounding box (left, top, right, bottom; right/bottom exclusive, in frame coordinates) of the pixels brighter
    than `level` inside area, or None. The fixture pattern never goes above 176, so this finds white overlays."""
    box = img.crop(area).point(lambda v: 255 if v > level else 0).getbbox()
    return None if not box else (box[0] + area[0], box[1] + area[1], box[2] + area[0], box[3] + area[1])


# ---------------------------------------------------------------- sound
def pcm(path, stream: int = 0, channels: int = 2) -> array.array:
    """The whole audio stream decoded to 48 kHz s16, interleaved when channels = 2."""
    raw = _run([FFMPEG, "-v", "error", "-i", str(path), "-map", f"0:a:{stream}", "-ac", str(channels), "-ar", "48000",
                "-f", "s16le", "pipe:1"]).stdout
    a = array.array("h")
    a.frombytes(raw[:len(raw) // 2 * 2])
    if sys.byteorder == "big":
        a.byteswap()
    return a


def rms(samples) -> float:
    return math.sqrt(sum(v * v for v in samples) / max(1, len(samples)))


def tone(samples, hz: float, sr: int = 48000) -> float:
    """Amplitude (0..32767 scale) of the sine at hz in the samples (a single-bin Fourier sum)."""
    w = 2 * math.pi * hz / sr
    re = sum(v * math.cos(w * i) for i, v in enumerate(samples))
    im = sum(v * math.sin(w * i) for i, v in enumerate(samples))
    return 2 * math.hypot(re, im) / max(1, len(samples))


def block_hz(samples, sr: int = 48000) -> float:
    """Frequency of a steady tone, from its zero crossings (sub-sample positions)."""
    xs = []
    for i in range(1, len(samples)):
        a, b = samples[i - 1], samples[i]
        if a < 0 <= b:
            xs.append(i - 1 + (-a) / (b - a))
    if len(xs) < 2:
        return 0.0
    return (len(xs) - 1) * sr / (xs[-1] - xs[0])


def best_lag(got, want, max_lag: int = 48) -> tuple[int, float]:
    """The shift (in samples) of `got` against `want` that lines them up best, and the correlation there (1 = same
    wave). A positive lag means `got` is late. Both must cover the same stretch; a margin of max_lag is left off."""
    n = min(len(got), len(want)) - 2 * max_lag
    w = want[max_lag:max_lag + n]
    ew = math.sqrt(sum(v * v for v in w)) or 1.0
    best = (0, -2.0)
    for lag in range(-max_lag, max_lag + 1):
        g = got[max_lag + lag:max_lag + lag + n]
        eg = math.sqrt(sum(v * v for v in g)) or 1.0
        c = sum(a * b for a, b in zip(g, w)) / (eg * ew)
        if c > best[1]:
            best = (lag, c)
    return best
