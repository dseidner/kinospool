"""Starlette app: JSON API + static frontend. Binds to 127.0.0.1 only (see run.sh).

Routes are of two kinds. Library routes (/api/settings, /api/scan, /api/catalog,
/api/strip/..., /api/frame/..., /api/proxy/..., /api/loop/..., /api/overrides, /api/videos/...) are about the footage, which every project shares.
Project routes carry the project id: /api/p/{pid}/... and /p/{pid}/renders/.... The server keeps no "current project",
so a browser tab can only ever save into the project its own URLs name. A project id that is not a project, and a
month that is not one of the project's months (malformed, or outside its range), are 404.

With no data folder (config.ready() is false) only the page itself, GET /api/projects and what the first-run screen
needs (POST /api/data, which makes the data folder, and POST /api/choose-folder) answer; everything else is 409.

Only this machine's own pages are answered (LocalOnly, at the end): a request must be addressed to the server as
127.0.0.1, localhost or [::1], and one that changes anything must not come from another site. Otherwise 403."""
from __future__ import annotations
import asyncio, contextlib, fcntl, hashlib, json, os, re, shutil, subprocess, sys, tempfile, threading
from html import escape
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from starlette.applications import Starlette
from starlette.concurrency import run_in_threadpool
from starlette.exceptions import HTTPException
from starlette.requests import Request
from starlette.responses import FileResponse, JSONResponse, Response
from starlette.routing import Mount, Route
from starlette.staticfiles import StaticFiles

from . import catalog as K
from . import config as C
from . import edits as E
from . import library as L
from . import longclips as LC
from . import media as M
from . import project as P
from . import render as R
from . import settings as ST
from . import storage
from . import suggest as SG
from . import year as Y
from . import transaction as TX
from .render import RenderJob

proxyq = M.ProxyQueue(workers=4)   # measured: 4 is ~25 % faster than 2, 6 adds nothing
suggestq = SG.SuggestQueue(workers=2)
loudpool = ThreadPoolExecutor(max_workers=8)   # short ffmpeg volumedetect runs, one per pick
render_jobs: dict[tuple[str, str], RenderJob] = {}   # (project id, month) -> that month's latest render
_render_lock = threading.Lock()


async def _body(request, *, require_object=True):
    raw = bytearray()
    async for chunk in request.stream():
        if len(raw) + len(chunk) > 8 * 1024**2:
            raise HTTPException(413, "JSON body exceeds 8 MiB")
        raw.extend(chunk)
    try:
        doc = json.loads(raw)
        # Reject lone surrogates and non-finite numbers before saving anything.
        json.dumps(doc, allow_nan=False, ensure_ascii=False).encode()
    except (ValueError, RecursionError):
        raise HTTPException(400, "Invalid JSON")
    if require_object and not isinstance(doc, dict):
        return _bad_body("body must be an object")
    return doc


def _bad_body(message):
    raise HTTPException(400, message)


def _validate_edits(doc):
    if not isinstance(doc, dict):
        _bad_body("Expected an edit document")
    for key in ("picks", "clips", "music", "skip", "longClips", "sequence", "hidden"):
        if key not in doc:
            continue
        rows = doc[key]
        kind = str if key in ("skip", "hidden") else dict
        if not isinstance(rows, list) or any(not isinstance(x, kind) for x in rows):
            _bad_body(f"Invalid {key}")
        if key in ("picks", "clips"):
            for row in rows:
                src = row.get("source")
                if not isinstance(src, str) or not src or "/" in src or not isinstance(row.get("crop", {}), dict):
                    _bad_body("Invalid source or crop")


async def _http_error(request, exc):
    return JSONResponse({"error": exc.detail}, exc.status_code, headers=exc.headers)


def _file(path, **kwargs):
    try:
        return FileResponse(C.managed(path), **kwargs)
    except (ValueError, OSError):
        raise HTTPException(404, "File unavailable")


def _projects() -> list[P.Project]:
    """Every project, read from the data folder now: what a catalog change (scan, overrides, time zone) has to move
    picks in."""
    return P.load_all()


def _proj(request: Request) -> P.Project:
    """The project a request is about: the {pid} of its URL, read from project.json now. This is the only place the
    server looks a project up; everything below is handed it as an argument, including the jobs that go on running
    after the request has been answered. 404 for an id that is not a project, 409 when its project.json is not valid."""
    try:
        return P.load(request.path_params["pid"])
    except KeyError:
        raise HTTPException(404, "no such project")
    except ValueError as e:
        raise HTTPException(409, f"this project's project.json is not valid: {e}")


def _project_payload(proj: P.Project) -> dict:
    """The project for the browser. Besides project.json's settings: video.labelKey, which changes whenever the label
    would look different (it goes into the label image's URL, so a cached picture is never a stale one), and
    video.labelFont, the face that really draws it ({family, style, exact}; exact is false when the font asked for
    is not installed and another stands in)."""
    d = proj.public()
    font = M.resolve_font(proj.label["font"])
    d["video"]["labelKey"] = M.label_style_key(proj.label)
    d["video"]["labelFont"] = {k: font[k] for k in ("family", "style", "exact")}
    # how the browser imitates the blurred fit background: the blur's sigma as a fraction of the frame's short side,
    # and the brightness (the foreground rectangle it works out itself: fitRect, the same as media.fit_rect)
    d["video"]["fitLook"] = {"blur": M.FIT_BLUR, "dim": M.FIT_DIM}
    return d


def _ready() -> bool:
    """config.ready(), and not in the middle of taking a data folder (set_up_data): until that has finished, and
    cannot be undone any more, the folder is nobody's to read."""
    return C.ready() and not _setting_up


def _projects_payload(setting_up: bool = False) -> dict:
    if _start_error:
        return {"app": C.APP_NAME, "startError": _start_error}
    if not (C.ready() if setting_up else _ready()):
        return {"app": C.APP_NAME, "dataFolder": None, "looked": C.short(C.DATA) if C.DATA else None,
                "suggested": C.short(C.DEFAULT_DATA), "projects": [], "broken": [], "lastProject": None}
    good, bad = P.scan()
    last = P.last_project()
    if last not in {p.id for p in good}:
        last = good[0].id if good else None
    return {"app": C.APP_NAME, "dataFolder": C.short(C.DATA), "projects": [_project_payload(p) for p in good], "broken": bad,
            "lastProject": last, **({"sample": True, "sampleSession": Path(_sample.name).name} if _sample else {}), **({"startError": BUSY} if _busy else {})}


async def projects(request: Request):
    """The projects there are, and the one a fresh browser opens, with the app's name ("app": config.APP_NAME, for
    the page's title). Also answers when there is no data folder yet:
    dataFolder is then null, with the path that was looked at, if any ("looked": named by OSAD_DATA or the pointer
    file, but not a data folder) and the path the first-run screen offers ("suggested")."""
    return JSONResponse(await run_in_threadpool(_projects_payload))


# ---------------------------------------------------------------- the first data folder
_data_lock = threading.Lock()
_setting_up = False               # True while set_up_data is at work (see _ready)
CODE_ROOT = C.APP_DIR.parent      # the whole checkout: app/, docs/, the README, pyproject.toml


_session = os.urandom(16).hex()
_writer = None
_busy = False
_start_error = os.environ.get("OSAD_START_ERROR")
_sample = None
BUSY = "Another editor is using this data folder. Stop it and restart this editor."


def _claim(folder):
    """Lock the directory itself. Replacing the marker file cannot release this lock."""
    global _writer
    fd = os.open(folder, os.O_RDONLY | os.O_DIRECTORY)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        os.close(fd)
        raise
    _writer = fd


def _release():
    global _writer
    if _writer is not None:
        os.close(_writer)
        _writer = None


def _start_work() -> None:
    """What a data folder needs before the routes work in it: its folders, and a scan for clips added or moved
    while the server was off. At start-up, and when the first-run screen has just made the folder."""
    TX.recover()
    C.make_dirs()
    for proj in _projects():
        proj.make_dirs()
    K.scanner.start(_projects)


def _is_data(folder: Path) -> bool:
    try:
        return json.loads((folder / C.DATA_MARK).read_text()).get("format") == C.DATA_FORMAT
    except (OSError, ValueError, AttributeError):
        return False


