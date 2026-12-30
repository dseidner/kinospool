"""The full video: the months that have picks (plus any long clips), joined in order, with a soundtrack.

It was called the year video when a project was always one year, and the code keeps that name wherever a person does
not see it: this module, web/yearedit.js, edits/year.json, /api/p/<id>/year and the "year" fields of its payloads.
Renaming those would need a migration and change nothing a person sees.

The document lives in the project's edits/year.json (human-readable, like the month edit lists):

    {"skip": ["2026-03"],                               # months left out of the full video
     "longClips": [{"id": "lc_x1y2", "after": "end"}],  # long clips to include: "start", "end" or after a month ("2026-06")
     "sequence": [{"month": "2026-01"}, {"clip": "lc_x1y2"}, {"month": "2026-02"}],   # the play order, once something was dragged
     "music": [{"id": "m_ab12", "file": "Song.mp3", "in": 4.0, "out": 183.5, "gain": 0, "xfade": 3.0}],
     "musicStart": 0, "musicFadeIn": 0, "musicFadeOut": 4, "musicGain": -8, "clipGain": 0, "resolution": 2160}

The play order (order() below; web/yearedit.js yrOrder does the same): a document without "sequence" plays the months
in calendar order with each long clip where its "after" says, as it always did. "sequence" is written the first time
a month or a clip is dragged on the Video lane, and then holds every month of the project and every included clip.
`skip` and `longClips` go on saying what is in the video; "sequence" only says where. What it does not list is placed:
a month right after the nearest earlier month in it (before the nearest later one when there is none), a clip by its
"after".

Music tracks play one after another. `in`/`out` trim a track (seconds of the file), `xfade` is how long it
crossfades into the next one (equal-power), `gain` its own level in dB. `musicStart` is where the first track
starts in the video; `musicFadeIn`/`musicFadeOut` shape the two ends of the soundtrack (the end fade also
applies where the video ends before the music does). `musicGain` and `clipGain` set the soundtrack against the
clips' own sound; both are always in the mix, behind a limiter.

The video is not re-cut: the export joins the very segments the month renders are made of (4K copies them as
they are; 1080p and 720p scale them down in one pass) and mixes the sound once, sample-exact.
"""
from __future__ import annotations
import hashlib, json, os, re, shutil, subprocess, tempfile, threading, time, unicodedata, uuid
from array import array
from datetime import datetime
from pathlib import Path

from . import config as C
from . import edits as E
from . import library as L
from . import longclips as LC
from . import render as R

AUDIO_EXT = (".mp3", ".m4a", ".aac", ".wav", ".aif", ".aiff", ".flac", ".ogg", ".opus")
RESOLUTIONS = {720: "720p", 1080: "1080p", 2160: "4k"}
PEAKS_PER_SEC = 25
MIX_VERSION = "y1"
DEFAULTS = {"musicStart": 0.0, "musicFadeIn": 0.0, "musicFadeOut": 4.0, "musicGain": -8.0, "clipGain": 0.0, "resolution": 2160}
_lock = E._lock


def out_size(proj, res: int) -> tuple[int, int]:
    """Frame size for a resolution name: the short side is 720/1080/2160, whichever way the video stands."""
    w, h = proj.out_size()
    long = int(round(res * max(w, h) / min(w, h) / 2)) * 2
    return (res, long) if w <= h else (long, res)


def out_path(proj, res: int) -> Path:
    """Where the export of a size is kept: renders/full-4k.mp4, full-1080p.mp4, full-720p.mp4. Neither the project's
    name nor a year is in it, so renaming the project or moving its range never leaves a file behind. (The name a
    person gets when saving it from the browser is made from the project's name: server.year_file.)"""
    return proj.renders_dir / f"full-{RESOLUTIONS[res]}.mp4"


_adopt_lock = threading.Lock()


