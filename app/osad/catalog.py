"""The clip catalog (library/catalog.json): every video found in the settings folders, scanned in place.

Source files are only ever read (os.walk, stat, ffprobe). Per clip it keeps where the file is, the raw
capture metadata, the capture date/time derived from it, and user overrides. The clip id is what the rest
of the app calls the clip's `name` (edit lists, hidden lists, cache filenames, URLs) and never changes.

A video can also be brought in from anywhere else on the disk (add_file: the full video's "Add a file", or a file
dropped on it). It is catalogued where it is, like any clip, with "outside": true. Such a clip can be the source of a
long clip and nothing else: entries() leaves it out, so no month, count or suggestion ever sees it. A scan looks at
it where it is (gone = missing), and when its file turns up inside a library folder it is that same clip, without
the mark, and shows in its month like any other.
"""
from __future__ import annotations
import copy, hashlib, json, os, re, shutil, subprocess, sys, threading, time, unicodedata
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime, timedelta, timezone
from pathlib import Path

from . import config as C
from . import convert as V
from . import transaction as TX
from . import settings as ST

FORMAT = "osad-catalog/1"
VIDEO_EXTS = {".mov", ".mp4", ".m4v", ".avi", ".mkv", ".mts", ".m2ts", ".3gp", ".mpg", ".mpeg", ".webm"}
SKIP_DIR_PREFIXES = (".", "@", "#")   # hidden folders, Synology @eaDir, #recycle
PROBE_WORKERS = 6
# Legacy filenames supply initial date, time and person overrides on first import.
NAME_RE = re.compile(r"^(\d{4})(\d{2})(\d{2})_(\d{2})(\d{2})(\d{2})_([A-Za-z]+)_(\d+)x(\d+)(_V)?(?:_(\d+))?\.(mov|mp4)$", re.I)
DATE_RE = re.compile(r"^\d{4}-(0[1-9]|1[0-2])-(0[1-9]|[12]\d|3[01])$")
TIME_RE = re.compile(r"^([01]\d|2[0-3]):[0-5]\d:[0-5]\d$")
_WALL_RE = re.compile(r"^(\d{4})-(\d{2})-(\d{2})[T ](\d{2}):(\d{2}):(\d{2})")

_lock = threading.RLock()
_data: dict | None = None
_gen = 0


# ---------------------------------------------------------------- storage
def _load() -> dict:
    global _data
    if _data is None:
        try:
            d = json.loads(path().read_text())
            d.setdefault("clips", {})
            d.setdefault("unreadable", {})
            d.setdefault("forgotten", [])
        except FileNotFoundError:
            d = {"format": FORMAT, "clips": {}, "unreadable": {}, "forgotten": []}
        _data = d
    return _data


def path() -> Path:
    return C.LIBRARY_DIR / "catalog.json"


def _save():
    d = _load()
    p = C.assert_not_source(path())
    tmp = p.with_name(f".{p.name}.{os.getpid()}.{threading.get_ident()}.tmp")
    out = {"format": FORMAT, "clips": dict(sorted(d["clips"].items())), "unreadable": dict(sorted(d["unreadable"].items()))}
    if d["forgotten"]:   # ids of forgotten clips: never given out again (their picks may still be in edit lists)
        out["forgotten"] = sorted(set(d["forgotten"]))
    with open(tmp, "w") as f:
        json.dump(out, f, indent=1, sort_keys=True)
        f.write("\n")
        f.flush()
        os.fsync(f.fileno())
    os.replace(tmp, p)


def _changed():
    global _gen
    _gen += 1


def generation() -> int:
    return _gen


def get(cid: str) -> dict | None:
    with _lock:
        return _load()["clips"].get(cid)


def entries(include_missing: bool = False, include_outside: bool = False) -> list[dict]:
    """The library's clips. Videos brought in from outside the library folders only with include_outside."""
    with _lock:
        return [e for e in _load()["clips"].values() if (include_missing or not e.get("missing")) and (include_outside or not e.get("outside"))]


# ---------------------------------------------------------------- derived values
def camera_key(meta: dict) -> str | None:
    if meta.get("model"):
        return meta["model"]
    if meta.get("fuji"):   # Fuji MOVs have no make/model tag, only comment "FUJIFILM DIGITAL CAMERA X-T4"
        m = re.search(r"CAMERA\s+(\S.*)$", meta.get("comment") or "", re.I)
        return "FUJIFILM " + m.group(1).strip() if m else "FUJIFILM"
    return meta.get("make") or None


def real_date(s) -> bool:
    """YYYY-MM-DD and a day that exists (not 2026-02-31)."""
    try:
        return bool(DATE_RE.match(s)) and bool(datetime.strptime(s, "%Y-%m-%d"))
    except (TypeError, ValueError):
        return False