def set_up_data(raw, trial=None) -> dict:
    """Make the server's first data folder, or adopt one that exists: POST /api/data. Raises ValueError with a
    sentence for the page; LookupError when there already is a data folder."""
    if not isinstance(raw, str) or not raw.strip():
        raise ValueError("Type the full path of a folder, or use Choose…")
    path = Path(os.path.expanduser(raw.strip()))
    if not path.is_absolute():
        raise ValueError("Type the folder's full path, starting with / or ~/.")
    path = path.resolve()
    if not trial and os.environ.get("OSAD_TRY_CLIPS") and path != C.DATA:
        raise ValueError("This test server only opens its temporary data folder. Use app/run.sh for your own projects.")
    if path == CODE_ROOT or CODE_ROOT in path.parents or path in C.APP_DIR.parents:
        raise ValueError(f"The data folder must be apart from the app's own folder ({C.short(CODE_ROOT)}): not inside it, and not around it.")
    global _setting_up, _sample
    with _data_lock:
        if C.ready():
            raise LookupError
        if ST._cur is not None or K._data is not None or L._clip_gen is not None:
            # cannot happen while every route that reads them is refused; if it ever does, a restart is the safe way on
            raise ValueError("The app has already read settings from somewhere else. Start it again and it will ask once more.")
        if trial:
            from . import sample
            clips = path.parent / "clips"
            sample.generate(clips)
        adopt = _is_data(path)
        if not adopt and (path.is_symlink() or path.exists()):
            if not path.is_dir():
                raise ValueError(f"{C.short(path)} is a file, not a folder.")
            try:
                inside = [x.name for x in path.iterdir() if x.name not in (".DS_Store", ".localized")]
            except OSError as e:
                raise ValueError(f"Could not look inside {C.short(path)}: {C.os_error(e)}")
            if inside:
                raise ValueError(f"{C.short(path)} is not empty. Choose an empty folder, a new one, or a folder this app already made.")
        before, new = C.DATA, not path.exists()
        _setting_up = True           # an adopted folder is "ready" from use_data on: no other request may read it yet
        try:
            try:
                path.mkdir(parents=True, exist_ok=True)
                try:
                    _claim(path)
                except BlockingIOError:
                    raise LookupError(BUSY)
                if not adopt and any(f.name not in (".DS_Store", ".localized") for f in path.iterdir()):
                    _release()
                    raise LookupError("The folder changed during setup. Try again.")
                C.use_data(path)
                P.init_data(path)    # an adopted folder keeps its marker file; only missing folders are made
                if trial:
                    P.create("sample", "Sample · Six days", "2031-01-01", "2031-01-06", show="vertical")
                    ST.update({"homeTimezone": "UTC", "folders": [str(clips)]})
                    _sample = trial
                _start_work()
            except (OSError, ValueError) as e:
                if trial:
                    _sample = ST._cur = None
                claimed = _writer is not None
                C.use_data(before)
                if claimed and not adopt:        # it was empty or not there: what is in it now is this attempt's, and would make
                    with contextlib.suppress(OSError):                        # the next one find it "not empty"
                        for x in ("library", "projects", "cache", C.DATA_MARK):
                            shutil.rmtree(path / x, ignore_errors=True) if (path / x).is_dir() else (path / x).unlink(missing_ok=True)
                        if new:
                            path.rmdir()
                _release()
                raise ValueError(f"Could not make {C.short(path)}: {C.os_error(e) if isinstance(e, OSError) else e}")
            out = _projects_payload(setting_up=True)
        finally:
            _setting_up = False
        if not trial and not C.env_chose_data():
            try:
                C.write_pointer(C.DATA)
            except OSError as e:     # the folder is made and in use; only the next start will not find it by itself
                out["warning"] = f"Could not write {C.short(C.POINTER)} ({e.strerror or e}): next time, start the app with run.sh --data \"{C.DATA}\"."
        return out


async def post_sample(request: Request):
    # No path from the client. Keep the sample and its sources together, apart from any real data.
    trial = None
    try:
        trial = tempfile.TemporaryDirectory(prefix="osad-sample-")
        folder = Path(trial.name).resolve() / "data"
        return JSONResponse(await run_in_threadpool(set_up_data, str(folder), trial))
    except LookupError:
        return JSONResponse({"error": "A data folder is already open."}, 409)
    except (OSError, ValueError, subprocess.SubprocessError) as e:
        return _bad(e)
    finally:
        if trial and trial is not _sample:
            trial.cleanup()


async def post_data(request: Request):
    """{"path"}: make this folder the data folder (new, empty, or already one: then it is adopted as it is). Only
    while there is none; afterwards 409. Answers what GET /api/projects answers, plus "warning" when the folder was
    made but could not be recorded for the next start. 400 with {error}, a sentence the page shows."""
    try:
        body = await _body(request)
        if not isinstance(body, dict):
            raise ValueError("body must be an object")
        return JSONResponse(await run_in_threadpool(set_up_data, body.get("path")))
    except LookupError as e:
        return JSONResponse({"error": str(e) or f"there is already a data folder: {C.short(C.DATA)}"}, 409)
    except ValueError as e:
        return _bad(e)


async def new_project(request: Request):
    """Make a project: {"name", "start", "end", "id"?} an empty one, or {"name", "from": project id, "id"?} a copy of
    another (its settings, edit lists, long clips, year document and music; not its renders). Without "id" the id is
    made from the name. An empty one may also say what it starts with: "picksPerDay", "dayStartsAt" and "video" with
    "aspect", "defaultFrames" and "label", each as PUT .../project takes it (the New project dialog's presets are
    nothing but these). 201 with the project; 400 with {error} if invalid; 404 when "from" is not a project, 409 when
    its project.json is not valid (as on every route of such a project)."""
    try:
        body = await _body(request)
        if not isinstance(body, dict):
            raise ValueError("body must be an object")
        copy = "from" in body
        unknown = sorted(set(body) - ({"name", "id", "from"} if copy else {"name", "id", "start", "end", "video", *P.CREATABLE}))
        if unknown:
            mine = "a copy takes its range and settings from the project it copies; " if copy and set(unknown) <= {"start", "end", "video", *P.CREATABLE} else ""
            raise ValueError(f"{mine}cannot set: {', '.join(unknown)}")
        if copy:
            try:
                P.load(str(body["from"]))
            except ValueError as e:   # the source's file, not this request, is what is wrong
                return JSONResponse({"error": f"this project's project.json is not valid: {e}"}, 409)
            proj = await run_in_threadpool(E.duplicate_project, str(body["from"]), body.get("id"), body.get("name"))
        else:
            proj = await run_in_threadpool(P.create, body.get("id"), body.get("name"), body.get("start"), body.get("end"),
                                           {k: body[k] for k in ("video", *P.CREATABLE) if k in body})
    except KeyError:
        return JSONResponse({"error": "no such project to copy"}, 404)
    except ValueError as e:
        return _bad(e)
    return JSONResponse(_project_payload(proj), 201)


async def open_project(request: Request):
    """The browser opened this project: a fresh browser opens it too (lastProject in osad-data.json). Nothing else
    changes: the server still has no current project, and every tab goes on working in the one its URLs name."""
    proj = _proj(request)
    await run_in_threadpool(P.set_last_project, proj.id)
    return JSONResponse(_project_payload(proj))


async def get_project(request: Request):
    return JSONResponse(_project_payload(_proj(request)))


async def put_project(request: Request):
    """Partial update: {"name"?, "start"?, "end"?, "dayStartsAt"?, "picksPerDay"?, "video": {"show"?, "renderQuality"?,
    "aspect"?, "fitBackground"?, "defaultFrames"?, "smoothLive"?, "label"?: {pattern?, position?, size?, font?, color?, shadow?,
    outline?}}}. 400 with {error} if invalid. A new day-start hour moves the picks of the clips whose month it changes
    (in this project only); the answer is the project, plus "moved" (as /api/overrides gives it) when anything did."""
    proj = _proj(request)
    try:
        new, moved = await run_in_threadpool(E.update_project, proj.id, await _body(request, require_object=False))
    except ValueError as e:
        return _bad(e)
    return JSONResponse({**_project_payload(new), **({"moved": moved} if moved else {})})


def _month(request: Request, proj: P.Project | None = None) -> str:
    """The {month} of a URL: one of the project's months. 404 for anything else (a malformed month, or one outside
    the project's range: its edit list may still be on disk, and comes back when the range is widened)."""
    m = request.path_params["month"]
    if not E.MONTH_RE.match(m) or m not in (proj or _proj(request)).months():
        raise HTTPException(404, "no such month in this project")
    return m


def _pm(request: Request) -> tuple[P.Project, str]:
    proj = _proj(request)
    return proj, _month(request, proj)


def _months(proj) -> list[dict]:
    data = L.months_overview(proj)
    for d in data:   # picks whose clip is shown (as the month itself counts them)
        p = E.edits_path(proj, d["month"])
        saved = E.load(proj, d["month"])["picks"] if p.exists() else []
        picks, aside = L.split_picks(proj, d["month"], saved)
        if aside:
            d["setAside"] = len(aside)
        d["picks"] = len(picks)
        d["rendered"] = R.month_render_state(proj, d["month"], picks)["current"]
    return data


