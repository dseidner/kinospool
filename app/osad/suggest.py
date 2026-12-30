"""Pick suggestions: opt-in per month of a project, analysed in the background by `osadav suggest`.

The Swift side writes raw per-sample features (faces with head angle, saliency,
aesthetics, motion, audio RMS, Live Photo key time) to cache/suggest/. Scoring is
done here on every request, so it can be tuned without re-analysing clips.
"""
from __future__ import annotations
import heapq, itertools, json, math, statistics as st, subprocess, threading
from pathlib import Path

from . import config as C
from .library import Clip, get_clip

FEATURES_VERSION = 1
WIN = C.DEFAULT_FRAMES     # suggestions are 1-second windows

# score weights (z-scores within the clip, except face which is 0..1)
W_AES, W_FACE, W_AUDIO, W_MOTION, W_SHAKE = 0.45, 2.5, 0.15, 0.10, 0.10


# ---------------------------------------------------------------- cache + opt-in
def features_path(clip: Clip) -> Path:
    return C.SUGGEST_DIR / f"{clip.cache_stem}.v{FEATURES_VERSION}.json"


def load_features(clip: Clip) -> dict | None:
    p = features_path(clip)
    if not p.exists():
        return None
    try:
        return json.loads(p.read_text())
    except Exception:
        return None


_optin_lock = threading.Lock()


def opted_in(proj) -> set[str]:
    """The months of this project whose suggestions are switched on."""
    try:
        return set(json.loads(proj.optin_file.read_text()))
    except Exception:
        return set()


def set_opt_in(proj, month: str, on: bool):
    with _optin_lock:
        s = opted_in(proj)
        (s.add if on else s.discard)(month)
        f = proj.optin_file
        f.parent.mkdir(parents=True, exist_ok=True)
        tmp = f.with_name(f".{f.name}.{threading.get_ident()}.tmp")
        tmp.write_text(json.dumps(sorted(s)))
        tmp.replace(f)


def analyse(clip: Clip) -> dict:
    out = subprocess.run([str(C.OSADAV), "suggest", clip.path],
                         capture_output=True, text=True, timeout=900)
    if out.returncode != 0:
        raise RuntimeError(out.stderr.strip()[-400:] or "osadav suggest failed")
    d = json.loads(out.stdout)
    p = C.assert_not_source(features_path(clip))
    tmp = p.with_name(f".{p.name}.{threading.get_ident()}.tmp")
    tmp.write_text(json.dumps(d))
    tmp.replace(p)
    return d


# ---------------------------------------------------------------- scoring
def _z(vals: list[float]) -> list[float]:
    if len(vals) < 2:
        return [0.0] * len(vals)
    m, s = st.mean(vals), st.pstdev(vals)
    return [(v - m) / s if s > 1e-9 else 0.0 for v in vals]


def _pct(vals: list[float], v: float) -> int:
    """Percentile of v among vals (0-100)."""
    if len(vals) < 2:
        return 50
    return round(100 * sum(1 for x in vals if x < v) / (len(vals) - 1))


def _toward(b: dict) -> float:
    """1 = face toward the camera, 0 = looking down/up or turned fully away.
    A three-quarter view (yaw up to ~20°) costs nothing; head tilted down (the
    top-of-head shots) is what usually makes a second unusable, so pitch weighs more."""
    yaw, pitch = abs(b.get("yaw") or 0), abs(b.get("pitch") or 0)
    return max(0.0, 1 - max(0.0, yaw - 0.35) / 0.7 - pitch / 0.6)


def _face_score(samples: list[dict]) -> tuple[float, dict | None]:
    best, bb = 0.0, None
    for s in samples:
        for b in s["faces"]:
            v = b["q"] * min(1.0, b["w"] * 6) * (0.2 + 0.8 * _toward(b))
            if v > best:
                best, bb = v, b
    return best, bb