def derive_when(meta: dict, mtime: float, tz) -> tuple[str, str, str]:
    """(date, time, dateSource). creationdate is the wall clock where it was filmed, used as written;
    creation_time is true UTC (Fuji too), shown in home time; else the file's modification time.
    A value that is not a real date and time falls through to the next one."""
    m = _WALL_RE.match(meta.get("creationdate") or "")
    if m and int(m.group(1)) > 1971 and real_date("-".join(m.groups()[:3])) and TIME_RE.match(":".join(m.groups()[3:])):
        y, mo, d, hh, mi, ss = m.groups()
        return f"{y}-{mo}-{d}", f"{hh}:{mi}:{ss}", "creationdate"
    # ffmpeg-made files can carry two values joined by ";": the first valid one wins
    for ct in str(meta.get("creationTime") or "").split(";"):
        try:
            dt = datetime.fromisoformat(ct.strip().replace("Z", "+00:00"))
        except ValueError:
            continue
        if dt.year > 1971:   # 1970/1904 = "no date" placeholders
            if dt.tzinfo is None:
                dt = dt.replace(tzinfo=timezone.utc)
            try:
                dt = dt.astimezone(tz)
            except OverflowError:   # even a parseable timestamp can land outside the calendar in home time
                continue
            return dt.strftime("%Y-%m-%d"), dt.strftime("%H:%M:%S"), "utc"
    dt = datetime.fromtimestamp(mtime, tz)
    return dt.strftime("%Y-%m-%d"), dt.strftime("%H:%M:%S"), "filetime"


def fingerprint(size: int, duration: float, meta: dict) -> str:
    return f"{size}|{duration:.3f}|{meta.get('creationdate') or meta.get('creationTime') or ''}"


def effective(e: dict, cameras: dict) -> dict:
    """Date, time and person after overrides. who is None when nobody is assigned."""
    ov = e.get("overrides") or {}
    who = ov["who"] if "who" in ov else cameras.get(e.get("cameraKey"))
    return {"date": ov.get("date") or e["date"], "time": ov.get("time") or e["time"], "who": who,
            "overridden": sorted(ov)}


def sort_key(cid: str) -> str:
    e = get(cid)
    if not e:
        return cid
    ov = e.get("overrides") or {}
    return f"{ov.get('date') or e['date']}T{ov.get('time') or e['time']}_{cid}"


# ---------------------------------------------------------------- overrides
OV_KEYS = {"date", "time", "who"}
SHIFT_MAX = 400 * 24 * 60   # minutes


def _check_ov(ov, people: set, what="set") -> None:
    if not isinstance(ov, dict):
        raise ValueError(f"{what} must be an object")
    bad = set(ov) - OV_KEYS
    if bad:
        raise ValueError(f"unknown override keys: {', '.join(sorted(bad))}")
    if "date" in ov and not real_date(ov["date"]):
        raise ValueError("date must be YYYY-MM-DD")
    if "time" in ov and not TIME_RE.match(str(ov["time"])):
        raise ValueError("time must be HH:MM:SS")
    if "who" in ov and ov["who"] is not None and ov["who"] not in people:
        raise ValueError(f"unknown person: {ov['who']!r}")


def eff_date(e: dict) -> str:
    return (e.get("overrides") or {}).get("date") or e["date"]


def normalised(e: dict, ov: dict, cameras: dict) -> dict:
    """Overrides with every key that equals the clip's own value (metadata date/time, camera's person) dropped."""
    out = {k: ov[k] for k in ("date", "time") if ov.get(k) and ov[k] != e[k]}
    if "who" in ov and ov["who"] != cameras.get(e.get("cameraKey")):
        out["who"] = ov["who"]
    return out


def plan_overrides(ids, patch=None, clear=(), shift=0, restore=None, proj=None) -> dict[str, dict]:
    """The new overrides per clip, not applied yet. Per clip: drop the keys in clear, set those in patch
    (date YYYY-MM-DD, time HH:MM:SS, who = person id or None for "nobody"), then move the effective
    date+time by shift minutes (crossing midnight / months as needed). restore = {id: overrides} instead
    sets exactly those overrides (undo). Validates everything first; raises ValueError / KeyError.

    With a project, patch may hold "day" instead of "date": the project day the clip is to belong to (what the
    editor's date field means). It becomes a wall-clock date per clip, from the clip's time after the patch:
    with a 4 am day start, day the 14th for a clip filmed at 01:10 stores the 15th. Only wall-clock values are
    ever stored."""
    s = ST.get()
    people = {p["id"] for p in s["people"]}
    if restore is not None:
        if not isinstance(restore, dict):
            raise ValueError("restore must be an object {clip id: overrides}")
        for ov in restore.values():
            _check_ov(ov, people, "restore")
        ids = list(restore)
    else:
        patch = dict(patch or {})
        day = patch.pop("day", None)
        if day is not None:
            if proj is None:
                raise ValueError("day needs a project (use date, or the project's overrides route)")
            if "date" in patch:
                raise ValueError("give day or date, not both")
            if not real_date(day):
                raise ValueError("day must be YYYY-MM-DD")
        _check_ov(patch, people)
        if not isinstance(clear, (list, tuple)) or set(clear) - OV_KEYS:
            raise ValueError("clear must be a list of date, time, who")
        if isinstance(shift, bool) or not isinstance(shift, (int, float)) or shift != int(shift) or abs(shift) > SHIFT_MAX:
            raise ValueError("shift must be a whole number of minutes")
        shift = int(shift)
    with _lock:
        clips = _load()["clips"]
        missing = [i for i in ids if i not in clips]
        if missing:
            raise KeyError(", ".join(missing))
        out = {}
        for i in dict.fromkeys(ids):
            e = clips[i]
            if restore is not None:
                ov = dict(restore[i])
            else:
                ov = {k: v for k, v in (e.get("overrides") or {}).items() if k not in clear}
                ov.update(patch)
                if day is not None:
                    ov["date"] = proj.wall_date(day, ov.get("time") or e["time"])
                if shift:
                    try:
                        dt = datetime.strptime(f"{ov.get('date') or e['date']} {ov.get('time') or e['time']}",
                                               "%Y-%m-%d %H:%M:%S") + timedelta(minutes=shift)
                    except OverflowError:
                        raise ValueError("shift moves the date out of range")
                    ov["date"], ov["time"] = dt.strftime("%Y-%m-%d"), dt.strftime("%H:%M:%S")
            out[i] = normalised(e, ov, s["cameras"])
        return out


