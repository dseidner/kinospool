"""Per-month JSON edit lists: load, normalise, atomic save with rolling history.

The lists belong to a project (project.py), which every function that touches a file takes as its first argument."""
from __future__ import annotations
import hashlib, json, math, os, re, tempfile, threading, time, uuid
from datetime import datetime
from pathlib import Path

from . import catalog as K
from . import config as C
from . import project as P
from . import transaction as TX

MONTH_RE = re.compile(r"^\d{4}-(0[1-9]|1[0-2])$")
HISTORY_KEEP = 12
HISTORY_MIN_INTERVAL = 90  # seconds between history snapshots of the same file
FORMAT = "osad-edit-list/2"   # /2: a pick may have "fit". A /1 file is the same without it and loads unchanged
GAIN_MAX = 24.0            # per-pick audio gain is clamped to ±24 dB
# One lock for the catalog and the edit lists (the catalog's RLock): an edit-list save and an override change or
# scan that moves picks between months can't interleave, and there is no second lock to take in the wrong order.
_lock = K._lock


def edits_path(proj, month: str) -> Path:
    if not MONTH_RE.match(month):
        raise ValueError("bad month")
    return proj.edits_dir / f"{month}.json"


def empty(month: str) -> dict:
    return {"month": month, "format": FORMAT, "fps": C.FPS, "customOrder": False, "picks": [], "hidden": []}


def load(proj, month: str, path: Path | None = None) -> dict:
    p = Path(path) if path else edits_path(proj, month)
    with _lock:
        if not p.exists():
            return empty(month)
        return normalise(json.loads(p.read_text()), month)


def file_revision(path: Path) -> str:
    # Hash the file, not the view. Catalog sorting, generated legacy ids, filtering
    # and the split into visible and set-aside picks can all change on a read.
    return hashlib.sha256(path.read_bytes() if path.exists() else b"").hexdigest()


def _revision(proj, month: str) -> str:
    return file_revision(edits_path(proj, month))


def read_version(proj, month: str) -> tuple[dict, str]:
    with _lock:
        return load(proj, month), _revision(proj, month)


def check_write(proj, month: str, doc: dict) -> dict:
    """Did an unacknowledged PUT land? Compare the entire normalized submission,
    even if this tab has made more changes since. Never advance past other edits."""
    with _lock:
        current, revision = read_version(proj, month)
        candidate = normalise(doc, month)
        _drop_moved(proj, candidate, month)
        return {"matched": current == candidate, "revision": revision}


def save_version(proj, month: str, doc: dict) -> dict | None:
    with _lock:
        if "revision" in doc and doc["revision"] != _revision(proj, month):
            return None
        saved = _save(proj, month, doc, None)
        return {**saved, "revision": _revision(proj, month)}


def _num(v, default, lo=None, hi=None):
    try:
        v = float(v)
        if not math.isfinite(v):
            v = default
    except (TypeError, ValueError, OverflowError):
        v = default
    if lo is not None:
        v = max(lo, v)
    if hi is not None:
        v = min(hi, v)
    return v


def normalise(doc: dict, month: str) -> dict:
    out = empty(month)
    out["customOrder"] = bool(doc.get("customOrder", False))
    # clips trashed from this month's timeline (source files are never touched)
    out["hidden"] = sorted({str(n) for n in doc.get("hidden", []) if isinstance(n, str) and n and "/" not in n})
    picks = []
    for i, p in enumerate(doc.get("picks", [])):
        src = str(p.get("source", ""))
        if not src or "/" in src:
            continue
        if "inFrame" in p:
            in_frame = int(round(_num(p["inFrame"], 0, 0)))
        else:
            in_frame = int(round(_num(p.get("in", 0), 0, 0) * C.FPS))
        crop = p.get("crop") or {}
        gain = round(_num(p.get("gain", 0), 0, -GAIN_MAX, GAIN_MAX), 1)
        picks.append({
            "id": str(p.get("id") or "p_" + uuid.uuid4().hex[:8]),
            "source": src,
            "in": round(in_frame / C.FPS, 4),
            "inFrame": in_frame,
            "frames": int(round(_num(p.get("frames", C.DEFAULT_FRAMES), C.DEFAULT_FRAMES, 1, 300))),
            "crop": {"x": round(_num(crop.get("x", 0.5), 0.5, 0, 1), 4),
                     "y": round(_num(crop.get("y", 0.5), 0.5, 0, 1), 4),
                     "zoom": round(_num(crop.get("zoom", 1.0), 1.0, 1, 3), 4)},
            "order": _num(p.get("order", i + 1), i + 1),
            "note": str(p.get("note", ""))[:500],
        })
        if p.get("draft") is True:   # waiting for review, rendered like any pick
            picks[-1]["draft"] = True
        if gain:   # audio gain in dB; only stored when non-zero, so older files round-trip unchanged
            picks[-1]["gain"] = gain
        if p.get("fit") == "fit":   # the whole frame, scaled to fit inside the output; absent = cropped. The crop is kept
            picks[-1]["fit"] = "fit"
        if p.get("smooth") == "off":   # this Live Photo is left as filmed though the project smooths them; absent = as the project says
            picks[-1]["smooth"] = "off"
    if out["customOrder"]:
        picks.sort(key=lambda p: p["order"])
    else:
        picks.sort(key=lambda p: (K.sort_key(p["source"]), p["inFrame"]))   # filming date + time, from the catalog
    for i, p in enumerate(picks):
        p["order"] = i + 1
    out["picks"] = picks
    return out


