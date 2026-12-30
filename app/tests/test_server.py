"""The HTTP API (osad/server.py), exercised over real HTTP: uvicorn is started on a spare local port with the
temporary data folder (never 4410, leaving any running editor alone), and the routes are called with
urllib. (Starlette's TestClient needs httpx, which the venv does not have.)
Not called: POST /api/choose-folder, which opens the macOS folder picker on screen."""
from __future__ import annotations
import json, os, re, signal, socket, subprocess, sys, time, urllib.error, urllib.request
from pathlib import Path
from urllib.parse import quote

from . import base as B
from . import fixtures as FX
from . import measure as M
from osad import config as C, edits as E, media, project as P

# what every project's payload says about its label while it is the default one
LABEL_PAYLOAD = {"label": P.LEGACY_LABEL, "labelKey": media.label_style_key(P.LEGACY_LABEL),
                 "labelFont": {"family": "Helvetica", "style": "Bold", "exact": True},
                 # how the browser imitates the blurred fit background (sigma as a fraction of the short side, brightness)
                 "fitLook": {"blur": 80 / 2160, "dim": 0.6}}


class S:
    proc = None
    base = ""


def pu(u: str) -> str:
    """A project route, as the browser's pUrl() makes it: /api/x -> /api/p/<id>/x, /renders/x -> /p/<id>/renders/x."""
    return f"/api/p/{B.PID}/{u[5:]}" if u.startswith("/api/") else f"/p/{B.PID}{u}"


def call(method: str, path: str, body=None, raw: bytes | None = None, timeout: float = 60, headers: dict | None = None, base: str | None = None):
    """(status, parsed JSON or bytes, headers). Like curl, urllib sends Host (the server's own address) and no Origin;
    headers= adds or replaces request headers. base= is another server than the module's (FirstRun starts its own)."""
    data = raw if raw is not None else (json.dumps(body).encode() if body is not None else None)
    req = urllib.request.Request((base or S.base) + path, data=data, method=method,
                                 headers={**({"Content-Type": "application/json"} if body is not None else {}), **(headers or {})})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            status, payload, headers = r.status, r.read(), dict(r.headers)
    except urllib.error.HTTPError as e:
        status, payload, headers = e.code, e.read(), dict(e.headers)
    if headers.get("content-type", headers.get("Content-Type", "")).startswith("application/json"):
        payload = json.loads(payload)
    return status, payload, headers


def wait_for(fn, what: str, timeout: float = 90, *, interval: float = 0.1):
    end = time.time() + timeout
    while time.time() < end:
        v = fn()
        if v:
            return v
        time.sleep(interval)
    raise AssertionError(f"timed out waiting for {what}")


def start_server(log_path, env: dict | None = None, *, app="osad.server:app"):
    """uvicorn on a spare port, with this process's environment changed by env (a value of None removes the name).
    (process, base URL, open log file); it is up when this returns."""
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    assert port != 4410
    base = f"http://127.0.0.1:{port}"
    e = {k: v for k, v in {**os.environ, **(env or {})}.items() if v is not None}
    log = open(log_path, "w")
    proc = subprocess.Popen([sys.executable, "-m", "uvicorn", app, "--host", "127.0.0.1", "--port", str(port),
                             "--log-level", "warning"], cwd=C.APP_DIR, env=e, stdout=log, stderr=subprocess.STDOUT, start_new_session=True)

    def up():
        if proc.poll() is not None:
            raise AssertionError("the server exited: " + open(log_path).read()[-2000:])
        try:
            return call("GET", "/api/projects", timeout=2, base=base)[0] == 200
        except OSError:
            return False
    try:
        wait_for(up, "the server to start", 30, interval=0.02)
    except BaseException:
        stop_server(proc, log)
        raise
    return proc, base, log


def stop_server(proc, log):
    if proc and proc.poll() is None:
        try:
            # Let uvicorn drain active requests before signalling any leftover media workers.
            proc.terminate()
            proc.wait(10)
            os.killpg(proc.pid, signal.SIGTERM)   # only descendants in this server's session
        except ProcessLookupError:
            proc.wait()
        except subprocess.TimeoutExpired:
            os.killpg(proc.pid, signal.SIGKILL)
            proc.wait()
    log.close()


def setUpModule():
    S.proc, S.base, S.log = start_server(C.DATA / "server.log")


def tearDownModule():
    stop_server(S.proc, S.log)


