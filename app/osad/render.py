"""Render a month edit list at the project size / 30 fps / SDR BT.709 H.265 (HEVC, hardware encoder) + AAC video.

CLI:  app/render 2026-01 [--project ID] [--data FOLDER] [--edits FILE] [--out FILE] [--jobs N]
"""
from __future__ import annotations
import argparse, fcntl, hashlib, json, os, re, subprocess, sys, tempfile, threading, time, uuid
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from pathlib import Path

from . import catalog as K
from . import config as C
from . import edits as E
from . import project as P
from .library import get_clip, split_picks
from .media import (OVERLAY_TO_YUV, decoded_size, frame_graph, is_fit, is_smooth, label_overlay, label_style_key, osadav_cmd,
                    raw_input_args, run_pipe, smooth_version, upright_chain)

RENDER_BASE = "r5-vt"
JOBS = min(8, os.cpu_count() or 4)   # cuts made at once
COLOR_TAGS = ["-color_primaries", "bt709", "-color_trc", "bt709", "-colorspace", "bt709", "-color_range", "tv"]


def render_version(q: int) -> str:
    """Part of every cache key: a cut made at one quality is never taken for one made at another.
    q is the project's render quality (proj.render_quality, hevc_videotoolbox -q:v), here and in everything below."""
    return f"{RENDER_BASE}-q{q}"


def vcodec(q: int, gop: int = C.FPS) -> list[str]:
    """H.265 from Apple's hardware encoder (hvc1 so QuickTime/Photos/iOS play it). Measured on the 25 January picks
    against lossless cuts: about 10x faster than libx265 CRF 16; q 80 is slightly above its
    quality at ~1.3x the size, q 75 slightly below at ~0.85x. Constant quality (-q:v) needs Apple Silicon.
    -prio_speed: a 30-frame cut encodes ~30 % faster at the same quality and size, so cuts
    made with and without it may share a file and it is not part of render_version()."""
    return ["-c:v", "hevc_videotoolbox", "-q:v", str(q), "-prio_speed", "1", "-profile:v", "main", "-pix_fmt", "yuv420p",
            "-tag:v", "hvc1", "-g", str(gop), *COLOR_TAGS]


def pick_gain(pick: dict) -> float:
    return round(float(pick.get("gain") or 0), 1)


def label_key(text: str, fmt) -> list | None:
    """How a label enters a cache key: what it reads and a hash of how it looks. None when there is no label, so a
    cut without one does not depend on the style."""
    return [text, label_style_key(fmt.label)] if text else None


def framing_key(item: dict, fmt) -> dict:
    """How a pick or long clip is framed, as it enters a cache key: its crop, or, shown whole, "fit" and the
    project's fit background. A cropped cut's key says nothing of fit mode, so the background setting never re-cuts
    it, and the crop that a fit cut keeps for later is not part of its key."""
    return {"crop": None, "fit": "fit", "bg": fmt.fit_bg} if is_fit(item) else {"crop": item["crop"]}


def segment_key(pick: dict, label: str, clip, fmt) -> str:
    """fmt is the project's Format (proj.fmt): output size, render quality, label style, fit background. label is what
    the label reads on this pick (pick_label)."""
    d = {"v": render_version(fmt.quality), "src": pick["source"], "mtime": clip.mtime, "in": pick["inFrame"],
         "frames": pick["frames"], **framing_key(pick, fmt), "label": label_key(label, fmt), "out": list(fmt.size)}
    if clip.cache_version:
        d["cacheVersion"] = clip.cache_version
    if clip.audio_index is not None and pick_gain(pick):
        d["gain"] = pick_gain(pick)
    if is_smooth(pick, clip, fmt):   # only then: the setting re-cuts nothing but the Live Photos it applies to
        d["smooth"] = smooth_version(clip)
    blob = json.dumps(d, sort_keys=True)
    return hashlib.sha1(blob.encode()).hexdigest()[:20]


def pick_label(proj, pick: dict) -> str:
    """What the label reads on a pick: the project's pattern on the clip's project day."""
    return proj.label_for(K.get(pick["source"]))


@contextmanager
def cutting(clip):
    """Keep the filename readable even when the decoder reports only an escaped URL or no path at all."""
    try:
        yield
    except Exception as e:
        # Leave room for the name in the 2,000-character job message, including during a full export.
        raise RuntimeError(f"Could not cut {Path(clip.path).name}.\n{str(e)[-1500:]}") from e