async def months(request: Request):
    proj = _proj(request)

    def overview():
        data = _months(proj)
        result = {"year": proj.year, "months": data}
        if not any(m["files"] for m in data):
            days = [proj.day_of(e) for e in K.entries()]
            if days:
                result["libraryRange"] = {"start": min(days), "end": max(days), "count": len(days)}
        return result

    return JSONResponse(await run_in_threadpool(overview))


async def month(request: Request):
    proj, m = _pm(request)
    names = []

    def load():
        view = L.month_view(proj, m)
        for day in view["days"]:
            for c in day["clips"]:
                clip = L.get_clip(c["name"])
                c["strip"] = M.strip_meta(clip)
                c["dense"] = M.strip_meta(clip, dense=True)
                c["proxyReady"] = M.proxy_path(clip).exists()
                names.append(c["name"])
        return view
    view = await run_in_threadpool(load)
    # proxies for the whole month in the background, in day order
    proxyq.submit_month(proj.id, m, names)
    _warm_strips(names)
    view["edits"], view["revision"] = await run_in_threadpool(E.read_version, proj, m)
    # picks whose clip isn't shown: the editor keeps them aside (listed, removable) and saves them back
    view["setAside"] = {x["source"]: x["why"] for x in (await run_in_threadpool(L.split_picks, proj, m, view["edits"]["picks"]))[1]}
    view["setAsideDays"] = {name: proj.day_of(e) for name in view["setAside"] if (e := K.get(name))}
    _warm_loops(proj, [p for p in view["edits"]["picks"] if p["source"] not in view["setAside"]])
    view["suggest"] = _suggest_payload(proj, m, names, view["edits"])
    view["render"] = await run_in_threadpool(R.month_render_state, proj, m)
    return JSONResponse(view)


_warming: set[str] = set()


def _warm_strips(names: list[str]):
    """Pre-build filmstrips in the background (the UI still lazy-loads them)."""
    todo = [n for n in names if n not in _warming]
    _warming.update(todo)

    def run():
        for n in todo:
            try:
                M.ensure_strip(L.get_clip(n))
            except Exception:
                pass
    _warm(run)


def _warm_loops(proj, picks: list[dict]):
    """Make the culling grid's loops for a month's picks in the background, one at a time, so that they are there when
    the grid opens. A pick whose clip has no proxy yet is left for when its card asks."""
    def run():
        for p in picks:
            with contextlib.suppress(Exception):
                clip = L.get_clip(p["source"])
                if M.proxy_path(clip).exists():
                    M.ensure_loop(clip, p["inFrame"], p["frames"], p["crop"]["zoom"], M.is_smooth(p, clip, proj.fmt))
    _warm(run)


def _suggest_names(names: list[str], edits: dict) -> list[str]:
    hidden = set(edits.get("hidden", []))
    return [n for n in names if n not in hidden]


def _suggest_payload(proj, m: str, names: list[str], edits: dict, retry=False) -> dict:
    on = m in SG.opted_in(proj)
    if on:   # picks up clips added since (rescan) without re-analysing the rest
        suggestq.submit_month(proj.id, m, _suggest_names(names, edits), retry=retry)
    # A worker finishing while we collect scores must not signal done with a result missing.
    status = suggestq.status(proj.id, m)
    results = {}
    if on:
        for n in names:
            r = SG.suggestions_for(proj, n)
            if r is not None:
                results[n] = r
    # A date-only override in a second tab need not change the edit file's revision.
    days = {n: proj.day_of(e) for n in names if (e := K.get(n))}
    return {"optedIn": on, **status, "results": results, "days": days}


def _month_names(proj, m: str) -> list[str]:
    return [c.name for c in L.month_shown(proj, m)]


async def get_suggest(request: Request):
    proj, m = _pm(request)
    names = await run_in_threadpool(_month_names, proj, m)
    return JSONResponse(await run_in_threadpool(_suggest_payload, proj, m, names, E.load(proj, m)))


# Only the draft that first opted in can undo that choice, until a second tab opts in too.
_draft_owner: dict[tuple[str, str], str] = {}


async def set_suggest(request: Request):
    proj, m = _pm(request)
    body = await _body(request)
    on, token = bool(body.get("on", True)), body.get("draftId")
    if token is not None and (not isinstance(token, str) or not 1 <= len(token) <= 64):
        return JSONResponse({"error": "Invalid draft id."}, 400)
    key = proj.id, m
    if on or not token or _draft_owner.get(key) == token:
        first = on and token and m not in SG.opted_in(proj)
        SG.set_opt_in(proj, m, on)
        _draft_owner.pop(key, None)
        if first:
            _draft_owner[key] = token
        if not on:
            suggestq.cancel_month(proj.id, m)
    names = await run_in_threadpool(_month_names, proj, m)
    return JSONResponse(await run_in_threadpool(_suggest_payload, proj, m, names, E.load(proj, m), on))


async def get_edits(request: Request):
    doc, revision = await run_in_threadpool(E.read_version, *_pm(request))
    return JSONResponse({**doc, "revision": revision})


async def check_edits(request: Request):
    proj, month = _pm(request)
    doc = await _body(request)
    _validate_edits(doc)
    if "picks" not in doc:
        _bad_body("Expected a list of picks")
    return JSONResponse(await run_in_threadpool(E.check_write, proj, month, doc))


async def put_edits(request: Request):
    proj, m = _pm(request)
    doc = await _body(request)
    _validate_edits(doc)
    if "picks" not in doc:
        _bad_body("Expected a list of picks")
    saved = await run_in_threadpool(E.save_version, proj, m, doc)
    if saved is None:
        return JSONResponse({"error": "month changed"}, status_code=409)
    return JSONResponse(saved)


def _loudness(proj, m: str) -> dict:
    futs = {}
    for p in L.split_picks(proj, m, E.load(proj, m)["picks"])[0]:
        try:
            clip = L.get_clip(p["source"])
        except KeyError:
            continue
        futs[p["id"]] = loudpool.submit(M.measure_loudness, clip, p["inFrame"], p["frames"])
    out = {}
    for pid, f in futs.items():
        try:
            out[pid] = f.result()
        except Exception as e:
            out[pid] = {"db": None, "peak": None, "silent": False, "error": str(e)[-200:]}
    return out


async def loudness(request: Request):
    """RMS / peak dBFS of each saved pick's source audio (exactly its segment)."""
    proj, m = _pm(request)
    return JSONResponse({"month": m, "picks": await run_in_threadpool(_loudness, proj, m)})


async def strip(request: Request):
    try:
        clip = await run_in_threadpool(L.get_clip, request.path_params["name"])
    except KeyError:
        return Response("not found", 404)
    dense = request.query_params.get("dense") == "1"
    if dense and not M.proxy_path(clip).exists():
        ev = proxyq.submit(clip.name, priority=0)
        await run_in_threadpool(ev.wait, 120)
    p = await run_in_threadpool(M.ensure_strip, clip, dense)
    return _file(p, media_type="image/jpeg", headers={"Cache-Control": "no-cache"})


async def frame(request: Request):
    try:
        clip = await run_in_threadpool(L.get_clip, request.path_params["name"])
        f = int(request.query_params.get("f", "0"))
    except (KeyError, ValueError):
        return Response("not found", 404)
    p = await run_in_threadpool(M.ensure_frame, clip, f)
    return _file(p, media_type="image/jpeg", headers={"Cache-Control": "no-cache"})


async def proxy(request: Request):
    try:
        clip = await run_in_threadpool(L.get_clip, request.path_params["name"])
    except KeyError:
        return Response("not found", 404)
    err = await _need_proxy(clip)
    return err or _file(M.proxy_path(clip), media_type="video/mp4", headers={"Cache-Control": "no-cache"})


async def _need_proxy(clip) -> Response | None:
    """Wait for the clip's proxy, making it now if there is none. None when it is there, else the answer to give."""
    p = M.proxy_path(clip)
    if not p.exists():
        ev = proxyq.submit(clip.name, priority=0)          # jump the queue
        await run_in_threadpool(ev.wait, 600)
        if not p.exists():
            with proxyq.cv:
                err = proxyq.failed.get(clip.name, "proxy failed")
            return JSONResponse({"error": err}, 500)
    return None