class Api(B.Case):
    def test_01_startup_scan_and_settings(self):
        """The server scans the library folders when it starts."""
        st = wait_for(lambda: (lambda s: s if s["state"] in ("done", "error") else None)(call("GET", "/api/scan")[1]), "the first scan")
        self.assertEqual((st["state"], st["new"], st["total"], st["errors"], st["failed"]), ("done", 14, 14, [], []))
        code, s, _ = call("GET", "/api/settings")
        self.assertEqual(code, 200)
        self.assertEqual((s["folders"], s["homeTimezone"]), ([str(B.SOURCE)], B.TZ))
        self.assertEqual(sorted(s), ["cameras", "convertVideos", "folders", "homeTimezone", "people"])
        self.assertEqual((s["cameras"]["TestCam A"], s["cameras"]["TestCam B"]), (None, None))

    def test_01b_projects(self):
        """The project list a browser starts from, and the project's own settings (which clips to show, render quality)."""
        code, d, _ = call("GET", "/api/projects")
        want = {"id": B.PID, "name": B.PID, "start": f"{FX.YEAR}-01-01", "end": f"{FX.YEAR}-12-31", "dayStartsAt": 0, "picksPerDay": 1, "width": 2160, "height": 3840,
                "video": {"aspect": "9:16", "show": "vertical", "renderQuality": 80, "fitBackground": "blur", "defaultFrames": 30, "smoothLive": False, **LABEL_PAYLOAD}, "orientation": "vertical",
                "folder": C.short(B.PROJ.dir), "rendersFolder": C.short(B.PROJ.renders_dir)}
        self.assertEqual((code, d), (200, {"app": C.APP_NAME, "dataFolder": C.short(C.DATA), "projects": [want], "broken": [], "lastProject": B.PID}))
        # the page says the same name: the server writes it into the title and the heading
        page = call("GET", "/")[1].decode()
        self.assertIn(f"<title>{C.APP_NAME}</title>", page)
        self.assertIn(f'id="appName" title="{C.APP_NAME}">{C.APP_SHORT}<', page)
        self.assertNotIn("{{", page)
        self.assertEqual(call("GET", pu("/api/project"))[:2], (200, want))
        code, pr, _ = call("PUT", pu("/api/project"), {"video": {"show": "all"}})
        self.assertEqual((code, pr), (200, {**want, "video": {**want["video"], "show": "all"}, "orientation": "all"}))
        code, pr, _ = call("PUT", pu("/api/project"), {"video": {"fitBackground": "black"}})
        self.assertEqual((code, pr["video"]["fitBackground"], P.load(B.PID).fmt.fit_bg), (200, "black", "black"))
        self.assertEqual(call("PUT", pu("/api/project"), {"video": {"fitBackground": "blur"}})[1]["video"]["fitBackground"], "blur")
        for bad, msg in (({"video": {"show": "diagonal"}}, "show must be one of auto, vertical, horizontal, all"),
                         ({"video": {"fitBackground": "white"}}, "fitBackground must be one of blur, black"),
                         ({"video": {"renderQuality": 81}}, "renderQuality must be one of 80, 75"),
                         ({"video": {"aspect": "4:3"}}, "aspect must be one of 9:16, 16:9"), ({"id": "x"}, "cannot change: id"),
                         ({"dayStartsAt": 12}, "dayStartsAt must be a whole hour, 0 to 11"), ({"start": "2032-06-01"}, "a project's start must not be after its end"),
                         ([], "the change must be an object {name, start, end, dayStartsAt, picksPerDay, video: {...}}")):
            self.assertEqual(call("PUT", pu("/api/project"), bad)[:2], (400, {"error": msg}), bad)
        self.assertEqual(call("GET", pu("/api/project"))[1]["video"], {"aspect": "9:16", "show": "all", "renderQuality": 80, "fitBackground": "blur", "defaultFrames": 30, "smoothLive": False, **LABEL_PAYLOAD})
        disk = json.loads(B.PROJ.file.read_text())
        self.assertEqual((disk["video"]["show"], disk["video"]["label"]["size"], disk["format"]), ("all", 202, "osad-project/1"))
        # the id in the URL is the only way to a project: an unknown one is 404 on every project route, and nothing is made
        for method, path in (("GET", "/api/p/nope/project"), ("GET", "/api/p/nope/months"), ("GET", f"/api/p/nope/month/{B.JAN}"),
                             ("PUT", f"/api/p/nope/edits/{B.JAN}"), ("POST", f"/api/p/nope/render/{B.JAN}"), ("GET", "/api/p/nope/year"),
                             ("GET", "/api/p/nope/longclips"), ("GET", "/api/p/nope/longclips/candidates"),
                             ("GET", f"/p/nope/renders/{B.JAN}.mp4"), ("GET", "/api/p/..%2F..%2Fx/months")):
            self.assertEqual(call(method, path, {} if method != "GET" else None)[0], 404, path)
        self.assertEqual(sorted(d.name for d in C.PROJECTS_DIR.iterdir()), [B.PID])
        for old in ("/api/months", f"/api/month/{B.JAN}", f"/api/edits/{B.JAN}", "/api/year", "/api/longclips", f"/renders/{B.JAN}.mp4"):
            self.assertEqual(call("GET", old)[0], 404, f"{old}: there is no route without a project id")
        # 409 for a project whose project.json is broken, and 409 on everything except /, /static/* and /api/projects with no data folder
        bad_dir = C.PROJECTS_DIR / "broken"
        bad_dir.mkdir()
        try:
            (bad_dir / "project.json").write_text("{not json")
            self.assertEqual([b["id"] for b in call("GET", "/api/projects")[1]["broken"]], ["broken"])
            for p in ("/api/p/broken/project", "/api/p/broken/months", "/api/p/broken/longclips/candidates"):
                code, err, _ = call("GET", p)
                self.assertEqual(code, 409, p)
                self.assertIn(b"project.json is not valid", err)
        finally:
            (bad_dir / "project.json").unlink(missing_ok=True)
            bad_dir.rmdir()
        mark, aside = C.DATA / C.DATA_MARK, C.DATA / f".{C.DATA_MARK}.aside"
        mark.rename(aside)
        try:
            self.assertEqual(call("GET", "/")[0], 200)
            self.assertEqual(call("GET", "/static/app.js")[0], 200)
            self.assertEqual(call("GET", "/api/projects")[:2],
                             (200, {"app": C.APP_NAME, "dataFolder": None, "looked": C.short(C.DATA), "suggested": C.short(C.DEFAULT_DATA),
                                    "projects": [], "broken": [], "lastProject": None}))
            # a server that has already worked in a data folder does not take another: its settings and catalog are loaded
            code, got, _ = call("POST", "/api/data", {"path": str(C.DATA / "elsewhere")})
            self.assertEqual(code, 400)
            self.assertIn("Start it again", got["error"])
            self.assertFalse((C.DATA / "elsewhere").exists())
            for p in ("/api/settings", pu("/api/months"), pu("/api/project")):
                self.assertEqual(call("GET", p)[:2], (409, {"error": "no data folder"}), p)
            self.assertEqual(call("POST", "/api/projects", {"name": "x", "start": "2031-01-01", "end": "2031-01-31"})[:2], (409, {"error": "no data folder"}))
            self.assertEqual(call("POST", pu("/api/open"))[:2], (409, {"error": "no data folder"}))
        finally:
            aside.rename(mark)

    def test_01c_new_duplicate_and_open_projects(self):
        """POST /api/projects makes an empty project or a copy of one, with an id made from the name; POST .../open is
        what a fresh browser then starts in. The projects made here are removed again at the end."""
        import shutil
        made = []
        try:
            code, it, _ = call("POST", "/api/projects", {"name": "  Italy Trip! ", "start": "2031-06-01", "end": "2031-06-14"})
            made.append("italy-trip")
            d = C.PROJECTS_DIR / "italy-trip"
            self.assertEqual((code, it), (201, {"id": "italy-trip", "name": "Italy Trip!", "start": "2031-06-01", "end": "2031-06-14", "dayStartsAt": 0, "picksPerDay": 1, "width": 2160, "height": 3840,
                                                "video": {"aspect": "9:16", "show": "auto", "renderQuality": 80, "fitBackground": "blur", "defaultFrames": 30, "smoothLive": False, **LABEL_PAYLOAD}, "orientation": "vertical",
                                                "folder": C.short(d), "rendersFolder": C.short(d / "renders")}))
            self.assertEqual(sorted(x.name for x in d.iterdir()), ["edits", "music", "project.json", "renders"])
            code, m, _ = call("GET", "/api/p/italy-trip/months")
            self.assertEqual((code, [(x["month"], x["target"], x["files"]) for x in m["months"]]), (200, [("2031-06", 14, 0)]))
            # the same name again gets the next free id; an id that is asked for must be free and a slug
            code, it2, _ = call("POST", "/api/projects", {"name": "Italy trip", "start": "2031-06-01", "end": "2031-06-14"})
            made.append("italy-trip-2")
            self.assertEqual((code, it2["id"], it2["name"]), (201, "italy-trip-2", "Italy trip"))
            code, it3, _ = call("POST", "/api/projects", {"name": "Italy trip", "id": "rome", "start": "2031-06-01", "end": "2031-06-14"})
            made.append("rome")
            self.assertEqual((code, it3["id"]), (201, "rome"))
            # what a project starts with (the New project dialog's presets send nothing but these): a trip with no
            # target, landscape, two-second picks, the day in the label, a 4 am day start
            trip = {"name": "Road trip", "start": "2031-06-10", "end": "2031-07-02", "picksPerDay": 0, "dayStartsAt": 4,
                    "video": {"aspect": "16:9", "defaultFrames": 60, "label": {"pattern": "{MMM} {d}"}}}
            code, rt, _ = call("POST", "/api/projects", trip)
            made.append("road-trip")
            self.assertEqual((code, rt["picksPerDay"], rt["dayStartsAt"], rt["width"], rt["height"], rt["orientation"]), (201, 0, 4, 3840, 2160, "horizontal"))
            self.assertEqual((rt["video"]["aspect"], rt["video"]["defaultFrames"], rt["video"]["label"]), ("16:9", 60, {**P.LEGACY_LABEL, "pattern": "{MMM} {d}"}))
            self.assertEqual(call("GET", "/api/p/road-trip/project")[1], rt)
            targets = lambda: [(x["month"], x["target"]) for x in call("GET", "/api/p/road-trip/months")[1]["months"]]   # noqa: E731
            self.assertEqual(targets(), [("2031-06", 0), ("2031-07", 0)])
            self.assertEqual(call("GET", "/api/p/road-trip/month/2031-06")[1]["target"], 0)
            # PUT changes both; a month's target is its days in the range times the picks per day
            code, rt2, _ = call("PUT", "/api/p/road-trip/project", {"picksPerDay": 3, "video": {"defaultFrames": 45}})
            self.assertEqual((code, rt2["picksPerDay"], rt2["video"]["defaultFrames"]), (200, 3, 45))
            self.assertEqual(targets(), [("2031-06", 63), ("2031-07", 6)])
            self.assertEqual(call("GET", "/api/p/road-trip/month/2031-07")[1]["target"], 6)
            for bad, msg in (({"picksPerDay": 2.5}, "picksPerDay must be a whole number, 0 to 20"), ({"video": {"defaultFrames": 301}}, "defaultFrames must be a whole number of frames, 1 to 300")):
                self.assertEqual(call("PUT", "/api/p/road-trip/project", bad)[:2], (400, {"error": msg}), bad)
            self.assertEqual(call("GET", "/api/p/road-trip/project")[1], rt2)
            ok = {"name": "x", "start": "2031-01-01", "end": "2031-01-31"}
            for bad, msg in (({**ok, "id": "rome"}, "there is already a project 'rome'"), ({**ok, "id": "Bad Id"}, "bad project id: 'Bad Id'"),
                             ({**ok, "id": 7}, "bad project id: 7"), ({**ok, "name": "  "}, "name must be text"), ({**ok, "name": 5}, "name must be text"),
                             ({"start": "2031-01-01", "end": "2031-01-31"}, "name must be text"), ({"name": "x"}, "start must be YYYY-MM-DD"),
                             ({**ok, "end": "2030-12-31"}, "a project's start must not be after its end"),
                             ({**ok, "end": "2034-01-01"}, "a project covers at most 36 calendar months"),
                             ({**ok, "video": {"show": "all"}}, "cannot set: video.show"), ({**ok, "video": {"renderQuality": 75}}, "cannot set: video.renderQuality"),
                             ({**ok, "video": {"aspect": "4:3"}}, "aspect must be one of 9:16, 16:9"), ({**ok, "video": 3}, "video must be an object"),
                             ({**ok, "video": {"defaultFrames": 0}}, "defaultFrames must be a whole number of frames, 1 to 300"),
                             ({**ok, "video": {"label": {"pattern": "{nope}"}}}, "label pattern: {nope} is not one of " + ", ".join("{" + t + "}" for t in P.TOKENS)),
                             ({**ok, "picksPerDay": 21}, "picksPerDay must be a whole number, 0 to 20"), ({**ok, "picksPerDay": "1"}, "picksPerDay must be a whole number, 0 to 20"),
                             ({**ok, "dayStartsAt": 12}, "dayStartsAt must be a whole hour, 0 to 11"), ({**ok, "show": "all"}, "cannot set: show"),
                             ({"name": "x", "from": B.PID, "start": "2031-01-01"}, "a copy takes its range and settings from the project it copies; cannot set: start"),
                             ({"name": "x", "from": B.PID, "picksPerDay": 0}, "a copy takes its range and settings from the project it copies; cannot set: picksPerDay"),
                             ({"name": "", "from": B.PID}, "name must be text"), ({"name": "x", "from": B.PID, "id": "rome"}, "there is already a project 'rome'"),
                             ([], "body must be an object")):
                self.assertEqual(call("POST", "/api/projects", bad)[:2], (400, {"error": msg}), bad)
            for src in ("nope", "../x", 5):
                self.assertEqual(call("POST", "/api/projects", {"name": "x", "from": src})[:2], (404, {"error": "no such project to copy"}), src)
            # a source whose project.json is not valid is 409, as on its own routes: the request is not what is wrong
            (C.PROJECTS_DIR / "rome" / "project.json.aside").write_bytes((C.PROJECTS_DIR / "rome" / "project.json").read_bytes())
            try:
                doc = json.loads((C.PROJECTS_DIR / "rome" / "project.json").read_text())
                (C.PROJECTS_DIR / "rome" / "project.json").write_text(json.dumps({**doc, "start": "soon"}))
                self.assertEqual(call("POST", "/api/projects", {"name": "x", "from": "rome"})[:2],
                                 (409, {"error": "this project's project.json is not valid: start must be YYYY-MM-DD"}))
            finally:
                (C.PROJECTS_DIR / "rome" / "project.json.aside").replace(C.PROJECTS_DIR / "rome" / "project.json")
            (C.PROJECTS_DIR / "stray").mkdir()
            try:
                self.assertEqual(call("POST", "/api/projects", {**ok, "id": "stray"})[:2], (400, {"error": "there is already something called 'stray' in the projects folder"}))
            finally:
                (C.PROJECTS_DIR / "stray").rmdir()
            self.assertEqual(sorted(x.name for x in C.PROJECTS_DIR.iterdir()), sorted([B.PID, *made]), "a refused project leaves no folder")
            # a copy: the source's settings (show is "all" since test_01b) and files; from then on the two are separate
            (B.PROJ.music_dir / "tune.txt").write_text("la")
            code, cp, _ = call("POST", "/api/projects", {"name": "Second try", "from": B.PID})
            made.append("second-try")
            src = call("GET", pu("/api/project"))[1]
            cd = C.PROJECTS_DIR / "second-try"
            self.assertEqual((code, cp), (201, {**src, "id": "second-try", "name": "Second try", "folder": C.short(cd), "rendersFolder": C.short(cd / "renders")}))
            self.assertEqual((cd / "music" / "tune.txt").read_text(), "la")
            code, saved, _ = call("PUT", f"/api/p/second-try/edits/{B.JAN}", {"picks": [{"source": "h_b.mov", "inFrame": 0, "id": "c1"}]})
            self.assertEqual((code, [p["id"] for p in saved["picks"]]), (200, ["c1"]))
            self.assertEqual(call("GET", "/api/p/second-try/months")[1]["months"][0]["picks"], 1)
            self.assertEqual((call("GET", pu(f"/api/edits/{B.JAN}"))[1]["picks"], (B.PROJ.edits_dir / f"{B.JAN}.json").exists()), ([], False))
            ps = call("GET", "/api/projects")[1]
            self.assertEqual(([p["id"] for p in ps["projects"]], ps["broken"], ps["lastProject"]), (sorted([B.PID, *made]), [], B.PID))
            # opening: only what a fresh browser starts in changes
            self.assertEqual(call("POST", "/api/p/second-try/open")[:2], (200, cp))
            self.assertEqual(call("GET", "/api/projects")[1]["lastProject"], "second-try")
            self.assertEqual(call("POST", "/api/p/nope/open")[0], 404)
            self.assertEqual(call("GET", "/api/p/second-try/open")[0], 405)
            self.assertEqual(call("POST", pu("/api/open"))[0], 200)
            self.assertEqual(json.loads((C.DATA / C.DATA_MARK).read_text()), {"format": C.DATA_FORMAT, "lastProject": B.PID})
        finally:
            (B.PROJ.music_dir / "tune.txt").unlink(missing_ok=True)
            for pid in made:
                shutil.rmtree(C.PROJECTS_DIR / pid, ignore_errors=True)
        self.assertEqual([p["id"] for p in call("GET", "/api/projects")[1]["projects"]], [B.PID])

    def test_02_put_settings(self):
        code, s, _ = call("PUT", "/api/settings", {"cameras": {"TestCam A": "ANA", "TestCam B": None}})
        self.assertEqual((code, s["cameras"]), (200, {"TestCam A": "ANA", "TestCam B": None}))
        for bad, msg in (({"orientation": "all"}, "unknown settings: orientation"), ({"nope": 1}, "unknown settings: nope"),
                         ({"renderQuality": 80}, "unknown settings: renderQuality"), ({"folders": [str(C.DATA)]}, None)):
            code, err, _ = call("PUT", "/api/settings", bad)
            self.assertEqual(code, 400, bad)
            self.assertEqual(list(err), ["error"])
            if msg:
                self.assertEqual(err["error"], msg)
        # a new person gets an id from the name; deleting them clears per-clip overrides naming them
        people = call("GET", "/api/settings")[1]["people"]
        s = call("PUT", "/api/settings", {"people": people + [{"name": "Zoë", "color": "#112233"}]})[1]
        self.assertEqual(s["people"][-1], {"id": "ZOE", "name": "Zoë", "color": "#112233"})
        call("POST", "/api/overrides", {"ids": ["h_b.mov"], "set": {"who": "ZOE"}})
        s = call("PUT", "/api/settings", {"people": people})[1]
        self.assertEqual(call("POST", "/api/overrides", {"ids": ["h_b.mov"], "set": {}})[1]["clips"][0]["overrides"], {})

    def test_03_catalog_and_scan(self):
        code, c, _ = call("GET", "/api/catalog")
        self.assertEqual((code, c["clips"], c["missing"], c["missingOutside"], c["filetimeDates"], c["unreadable"]), (200, 14, 0, 0, 1, []))
        self.assertEqual(c["folders"], [{"path": str(B.SOURCE), "clips": 14, "missing": 0, "exists": True}])
        self.assertEqual([(x["key"], x["clips"], x["who"]) for x in c["cameras"]], [("TestCam A", 8, "ANA"), ("TestCam B", 4, None), (None, 2, None)])
        self.assertEqual(c["people"]["ANA"], {"clips": 9, "overrides": 1})     # 8 by camera (TestCam A) + 1 named ANA by the old importer
        code, st, _ = call("POST", "/api/scan")
        self.assertEqual(code, 200)
        st = wait_for(lambda: (lambda s: s if s["state"] == "done" else None)(call("GET", "/api/scan")[1]), "the rescan")
        self.assertEqual((st["new"], st["changed"], st["missing"]), (0, 0, 0))
        self.assertEqual(call("POST", "/api/catalog/forget-missing", {})[1], {"forgotten": 0})

    def test_04_months_and_month(self):
        code, m, _ = call("GET", pu("/api/months"))
        self.assertEqual((code, m["year"], len(m["months"])), (200, FX.YEAR, 12))
        self.assertEqual(m["months"][0], {"month": B.JAN, "label": "Jan", "tab": "Jan", "files": 12, "target": 31, "picks": 0, "rendered": False})
        self.assertEqual([x["target"] for x in m["months"][:4]], [31, 28, 31, 30])     # one pick for each day of the month in the range
        self.assertEqual([x["files"] for x in m["months"][:4]], [12, 1, 1, 0])
        code, v, _ = call("GET", pu(f"/api/month/{B.JAN}"))
        self.assertEqual(code, 200)
        self.assertEqual((v["month"], v["label"], v["total"], v["shown"], v["orientation"], v["target"], len(v["days"])), (B.JAN, "Jan", 12, 12, "all", 31, 31))
        self.assertEqual(v["edits"], {"month": B.JAN, "format": "osad-edit-list/2", "fps": 30, "customOrder": False, "picks": [], "hidden": []})
        self.assertEqual((v["setAside"], v["render"], v["suggest"]["optedIn"]), ({}, {"exists": False, "mtime": None, "current": False, "frames": 0}, False))
        clip = v["days"][5]["clips"][0]
        self.assertEqual((clip["name"], clip["date"], clip["time"], clip["who"], clip["camera"], clip["vertical"], clip["upright_w"], clip["upright_h"]),
                         ("h_b.mov", "2031-01-06", "09:30:00", None, "TestCam B", False, 480, 270))
        self.assertEqual((clip["strip"]["tileH"], clip["dense"]["tileH"], clip["sortKey"]), (256, 320, "2031-01-06T09:30:00_h_b.mov"))
        self.assertEqual(v["days"][6]["clips"][0]["who"], "ANA")               # rot270_c, TestCam A -> ANA
        # which clips are shown only filters clips that have no pick. A picked horizontal clip stays in a month
        # that shows vertical clips, is not set aside, and keeps "fit" through a save
        call("PUT", pu("/api/project"), {"video": {"show": "vertical"}})
        try:
            self.assertEqual((lambda v: (v["shown"], v["hiddenNames"]))(call("GET", pu(f"/api/month/{B.JAN}"))[1]), (11, ["h_b.mov"]))
            code, saved, _ = call("PUT", pu(f"/api/edits/{B.JAN}"), {"picks": [{"id": "wide", "source": "h_b.mov", "inFrame": 3, "frames": 6, "fit": "fit"},
                                                                         {"id": "tall", "source": "v_a.mov", "inFrame": 3, "frames": 6, "fit": "crop"}]})
            self.assertEqual((code, sorted((p["id"], p.get("fit") or "") for p in saved["picks"])), (200, [("tall", ""), ("wide", "fit")]))
            v = call("GET", pu(f"/api/month/{B.JAN}"))[1]
            self.assertEqual((v["shown"], v["hiddenOrientation"], v["hiddenNames"], v["setAside"]), (12, 0, [], {}))
            self.assertEqual([c["name"] for c in v["days"][5]["clips"]], ["h_b.mov"])
            self.assertEqual(call("GET", pu("/api/months"))[1]["months"][0]["picks"], 2)
        finally:
            E.edits_path(B.PROJ, B.JAN).unlink(missing_ok=True)   # as it was: no list for January yet
            call("PUT", pu("/api/project"), {"video": {"show": "all"}})
        # a month that is not one of the project's (malformed, or outside its range) is 404 on every month route
        for month in ("2031-13", "nope", "2030-12", "2032-01"):
            for method, path in (("GET", f"/api/month/{month}"), ("GET", f"/api/edits/{month}"), ("PUT", f"/api/edits/{month}"), ("POST", f"/api/render/{month}"),
                                 ("GET", f"/api/render/{month}"), ("GET", f"/api/loudness/{month}"), ("GET", f"/api/suggest/{month}"), ("GET", f"/renders/{month}.mp4")):
                self.assertEqual(call(method, pu(path), {"picks": []} if method != "GET" else None)[0], 404, f"{method} {path}")
        self.assertEqual(sorted(f.name for f in B.PROJ.edits_dir.glob("20*.json")), [], "nothing was written for them")

    def test_05_edit_list_put_and_get(self):
        doc = {"customOrder": False, "hidden": ["vfr_g.mov"], "picks": [
            {"source": "noaudio_f.mov", "inFrame": 3, "frames": 6, "crop": {"x": 0.5, "y": 0.5, "zoom": 1}, "id": "p_two"},
            {"source": "h_b.mov", "in": 0.2, "frames": 5, "crop": {"x": 0.25, "y": 2, "zoom": 1.5}, "gain": 2.04, "id": "p_one"},
            {"source": "feb_j.mov", "inFrame": 0, "id": "p_feb"}]}
        code, saved, _ = call("PUT", pu(f"/api/edits/{B.JAN}"), doc)
        self.assertEqual(code, 200)
        self.assertEqual([(p["id"], p["order"], p["inFrame"], p["frames"]) for p in saved["picks"]], [("p_one", 1, 6, 5), ("p_two", 2, 3, 6), ("p_feb", 3, 0, 30)])
        self.assertEqual((saved["picks"][0]["crop"], saved["picks"][0]["gain"], saved["hidden"]), ({"x": 0.25, "y": 1.0, "zoom": 1.5}, 2.0, ["vfr_g.mov"]))
        self.assertIn("updated", saved)
        self.assertEqual(call("GET", pu(f"/api/edits/{B.JAN}"))[1], {k: v for k, v in saved.items() if k != "updated"})
        self.assertTrue(saved["revision"])
        self.assertEqual(json.loads((B.PROJ.edits_dir / f"{B.JAN}.json").read_text()), {k: v for k, v in saved.items() if k != "revision"})
        v = call("GET", pu(f"/api/month/{B.JAN}"))[1]
        self.assertEqual(v["setAside"], {"feb_j.mov": "moved"})
        self.assertEqual(call("GET", pu("/api/months"))[1]["months"][0]["picks"], 2)
        code, loud, _ = call("GET", pu(f"/api/loudness/{B.JAN}"))
        self.assertEqual((code, loud["month"], sorted(loud["picks"])), (200, B.JAN, ["p_one", "p_two"]))
        self.assertEqual(loud["picks"]["p_two"], {"db": None, "peak": None, "silent": True})
        self.assertClose(loud["picks"]["p_one"]["db"], -17.0, 1.0, "RMS of a 0.25 / 0.125 stereo tone")
        self.assertEqual(loud["picks"]["p_one"]["silent"], False)

    def test_06_overrides(self):
        self.assertEqual(call("POST", "/api/overrides", {"ids": []})[:2], (400, {"error": "no clips given"}))
        self.assertEqual(call("POST", "/api/overrides", {"ids": ["nope.mov"], "set": {"who": None}})[:2], (404, {"error": "unknown clip: 'nope.mov'"}))
        self.assertEqual(call("POST", "/api/overrides", {"ids": ["h_b.mov"], "set": {"date": "2031-02-30"}})[:2], (400, {"error": "date must be YYYY-MM-DD"}))
        self.assertEqual(call("POST", "/api/overrides", [1])[:2], (400, {"error": "body must be an object"}))
        code, r, _ = call("POST", "/api/overrides", {"ids": ["h_b.mov"], "set": {"date": "2031-02-03", "who": "BEN"}})
        self.assertEqual(code, 200)
        self.assertEqual(r, {"clips": [{"id": "h_b.mov", "overrides": {"date": "2031-02-03", "who": "BEN"}, "date": "2031-02-03", "time": "09:30:00"}],
                             "previous": {"h_b.mov": {}}, "moved": [{"project": B.PID, "id": "h_b.mov", "from": B.JAN, "to": B.FEB, "picks": 1, "hidden": False}]})
        self.assertEqual([p["id"] for p in call("GET", pu(f"/api/edits/{B.FEB}"))[1]["picks"]], ["p_one"])
        self.assertEqual([p["id"] for p in call("GET", pu(f"/api/edits/{B.JAN}"))[1]["picks"]], ["p_two", "p_feb"])
        code, r, _ = call("POST", "/api/overrides", {"restore": r["previous"]})
        self.assertEqual((code, r["moved"]), (200, [{"project": B.PID, "id": "h_b.mov", "from": B.FEB, "to": B.JAN, "picks": 1, "hidden": False}]))
        self.assertEqual([p["id"] for p in call("GET", pu(f"/api/edits/{B.JAN}"))[1]["picks"]], ["p_one", "p_two", "p_feb"])

    def test_06b_project_day_and_day_start_over_http(self):
        """The editor's route: the date it sends is the project day, turned into the wall-clock date on the server.
        And PUT project with a new day-start hour moves the picks it affects. Everything is put back at the end."""
        jan = lambda: [p["id"] for p in call("GET", pu(f"/api/edits/{B.JAN}"))[1]["picks"]]
        self.assertEqual(call("POST", "/api/overrides", {"ids": ["h_b.mov"], "set": {"day": "2031-01-20"}})[:2],
                         (400, {"error": "day needs a project (use date, or the project's overrides route)"}))
        self.assertEqual(call("POST", "/api/p/nope/overrides", {"ids": ["h_b.mov"], "set": {"day": "2031-01-20"}})[0], 404)
        self.assertEqual(call("POST", pu("/api/overrides"), {"ids": ["h_b.mov"], "set": {"day": "2031-01-20", "date": "2031-01-20"}})[:2],
                         (400, {"error": "give day or date, not both"}))
        # h_b.mov is 09:30 on Jan 6. With the day starting at 11 it belongs to Jan 5, and the last day of December for a Jan 1 clip
        code, pr, _ = call("PUT", pu("/api/project"), {"dayStartsAt": 11})
        self.assertEqual((code, pr["dayStartsAt"], "moved" in pr), (200, 11, False))     # no pick left January
        v = call("GET", pu(f"/api/month/{B.JAN}"))[1]
        self.assertEqual([c["name"] for c in v["days"][4]["clips"]], ["h_b.mov"])
        code, r, _ = call("POST", pu("/api/overrides"), {"ids": ["h_b.mov"], "set": {"day": "2031-01-31"}})
        self.assertEqual((code, r["clips"], r["moved"]), (200, [{"id": "h_b.mov", "overrides": {"date": "2031-02-01"}, "date": "2031-02-01", "time": "09:30:00", "day": "2031-01-31"}], []))
        # back to midnight: the clip is now a February clip by the clock, and its pick goes there with it
        code, pr, _ = call("PUT", pu("/api/project"), {"dayStartsAt": 0})
        self.assertEqual((code, pr["dayStartsAt"], pr["moved"]), (200, 0, [{"project": B.PID, "id": "h_b.mov", "from": B.JAN, "to": B.FEB, "picks": 1, "hidden": False}]))
        self.assertEqual(jan(), ["p_two", "p_feb"])
        code, r, _ = call("POST", pu("/api/overrides"), {"restore": r["previous"]})
        self.assertEqual((code, len(r["moved"]), jan()), (200, 1, ["p_one", "p_two", "p_feb"]))

    def test_07_render_start_progress_and_file(self):
        self.assertEqual(call("GET", pu(f"/api/render/{B.JAN}"))[1], {"state": "idle", "exists": False, "mtime": None, "current": False, "frames": 0})
        self.assertEqual(call("GET", pu(f"/renders/{B.JAN}.mp4"))[0], 404)
        code, st, _ = call("POST", pu(f"/api/render/{B.JAN}"))
        self.assertEqual((code, st["month"]), (200, B.JAN))
        self.assertIn(st["state"], ("queued", "rendering"))
        seen = []

        def done():
            s = call("GET", pu(f"/api/render/{B.JAN}"))[1]
            seen.append(s["progress"])
            return s if s["state"] in ("done", "error") else None
        st = wait_for(done, "the render")
        self.assertEqual((st["state"], st["message"]), ("done", "Rendered 2 clips, 11 frames · 1 pick skipped (clip not available)"))
        self.assertEqual((st["framesDone"], st["framesTotal"], st["segmentsDone"], st["segmentsTotal"], st["progress"], st["exists"]), (12, 12, 2, 2, 1.0, True))
        self.assertEqual(st["skipped"], [{"id": "p_feb", "source": "feb_j.mov", "why": "moved"}])
        self.assertEqual(seen, sorted(seen), "progress went backwards")
        code, body, headers = call("GET", pu(f"/renders/{B.JAN}.mp4"))
        self.assertEqual((code, headers.get("content-type")), (200, "video/mp4"))
        self.assertEqual(headers.get("content-disposition"), "inline; filename*=utf-8''" + quote(call("GET", pu("/api/project"))[1]["name"] + " Jan.mp4"))   # RFC 5987, as Starlette writes a name with a space
        out = B.PROJ.renders_dir / f"{B.JAN}.mp4"
        self.assertEqual(body, out.read_bytes())
        self.assertEqual(M.video_format(out), M.MONTH_FORMAT)
        self.assertEqual(len(M.video_pts(out)), 11)
        self.assertEqual(call("GET", pu("/api/months"))[1]["months"][0]["rendered"], True)
        self.assertEqual(call("GET", pu(f"/api/month/{B.JAN}"))[1]["render"]["exists"], True)
        self.assertEqual(call("POST", pu(f"/api/render/{B.MAR}"))[0], 200)          # nothing to render: the job reports the error
        st = wait_for(lambda: (lambda s: s if s["state"] in ("done", "error") else None)(call("GET", pu(f"/api/render/{B.MAR}"))[1]), "the empty render")
        self.assertEqual((st["state"], st["message"], st["exists"]), ("error", "no picks in edit list", False))

    def test_08_previews(self):
        """Filmstrip, still and proxy for a clip (what the editor shows before any render)."""
        for path, kind in ((f"/api/strip/{quote('h_b.mov')}", "image/jpeg"), ("/api/frame/h_b.mov?f=7", "image/jpeg"), ("/api/proxy/h_b.mov", "video/mp4")):
            code, body, headers = call("GET", path, timeout=120)
            self.assertEqual((code, headers.get("content-type")), (200, kind), path)
            self.assertGreater(len(body), 500)
        px = next(C.PROXY_DIR.glob("h_b.mov.*.mp4"))
        f = M.video_format(px)
        self.assertEqual((f["codec"], f["size"], f["r_frame_rate"], f["audio"]), ("h264", (2276, 1280), "30/1", ("aac", 48000, 2)))
        self.assertEqual(len(M.video_pts(px)), 40)      # frame k of the proxy is the clip at k/30
        # the culling grid's loop: exactly the pick's frames, over and over, small and silent; held past the clip's end
        for f, n, z, h, want in ((5, 7, 1, 480, list(range(5, 12))), (36, 6, 1, 480, [36, 37, 38, 39, 39, 39]), (0, 4, 2, 960, [0, 1, 2, 3])):
            with self.subTest(f=f, n=n, z=z):
                code, body, headers = call("GET", f"/api/loop/h_b.mov?f={f}&n={n}&z={z}", timeout=120)
                self.assertEqual((code, headers.get("content-type")), (200, "video/mp4"))
                lp = next(C.LOOP_DIR.glob(f"h_b.mov.*.f{f}n{n}h{h}.mp4"))
                self.assertEqual(lp.read_bytes(), body)
                v = M.video_format(lp)
                self.assertEqual((v["codec"], v["size"][1], v["r_frame_rate"], v["audio"]), ("h264", h, "30/1", ("aac", 48000, 1)), "the silent track keeps the loop from losing frames")
                self.assertLess(abs(float(M.probe(lp)["format"]["duration"]) - len(M.video_pts(lp)) / 30), 0.03, "the sound is as long as the picture")
                pts = M.video_pts(lp)
                self.assertTrue(M.is_cfr30(pts), "no gap where one repeat meets the next")
                self.assertEqual((len(pts) % n, len(pts) >= C.LOOP_SECONDS * 30), (0, True), "whole repeats only")
                whole, size = (0, 0, 2160, 3840), v["size"]
                src, got = M.frame_means(px, whole, (2276, 1280)), M.frame_means(lp, whole, size)
                gap = lambda a, b: max(abs(x - y) for x, y in zip(a, b))   # noqa: E731
                for k in (*range(n), n, 2 * n - 1, len(pts) - 1):
                    near = min(range(len(src)), key=lambda i: gap(src[i], got[k]))
                    self.assertLessEqual(gap(src[want[k % n]], got[k]), gap(src[near], got[k]) + 0.5, f"frame {k} looks like {near}, not {want[k % n]}")
        # &s=1 (a smoothed Live Photo) means nothing for a clip that is not one: the same file is served
        self.assertEqual(call("GET", "/api/loop/h_b.mov?f=5&n=7&z=1&s=1")[1], next(C.LOOP_DIR.glob("h_b.mov.*.f5n7h480.mp4")).read_bytes())
        self.assertEqual(call("GET", "/api/loop/h_b.mov?f=x")[0], 404)
        self.assertFalse([x for x in C.TMP_DIR.iterdir() if ".f5n7" in x.name], "no work files left")
        for path in ("/api/strip/nope.mov", "/api/frame/nope.mov", "/api/proxy/nope.mov", "/api/loop/nope.mov"):
            self.assertEqual(call("GET", path)[0], 404, path)
        code, px, _ = call("GET", "/api/proxies")
        self.assertEqual((code, px["project"], px["month"]), (200, B.PID, B.JAN), "the proxy batch says whose month it is")
        code, mine, _ = call("GET", f"/api/proxies?project={B.PID}&month={B.JAN}")
        self.assertEqual((code, mine["project"], mine["month"], mine["total"]), (200, B.PID, B.JAN, px["total"]), "a tab asks for its own batch")
        code, other, _ = call("GET", f"/api/proxies?project=nope&month={B.JAN}")
        self.assertEqual((code, other["total"], other["done"]), (200, 0, 0), "another project's month is not this one's batch")

    def test_09_long_clips_and_title(self):
        code, d, _ = call("GET", pu("/api/longclips"))
        self.assertEqual((code, d["clips"], d["titleDefaults"]), (200, [], {"size": 240, "y": 0.335, "fade": 45, "shadow": True, "text": B.PROJ.name}))
        code, d, _ = call("PUT", pu("/api/longclips"), {"clips": [{"id": "lc_t", "source": "noaudio_f.mov", "inFrame": 2, "frames": 6, "fadeIn": 2}]})
        self.assertEqual((code, [c["id"] for c in d["clips"]], d["renders"]), (200, ["lc_t"], {"lc_t": {"exists": False, "mtime": None, "current": False}}))
        self.assertEqual(d["info"]["noaudio_f.mov"]["name"], "noaudio_f.mov")
        code, c, _ = call("GET", pu("/api/longclips/candidates?min=1"))
        self.assertEqual((code, len(c["clips"])), (200, 3))                 # the three tiny clips of a second or more
        self.assertTrue({"fps24_h.mov", "h_b.mov"} <= {x["name"] for x in c["clips"]} and all(x["duration"] >= 1 for x in c["clips"]))
        self.assertEqual(call("POST", pu("/api/longclips/lc_nope/render"))[0], 404)
        self.assertEqual(call("POST", pu("/api/longclips/lc_t/render"))[0], 200)
        st = wait_for(lambda: (lambda s: s if s["state"] in ("done", "error") else None)(call("GET", pu("/api/longclips/lc_t/render"))[1]), "the long clip")
        self.assertEqual((st["state"], st["message"], st["render"]["current"]), ("done", "Rendered 0.2 s", True))
        self.assertEqual(call("GET", pu("/api/longclips"))[1]["revision"], d["revision"])
        code, body, headers = call("GET", pu("/renders/clips/lc_t.mp4"))
        self.assertEqual((code, headers.get("content-type"), len(M.video_pts(B.PROJ.renders_dir / "clips" / "lc_t.mp4"))), (200, "video/mp4", 6))
        code, body, headers = call("GET", pu("/api/title.png?text=" + quote("Hi\nthere") + "&size=200&y=0.4&shadow=0&w=360"))
        self.assertEqual((code, headers.get("content-type"), body[:8]), (200, "image/png", b"\x89PNG\r\n\x1a\n"))
        self.assertEqual(call("GET", pu("/api/title.png?text="))[0], 404)

    def test_09c_label_settings_image_and_clip_labels(self):
        """PUT project changes the label; label.png is the picture the render overlays, scaled; every clip of the month
        says what its label reads; a long clip's label is any text."""
        import io
        from PIL import Image

        def png(query):
            code, body, headers = call("GET", pu("/api/label.png?" + query))
            self.assertEqual((code, headers.get("content-type")), (200, "image/png"), query)
            return Image.open(io.BytesIO(body))
        labels = lambda: {c["name"]: c["label"] for d in call("GET", pu(f"/api/month/{B.JAN}"))[1]["days"] for c in d["clips"]}
        long_before = call("GET", pu("/api/longclips"))[1]["clips"]
        try:
            self.assertEqual(set(labels().values()), {"Jan"})
            im = png("text=Jan&w=540")
            self.assertEqual((im.size, im.mode), ((540, 960), "RGBA"))
            self.assertEqual(im.tobytes(), Image.open(media.label_png("Jan", P.LEGACY_LABEL, (2160, 3840), 540)).tobytes(), "the file the render overlays, scaled")
            self.assertEqual(png("w=540").tobytes(), im.tobytes(), "no text: the pattern on the project's first day")
            self.assertEqual(png(f"day={B.Y}-02-03&w=540").getchannel("A").getbbox(), png("text=Feb&w=540").getchannel("A").getbbox())
            draft = png("text=Jan&w=540&style=" + quote(json.dumps({"position": "top-right", "size": 120})))
            self.assertLess(draft.getchannel("A").getbbox()[3], 100, "a draft style is drawn without being saved")
            self.assertEqual(call("GET", pu("/api/project"))[1]["video"]["label"], P.LEGACY_LABEL)
            self.assertEqual(png("w=540&style=" + quote(json.dumps({"pattern": "{d}"}))).getchannel("A").getbbox(), png("text=1&w=540").getchannel("A").getbbox())
            # the text is drawn as given, like the render: two spaces stay two, and a long text is not cut short
            for text in ("A  B", "Saturday September 27 · Day 270 of the whole long year 2031"):
                self.assertEqual(png("w=540&text=" + quote(text)).tobytes(), Image.open(media.label_png(text, P.LEGACY_LABEL, (2160, 3840), 540)).tobytes(), text)
            self.assertNotEqual(png("w=540&text=" + quote("A  B")).tobytes(), png("w=540&text=" + quote("A B")).tobytes())
            self.assertEqual(call("GET", pu("/api/label.png?text=" + "x" * 301))[0], 400)
            self.assertEqual(call("GET", pu("/api/label.png?text=" + quote("a\nb")))[0], 400)
            self.assertEqual(call("GET", pu("/api/label.png?text="))[0], 404)
            self.assertEqual(call("GET", pu("/api/label.png?style=" + quote(json.dumps({"pattern": ""}))))[0], 404)
            for bad in ("style=" + quote("{"), "style=" + quote(json.dumps({"size": 9})), "style=" + quote(json.dumps({"nope": 1})), "style=3",
                        "day=yesterday", "text=Jan&w=wide"):
                self.assertEqual(call("GET", pu("/api/label.png?" + bad))[0], 400, bad)
            self.assertEqual(call("GET", "/api/p/nope/label.png?text=Jan")[0], 404)
            # saving it
            key = call("GET", pu("/api/project"))[1]["video"]["labelKey"]
            code, pr, _ = call("PUT", pu("/api/project"), {"video": {"label": {"pattern": "{MMM} {d}"}}})
            self.assertEqual((code, pr["video"]["label"], pr["video"]["labelKey"]), (200, {**P.LEGACY_LABEL, "pattern": "{MMM} {d}"}, key))
            got = labels()
            self.assertEqual((got["h_b.mov"], len(set(got.values())) > 1), ("Jan 6", True))
            code, pr, _ = call("PUT", pu("/api/project"), {"video": {"label": {"position": "top-left", "color": "#FF0000"}}})
            self.assertEqual((code, pr["video"]["label"]), (200, {**P.LEGACY_LABEL, "pattern": "{MMM} {d}", "position": "top-left", "color": "#ff0000"}))
            self.assertNotEqual(pr["video"]["labelKey"], key, "the key in the image URLs follows the look")
            im = png("text=Jan&w=540")
            box = im.getchannel("A").getbbox()
            self.assertLess(box[3], 100)
            self.assertEqual(max(im.getdata(), key=lambda px: px[3]), (255, 0, 0, 255), "inside a letter")
            for bad, msg in (({"video": {"label": {"pattern": "{day}"}}}, "label pattern: {day} is not one of"), ({"video": {"label": {"margin": 3}}}, "cannot change: video.label.margin"),
                             ({"video": {"label": {"size": 12}}}, "label size must be a number from 40 to 600")):
                code, err, _ = call("PUT", pu("/api/project"), bad)
                self.assertEqual(code, 400)
                self.assertIn(msg, err["error"])
            # a font that is not installed: the project keeps asking for it, and says what stands in
            code, pr, _ = call("PUT", pu("/api/project"), {"video": {"label": {"font": {"family": "No Such Font 123", "style": "Bold"}}}})
            self.assertEqual((code, pr["video"]["label"]["font"], pr["video"]["labelFont"]),
                             (200, {"family": "No Such Font 123", "style": "Bold"}, {"family": "Helvetica", "style": "Bold", "exact": False}))
            # a long clip's label is its own text
            code, d, _ = call("PUT", pu("/api/longclips"), {"clips": [*long_before, {"id": "lc_lbl", "source": "v_a.mov", "frames": 6, "label": " New  Year "}]})
            self.assertEqual((code, d["clips"][-1]["label"]), (200, "New Year"))
        finally:
            call("PUT", pu("/api/project"), {"video": {"label": P.LEGACY_LABEL}})
            call("PUT", pu("/api/longclips"), {"clips": long_before})
        self.assertEqual(call("GET", pu("/api/project"))[1]["video"], {"aspect": "9:16", "show": "all", "renderQuality": 80, "fitBackground": "blur", "defaultFrames": 30, "smoothLive": False, **LABEL_PAYLOAD})

    def test_09b_aspect_payload_and_title_dimensions(self):
        import io
        from PIL import Image
        try:
            code, pr, _ = call("PUT", pu("/api/project"), {"video": {"aspect": "16:9", "show": "auto"}})
            self.assertEqual((code, pr["width"], pr["height"], pr["orientation"]), (200, 3840, 2160, "horizontal"))
            code, body, _ = call("GET", pu("/api/title.png?text=Wide&w=720"))
            self.assertEqual(code, 200)
            self.assertEqual(Image.open(io.BytesIO(body)).size, (720, 405))
            # A finished job can still describe the old aspect; existence is not currency.
            month = call("GET", pu(f"/api/month/{B.JAN}"))[1]["render"]
            status = call("GET", pu(f"/api/render/{B.JAN}"))[1]
            self.assertEqual((month["exists"], month["current"], status["state"], status["current"]), (True, False, "done", False))
            self.assertFalse(call("GET", pu("/api/months"))[1]["months"][0]["rendered"])
            view = call("GET", pu("/api/year"))[1]
            self.assertEqual((view["width"], view["height"]), (3840, 2160))
            self.assertEqual([(e["width"], e["height"]) for e in view["exports"]], [(1280, 720), (1920, 1080), (3840, 2160)])
            self.assertEqual(call("GET", "/api/p/nope/title.png?text=Wide")[0], 404)
        finally:
            call("PUT", pu("/api/project"), {"video": {"aspect": "9:16", "show": "all"}})

    def test_10_year(self):
        code, y, _ = call("GET", pu("/api/year"))
        self.assertEqual((code, y["year"], y["totalFrames"], y["job"], y["doc"]["longClips"]), (200, FX.YEAR, 11, {"state": "idle"}, []))
        self.assertEqual([(i["kind"], i["id"], i["frames"], i["render"]["current"]) for i in y["sequence"]], [("month", B.JAN, 11, True)])
        code, y, _ = call("PUT", pu("/api/year"), {"longClips": [{"id": "lc_t", "after": "start"}], "musicGain": -99, "resolution": 720})
        self.assertEqual((code, y["doc"]["musicGain"], y["doc"]["resolution"], y["totalFrames"]), (200, -40.0, 720, 17))
        self.assertEqual([(i["kind"], i["id"], i["start"]) for i in y["sequence"]], [("long", "lc_t", 0), ("month", B.JAN, 6)])
        self.assertEqual(call("POST", pu("/api/year/render"), {"what": "nonsense"})[:2], (400, {"error": "bad request"}))
        # music upload, listing, peaks, download
        import array, wave, io
        buf = io.BytesIO()
        with wave.open(buf, "wb") as w:
            w.setnchannels(1)
            w.setsampwidth(2)
            w.setframerate(8000)
            w.writeframes(array.array("h", [3000, -3000] * 4000).tobytes())
        code, info, _ = call("POST", pu("/api/year/music?name=") + quote("My Song.WAV"), raw=buf.getvalue())
        self.assertEqual((code, info["file"], info["duration"]), (200, "My Song.wav", 1.0))
        self.assertEqual(call("POST", pu("/api/year/music?name=notes.txt"), raw=b"x")[0], 400)
        self.assertEqual(call("POST", pu("/api/year/music?name=fake.mp3"), raw=b"not sound")[0], 400)
        self.assertEqual([m["file"] for m in call("GET", pu("/api/year"))[1]["musicFiles"]], ["My Song.wav"])
        code, pk, headers = call("GET", pu("/api/year/peaks/") + quote("My Song.wav"))
        self.assertEqual((code, pk["perSec"], len(pk["peaks"]), headers.get("cache-control")), (200, 25, 25, "no-cache"))
        self.assertEqual(call("GET", pu("/api/year/music/") + quote("My Song.wav"))[1], buf.getvalue())
        self.assertEqual(call("GET", pu("/api/year/music/nope.wav"))[0], 404)
        self.assertEqual(call("GET", pu("/renders/year/720p.mp4"))[0], 404)
        # export at 720p over HTTP
        from osad import server as SV   # only for reveal(), called here with a stand-in for `open`
        seen = []
        code, st, _ = call("POST", pu("/api/year/render"), {"what": "export", "resolution": 720})
        self.assertEqual(code, 200)
        st = wait_for(lambda: (lambda j: j if j["state"] in ("done", "error") else None)(call("GET", pu("/api/year"))[1]["job"]), "the year export")
        self.assertEqual((st["state"], st["message"]), ("done", "1 month, 1 s, 720×1280, no music"))
        self.assertEqual(call("GET", pu("/api/year"))[1]["revision"], y["revision"], "uploads and exports leave the timeline alone")
        code, body, headers = call("GET", pu("/renders/year/720p.mp4"))
        self.assertEqual((code, headers.get("content-type")), (200, "video/mp4"))
        # served under a name made from the project's, to be played in the page (not handed over as a download)
        name = call("GET", pu("/api/project"))[1]["name"]
        self.assertEqual(headers.get("content-disposition"), "inline; filename*=utf-8''" + quote(f"{name} 720p.mp4"))
        out = B.PROJ.renders_dir / "full-720p.mp4"
        # Show in Finder: only for an export that exists (the one that does is not opened here: it would show a window)
        self.assertEqual(call("POST", pu("/api/year/reveal/4k"))[0], 404)
        self.assertEqual(call("POST", pu("/api/year/reveal/nope"))[0], 404)
        self.assertEqual(call("GET", pu("/api/year/reveal/720p"))[0], 405)
        self.assertEqual(SV.reveal(out, run=lambda cmd, **kw: (seen.append(cmd), subprocess.CompletedProcess(cmd, 0, "", ""))[1]), {"status": "ok"})
        self.assertEqual(seen, [["open", "-R", str(out)]])
        self.assertEqual(SV.reveal(out, run=lambda cmd, **kw: subprocess.CompletedProcess(cmd, 1, "", "no Finder\n")), {"status": "error", "error": "no Finder"})
        self.assertEqual((M.video_format(out)["size"], len(M.video_pts(out))), ((720, 1280), 17))

    def test_10b_play_order_and_videos_from_the_disk(self):
        # the stored order: the month before the clip; an order is only in the document once it was given
        code, y, _ = call("GET", pu("/api/year"))
        self.assertNotIn("sequence", y["doc"])
        self.assertEqual([(i["kind"], i["id"]) for i in y["sequence"]], [("long", "lc_t"), ("month", B.JAN)])
        lc = next(c for c in y["longClips"] if c["id"] == "lc_t")
        self.assertEqual((lc["available"], lc["source"], lc["inFrame"], lc["url"], lc["render"]["current"]), (True, "noaudio_f.mov", 2, pu("/renders/clips/lc_t.mp4"), True))
        code, y, _ = call("PUT", pu("/api/year"), {**y["doc"], "sequence": [{"month": B.JAN}, {"clip": "lc_t"}, {"clip": "lc_nope"}]})
        self.assertEqual((code, [(i["kind"], i["id"], i["start"]) for i in y["sequence"]]), (200, [("month", B.JAN, 0), ("long", "lc_t", 11)]))
        self.assertEqual(y["doc"]["sequence"][:2], [{"month": B.JAN}, {"clip": "lc_t"}])
        self.assertFalse(next(e for e in y["exports"] if e["name"] == "720p")["current"], "a new order is a new video")
        # videos by path (what the file picker does with what was chosen) and by name and size (a drop)
        self.assertEqual(call("POST", "/api/videos/add", {"paths": []})[0], 400)
        self.assertEqual(call("POST", "/api/videos/find", {"files": [{"name": "a/b.mov", "size": 1}]})[0], 400)
        self.assertEqual(call("GET", "/api/videos/find")[0], 405)
        lib = B.SOURCE / "h_b.mov"
        code, r, _ = call("POST", "/api/videos/add", {"paths": [str(lib), str(B.SOURCE / "nope.mov")]})
        self.assertEqual((code, [(v["name"], v["file"], v["outside"]) for v in r["found"]], [f["file"] for f in r["failed"]]),
                         (200, [("h_b.mov", "h_b.mov", False)], ["nope.mov"]))
        code, r, _ = call("POST", "/api/videos/find", {"files": [{"name": "h_b.mov", "size": lib.stat().st_size}]})
        self.assertEqual((code, [(v["name"], v["asked"], v["outside"]) for v in r["found"]], r["notFound"]), (200, [("h_b.mov", "h_b.mov", False)], []))
        from osad import server as SV
        self.assertEqual(SV.choose_videos(run=lambda cmd, **kw: subprocess.CompletedProcess(cmd, 0, "/a/One.mov\n/b/Two.mp4\n", "")),
                         {"status": "ok", "paths": ["/a/One.mov", "/b/Two.mp4"]} if sys.platform == "darwin" else {"status": "unavailable", "error": "The file picker needs macOS."})
        if sys.platform == "darwin":
            self.assertEqual(SV.choose_videos(run=lambda cmd, **kw: subprocess.CompletedProcess(cmd, 1, "", "execution error: User canceled. (-128)")), {"status": "cancelled"})

    def test_11_page_and_static_files(self):
        code, body, headers = call("GET", "/")
        self.assertEqual((code, headers.get("content-type"), headers.get("cache-control")), (200, "text/html; charset=utf-8", "no-cache"))
        html = body.decode()
        scripts = re.findall(r'<script src="/static/([^"?]+)', html)
        self.assertCountEqual(scripts, [p.name for p in (C.APP_DIR / "web").glob("*.js")])
        self.assertEqual(scripts[0], "app.js")
        self.assertEqual(scripts[-2:], ["clipedit.js", "yearedit.js"])
        for f in [*scripts, "styles.css"]:
            self.assertRegex(html, rf"/static/{re.escape(f)}\?v=\d+")
            code, body, headers = call("GET", f"/static/{f}")
            self.assertEqual((code, headers.get("cache-control"), body), (200, "no-cache", (C.APP_DIR / "web" / f).read_bytes()))
        self.assertEqual(call("GET", "/api/nope")[0], 404)

    def test_12_suggestions_are_off_until_asked_for(self):
        code, s, _ = call("GET", pu(f"/api/suggest/{B.JAN}"))
        self.assertEqual((code, s["optedIn"], s["results"]), (200, False, {}))

    def test_cancel_only_owns_its_own_suggestion_batch(self):
        url = pu(f"/api/suggest/{B.MAR}")

        def change(on, token=None):
            body = {"on": on}
            if token:
                body["draftId"] = token
            code, data, _ = call("POST", url, body)
            self.assertEqual(code, 200)
            return data["optedIn"]

        self.addCleanup(change, False)
        self.assertTrue(change(True, "first"))
        self.assertFalse(change(False, "first"))
        self.assertTrue(change(True, "older"))
        self.assertTrue(change(True))
        self.assertTrue(change(False, "older"), "A late cancellation turned off another tab's suggestions")
        self.assertTrue(change(True, "later"))
        self.assertTrue(change(False, "later"), "Draft did not start this batch")

    def test_13_the_real_folders_were_not_used(self):
        for d in (B.PROJ.edits_dir, B.PROJ.renders_dir, C.CACHE_DIR, C.LIBRARY_DIR):
            self.assertTrue(str(d.resolve()).startswith(os.path.realpath(B.WORK)), d)
        self.assertEqual((C.DATA / "server.log").read_text().count("Traceback"), 0, "no request may have raised")

    def test_rejected_files_route(self):
        for body in ({}, {"action": "ignore", "paths": []}, {"action": "ignore", "paths": [1]}, {"action": "delete", "paths": ["/x"]},
                     {"action": "reveal", "paths": ["/etc/hosts"]}, {"action": "reveal", "paths": [str(B.SOURCE / "v_a.mov")]}):
            with self.subTest(body):
                self.assertEqual(call("POST", "/api/rejected", body)[0], 400)
        self.assertEqual(call("POST", "/api/rejected", {"action": "ignore", "paths": ["/not/listed.mp4"]})[1]["unreadable"], [])