def render_segment(pick: dict, label: str, fmt, progress=None) -> Path:
    clip = get_clip(pick["source"])
    size, q = fmt.size, fmt.quality
    out = C.SEGMENT_DIR / f"{segment_key(pick, label, clip, fmt)}.mov"
    if out.exists():
        if progress:
            progress(pick["frames"])
        return out
    n = pick["frames"]
    start = pick["inFrame"] / C.FPS
    dec_w, dec_h = decoded_size(clip, None)
    chain, uw, uh = upright_chain(clip, dec_w, dec_h)
    lbl = label_overlay(label, fmt.label, size)   # None: no label, and then no overlay input at all
    with cutting(clip):
        src = Path(clip.file)
    nsamp = n * C.SAMPLES_PER_FRAME
    ff = [C.FFMPEG, "-v", "error", "-y", "-progress", "pipe:1", "-nostats", *raw_input_args(dec_w, dec_h)]
    if lbl:
        lbl_png, lx, ly = lbl
        ff += ["-i", str(lbl_png)]
    ai = 2 if lbl else 1
    if clip.audio_index is not None:
        ff += ["-ss", f"{start:.6f}", "-t", f"{n / C.FPS + 0.5:.6f}", "-i", str(src)]
        a_in = f"[{ai}:{clip.audio_index}]"
    else:
        ff += ["-f", "lavfi", "-i", "anullsrc=r=48000:cl=stereo"]
        a_in = f"[{ai}:a]"
    gain = pick_gain(pick) if clip.audio_index is not None else 0
    # per-pick level: volume, then (for boosts) a lookahead limiter with delay compensation so it cannot clip
    level = ""
    if gain:
        level = f"volume={gain:+.1f}dB,"
        if gain > 0:
            level += "alimiter=limit=0.89:level=false:latency=true,"
    video = (f"{frame_graph(chain, uw, uh, pick, fmt, '[base]')};[1:v]{OVERLAY_TO_YUV}[lbl];[base][lbl]overlay={lx}:{ly}:format=yuv420,format=yuv420p[v];"
             if lbl else f"{frame_graph(chain, uw, uh, pick, fmt, '[v]')};")
    fc = (f"{video}{a_in}aresample=48000,{level}aformat=sample_fmts=s16:sample_rates=48000:channel_layouts=stereo,"
          f"apad,atrim=end_sample={nsamp},asetpts=N/SR/TB[a]")
    tmp = C.TMP_DIR / f"{out.stem}.{threading.get_ident()}.tmp.mov"
    ff += ["-filter_complex", fc, "-map", "[v]", "-map", "[a]", "-frames:v", str(n), "-r", str(C.FPS),
           *vcodec(q), "-c:a", "pcm_s16le", "-video_track_timescale", "30000", str(C.assert_not_source(tmp))]
    with cutting(clip):
        run_pipe(osadav_cmd(clip, start=f"{start:.6f}", frames=n, smooth=1 if is_smooth(pick, clip, fmt) else None), ff, progress=progress)
        cnt = probe_frames(tmp)
        if cnt != n:
            raise RuntimeError(f"segment has {cnt} frames, expected {n}")
    tmp.replace(out)
    return out


@contextmanager
def concat_input(segments: list[Path]):
    """Keep folder names out of ffmpeg's line-based concat format. Only generated cut names go in it."""
    with tempfile.NamedTemporaryFile("w", dir=C.managed(C.SEGMENT_DIR), suffix=".ffconcat") as listing:
        for cut in segments:
            if cut.parent != C.SEGMENT_DIR or not re.fullmatch(r"(?:lc_)?[0-9a-f]{20}\.mov", cut.name) or cut.is_symlink():
                raise ValueError(f"Unexpected cut file: {cut}")
            listing.write(f"file {cut.name}\n")
        listing.flush()
        yield ["-f", "concat", "-safe", "1", "-i", listing.name]


def month_key(proj, picks: list[dict]) -> str:
    """What a month render is made of: its picks' cut segments, in order. Same key = same video."""
    fmt = proj.fmt
    return _month_key(fmt.quality, [segment_key(p, pick_label(proj, p), get_clip(p["source"]), fmt) for p in picks])


def _month_key(q: int, segment_keys: list[str]) -> str:
    return hashlib.sha1(json.dumps([render_version(q), segment_keys]).encode()).hexdigest()[:20]


def month_file(proj, month: str) -> Path:
    """Where the project keeps a month's render (its sidecar is the same name with .json)."""
    return proj.renders_dir / f"{month}.mp4"