def commit_overrides(new: dict[str, dict], save: bool = True) -> None:
    """Replace the overrides of these clips (as planned by plan_overrides)."""
    with _lock:
        clips = _load()["clips"]
        for i, ov in new.items():
            clips[i]["overrides"] = dict(ov)
        _changed()
        if save:
            _save()


def save_catalog() -> None:
    with _lock:
        _save()


def _legacy_overrides(name: str, cam_who, date: str, tm: str, fuji: bool, people: set) -> dict:
    """One-time: keep what the old renamed filename said where the metadata disagrees.
    Native Fuji files are the exception for date/time: their metadata (UTC -> home) is right.
    A person who is not in settings, or a date/time that does not exist, is not taken."""
    m = NAME_RE.match(name)
    if not m:
        return {}
    ov = {}
    who = m.group(7).upper()
    if who != cam_who and who in people:
        ov["who"] = who
    nd, nt = f"{m.group(1)}-{m.group(2)}-{m.group(3)}", f"{m.group(4)}:{m.group(5)}:{m.group(6)}"
    if not fuji and real_date(nd) and TIME_RE.match(nt):
        if nd != date:
            ov["date"] = nd
        if nt != tm:
            ov["time"] = nt
    return ov


def _under(path: str, folders) -> bool:
    return any(path.startswith(os.path.join(f, "")) for f in folders)


def forget_missing(folder: str | None = None, outside: bool = False) -> int:
    """Drop missing clips from the catalog: only those under folder, if given, or with outside=True only those
    no longer under any library folder (e.g. from a removed folder). Their overrides go too; their ids are kept
    as forgotten so a different file is never given one (picks naming it stay set aside, not re-attached)."""
    with _lock:
        d = _load()
        clips, unr = d["clips"], d["unreadable"]
        pre = os.path.join(os.path.normpath(folder), "") if folder else None
        cur = ST.folders()
        gone = [i for i, e in clips.items() if e.get("missing") and (not pre or e["path"].startswith(pre))
                and not (outside and (e.get("outside") or _under(e["path"], cur)))]   # a video brought in from elsewhere was never in a folder
        original = d["forgotten"], {i: clips.pop(i) for i in gone}
        d["forgotten"] = sorted(set(d["forgotten"]) | set(gone))
        drop = [p for p in unr if p.startswith(pre)] if pre else [p for p in unr if not _under(p, cur)]
        removed = {p: unr.pop(p) for p in drop}
        if gone or drop:
            try:
                _save()
            except Exception:
                d["forgotten"], restored = original
                clips.update(restored)
                unr.update(removed)
                raise
            _changed()
        return len(gone)


def clear_who(person_ids) -> int:
    """Remove per-clip person overrides naming any of these (deleted) people. Returns how many clips changed."""
    ids = set(person_ids)
    if not ids:
        return 0
    with _lock:
        n = 0
        for e in _load()["clips"].values():
            ov = e.get("overrides") or {}
            if "who" in ov and ov["who"] in ids:
                del ov["who"]
                n += 1
        if n:
            _save()
            _changed()
        return n


def summary() -> dict:
    """Counts for the settings UI: cameras seen, clips and missing clips per folder (missingOutside = missing
    clips under no current folder), clips per person (effective, and how many by override), unreadable files."""
    s = ST.get()
    with _lock:
        d = _load()
        cams, missing, filetime, outside = {}, 0, 0, 0
        folders = {f: {"path": f, "clips": 0, "missing": 0, "exists": os.path.isdir(f)} for f in s["folders"]}
        people = {p["id"]: {"clips": 0, "overrides": 0} for p in s["people"]}
        for e in d["clips"].values():
            if e.get("outside"):   # brought in for the full video: not part of the library's counts
                continue
            home = next((f for f in folders if e["path"].startswith(os.path.join(f, ""))), None)
            if e.get("missing"):
                missing += 1
                if home:
                    folders[home]["missing"] += 1
                else:
                    outside += 1
                continue
            k = e.get("cameraKey")
            cams[k] = cams.get(k, 0) + 1
            filetime += e["dateSource"] == "filetime"
            if home:
                folders[home]["clips"] += 1
            ov = e.get("overrides") or {}
            who = ov["who"] if "who" in ov else s["cameras"].get(k)
            if who in people:
                people[who]["clips"] += 1
                people[who]["overrides"] += "who" in ov
        return {"clips": sum(cams.values()), "missing": missing, "missingOutside": outside, "filetimeDates": filetime,
                "cameras": [{"key": k, "clips": n, "who": s["cameras"].get(k) if k else None}
                            for k, n in sorted(cams.items(), key=lambda kv: (kv[0] is None, kv[0] or ""))],
                "folders": list(folders.values()), "people": people,
                "unreadable": [{"path": p, "error": v.get("error", ""), "ignored": bool(v.get("ignored")), "convertible": bool(v.get("convertible"))}
                               for p, v in sorted(d["unreadable"].items())]}


