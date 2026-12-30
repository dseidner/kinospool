"""Synthetic, self-describing source clips for the regression harness.

Every clip is generated with ffmpeg from frames this module computes,
into a folder under the system temp directory (cached there between runs, keyed by a hash of this file).

What every frame of every clip carries
--------------------------------------
* Its frame number, as flat chroma. Frame `code` c (0..120) has U = 48 + 16 * (c % 11) and V = 48 + 16 * (c // 11)
  over the whole picture, so it survives any crop and scale. Each clip adds its own `code_offset`, so the code names
  the clip as well as the frame:  code = (source frame number + code_offset) % 121.
  The chroma spans 48..208 (±80 of neutral), reaching past the RGB gamut for the luma pattern (80..176), so any RGB
  round-trip in the filter chain clips saturated codes and fails the frame-code checks. (The HLG clip goes through
  Apple's tone mapper, which converts via RGB, so it uses the in-gamut step 98 + 6 * i instead.)
* Its position, as luma. Y(x, y) = 80 + zx(x) + zy(y), where zx and zy are zigzags (straight lines between
  "knots", alternating between 0 and 48) with irregular knot spacing. The mean of each output column is zx plus a
  constant, so the knots (the corners of the zigzag) can be located to a fraction of a pixel in a rendered frame:
  that gives the crop's offset and scale on each axis. The spacing is irregular and different on the two axes, so a
  mirrored, rotated or shifted picture does not fit.
* Its time, as sound. Each 1/30 s (1600 samples at 48 kHz) holds a sine tone whose frequency names that 1/30 s:
  500 + 60 * ((block + audio_offset) % 37) Hz, phase 0 at the block start, left 0.25 of full scale, right half
  of that. PCM clips are sample-exact, so a cut's sound can be compared with the formula sample by sample.

The clips cover what the pipeline treats differently: vertical and horizontal, rotation by display matrix (all
three), no audio track, variable frame rate, 24 fps, mono, AAC, HLG (10-bit BT.2020), capture dates from
`com.apple.quicktime.creationdate`, from `creation_time` (UTC) and from the file's modified time, two months.
"""
from __future__ import annotations
import array, hashlib, json, math, os, shutil, subprocess, sys, tempfile, wave
from datetime import datetime, timezone
from pathlib import Path

from osad.tools import find_tool   # imports nothing else of the app (no data folder is looked for)

FFMPEG = find_tool("ffmpeg", "OSAD_FFMPEG")       # the same ones the app uses (config.py)
FFPROBE = find_tool("ffprobe", "OSAD_FFPROBE")
YEAR = 2031                      # the synthetic year (the test project's range)
SR = 48000
BLOCK = 1600                     # samples per 1/30 s

# ---------------------------------------------------------------- frame code (chroma)
CODE_N, CODE_BASE, CODE_STEP = 11, 48, 16
HLG_BASE, HLG_STEP = 98, 6
CODES = CODE_N * CODE_N