def export_file(proj, res: int) -> Path:
    """out_path(), after taking over an export from before the files were called full-<size>.mp4: a
    renders/<year>-year-<size>.mp4 is renamed to the new name, with its sidecar, when no file has the new name yet.
    The export's key does not hold the file's name, so an export that was current stays current. With several old
    files of one size (the range was moved between exports) the newest is taken and the others are left as they are.
    Everything that reads or writes the export goes through here."""
    out = out_path(proj, res)
    if out.exists():
        return out
    with _adopt_lock:
        try:
            olds = [] if out.exists() else [p for p in proj.renders_dir.glob(f"[0-9][0-9][0-9][0-9]-year-{RESOLUTIONS[res]}.mp4") if p.is_file()]
            if olds:
                old = max(olds, key=lambda p: p.stat().st_mtime)
                side, old_side = C.assert_not_source(out).with_suffix(".json"), old.with_suffix(".json")
                # The sidecar is copied first and the old one removed last, so at every point the video has its own
                # sidecar beside it: if the video cannot be renamed, the copy is taken away and the old pair is as it was.
                had = old_side.is_file()
                if had:
                    # Copy onto a fresh inode. A leftover sidecar could link to a source file.
                    with tempfile.NamedTemporaryFile(dir=side.parent, delete=False) as f:
                        staged = Path(f.name)
                    try:
                        shutil.copy2(old_side, staged)
                        staged.replace(side)
                    finally:
                        staged.unlink(missing_ok=True)
                else:
                    side.unlink(missing_ok=True)   # left by something else: it says nothing about this video
                try:
                    os.replace(old, out)
                except OSError:
                    if had:
                        side.unlink(missing_ok=True)
                    raise
                if had:
                    old_side.unlink(missing_ok=True)
        except OSError:
            pass   # it stays where it is, and the export counts as not made
    return out


# ---------------------------------------------------------------- music files
_info: dict[str, tuple] = {}   # by the file's full path: two projects can each have a "Song.mp3"


def music_path(proj, name: str) -> Path:
    if not name or "/" in name or name.startswith(".") or not name.lower().endswith(AUDIO_EXT):
        raise ValueError("bad music file name")
    return proj.music_dir / name


def music_info(proj, name: str) -> dict | None:
    """{file, duration, size, mtime} of a file in the project's music folder, or None when it is missing or not audio."""
    try:
        p = music_path(proj, name)
        st = p.stat()
    except (ValueError, OSError):
        return None
    hit = _info.get(str(p))
    if hit and hit[0] == (st.st_mtime, st.st_size):
        return hit[1]
    r = subprocess.run([C.FFPROBE, "-v", "error", "-select_streams", "a:0", "-show_entries", "format=duration:stream=codec_name",
                        "-of", "json", str(p)], capture_output=True, text=True)
    info = None
    try:
        d = json.loads(r.stdout)
        dur = float(d["format"]["duration"])
        if d.get("streams") and dur > 0:
            info = {"file": name, "duration": round(dur, 3), "size": st.st_size, "mtime": st.st_mtime}
    except Exception:
        pass
    _info[str(p)] = ((st.st_mtime, st.st_size), info)
    return info


def music_files(proj) -> list[dict]:
    if not proj.music_dir.is_dir():
        return []
    out = []
    for p in sorted(proj.music_dir.iterdir(), key=lambda p: p.name.lower()):
        if p.is_file() and not p.name.startswith(".") and p.name.lower().endswith(AUDIO_EXT):
            i = music_info(proj, p.name)
            if i:
                out.append(i)
    return out


def clean_name(name: str) -> str:
    name = unicodedata.normalize("NFC", os.path.basename(str(name).replace("\\", "/"))).strip()
    name = re.sub(r"[\x00-\x1f/:]+", " ", name).strip(" .")
    stem, ext = os.path.splitext(name)
    if ext.lower() not in AUDIO_EXT:
        raise ValueError("not a sound file the editor knows (" + ", ".join(e[1:] for e in AUDIO_EXT) + ")")
    return (stem[:120].strip() or "track") + ext.lower()


def add_music(proj, name: str, tmp: Path) -> dict:
    """Move an uploaded file into the project's music folder. The same file added twice is kept once."""
    name = clean_name(name)
    stem, ext = os.path.splitext(name)
    size, n = tmp.stat().st_size, 1
    with _lock:
        proj.music_dir.mkdir(parents=True, exist_ok=True)
        while True:
            p = proj.music_dir / name
            if not p.exists():
                break
            if p.stat().st_size == size and p.read_bytes() == tmp.read_bytes():
                tmp.unlink(missing_ok=True)
                return music_info(proj, name)
            n += 1
            name = f"{stem} ({n}){ext}"
        os.replace(tmp, C.assert_not_source(p))
    info = music_info(proj, name)
    if not info:
        p.unlink(missing_ok=True)
        _info.pop(str(p), None)
        raise ValueError("that file has no sound the editor can read")
    return info