def _crop(clip: Clip, samples: list[dict], aspect: float) -> tuple[dict, str]:
    """Place the aspect's window over faces (else salient regions), on whichever axis is cropped."""
    uw, uh = clip.upright_w, clip.upright_h
    horizontal = uw / uh > aspect
    axis = "x" if horizontal else "y"
    extent = uw if horizontal else uh
    win = uh * aspect if horizontal else uw / aspect
    if extent - win <= 1:
        return {"x": 0.5, "y": 0.5, "zoom": 1.0}, "full frame (matches output aspect)"
    pts, what = [], "salient area"
    if any(s["faces"] for s in samples):
        what = "face" if max(len(s["faces"]) for s in samples) == 1 else "faces"
        for s in samples:
            pts += [(b[axis], b["w"] * b["h"] * (0.5 + b["q"])) for b in s["faces"]]
    else:
        for s in samples:
            pts += [(b[axis], b["w"] * b["h"] * b["q"]) for b in s["salient"]]
    if not pts or sum(w for _, w in pts) <= 0:
        return {"x": 0.5, "y": 0.5, "zoom": 1.0}, "centred (nothing stood out)"
    center = sum(x * w for x, w in pts) / sum(w for _, w in pts)
    # Vision uses full upright frames with top-left coordinates. Map into the clean aperture.
    fw, fh = clip.stored_w, clip.stored_h
    if abs(clip.rotation) % 180 == 90:
        fw, fh = fh, fw
    full = (fw if horizontal else fh) if clip.clap else extent
    center_px = center * full - (full - extent) / 2
    pos = max(0.0, min(1.0, (center_px - win / 2) / (extent - win)))
    crop = {"x": 0.5, "y": 0.5, "zoom": 1.0}
    crop[axis] = round(pos, 4)
    return crop, f"centred on the {what}"


def _max_in(clip: Clip, d: dict) -> int:
    return max(0, int(math.floor(min(clip.duration, d.get("duration") or clip.duration) * C.FPS + 1e-6)) - WIN)


def score_clip(clip: Clip, d: dict, aspect: float) -> list[dict]:
    samples = d.get("samples") or []
    if not samples:
        return []
    every = d.get("every") or 0.2
    per = max(1, round(1 / every))                 # samples per 1-s window
    rms = d.get("audioRms") or []
    max_in = _max_in(clip, d)

    def window(t0: float) -> list[dict]:
        return [s for s in samples if t0 - 1e-3 <= s["t"] < t0 + 1.0 - 1e-3] or [min(samples, key=lambda s: abs(s["t"] - t0))]

    def utility(w):
        return sum(1 for s in w if s.get("utility")) > len(w) / 2

    # Live Photos: the key photo is the moment you meant. Start the second there.
    if clip.live and d.get("stillTime") is not None:
        key = d["stillTime"]
        f = max(0, min(round(key * C.FPS), max_in))
        w = window(f / C.FPS)
        crop, why_crop = _crop(clip, w, aspect)
        face, fb = _face_score(w)
        aes = st.mean([s["aes"] for s in w if s.get("aes") is not None] or [0])
        reasons = [f"Live Photo key photo at {key:.2f}s, the moment you took the photo"
                   + ("" if f == round(key * C.FPS) else f" (moved to {f / C.FPS:.2f}s so the whole second fits)")]
        if fb:
            reasons.append(f"Face {'looking at the camera' if _toward(fb) > 0.6 else 'in frame'} (capture quality {fb['q']:.2f})")
        reasons.append(f"Crop {why_crop}")
        return [{"rank": 1, "inFrame": f, "frames": WIN, "crop": crop, "kind": "live", "reasons": reasons,
                 "scores": {"aesthetics": round(aes, 2), "face": round(face, 2), "utility": utility(w)}}]

    rows = []
    for i, s0 in enumerate(samples):
        f = round(s0["t"] * C.FPS)
        if f > max_in:
            break
        w = samples[i:i + per]
        aes_v = [s["aes"] for s in w if s.get("aes") is not None]
        mot = [s["motion"] for s in w]
        face, fb = _face_score(w)
        a = rms[f:f + WIN]
        rows.append({"i": i, "inFrame": f, "aes": st.mean(aes_v) if aes_v else 0.0, "face": face, "fb": fb,
                     "motion": st.mean(mot[1:] or mot), "shake": st.pstdev(mot) if len(mot) > 1 else 0.0,
                     "audio": st.mean(a) if a else 0.0,
                     "utility": utility(w)})
    if not rows:
        return []
    cols = {k: [r[k] for r in rows] for k in ("aes", "face", "motion", "shake", "audio")}
    zs = {k: _z(cols[k]) for k in ("aes", "motion", "shake", "audio")}
    edge = max(6, round(0.3 * C.FPS))
    for j, r in enumerate(rows):
        r["parts"] = {"aes": W_AES * zs["aes"][j], "face": W_FACE * r["face"], "audio": W_AUDIO * zs["audio"][j],
                      "motion": W_MOTION * zs["motion"][j], "shake": -W_SHAKE * zs["shake"][j]}
        pen = 1.0 if (r["inFrame"] < edge and max_in > 2 * edge) or (r["inFrame"] > max_in - edge and max_in > 2 * edge) else 0.0
        r["score"] = sum(r["parts"].values()) - pen

    want = 1 if clip.duration < 5 else 2 if clip.duration < 20 else 3
    gap = 2 * C.FPS if clip.duration >= 8 else WIN
    picks = []
    for r in sorted(rows, key=lambda r: -r["score"]):
        if all(abs(r["inFrame"] - p["inFrame"]) >= gap for p in picks):
            picks.append(r)
        if len(picks) == want:
            break

    out = []
    for n, r in enumerate(picks, 1):
        w = samples[r["i"]:r["i"] + per]
        crop, why_crop = _crop(clip, w, aspect)
        out.append({"rank": n, "inFrame": r["inFrame"], "frames": WIN, "crop": crop, "kind": "scored",
                    "reasons": _reasons(r, cols, rows, why_crop, clip, aspect),
                    "scores": {
                        "overall": round(r["score"], 2), "utility": r["utility"],
                        "aesthetics": round(r["aes"], 2), "aestheticsPct": _pct(cols["aes"], r["aes"]),
                        "face": round(r["face"], 2),
                        "lookingAtCamera": round(_toward(r["fb"]), 2) if r["fb"] else None,
                        "motion": round(r["motion"], 3), "motionPct": _pct(cols["motion"], r["motion"]),
                        "steadiness": 100 - _pct(cols["shake"], r["shake"]),
                        "audio": round(r["audio"], 3), "audioPct": _pct(cols["audio"], r["audio"]),
                        "rankInClip": sorted(rows, key=lambda x: -x["score"]).index(r) + 1, "windows": len(rows)}})
    return out


