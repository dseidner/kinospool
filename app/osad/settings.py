"""Library settings in <data folder>/library/settings.json: source folders, people, camera -> person, home timezone,
and whether videos macOS cannot open are converted (convert.py).
They describe the machine and the footage, so every project shares them. What a video looks like, which clips a
project shows and its render quality are the project's (project.py)."""
from __future__ import annotations
import copy, json, os, re, sys, threading, time, unicodedata
from pathlib import Path
from zoneinfo import ZoneInfo

from . import config as C

PERSON_ID_RE = re.compile(r"^[A-Za-z0-9_-]{1,24}$")
COLOR_RE = re.compile(r"^#[0-9a-fA-F]{6}$")
_lock = threading.RLock()
_cur: dict | None = None
_gen = 0   # bumped on every change, so derived views (clips, who) know to rebuild


def system_timezone(link: str = "/etc/localtime") -> str:
    """The machine's time zone as an IANA name: what /etc/localtime points at (.../zoneinfo/Europe/Paris), which is
    how macOS records it. UTC when that cannot be read or zoneinfo does not know the name."""
    try:
        target = os.path.realpath(link)
        name = target.split("/zoneinfo/", 1)[1] if "/zoneinfo/" in target else ""
        if name:
            ZoneInfo(name)
            return name
    except Exception:
        pass
    return "UTC"


def defaults() -> dict:
    """What a new library starts with: no folders, nobody, no cameras (the scan adds the ones it finds, unassigned),
    and the machine's own time zone."""
    return {"folders": [], "people": [], "cameras": {}, "homeTimezone": system_timezone(), "convertVideos": True}


def path() -> Path:
    return C.LIBRARY_DIR / "settings.json"


def get() -> dict:
    """A copy of the current settings (seeded on first use)."""
    global _cur
    with _lock:
        if _cur is None:
            try:
                raw = path().read_bytes()
            except FileNotFoundError:
                _cur = defaults()
                _write(_cur)
            else:
                _cur = _load(raw)
        return copy.deepcopy(_cur)


def _warn(msg: str):
    print(f"settings: {path()}: {msg}", file=sys.stderr, flush=True)


def _load(raw: bytes) -> dict:
    """The settings in the file, leniently: what is on disk must never wedge the app (or the PUT that would fix
    it). Unknown keys are ignored, a bad value falls back to the default, and a folder that is not allowed (say
    it now contains the data folder) is left out. The file is rewritten, cleaned, on the next change. An
    unreadable file is kept aside as settings.json.broken-<time> so the next change cannot lose it."""
    try:
        doc = json.loads(raw)
        if not isinstance(doc, dict):
            raise ValueError("settings must be an object")
    except ValueError as e:
        keep = path().with_name(f"{path().name}.broken-{time.strftime('%Y%m%d-%H%M%S')}")
        try:
            os.replace(path(), keep)
            _warn(f"{e}; moved it to {keep.name} and started from the defaults")
        except OSError as e2:
            _warn(f"{e}; using the defaults (could not move it aside: {e2})")
        return defaults()
    unknown = set(doc) - set(defaults())
    if unknown:
        _warn(f"ignoring unknown settings: {', '.join(sorted(unknown))}")
    out = defaults()
    if "folders" in doc:
        fs = doc["folders"] if isinstance(doc["folders"], list) else []
        if not isinstance(doc["folders"], list):
            _warn("folders is not a list; ignoring it")
        kept = []
        for f in fs:
            try:
                out = validate({"folders": kept + [f]}, out)
                kept.append(f)
            except ValueError as e:
                _warn(f"leaving out a folder: {e}")
        out = validate({"folders": kept}, out)
    for k in ("people", "cameras", "homeTimezone", "convertVideos"):   # people before cameras, which refer to them
        if k in doc:
            try:
                out = validate({k: doc[k]}, out)
            except ValueError as e:
                _warn(f"{e}; using the default {k}")
    return out


def generation() -> int:
    return _gen


def _write(doc: dict):
    p = C.assert_not_source(path())
    tmp = p.with_name(f".{p.name}.{os.getpid()}.{threading.get_ident()}.tmp")
    with open(tmp, "w") as f:
        json.dump(doc, f, indent=2)
        f.write("\n")
        f.flush()
        os.fsync(f.fileno())
    os.replace(tmp, p)


def norm_folder(f) -> str:
    if not isinstance(f, str) or not f.strip():
        raise ValueError("folder must be a non-empty path")
    p = os.path.expanduser(f.strip())
    if not os.path.isabs(p):
        raise ValueError(f"folder must be an absolute path: {f}")
    p = os.path.normpath(p)
    r, root = Path(p).resolve(), C.DATA.resolve() if C.DATA else None
    if root and (r == root or root in r.parents or r in root.parents):
        raise ValueError(f"folder cannot contain or be inside the data folder ({root}): {p}")
    return p