def code_uv(code: int, hlg: bool = False) -> tuple[int, int]:
    code %= CODES
    base, step = (HLG_BASE, HLG_STEP) if hlg else (CODE_BASE, CODE_STEP)
    return base + step * (code % CODE_N), base + step * (code // CODE_N)


def uv_code(u: float, v: float) -> tuple[int, float]:
    """(nearest code, distance from it in levels). A blend of two frames lands between codes: large distance.
    SDR clips only: decodes with CODE_BASE / CODE_STEP. HLG output is tone-mapped (and generated with HLG_BASE /
    HLG_STEP), so it is matched against osadav's decode instead (test_month.test_hlg_clip_frames)."""
    iu = min(CODE_N - 1, max(0, round((u - CODE_BASE) / CODE_STEP)))
    iv = min(CODE_N - 1, max(0, round((v - CODE_BASE) / CODE_STEP)))
    return iu + CODE_N * iv, max(abs(u - (CODE_BASE + CODE_STEP * iu)), abs(v - (CODE_BASE + CODE_STEP * iv)))


# ---------------------------------------------------------------- position pattern (luma)
Y_BASE, Z_HI = 80, 48
GAPS = (64, 96, 144)


def _gap_seq(seed: int):
    x = seed
    while True:
        x = (x * 1103515245 + 12345) & 0x7FFFFFFF
        yield GAPS[(x >> 16) % 3]


def knots(length: int, axis: str, unit: float = 1.0) -> list[tuple[float, str]]:
    """Knots of the zigzag along an axis of `length` pixels: [(position, "max" | "min")], including one before 0 and
    one after the end. `unit` scales the spacing (the tiny clips use a quarter)."""
    g = _gap_seq(11 if axis == "x" else 29)
    first = (40 if axis == "x" else 52) * unit
    pos, kind, out = first - next(g) * unit, "min", []
    while True:
        out.append((pos, kind))
        if pos > length:
            return out
        pos += next(g) * unit
        kind = "max" if kind == "min" else "min"


def zigzag(length: int, axis: str, unit: float = 1.0) -> list[int]:
    ks = knots(length, axis, unit)
    out, j = [], 0
    for i in range(length):
        while ks[j + 1][0] <= i:
            j += 1
        (p0, k0), (p1, _) = ks[j], ks[j + 1]
        f = (i - p0) / (p1 - p0)
        out.append(int(round(Z_HI * (f if k0 == "min" else 1 - f))))
    return out


def luma_plane(w: int, h: int, unit: float = 1.0) -> bytes:
    zx, zy = zigzag(w, "x", unit), zigzag(h, "y", unit)
    row = bytes(Y_BASE + v for v in zx)
    return b"".join(row.translate(bytes((v + a) & 255 for v in range(256))) for a in zy)


def upright_knots(clip: dict) -> tuple[list, list]:
    """The knots as they appear in the upright (displayed) picture: (along x, along y), each [(position, kind)]
    sorted by position. rotation is ffprobe's display-matrix value."""
    w, h, u = clip["stored_w"], clip["stored_h"], clip["unit"]
    kx, ky = knots(w, "x", u), knots(h, "y", u)
    r = clip["rotation"] % 360
    if r == 270:      # shown rotated clockwise: upright(x', y') = stored(y', h - 1 - x')
        return sorted((h - 1 - p, k) for p, k in ky), kx
    if r == 90:       # counter-clockwise: upright(x', y') = stored(w - 1 - y', x')
        return ky, sorted((w - 1 - p, k) for p, k in kx)
    if r == 180:
        return sorted((w - 1 - p, k) for p, k in kx), sorted((h - 1 - p, k) for p, k in ky)
    return kx, ky


# ---------------------------------------------------------------- sound
AMP_L, AMP_R = 0.25, 0.125
TONES = 37


def tone_hz(block: int, offset: int) -> int:
    return 500 + 60 * ((block + offset) % TONES)


def audio_samples(offset: int, start: int, n: int, amp: float = AMP_L) -> list[int]:
    """Samples start..start+n of a clip's sound (one channel), exactly as written to its PCM track."""
    out = []
    for i in range(start, start + n):
        b, k = divmod(i, BLOCK)
        out.append(int(round(32767 * amp * math.sin(2 * math.pi * tone_hz(b, offset) * k / SR))))
    return out


def _write_wav(path: Path, offset: int, seconds: float, channels: int):
    n = int(round(seconds * SR))
    left = audio_samples(offset, 0, n)
    a = array.array("h")
    if channels == 1:
        a.extend(left)
    else:
        right = audio_samples(offset, 0, n, AMP_R)
        for l, r in zip(left, right):
            a.append(l)
            a.append(r)
    if sys.byteorder == "big":
        a.byteswap()
    with wave.open(str(path), "wb") as w:
        w.setnchannels(channels)
        w.setsampwidth(2)
        w.setframerate(SR)
        w.writeframes(a.tobytes())


# ---------------------------------------------------------------- the clips
def _utc(s: str) -> float:
    return datetime.fromisoformat(s).replace(tzinfo=timezone.utc).timestamp()


# name: stored size, display rotation (ffprobe value), fps, frames, audio (None | "pcm2" | "pcm1" | "aac"), dates
# `keep`: for the variable-frame-rate clip, which of every 6 frames of a 60 fps sequence are kept
SPECS = [
    dict(name="v_a.mov", size=(1080, 1920), fps=30, frames=120, audio="pcm2",
         creationdate="2031-01-05T10:00:00-0500", creation_time="2031-01-05T15:00:07Z", model="TestCam A"),
    dict(name="h_b.mov", size=(1920, 1080), fps=30, frames=120, audio="pcm2",
         creationdate="2031-01-06T09:30:00-0500", model="TestCam B"),
    dict(name="rot270_c.mov", size=(1920, 1080), rotation=-90, fps=30, frames=60, audio="pcm2",
         creationdate="2031-01-07T08:00:00-0500", model="TestCam A"),
    dict(name="rot90_d.mov", size=(1920, 1080), rotation=90, fps=30, frames=45, audio="pcm2",
         creationdate="2031-01-08T08:00:00-0500", model="TestCam A"),
    dict(name="rot180_e.mov", size=(1080, 1920), rotation=180, fps=30, frames=45, audio="pcm2",
         creationdate="2031-01-09T08:00:00-0500", model="TestCam A"),
    dict(name="noaudio_f.mov", size=(1080, 1920), fps=30, frames=60, audio=None,
         creationdate="2031-01-10T08:00:00-0500", model="TestCam A"),
    dict(name="vfr_g.mov", size=(1080, 1920), fps=60, frames=150, keep=(0, 1, 3), audio="pcm2",
         creationdate="2031-01-11T08:00:00-0500", model="TestCam A"),
    dict(name="fps24_h.mov", size=(1080, 1920), fps=24, frames=72, audio="pcm1",
         creationdate="2031-01-12T08:00:00-0500", model="TestCam B"),
    # only a UTC creation_time: 03:30 UTC on Feb 1 is 22:30 on Jan 31 in New York (the default home time zone)
    dict(name="utc_i.mp4", size=(1080, 1920), fps=30, frames=60, audio="aac", creation_time="2031-02-01T03:30:00Z"),
    # creationdate is the wall clock where it was filmed: used as written, whatever the home time zone
    dict(name="feb_j.mov", size=(1080, 1920), fps=30, frames=60, audio="pcm2",
         creationdate="2031-02-10T12:00:00+0100", model="TestCam B"),
    # no capture date at all: the file's modified time (17:00 UTC = 13:00 in New York, summer time)
    dict(name="filetime_k.mp4", size=(1080, 1920), fps=30, frames=45, audio="aac", mtime="2031-03-15T17:00:00"),
    dict(name="hlg_l.mov", size=(1080, 1920), fps=30, frames=45, audio="pcm2", hlg=True,
         creationdate="2031-01-13T08:00:00-0500", model="TestCam A"),
]
# only in the tiny set: what the catalog tests need
TINY_EXTRA = [
    # same file name as v_a.mov in another folder, different content: gets an id with a hash suffix
    dict(name="sub/v_a.mov", size=(1080, 1920), fps=30, frames=40, audio="pcm2",
         creationdate="2031-01-14T08:00:00-0500", model="TestCam A"),
    # a name from the old renaming importer: the date, time and person in the name seed overrides once
    dict(name="20310120_101500_ANA_1920x1080_V.MOV", size=(1080, 1920), fps=30, frames=36, audio="pcm2",
         creationdate="2031-01-21T09:00:00-0500", model="TestCam B"),
    dict(name=".hidden.mov", size=(1080, 1920), fps=30, frames=30, audio=None),          # dot-file: not scanned
    dict(name="@eaDir/skipped.mov", size=(1080, 1920), fps=30, frames=30, audio=None),   # @ folder: not scanned
]


def _run(cmd: list[str], **kw):
    r = subprocess.run(cmd, capture_output=True, **kw)
    if r.returncode != 0:
        raise RuntimeError(f"{' '.join(map(str, cmd[:6]))} ... failed:\n{r.stderr.decode(errors='replace')[-1500:]}")
    return r


def _make_clip(spec: dict, out_dir: Path, scale: int, index: int, tmp: Path) -> dict:
    w, h = (v // scale for v in spec["size"])
    unit = 1.0 / scale
    fps, hlg = spec["fps"], bool(spec.get("hlg"))
    nframes = spec["frames"] if scale == 1 else max(fps // 2, spec["frames"] // 3)
    code_offset, audio_offset = (index * 41) % CODES, (index * 5) % TONES
    out = out_dir / spec["name"]
    out.parent.mkdir(parents=True, exist_ok=True)
    seconds = nframes / fps
    y = luma_plane(w, h, unit)
    if hlg:   # 10-bit: the same picture with every value times 4
        y = array.array("H", (v * 4 for v in y)).tobytes()
    csize = (w // 2) * (h // 2)
    # the raw frames are tagged as what they are, so ffmpeg encodes the values as given (no colour conversion)
    tags = ["bt2020", "arib-std-b67", "bt2020nc"] if hlg else ["bt709", "bt709", "bt709"]
    color = ["-color_primaries", tags[0], "-color_trc", tags[1], "-colorspace", tags[2], "-color_range", "tv"]
    cmd = [FFMPEG, "-v", "error", "-y", "-f", "rawvideo", "-pix_fmt", "yuv420p10le" if hlg else "yuv420p",
           "-s", f"{w}x{h}", "-framerate", str(fps), *color, "-i", "pipe:0"]
    wav = None
    if spec["audio"]:
        wav = tmp / f"a{index}.wav"
        _write_wav(wav, audio_offset, seconds, 1 if spec["audio"] == "pcm1" else 2)
        cmd += ["-i", str(wav)]
    keep = spec.get("keep")
    if keep:   # variable frame rate: drop frames of the 60 fps sequence, keeping every frame's own time
        sel = "+".join(f"eq(mod(n,6),{k})" for k in keep)
        cmd += ["-vf", f"select='{sel}'", "-fps_mode", "passthrough"]
    if hlg:
        cmd += ["-c:v", "libx265", "-preset", "veryfast", "-crf", "12", "-pix_fmt", "yuv420p10le", "-tag:v", "hvc1",
                "-x265-params", "log-level=error:colorprim=bt2020:transfer=arib-std-b67:colormatrix=bt2020nc:range=limited",
                *color]
    else:
        cmd += ["-c:v", "libx264", "-preset", "veryfast", "-crf", "10", "-pix_fmt", "yuv420p", *color]
    if spec["audio"] == "aac":
        cmd += ["-c:a", "aac", "-b:a", "192k"]
    elif spec["audio"]:
        cmd += ["-c:a", "pcm_s16le"]
    cmd += ["-video_track_timescale", "600", "-movflags", "use_metadata_tags"]
    for key, tag in (("creationdate", "com.apple.quicktime.creationdate"), ("model", "com.apple.quicktime.model"),
                     ("creation_time", "creation_time")):
        if spec.get(key):
            cmd += ["-metadata", f"{tag}={spec[key]}"]
    rot = spec.get("rotation", 0)
    first = tmp / f"v{index}{out.suffix.lower()}" if rot else out
    cmd.append(str(first))
    ff = subprocess.Popen(cmd, stdin=subprocess.PIPE, stderr=subprocess.PIPE)
    try:
        for f in range(nframes):
            u, v = code_uv(f + code_offset, hlg=hlg)
            if hlg:
                ff.stdin.write(y + array.array("H", [u * 4]).tobytes() * csize + array.array("H", [v * 4]).tobytes() * csize)
            else:
                ff.stdin.write(y + bytes([u]) * csize + bytes([v]) * csize)
        ff.stdin.close()
    except BrokenPipeError:
        pass
    err = ff.stderr.read().decode(errors="replace")
    if ff.wait() != 0:
        raise RuntimeError(f"ffmpeg failed for {spec['name']}:\n{err[-1500:]}")
    if rot:   # the display matrix is added without re-encoding; ffprobe reports the same number back
        _run([FFMPEG, "-v", "error", "-y", "-display_rotation:v:0", str(rot), "-i", str(first), "-map", "0", "-c", "copy",
              "-map_metadata", "0", "-movflags", "use_metadata_tags", str(out)])
    if spec.get("mtime"):
        t = _utc(spec["mtime"])
        os.utime(out, (t, t))
    # what the file really holds, read back (and checked against the design)
    pr = json.loads(_run([FFPROBE, "-v", "error", "-select_streams", "v:0", "-show_entries",
                          "packet=pts_time:stream=width,height:stream_side_data=rotation", "-of", "json", str(out)]).stdout)
    pts = sorted(round(float(p["pts_time"]), 6) for p in pr["packets"])
    kept = [f for f in range(nframes) if not keep or f % 6 in keep]
    want = [round(f / fps, 6) for f in kept]
    if len(pts) != len(want) or any(abs(a - b) > 0.0006 for a, b in zip(pts, want)):
        raise RuntimeError(f"{spec['name']}: frame times are not as designed ({len(pts)} frames, {pts[:5]} ...)")
    got_rot = 0
    for sd in pr["streams"][0].get("side_data_list", []):
        if "rotation" in sd:
            got_rot = int(round(float(sd["rotation"])))
    if (got_rot - rot) % 360:   # 180 comes back as -180
        raise RuntimeError(f"{spec['name']}: rotation is {got_rot}, wanted {rot}")
    up = (h, w) if rot % 180 else (w, h)
    return {"name": spec["name"], "id": os.path.basename(spec["name"]), "stored_w": w, "stored_h": h, "rotation": rot,
            "upright_w": up[0], "upright_h": up[1], "unit": unit, "fps": fps, "vfr": bool(keep),
            "pts": pts, "frame_numbers": kept, "code_offset": code_offset, "duration": seconds,
            "audio": spec["audio"], "audio_offset": audio_offset, "hlg": hlg,
            "creationdate": spec.get("creationdate"), "creation_time": spec.get("creation_time"),
            "mtime": _utc(spec["mtime"]) if spec.get("mtime") else None, "model": spec.get("model")}


def _version() -> str:
    h = hashlib.sha1(Path(__file__).read_bytes())
    h.update(subprocess.run([FFMPEG, "-version"], capture_output=True).stdout.splitlines()[0])
    return h.hexdigest()[:12]


def cache_root() -> Path:
    return Path(os.path.realpath(tempfile.gettempdir())) / f"osad-check-fixtures-{os.getuid()}"


def ensure(kind: str, log=lambda s: None) -> Path:
    """The folder holding the "tiny" (quarter size, short: for the fast tests) or "full" set, generated on first use.
    It contains the clips and manifest.json."""
    assert kind in ("tiny", "full")
    root = cache_root()
    out = root / f"{kind}-{_version()}"
    if (out / "manifest.json").exists():
        return out
    root.mkdir(parents=True, exist_ok=True)
    for old in root.glob(f"{kind}-*"):      # sets made by an older version of this file
        shutil.rmtree(old, ignore_errors=True)
    log(f"generating the {kind} synthetic clips (once; cached in {root})")
    work = Path(tempfile.mkdtemp(prefix=f".{kind}-", dir=root))
    try:
        clips_dir, tmp = work / "clips", work / "tmp"
        tmp.mkdir()
        specs = SPECS + (TINY_EXTRA if kind == "tiny" else [])
        clips = [_make_clip(s, clips_dir, 4 if kind == "tiny" else 1, i, tmp) for i, s in enumerate(specs)]
        shutil.rmtree(tmp)
        (work / "manifest.json").write_text(json.dumps({"kind": kind, "year": YEAR, "clips": clips}, indent=1))
        os.replace(work, out)
    except BaseException:
        shutil.rmtree(work, ignore_errors=True)
        raise
    return out


class Fixtures:
    """A generated set: .dir (the source folder to scan), .clips {name: facts}."""

    def __init__(self, kind: str, log=lambda s: None):
        self.root = ensure(kind, log)
        self.dir = self.root / "clips"
        self.clips = {c["name"]: c for c in json.loads((self.root / "manifest.json").read_text())["clips"]}

    def __getitem__(self, name: str) -> dict:
        return self.clips[name]


# ---------------------------------------------------------------- what the pipeline should show
def source_index(clip: dict, t: float) -> int:
    """Which stored frame of the clip is on screen at time t: the latest one at or before it (osadav's rule, with
    its 4 ms allowance); the last frame is held after the end."""
    i = 0
    for k, p in enumerate(clip["pts"]):
        if p <= t + 0.004:
            i = k
        else:
            break
    return i


def frame_code(clip: dict, index: int) -> int:
    return (clip["frame_numbers"][index] + clip["code_offset"]) % CODES


def pick_codes(clip: dict, in_frame: int, frames: int) -> list[int]:
    """The frame codes a pick of this clip should show, output frame by output frame (in + k/30)."""
    return [frame_code(clip, source_index(clip, (in_frame + k) / 30)) for k in range(frames)]


if __name__ == "__main__":
    for kind in sys.argv[1:] or ["tiny", "full"]:
        print(ensure(kind, print))