def _tmp(p: Path) -> Path:
    return p.with_name(f".{p.name}.{os.getpid()}.{threading.get_ident()}.tmp")


def _drop_moved(proj, doc: dict, month: str) -> None:
    """A stale copy (e.g. a browser that had the month open while a scan or override moved a clip to another
    month) must not put back picks or a removed entry that now live in that clip's new month's list."""
    away = {}
    for n in {p["source"] for p in doc["picks"]} | set(doc["hidden"]):
        e = K.get(n)
        m = proj.month_of(e) if e else month
        if m != month and MONTH_RE.match(m):
            away.setdefault(m, set()).add(n)
    for m, names in away.items():
        other = load(proj, m)
        ids = {p["id"] for p in other["picks"] if p["source"] in names}
        doc["picks"] = [p for p in doc["picks"] if p["id"] not in ids]
        doc["hidden"] = [n for n in doc["hidden"] if n not in names or n not in other["hidden"]]


def save(proj, month: str, doc: dict, path: Path | None = None) -> dict:
    with _lock:
        return _save(proj, month, doc, path)


def snapshot(proj, path, *, force=False, preserve=None):
    """Publish a complete backup on a new inode. Never follow a pre-existing snapshot."""
    if not path.exists():
        return
    hist = C.managed(proj.history_dir)
    hist.mkdir(parents=True, exist_ok=True)
    def owned(candidate):
        stamp = candidate.name[len(path.stem) + 1:-5]
        return (re.fullmatch(r"[0-9]{8}-[0-9]{6}(-[0-9]{6})?", stamp)
                and not candidate.is_symlink() and candidate.is_file() and candidate.stat().st_nlink == 1)

    snaps = sorted(f for f in hist.glob(path.stem + ".*.json") if owned(f))
    if not force and snaps and time.time() - snaps[-1].lstat().st_mtime <= HISTORY_MIN_INTERVAL:
        return
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S-%f")
    with tempfile.NamedTemporaryFile(dir=hist, delete=False) as f:
        tmp = Path(f.name)
        try:
            f.write(path.read_bytes())
            f.flush()
            os.fsync(f.fileno())
            tmp.replace(hist / f"{path.stem}.{stamp}.json")
        finally:
            tmp.unlink(missing_ok=True)
    # A restore may still fail before its save reaches us. Keep the requested version too.
    removable = [old for old in snaps if old != preserve]
    for old in removable[:max(0, len(snaps) + 1 - HISTORY_KEEP)]:
        old.unlink()


def _save(proj, month: str, doc: dict, path: Path | None) -> dict:
    doc = normalise(doc, month)
    if not path:
        _drop_moved(proj, doc, month)
    doc["updated"] = datetime.now().isoformat(timespec="seconds")
    p = C.assert_not_source(Path(path) if path else edits_path(proj, month))
    p.parent.mkdir(parents=True, exist_ok=True)
    snapshot(proj, p)
    tmp = _tmp(p)
    with open(tmp, "w") as f:
        json.dump(doc, f, indent=2)
        f.write("\n")
        f.flush()
        os.fsync(f.fileno())
    os.replace(tmp, p)
    return doc


