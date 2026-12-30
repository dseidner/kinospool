"""Earlier edits. A restore prepares a normal, revision-checked edit in the open tab."""
from __future__ import annotations

from datetime import datetime
import hashlib
import json
import re

from . import catalog as K, config as C, edits as E, library as L, longclips as LC, media as M, year as Y


def _read(proj, name, path):
    if not C.managed(path).is_file() or path.stat().st_nlink != 1:
        raise ValueError("Expected a regular edit file without links.")
    raw = path.read_bytes()
    data = json.loads(raw)
    if not isinstance(data, dict):
        raise ValueError("Invalid edit document.")
    required = ("longClips", "music") if name == "year" else ("clips",) if name == "longclips" else ("picks",)
    for key in required:
        rows = data.get(key)
        if not isinstance(rows, list) or any(not isinstance(row, dict) for row in rows):
            raise ValueError("Invalid edit list.")
    for key in ("hidden", "skip", "sequence"):
        rows = data.get(key, [])
        kind = dict if key == "sequence" else str
        if not isinstance(rows, list) or any(not isinstance(row, kind) for row in rows):
            raise ValueError("Invalid edit list.")
    if name == "year":
        for row in data["music"]:
            C.managed(Y.music_path(proj, row.get("file")))
        doc = Y.normalise(proj, data)
    else:
        for row in data[required[0]]:
            if not isinstance(row.get("source"), str) or not isinstance(row.get("crop", {}), dict):
                raise ValueError("Invalid source or crop.")
        if name != "longclips" and data.get("month", name) != name:
            raise ValueError("Wrong month.")
        doc = LC.normalise(data) if name == "longclips" else E.normalise(data, name)
    if any(len(doc[key]) != len(data[key]) for key in required):
        raise ValueError("Incomplete edits.")
    # Match the editor's JSON requirements before backing anything up.
    json.dumps(doc, allow_nan=False, ensure_ascii=False).encode()
    return doc, hashlib.sha256(raw).hexdigest()


def _summary(doc, current):
    if doc == current:
        return "Same as now"
    if "music" in doc:
        changes = []
        if any(doc.get(k) != current.get(k) for k in ("skip", "sequence", "longClips")):
            changes.append("timeline")
        if doc["music"] != current["music"]:
            changes.append("music")
        if any(doc[k] != current[k] for k in Y.DEFAULTS if k != "resolution"):
            changes.append("mix")
        if doc["resolution"] != current["resolution"]:
            changes.append(f'{doc["resolution"]}p')
        return "Changed " + ", ".join(changes)
    key, noun = ("clips", "clip") if "clips" in doc else ("picks", "pick")
    then = {p["id"]: p for p in doc[key]}
    now = {p["id"]: p for p in current[key]}
    common = then.keys() & now.keys()
    fields = (
        ("length", ("frames",)), ("start", ("inFrame",)), ("framing", ("crop", "fit")),
        ("sound", ("gain", "audioFadeIn", "audioFadeOut")), ("note", ("note",)),
        ("title", ("title",)), ("label", ("label",)), ("name", ("name",)),
        ("fades", ("fadeIn", "fadeOut")), ("smoothing", ("smooth",)),
        ("auto-pick status", ("draft",)), ("source", ("source",)),
    )
    changes = [label for label, keys in fields
               if any(then[i].get(k) != now[i].get(k) for i in common for k in keys)]
    # Inserting a pick renumbers its neighbours without changing their relative order.
    if ([i for i in then if i in common] != [i for i in now if i in common]
            or doc.get("customOrder") != current.get("customOrder")):
        changes.append("order")
    if doc.get("hidden") != current.get("hidden"):
        changes.append("removed clips")
    actions = []
    for ids, verb in ((then.keys() - now.keys(), "add"), (now.keys() - then.keys(), "remove")):
        if ids:
            actions.append(f"{verb} {len(ids)}")
    if changes:
        limit = 3 - len(actions)
        actions.append("change " + ", ".join(changes[:limit]) + (" and more" if len(changes) > limit else ""))
    count = f"{len(then)} {noun}{'s' if len(then) != 1 else ''} then"
    return count + " · Would " + ", ".join(actions)


def _picked_clip(proj, name):
    # A restored pick can bring back a clip the project's shape filter hides.
    clip = L.get_clip(name)
    day = proj.day_at(clip.date, clip.time)
    return {**clip.public(day), "label": proj.label_on(day), "strip": M.strip_meta(clip),
            "dense": M.strip_meta(clip, dense=True), "proxyReady": M.proxy_path(clip).exists()}


def history(proj, name, body=None):
    """List snapshots, or verify one under the save lock and back up the current file first.
    The tab does the replacement through the usual undo stack and PUT, which checks revision again."""
    if name == "year":
        path = proj.year_file
    elif name == "longclips":
        path = proj.long_clips_file
    elif name in proj.months():
        path = E.edits_path(proj, name)
    else:
        raise ValueError("Unknown edit list.")
    with E._lock:
        folder = C.managed(proj.history_dir)
        C.managed(path)
        if not path.exists():
            if body is not None:
                raise LookupError("The current file is missing.")
            return {"revision": E.file_revision(path), "versions": [], "unreadable": 0}
        try:
            current, revision = _read(proj, name, path)
        except (TypeError, AttributeError, OverflowError, ValueError, RecursionError) as e:
            raise ValueError("Could not read the current edits.") from e
        if body is not None and body.get("revision") != revision:
            raise LookupError("Another tab changed these edits.")
        entries, bad, latest = [], 0, None
        for candidate in sorted(folder.glob(path.stem + ".*.json"), reverse=True):
            stamp = candidate.name[len(path.stem) + 1:-5]
            if not re.fullmatch(r"[0-9]{8}-[0-9]{6}(-[0-9]{6})?", stamp):
                continue
            try:
                when = datetime.strptime(stamp, "%Y%m%d-%H%M%S" + ("-%f" if len(stamp) > 15 else ""))
                doc, digest = _read(proj, name, candidate)
                if "picks" in doc:
                    E._drop_moved(proj, doc, name)
                    # A moved pick can leave a gap in the old order. Compare what a save would keep.
                    for n, pick in enumerate(doc["picks"], 1):
                        pick["order"] = n
            except (OSError, TypeError, AttributeError, OverflowError, ValueError, RecursionError):
                bad += 1
                continue
            # No path from the client. Detect replacement of a file since the dialog opened.
            latest = latest or digest
            key = stamp + "-" + digest
            if body is not None and body.get("id") == key:
                result = {"doc": doc}
                if "picks" in doc:
                    visible, aside = L.split_picks(proj, name, doc["picks"])
                    sources = dict.fromkeys(p["source"] for p in visible)
                    result["pickedClips"] = [_picked_clip(proj, source) for source in sources]
                    result["setAside"] = {p["source"]: p["why"] for p in aside}
                    result["setAsideDays"] = {n: proj.day_of(e) for n in result["setAside"] if (e := K.get(n))}
                if latest != revision:
                    E.snapshot(proj, path, force=True, preserve=candidate)
                return result
            entries.append({"id": key, "time": when.strftime("%d %b %Y, %H:%M:%S"), "same": doc == current,
                            "summary": _summary(doc, current)})
        if body is not None:
            raise ValueError("That version changed or could not be read. Reopen the list and try again.")
        return {"revision": revision, "versions": entries, "unreadable": bad}