def _reasons(r: dict, cols: dict, rows: list[dict], why_crop: str, clip: Clip, aspect: float) -> list[str]:
    """Plain-English 'why', strongest contributions first."""
    items = []
    fb = r["fb"]
    if fb:
        t = _toward(fb)
        look = "facing the camera" if t > 0.6 else "three-quarter view" if t > 0.3 else "looking down or away"
        items.append((r["parts"]["face"], f"Clear face, {look} (capture quality {fb['q']:.2f})"))
    else:
        items.append((-0.5, "No face found in this second"))
    ap = _pct(cols["aes"], r["aes"])
    if ap >= 60:
        items.append((r["parts"]["aes"], f"Looks good: aesthetics score {r['aes']:.2f}, "
                      + ("the best-looking second in this clip" if ap >= 99 else f"better than {ap}% of this clip")))
    elif ap <= 30:
        items.append((r["parts"]["aes"], f"Aesthetics is below par for this clip ({r['aes']:.2f}), picked for other reasons"))
    up = _pct(cols["audio"], r["audio"])
    if up >= 75:
        items.append((r["parts"]["audio"], "Loudest moment in the clip (talking, laughing?)" if up >= 99
                      else f"Sound peaks here (louder than {up}% of the clip: talking, laughing?)"))
    mp = _pct(cols["motion"], r["motion"])
    if mp >= 75:
        items.append((r["parts"]["motion"], "Lots happening on screen"))
    elif mp <= 20:
        items.append((r["parts"]["motion"], "Very still moment"))
    sp = 100 - _pct(cols["shake"], r["shake"])
    if sp >= 70:
        items.append((r["parts"]["shake"] + 0.01, "Steady camera through the whole second"))
    elif sp <= 20:
        items.append((r["parts"]["shake"], "A bit shaky"))
    if r["utility"]:
        items.append((-0.1, "Vision thinks this frame looks like a utility shot (screenshot/document-like)"))
    items.sort(key=lambda x: -x[0])
    out = [t for _, t in items[:4]]
    if abs(clip.upright_w / clip.upright_h - aspect) > 0.01:
        out.append(f"Crop {why_crop}")
    return out


