"""Where things are, and the fixed video numbers: the code's own folder, the tools, the data folder with its shared
library and caches.

The data folder holds everything the app writes: library/, projects/<id>/ and cache/.
It is found once, when this module is imported, and nothing is created then: make_dirs() does that, and whoever starts
real work calls it (the server on startup, the render command, the tests). No data folder at all is a
valid state (DATA is None): the server then answers only /api/projects and what the page needs to make one
(POST /api/data, server.py), which is the one time use_data() is called after start-up.

What belongs to one project (its range, its edits, renders and music folders, its video settings) is not here: see
project.py."""
from __future__ import annotations
import json, os
from pathlib import Path

from .tools import find_tool

HOME = Path.home()
# What the app is called wherever a person sees it: the page's title and heading (server.index, GET /api/projects),
# the data folder the first-run screen offers. The one place the name is written; tests/test_parity.py checks that.
# Not named after it (they are formats and settings, and stay as they are): "osad" in format strings, OSAD_*, osadav,
# the pointer file's folder, the browser's localStorage keys.
APP_NAME = "Kinospool"
APP_SHORT = APP_NAME   # what the top bar shows beside the logo (the full name is short enough); its tooltip and the page's title are APP_NAME
APP_DIR = Path(__file__).resolve().parent.parent   # the code's own folder: bin/osadav and web/ are found from here

DATA_MARK = "osad-data.json"      # the file that makes a folder a data folder: {"format": "osad-data/1", "lastProject": id}
DATA_FORMAT = "osad-data/1"
# {"data": "/abs/path"}: where the data folder is, written when the page makes one.
# OSAD_POINTER puts the file somewhere else; the tests set it, so that none of them can write the real one.
POINTER = Path(os.path.expanduser(os.environ.get("OSAD_POINTER") or "").strip()
               or HOME / "Library" / "Application Support" / "OneSecondADay" / "location.json")
DEFAULT_DATA = HOME / "Movies" / APP_NAME   # what the first-run screen suggests

OSADAV = APP_DIR / "bin" / "osadav"
FFMPEG = find_tool("ffmpeg", "OSAD_FFMPEG")      # $OSAD_FFMPEG, else on PATH, else Homebrew's folders (tools.py)
FFPROBE = find_tool("ffprobe", "OSAD_FFPROBE")

FPS = 30
PROXY_H = 1280            # proxies keep the full upright frame, 1280 px tall
STRIP_TILE_H = 256        # filmstrip tile height in px (shown at ~128 css px)
DENSE_TILE_H = 320        # zoomed contact-sheet tiles
DENSE_MAX_TILES = 120
FRAME_H = 640             # culling-grid stills
LOOP_H = 480              # the culling grid's loops (a card is under 200 css px tall); 960 when the crop zooms in
LOOP_SECONDS = 5          # a loop file holds its pick this many seconds over (media.ensure_loop)
DEFAULT_FRAMES = 30
SAMPLES_PER_FRAME = 48000 // FPS   # 1600 audio samples per video frame, exact
MONTHS = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"]

# Set by use_data(). All None while there is no data folder.
DATA: Path | None = None
LIBRARY_DIR = PROJECTS_DIR = CACHE_DIR = None   # settings.json + catalog.json; one folder per project; everything below
INDEX_DIR = STRIP_DIR = FRAME_DIR = PROXY_DIR = LOOP_DIR = None      # per clip, the same for every project
CONVERTED_DIR = None                                      # readable copies of videos macOS cannot open (convert.py)
SEGMENT_DIR = LABEL_DIR = TITLE_DIR = None                # named by a hash of what they show, so safe to share
PEAK_DIR = SUGGEST_DIR = TMP_DIR = None                   # music waveforms, per-clip suggestion features, work files
_CACHE_DIRS = {"INDEX_DIR": "index", "STRIP_DIR": "strips", "FRAME_DIR": "frames", "PROXY_DIR": "proxies", "LOOP_DIR": "loops",
               "CONVERTED_DIR": "converted",
               "SEGMENT_DIR": "segments", "LABEL_DIR": "labels", "TITLE_DIR": "titles", "PEAK_DIR": "music",
               "SUGGEST_DIR": "suggest", "TMP_DIR": "tmp"}


