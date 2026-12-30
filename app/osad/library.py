"""Clips as the app sees them: catalog entries (where, when, who) plus the technical probe (ffprobe + osadav info).

A Clip is the same for every project (its date and time are the wall clock). Which day and month it belongs to is
the project's answer (proj.day_of / proj.month_of), so everything below that groups clips takes the project."""
from __future__ import annotations
import hashlib, json, os, subprocess, threading
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, asdict
from datetime import date

from . import catalog as K
from . import config as C
from . import convert as V
from . import edits as E
from . import settings as ST

AUDIO_OK = {"aac", "pcm_s16le", "pcm_s24le", "pcm_s16be", "pcm_s24be", "alac", "mp3", "opus", "ac3", "pcm_f32le"}
INDEX_VERSION = 3   # the codecs above are known to decode. Another is tried once: see _sound
TECH = ("duration", "stored_w", "stored_h", "rotation", "clap", "upright_w", "upright_h", "vertical", "live", "hdr",
        "transfer", "fps", "audio_index", "audio_channels")


def _cache_name(name: str) -> str:
    """Leave room for frame ranges, versions, thread ids and temporary-file suffixes."""
    if len(name.encode()) <= 160:
        return name
    return "clip-" + hashlib.sha256(name.encode()).hexdigest()


@dataclass
class Clip:
    name: str            # = catalog id; stable, used in edit lists, cache filenames and URLs
    date: str            # YYYY-MM-DD (effective: overrides, else from the metadata)
    time: str            # HH:MM:SS
    who: str | None      # person id, or None when nobody is assigned
    duration: float
    stored_w: int
    stored_h: int
    rotation: int        # ffprobe display-matrix rotation (degrees)
    clap: dict | None    # clean aperture {w,h,hoff,voff} in stored pixels
    upright_w: int       # displayed size after clean aperture + rotation
    upright_h: int
    vertical: bool
    live: bool
    hdr: bool
    transfer: str
    fps: str
    audio_index: int | None   # absolute ffprobe stream index of the audio we use
    audio_channels: int
    size: int
    mtime: float
    path: str            # absolute path of the source file (read-only). To read pictures or sound, use file
    camera: str | None   # catalog cameraKey
    dateSource: str      # creationdate | utc | filetime (filetime = uncertain)
    overridden: list     # which of date/time/who come from user overrides
    orig: dict           # what the file / camera say, before overrides: {date, time, who}

    cache_version: int = 0
    audio_unsupported: str | None = None   # the codec of a sound track that cannot be decoded, when there is no other
    converted: str | None = None           # the key of its readable copy (convert.py), when macOS cannot open the file itself

    @property
    def file(self) -> str:
        """What to decode: the source, or its readable copy (made again if it was cleared)."""
        return V.ensure(self.path, self.converted) if self.converted else self.path

    @property
    def cache_stem(self) -> str:
        # Keep existing files until a scan detects a replacement.
        version = f".r{self.cache_version}" if self.cache_version else ""
        return f"{_cache_name(self.name)}.{int(self.mtime)}{version}"

    def public(self, day: str | None = None) -> dict:
        """The clip for the browser. `day` is the project day it belongs to (it differs from the wall-clock date
        when the project's day starts after midnight); `date` is then that day and `wallDate` the filmed date."""
        d = asdict(self)
        if d.pop("cache_version"):
            d["cacheVersion"] = self.cache_version
        d.pop("converted")
        d["wallDate"] = self.date
        if day:
            d["date"] = day
        d["sortKey"] = self.date + "T" + self.time + "_" + self.name
        return d


def _probe(path: str) -> dict:
    out = subprocess.run([C.FFPROBE, "-v", "error", "-print_format", "json", "-show_streams", "-show_format", path],
                         capture_output=True, text=True, timeout=60)
    return json.loads(out.stdout or "{}")


def _avinfo(path: str) -> dict:
    out = subprocess.run([str(C.OSADAV), "info", path], capture_output=True, text=True, timeout=60)
    try:
        return json.loads(out.stdout)
    except Exception:
        return {}


def _sound(path: str, streams: list[dict]) -> tuple[int | None, int, str | None]:
    """The first sound track ffmpeg can decode, as (stream index, channels, None). With sound but none that can be
    used, (None, 0, its codec), so that the clip can say so instead of passing for a silent one."""
    unusable = None
    for s in streams:
        if s.get("codec_type") != "audio":
            continue
        codec, index = s.get("codec_name") or s.get("codec_tag_string") or "unknown", int(s["index"])
        if codec not in AUDIO_OK:
            r = subprocess.run([C.FFMPEG, "-v", "error", "-i", path, "-map", f"0:{index}", "-t", "0.1", "-f", "null", "-"],
                               capture_output=True, timeout=60)
            if r.returncode:
                unusable = unusable or codec
                continue
        return index, int(s.get("channels") or 2), None
    return None, 0, unusable