def _renorm(e: dict) -> None:
    """After a clip's own date/time changed: drop date/time overrides that now equal it (as plan_overrides does)."""
    ov = e.get("overrides") or {}
    for k in ("date", "time"):
        if ov.get(k) == e[k]:
            del ov[k]


def _moving(projects, change):
    """Run change() (it edits catalog entries in place) under the lock; then, in every project, the picks and removed
    entries of every clip whose month changed move to that month's edit list (edits.move_months), and the catalog is
    saved. All or nothing: on failure the catalog and the edit lists are put back. Returns what change() returned.
    projects is the list of projects, or a function giving it: a background scan passes a function, so the list is
    read here, with the lock held, and not when the scan started."""
    global _data
    from . import edits as E   # edits imports this module
    from . import project as P
    with _lock:
        P.check_all()
        projects = list(projects() if callable(projects) else projects)
        snap = copy.deepcopy(_load())
        before = {p.id: {i: p.month_of(e) for i, e in _data["clips"].items()} for p in projects}
        try:
            out = change()
            if projects:
                with TX.atomic(path()):
                    E.move_months(projects, before)
                    _save()
            else:
                _save()   # Only one file to replace. No recovery work on first launch.
        except Exception:
            _data = snap
            raise
        finally:
            _changed()
        return out


def recompute_dates(projects):
    """Re-derive date/time from the stored raw metadata (e.g. after the home timezone changed). No probing.
    Clips that change month take their picks along, in every project."""
    tz = ST.tz()

    def change():
        for e in _load()["clips"].values():
            e["date"], e["time"], e["dateSource"] = derive_when(e["meta"], e["mtime"], tz)
            _renorm(e)
    _moving(projects, change)


# ---------------------------------------------------------------- scanning
def find_videos(folders: list[str]) -> tuple[dict[str, tuple[int, float]], list[dict]]:
    """{path: (size, mtime)} for every video under the folders (recursive), plus per-folder errors."""
    found, errors = {}, []
    no_scan = tuple(d.resolve() for d in (C.DATA, C.APP_DIR) if d)   # never the app's own data or code
    for folder in folders:
        if not os.path.isdir(folder):
            msg = "folder not found" + (" (is the drive mounted?)" if folder.startswith("/Volumes/") else "")
            errors.append({"folder": folder, "error": msg})
            continue
        errs = []
        for dirpath, dirs, files in os.walk(folder, onerror=errs.append):
            dirs[:] = sorted(d for d in dirs if not d.startswith(SKIP_DIR_PREFIXES))
            rdir = Path(dirpath).resolve()
            if any(r == rdir or r in rdir.parents for r in no_scan):
                dirs[:] = []
                continue
            for name in sorted(files):
                if name.startswith(".") or os.path.splitext(name)[1].lower() not in VIDEO_EXTS:
                    continue
                p = os.path.join(dirpath, name)
                if os.path.islink(p):
                    rp = Path(p).resolve()
                    if any(r == rp or r in rp.parents for r in no_scan):
                        continue
                try:
                    st = os.stat(p)
                except OSError as e:
                    errs.append(e)
                    continue
                found.setdefault(p, (st.st_size, st.st_mtime))
        for e in errs[:20]:
            errors.append({"folder": folder, "error": f"{e.filename or ''}: {C.os_error(e)}"})
    return found, errors


# What AVFoundation is known to play. Anything else is tried before it is catalogued.
PLAYABLE = {"h264", "hevc", "prores", "mjpeg"}
# Goes up when the app learns to read more: files an older version could not read are then tried once more.
READER = 2


def _refused(error: str) -> bool:
    """Was a file not opened because access was denied? Allowing it changes neither its size nor its time."""
    return "permission denied" in error.lower() or "operation not permitted" in error.lower()


def _readable(path: str, container: str, v: dict, convert) -> str | bool:
    """ffprobe reads more formats than macOS plays, and a clip that cannot be decoded has no filmstrip, preview or
    render. True when the file decodes as it is, the key of its copy when the app reads it through one, which this
    makes, or False when it needs a copy and may not make one. ConvertError when that fails or could not be found out."""
    # HEVC marked hev1 (ffmpeg's own default, some cameras) does not play in an .mp4 or .mov, only hvc1 does
    if "mp4" in container and v.get("codec_name") in PLAYABLE and v.get("codec_tag_string") not in ("hev1", "dvhe"):
        return True
    decodes = V.decodes(path)
    if decodes is None:
        raise V.ConvertError("Could not find out whether macOS plays this video.", retry=True)
    if decodes and not V.odd(v):
        return True
    k = V.key(path)
    if not (convert is True or k in (convert or ()) or V.path(k).exists()):
        return False
    V.ensure(path, k)
    return k