_scored: dict[tuple[str, float], tuple[int, list[dict]]] = {}   # (features file, aspect) -> (mtime_ns, suggestions)


def suggestions_for(proj, name: str) -> list[dict] | None:
    """Scored suggestions for a clip, or None if it has not been analysed. Results are kept in
    memory per features file (the month view and the 2 s progress poll ask for every clip of
    the month; re-reading and re-scoring them all cost ~0.3-0.5 s a time). Weights are module
    constants, so restarting the server re-scores with new weights."""
    try:
        clip = get_clip(name)
    except KeyError:
        return None
    p = features_path(clip)
    try:
        mt = p.stat().st_mtime_ns
    except OSError:
        return None
    w, h = proj.out_size()
    aspect = w / h
    key = (str(p), aspect)
    hit = _scored.get(key)
    if hit and hit[0] == mt:
        return hit[1]
    d = load_features(clip)
    if d is None:
        return None
    try:
        out = score_clip(clip, d, aspect)
    except Exception as e:   # never break the month view over a scoring bug
        return [{"error": str(e)[:200]}]
    _scored[key] = (mt, out)
    return out


# ---------------------------------------------------------------- background queue
class SuggestQueue:
    """Analyses one opted-in month at a time; 2 workers (Vision mostly runs on the GPU/ANE).
    A batch is one month of one project: batches are keyed by (project id, month)."""

    def __init__(self, workers: int = 2):
        self.heap: list = []
        self.cv = threading.Condition()
        self.counter = itertools.count()
        self.queued: set[str] = set()
        self.active: set[str] = set()
        self.failed: dict[str, str] = {}
        self.batches: dict[tuple[str, str], list[str]] = {}
        for _ in range(workers):
            threading.Thread(target=self._worker, daemon=True).start()

    def submit_month(self, pid: str, month: str, names: list[str], priority: int = 10, *, retry: bool = False):
        todo = []
        for n in names:
            try:
                if not features_path(get_clip(n)).exists():
                    todo.append(n)
            except KeyError:
                continue
        with self.cv:
            previous = set(self.batches.get((pid, month), []))
            self.batches[(pid, month)] = list(names)
            todo_set = set(todo)
            for n in names:
                if n not in todo_set and n not in self.active:
                    self.failed.pop(n, None)
            for n in todo:
                if n in self.queued or n in self.active:
                    continue
                if n in self.failed and n in previous and not retry:
                    continue   # a progress poll must let the batch finish even if a clip cannot be analysed
                self.failed.pop(n, None)
                self.queued.add(n)
                heapq.heappush(self.heap, (priority, next(self.counter), n))
            self.cv.notify_all()

    def cancel_month(self, pid: str, month: str):
        with self.cv:
            names = set(self.batches.pop((pid, month), []))
            # clips are shared between projects: keep the ones another opted-in batch still waits for
            drop = names - {n for b in self.batches.values() for n in b}
            self.heap = [x for x in self.heap if x[2] not in drop]
            heapq.heapify(self.heap)
            self.queued -= drop

    def status(self, pid: str, month: str) -> dict:
        with self.cv:
            raw = self.batches.get((pid, month))
            if raw is None:
                return {"running": False, "total": 0, "done": 0, "active": [], "failed": {}}
            names = list(raw)
            name_set = set(names)
            active = sorted(n for n in self.active if n in name_set)
            failed = {n: e for n, e in self.failed.items() if n in name_set}
        done = 0
        for n in names:
            try:
                if features_path(get_clip(n)).exists() or n in failed:
                    done += 1
            except KeyError:
                done += 1
        return {"running": done < len(names), "total": len(names), "done": done, "active": active, "failed": failed}

    def _worker(self):
        while True:
            with self.cv:
                while not self.heap:
                    self.cv.wait()
                _, _, name = heapq.heappop(self.heap)
                if name not in self.queued:
                    continue
                self.queued.discard(name)
                self.active.add(name)
            err = None
            try:
                analyse(get_clip(name))
            except Exception as e:
                err = str(e)[-400:]
            finally:
                with self.cv:
                    if err is None:
                        self.failed.pop(name, None)
                    else:
                        self.failed[name] = err
                    self.active.discard(name)