async def loop(request: Request):
    """One pick as the culling grid plays it: ?f= its first frame, &n= its frames, &z= its crop's zoom,
    &s=1 when it is a Live Photo the render smooths."""
    try:
        clip = await run_in_threadpool(L.get_clip, request.path_params["name"])
        q = request.query_params
        f, n, z = int(q.get("f", "0")), int(q.get("n", str(C.DEFAULT_FRAMES))), float(q.get("z", "1"))
        s = q.get("s") == "1"
    except (KeyError, ValueError):
        return Response("not found", 404)
    err = await _need_proxy(clip)
    if err:
        return err
    p = await run_in_threadpool(M.ensure_loop, clip, f, n, z, s)
    return _file(p, media_type="video/mp4", headers={"Cache-Control": "no-cache"})


async def proxy_status(request: Request):
    q = request.query_params
    return JSONResponse(proxyq.status(q.get("project"), q.get("month")))


def _start_month_render(proj, m: str) -> RenderJob:
    """The month's running render, or a new one."""
    with _render_lock:
        job = render_jobs.get((proj.id, m))
        if not (job and job.state in ("queued", "rendering")):
            job = render_jobs[(proj.id, m)] = RenderJob(proj, m)
            threading.Thread(target=lambda: _safe(job.run), daemon=True).start()
    return job


async def start_render(request: Request):
    return JSONResponse(_start_month_render(*_pm(request)).status())


def _safe(fn):
    try:
        fn()
    except Exception:
        pass


async def render_status(request: Request):
    proj, m = _pm(request)
    job = render_jobs.get((proj.id, m))
    # A job can finish while checking the file. Only announce completion if
    # the file check started after the worker published the result.
    status = job.status() if job else {"state": "idle"}
    base = await run_in_threadpool(R.month_render_state, proj, m)
    return JSONResponse({**status, **base})


def download_name(*parts: str) -> str:
    """The file name a person gets when saving a video from the browser: "Italy trip 4K.mp4". The parts, without
    what a file name cannot hold. The files on disk are not called this (they never change name: year.out_path)."""
    name = " ".join(re.sub(r'[\x00-\x1f\x7f/\\:"]+', " ", " ".join(p for p in parts if p)).split()).strip(". ")
    return (name or "video") + ".mp4"


def _video(path: Path, name: str) -> FileResponse:
    """A rendered file, played in the page; `name` is what saving it from there calls it."""
    return _file(path, media_type="video/mp4", headers={"Cache-Control": "no-cache"}, filename=name, content_disposition_type="inline")


async def render_file(request: Request):
    proj, m = _pm(request)
    out = R.month_file(proj, m)
    if not out.exists():
        return Response("not rendered", 404)
    return _video(out, download_name(proj.name, proj.tab_names()[m]))


def _bad(e: Exception):
    return JSONResponse({"error": str(e)}, 400)


async def _refused(_request, e: PermissionError):
    """Any route: macOS, or the folder's own permissions, said no."""
    return JSONResponse({"error": f"{C.short(e.filename) + ': ' if e.filename else ''}{C.os_error(e)}"}, 500)


# A handler can still be streaming a file after it returned a FileResponse. Count
# through the final ASGI send. Only the event loop touches these two variables.
_requests = 0
_idle = asyncio.Event()
_idle.set()
_warmers = set()


def _warm(fn):
    _warmers.difference_update([t for t in _warmers if not t.is_alive()])
    thread = threading.Thread(target=fn, daemon=True)
    _warmers.add(thread)
    thread.start()


def _in_use():
    if K.scanner.status()["state"] == "scanning" or any(t.is_alive() for t in _warmers):
        return True
    for queue in (proxyq, suggestq):
        with queue.cv:
            if queue.active or queue.queued:
                return True
    with Y._job_lock, _render_lock:
        return any(j.state in ("queued", "rendering") for jobs in (Y.jobs, render_jobs, long_jobs) for j in jobs.values())


def _exclusive(fn, *args):
    # The CLI takes a shared lock on this directory while it uses projects and cuts.
    fd = os.open(C.managed(C.PROJECTS_DIR), os.O_RDONLY | os.O_DIRECTORY)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        return fn(*args)
    finally:
        os.close(fd)


async def _maintain(fn, *args):
    busy = JSONResponse({"error": "Files are in use. Wait for scans, previews and renders to finish, then try again."}, 409)
    if not _idle.is_set():
        return busy
    _idle.clear()
    try:
        for _ in range(20):
            if _requests == 1 and not _in_use():
                break
            await asyncio.sleep(0.05)
        else:
            return busy
        try:
            return JSONResponse(await run_in_threadpool(_exclusive, fn, *args))
        except BlockingIOError:
            return busy
        except (OSError, ValueError, RuntimeError) as e:
            return _bad(e)
    finally:
        _idle.set()


def _clear(kind):
    storage.clear(kind)
    if kind == "previews":
        _warming.clear()
    return storage.usage()


async def disk_space(request):
    if request.method == "POST":
        return await _maintain(_clear, (await _body(request)).get("kind"))
    try:
        return JSONResponse(await run_in_threadpool(storage.usage))
    except (OSError, ValueError) as e:
        return _bad(e)


def _trash_revision(proj):
    # Compare the whole project, including music, edits made by other tabs, and recent exports.
    files = []
    for path in sorted(C.managed(proj.dir).rglob("*")):
        stat = C.managed(path).stat()
        files.append((path.name, stat.st_ino, stat.st_size, stat.st_mtime_ns))
    return hashlib.sha256(repr(files).encode()).hexdigest()


def _system_trash(folder):
    result = subprocess.run([C.OSADAV, "trash-project", folder], capture_output=True, text=True)
    if result.returncode or folder.exists():
        raise ValueError("Could not move the project to Trash. " + result.stderr.strip().removeprefix("osadav: "))


def _trash(proj, confirm):
    if _sample or confirm.get("name") != proj.name or confirm.get("revision") != _trash_revision(proj):
        raise ValueError("The project changed. Check the latest edits before you delete it.")
    folder = C.assert_not_source(proj.dir)
    # Reserve the old URL before moving anything. Even after restart, a suspended tab
    # must never address a new project under the old ID.
    reserved = P.retired(proj.id)
    new = not reserved.exists()
    if new:
        reserved.touch(exist_ok=False)
    try:
        if os.environ.get("OSAD_TRY_CLIPS"):
            _trial_trash(folder)
        else:
            _system_trash(folder)
    except (ValueError, OSError):
        if new and folder.exists():
            reserved.unlink(missing_ok=True)
        raise
    return {"trashed": proj.id}


def _trial_trash(folder):
    target = C.managed(C.DATA / ".test-trash")
    try:
        target.mkdir(exist_ok=True)
        folder.rename(target / folder.name)
    except OSError as e:
        raise ValueError(f"Could not move the project to Trash. {e}") from e


async def trash_project(request):
    proj = _proj(request)
    if request.method == "POST":
        return await _maintain(_trash, proj, await _body(request))
    try:
        return JSONResponse({"revision": await run_in_threadpool(_trash_revision, proj), "name": proj.name})
    except (OSError, ValueError) as e:
        return _bad(e)


async def history(request):
    from . import versions
    proj = _proj(request)
    doc = request.path_params["doc"]
    if doc not in ("year", "longclips") and doc not in proj.months():
        raise HTTPException(404, "No such edit list")
    body = await _body(request) if request.method == "POST" else None
    try:
        return JSONResponse(await run_in_threadpool(versions.history, proj, doc, body))
    except LookupError as e:
        return JSONResponse({"error": str(e)}, 409)
    except (OSError, ValueError, RuntimeError) as e:
        return _bad(e)


async def get_settings(request: Request):
    return JSONResponse(ST.get())


def _update_settings(patch):
    if _sample and "folders" in patch:
        raise ValueError("Stop the sample before adding your own folders.")
    with E._lock, ST._lock:
        old = ST.get()
        if not isinstance(patch, dict) or not ({"homeTimezone", "people"} & patch.keys()):
            return ST.update(patch)
        try:
            with TX.atomic(ST.path(), K.path()):
                new = ST.update(patch)
                if new["homeTimezone"] != old["homeTimezone"]:
                    K.recompute_dates(_projects)
                gone = {p["id"] for p in old["people"]} - {p["id"] for p in new["people"]}
                if gone:
                    K.clear_who(gone)
                return new
        except Exception:
            ST._cur = K._data = None
            K._changed()
            raise


async def put_settings(request: Request):
    """Partial update: any subset of folders, people, cameras, homeTimezone, convertVideos. 400 with {error} if invalid."""
    try:
        return JSONResponse(await run_in_threadpool(_update_settings, await _body(request)))
    except ValueError as e:
        return _bad(e)


_choose_lock = threading.Lock()