def probe(path: str, convert=None) -> dict:
    """Read-only ffprobe of the capture metadata. Returns {duration, meta} or {error}, and "converted" when the app
    reads the file through a copy (convert.py). convert = may it make that copy: True, False, only for these keys, or
    None: as the settings say. A file that may not be converted gives {error, convertible, duration, meta}."""
    convert = ST.get()["convertVideos"] if convert is None else convert
    try:
        out = subprocess.run([C.FFPROBE, "-v", "error", "-print_format", "json", "-show_format", "-show_streams", path],
                             capture_output=True, text=True, timeout=120)
    except UnicodeError:
        return {"error": "unreadable reply from ffprobe", "retry": True}
    except subprocess.TimeoutExpired:
        return {"error": "ffprobe timed out", "retry": True}
    except OSError as e:
        return {"error": f"ffprobe: {e}", "retry": True}
    if out.returncode != 0:
        error = (out.stderr.strip().splitlines() or ["ffprobe failed"])[-1][:300]
        if _refused(error):
            return {"error": f"Permission denied. {C.ACCESS_HINT}", "retry": True}
        return {"error": f"This does not open as a video. It may be damaged or incomplete ({error.removeprefix(path + ': ')})",
                "retry": out.returncode < 0 or not os.path.isfile(path)}
    try:
        data = json.loads(out.stdout)
    except ValueError:
        return {"error": "incomplete reply from ffprobe", "retry": True}
    fmt = data.get("format", {})
    tags = {k.lower(): v for k, v in (fmt.get("tags") or {}).items()}
    vids = [s for s in data.get("streams", []) if s.get("codec_type") == "video"
            and not (s.get("disposition") or {}).get("attached_pic")]
    if not vids:
        return {"error": "There is no video in this file"}
    if not any((v.get("width") or 0) > 0 and (v.get("height") or 0) > 0 for v in vids):
        return {"error": "could not read the video dimensions"}
    main = max(vids, key=lambda v: (v.get("width") or 0) * (v.get("height") or 0))
    vtags = {k.lower(): v for k, v in (vids[0].get("tags") or {}).items()}
    comment = tags.get("comment") or ""
    meta = {"creationdate": tags.get("com.apple.quicktime.creationdate"),
            "creationTime": tags.get("creation_time") or vtags.get("creation_time"),
            "model": tags.get("com.apple.quicktime.model") or tags.get("model"),
            "make": tags.get("com.apple.quicktime.make") or tags.get("make"),
            "comment": comment or None,
            "fuji": "FUJIFILM" in comment.upper()}
    try:
        duration = float(fmt.get("duration") or vids[0].get("duration") or 0)
    except ValueError:
        duration = 0.0
    duration = round(duration, 4)
    try:
        how = _readable(path, fmt.get("format_name", ""), main, convert)
    except V.ConvertError as e:
        return {"error": str(e), "retry": e.retry}
    except OSError as e:
        return {"error": C.os_error(e), "retry": True}
    if how is False:
        return {"duration": duration, "meta": meta, "convertible": True, "error": f"macOS cannot play this kind of video ({main.get('codec_name') or 'unknown'} in "
                f"{Path(path).suffix.lower()}) until it is converted. Automatic conversion is off in Settings → Library folders"}
    return {"duration": duration, "meta": meta, **({} if how is True else {"converted": how})}


def _new_id(name: str, fp: str, taken: set[str]) -> str:
    """Basename when free (case-insensitively: the cache folder is on APFS), else a stable hash suffix."""
    if name.lower() not in taken:
        return name
    stem, ext = os.path.splitext(name)
    h = hashlib.sha1(fp.encode()).hexdigest()
    for n in range(6, 41, 2):
        cid = f"{stem}_{h[:n]}{ext}"
        if cid.lower() not in taken:
            return cid
    raise RuntimeError(f"could not find a free id for {name}")


def _dups(e: dict) -> list[dict]:
    """A clip's byte-identical copies as {path, size, mtime} (older catalogs kept just the path: re-read once)."""
    return [q if isinstance(q, dict) else {"path": q} for q in e.get("duplicates", [])]


class Scanner:
    def __init__(self):
        self.lock = threading.Lock()
        self.projects = ()   # as given to the latest start(): the projects whose picks a scan may move
        self.again = False   # start() was called during a scan (e.g. a folder was added): run another pass after it
        self.st = {"state": "idle", "phase": None, "scanned": 0, "total": 0, "probed": 0, "toProbe": 0,
                   "new": 0, "changed": 0, "reattached": 0, "duplicates": 0, "missing": 0,
                   "startedAt": None, "finishedAt": None, "lastFinished": None, "errors": [], "failed": []}

    def status(self) -> dict:
        with self.lock:
            return {**json.loads(json.dumps(self.st)), "converting": V.active()}

    def start(self, projects) -> dict:
        """projects: the list of projects, or better a function giving it (see _moving)."""
        with self.lock:
            self.projects = projects
            if self.st["state"] == "scanning":
                self.again = True
                return json.loads(json.dumps(self.st))
            self.again = False
            self.st.update(state="scanning", phase="finding", scanned=0, total=0, probed=0, toProbe=0, new=0, changed=0,
                           reattached=0, duplicates=0, startedAt=time.time(), finishedAt=None, errors=[], failed=[])
        threading.Thread(target=self._run, daemon=True).start()
        return self.status()

    def _set(self, **kw):
        with self.lock:
            self.st.update(kw)

    def _run(self):
        tot = dict.fromkeys(("new", "changed", "reattached", "duplicates"), 0)
        try:
            while True:
                with self.lock:
                    projects = self.projects
                res = scan(projects, self._set)
                for k in tot:
                    tot[k] += res[k]
                with self.lock:
                    if not self.again:
                        now = time.time()
                        self.st.update(state="done", phase=None, finishedAt=now, lastFinished=now, **{**res, **tot})
                        return
                    self.again = False
                    self.st.update(phase="finding", scanned=0, total=0, probed=0, toProbe=0)
        except Exception as e:
            self._set(state="error", phase=None, finishedAt=time.time(), errors=self.st["errors"] + [{"folder": None, "error": str(e)[-400:]}])