def find_data(env=None, pointer: Path | None = None) -> Path | None:
    """The data folder's path: OSAD_DATA in the environment (run.sh --data sets it; the tests use it), else the
    pointer file (written when the page makes a data folder). None when neither names one. The folder is not looked at here."""
    env = os.environ if env is None else env
    e = env.get("OSAD_DATA")
    if isinstance(e, str) and e.strip():
        return Path(os.path.expanduser(e.strip()))
    try:
        p = json.loads((pointer or POINTER).read_text()).get("data")
    except (OSError, ValueError, AttributeError):
        return None
    return Path(os.path.expanduser(p.strip())) if isinstance(p, str) and p.strip() else None


def use_data(path: Path | None) -> None:
    """Point every path at this data folder (None: there is none). Creates nothing. Only for start-up, and for the
    server's step from no data folder to its first one (POST /api/data): the modules that cache what they read
    (settings, catalog, library) do not notice a change made after they have loaded."""
    g = globals()
    g["DATA"] = Path(os.path.expanduser(path)).resolve() if path else None
    g["LIBRARY_DIR"] = DATA / "library" if DATA else None
    g["PROJECTS_DIR"] = DATA / "projects" if DATA else None
    g["CACHE_DIR"] = DATA / "cache" if DATA else None
    for name, sub in _CACHE_DIRS.items():
        g[name] = CACHE_DIR / sub if DATA else None


def ready() -> bool:
    """Is there a data folder to work in? (A path was found and the folder has its marker file.)"""
    try:
        return bool(DATA) and json.loads((DATA / DATA_MARK).read_text()).get("format") == DATA_FORMAT
    except (OSError, ValueError, AttributeError):
        return False


ACCESS_HINT = ("If macOS is blocking the app you started this from (Terminal, usually), allow it in System Settings → "
               "Privacy & Security → Files and Folders, then try again.")


def os_error(e: OSError) -> str:
    """What went wrong, for the page. A refusal comes with what to do about it."""
    text = e.strerror or str(e)
    return f"{text}. {ACCESS_HINT}" if isinstance(e, PermissionError) else text


def data_refused() -> str | None:
    """Why the data folder cannot be looked into, when it is refused. That is not the same as having none:
    the first-run screen would offer to make a new one."""
    try:
        if DATA:
            (DATA / DATA_MARK).read_bytes()
    except PermissionError as e:
        return f"The data folder {short(DATA)} is there but could not be opened: {os_error(e)}"
    except OSError:
        pass
    return None


def env_chose_data(env=None) -> bool:
    """Did the environment name the data folder for this run (OSAD_DATA, run.sh --data)? Then the pointer file is
    left alone: where to look next time was not what the user was asked."""
    e = (os.environ if env is None else env).get("OSAD_DATA")
    return isinstance(e, str) and bool(e.strip())


def write_pointer(data: Path) -> None:
    """Record the data folder so the next start finds it."""
    POINTER.parent.mkdir(parents=True, exist_ok=True)
    tmp = POINTER.with_name(f".{POINTER.name}.{os.getpid()}.tmp")
    tmp.write_text(json.dumps({"data": str(data)}, indent=2) + "\n")
    os.replace(tmp, POINTER)


def make_dirs() -> None:
    """The library and cache folders. Projects make their own (project.py)."""
    if not DATA:
        raise RuntimeError("no data folder")
    for d in (LIBRARY_DIR, PROJECTS_DIR, *(globals()[n] for n in _CACHE_DIRS)):
        managed(d).mkdir(parents=True, exist_ok=True)


def short(path) -> str:
    """A path as the app shows it: ~ for the home folder."""
    s, home = str(path), str(HOME)
    return "~" + s[len(home):] if s == home or s.startswith(home + os.sep) else s


def managed(path: Path) -> Path:
    """Keep generated files in their own tree, even if a directory was replaced by a link."""
    if not DATA or not path.is_relative_to(DATA) or path.resolve() != path:
        raise ValueError(f"Expected a path without links inside the data folder: {path}")
    return path


def assert_not_source(path: Path) -> Path:
    """Guard: never write inside a source folder (any configured in settings)."""
    if DATA and path.is_relative_to(DATA):
        managed(path)
    p = Path(path).resolve()
    from . import settings
    if settings._cur is not None or (LIBRARY_DIR and settings.path().is_file()):
        for s in settings.folders():
            s = Path(s).resolve()
            if p == s or s in p.parents:
                raise RuntimeError(f"refusing to write inside source folder: {p}")
    return p


use_data(find_data())