def choose_folder(prompt: str = "Choose a folder with your clips", run=subprocess.run) -> dict:
    """The native macOS folder picker (osascript). {"status": "ok", "path"} | "cancelled" | "busy" |
    "unavailable" (not macOS: type the path instead) | "error" (with "error")."""
    if sys.platform != "darwin" or not shutil.which("osascript"):
        return {"status": "unavailable", "error": "The folder picker needs macOS. Type the folder's full path instead."}
    if not _choose_lock.acquire(blocking=False):
        return {"status": "busy", "error": "A folder picker is already open (it may be behind the browser)."}
    try:
        q = prompt.replace("\\", "\\\\").replace('"', '\\"')
        out = run(["osascript", "-e", "activate", "-e", f'POSIX path of (choose folder with prompt "{q}")'],
                  capture_output=True, text=True, timeout=900)
    except subprocess.TimeoutExpired:
        return {"status": "cancelled"}
    except OSError as e:
        return {"status": "unavailable", "error": str(e)}
    finally:
        _choose_lock.release()
    if out.returncode != 0:
        err = (out.stderr or "").strip()
        if out.returncode < 0 or (out.returncode == 1 and ("-128" in err or "cancel" in err.lower())):   # cancelled or closed
            return {"status": "cancelled"}
        return {"status": "error", "error": "The folder picker did not work. Type the folder's full path instead. ("
                + (err.splitlines() or ["no reason given"])[-1][:300] + ")"}
    path = out.stdout.strip()
    if len(path) > 1:
        path = path.rstrip("/")
    return {"status": "ok", "path": path} if path else {"status": "cancelled"}


async def choose_folder_route(request: Request):
    """?for=data: the picker for the first-run screen (the same picker; it can make a new folder)."""
    if request.query_params.get("for") == "data":
        return JSONResponse(await run_in_threadpool(choose_folder, "Choose a new or empty folder for the app's data"))
    return JSONResponse(await run_in_threadpool(choose_folder))


def choose_videos(prompt: str = "Choose videos to use in the full video", run=subprocess.run) -> dict:
    """The native macOS file picker for videos (osascript), several at once. {"status": "ok", "paths": [...]} |
    "cancelled" | "busy" | "unavailable" | "error" (with "error"), as choose_folder."""
    if sys.platform != "darwin" or not shutil.which("osascript"):
        return {"status": "unavailable", "error": "The file picker needs macOS."}
    if not _choose_lock.acquire(blocking=False):
        return {"status": "busy", "error": "A picker is already open (it may be behind the browser)."}
    try:
        q = prompt.replace("\\", "\\\\").replace('"', '\\"')
        out = run(["osascript", "-e", "activate",
                   "-e", f'set fs to choose file with prompt "{q}" of type {{"public.movie"}} with multiple selections allowed',
                   "-e", 'set out to ""', "-e", "repeat with f in fs", "-e", "set out to out & POSIX path of f & linefeed",
                   "-e", "end repeat", "-e", "out"], capture_output=True, text=True, timeout=900)
    except subprocess.TimeoutExpired:
        return {"status": "cancelled"}
    except OSError as e:
        return {"status": "unavailable", "error": str(e)}
    finally:
        _choose_lock.release()
    if out.returncode != 0:
        err = (out.stderr or "").strip()
        if out.returncode < 0 or (out.returncode == 1 and ("-128" in err or "cancel" in err.lower())):
            return {"status": "cancelled"}
        return {"status": "error", "error": "The file picker did not work. Put the video in a library folder and scan instead. ("
                + (err.splitlines() or ["no reason given"])[-1][:300] + ")"}
    paths = [p for p in out.stdout.splitlines() if p.startswith("/")]
    return {"status": "ok", "paths": paths} if paths else {"status": "cancelled"}


def _video_payload(e: dict, asked: str | None = None) -> dict:
    """A catalogued video for the page that asked for it: "name" is the clip's id (a long clip's source)."""
    ov = e.get("overrides") or {}
    return {"name": e["id"], "file": os.path.basename(e["path"]), "folder": C.short(os.path.dirname(e["path"])), "date": K.eff_date(e),
            "time": ov.get("time") or e["time"], "duration": round(float(e.get("duration") or 0), 2), "outside": bool(e.get("outside")),
            **({"asked": asked} if asked else {})}


def _add_videos(paths: list) -> dict:
    found, failed = [], []
    for p in paths:
        try:
            found.append(_video_payload(K.add_file(str(p), _projects)))
        except ValueError as e:
            failed.append({"file": os.path.basename(str(p)), "error": str(e)})
    return {"found": found, "failed": failed}


async def videos_add(request: Request):
    """{"paths": ["/abs/file.mov", ...]}: catalogue these videos where they are (catalog.add_file; nothing is copied).
    {"found": [{name (the clip's id), file, folder, date, time, duration, outside}], "failed": [{file, error}]}."""
    try:
        body = await _body(request)
        paths = body.get("paths") if isinstance(body, dict) else None
        if not isinstance(paths, list) or not paths or len(paths) > 50:
            raise ValueError("paths must be a list of 1 to 50 file paths")
    except ValueError as e:
        return _bad(e)
    return JSONResponse(await run_in_threadpool(_add_videos, paths))


async def videos_choose(request: Request):
    """The native file picker, then videos_add for what was chosen: {"status": "ok", found, failed}, or the picker's
    own status (cancelled, busy, unavailable, error)."""
    got = await run_in_threadpool(choose_videos)
    if got["status"] != "ok":
        return JSONResponse(got)
    return JSONResponse({"status": "ok", **await run_in_threadpool(_add_videos, got["paths"])})


def _find_videos(files: list[tuple[str, int]]) -> dict:
    found, missing = [], []
    for name, size in files:
        try:
            e = K.find_dropped(name, size, _projects)
        except ValueError:
            e = None
        if e:
            found.append(_video_payload(e, name))
        else:
            missing.append(name)
    return {"found": found, "notFound": missing}


async def videos_find(request: Request):
    """{"files": [{"name", "size"}, ...]}: the files dropped on the page, which is told their names and sizes but not
    where they are. Each is looked for in the catalog, then with Spotlight (catalog.find_dropped); what is found is
    catalogued where it is. {"found": [as videos_add, plus "asked": the name given], "notFound": [names]}."""
    try:
        body = await _body(request)
        files = body.get("files") if isinstance(body, dict) else None
        if not isinstance(files, list) or not files or len(files) > 50:
            raise ValueError("files must be a list of 1 to 50 {name, size}")
        asked = []
        for f in files:
            if not isinstance(f, dict) or not isinstance(f.get("name"), str) or not f["name"] or "/" in f["name"] \
                    or isinstance(f.get("size"), bool) or not isinstance(f.get("size"), int) or f["size"] < 0:
                raise ValueError("each file needs a name and a size in bytes")
            asked.append((f["name"], f["size"]))
    except ValueError as e:
        return _bad(e)
    return JSONResponse(await run_in_threadpool(_find_videos, asked))


async def get_scan(request: Request):
    return JSONResponse(K.scanner.status())


async def start_scan(request: Request):
    return JSONResponse(K.scanner.start(_projects))


async def rejected_files(request: Request):
    """{"action": "retry" | "ignore" | "reveal", "paths": [...]}: for files a scan could not read ("unreadable" in
    GET /api/catalog). retry starts a scan, which may convert these files even when that is switched off, and answers as POST /api/scan. ignore answers as GET /api/catalog. reveal
    shows one file in the Finder."""
    try:
        body = await _body(request)
        action, paths = (body.get("action"), body.get("paths")) if isinstance(body, dict) else (None, None)
        if not isinstance(paths, list) or not paths or not all(isinstance(p, str) for p in paths):
            raise ValueError("paths must be a list of file paths")
        if action == "reveal":
            known = {u["path"] for u in (await run_in_threadpool(K.summary))["unreadable"]}
            if len(paths) != 1 or paths[0] not in known:
                raise ValueError("That file is not on the list any more. Scan again.")
            return JSONResponse(await run_in_threadpool(reveal, Path(paths[0])))
        await run_in_threadpool(K.rejected, paths, action)
    except ValueError as e:
        return _bad(e)
    return JSONResponse(K.scanner.start(_projects) if action == "retry" else await run_in_threadpool(K.summary))


async def catalog_summary(request: Request):
    return JSONResponse(await run_in_threadpool(K.summary))


async def forget_missing(request: Request):
    """Drop clips whose files are gone: {} all, {"folder": "/abs/path"} only under it, {"outside": true} only
    those under no current library folder (left over from a removed folder)."""
    body = await _body(request)
    folder, outside = body.get("folder"), body.get("outside", False)
    if body and not (list(body) == ["outside"] and outside is True or
                     list(body) == ["folder"] and isinstance(folder, str) and os.path.isabs(folder)):
        return _bad(ValueError("Give one folder, outside: true, or an empty object"))
    return JSONResponse({"forgotten": await run_in_threadpool(K.forget_missing, folder, outside)})