def move_months(projects, before: dict[str, dict[str, str]]) -> list[dict]:
    """before = {project id: {clip id: its month in that project before a catalog change}} (the change is already
    made, with the lock held). In every project, every clip whose month is now different takes its picks and its
    removed entry from the old month's edit list to the new one's.
    The caller includes the catalog or project in the same transaction.
    Return [{project, id, from, to, picks, hidden}]."""
    docs, todo, moved = {}, {}, []
    with _lock:
        for proj in projects:
            for i, a in before.get(proj.id, {}).items():
                e = K.get(i)
                b = proj.month_of(e) if e else a
                if a == b:
                    continue
                fa, fb = edits_path(proj, a), edits_path(proj, b)
                if fa not in docs:
                    docs[fa] = load(proj, a)
                src = docs[fa]
                ps = [p for p in src["picks"] if p["source"] == i]
                hid = i in src["hidden"]
                if ps or hid:
                    if fb not in docs:
                        docs[fb] = load(proj, b)
                    dst = docs[fb]
                    src["picks"] = [p for p in src["picks"] if p["source"] != i]
                    if hid:
                        src["hidden"].remove(i)
                        dst["hidden"].append(i)
                    for p in ps:   # custom-ordered months get it in filming order; others are sorted on save anyway
                        k = (K.sort_key(i), p["inFrame"])
                        at = next((n for n, q in enumerate(dst["picks"]) if (K.sort_key(q["source"]), q["inFrame"]) > k), len(dst["picks"]))
                        dst["picks"].insert(at, p)
                    for n, q in enumerate(dst["picks"]):
                        q["order"] = n + 1
                    todo[fa], todo[fb] = (proj, a), (proj, b)
                moved.append({"project": proj.id, "id": i, "from": a, "to": b, "picks": len(ps), "hidden": hid})
        with TX.atomic(*todo):
            for proj in projects:
                for f, (_, m) in sorted((x for x in todo.items() if x[1][0] is proj), key=lambda x: x[1][1]):
                    _save(proj, m, docs[f], None)
        return moved


def apply_overrides(projects, ids=(), patch=None, clear=(), shift=0, restore=None, proj=None) -> dict:
    """Change clips' date/time/person overrides (see catalog.plan_overrides). When that changes a clip's month in
    a project, its picks and its hidden entry move from the old month's edit list to the new one's, in every
    project. The catalog and the edit lists change together: on any failure everything is put back.
    proj is the project the change is made from (the editor's): patch may then hold "day", that project's day, and
    each clip in the answer has its "day" there. The stored values, and "date" and "time", are always the wall clock.
    Returns {"clips": [{id, overrides, date, time, day?}], "previous": {id: overrides}, "moved": [...]}."""
    with _lock:
        P.check_all()
        projects = list(projects() if callable(projects) else projects)
        new = K.plan_overrides(list(ids), patch, clear, shift, restore, proj)
        prev = {i: dict(K.get(i).get("overrides") or {}) for i in new}
        before = {proj.id: {i: proj.month_of(K.get(i)) for i in new} for proj in projects}
        K.commit_overrides(new, save=False)
        try:
            with TX.atomic(K.path()):
                moved = move_months(projects, before)
                K.save_catalog()
        except Exception:
            K.commit_overrides(prev, save=False)
            raise
        out = []
        for i in new:
            e = K.get(i)
            out.append({"id": i, "overrides": e.get("overrides") or {}, "date": K.eff_date(e),
                        "time": (e.get("overrides") or {}).get("time") or e["time"]})
            if proj is not None:
                out[-1]["day"] = proj.day_of(e)
        return {"clips": out, "previous": prev, "moved": moved}


def update_project(pid: str, patch: dict) -> tuple[P.Project, list[dict]]:
    """Change a project's settings (project.update) and, when its day-start hour changed, move the picks and removed
    entries of every clip whose month is now different, in that project only. Both or neither: if the lists
    cannot be written, project.json is put back. Changing the range moves nothing. Returns (the project, moved)."""
    with _lock:
        old = P.load(pid)
        with TX.atomic(old.file):
            new = P.update(pid, patch)
            if new.day_starts_at == old.day_starts_at:
                return new, []
            moved = move_months([new], {pid: {e["id"]: old.month_of(e) for e in K.entries(include_missing=True)}})
            return new, moved


def duplicate_project(src: str, pid: str | None, name: str) -> P.Project:
    """project.duplicate() with the catalog lock held, so the copy's edit lists are the source's at one moment: no
    scan, override or day-start change can move a pick between two of the files while they are being copied."""
    with _lock:
        return P.duplicate(src, pid, name)