def _tech(e: dict) -> dict | None:
    """Technical facts about a catalogued file, cached in cache/index/<id>.json while size and mtime match."""
    cache_file = C.INDEX_DIR / (_cache_name(e["id"]) + ".json")
    if cache_file.exists():
        try:
            d = json.loads(cache_file.read_text())
            if d.get("_v") == INDEX_VERSION and d["size"] == e["size"] and d["mtime"] == e["mtime"] \
                    and (d["audio_index"] is not None or "audio_unsupported" in d):   # silent in an older index: look again
                return d
        except Exception:
            pass
    path = V.ensure(e["path"], e["converted"]) if e.get("converted") else e["path"]
    info = _probe(path)
    streams = info.get("streams", [])
    vids = [s for s in streams if s.get("codec_type") == "video" and s.get("disposition", {}).get("attached_pic", 0) == 0]
    if not vids:
        return None
    v = max(vids, key=lambda s: int(s.get("width", 0)) * int(s.get("height", 0)))
    rot = 0
    for sd in v.get("side_data_list", []) or []:
        if "rotation" in sd:
            rot = int(round(float(sd["rotation"])))
    w, h = int(v["width"]), int(v["height"])
    av = _avinfo(path)
    clap = av.get("clap") if av else None
    cw, ch = (clap["w"], clap["h"]) if clap else (w, h)
    if abs(rot) % 180 == 90:
        uw, uh = ch, cw
    else:
        uw, uh = cw, ch
    fmt = info.get("format", {})
    tags = {k.lower(): v2 for k, v2 in (fmt.get("tags") or {}).items()}
    duration = float(av.get("duration") or fmt.get("duration") or v.get("duration") or 0)
    live = any("live-photo" in k for k in tags) or (duration < 4.0 and "com.apple.quicktime.content.identifier" in tags)
    audio_idx, ach, unusable = _sound(path, streams)
    if audio_idx is None and path != e["path"]:   # the copy leaves out sound that cannot be decoded: say so all the same
        unusable = _sound(e["path"], _probe(e["path"]).get("streams", []))[2]
    transfer = v.get("color_transfer", "") or ""
    # same file layout as before the catalog (name/date/time/who are stored but not read back)
    d = {"name": e["id"], "date": e["date"], "time": e["time"], "who": None, "duration": round(duration, 4),
         "stored_w": w, "stored_h": h, "rotation": rot, "clap": clap, "upright_w": int(round(uw)), "upright_h": int(round(uh)),
         "vertical": uh > uw, "live": live, "hdr": transfer in ("arib-std-b67", "smpte2084"), "transfer": transfer,
         "fps": v.get("avg_frame_rate", ""), "audio_index": audio_idx, "audio_channels": ach, "audio_unsupported": unusable,
         "size": e["size"], "mtime": e["mtime"], "_v": INDEX_VERSION}
    st = os.stat(e["path"])
    if (st.st_size, st.st_mtime) != (e["size"], e["mtime"]):   # replaced since the scan: true of another file, so not kept
        return d
    tmp = C.assert_not_source(cache_file.with_name(f"{cache_file.name}.{threading.get_ident()}.tmp"))
    tmp.write_text(json.dumps(d))
    tmp.replace(cache_file)
    return d


def clip_from(e: dict, cameras: dict) -> Clip | None:
    e = dict(e)   # as it is now: a scan can change the entry while the file is being read
    try:
        t = _tech(e)
    except (OSError, ValueError, OverflowError, subprocess.TimeoutExpired, V.ConvertError):
        return None   # unreadable, like a failed probe with no video stream
    # An older scan may have indexed a truncated stream with headers but no picture.
    if not t or min(t["stored_w"], t["stored_h"], t["upright_w"], t["upright_h"]) <= 0:
        return None
    eff = K.effective(e, cameras)
    return Clip(name=e["id"], date=eff["date"], time=eff["time"], who=eff["who"], **{k: t[k] for k in TECH}, audio_unsupported=t.get("audio_unsupported"),
                size=e["size"], mtime=e["mtime"], cache_version=int(e.get("cacheVersion", 0)), path=e["path"],
                converted=e.get("converted"), camera=e.get("cameraKey"),
                dateSource=e["dateSource"], overridden=eff["overridden"],
                orig={"date": e["date"], "time": e["time"], "who": cameras.get(e.get("cameraKey"))})


_clip_by_name: dict[str, Clip] = {}
_clip_gen = None
_clip_lock = threading.Lock()


def _fresh():
    """Drop cached Clips when the catalog or the settings changed (scan, overrides, camera mapping).
    Returns the generation the caller's Clips will be computed at (see _keep)."""
    global _clip_gen
    with _clip_lock:
        g = (K.generation(), ST.generation())
        if g != _clip_gen:
            _clip_by_name.clear()
            _clip_gen = g
        return g


def _keep(clips, g):
    """Cache Clips computed at generation g, unless something changed while they were being made (a probe can take
    a while): those may hold the old date, time or person and are just not cached."""
    with _clip_lock:
        if g == _clip_gen == (K.generation(), ST.generation()):
            for c in clips:
                _clip_by_name[c.name] = c