async def set_overrides(request: Request):
    """{"ids": [...], "set": {"date"?, "time"?, "who"? (null = nobody)}, "clear": ["date"|"time"|"who", ...],
    "shift": minutes} (clear, then set, then shift; one atomic change) or {"restore": {id: overrides}} (undo).
    Clips whose month changes take their picks and hidden entry along, in every project.
    Returns {clips, previous, moved}; each moved entry names its project.

    As /api/p/{pid}/overrides (what the editor uses) "set" may hold "day" instead of "date": the day of that project
    the clips are to belong to, which the server turns into each clip's wall-clock date (a 4 am day start puts a
    01:10 clip set to the 14th on the 15th by the clock). Each clip in the answer then has its "day" in that project."""
    proj = _proj(request) if "pid" in request.path_params else None
    try:
        body = await _body(request)
        if not isinstance(body, dict):
            raise ValueError("body must be an object")
        ids = [str(i) for i in body.get("ids", [])]
        if "restore" not in body and not ids:
            raise ValueError("no clips given")
        done = await run_in_threadpool(E.apply_overrides, _projects, ids, body.get("set") or {}, body.get("clear") or [],
                                       body.get("shift") or 0, body.get("restore"), proj)
    except KeyError as e:
        return JSONResponse({"error": f"unknown clip: {e}"}, 404)
    except (ValueError, TypeError, AttributeError) as e:
        return _bad(e)
    return JSONResponse(done)


# ---------------------------------------------------------------- Long and Full documents
def _matches(path, candidate):
    # Compare on-disk JSON. Reloading can hide differences after a range or music change.
    doc = json.loads(path.read_text()) if path.exists() else {}
    doc.pop("updated", None)
    return doc == candidate


def _paired_response(proj, body, check):
    """A split, undo or redo has one success condition for both documents."""
    pair = body["pairedLong"]
    if not isinstance(pair, dict) or not isinstance(pair.get("clips"), list):
        return _bad(ValueError("pairedLong needs a clip list"))
    with E._lock:
        y, l = proj.year_file, proj.long_clips_file
        yr, lc = E.file_revision(y), E.file_revision(l)
        if check:
            doc, clips = Y.normalise(proj, body), LC.normalise(pair)
            if not _matches(y, doc) or not _matches(l, clips):
                return JSONResponse({"matched": False, "revision": yr, "pairedLong": {"revision": lc}})
        else:
            if body.get("revision") != yr or pair.get("revision") != lc:
                return JSONResponse({"error": "document changed"}, 409)
            with TX.atomic(y, l):
                clips = LC.save(proj, pair)
                doc = Y.save(proj, body)
                yr, lc = E.file_revision(y), E.file_revision(l)
    return JSONResponse({**_year_payload(proj, doc), "revision": yr,
                         "pairedLong": {**_long_payload(proj, clips), "revision": lc}, "matched": True})


def _editor_response(proj, editor, body: dict | None = None, check: bool = False) -> JSONResponse:
    """Pair the document with its own file revision. Both editors use the edit lists' RLock.
    Build the slower, changing view (renders, month counts, music files) outside that lock."""
    if editor is Y and body is not None and "pairedLong" in body:
        return _paired_response(proj, body, check)
    path = proj.long_clips_file if editor is LC else proj.year_file
    with E._lock:
        revision = E.file_revision(path)
        if body is None:
            doc = editor.load(proj)
        elif check:
            doc = LC.normalise(body) if editor is LC else Y.normalise(proj, body)
            if not _matches(path, doc):
                return JSONResponse({"revision": revision, "matched": False})
        else:
            if "revision" in body and body["revision"] != revision:
                return JSONResponse({"error": "document changed"}, status_code=409)
            doc = editor.save(proj, body)
            revision = E.file_revision(path)
    view = _long_payload(proj, doc) if editor is LC else _year_payload(proj, doc)
    if check:
        view["matched"] = True
    return JSONResponse({**view, "revision": revision})


async def _editor_request(request: Request, editor, *, check=False):
    proj = _proj(request)
    if request.method in ("GET", "HEAD"):
        return await run_in_threadpool(_editor_response, proj, editor)
    body = await _body(request)
    if body.pop("serverSession", _session) != _session:
        return JSONResponse({"error": "The server restarted. Reload before editing."}, 409)
    _validate_edits(body)
    allowed = {"clips"} if editor is LC else {"music", "longClips", "skip", "sequence", *Y.DEFAULTS}
    if not allowed.intersection(body) and set(body) != {"revision"}:
        _bad_body("Missing editor data")
    if "pairedLong" in body:
        _validate_edits(body["pairedLong"])
    return await run_in_threadpool(_editor_response, proj, editor, body, check)


# ---------------------------------------------------------------- long clips
long_jobs: dict[tuple[str, str], LC.LongJob] = {}   # (project id, long clip id) -> its latest render


def _long_payload(proj, doc: dict) -> dict:
    """The long clips, plus what the editor needs about each source clip and each clip's render."""
    info, renders = {}, {}
    for c in doc["clips"]:
        if c["source"] not in info:
            try:
                clip = L.get_clip(c["source"])
                info[c["source"]] = {**clip.public(), "strip": M.strip_meta(clip), "dense": M.strip_meta(clip, dense=True), "proxyReady": M.proxy_path(clip).exists(),
                                     "outside": bool((K.get(c["source"]) or {}).get("outside")), "folder": C.short(os.path.dirname(clip.path))}
                if not info[c["source"]]["proxyReady"]:
                    proxyq.submit(clip.name, priority=5)
            except KeyError:
                info[c["source"]] = None    # file missing or forgotten: the long clip is kept, just not playable
        renders[c["id"]] = LC.render_state(proj, c) if info[c["source"]] else {"exists": LC.out_path(proj, c["id"]).exists(), "mtime": None, "current": False}
    return {**doc, "info": info, "renders": renders, "titleDefaults": {**LC.TITLE_DEFAULTS, "text": proj.name}}


async def long_document(request: Request):
    return await _editor_request(request, LC)


async def check_long(request: Request):
    return await _editor_request(request, LC, check=True)


async def long_candidates(request: Request):
    _proj(request)
    try:
        mn = float(request.query_params.get("min", "0"))
    except ValueError:
        mn = 0
    return JSONResponse({"clips": await run_in_threadpool(LC.candidates, mn)})


async def title_image(request: Request):
    q = request.query_params
    t = (LC.normalise_clip({"source": "x", "title": {"text": q.get("text", ""), "size": q.get("size"), "y": q.get("y"),
                                                     "shadow": q.get("shadow", "1") != "0"}}) or {}).get("title")
    if not t or not t["text"].strip():
        return Response("no text", 404)
    try:
        w = int(q.get("w", "540"))
    except ValueError:
        w = 540
    p = await run_in_threadpool(LC.title_png, t, _proj(request).fmt, w)
    return _file(p, media_type="image/png", headers={"Cache-Control": "max-age=86400"})


LABEL_TEXT_MAX = 300   # a 60-character pattern of long tokens stays well under this


async def label_image(request: Request):
    """The label exactly as the render overlays it, as a transparent picture of the whole frame scaled to w pixels wide:
    ?text=Jan&w=540. The browser lays it over a preview and needs to know nothing about where or how big a label is.
    For the settings screen: ?style={...} draws with those label settings instead of the saved ones (a draft, same
    shape as video.label in PUT project), and ?day=YYYY-MM-DD in place of text gives what the pattern reads on that
    day. 404 when there is nothing to draw (no text, or a pattern that gives none); 400 for a bad style or day."""
    proj, q = _proj(request), request.query_params
    try:
        style = proj.label
        if "style" in q:
            draft = json.loads(q["style"])
            if not isinstance(draft, dict):
                raise ValueError("style must be an object")
            P.label_style(draft, strict=True)
            style = P.label_style({**style, **draft})
        if "text" in q:
            text = q["text"]   # drawn exactly as given: it is what a pattern gave, or a long clip's label as saved
            if len(text) > LABEL_TEXT_MAX or not text.isprintable():
                raise ValueError(f"text must be one line of at most {LABEL_TEXT_MAX} characters")
        else:
            text = P.replace_label(proj, style).label_on(q.get("day") or proj.start.isoformat())
        w = int(q.get("w", "540"))
    except ValueError as e:
        return _bad(e)
    if not text:
        return Response("no text", 404)
    p = await run_in_threadpool(M.label_png, text, style, proj.out_size(), w)
    return _file(p, media_type="image/png", headers={"Cache-Control": "max-age=86400"})