class MonthRevisions(B.Case):
    def setUp(self):
        import shutil
        proj = P.create("revision", "Revision", f"{B.JAN}-01", f"{B.JAN}-31")
        self.addCleanup(shutil.rmtree, proj.dir)
        self.path = E.edits_path(proj, B.JAN)
        self.url = f"/api/p/{proj.id}/edits/{B.JAN}"
        self.month = f"/api/p/{proj.id}/month/{B.JAN}"

    def test_stale_save_and_lost_reply(self):
        opened = call("GET", self.month)[1]
        first = call("GET", self.url)[1]
        self.assertEqual(first, {**opened["edits"], "revision": opened["revision"]})
        self.assertFalse(self.path.exists())
        # A crop that needs rounding and a set-aside pick must both survive acknowledgement.
        body = {**first, "picks": [B.pick("v_a.mov", 0, x=0.123456), B.pick("missing.mov", 10)]}
        code, saved, _ = call("PUT", self.url, body)
        self.assertEqual(code, 200)
        self.assertNotEqual(saved["revision"], first["revision"])
        before = self.path.read_bytes(), self.path.stat().st_ino
        self.assertNotIn("revision", json.loads(before[0]))
        view = call("GET", self.month)[1]
        self.assertIn("missing.mov", view["setAside"])
        self.assertEqual(view["revision"], saved["revision"])
        self.assertEqual(call("POST", self.url + "/check", body)[:2], (200, {"matched": True, "revision": saved["revision"]}))
        for stale in (first, body, {**first, "revision": None}):
            self.assertEqual(call("PUT", self.url, stale)[0], 409)
        self.assertEqual((self.path.read_bytes(), self.path.stat().st_ino), before)
        code, changed, _ = call("PUT", self.url, {**saved, "hidden": ["h_b.mov"]})
        self.assertEqual(code, 200)
        self.assertNotEqual(changed["revision"], saved["revision"])
        self.assertEqual(call("POST", self.url + "/check", body)[:2], (200, {"matched": False, "revision": changed["revision"]}))
        self.assertEqual(call("GET", self.url)[1]["hidden"], ["h_b.mov"])

    def test_legacy_save_invalidates_only_its_project(self):
        other = pu(f"/api/edits/{B.JAN}")
        original = call("GET", other)[1]
        old = call("GET", self.url)[1]
        self.assertEqual(call("PUT", self.url, {"picks": [B.pick("v_a.mov", 0)]})[0], 200)
        self.assertEqual(call("PUT", self.url, old)[0], 409)
        self.assertEqual(call("GET", other)[1], original)

    def test_concurrent_month_writers(self):
        from concurrent.futures import ThreadPoolExecutor
        from threading import Barrier

        first = call("GET", self.url)[1]
        start = Barrier(8, timeout=10)

        def put(frame):
            body = {**first, "picks": [B.pick("v_a.mov", frame)]}
            start.wait()
            return call("PUT", self.url, body)[:2]

        with ThreadPoolExecutor(max_workers=start.parties) as pool:
            results = list(pool.map(put, range(start.parties)))
        codes = [code for code, _ in results]
        self.assertCountEqual(codes, [200] + [409] * (start.parties - 1))
        winner = codes.index(200)
        self.assertEqual(json.loads(self.path.read_text())["picks"][0]["inFrame"], winner)
        self.assertEqual(call("GET", self.url)[1]["revision"], results[winner][1]["revision"])