def _in_month(proj, month: str) -> list[dict]:
    """The catalog's clips whose project day is in this month and within the project's range."""
    return [e for e in K.entries() if (d := proj.day_of(e))[:7] == month and proj.in_range(d)]


def month_clips(proj, month: str) -> list[Clip]:
    g = _fresh()
    cams = ST.get()["cameras"]
    with ThreadPoolExecutor(max_workers=6) as ex:
        clips = [c for c in ex.map(lambda e: clip_from(e, cams), _in_month(proj, month)) if c]
    clips.sort(key=lambda c: (c.date, c.time, c.name))
    _keep(clips, g)
    return clips


def get_clip(name: str) -> Clip:
    if "/" in name or name.startswith("."):
        raise KeyError(name)
    g = _fresh()
    c = _clip_by_name.get(name)
    if c:
        return c
    e = K.get(name)
    if not e or e.get("missing"):
        raise KeyError(name)
    c = clip_from(e, ST.get()["cameras"])
    if not c:
        raise KeyError(name)
    _keep([c], g)
    return c


def shown(clips: list[Clip], orientation: str, picked=()) -> list[Clip]:
    """The clips the editor shows: those of the orientation the project shows (video.show), and every clip that has
    a pick, whatever its orientation (the filter only hides clips nobody picked)."""
    if orientation == "all":
        return list(clips)
    return [c for c in clips if c.vertical == (orientation == "vertical") or c.name in picked]


def month_shown(proj, month: str, clips: list[Clip] | None = None) -> list[Clip]:
    """The month's clips as the editor shows them: shown() with the month's own picks."""
    picked = {p["source"] for p in E.load(proj, month)["picks"]}
    return shown(month_clips(proj, month) if clips is None else clips, proj.orientation, picked)


def pick_problem(proj, name: str, month: str) -> str | None:
    """Why a pick's clip is not in this month (None = it is, and the pick is shown and rendered):
    "forgotten" (not in the catalog), "missing" (file gone), "moved" (now dated in another month),
    "outside" (its day is in this month but not in the project's range) or "unreadable". Which clips the project
    shows (video.show) is not among them: a picked clip is always shown and always rendered."""
    e = K.get(name)
    if not e:
        return "forgotten"
    if e.get("missing"):
        return "missing"
    day = proj.day_of(e)
    if day[:7] != month:
        return "moved"
    if not proj.in_range(day):
        return "outside"
    try:
        get_clip(name)
    except KeyError:
        return "unreadable"
    return None


def split_picks(proj, month: str, picks: list[dict]) -> tuple[list[dict], list[dict]]:
    """(picks whose clip is in the month, [{id, source, why}] for the others, which are kept but set aside:
    not rendered, measured or counted)."""
    ok, aside = [], []
    for p in picks:
        why = pick_problem(proj, p["source"], month)
        if why:
            aside.append({"id": p["id"], "source": p["source"], "why": why})
        else:
            ok.append(p)
    return ok, aside


def month_view(proj, month: str) -> dict:
    """The month as the editor shows it. "label" is the month's short name, for the page's own text; what the video's
    label reads is "label" on each clip (the project's pattern on the clip's project day). Clips of the orientation
    the project does not show are left out, unless they have a pick."""
    clips = month_clips(proj, month)
    orientation = proj.orientation
    vis = month_shown(proj, month, clips)
    m = int(month[5:])
    by_day = {}
    for c in vis:
        by_day.setdefault(proj.day_at(c.date, c.time), []).append(c)
    days = []
    for ds in proj.days(month):   # only the days within the range: a partial month starts or ends mid-month
        days.append({"date": ds, "weekday": date.fromisoformat(ds).strftime("%a"),
                     "clips": [{**c.public(ds), "label": proj.label_on(ds)} for c in by_day.get(ds, [])]})
    names = {c.name for c in vis}
    return {"month": month, "label": C.MONTHS[m - 1], "tab": proj.tab_names().get(month, f"{C.MONTHS[m - 1]} {month[:4]}"),
            "target": len(days) * proj.picks_per_day, "total": len(clips), "shown": len(vis), "orientation": orientation,
            "hiddenOrientation": len(clips) - len(vis),
            "hiddenNames": [c.name for c in clips if c.name not in names], "days": days}


def months_overview(proj) -> list[dict]:
    """The project's months, in order: {month, label (as in the video: "Mar"), tab (the tab's name: "Mar 2026" when
    the range has two Marches), files (clips on its in-range days), target (its in-range days times the project's
    picks per day; 0 when the project has no target)}."""
    counts = {m: 0 for m in proj.months()}
    for e in K.entries():
        d = proj.day_of(e)
        if d[:7] in counts and proj.in_range(d):
            counts[d[:7]] += 1
    tabs = proj.tab_names()
    return [{"month": k, "label": C.MONTHS[int(k[5:]) - 1], "tab": tabs[k], "files": v, "target": len(proj.days(k)) * proj.picks_per_day}
            for k, v in counts.items()]