def scan(projects, progress=lambda **kw: None) -> dict:
    lib, errors = find_videos(ST.folders())
    found = dict(lib)
    with _lock:
        d = _load()
        clips, unreadable = d["clips"], d["unreadable"]
        for e in clips.values():   # videos brought in from outside the library folders are looked at where they are
            if e.get("outside") and e["path"] not in found:
                try:
                    st = os.stat(e["path"])
                    found[e["path"]] = (st.st_size, st.st_mtime)
                except OSError:
                    pass
        by_path = {e["path"]: i for i, e in clips.items()}
        dup_of = {q["path"]: q for e in clips.values() for q in _dups(e)}
        todo, asked, auto = [], set(), ST.get()["convertVideos"]
        allowed = auto or {e["converted"] for e in clips.values() if e.get("converted")}   # one of these that moved needs no new permission
        for p, (size, mtime) in found.items():
            i = by_path.get(p)
            if i and clips[i]["size"] == size and clips[i]["mtime"] == mtime:
                continue
            q = dup_of.get(p)
            if q and not i and (q.get("size"), q.get("mtime")) == (size, mtime):
                continue   # a known, unchanged duplicate of a catalogued clip
            u = unreadable.get(p)
            if u and u.get("convert"):   # the person asked for this one
                asked.add(p)
            if u and u.get("reader") == READER and not u.get("retry") and not (auto and u.get("convertible")) \
                    and not _refused(u["error"]) and u["size"] == size and u["mtime"] == mtime:
                continue
            todo.append(p)
    known = len(found) - len(todo)
    progress(phase="probing", total=len(found), scanned=known, toProbe=len(todo), errors=errors)

    probed: dict[str, dict] = {}
    if todo:
        with ThreadPoolExecutor(max_workers=PROBE_WORKERS) as ex:
            futs = {ex.submit(probe, p, p in asked or allowed): p for p in todo}
            for n, f in enumerate(as_completed(futs), 1):
                probed[futs[f]] = f.result()
                if n % 10 == 0 or n == len(todo):
                    progress(probed=n, scanned=known + n)

    progress(phase="saving")
    out = _moving(projects, lambda: _merge(found, probed, set(lib), asked))   # clips whose month changed (file time, changed file) take their picks
    ST.add_cameras(k for k in out.pop("cams") if k)
    return {**out, "errors": errors}


def _refresh_file(entry, fields):
    # The same id may be re-used for entirely different bytes. Timestamps can
    # repeat (or round to the same second in a preview filename).
    if (entry["size"], entry["mtime"]) != (fields["size"], fields["mtime"]):
        entry["cacheVersion"] = entry.get("cacheVersion", 0) + 1
    entry.update(fields)
    if not fields.get("converted"):
        entry.pop("converted", None)


