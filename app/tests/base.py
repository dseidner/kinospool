"""Shared by the test modules. Importing this refuses to go on unless the app is pointed at a temporary data folder
made by tests/run.py, so a test can never write into the real library, projects or caches.

config.py reads OSAD_DATA when it is imported, so every suite runs in its own process with its own data folder
(tests/run.py does that). This module makes it a data folder with one project (PROJ below): the whole of FX.YEAR, 9:16,
showing vertical clips, with the synthetic clips as the library's only source folder."""
from __future__ import annotations
import dataclasses, os, shutil, unittest
from pathlib import Path

from . import fixtures as FX

WORK = os.environ.get("OSAD_CHECK_WORK")
DATA = os.environ.get("OSAD_DATA")
if not WORK or not DATA or not os.path.realpath(DATA).startswith(os.path.join(os.path.realpath(WORK), "")):
    raise SystemExit("These tests only run through app/check (tests/run.py): it points the app at a temporary data folder. "
                     "Refusing to run against the real data.")

POINTER = os.environ.get("OSAD_POINTER")     # config.POINTER for this suite and every server or helper it starts
if not POINTER or not os.path.realpath(POINTER).startswith(os.path.join(os.path.realpath(WORK), "")):
    raise SystemExit("These tests only run through app/check (tests/run.py): it keeps the pointer file (OSAD_POINTER) in the "
                     "work folder. Refusing to run where the real one could be written.")

from osad import catalog as K, config as C, edits as E, project as P, settings as ST   # noqa: E402  (after the guard, on purpose)

assert C.DATA.resolve() == Path(DATA).resolve()
assert C.POINTER == Path(POINTER), C.POINTER
FXS = FX.Fixtures(os.environ.get("OSAD_CHECK_FIXTURES", "tiny"))
SOURCE = Path(os.environ["OSAD_CHECK_SOURCE"])
PID = str(FX.YEAR)
# The library the tests work in. A new library has nobody and the machine's time zone (settings.defaults()), so the
# tests choose both: two people, and a zone with a UTC offset and daylight saving, whatever machine they run on.
TZ = "America/New_York"
PEOPLE = [{"id": "ANA", "name": "Ana", "color": "#6aa8ff"}, {"id": "BEN", "name": "Ben", "color": "#ff7eb6"}]
if not C.ready():          # first import in this data folder (a server or helper started by a suite finds it made)
    P.init_data(C.DATA)
    P.create(PID, PID, f"{FX.YEAR}-01-01", f"{FX.YEAR}-12-31", show="vertical")
    P.set_last_project(PID)
    ST.update({"folders": [str(SOURCE)], "people": PEOPLE, "homeTimezone": TZ})
PROJ = P.load(PID)         # the project every test works in; a frozen snapshot, replaced by set_video()
PROJECTS = [PROJ]          # what a catalog change (scan, overrides, time zone) moves picks in
Q = PROJ.render_quality    # that project's render quality, for the functions that take it
for _d in (PROJ.edits_dir, PROJ.renders_dir, PROJ.music_dir, C.LIBRARY_DIR, C.CACHE_DIR):
    assert str(_d.resolve()).startswith(os.path.join(os.path.realpath(WORK), "")), _d
Y = FX.YEAR
JAN, FEB, MAR = f"{Y}-01", f"{Y}-02", f"{Y}-03"


def copy_fixtures() -> None:
    """For suites that move, change or delete source files: SOURCE is then a private copy (file times kept)."""
    assert str(SOURCE.resolve()).startswith(os.path.join(os.path.realpath(WORK), ""))
    if not SOURCE.exists():
        shutil.copytree(FXS.dir, SOURCE, copy_function=shutil.copy2)


def set_video(**video) -> None:
    """Change the project's own settings (show="all", renderQuality=75, label={"pattern": "{d}"}) as
    PUT /api/p/<id>/project does."""
    global PROJ, Q
    PROJ = P.update(PID, {"video": video})
    PROJECTS[:] = [PROJ]
    Q = PROJ.render_quality


def fmt(**change):
    """The project's Format (output size, render quality, label style) with something changed: fmt(quality=75)."""
    return dataclasses.replace(PROJ.fmt, **change)


def setup_library(orientation: str = "all", **more) -> dict:
    """Settings for the synthetic library and which clips the project shows, then a scan. Returns the scan's result."""
    ST.update({"folders": [str(SOURCE)], **more})
    set_video(show=orientation)
    return K.scan(PROJECTS)


def pick(source: str, in_frame: int, frames: int = 30, x: float = 0.5, y: float = 0.5, zoom: float = 1.0, gain: float = 0,
         pid: str | None = None, **more) -> dict:
    p = {"id": pid or f"p_{source.split('.')[0]}_{in_frame}", "source": source, "inFrame": in_frame, "frames": frames,
         "crop": {"x": x, "y": y, "zoom": zoom}, **more}
    if gain:
        p["gain"] = gain
    return p


def save_month(month: str, picks: list[dict], custom: bool = False, hidden=()) -> dict:
    for i, p in enumerate(picks):
        p.setdefault("order", i + 1)
    return E.save(PROJ, month, {"customOrder": custom, "picks": picks, "hidden": list(hidden)})


def render_month(month: str, **kw):
    """Render synchronously through RenderJob (what the Render button and app/render run)."""
    from osad.render import RenderJob
    job = RenderJob(PROJ, month, **kw)
    job.run()
    return job


class Case(unittest.TestCase):
    maxDiff = None

    def assertClose(self, got, want, tol, msg=""):
        self.assertTrue(abs(got - want) <= tol, f"{msg}: got {got}, want {want} +- {tol}")