def month_render_state(proj, month: str, picks: list[dict] | None = None) -> dict:
    """Is there a rendered month file, and was it made from the picks exactly as they are now?
    (picks = the month's available picks; a file rendered before this was tracked counts as changed.)"""
    out = month_file(proj, month)
    if not out.exists():
        return {"exists": False, "mtime": None, "current": False, "frames": 0}
    current, frames = False, 0
    try:
        side = json.loads(out.with_suffix(".json").read_text())
        frames = int(side.get("frames") or 0)
        if picks is None:
            picks = split_picks(proj, month, E.load(proj, month)["picks"])[0]
        current = bool(picks) and side.get("key") == month_key(proj, picks)
    except Exception:
        pass
    return {"exists": True, "mtime": out.stat().st_mtime, "current": current, "frames": frames}


def probe_frames(path: Path) -> int:
    r = subprocess.run([C.FFPROBE, "-v", "error", "-select_streams", "v:0", "-count_packets", "-show_entries",
                        "stream=nb_read_packets", "-of", "csv=p=0", str(path)], capture_output=True, text=True)
    return int(r.stdout.strip() or 0)


class RenderJob:
    def __init__(self, proj, month: str, edits_file: Path | None = None, out: Path | None = None, jobs: int = JOBS):
        self.proj = proj   # held for the life of the job: it runs on its own thread, after the request that started it
        self.month = month
        self.edits_file = edits_file
        self.custom_output = out is not None
        self.out = Path(out) if out else month_file(proj, month)
        self.jobs = jobs
        self.state = "queued"
        self.message = ""
        self.frames_done = 0
        self.frames_total = 0
        self.segments_done = 0
        self.segments_total = 0
        self.started = time.time()
        self.finished = None
        self.skipped = []   # picks set aside because their clip isn't shown in the month: [{id, source, why}]
        self.lock = threading.Lock()

    def status(self) -> dict:
        with self.lock:
            return {"month": self.month, "state": self.state, "message": self.message,
                    "framesDone": self.frames_done, "framesTotal": self.frames_total,
                    "segmentsDone": self.segments_done, "segmentsTotal": self.segments_total,
                    "progress": (self.frames_done / self.frames_total) if self.frames_total else 0, "skipped": self.skipped,
                    "output": str(self.out), "elapsed": round((self.finished or time.time()) - self.started, 1)}

    def run(self, quiet: bool = False):
        try:
            self._run()
        except Exception as e:
            with self.lock:
                self.state, self.message = "error", str(e)[-2000:]
                self.finished = time.time()
            if not quiet:
                raise

    def _run(self):
        if not E.MONTH_RE.fullmatch(self.month):
            raise ValueError("bad month")
        if self.custom_output and os.path.lexists(self.out):
            raise ValueError(f"Choose a new output file. {self.out} already exists.")
        out = C.assert_not_source(self.out)
        doc = E.load(self.proj, self.month, self.edits_file)
        fmt = self.proj.fmt   # the whole month in one format: the job keeps the project as it was when it started
        # a pick whose file is missing, or whose clip is now dated in another month or outside the range, stays in
        # the edit list but is not rendered. Which clips the editor shows (video.show) is no reason: a picked clip
        # always renders
        picks, skipped = split_picks(self.proj, self.month, doc["picks"])
        with self.lock:
            self.skipped = skipped
        if not picks:
            if not skipped:
                raise RuntimeError("no picks in edit list")
            raise RuntimeError(f"none of the {len(skipped)} picks has its clip available (first clip: {skipped[0]['source']})")
        labels = [pick_label(self.proj, p) for p in picks]
        for text in set(labels):   # drawn once here, not by the first few cuts at the same time
            label_overlay(text, fmt.label, fmt.size)
        with self.lock:
            self.state = "rendering"
            self.frames_total = sum(p["frames"] for p in picks) + 1
            self.segments_total = len(picks)
            self.message = f"Cutting {len(picks)} clips"
        per = {}

        def run_one(i_p):
            i, p = i_p

            def prog(f, i=i):
                with self.lock:
                    per[i] = f
                    self.frames_done = sum(per.values())
            seg = render_segment(p, labels[i], fmt, prog)
            with self.lock:
                per[i] = p["frames"]
                self.frames_done = sum(per.values())
                self.segments_done += 1
            return seg

        with ThreadPoolExecutor(max_workers=self.jobs) as ex:
            segs = list(ex.map(run_one, enumerate(picks)))
        with self.lock:
            self.message = "Joining clips and encoding audio"
        out.parent.mkdir(parents=True, exist_ok=True)
        tmp = out.with_name(f".{uuid.uuid4().hex}.tmp.mp4")
        with concat_input(segs) as inputs:
            cmd = [C.FFMPEG, "-v", "error", "-y", *inputs,
                   "-map", "0:v:0", "-map", "0:a:0", "-c:v", "copy", "-c:a", "aac", "-b:a", "256k", "-ar", "48000",
                   "-ac", "2", "-tag:v", "hvc1", "-movflags", "+faststart", "-video_track_timescale", "30000",
                   "-metadata", f"title=OSAD {self.month}", str(tmp)]
            r = subprocess.run(cmd, capture_output=True, text=True)
        if r.returncode != 0:
            raise RuntimeError("concat failed: " + r.stderr[-1500:])
        tracked = self.edits_file is None and out == month_file(self.proj, self.month)
        side = out.with_suffix(".json")
        if tracked:
            side.unlink(missing_ok=True)   # never an old key next to a new file
        if self.custom_output:
            # Claim the name exclusively, even if a file appeared while encoding.
            try:
                with out.open("xb"):
                    pass
                tmp.replace(out)
            finally:
                tmp.unlink(missing_ok=True)
        else:
            tmp.replace(out)
        # The key is made from the cuts that are in the file (a cut is named by its key), not worked out again from the
        # catalog: a date corrected while the month rendered changes a per-day label, and the file must then count as changed.
        if tracked:   # lets the year editor tell whether this file still matches the picks
            stmp = side.with_name(f".{side.name}.{threading.get_ident()}.tmp")
            stmp.write_text(json.dumps({"key": _month_key(fmt.quality, [s.stem for s in segs]), "frames": sum(p["frames"] for p in picks)}))
            stmp.replace(side)
        with self.lock:
            self.frames_done = self.frames_total
            n, frames = len(picks), sum(p["frames"] for p in picks)
            self.state, self.message = "done", f"Rendered {n} clip{'s' if n != 1 else ''}, {frames} frame{'s' if frames != 1 else ''}" + (
                f" · {len(skipped)} pick{'s' * (len(skipped) != 1)} skipped (clip not available)" if skipped else "")
            self.finished = time.time()