def peaks(proj, name: str) -> dict:
    """The waveform of a music file: one peak (0..1) per 1/25 s, cached."""
    info = music_info(proj, name)
    if not info:
        raise KeyError(name)
    key = hashlib.sha1(f"{name}|{info['mtime']}|{info['size']}|{PEAKS_PER_SEC}".encode()).hexdigest()[:16]
    cache = C.PEAK_DIR / f"{key}.json"
    if cache.exists():
        return json.loads(cache.read_text())
    rate = 4000
    r = subprocess.run([C.FFMPEG, "-v", "error", "-i", str(music_path(proj, name)), "-map", "0:a:0", "-ac", "1", "-ar", str(rate),
                        "-f", "s16le", "pipe:1"], capture_output=True)
    if r.returncode != 0:
        raise RuntimeError("could not read the sound: " + r.stderr.decode(errors="replace")[-400:])
    a = array("h")
    a.frombytes(r.stdout[: len(r.stdout) // 2 * 2])
    step = rate // PEAKS_PER_SEC
    pk = []
    for i in range(0, len(a), step):
        c = a[i:i + step]
        pk.append(round(max(max(c), -min(c)) / 32768, 3))
    out = {"file": name, "duration": info["duration"], "perSec": PEAKS_PER_SEC, "peaks": pk}
    tmp = cache.with_name(f".{cache.name}.{threading.get_ident()}.tmp")
    tmp.write_text(json.dumps(out, separators=(",", ":")))
    tmp.replace(cache)
    return out


# ---------------------------------------------------------------- the document
def normalise(proj, doc: dict) -> dict:
    doc = doc if isinstance(doc, dict) else {}
    n = E._num
    months = proj.months()
    out = {"format": "osad-year/1", "year": proj.year,
           "skip": sorted({m for m in doc.get("skip", []) if m in months}) if isinstance(doc.get("skip"), list) else [],
           "longClips": [], "music": []}
    seen = set()
    for x in doc.get("longClips") if isinstance(doc.get("longClips"), list) else []:
        if isinstance(x, dict) and LC._ok_id(str(x.get("id") or "")) and x["id"] not in seen:
            seen.add(x["id"])
            after = x.get("after")
            out["longClips"].append({"id": x["id"], "after": after if after in ("start", *months) else "end"})
    seen = set()
    for t in doc.get("music") if isinstance(doc.get("music"), list) else []:
        if not isinstance(t, dict):
            continue
        f = str(t.get("file") or "")
        try:
            music_path(proj, f)
        except ValueError:
            continue
        tid = str(t.get("id") or "")
        if not LC._ok_id(tid) or tid in seen:
            tid = "m_" + uuid.uuid4().hex[:8]
        seen.add(tid)
        info = music_info(proj, f)
        dur = info["duration"] if info else None   # a missing file keeps its numbers as they are
        t_in = n(t.get("in"), 0, 0, None if dur is None else max(0, dur - 0.5))
        t_out = n(t.get("out"), dur if dur is not None else t_in + 1, t_in + 0.5, dur)
        out["music"].append({"id": tid, "file": f, "in": round(t_in, 3), "out": round(t_out, 3),
                             "gain": round(n(t.get("gain"), 0, -24, 12), 1), "xfade": round(n(t.get("xfade"), 3, 0, 30), 2)})
    if isinstance(doc.get("sequence"), list):   # only kept when it is there: an untouched document stays as it was
        seq, seen, clips = [], set(), {x["id"] for x in out["longClips"]}
        for x in doc["sequence"]:
            if not isinstance(x, dict):
                continue
            it = ("month", x.get("month")) if "month" in x else ("clip", x.get("clip"))
            if isinstance(it[1], str) and it not in seen and it[1] in (months if it[0] == "month" else clips):
                seen.add(it)
                seq.append({it[0]: it[1]})
        out["sequence"] = seq
    out["musicStart"] = round(n(doc.get("musicStart"), DEFAULTS["musicStart"], 0, 3600), 3)
    out["musicFadeIn"] = round(n(doc.get("musicFadeIn"), DEFAULTS["musicFadeIn"], 0, 30), 2)
    out["musicFadeOut"] = round(n(doc.get("musicFadeOut"), DEFAULTS["musicFadeOut"], 0, 30), 2)
    out["musicGain"] = round(n(doc.get("musicGain"), DEFAULTS["musicGain"], -40, 6), 1)
    out["clipGain"] = round(n(doc.get("clipGain"), DEFAULTS["clipGain"], -40, 6), 1)
    try:
        res = int(doc.get("resolution"))
    except (TypeError, ValueError):
        res = DEFAULTS["resolution"]
    out["resolution"] = res if res in RESOLUTIONS else DEFAULTS["resolution"]
    return out


def load(proj) -> dict:
    f = proj.year_file
    with _lock:
        if not f.exists():
            return normalise(proj, {})
        return normalise(proj, json.loads(f.read_text()))


def save(proj, doc: dict) -> dict:
    with _lock:
        doc = normalise(proj, doc)
        doc["updated"] = datetime.now().isoformat(timespec="seconds")
        p = C.assert_not_source(proj.year_file)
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


# ---------------------------------------------------------------- what the video is made of
def month_info(proj, month: str, files: int = 0) -> dict:
    """A month as the full video sees it. "label" is the month's name as its tab has it: "Mar", or "Mar 2026" when
    the project's range has two Marches. "stills" is each pick in play order, [{id, source, frame, frames, x, y}]: what
    the timeline's block shows of it (its first frame, about where its crop looks) and what a double click opens."""
    picks, aside = ([], [])
    if E.edits_path(proj, month).exists():
        picks, aside = L.split_picks(proj, month, E.load(proj, month)["picks"])
    frames = sum(p["frames"] for p in picks)
    key = R.month_key(proj, picks) if picks else None
    state = R.month_render_state(proj, month, picks)
    name = C.MONTHS[int(month[5:]) - 1]
    return {"month": month, "label": proj.tab_names().get(month, f"{name} {month[:4]}"), "files": files, "picks": len(picks), "aside": len(aside),
            "frames": frames, "key": key, "render": state,
            "stills": [{"id": p["id"], "source": p["source"], "frame": p["inFrame"], "frames": p["frames"], "x": p["crop"]["x"], "y": p["crop"]["y"]} for p in picks]}


def order(months: list[str], doc: dict) -> list[tuple[str, str]]:
    """Every month of the project and every long clip of the document, in play order: [("month", "2026-01"),
    ("long", "lc_x1y2"), ...]. Months without picks and skipped months are in it too (they have a place, they are
    just not played); sequence() leaves them out. web/yearedit.js (yrOrder) does the same: keep the two alike."""
    clips = [x["id"] for x in doc["longClips"]]
    after = {x["id"]: x["after"] for x in doc["longClips"]}
    stored = doc.get("sequence")
    if stored is None:   # as before there was a stored order
        out = [("long", c) for c in clips if after[c] == "start"]
        for m in months:
            out.append(("month", m))
            out += [("long", c) for c in clips if after[c] == m]
        return out + [("long", c) for c in clips if after[c] == "end"]
    out = []
    for x in stored:
        it = ("month", x["month"]) if "month" in x else ("long", x["clip"])
        if it not in out and it[1] in (months if it[0] == "month" else after):
            out.append(it)
    for m in months:   # in calendar order, so that several new months follow one another
        if ("month", m) in out:
            continue
        there = [it[1] for it in out if it[0] == "month"]
        earlier, later = [x for x in there if x < m], [x for x in there if x > m]
        if earlier:
            out.insert(out.index(("month", max(earlier))) + 1, ("month", m))
        elif later:
            out.insert(out.index(("month", min(later))), ("month", m))
        else:
            out.append(("month", m))
    for c in clips:    # a clip that was included without being placed: where its "after" says, behind the clips already there
        if ("long", c) in out:
            continue
        a = after[c]
        if a == "end" or ("month", a) not in out and a != "start":
            out.append(("long", c))
            continue
        i = 0 if a == "start" else out.index(("month", a)) + 1
        while i < len(out) and out[i][0] == "long":
            i += 1
        out.insert(i, ("long", c))
    return out


def long_info(proj, lc: dict) -> dict | None:
    """A long clip as the full video sees it, or None when its source file is not available (it cannot be part of
    the video then)."""
    try:
        clip = L.get_clip(lc["source"])
        key, state = LC.render_key(lc, clip, proj.fmt), LC.render_state(proj, lc)
    except KeyError:
        return None
    return {"kind": "long", "id": lc["id"], "label": lc["name"] or "Long clip", "frames": lc["frames"], "key": key,
            "render": {**state, "frames": lc["frames"] if state["current"] else 0}, "url": f"/p/{proj.id}/renders/clips/{lc['id']}.mp4",
            "aspect": round(clip.upright_w / clip.upright_h, 4) if clip.upright_h else 1}


def sequence(proj, doc: dict, months: list[dict] | None = None) -> list[dict]:
    """The video in play order: [{kind: month|long, id, label, frames, start (frames), key, render, url}]."""
    months = months or [month_info(proj, m) for m in proj.months()]
    by_month = {m["month"]: m for m in months}
    lcs = {c["id"]: c for c in LC.load(proj)["clips"]}
    items = []
    for kind, i in order(proj.months(), doc):
        if kind == "month":
            m = by_month.get(i)
            if m and m["picks"] and i not in doc["skip"]:
                items.append({"kind": "month", "id": i, "label": m["label"], "frames": m["frames"], "key": m["key"],
                              "render": m["render"], "url": f"/p/{proj.id}/renders/{i}.mp4"})
        elif i in lcs:
            it = long_info(proj, lcs[i])
            if it:
                it.pop("aspect")
                items.append(it)
    at = 0
    for it in items:
        it["start"] = at
        at += it["frames"]
    return items


def music_layout(proj, doc: dict, total: float) -> list[dict]:
    """Where each music track sits in the video (seconds): [{id, file, start, len, src (offset in the file), fin, fout, gain}].
    web/yearedit.js (yrLayout) does the same sums for the preview; keep the two alike."""
    tracks = [(t, music_info(proj, t["file"])) for t in doc["music"]]
    tracks = [t for t, i in tracks if i]
    out, at, prev_x = [], doc["musicStart"], 0.0
    for i, t in enumerate(tracks):
        ln = t["out"] - t["in"]
        nxt = tracks[i + 1] if i + 1 < len(tracks) else None
        x = min(t["xfade"], ln / 2, (nxt["out"] - nxt["in"]) / 2) if nxt else 0.0
        fin = prev_x if i else min(doc["musicFadeIn"], ln / 2)
        fout = x if nxt else min(doc["musicFadeOut"], ln / 2)
        if at < total:
            out.append({"id": t["id"], "file": t["file"], "start": at, "len": min(ln, total - at), "full": ln, "src": t["in"],
                        "fin": fin, "fout": fout, "gain": t["gain"]})
        at += ln - x
        prev_x = x
    return out


def export_key(proj, doc: dict, items: list[dict], res: int) -> str:
    music = [{**{k: t[k] for k in ("file", "in", "out", "gain", "xfade")}, "sig": [i["mtime"], i["size"]]}
             for t in doc["music"] if (i := music_info(proj, t["file"]))]
    blob = json.dumps({"v": [MIX_VERSION, R.render_version(proj.render_quality)], "res": res, "items": [[it["kind"], it["key"]] for it in items], "music": music,
                       "mix": [doc[k] for k in ("musicStart", "musicFadeIn", "musicFadeOut", "musicGain", "clipGain")]}, sort_keys=True)
    return hashlib.sha1(blob.encode()).hexdigest()[:20]


def export_state(proj, doc: dict, items: list[dict], res: int) -> dict:
    out = export_file(proj, res)
    w, h = out_size(proj, res)
    base = {"resolution": res, "name": RESOLUTIONS[res], "width": w, "height": h, "file": out.name}
    if not out.exists():
        return {**base, "exists": False, "mtime": None, "current": False}
    current = False
    try:
        current = bool(items) and json.loads(out.with_suffix(".json").read_text()).get("key") == export_key(proj, doc, items, res)
    except Exception:
        pass
    return {**base, "exists": True, "mtime": out.stat().st_mtime, "current": current, "size": out.stat().st_size}


def view(proj, doc: dict | None = None) -> dict:
    """Everything the full video's editor shows."""
    # A completed job stops browser polling, so check files after sampling its state.
    job = jobs.get(proj.id)
    status = job.status() if job else {"state": "idle"}
    doc = doc or load(proj)
    files = {m["month"]: m["files"] for m in L.months_overview(proj)}
    months = [month_info(proj, m, files.get(m, 0)) for m in proj.months()]
    items = sequence(proj, doc, months)
    lcs = []   # every long clip of the project, in the video or not (the editor's Clips panel; it works the order out itself)
    for c in LC.load(proj)["clips"]:
        it = long_info(proj, c)
        lcs.append({"id": c["id"], "name": c["name"] or "Long clip", "frames": c["frames"], "available": bool(it), "source": c["source"],
                    "inFrame": c["inFrame"], **({k: it[k] for k in ("render", "url", "aspect")} if it else {})})
    return {"doc": doc, "year": proj.year, "fps": C.FPS, "width": proj.out_size()[0], "height": proj.out_size()[1], "months": months, "sequence": items,
            "totalFrames": sum(it["frames"] for it in items), "longClips": lcs, "musicFiles": music_files(proj),
            "musicFolder": C.short(proj.music_dir),
            "exports": [export_state(proj, doc, items, r) for r in RESOLUTIONS], "job": status}


# ---------------------------------------------------------------- render
def mix_filters(doc: dict, total_frames: int, n_music_inputs: list[dict]) -> tuple[list[str], bool]:
    """The audio half of the export's filter graph. Input 0 is the joined clips; inputs 1.. are the music
    tracks in n_music_inputs order (as music_layout gives them). Ends in [a]. Returns (filters, uses a limiter)."""
    sr = 48000
    nsamp = total_frames * C.SAMPLES_PER_FRAME
    total = total_frames / C.FPS
    parts = [f"[0:a]aresample={sr},aformat=sample_fmts=fltp:channel_layouts=stereo,volume={doc['clipGain']:+.1f}dB[clips]"]
    names = []
    for k, t in enumerate(n_music_inputs, start=1):
        f = [f"aresample={sr}", "aformat=sample_fmts=fltp:channel_layouts=stereo",
             f"atrim=start={t['src']:.4f}:end={t['src'] + t['len']:.4f}", "asetpts=PTS-STARTPTS"]
        if t["gain"]:
            f.append(f"volume={t['gain']:+.1f}dB")
        if t["fin"] > 0:
            f.append(f"afade=t=in:st=0:d={t['fin']:.4f}:curve=qsin")
        if t["fout"] > 0 and t["full"] - t["fout"] < t["len"]:   # its own ending (a track cut off by the end of the video has none)
            f.append(f"afade=t=out:st={t['full'] - t['fout']:.4f}:d={t['fout']:.4f}:curve=qsin")
        if t["start"] > 0:
            f.append(f"adelay={int(round(t['start'] * sr))}S:all=1")
        parts.append(f"[{k}:a]{','.join(f)}[m{k}]")
        names.append(f"[m{k}]")
    if not names:
        limit = doc["clipGain"] > 0
        tail = "alimiter=limit=0.89:level=false:latency=true," if limit else ""
        parts.append(f"[clips]{tail}aformat=sample_fmts=fltp,apad,atrim=end_sample={nsamp},asetpts=N/SR/TB[a]")
        return parts, limit
    bus = "".join(names) + (f"amix=inputs={len(names)}:normalize=0:dropout_transition=0:duration=longest," if len(names) > 1 else "")
    bus += f"volume={doc['musicGain']:+.1f}dB"
    fo = min(doc["musicFadeOut"], total)
    if fo > 0:   # the video ends: the soundtrack fades out with it, wherever the music is by then
        bus += f",afade=t=out:st={total - fo:.4f}:d={fo:.4f}:curve=qsin"
    parts.append(bus + "[music]")
    parts.append("[clips][music]amix=inputs=2:normalize=0:dropout_transition=0:duration=first,"
                 "alimiter=limit=0.89:level=false:latency=true:attack=5:release=80,"
                 f"apad,atrim=end_sample={nsamp},asetpts=N/SR/TB[a]")
    return parts, True


def _required_sequence(proj, doc):
    items = sequence(proj, doc)
    if items:
        return items
    for kind, key in order(proj.months(), doc):
        if kind == "month" and key not in doc["skip"]:
            picks = E.load(proj, key)["picks"]
            if picks:
                raise RuntimeError(f"No clips available for the full video. First set aside: {picks[0]['source']}")
        if kind == "long" and (lc := LC.find(proj, key)):
            raise RuntimeError(f"No clips available for the full video. First set aside: {lc['source']}")
    raise RuntimeError("Nothing to put in the full video yet: no included month has picks.")


class YearJob:
    """what = "months": render every included month (and long clip) that is missing or out of date.
       what = "export": that, then join everything and mix the soundtrack into the export's file."""

    def __init__(self, proj, what: str, res: int, start_month, start_long=None):
        """start_month(proj, month) and start_long(proj, lc_id) start (or join) that render and return its job."""
        self.proj = proj   # held for the life of the job (its own thread, long after the request that started it)
        self.what, self.res, self.start_month, self.start_long = what, res, start_month, start_long
        self.state, self.message = "queued", ""
        self.done = self.total = 0
        self.started, self.finished = time.time(), None
        self.output = None
        self.lock = threading.Lock()

    def status(self) -> dict:
        with self.lock:
            return {"what": self.what, "resolution": self.res, "state": self.state, "message": self.message,
                    "progress": min(1, self.done / self.total) if self.total else 0,
                    "elapsed": round((self.finished or time.time()) - self.started, 1), "output": self.output}

    def run(self):
        try:
            self._run()
            with self.lock:
                self.done = self.total
                self.state, self.finished = "done", time.time()
        except Exception as e:
            with self.lock:
                self.state, self.message, self.finished = "error", str(e)[-2000:], time.time()

    def _say(self, msg: str):
        with self.lock:
            self.state, self.message = "rendering", msg

    def _follow(self, sub, base: int, frames: int):
        """Wait for a month or long-clip job, showing its progress as part of this one."""
        while True:
            s = sub.status()
            with self.lock:
                self.done = base + int(frames * min(1, s.get("progress") or 0))
            if s["state"] not in ("queued", "rendering"):
                return s
            time.sleep(0.3)

    def _run(self):
        proj = self.proj
        doc = load(proj)
        items = _required_sequence(proj, doc)
        todo = [it for it in items if not it["render"]["current"]]
        final = sum(it["frames"] for it in items) if self.what == "export" else 0
        with self.lock:
            self.total = sum(it["frames"] for it in todo) + final + 1
        base = 0
        for n, it in enumerate(todo, start=1):
            self._say(f"Rendering {it['label']} ({n} of {len(todo)})")
            for _ in (1, 2):   # a render that was already running may predate the latest edit: go round once more
                if it["kind"] == "month":
                    sub = self.start_month(proj, it["id"])
                elif self.start_long:
                    sub = self.start_long(proj, it["id"])
                else:
                    sub = LC.LongJob(proj, it["id"])
                    threading.Thread(target=sub.run, daemon=True).start()
                s = self._follow(sub, base, it["frames"])
                if s["state"] == "error":
                    raise RuntimeError(f"{it['label']} could not be rendered:\n{s['message']}")
                now = month_info(proj, it["id"])["render"] if it["kind"] == "month" else LC.render_state(proj, LC.find(proj, it["id"]) or {"id": it["id"]})
                if now["current"]:
                    break
            base += it["frames"]
        if self.what != "export":
            self._say(f"Rendered {len(todo)} of the video's parts" if todo else "Every month is already up to date")
            return
        # the picks may have changed while months rendered: join what is there now
        doc = load(proj)
        items = _required_sequence(proj, doc)
        total_frames = sum(it["frames"] for it in items)
        self._say("Collecting the clips")
        segs = []
        for it in items:
            if it["kind"] == "month":
                picks = L.split_picks(proj, it["id"], E.load(proj, it["id"])["picks"])[0]
                segs += [R.render_segment(p, R.pick_label(proj, p), proj.fmt) for p in picks]   # cut already: these come straight from the cache
            else:
                lc = LC.find(proj, it["id"])
                if not lc:
                    raise RuntimeError(f"{it['label']} was removed while the full video was being prepared")
                segs.append(LC.render_segment(lc, proj.fmt))
        music = music_layout(proj, doc, total_frames / C.FPS)
        w, h = out_size(proj, self.res)
        out = C.assert_not_source(export_file(proj, self.res))   # an export under the old name is taken over, then replaced
        out.parent.mkdir(parents=True, exist_ok=True)
        tmp = out.with_name(f".{out.stem}.{threading.get_ident()}.tmp.mp4")
        cmd = []
        for t in music:
            cmd += ["-i", str(music_path(proj, t["file"]))]
        parts, _ = mix_filters(doc, total_frames, music)
        if (w, h) == proj.out_size():
            vmap, vcodec = "0:v:0", ["-c:v", "copy"]
            self._say("Joining the months and mixing the sound")
        else:
            parts.append(f"[0:v]scale={w}:{h}:flags=lanczos+accurate_rnd+full_chroma_int,setsar=1,format=yuv420p[v]")
            vmap = "[v]"
            # the hardware encoder at the Settings quality, like the months: measured 4-6x faster than libx265 CRF 18 here,
            # the same quality at q 75 for ~1.3x the size
            vcodec = ["-r", str(C.FPS), *R.vcodec(proj.render_quality, gop=60)]
            self._say(f"Scaling to {RESOLUTIONS[self.res]} and mixing the sound")
        cmd += ["-filter_complex", ";".join(parts), "-map", vmap, "-map", "[a]", *vcodec, "-c:a", "aac", "-b:a", "256k", "-ar", "48000",
                "-ac", "2", "-tag:v", "hvc1", "-movflags", "+faststart", "-video_track_timescale", "30000",
                "-metadata", f"title={proj.name}", str(tmp)]
        with R.concat_input(segs) as inputs, tempfile.TemporaryFile() as err:
            cmd = [C.FFMPEG, "-v", "error", "-y", "-progress", "pipe:1", "-nostats", *inputs, *cmd]
            ff = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=err, text=True)
            for line in ff.stdout:
                if line.startswith("frame="):
                    try:
                        with self.lock:
                            self.done = base + min(total_frames, int(line.split("=")[1]))
                    except ValueError:
                        pass
            ff.wait()
            if ff.returncode != 0:
                err.seek(0)
                tmp.unlink(missing_ok=True)
                raise RuntimeError("the export failed: " + err.read().decode(errors="replace")[-1500:])
        cnt = R.probe_frames(tmp)
        if cnt != total_frames:
            tmp.unlink(missing_ok=True)
            raise RuntimeError(f"the export has {cnt} frames, expected {total_frames}")
        side = out.with_suffix(".json")
        side.unlink(missing_ok=True)
        tmp.replace(out)
        stmp = side.with_name(f".{side.name}.{threading.get_ident()}.tmp")
        stmp.write_text(json.dumps({"key": export_key(proj, doc, items, self.res), "frames": total_frames,
                                    "parts": [it["label"] for it in items], "music": [t["file"] for t in music]}))
        stmp.replace(side)
        nm = sum(1 for it in items if it["kind"] == "month")
        with self.lock:
            self.output = C.short(out)
            self.message = (f"{nm} month{'s' * (nm != 1)}, {total_frames / C.FPS:.0f} s, {w}×{h}"
                            + (f", {len(music)} music track{'s' * (len(music) != 1)}" if music else ", no music"))


jobs: dict[str, YearJob] = {}   # project id -> its latest job
_job_lock = threading.Lock()


def start(proj, what: str, res: int, start_month, start_long=None) -> dict:
    """Start the project's job unless it has one running (then that one's status comes back)."""
    if what not in ("months", "export") or res not in RESOLUTIONS:
        raise ValueError("bad request")
    with _job_lock:
        job = jobs.get(proj.id)
        if not (job and job.state in ("queued", "rendering")):
            job = jobs[proj.id] = YearJob(proj, what, res, start_month, start_long)
            threading.Thread(target=job.run, daemon=True).start()
        return job.status()