class EditorRevisions(B.Case):
    def setUp(self):
        import shutil
        proj = P.create("two-tabs", "Two tabs", f"{B.JAN}-01", f"{B.JAN}-31")
        self.addCleanup(shutil.rmtree, proj.dir)
        self.docs = {
            "longclips": (proj.long_clips_file, {"clips": [
                {"id": "lc_a", "source": "v_a.mov", "frames": 6, "crop": {"x": .123456}},
                {"id": "lc_b", "source": "missing.mov", "frames": 9}]}),
            "year": (proj.year_file, {"skip": [B.JAN], "musicGain": -99, "music": [
                {"id": "m_track", "file": "missing.wav", "in": 1.23456, "out": 4.0}]}),
        }
        self.prefix = f"/api/p/{proj.id}/"


    def test_split_checks_both_revisions_before_either_write(self):
        url = self.prefix + "year"
        year = call("GET", url)[1]
        lc = call("GET", self.prefix + "longclips")[1]
        pair = {"revision": year["revision"], "longClips": [{"id": "a", "after": "end"}],
                "pairedLong": {"revision": lc["revision"], "clips": [{"source": "v_a.mov", "id": "a"}]}}
        for stale in ({**pair, "revision": "stale"}, {**pair, "pairedLong": {**pair["pairedLong"], "revision": "stale"}}):
            self.assertEqual(call("PUT", url, stale)[0], 409)
            self.assertFalse(any(path.exists() for path, _ in self.docs.values()))
        code, result, _ = call("POST", url, pair)
        self.assertEqual(code, 200)
        self.assertEqual(result["pairedLong"]["clips"][0]["id"], "a")
        self.assertTrue(call("POST", url + "/check", pair)[1]["matched"])
        call("PUT", self.prefix + "longclips", {"clips": []})
        self.assertFalse(call("POST", url + "/check", pair)[1]["matched"])


    def test_invalid_saves_cannot_blank_a_document(self):
        for endpoint, (path, doc) in self.docs.items():
            url = self.prefix + endpoint
            self.assertEqual(call("PUT", url, doc)[0], 200)
            before = path.read_bytes()
            for raw in (b'[]', b'{"invalid":42}', b'{"clips":"", "music":false}', b'{', b'{"gain":NaN}', b'{"name":"\\ud800"}'):
                with self.subTest(endpoint=endpoint, raw=raw):
                    self.assertEqual(call("PUT", url, raw=raw)[0], 400)
                    self.assertEqual(path.read_bytes(), before)
        url = self.prefix + "edits/" + B.JAN
        saved = call("PUT", url, {"picks": [B.pick("v_a.mov", 3)]})[1]
        self.assertEqual(call("PUT", url, {"pick": []})[0], 400)
        for picks in ("", [None], [{"source": "../bad"}]):
            self.assertEqual(call("PUT", url, {"picks": picks})[0], 400)
            self.assertEqual(call("GET", url)[1]["revision"], saved["revision"])

    def test_nonfinite_strings_cannot_break_full(self):
        url = self.prefix + "year"
        result = call("PUT", url, {"music": [{"file": "absent.wav", "out": "Infinity"}]})
        self.assertIn(result[0], (200, 400))
        self.assertEqual(call("GET", url)[0], 200)

    def test_malformed_forget_never_means_everything(self):
        for raw in (b'{"folder":', b'[]', b'{"folder":""}', b'{"outside":false}', b'{"folde":"x"}'):
            self.assertEqual(call("POST", "/api/catalog/forget-missing", raw=raw)[0], 400, raw)

    def test_bound_json_and_reject_invalid_unicode_before_creation(self):
        self.assertEqual(call("POST", "/api/projects", raw=b' ' * (8 * 1024**2) + b'{}')[0], 413)
        bad = {"name": chr(0xd800), "id": "bad-text", "start": "2031-01-01", "end": "2031-01-31"}
        self.assertEqual(call("POST", "/api/projects", bad)[0], 400)
        self.assertFalse((C.PROJECTS_DIR / "bad-text").exists())
        self.assertEqual(call("GET", "/api/projects")[0], 200)

    def test_read_guards(self):
        for path in (self.prefix + "year", self.prefix + "longclips", "/api/settings"):
            self.assertEqual(call("GET", path, headers={"Sec-Fetch-Site": "cross-site"})[0], 403)
        self.assertEqual(call("GET", "/")[2].get("x-frame-options"), "DENY")
        outside = C.DATA.parent / "outside"
        outside.write_bytes(b"private")
        (C.PROJECTS_DIR / "two-tabs" / "renders" / (B.JAN + ".mp4")).symlink_to(outside)
        self.assertEqual(call("GET", f"/p/two-tabs/renders/{B.JAN}.mp4")[0], 404)

    def test_editor_revisions_and_lost_replies(self):
        # A change in the long clips shown in Full must not stale the timeline.
        opened = {name: call("GET", self.prefix + name)[1] for name in self.docs}
        for name, (path, doc) in self.docs.items():
            with self.subTest(editor=name):
                url = self.prefix + name
                self.assertFalse(path.exists())
                body = {**doc, "revision": opened[name]["revision"]}
                code, saved, _ = call("PUT", url, body)
                self.assertEqual(code, 200)
                self.assertNotEqual(saved["revision"], body["revision"])
                self.assertEqual(call("GET", url)[1]["revision"], saved["revision"])
                before = path.read_bytes(), path.stat().st_ino
                self.assertNotIn("revision", json.loads(before[0]))
                checked = call("POST", url + "/check", body)[1]
                self.assertEqual((checked["matched"], checked["revision"]), (True, saved["revision"]))
                field = "clips" if name == "longclips" else "doc"
                self.assertEqual(checked[field], call("GET", url)[1][field])
                for method in ("PUT", "POST"):
                    for stale in (body, {"revision": body["revision"]}, {"revision": None}):
                        self.assertEqual(call(method, url, stale)[0], 409)
                self.assertEqual((path.read_bytes(), path.stat().st_ino), before)
                self.assertFalse(list((path.parent / ".history").glob(path.stem + ".*")))
                code, changed, _ = call("POST", url, {"revision": saved["revision"]})
                self.assertEqual(code, 200)
                self.assertEqual(call("POST", url + "/check", body)[:2], (200, {"matched": False, "revision": changed["revision"]}))
                # A legacy request still writes, but invalidates a revision-aware client.
                self.assertEqual(call("PUT", url, doc)[0], 200)
                self.assertEqual(call("POST", url, {"revision": changed["revision"]})[0], 409)

    def test_file_bytes_decide_each_revision(self):
        for name, (path, doc) in self.docs.items():
            with self.subTest(editor=name):
                url = self.prefix + name
                saved = call("PUT", url, doc)[1]
                data = path.read_bytes()
                path.touch()
                self.assertEqual(call("GET", url)[1]["revision"], saved["revision"])
                path.write_bytes(data + b"\n")
                self.assertEqual(call("PUT", url, {"revision": saved["revision"]})[0], 409)
                self.assertEqual(path.read_bytes(), data + b"\n")
                self.assertNotEqual(call("GET", url)[1]["revision"], saved["revision"])

    def test_concurrent_editor_writers(self):
        from concurrent.futures import ThreadPoolExecutor
        from threading import Barrier

        def race(name, path):
            url = self.prefix + name
            revision = call("GET", url)[1]["revision"]
            start = Barrier(8, timeout=10)

            def put(i):
                change = ({"clips": [{"id": "lc_a", "source": "v_a.mov", "inFrame": i}]}
                          if name == "longclips" else {"musicStart": i})
                start.wait()
                return call("PUT" if i % 2 else "POST", url, {**change, "revision": revision})[:2]

            with ThreadPoolExecutor(max_workers=start.parties) as pool:
                results = list(pool.map(put, range(start.parties)))
            codes = [code for code, _ in results]
            self.assertCountEqual(codes, [200] + [409] * (start.parties - 1))
            winner = codes.index(200)
            disk = json.loads(path.read_text())
            self.assertEqual(disk["clips"][0]["inFrame"] if name == "longclips" else disk["musicStart"], winner)
            self.assertEqual(call("GET", url)[1]["revision"], results[winner][1]["revision"])

        for name, (path, _) in self.docs.items():
            with self.subTest(editor=name):
                race(name, path)