def main(argv=None):
    ap = argparse.ArgumentParser(prog="render", description="Render an OSAD month edit list to 4K video at the project aspect.")
    ap.add_argument("month", help="e.g. 2026-01")
    ap.add_argument("--project", help="project id (default: the one opened last, or the only one)")
    ap.add_argument("--data", type=Path, help="data folder (default: OSAD_DATA, else the one the app was pointed at)")
    ap.add_argument("--edits", type=Path, help="edit list (default: the project's edits/<month>.json)")
    ap.add_argument("--out", type=Path, help="output (default: the project's renders/<month>.mp4)")
    ap.add_argument("--jobs", type=int, default=JOBS)
    a = ap.parse_args(argv)
    if a.data:
        C.use_data(a.data)
    if not C.ready():
        print("no data folder" + (f" at {C.DATA}" if C.DATA else "") + f": pass --data FOLDER, or set {C.short(C.POINTER)}", file=sys.stderr)
        return 2
    C.make_dirs()
    fd = os.open(C.managed(C.PROJECTS_DIR), os.O_RDONLY | os.O_DIRECTORY)
    try:
        fcntl.flock(fd, fcntl.LOCK_SH)
        return _render_cli(a)
    finally:
        os.close(fd)


def _render_cli(a):
    good, bad = P.scan()
    projects = {p.id: p for p in good}
    broken = {b["id"]: b["error"] for b in bad}
    last = P.last_project()
    pid = (a.project or (last if last in projects or last in broken else None)
           or (next(iter(projects)) if len(projects) == 1 and not broken else next(iter(broken)) if not projects and len(broken) == 1 else None))
    if pid in broken:
        print(f"project {pid!r} has an invalid project.json: {broken[pid]}", file=sys.stderr)
        return 2
    if pid not in projects:
        print(f"no project {pid!r}" if pid else "which project? pass --project", f"(there are: {', '.join(projects) or 'none'})", file=sys.stderr)
        return 2
    projects[pid].make_dirs()
    job = RenderJob(projects[pid], a.month, a.edits.expanduser() if a.edits else None, a.out.expanduser() if a.out else None, a.jobs)
    t = threading.Thread(target=job.run, kwargs={"quiet": True}, daemon=True)
    t.start()
    last = None
    while t.is_alive():
        s = job.status()
        line = f"\r{s['state']:9s} {s['segmentsDone']}/{s['segmentsTotal']} clips  {100 * s['progress']:5.1f}%  {s['message'][:60]}"
        if line != last:
            sys.stderr.write(line.ljust(100))
            sys.stderr.flush()
            last = line
        time.sleep(0.5)
    s = job.status()
    sys.stderr.write("\n")
    if s["state"] != "done":
        print("render failed:", s["message"], file=sys.stderr)
        return 1
    print(f"{s['output']}  ({s['message']}, {s['elapsed']} s)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