def _merge(found: dict, probed: dict, lib: set | None = None, asked=()) -> dict:
    """The saving half of scan(), with the lock held: probed files become new, changed or moved clips or duplicates;
    clips whose file is gone are marked missing. Settings are read now (they may have changed during the probing).
    lib = the paths of `found` that are inside a library folder (all of them when not given); the others are videos
    brought in from elsewhere (add_file), which stay "outside" until their file is found in a library folder.
    asked = the unreadable files this scan was asked to convert."""
    lib = set(found) if lib is None else lib
    s, tz = ST.get(), ST.tz()
    people = {p["id"] for p in s["people"]}
    counts = {"new": 0, "changed": 0, "reattached": 0, "duplicates": 0}
    failed, cams = [], set()
    d = _load()
    clips, unreadable = d["clips"], d["unreadable"]
    by_path = {e["path"]: i for i, e in clips.items()}
    dup_owner = {q["path"]: i for i, e in clips.items() for q in _dups(e)}
    taken = {i.lower() for i in clips} | {i.lower() for i in d["forgotten"]}
    fp_index = {}
    for i, e in clips.items():
        fp_index.setdefault(e["fp"], i)
    # A file that was replaced by one that cannot be read is not that clip any more.
    present = {i for i, e in clips.items() if e["path"] not in probed and found.get(e["path"]) == (e["size"], e["mtime"])}
    for p in sorted(probed):
        info = probed[p]
        size, mtime = found[p]
        if p in dup_owner:   # a re-read duplicate (changed, or listed without size) is looked at afresh
            e = clips[dup_owner[p]]
            e["duplicates"] = [q for q in _dups(e) if q["path"] != p]
        if "error" in info:
            old = unreadable.get(p) or {}
            ignored = old.get("ignored") and (old["size"], old["mtime"]) == (size, mtime)   # until the file changes
            unreadable[p] = {"size": size, "mtime": mtime, "error": info["error"], "reader": READER,
                             **{k: True for k in ("retry", "convertible") if info.get(k)}, **({"ignored": True} if ignored else {})}
            if old.get("convert") and p not in asked:   # asked for while this scan was running: the next one does it
                unreadable[p].update(retry=True, convert=True)
            if not ignored:
                failed.append({"path": p, "error": info["error"]})
            continue
        unreadable.pop(p, None)
        meta, dur = info["meta"], info["duration"]
        fp = fingerprint(size, dur, meta)
        date, tm, src = derive_when(meta, mtime, tz)
        cam = camera_key(meta)
        cams.add(cam)
        fields = {"path": p, "size": size, "mtime": mtime, "duration": dur, "meta": meta, "fp": fp,
                  "cameraKey": cam, "date": date, "time": tm, "dateSource": src, **({"converted": info["converted"]} if info.get("converted") else {})}
        i = by_path.get(p)
        if i:   # same path, file content changed: same clip, fresh metadata
            _refresh_file(clips[i], fields)
            clips[i].pop("missing", None)
            _renorm(clips[i])
            present.add(i)
            counts["changed"] += 1
            continue
        i = fp_index.get(fp)
        if i:
            e = clips[i]
            if e["path"] not in found or (e.get("outside") and p in lib):   # (or brought in from elsewhere before, and now in the library)
                _refresh_file(e, fields)          # moved: same id, new path
                e.pop("missing", None)
                _renorm(e)
                present.add(i)
                by_path[p] = i
                counts["reattached"] += 1
            else:
                e["duplicates"] = _dups(e) + [{"path": p}]
                counts["duplicates"] += 1
            continue
        cid = _new_id(os.path.basename(p), fp, taken)
        taken.add(cid.lower())
        ov = _legacy_overrides(os.path.basename(p), s["cameras"].get(cam), date, tm, meta["fuji"], people)
        clips[cid] = {"id": cid, **fields, "overrides": ov, "added": datetime.now().isoformat(timespec="seconds")}
        fp_index[fp] = cid
        by_path[p] = cid
        present.add(cid)
        counts["new"] += 1
    for i, e in clips.items():
        dups = [q["path"] for q in _dups(e) if q["path"] in found]
        if i not in present and dups:   # the original went away but a copy is still there
            q = dups.pop(0)
            e["path"], (e["size"], e["mtime"]) = q, found[q]
            present.add(i)
        if dups:   # size + mtime as found, so an unchanged copy is not read again and a changed one is
            e["duplicates"] = [{"path": q, "size": found[q][0], "mtime": found[q][1]} for q in dups]
        else:
            e.pop("duplicates", None)
        if i in present:
            e.pop("missing", None)
        else:
            e["missing"] = True
        if e.get("outside") and e["path"] in lib:   # its folder is a library folder now: a clip like any other
            del e["outside"]
    for i in present:
        unreadable.pop(clips[i]["path"], None)
    away = [f for f in s["folders"] if not os.path.isdir(f)]   # a drive that is not connected: what was ignored on it stays so
    for p in [p for p, u in unreadable.items() if p not in found and not (u.get("ignored") and _under(p, away))]:
        del unreadable[p]
    mine = [e for e in clips.values() if not e.get("outside")]
    return {**counts, "missing": sum(1 for e in mine if e.get("missing")), "failed": failed,
            "clips": sum(1 for e in mine if not e.get("missing")), "cams": cams}


# ---------------------------------------------------------------- files that could not be read
def rejected(paths: list[str], action: str) -> None:
    """What the person decided about files that could not be read. "retry": the next scan reads them again, and
    converts them if that is what they need, whatever the settings say. "ignore": they are no longer reported,
    until the file changes. Paths that are not on the list any more are passed over."""
    if action not in ("retry", "ignore"):
        raise ValueError("The action must be retry or ignore")
    with _lock:
        d = _load()
        before = d["unreadable"]
        d["unreadable"] = copy.deepcopy(before)
        for p in paths:
            if u := d["unreadable"].get(p):
                if action == "ignore":
                    u["ignored"] = True
                else:
                    u.pop("ignored", None)
                    u["retry"] = u["convert"] = True
        try:
            _save()
        except BaseException:
            d["unreadable"] = before
            raise


# ---------------------------------------------------------------- videos from outside the library folders
def _nfc(s: str) -> str:
    return unicodedata.normalize("NFC", s)


def _own(path: str) -> bool:
    """Is this file the app's own (its data folder or its code)? Those are never sources."""
    rp = Path(path).resolve()
    return any(r == rp or r in rp.parents for r in (d.resolve() for d in (C.DATA, C.APP_DIR) if d))