def person_id(name: str, taken) -> str:
    """A stable id for a new person: an upper-case slug of the name, made unique (ANA, ANA_2, ...)."""
    s = unicodedata.normalize("NFKD", str(name)).encode("ascii", "ignore").decode()
    base = re.sub(r"[^A-Za-z0-9]+", "_", s).strip("_").upper()[:20] or "P"
    taken = {t.upper() for t in taken}
    pid, n = base, 2
    while pid.upper() in taken:
        pid, n = f"{base}_{n}", n + 1
    return pid


def validate(doc: dict, base: dict) -> dict:
    """Merge the keys given in doc over base, checking each. Raises ValueError with a readable message."""
    if not isinstance(doc, dict):
        raise ValueError("settings must be an object")
    unknown = set(doc) - set(defaults())
    if unknown:
        raise ValueError(f"unknown settings: {', '.join(sorted(unknown))}")
    out = copy.deepcopy(base)
    if "folders" in doc:
        if not isinstance(doc["folders"], list):
            raise ValueError("folders must be a list")
        seen, resolved = [], []
        for f in doc["folders"]:
            p = norm_folder(f)
            r = Path(p).resolve()
            if r not in resolved:
                seen.append(p)
                resolved.append(r)
        for a, ra in zip(seen, resolved):
            for b, rb in zip(seen, resolved):
                if ra in rb.parents:
                    raise ValueError(f"{b} is already inside {a}, which is scanned with its subfolders")
        out["folders"] = seen
    if "people" in doc:
        if not isinstance(doc["people"], list):
            raise ValueError("people must be a list")
        if not all(isinstance(p, dict) for p in doc["people"]):
            raise ValueError("each person must be an object {id?, name, color}")
        people, ids = [], set()
        # a person without an id is new: it gets one from the name, which then never changes
        given = [str(p.get("id") or "").strip() for p in doc["people"]]
        for p, pid in zip(doc["people"], given):
            if not pid:
                if not str(p.get("name") or "").strip():
                    raise ValueError("a new person needs a name")
                pid = person_id(p["name"], ids | set(given))
            if not PERSON_ID_RE.match(pid):
                raise ValueError(f"person id must be 1-24 letters, digits, _ or -: {pid!r}")
            if pid.upper() in {i.upper() for i in ids}:
                raise ValueError(f"duplicate person id: {pid}")
            ids.add(pid)
            name = str(p.get("name") or pid).strip()[:40] or pid
            color = str(p.get("color") or "#9aa0a6")
            if not COLOR_RE.match(color):
                raise ValueError(f"color must be #rrggbb: {color!r}")
            people.append({"id": pid, "name": name, "color": color.lower()})
        out["people"] = people
        # a removed person's cameras become unassigned (unless this request sets cameras itself)
        if "cameras" not in doc:
            out["cameras"] = {k: (v if v in ids else None) for k, v in out["cameras"].items()}
    if "cameras" in doc:
        if not isinstance(doc["cameras"], dict):
            raise ValueError("cameras must be an object {cameraKey: personId | null}")
        ids = {p["id"] for p in out["people"]}
        cams = {}
        for k, v in doc["cameras"].items():
            k = str(k).strip()
            if not k:
                raise ValueError("camera key cannot be empty")
            if v is not None and v not in ids:
                raise ValueError(f"camera {k!r} is assigned to unknown person {v!r}")
            cams[k] = v
        out["cameras"] = cams
    if "homeTimezone" in doc:
        tz = doc["homeTimezone"]
        try:
            ZoneInfo(str(tz))
        except Exception:
            raise ValueError(f"unknown timezone: {tz!r}")
        out["homeTimezone"] = str(tz)
    if "convertVideos" in doc:
        if not isinstance(doc["convertVideos"], bool):
            raise ValueError("convertVideos must be true or false")
        out["convertVideos"] = doc["convertVideos"]
    return out


def update(patch: dict) -> dict:
    """Validate and apply a partial update (any subset of the top-level keys). Returns the new settings."""
    global _cur, _gen
    with _lock:
        old = get()
        new = validate(patch, old)
        if new != old:
            _write(new)
            _cur = new
            _gen += 1
        return copy.deepcopy(new)


def add_cameras(keys) -> None:
    """Make newly seen camera keys show up as unassigned (null)."""
    with _lock:
        cur = get()
        new = [k for k in keys if k and k not in cur["cameras"]]
        if new:
            update({"cameras": {**cur["cameras"], **{k: None for k in sorted(new)}}})


def tz() -> ZoneInfo:
    return ZoneInfo(get()["homeTimezone"])


def folders() -> list[str]:
    return get()["folders"]