class Try(B.Case):
    def test_try_uses_test_clips_and_cleans_up(self):
        with socket.socket() as s:
            s.bind(("127.0.0.1", 0))
            port = s.getsockname()[1]
        env = {**os.environ, "OSAD_PORT": str(port), "OSAD_PYTHON": sys.executable}
        proc = subprocess.Popen([C.APP_DIR / "try"], env=env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
        self.addCleanup(proc.stdout.close)
        self.addCleanup(lambda: proc.poll() is None and proc.terminate())
        for line in proc.stdout:
            if found := re.match(r"Saved picks: +(/.+/osad-try-[^/]+)/data/", line):
                break
        work = Path(found[1])
        self.assertTrue((work / "data").is_dir())
        for _ in range(100):
            try:
                with urllib.request.urlopen(f"http://127.0.0.1:{port}/api/settings", timeout=5) as r:
                    folders = json.load(r)["folders"]
                break
            except OSError:
                time.sleep(0.1)
        self.assertEqual(folders, [str(work / "clips")], "only the throwaway clips")
        proc.send_signal(signal.SIGTERM)
        self.assertEqual(proc.wait(15), 0)
        self.assertFalse(work.exists())
        refused = subprocess.run([C.APP_DIR / "try"], env={**env, "OSAD_PORT": "4410"}, capture_output=True, text=True)
        self.assertEqual(refused.returncode, 2, refused.stderr)


class Foreign(B.Case):
    """Only this machine's own pages are answered (server.LocalOnly): a request addressed to another name, or one that
    changes something and comes from another site, is 403. Runs after Api (the class names sort that way)."""

    def state(self):
        return ([p["id"] for p in call("GET", "/api/projects")[1]["projects"]], call("GET", "/api/settings")[1],
                call("GET", pu("/api/year"))[1]["doc"], call("GET", pu("/api/longclips"))[1]["clips"])

    def test_host(self):
        port = S.base.rsplit(":", 1)[1]
        for host, want in ((f"127.0.0.1:{port}", 200), (f"localhost:{port}", 200), (f"[::1]:{port}", 200), (f"LocalHost:{port}", 200),
                           ("evil.example", 403), (f"evil.example:{port}", 403), (f"127.0.0.1.evil.example:{port}", 403),
                           ("127.0.0.1", 403), ("localhost", 403), (f"127.0.0.1:{int(port) + 1}", 403), ("", 403)):
            for path in ("/api/projects", "/", "/static/app.js", pu("/api/months")):
                code, body, _ = call("GET", path, headers={"Host": host})
                self.assertEqual(code, want, (host, path))
                if want == 403:
                    self.assertIn("only answers as", body["error"])
        self.assertEqual(call("PUT", "/api/settings", {"homeTimezone": "Europe/Paris"}, headers={"Host": "evil.example"})[0], 403)
        self.assertEqual(call("GET", "/api/settings")[1]["homeTimezone"], B.TZ)

    def test_origin(self):
        own = [S.base, S.base.replace("127.0.0.1", "localhost"), S.base.replace("127.0.0.1", "[::1]")]
        before = self.state()
        new = {"name": "Stranger", "id": "stranger", "start": f"{B.Y}-01-01", "end": f"{B.Y}-01-31"}
        foreign = ({"Origin": "http://evil.example"}, {"Origin": "null"}, {"Origin": own[0].replace("http:", "https:")},
                   {"Origin": own[0] + "1"}, {"Origin": f"http://evil.example:{S.base.rsplit(':', 1)[1]}"},
                   {"Sec-Fetch-Site": "cross-site"}, {"Sec-Fetch-Site": "same-site"},       # another port of localhost is "same-site"
                   {"Origin": "http://evil.example", "Sec-Fetch-Site": "same-origin"})
        for h in foreign:
            for method, path, body in (("POST", "/api/projects", new), ("PUT", "/api/settings", {"homeTimezone": "Europe/Paris"}),
                                       ("POST", pu("/api/year"), {"musicGain": -20}), ("POST", pu("/api/longclips"), {"clips": []}),
                                       ("PUT", pu(f"/api/edits/{B.JAN}"), {"picks": []}), ("POST", "/api/scan", None),
                                       ("DELETE", "/api/projects", None), ("OPTIONS", "/api/projects", None)):
                code, got, _ = call(method, path, body, headers=h)
                self.assertEqual((code, got), (403, {"error": "requests from other sites are refused"}), (h, method, path))
            self.assertEqual(call("GET", "/api/projects", headers=h)[0], 200, "a GET changes nothing, and is answered")
        self.assertEqual(self.state(), before, "nothing changed")
        self.assertFalse((C.PROJECTS_DIR / "stranger").exists())
        # the app's own page (on any of the server's three names), and no page at all (curl, this harness)
        try:
            for n, h in enumerate(({}, *({"Origin": o} for o in own), {"Origin": own[0], "Sec-Fetch-Site": "same-origin"},
                                   {"Sec-Fetch-Site": "same-origin"}, {"Sec-Fetch-Site": "none"})):
                self.assertEqual(call("POST", pu("/api/open"), headers=h)[0], 200, h)
                # what the page sends as it closes (navigator.sendBeacon: a POST with its Origin): answered and saved
                gain = -30.0 - n
                self.assertEqual(call("POST", pu("/api/year"), {**before[2], "musicGain": gain}, headers=h)[0], 200, h)
                self.assertEqual(call("GET", pu("/api/year"))[1]["doc"]["musicGain"], gain, h)
                self.assertEqual(call("POST", pu("/api/longclips"), {"clips": before[3]}, headers=h)[0], 200, h)
        finally:
            call("PUT", pu("/api/year"), before[2])
        self.assertEqual(self.state(), before)


class FirstRun(B.Case):
    """No data folder yet: the page's first-run screen makes one (POST /api/data) and the same server goes straight
    on working in it. Each test starts its own server, with OSAD_DATA unset or pointing at a folder that is not a
    data folder, and the pointer file in the work folder (OSAD_POINTER; tests/base.py refuses anything else)."""
    HERE = os.path.join(os.path.realpath(B.WORK), "server", "firstrun")
    n = 0

    def server(self, **env):
        FirstRun.n += 1
        os.makedirs(self.HERE, exist_ok=True)
        log = os.path.join(self.HERE, f"server{FirstRun.n}.log")
        proc, base, f = start_server(log, env)
        self.addCleanup(lambda: self.assertEqual(open(log).read().count("Traceback"), 0, "no request may have raised"))
        self.addCleanup(stop_server, proc, f)

        def api(method, path, body=None, **kw):
            return call(method, path, body, base=base, **kw)[:2]
        api.stop = lambda: stop_server(proc, f)
        return api


    def test_folders_that_are_refused(self):
        root = Path(self.HERE) / "refused"
        env = dict(OSAD_DATA=str(root), OSAD_POINTER=str(root.parent / "refused-pointer"))
        api = self.server(**env)
        self.assertEqual(api("POST", "/api/data", {"path": str(root)})[0], 200)
        projects = root / "projects"
        projects.chmod(0o555)
        self.addCleanup(projects.chmod, 0o755)
        code, body = api("POST", "/api/projects", {"name": "Trip", "start": "2031-01-01", "end": "2031-01-31"})
        self.assertEqual(code, 500)
        self.assertIn("Files and Folders", body["error"])
        projects.chmod(0o755)
        api.stop()
        root.chmod(0)
        self.addCleanup(root.chmod, 0o755)
        again = self.server(**env)
        body = again("GET", "/api/projects")[1]   # not the first-run screen, which would offer to make another
        self.assertIn("is there but could not be opened", body["startError"])

    def test_second_server_cannot_overwrite_first(self):
        root = Path(self.HERE) / "writer"
        env = dict(OSAD_DATA=str(root), OSAD_POINTER=str(root.parent / "writer-pointer"))
        first = self.server(**env)
        self.assertEqual(first("POST", "/api/data", {"path": str(root)})[0], 200)
        other = self.server(**env)
        self.assertEqual(other("PUT", "/api/settings", {"homeTimezone": "Europe/Paris"})[0], 409)
        first.stop()
        restart = self.server(**env)
        self.assertEqual(restart("PUT", "/api/settings", {"homeTimezone": "UTC"})[0], 200)

    def test_revisions_survive_rescan_and_selective_forget(self):
        from pathlib import Path
        import shutil

        root = Path(self.HERE) / "rescan"
        pointer = root / "pointer"
        pointer.mkdir(parents=True)  # Writing a file here must fail, even as an administrator.
        api = self.server(OSAD_DATA=None, OSAD_POINTER=str(pointer))
        code, response = api("POST", "/api/data", {"path": str(root / "data")})
        self.assertEqual(code, 200)
        self.assertIn(f'run.sh --data "{root / "data"}"', response["warning"])
        folders = [root / name for name in ("a", "b", "c")]
        files = []
        for folder, source in zip(folders, ("v_a.mov", "h_b.mov", "rot270_c.mov")):
            folder.mkdir()
            files.append(shutil.copy2(B.SOURCE / source, folder / source))

        def scan(dirs):
            self.assertEqual(api("PUT", "/api/settings", {"folders": list(map(str, dirs))})[0], 200)
            api("POST", "/api/scan")
            wait_for(lambda: api("GET", "/api/scan")[1]["state"] == "done", "catalog refresh")

        scan(folders)
        project = {"id": "cut", "name": "Cut", "start": B.JAN + "-01", "end": B.JAN + "-31"}
        self.assertEqual(api("POST", "/api/projects", project)[0], 201)
        url = "/api/p/cut/"
        patch = {"name": "One day", "end": B.JAN + "-30", "video": {"renderQuality": 75, "smoothLive": True}}
        self.assertEqual(api("PUT", url + "project", patch)[0], 200)
        p = api("GET", url + "project")[1]
        self.assertEqual((p["name"], p["end"], p["video"]["renderQuality"], p["video"]["smoothLive"]),
                         ("One day", patch["end"], 75, True))
        bodies = {"longclips": {"clips": [{"id": "lc_one", "source": "v_a.mov", "frames": 9}]},
                  "year": {"longClips": [{"id": "lc_one", "after": "end"}]}}
        for name, body in bodies.items():
            code, saved = api("POST", url + name, body)  # Legacy clients omit revision.
            self.assertEqual(code, 200)
            body["revision"] = saved["revision"]
        self.assertEqual(api("POST", url + "overrides", {"ids": ["v_a.mov"], "shift": -900})[0], 200)
        self.assertEqual(api("PUT", url + "edits/" + B.JAN, {"picks": [B.pick("v_a.mov", 1)]})[0], 200)
        for path in files[:2]:
            path.unlink()
        scan(folders[:2])
        for name, body in bodies.items():
            self.assertEqual(api("GET", url + name)[1]["revision"], body["revision"])
            self.assertEqual(api("PUT", url + name, body)[0], 200)
        for which, n in [({"folder": str(folders[0])}, 1), ({"outside": True}, 1), ({}, 1), ({}, 0)]:
            self.assertEqual(api("POST", "/api/catalog/forget-missing", which), (200, {"forgotten": n}))

    def test_first_run(self):
        ptr = os.path.join(self.HERE, "ptr", "location.json")
        data = os.path.join(self.HERE, "new", "My data")          # neither it nor its parent exists
        api = self.server(OSAD_DATA=None, OSAD_POINTER=ptr)
        empty = {"app": C.APP_NAME, "dataFolder": None, "looked": None, "suggested": C.short(C.DEFAULT_DATA), "projects": [], "broken": [], "lastProject": None}
        self.assertEqual(api("GET", "/api/projects"), (200, empty))
        # nothing else answers, so nothing has been read from anywhere: settings, the catalog and the clip list are
        # still unloaded when the data folder arrives (the route refuses to go on otherwise)
        for method, path in (("GET", "/api/settings"), ("PUT", "/api/settings"), ("GET", "/api/scan"), ("POST", "/api/scan"),
                             ("GET", "/api/catalog"), ("POST", "/api/projects"), ("GET", pu("/api/months")), ("GET", "/api/data"),
                             ("PUT", "/api/data"), ("GET", "/api/choose-folder")):
            self.assertEqual(api(method, path, {} if method != "GET" else None), (409, {"error": "no data folder"}), (method, path))
        self.assertEqual(api("GET", "/")[0], 200)
        self.assertEqual(api("GET", "/static/app.js")[0], 200)

        # what is refused, with a sentence for the page; nothing is made
        full = os.path.join(self.HERE, "full")
        os.makedirs(full)
        open(os.path.join(full, "holiday.txt"), "w").close()
        afile = os.path.join(full, "holiday.txt")
        code_root = C.APP_DIR.parent
        for path, why in ((None, "full path"), ("", "full path"), (7, "full path"), ("relative/folder", "starting with /"),
                          (full, "is not empty"), (afile, "is a file"), (os.path.join(afile, "under"), "Could not make"),
                          (str(code_root), "apart from the app"), (str(C.APP_DIR / "data-here"), "apart from the app"),
                          (str(code_root / "data-here"), "apart from the app"), (str(code_root.parent), "apart from the app"), ("/", "apart from the app")):
            code, got = api("POST", "/api/data", {"path": path})
            self.assertEqual(code, 400, (path, got))
            self.assertIn(why, got["error"], path)
        self.assertEqual(api("POST", "/api/data", raw=b"not json")[0], 400)
        self.assertEqual(api("POST", "/api/data", ["a list"])[0], 400)
        self.assertEqual(api("POST", "/api/data", {"path": data}, headers={"Origin": "http://evil.example"})[0], 403)
        self.assertEqual((os.path.exists(data), os.path.exists(ptr), os.listdir(full), (C.APP_DIR / "data-here").exists(), (code_root / "data-here").exists()),
                         (False, False, ["holiday.txt"], False, False))
        self.assertEqual(api("GET", "/api/projects"), (200, empty))

        # made: the folder, its marker, the pointer file; the answer is the project list
        code, got = api("POST", "/api/data", {"path": data})
        self.assertEqual((code, got), (200, {"app": C.APP_NAME, "dataFolder": C.short(data), "projects": [], "broken": [], "lastProject": None}))
        self.assertEqual(json.load(open(os.path.join(data, C.DATA_MARK))), {"format": C.DATA_FORMAT, "lastProject": None})
        self.assertEqual(json.load(open(ptr)), {"data": data})
        self.assertEqual(sorted(os.listdir(data)), ["cache", "library", C.DATA_MARK, "projects"])
        self.assertEqual(api("GET", "/api/projects"), (200, got))
        # only once
        for again in (data, os.path.join(self.HERE, "another")):
            code, err = api("POST", "/api/data", {"path": again})
            self.assertEqual((code, err["error"]), (409, f"there is already a data folder: {C.short(data)}"))
        self.assertFalse(os.path.exists(os.path.join(self.HERE, "another")))

        # and the same server works in it at once: settings (a new library's, written there), a project, a scan, a month
        code, st = api("GET", "/api/settings")
        self.assertEqual((code, st["folders"], st["people"]), (200, [], []))
        self.assertTrue(os.path.isfile(os.path.join(data, "library", "settings.json")))
        wait_for(lambda: api("GET", "/api/scan")[1]["state"] != "scanning", "the scan of no folders")
        code, proj = api("POST", "/api/projects", {"name": "Trip", "start": f"{B.Y}-01-01", "end": f"{B.Y}-03-31"})
        self.assertEqual((code, proj["id"]), (201, "trip"))
        self.assertTrue(os.path.isfile(os.path.join(data, "projects", "trip", "project.json")))
        self.assertEqual(api("PUT", "/api/p/trip/project", {"video": {"show": "all"}})[0], 200)
        self.assertEqual(api("PUT", "/api/settings", {"folders": [str(B.SOURCE)]})[0], 200)
        self.assertEqual(api("POST", "/api/scan")[0], 200)
        sc = wait_for(lambda: (lambda s: s if s["state"] in ("done", "error") else None)(api("GET", "/api/scan")[1]), "the scan")
        self.assertEqual((sc["state"], sc["total"], sc["errors"]), ("done", 14, []))
        self.assertTrue(os.path.isfile(os.path.join(data, "library", "catalog.json")))
        months = api("GET", "/api/p/trip/months")[1]["months"]
        self.assertGreater(sum(m["files"] for m in months), 0)
        first = next(m["month"] for m in months if m["files"])
        code, month = api("GET", f"/api/p/trip/month/{first}")
        self.assertEqual(code, 200)
        self.assertTrue(any(d["clips"] for d in month["days"]))

        # the next start finds it through the pointer file, with nothing in the environment
        api2 = self.server(OSAD_DATA=None, OSAD_POINTER=ptr)
        code, got = api2("GET", "/api/projects")
        self.assertEqual((code, got["dataFolder"], [p["id"] for p in got["projects"]]), (200, C.short(data), ["trip"]))
        self.assertEqual(api2("POST", "/api/data", {"path": os.path.join(self.HERE, "another")})[0], 409)

    def test_adopt_and_osad_data(self):
        """A folder that already is a data folder is taken as it is. And with OSAD_DATA set (run.sh --data FOLDER,
        where FOLDER is not a data folder yet) the pointer file is not written: the environment chose for this run."""
        ptr = os.path.join(self.HERE, "ptr2", "location.json")
        named = os.path.join(self.HERE, "named")                   # what --data named: an empty folder with a Finder file
        os.makedirs(named)
        open(os.path.join(named, ".DS_Store"), "w").close()
        api = self.server(OSAD_DATA=named, OSAD_POINTER=ptr)
        code, got = api("GET", "/api/projects")
        self.assertEqual((code, got["dataFolder"], got["looked"]), (200, None, C.short(named)))
        self.assertEqual(api("GET", "/api/settings"), (409, {"error": "no data folder"}))
        # a data folder with a project and a setting in it, made by another server that has stopped
        old = os.path.join(self.HERE, "old")
        maker = self.server(OSAD_DATA=None, OSAD_POINTER=os.path.join(self.HERE, "ptr2-maker", "location.json"))
        self.assertEqual(maker("POST", "/api/data", {"path": old})[0], 200)
        self.assertEqual(maker("POST", "/api/projects", {"name": "Kept", "start": f"{B.Y}-01-01", "end": f"{B.Y}-01-31"})[0], 201)
        self.assertEqual(maker("POST", "/api/p/kept/open")[0], 200)
        self.assertEqual(maker("PUT", "/api/settings", {"homeTimezone": "Asia/Tokyo"})[0], 200)
        wait_for(lambda: maker("GET", "/api/scan")[1]["state"] != "scanning", "the scan of no folders")
        maker.stop()

        def tree():
            return sorted((os.path.relpath(os.path.join(d, f), old), open(os.path.join(d, f), "rb").read()) for d, _, fs in os.walk(old) for f in fs)
        before = tree()
        self.assertIn(C.DATA_MARK, [f for f, _ in before])
        code, got = api("POST", "/api/data", {"path": old + "/"})
        self.assertEqual((code, got["dataFolder"], [p["id"] for p in got["projects"]], got["lastProject"]), (200, C.short(old), ["kept"], "kept"))
        self.assertNotIn("warning", got)
        self.assertEqual(api("GET", "/api/settings")[1]["homeTimezone"], "Asia/Tokyo")
        wait_for(lambda: api("GET", "/api/scan")[1]["state"] != "scanning", "the scan of no folders")
        self.assertEqual(tree(), before, "adopting changes nothing in the folder")
        self.assertFalse(os.path.exists(ptr))
        self.assertEqual(os.listdir(named), [".DS_Store"])

    def test_pointer_to_a_folder_that_is_gone(self):
        """The pointer file names a folder that is not there any more: the page offers it again, and making it works."""
        ptr = os.path.join(self.HERE, "ptr3", "location.json")
        gone = os.path.join(self.HERE, "gone")
        os.makedirs(os.path.dirname(ptr))
        with open(ptr, "w") as f:
            json.dump({"data": gone}, f)
        api = self.server(OSAD_DATA=None, OSAD_POINTER=ptr)
        self.assertEqual(api("GET", "/api/projects")[1]["looked"], C.short(gone))
        self.assertEqual(api("POST", "/api/data", {"path": gone})[0], 200)
        self.assertTrue(os.path.isfile(os.path.join(gone, C.DATA_MARK)))
        self.assertEqual(json.load(open(ptr)), {"data": gone})

    def test_a_failed_attempt_can_be_tried_again(self):
        """Making the folder fails half way (a full disk, say): what the attempt made is taken away again, so the same
        path works the next time, and while the attempt runs the folder is not yet anybody's to read. In a process
        of its own with no data folder, with the failure put in by hand."""
        new, kept = os.path.join(self.HERE, "retry", "new"), os.path.join(self.HERE, "retry-kept")
        os.makedirs(kept)
        code = """
import os, sys
from osad import config as C, project as P, server as SV
new, kept = sys.argv[1], sys.argv[2]
assert not C.ready() and not SV._ready()
real, seen = P.init_data, []
def fail(folder):
    C.make_dirs()
    seen.append((C.ready(), SV._ready(), SV._projects_payload()["dataFolder"]))
    raise OSError(28, "No space left on device")
P.init_data = fail
for path, left in ((new, False), (kept, True)):     # one that was not there, one that was there and empty
    try:
        SV.set_up_data(path)
        raise SystemExit("did not fail")
    except ValueError as e:
        assert "Could not make" in str(e) and "No space left" in str(e), e
    assert os.path.isdir(path) == left and (not left or os.listdir(path) == []), (path, os.path.exists(path))
    assert C.DATA is None and not C.ready(), C.DATA
P.init_data = real
out = SV.set_up_data(new)
assert out["dataFolder"] == C.short(new) and C.ready() and SV._ready(), out
assert seen == [(False, False, None)] * 2, seen
print("OK")
"""
        env = {k: v for k, v in os.environ.items() if k != "OSAD_DATA"} | {"OSAD_POINTER": os.path.join(self.HERE, "ptr4", "location.json")}
        r = subprocess.run([sys.executable, "-c", code, new, kept], cwd=C.APP_DIR, env=env, capture_output=True, text=True, timeout=60)
        self.assertEqual((r.returncode, r.stdout.strip()), (0, "OK"), r.stderr)
        self.assertEqual(json.load(open(os.path.join(self.HERE, "ptr4", "location.json"))), {"data": new})

    def test_an_adopted_folder_is_not_read_while_it_is_being_taken(self):
        """An existing data folder is "ready" the moment the paths point at it. Until the set-up has finished (and can
        no longer fail and be undone) no other request gets in, so nothing is loaded from a folder that is then let go."""
        old = os.path.join(self.HERE, "taken")
        maker = self.server(OSAD_DATA=None, OSAD_POINTER=os.path.join(self.HERE, "ptr5-maker", "location.json"))
        self.assertEqual(maker("POST", "/api/data", {"path": old})[0], 200)
        wait_for(lambda: maker("GET", "/api/scan")[1]["state"] != "scanning", "the scan of no folders")
        maker.stop()
        code = """
import sys
from osad import catalog as K, config as C, library as L, project as P, server as SV, settings as ST
old, seen = sys.argv[1], []
def fail(folder):
    seen.append((C.ready(), SV._ready(), SV._projects_payload()["dataFolder"]))
    raise OSError(5, "Input/output error")
real, P.init_data = P.init_data, fail
try:
    SV.set_up_data(old)
    raise SystemExit("did not fail")
except ValueError as e:
    assert "Input/output error" in str(e), e
assert seen == [(True, False, None)], seen
assert C.DATA is None and not SV._setting_up and (ST._cur, K._data, L._clip_gen) == (None, None, None)
P.init_data = real
assert SV.set_up_data(old)["dataFolder"] == C.short(old) and SV._ready()
print("OK")
"""
        env = {k: v for k, v in os.environ.items() if k != "OSAD_DATA"} | {"OSAD_POINTER": os.path.join(self.HERE, "ptr5", "location.json")}
        before = sorted(os.listdir(old))
        r = subprocess.run([sys.executable, "-c", code, old], cwd=C.APP_DIR, env=env, capture_output=True, text=True, timeout=60)
        self.assertEqual((r.returncode, r.stdout.strip()), (0, "OK"), r.stderr)
        self.assertEqual(sorted(os.listdir(old)), before)


class RenderPolling(B.Case):
    def test_finish_during_file_check(self):
        """A poll that still sees the old file must not tell the browser to stop polling."""
        import asyncio
        from types import SimpleNamespace
        from unittest.mock import patch
        from osad import server

        request = SimpleNamespace(path_params={"pid": B.PID, "month": B.JAN, "id": "lc_poll"})
        for key, jobs, module, lookup, endpoint in (
            (B.JAN, server.render_jobs, server.R, "month_render_state", server.render_status),
            ("lc_poll", server.long_jobs, server.LC, "render_state", server.long_render_status),
        ):
            with self.subTest(render=key):
                job = SimpleNamespace(state="rendering")
                job.status = lambda job=job: {"state": job.state}

                def check_file(proj, item, job=job):
                    # The worker publishes the file just after the poll checked it.
                    current = job.state == "done"
                    job.state = "done"
                    return {"exists": current, "current": current}

                with patch.dict(jobs, {(B.PID, key): job}), patch.object(module, lookup, check_file), \
                        patch.object(server.LC, "find", return_value={"id": key}):
                    replies = [json.loads(asyncio.run(endpoint(request)).body) for _ in range(2)]
                for reply in replies:
                    self.assertEqual(reply["state"] == "done", reply.get("render", reply)["current"], reply)
                self.assertEqual(replies[-1]["state"], "done")

    def test_full_poll_finishing_during_file_check(self):
        """Full stops polling once the export and the individual month jobs all look finished."""
        from types import SimpleNamespace
        from unittest.mock import patch
        from osad import server, year

        for full in (True, False):
            with self.subTest(full=full):
                jobs = year.jobs if full else server.render_jobs
                key = B.PID if full else (B.PID, B.JAN)
                lookup = "export_state" if full else "month_info"
                read = getattr(year, lookup)
                job = SimpleNamespace(state="rendering")
                job.status = lambda job=job: {"state": job.state}

                def check(*args, read=read, full=full, job=job):
                    result = read(*args)
                    if (args[-1] == 720 if full else args[1] == B.JAN):
                        output = result if full else result["render"]
                        output["current"] = output["exists"] = job.state == "done"
                        job.state = "done"
                    return result

                with patch.dict(jobs, {key: job}), patch.object(year, lookup, check):
                    first, second = (server._year_payload(B.PROJ) for _ in range(2))
                for reply in (first, second):
                    if full:
                        current = next(e["current"] for e in reply["exports"] if e["resolution"] == 720)
                        busy = reply["job"]["state"] == "rendering"
                    else:
                        jan = next(m for m in reply["months"] if m["month"] == B.JAN)
                        current, busy = jan["render"]["current"], jan["job"] is not None
                    self.assertTrue(current or busy, "Full stopped polling with an outdated file status")
                self.assertTrue(current)
                self.assertFalse(busy)