def add_file(path: str, projects, info: dict | None = None) -> dict:
    """Catalogue one video where it is, wherever that is, and return its entry. A file the catalog already has (by
    its path, or the same video by its fingerprint) is that clip and nothing is added; a clip whose file was missing
    is found again. A file outside every library folder is marked "outside" (see the top of this file). Nothing is
    copied and the file is only read. ValueError with a sentence when it cannot be used. info = probe(path), when
    the caller has it already."""
    p = os.path.normpath(os.path.expanduser(str(path)))
    name = os.path.basename(p)
    if not os.path.isabs(p) or not os.path.isfile(p):
        raise ValueError(f"{name or path}: there is no such file")
    if name.startswith(".") or os.path.splitext(name)[1].lower() not in VIDEO_EXTS:
        raise ValueError(f"{name} is not a video file the app knows ({', '.join(sorted(x[1:] for x in VIDEO_EXTS))})")
    if _own(p):
        raise ValueError(f"{name} is one of the app's own files (in its data folder): those cannot be used as clips")
    st = os.stat(p)
    with _lock:
        for e in _load()["clips"].values():
            if not e.get("missing") and (e["path"] == p or any(q["path"] == p for q in _dups(e))):
                return copy.deepcopy(e)
    info = info or probe(p, True)   # chosen by hand: that is permission enough to convert it
    if "error" in info:
        raise ValueError(f"{name} could not be read as a video: {info['error']}")

    def change():
        s, tz = ST.get(), ST.tz()
        d = _load()
        clips = d["clips"]
        d["unreadable"].pop(p, None)
        meta, dur = info["meta"], info["duration"]
        fp = fingerprint(st.st_size, dur, meta)
        date, tm, src = derive_when(meta, st.st_mtime, tz)
        cam = camera_key(meta)
        inside = _under(p, s["folders"])
        fields = {"path": p, "size": st.st_size, "mtime": st.st_mtime, "duration": dur, "meta": meta, "fp": fp,
                  "cameraKey": cam, "date": date, "time": tm, "dateSource": src, **({"converted": info["converted"]} if info.get("converted") else {})}
        e = next((x for x in clips.values() if x["path"] == p), None) or next((x for x in clips.values() if x["fp"] == fp), None)
        if e and (e["path"] == p or e.get("missing") or not os.path.isfile(e["path"]) or (e.get("outside") and inside)):   # that clip, found (again) here
            _refresh_file(e, fields)
            e.pop("missing", None)
            e.pop("outside", None)
            if not inside:
                e["outside"] = True
            _renorm(e)
            return e
        if e:          # the same video, already catalogued somewhere else: that clip
            return e
        cid = _new_id(name, fp, {i.lower() for i in clips} | {i.lower() for i in d["forgotten"]})
        ov = _legacy_overrides(name, s["cameras"].get(cam), date, tm, meta["fuji"], {x["id"] for x in s["people"]}) if inside else {}
        clips[cid] = {"id": cid, **fields, "overrides": ov, "added": datetime.now().isoformat(timespec="seconds"),
                      **({} if inside else {"outside": True})}
        return clips[cid]
    return copy.deepcopy(_moving(projects, change))


def locate(name: str, size: int) -> list[dict]:
    """The catalogued clips whose file (or a byte-identical copy of it) is called `name` and is `size` bytes long:
    how a file dropped on the page is recognised, since a page is told a dropped file's name and size but not where
    it is."""
    name = _nfc(name)
    with _lock:
        out = []
        for e in _load()["clips"].values():
            if e.get("missing"):
                continue
            at = [(e["path"], e["size"])] + [(q["path"], q.get("size", e["size"])) for q in _dups(e)]
            if any(_nfc(os.path.basename(q)) == name and sz == size for q, sz in at):
                out.append(copy.deepcopy(e))
        return out


def spotlight(name: str, size: int, run=subprocess.run) -> list[str]:
    """Where Spotlight says a file of this name and size is (macOS; [] elsewhere, when Spotlight does not answer, or
    for a disk it does not index). Only files that are there now, of that size, and not the app's own."""
    if sys.platform != "darwin" or not shutil.which("mdfind"):
        return []
    q = name.replace("\\", "\\\\").replace('"', '\\"').replace("*", "\\*")
    try:
        out = run(["mdfind", f'kMDItemFSName == "{q}" && kMDItemFSSize == {int(size)}'], capture_output=True, text=True, timeout=20)
    except (OSError, subprocess.TimeoutExpired):
        return []
    paths = []
    for p in out.stdout.splitlines():
        try:
            if p.startswith("/") and os.path.isfile(p) and os.stat(p).st_size == size and not _own(p) and p not in paths:
                paths.append(p)
        except OSError:
            pass
    return paths


def find_dropped(name: str, size: int, projects, where=spotlight) -> dict | None:
    """The clip a dropped file is: the catalogued clip of that name and size, or else the one file of that name
    and size that Spotlight knows (catalogued where it is: add_file). None when there is no telling: nothing found,
    or several different videos answer to that name and size."""
    hits = locate(name, size)
    if hits:
        return hits[0] if len(hits) == 1 else None
    paths = where(name, size)[:8]
    probes = {p: probe(p, False) for p in paths}   # only the one that is used gets converted
    good = {p: i for p, i in probes.items() if "error" not in i or i.get("convertible")}
    fps = {fingerprint(os.stat(p).st_size, i["duration"], i["meta"]) for p, i in good.items()}
    if len(fps) != 1 or len(good) != len(probes):
        return None
    folders = ST.folders()
    p = next((x for x in paths if _under(x, folders)), paths[0])   # copies of one video: the one in the library, if any
    return add_file(p, projects, None if "error" in probes[p] else probes[p])


scanner = Scanner()