def _start_long_render(proj, lc_id: str, rerun: bool = False) -> LC.LongJob:
    """The long clip's running render, or a new one."""
    with _render_lock:
        job = long_jobs.get((proj.id, lc_id))
        if rerun and job and job.rerun(proj):   # a running job renders once more if the clip changed since it started
            return job
        if not (job and job.state in ("queued", "rendering")):
            job = long_jobs[(proj.id, lc_id)] = LC.LongJob(proj, lc_id)
            threading.Thread(target=job.run, daemon=True).start()
    return job


async def long_render_start(request: Request):
    proj, lc_id = _proj(request), request.path_params["id"]
    if not await run_in_threadpool(LC.find, proj, lc_id):
        return Response("no such long clip", 404)
    return JSONResponse(_start_long_render(proj, lc_id, rerun=True).status())


async def long_render_status(request: Request):
    proj, lc_id = _proj(request), request.path_params["id"]
    job = long_jobs.get((proj.id, lc_id))
    status = job.status() if job else {"state": "idle"}  # as in render_status
    lc = await run_in_threadpool(LC.find, proj, lc_id)
    try:
        state = await run_in_threadpool(LC.render_state, proj, lc) if lc else {"exists": False, "mtime": None, "current": False}
    except (KeyError, ValueError):
        state = {"exists": False, "mtime": None, "current": False}
    return JSONResponse({**status, "render": state})


async def long_render_file(request: Request):
    try:
        out = LC.out_path(_proj(request), request.path_params["id"])
    except ValueError:
        return Response("not found", 404)
    if not out.exists():
        return Response("not rendered", 404)
    return _file(out, media_type="video/mp4", headers={"Cache-Control": "no-cache"})


# ---------------------------------------------------------------- the full video (year.py)
def _year_payload(proj, doc: dict | None = None) -> dict:
    # Keep polling if a month finishes while view() is checking the old file.
    jobs = {month: job.status() for month in proj.months()
            if (job := render_jobs.get((proj.id, month)))}
    v = Y.view(proj, doc)
    v["supportsPairedLong"] = True
    for m in v["months"]:
        status = jobs.get(m["month"])
        m["job"] = status if status and status["state"] in ("queued", "rendering", "error") else None
    return v


async def year_document(request: Request):
    return await _editor_request(request, Y)


async def check_year(request: Request):
    return await _editor_request(request, Y, check=True)


async def year_render(request: Request):
    """{"what": "months" | "export", "resolution": 720 | 1080 | 2160}"""
    try:
        body = await _body(request)
        st = Y.start(_proj(request), str(body.get("what")), int(body.get("resolution") or 2160), _start_month_render, _start_long_render)
    except (ValueError, TypeError, AttributeError) as e:
        return _bad(e)
    return JSONResponse(st)


SIZE_NAMES = {720: "720p", 1080: "1080p", 2160: "4K"}   # as a person reads them, in the name of a saved export


def _export(request: Request) -> tuple[P.Project, int | None, Path | None]:
    """(the project, the resolution its {res} names, that export's file if there is one)."""
    proj = _proj(request)
    res = {v: k for k, v in Y.RESOLUTIONS.items()}.get(request.path_params["res"])
    out = Y.export_file(proj, res) if res else None
    return proj, res, out if out and out.exists() else None


async def year_file(request: Request):
    proj, res, out = await run_in_threadpool(_export, request)
    if not out:
        return Response("not rendered", 404)
    return _video(out, download_name(proj.name, SIZE_NAMES[res]))


def reveal(path: Path, run=subprocess.run) -> dict:
    """Show a file in the Finder, selected. {"status": "ok"} | "unavailable" (not macOS) | "error" (with "error")."""
    if sys.platform != "darwin" or not shutil.which("open"):
        return {"status": "unavailable", "error": "Showing a file in the Finder needs macOS."}
    try:
        out = run(["open", "-R", str(path)], capture_output=True, text=True, timeout=30)
    except (OSError, subprocess.TimeoutExpired) as e:
        return {"status": "error", "error": str(e)}
    return {"status": "ok"} if out.returncode == 0 else {"status": "error", "error": (out.stderr or "").strip()[-300:] or "the Finder did not open"}


async def year_reveal(request: Request):
    """Show the export of a size in the Finder (the editor's "Show in Finder"). 404 when it has not been exported."""
    proj, res, out = await run_in_threadpool(_export, request)
    if not out:
        return Response("not rendered", 404)
    return JSONResponse(await run_in_threadpool(reveal, out))


async def year_music_add(request: Request):
    """Body: the sound file itself; ?name= its file name. It is copied into the music folder."""
    proj = _proj(request)
    proj.music_dir.mkdir(parents=True, exist_ok=True)
    tmp = proj.music_dir / f".upload.{threading.get_ident()}.{id(request)}.tmp"
    try:
        Y.clean_name(request.query_params.get("name", ""))
        with open(tmp, "wb") as f:
            async for chunk in request.stream():
                f.write(chunk)
        return JSONResponse(await run_in_threadpool(Y.add_music, proj, request.query_params["name"], tmp))
    except ValueError as e:
        return _bad(e)
    finally:
        tmp.unlink(missing_ok=True)


async def year_music_file(request: Request):
    proj = _proj(request)
    info = await run_in_threadpool(Y.music_info, proj, request.path_params["name"])
    if not info:
        return Response("not found", 404)
    return _file(Y.music_path(proj, info["file"]), headers={"Cache-Control": "no-cache"})


async def year_music_peaks(request: Request):
    try:
        return JSONResponse(await run_in_threadpool(Y.peaks, _proj(request), request.path_params["name"]), headers={"Cache-Control": "no-cache"})
    except KeyError:
        return Response("not found", 404)


async def index(request: Request):
    web = C.APP_DIR / "web"
    html = (web / "index.html").read_text().replace("{{APP_NAME}}", escape(C.APP_NAME)).replace("{{APP_SHORT}}", escape(C.APP_SHORT))   # the name is written in config.py only
    html = html.replace("{{SERVER_SESSION}}", _session)
    for f in re.findall(r'"/static/([\w.-]+\.(?:js|css))"', html):   # cache-bust static assets by mtime
        html = html.replace(f"/static/{f}", f"/static/{f}?v={int((web / f).stat().st_mtime)}")
    return Response(html, media_type="text/html", headers={"Cache-Control": "no-cache"})


routes = [
    Route("/", index),
    # the library: shared by every project
    Route("/api/projects", projects, methods=["GET"]),
    Route("/api/projects", new_project, methods=["POST"]),
    Route("/api/p/{pid}/trash", trash_project, methods=["GET", "POST"]),
    Route("/api/storage", disk_space, methods=["GET", "POST"]),
    Route("/api/p/{pid}/history/{doc}", history, methods=["GET", "POST"]),
    Route("/api/settings", get_settings, methods=["GET"]),
    Route("/api/settings", put_settings, methods=["PUT"]),
    Route("/api/scan", get_scan, methods=["GET"]),
    Route("/api/scan", start_scan, methods=["POST"]),
    Route("/api/catalog", catalog_summary, methods=["GET"]),
    Route("/api/rejected", rejected_files, methods=["POST"]),
    Route("/api/catalog/forget-missing", forget_missing, methods=["POST"]),
    Route("/api/overrides", set_overrides, methods=["POST"]),
    Route("/api/choose-folder", choose_folder_route, methods=["POST"]),
    Route("/api/videos/add", videos_add, methods=["POST"]),
    Route("/api/videos/choose", videos_choose, methods=["POST"]),
    Route("/api/videos/find", videos_find, methods=["POST"]),
    Route("/api/sample", post_sample, methods=["POST"]),
    Route("/api/data", post_data, methods=["POST"]),
    Route("/api/strip/{name}", strip),
    Route("/api/frame/{name}", frame),
    Route("/api/proxy/{name}", proxy),
    Route("/api/loop/{name}", loop),
    Route("/api/proxies", proxy_status),
    Route("/api/p/{pid}/title.png", title_image),
    Route("/api/p/{pid}/label.png", label_image),
    # one project
    Route("/api/p/{pid}/project", get_project, methods=["GET"]),
    Route("/api/p/{pid}/project", put_project, methods=["PUT"]),
    Route("/api/p/{pid}/open", open_project, methods=["POST"]),
    Route("/api/p/{pid}/overrides", set_overrides, methods=["POST"]),
    Route("/api/p/{pid}/months", months),
    Route("/api/p/{pid}/month/{month}", month),
    Route("/api/p/{pid}/edits/{month}", get_edits, methods=["GET"]),
    Route("/api/p/{pid}/edits/{month}/check", check_edits, methods=["POST"]),
    Route("/api/p/{pid}/edits/{month}", put_edits, methods=["PUT"]),
    Route("/api/p/{pid}/suggest/{month}", get_suggest, methods=["GET"]),
    Route("/api/p/{pid}/suggest/{month}", set_suggest, methods=["POST"]),
    Route("/api/p/{pid}/loudness/{month}", loudness),
    Route("/api/p/{pid}/render/{month}", start_render, methods=["POST"]),
    Route("/api/p/{pid}/render/{month}", render_status, methods=["GET"]),
    Route("/p/{pid}/renders/year/{res}.mp4", year_file),
    Route("/p/{pid}/renders/clips/{id}.mp4", long_render_file),
    Route("/p/{pid}/renders/{month}.mp4", render_file),
    Route("/api/p/{pid}/year", year_document, methods=["GET", "PUT", "POST"]),   # POST: sendBeacon on close
    Route("/api/p/{pid}/year/check", check_year, methods=["POST"]),
    Route("/api/p/{pid}/year/render", year_render, methods=["POST"]),
    Route("/api/p/{pid}/year/reveal/{res}", year_reveal, methods=["POST"]),
    Route("/api/p/{pid}/year/music", year_music_add, methods=["POST"]),
    Route("/api/p/{pid}/year/music/{name}", year_music_file),
    Route("/api/p/{pid}/year/peaks/{name}", year_music_peaks),
    Route("/api/p/{pid}/longclips", long_document, methods=["GET", "PUT", "POST"]),   # POST: sendBeacon on close
    Route("/api/p/{pid}/longclips/check", check_long, methods=["POST"]),
    Route("/api/p/{pid}/longclips/candidates", long_candidates),
    Route("/api/p/{pid}/longclips/{id}/render", long_render_start, methods=["POST"]),
    Route("/api/p/{pid}/longclips/{id}/render", long_render_status, methods=["GET"]),
    Mount("/static", StaticFiles(directory=C.APP_DIR / "web"), name="static"),
]


class NoCacheStatic:
    """Static UI files are always revalidated (ETag) so edits show up on reload.
    Also the one gate for "no data folder yet": only the page, its files, GET /api/projects and the setup routes of
    the first-run screen answer then."""
    OPEN = (("/", "GET"), ("/", "HEAD"), ("/api/projects", "GET"), ("/api/data", "POST"), ("/api/sample", "POST"), ("/api/choose-folder", "POST"))

    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        global _requests
        if scope["type"] != "http" or not scope["path"].startswith(("/api/", "/p/")):
            return await self._serve(scope, receive, send)
        while not _idle.is_set():
            await _idle.wait()
        _requests += 1
        try:
            return await self._serve(scope, receive, send)
        finally:
            _requests -= 1

    async def _serve(self, scope, receive, send):
        if scope["type"] == "http" and scope["path"].startswith(("/api/", "/p/")):
            if Request(scope).headers.get("x-editor-session", _session) != _session:
                return await JSONResponse({"error": "The server restarted. Reload the page before editing."}, 409)(scope, receive, send)
            session = Request(scope).query_params.get("sampleSession")
            if session is not None and (not _sample or session != Path(_sample.name).name):
                return await JSONResponse({"error": "This sample has ended. Reload the page."}, 409)(scope, receive, send)
            if _start_error and (scope["path"], scope["method"]) != ("/api/projects", "GET"):
                return await JSONResponse({"error": _start_error}, 503)(scope, receive, send)
            if _sample and scope["method"] == "POST" and scope["path"] in {
                    "/api/projects", "/api/choose-folder", "/api/videos/choose", "/api/videos/add", "/api/videos/find"}:
                return await JSONResponse({"error": "Stop the sample to use your own files."}, 409)(scope, receive, send)
            if _busy and (scope["path"], scope["method"]) != ("/api/projects", "GET"):
                return await JSONResponse({"error": BUSY}, 409)(scope, receive, send)
            if TX.failed() and not _start_error:
                return await JSONResponse({"error": "Restart the editor to recover an interrupted save."}, 503)(scope, receive, send)
        if (scope["type"] == "http" and not _ready() and not scope["path"].startswith("/static/")
                and (scope["path"], scope["method"]) not in self.OPEN):
            return await JSONResponse({"error": "no data folder"}, 409)(scope, receive, send)
        if scope["type"] != "http" or not scope["path"].startswith("/static/"):
            return await self.app(scope, receive, send)

        async def send2(msg):
            if msg["type"] == "http.response.start":
                msg["headers"] = [(k, v) for k, v in msg.get("headers", []) if k.lower() != b"cache-control"]
                msg["headers"].append((b"cache-control", b"no-cache"))
            await send(msg)
        return await self.app(scope, receive, send2)


LOCAL_HOSTS = ("127.0.0.1", "localhost", "[::1]")


class LocalOnly:
    """Refuses (403) what does not come from this machine's own use of the app. Binding to 127.0.0.1 keeps other
    machines out, but not the web pages open in this machine's browser: any of them can send a request here, and a
    page whose name is made to resolve to 127.0.0.1 (DNS rebinding) could read the answers too.

    - Host must be 127.0.0.1, localhost or [::1] with the port the server listens on: a rebinding page's requests
      carry its own name. This covers every request, so no other site's page can read anything.
    - Except for opening the page or listing projects, every request must also come from the app's own page or from no page at all: its Origin,
      when it has one, must be one of the same three; when it has none (curl, the tests, a script), Sec-Fetch-Site
      must be absent, same-origin or none (typed into the browser). Media reads can populate caches or adopt an old export.

    The port is the one the request arrived on (the ASGI scope's "server"), whatever OSAD_PORT or --port said."""

    def __init__(self, app):
        self.app = app

    @staticmethod
    def refusal(scope) -> str | None:
        """Why this request is refused, or None."""
        port = (scope.get("server") or (None, None))[1] or int(os.environ.get("OSAD_PORT") or 4410)
        hosts = {f"{h}:{port}" for h in LOCAL_HOSTS} | (set(LOCAL_HOSTS) if port == 80 else set())
        got: dict[bytes, list[str]] = {}
        for k, v in scope.get("headers") or []:
            if k in (b"host", b"origin", b"sec-fetch-site"):
                got.setdefault(k, []).append(v.decode("latin-1").strip().lower())
        if len(got.get(b"host", [])) != 1 or got[b"host"][0] not in hosts:
            return f"this server only answers as {', '.join(sorted(hosts))}"
        if scope["method"] in ("GET", "HEAD") and scope["path"] in ("/", "/api/projects"):
            return None
        if b"origin" in got:
            if any(o not in {f"http://{h}" for h in hosts} for o in got[b"origin"]):
                return "requests from other sites are refused"
        elif any(f not in ("same-origin", "none") for f in got.get(b"sec-fetch-site", [])):
            return "requests from other sites are refused"
        return None

    async def __call__(self, scope, receive, send):
        if scope["type"] == "http":     # there are no websocket routes
            why = self.refusal(scope)
            if why:
                return await JSONResponse({"error": why}, 403)(scope, receive, send)
        async def protected(msg):
            if msg["type"] == "http.response.start":
                msg["headers"].extend([(b"x-frame-options", b"DENY"),
                                       (b"content-security-policy", b"frame-ancestors 'none'"),
                                       (b"x-content-type-options", b"nosniff")])
            await send(msg)
        return await self.app(scope, receive, protected)


@contextlib.asynccontextmanager
async def lifespan(app):
    global _busy, _start_error
    if _start_error:
        yield
        return
    _start_error = C.data_refused()
    if _start_error:
        print(_start_error, file=sys.stderr, flush=True)
    elif C.ready():
        try:
            _claim(C.DATA)
        except BlockingIOError:
            _busy = True
            print(BUSY, file=sys.stderr)
        except OSError as e:
            _start_error = str(e)
            print(_start_error, file=sys.stderr)
        else:
            try:
                _start_work()
            except (OSError, ValueError, RuntimeError) as e:
                _start_error = str(e)
                print(_start_error, file=sys.stderr)
    else:
        print("No data folder yet" + (f" ({C.DATA} has no {C.DATA_MARK})" if C.DATA else "") +
              ". The page asks where to make one.", file=sys.stderr, flush=True)
    # Keep the lock until process exit. Workers may still be finishing writes.
    try:
        yield
    finally:
        if _sample:
            _sample.cleanup()


app = LocalOnly(NoCacheStatic(Starlette(routes=routes, lifespan=lifespan, exception_handlers={400: _http_error, 413: _http_error, PermissionError: _refused})))
