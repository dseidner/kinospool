"""A project: a date range, a day-start hour, a video format, and the folder holding its edit lists, renders and music.

A project is the folder <data folder>/projects/<id>/ with project.json in it.
The library and the caches beside it are shared by every project (config.py).

The project is always an explicit argument (E.load(proj, month), RenderJob(proj, month, ...)). There is no "current
project" anywhere: the work runs in thread pools and background jobs, where a hidden one would leak. A Project is a
frozen snapshot of project.json: a job that started before a setting changed finishes with the settings it started with.

The range and the day-start hour decide which months and days exist and which day a clip belongs to; the aspect gives
the output size; `video.label` says what the label in the corner reads (a pattern applied to the clip's project day,
label_text()) and how it looks (media.label_png() is the only thing that draws it); `video.fitBackground` is what
stands behind a pick shown whole (fit mode); `video.smoothLive` fills the gaps in Live Photos (media.is_smooth). `picksPerDay` is what a month's target counts on (its days in the range
times this; 0 = no target) and `video.defaultFrames` the length the editor gives a new pick: neither changes a pick
that exists, and neither is part of any cache key. All of these can be changed (update()).

This module imports only config, on purpose: catalog, edits, library, render, longclips and year all receive projects,
and none of them has to be imported from here.
"""
from __future__ import annotations
import calendar, copy, json, os, re, shutil, threading
from dataclasses import dataclass, field, replace
from datetime import date, datetime, timedelta
from pathlib import Path

from . import config as C

FORMAT = "osad-project/1"
ID_RE = re.compile(r"^[a-z0-9][a-z0-9-]{0,39}\Z")
ASPECTS = {"9:16": (2160, 3840), "16:9": (3840, 2160)}   # output size; the short side is always 2160
SHOWS = ("auto", "vertical", "horizontal", "all")        # which clips the editor shows; auto follows the aspect
RENDER_QUALITIES = (80, 75)   # hevc_videotoolbox -q:v; the first is the default (see render.py)
FIT_BACKGROUNDS = ("blur", "black")   # behind a pick shown whole (fit mode): the same frame blurred and darkened, or black
MAX_MONTHS = 36
PICKS_PER_DAY = (0, 20)       # picksPerDay: what a month's target counts for each of its days; 0 = the project has no target
FRAMES = (1, 300)             # video.defaultFrames: a new pick's length (the limits edits.normalise holds every pick to)

# ---------------------------------------------------------------- the label
# Today's month label, as measured against an earlier export (media.py): what a project has unless it says otherwise.
LEGACY_LABEL = {"pattern": "{MMM}", "position": "bottom-left", "size": 202, "font": {"family": "Helvetica", "style": "Bold"},
                "color": "#ffffff", "shadow": False, "outline": False}
POSITIONS = ("bottom-left", "bottom-center", "bottom-right", "top-left", "top-right")
LABEL_SIZES = (40, 600)       # output pixels; the short side of the video is always 2160
MONTHS_FULL = ["January", "February", "March", "April", "May", "June", "July", "August", "September", "October",
               "November", "December"]
WEEKDAYS = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"]
WEEKDAYS_FULL = ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"]
# what a pattern can hold, English only: {token: (project day, its number within the range) -> text}
TOKENS = {
    "MMM": lambda d, n: C.MONTHS[d.month - 1], "MMMM": lambda d, n: MONTHS_FULL[d.month - 1], "M": lambda d, n: str(d.month),
    "yyyy": lambda d, n: f"{d.year:04d}", "yy": lambda d, n: f"{d.year % 100:02d}",
    "d": lambda d, n: str(d.day), "dd": lambda d, n: f"{d.day:02d}",
    "EEE": lambda d, n: WEEKDAYS[d.weekday()], "EEEE": lambda d, n: WEEKDAYS_FULL[d.weekday()], "n": lambda d, n: str(n),
}
PRESETS = ("", "{MMM}", "{MMM} {d}", "{MMMM} {d}", "{d} {MMM}", "{M}/{d}", "{EEE} {MMM} {d}", "Day {n}")   # "" = no label
_TOKEN = re.compile(r"\{([^{}]*)\}")


def label_text(pattern: str, day: date, n: int) -> str:
    """The label a pattern gives for a project day (n = the day's number within the project's range, from 1).
    Empty means no label at all."""
    return _TOKEN.sub(lambda m: TOKENS[m.group(1)](day, n), pattern).strip()


def label_style(v, strict: bool = False) -> dict:
    """A whole, valid `video.label`: what is missing is today's label (LEGACY_LABEL). ValueError with a readable
    message for a value that is not valid; strict also refuses keys this does not know (a change from the app,
    as opposed to a file written by hand or by a later version)."""
    if v is None:
        v = {}
    if not isinstance(v, dict):
        raise ValueError("label must be an object")
    if strict and set(v) - set(LEGACY_LABEL):
        raise ValueError(f"cannot change: {', '.join(sorted('video.label.' + k for k in set(v) - set(LEGACY_LABEL)))}")
    out = {**copy.deepcopy(LEGACY_LABEL), **{k: v[k] for k in LEGACY_LABEL if k in v}}
    pat = out["pattern"]
    if not isinstance(pat, str) or len(pat) > 60 or not pat.isprintable():
        raise ValueError("label pattern must be one line of at most 60 characters")
    bad = [t for t in _TOKEN.findall(pat) if t not in TOKENS]
    if bad or "{" in _TOKEN.sub("", pat) or "}" in _TOKEN.sub("", pat):
        raise ValueError(f"label pattern: {{{bad[0]}}} is not one of {', '.join('{' + t + '}' for t in TOKENS)}" if bad
                         else "label pattern: a { or } that is not part of a {token}")
    out["pattern"] = pat.strip()
    if out["position"] not in POSITIONS:
        raise ValueError(f"label position must be one of {', '.join(POSITIONS)}")
    size = out["size"]
    if isinstance(size, bool) or not isinstance(size, (int, float)) or not LABEL_SIZES[0] <= size <= LABEL_SIZES[1]:
        raise ValueError(f"label size must be a number from {LABEL_SIZES[0]} to {LABEL_SIZES[1]}")
    out["size"] = int(round(size))
    font = out["font"]
    if (not isinstance(font, dict) or not all(isinstance(font.get(k), str) and font[k].strip() and len(font[k]) <= 80 and font[k].isprintable()
                                              for k in ("family", "style"))):
        raise ValueError("label font must be {family, style}")
    out["font"] = {"family": font["family"].strip(), "style": font["style"].strip()}
    if not isinstance(out["color"], str) or not re.match(r"^#[0-9a-fA-F]{6}\Z", out["color"]):
        raise ValueError("label color must be #rrggbb")
    out["color"] = out["color"].lower()
    for k in ("shadow", "outline"):
        if not isinstance(out[k], bool):
            raise ValueError(f"label {k} must be true or false")
    return out


@dataclass(frozen=True)
class Format:
    """Everything of a project that decides how a cut looks, and so is part of its cache key: the output size, the
    render quality, the label's style and the background of a pick shown whole. The render functions take this, never
    the project: a cut is shared by every project that would make the same one."""
    size: tuple[int, int]
    quality: int                  # hevc_videotoolbox -q:v
    label: dict = field(hash=False, default_factory=lambda: copy.deepcopy(LEGACY_LABEL))
    fit_bg: str = FIT_BACKGROUNDS[0]   # one of FIT_BACKGROUNDS; only matters to a pick in fit mode
    smooth_live: bool = False     # make up the frames a Live Photo skipped (media.is_smooth); matters to no other clip


_lock = threading.Lock()      # project.json and osad-data.json writes


@dataclass(frozen=True)
class Project:
    id: str               # a slug, fixed for life: the folder name, part of every project URL, the key of server state
    name: str             # free text: what titles show
    start: date           # first project day, inclusive
    end: date             # last project day, inclusive
    dir: Path             # <data folder>/projects/<id>
    day_starts_at: int = 0   # whole hour, 0 to 11: a clip filmed before it belongs to the day before
    aspect: str = "9:16"
    show: str = "auto"       # one of SHOWS
    render_quality: int = RENDER_QUALITIES[0]
    label: dict = field(hash=False, default_factory=lambda: copy.deepcopy(LEGACY_LABEL))   # a valid label_style()
    fit_background: str = FIT_BACKGROUNDS[0]   # one of FIT_BACKGROUNDS
    picks_per_day: int = 1                     # a month's target is its days in the range times this; 0 = no target
    default_frames: int = C.DEFAULT_FRAMES     # the length of a new pick (the editor's; a saved pick has its own)
    smooth_live: bool = False                  # Live Photos are cut with their skipped frames made up, not repeated

    def __post_init__(self):
        if not ID_RE.match(self.id):
            raise ValueError(f"bad project id: {self.id!r}")
        if self.start > self.end:
            raise ValueError("a project's start must not be after its end")
        if isinstance(self.day_starts_at, bool) or not isinstance(self.day_starts_at, int) or not 0 <= self.day_starts_at <= 11:
            raise ValueError("dayStartsAt must be a whole hour, 0 to 11")
        if self.aspect not in ASPECTS:
            raise ValueError(f"aspect must be one of {', '.join(ASPECTS)}")
        if self.show not in SHOWS:
            raise ValueError(f"show must be one of {', '.join(SHOWS)}")
        if isinstance(self.render_quality, bool) or self.render_quality not in RENDER_QUALITIES:
            raise ValueError(f"renderQuality must be one of {', '.join(map(str, RENDER_QUALITIES))}")
        if self.fit_background not in FIT_BACKGROUNDS:
            raise ValueError(f"fitBackground must be one of {', '.join(FIT_BACKGROUNDS)}")
        for v, (lo, hi), what in ((self.picks_per_day, PICKS_PER_DAY, "picksPerDay must be a whole number"),
                                  (self.default_frames, FRAMES, "defaultFrames must be a whole number of frames")):
            if isinstance(v, bool) or not isinstance(v, int) or not lo <= v <= hi:
                raise ValueError(f"{what}, {lo} to {hi}")
        if not isinstance(self.smooth_live, bool):
            raise ValueError("smoothLive must be true or false")
        if len(self.months()) > MAX_MONTHS:
            raise ValueError(f"a project covers at most {MAX_MONTHS} calendar months")

    # ---------------------------------------------------------------- folders and files
    @property
    def file(self) -> Path:
        return self.dir / "project.json"

    @property
    def edits_dir(self) -> Path:
        """Month edit lists (YYYY-MM.json), long-clips.json, year.json, the suggestion opt-in."""
        return self.dir / "edits"

    @property
    def renders_dir(self) -> Path:
        """Month renders with their sidecars, clips/ (long clips), the full video's exports."""
        return self.dir / "renders"

    @property
    def music_dir(self) -> Path:
        """The full video's sound files, named in its document (year.json) by file name."""
        return self.dir / "music"

    @property
    def history_dir(self) -> Path:
        return self.edits_dir / ".history"

    @property
    def long_clips_file(self) -> Path:
        return self.edits_dir / "long-clips.json"

    @property
    def year_file(self) -> Path:
        return self.edits_dir / "year.json"

    @property
    def optin_file(self) -> Path:
        """The months whose pick suggestions are switched on."""
        return self.edits_dir / "suggest-optin.json"

    @property
    def clips_dir(self) -> Path:
        """Rendered long clips."""
        return self.renders_dir / "clips"

    @property
    def year(self) -> int:
        """The calendar year the project starts in. Only the "year" number in the API's payloads and in the full
        video's document, kept from before projects existed. Nothing a person sees, and no file name, comes from it."""
        return self.start.year

    def make_dirs(self) -> None:
        for d in (self.edits_dir, self.history_dir, self.renders_dir, self.clips_dir, self.music_dir):
            C.managed(d)
            d.mkdir(parents=True, exist_ok=True)

    # ---------------------------------------------------------------- range
    def months(self) -> list[str]:
        """The calendar months (YYYY-MM) that intersect start..end, in order: one edit list and one tab each."""
        out, y, m = [], self.start.year, self.start.month
        while (y, m) <= (self.end.year, self.end.month):
            out.append(f"{y:04d}-{m:02d}")
            y, m = (y + 1, 1) if m == 12 else (y, m + 1)
        return out

    def in_range(self, day: str) -> bool:
        """Is this project day (YYYY-MM-DD) within start..end?"""
        return self.start.isoformat() <= day <= self.end.isoformat()

    def days(self, month: str) -> list[str]:
        """The project days (YYYY-MM-DD) of a calendar month that are within the range, in order: all of them for a
        month inside the range, the 15th to the 31st for the first month of a range that starts on the 15th, none for
        a month outside it."""
        y, m = int(month[:4]), int(month[5:7])
        out = (f"{y:04d}-{m:02d}-{d:02d}" for d in range(1, calendar.monthrange(y, m)[1] + 1))
        return [d for d in out if self.in_range(d)]

    def tab_names(self) -> dict[str, str]:
        """{month: the name of its tab}: "Mar", or "Mar 2026" and "Mar 2027" when the range has two Marches.
        The label in the video is not this: it is label_for()."""
        ms = self.months()
        names = [C.MONTHS[int(m[5:]) - 1] for m in ms]
        return {m: n if names.count(n) == 1 else f"{n} {m[:4]}" for m, n in zip(ms, names)}

    def wall_date(self, day: str, time: str) -> str:
        """The inverse of day_at: the wall-clock date on which a clip filmed at `time` belongs to project day `day`.
        With a 4 am day start, 01:10 on project day the 14th is the 15th by the clock."""
        if time >= f"{self.day_starts_at:02d}:00:00":
            return day
        try:
            return (datetime.strptime(day, "%Y-%m-%d").date() + timedelta(days=1)).isoformat()
        except OverflowError:   # the last day there is
            raise ValueError("day is out of range")

    # ---------------------------------------------------------------- a clip's day and month
    def day_at(self, day: str, time: str) -> str:
        """The project day of a wall-clock date and time: the date of (date + time - dayStartsAt hours)."""
        if not self.day_starts_at:
            return day
        try:
            dt = datetime.strptime(f"{day} {time}", "%Y-%m-%d %H:%M:%S") - timedelta(hours=self.day_starts_at)
        except OverflowError:   # the small hours of 0001-01-01: there is no day before
            return day
        return dt.date().isoformat()

    def day_of(self, e: dict) -> str:
        """The project day of a catalog entry, from its effective (overridden, else filmed) date and time.
        Every grouping of clips by day or month goes through this or month_of; catalog.sort_key stays wall-clock
        (a constant shift does not change the order)."""
        ov = e.get("overrides") or {}
        return self.day_at(ov.get("date") or e["date"], ov.get("time") or e["time"])

    def month_of(self, e: dict) -> str:
        return self.day_of(e)[:7]

    # ---------------------------------------------------------------- the label
    def label_on(self, day: str) -> str:
        """What the label reads on a project day (YYYY-MM-DD): the pattern applied to it. "" = no label."""
        d = date.fromisoformat(day)
        return label_text(self.label["pattern"], d, (d - self.start).days + 1)

    def label_for(self, e: dict) -> str:
        """What the label reads on a catalog entry's clip: the pattern applied to its project day, so a clip
        from 01:10 under a 4 am day start carries the day before's label."""
        return self.label_on(self.day_of(e))

    # ---------------------------------------------------------------- format
    @property
    def fmt(self) -> Format:
        return Format(self.out_size(), self.render_quality, self.label, self.fit_background, self.smooth_live)

    def out_size(self) -> tuple[int, int]:
        """(width, height) of the rendered video."""
        return ASPECTS[self.aspect]

    @property
    def orientation(self) -> str:
        """Which clips the editor shows: "vertical", "horizontal" or "all" (`show`, with auto following the aspect).
        Only a filter on clips that have no pick: a picked clip is always shown and always rendered."""
        if self.show != "auto":
            return self.show
        w, h = self.out_size()
        return "vertical" if h > w else "horizontal"

    def public(self) -> dict:
        """What the browser gets about the project: project.json's settings that are in use, plus where its files are."""
        return {"id": self.id, "name": self.name, "start": self.start.isoformat(), "end": self.end.isoformat(),
                "dayStartsAt": self.day_starts_at, "picksPerDay": self.picks_per_day,
                "width": self.out_size()[0], "height": self.out_size()[1],
                "video": {"aspect": self.aspect, "show": self.show, "renderQuality": self.render_quality,
                          "fitBackground": self.fit_background, "defaultFrames": self.default_frames,
                          "smoothLive": self.smooth_live,
                          "label": copy.deepcopy(self.label)},
                "orientation": self.orientation, "folder": C.short(self.dir), "rendersFolder": C.short(self.renders_dir)}


# ---------------------------------------------------------------- project.json
def new_doc(pid: str, name: str, start: str, end: str, show: str = "auto", render_quality: int = RENDER_QUALITIES[0]) -> dict:
    """A whole project.json, with the settings a project starts with: one pick a day, one-second picks, portrait,
    the month's name as the label. create() changes the ones it was asked to."""
    return {"format": FORMAT, "id": pid, "name": name, "start": start, "end": end, "dayStartsAt": 0, "picksPerDay": 1,
            "video": {"aspect": "9:16", "show": show, "fitBackground": "blur", "renderQuality": render_quality,
                      "defaultFrames": C.DEFAULT_FRAMES, "smoothLive": False, "label": copy.deepcopy(LEGACY_LABEL)}}


def _day(v, what: str) -> date:
    try:
        if not isinstance(v, str) or not re.match(r"^\d{4}-\d{2}-\d{2}\Z", v):
            raise ValueError
        return datetime.strptime(v, "%Y-%m-%d").date()
    except (TypeError, ValueError):
        raise ValueError(f"{what} must be YYYY-MM-DD")


def _whole(v):
    """30.0 as 30: a whole number written as a float (by hand, or by another JSON writer) is the number it says.
    Anything else is returned as it is, for the Project to refuse."""
    return int(v) if isinstance(v, float) and v.is_integer() else v


def from_doc(doc: dict, folder: Path) -> Project:
    """The Project a project.json describes. ValueError with a readable message when it is not a valid one."""
    if not isinstance(doc, dict) or doc.get("format") != FORMAT:
        raise ValueError(f"not a project file ({FORMAT})")
    video = doc.get("video", {})
    if not isinstance(video, dict):
        raise ValueError("video must be an object")
    if doc.get("id") != Path(folder).name:
        raise ValueError(f"the project's id ({doc.get('id')!r}) is not its folder's name ({Path(folder).name!r})")
    name = doc.get("name", doc["id"])
    if not isinstance(name, str) or not name.strip():
        raise ValueError("name must be text")
    return Project(id=doc["id"], name=name.strip()[:80], start=_day(doc.get("start"), "start"), end=_day(doc.get("end"), "end"),
                   dir=Path(folder), day_starts_at=doc.get("dayStartsAt", 0), aspect=video.get("aspect", "9:16"),
                   show=video.get("show", "auto"), render_quality=video.get("renderQuality", RENDER_QUALITIES[0]),
                   label=label_style(video.get("label")), fit_background=video.get("fitBackground", FIT_BACKGROUNDS[0]),
                   picks_per_day=_whole(doc.get("picksPerDay", 1)), default_frames=_whole(video.get("defaultFrames", C.DEFAULT_FRAMES)),
                   smooth_live=video.get("smoothLive", False))


def replace_label(proj: Project, style: dict) -> Project:
    """The project as it would be with another label (a draft from the settings screen). Nothing is written."""
    return replace(proj, label=label_style(style))


def _write_json(p: Path, doc: dict) -> None:
    p = C.assert_not_source(p)
    tmp = p.with_name(f".{p.name}.{os.getpid()}.{threading.get_ident()}.tmp")
    with open(tmp, "w") as f:
        json.dump(doc, f, indent=2)
        f.write("\n")
        f.flush()
        os.fsync(f.fileno())
    os.replace(tmp, p)


def folder_of(pid: str) -> Path:
    if not ID_RE.match(str(pid)):
        raise KeyError(pid)
    return C.PROJECTS_DIR / pid


def _read_doc(pid: str) -> tuple[dict, Path]:
    d = folder_of(pid)
    C.managed(d / "project.json")
    try:
        return json.loads((d / "project.json").read_text()), d
    except FileNotFoundError:
        raise KeyError(pid)
    except ValueError as e:
        raise ValueError(f"project.json is not JSON: {e}")


def load(pid: str) -> Project:
    """The project with this id, as project.json has it now. KeyError when there is none; ValueError when its file is
    there but not valid."""
    doc, d = _read_doc(pid)
    return from_doc(doc, d)


def scan() -> tuple[list[Project], list[dict]]:
    """(every valid project, by id; [{id, error}] for the folders whose project.json is not valid)."""
    good, bad = [], []
    if not C.PROJECTS_DIR or not C.PROJECTS_DIR.is_dir():
        return good, bad
    for d in sorted(C.PROJECTS_DIR.iterdir()):
        if d.name.startswith(".") or not (d / "project.json").is_file():   # hidden: a duplicate still being made
            continue
        if not ID_RE.match(d.name):
            bad.append({"id": d.name, "error": f"bad project id: {d.name!r}"})
            continue
        try:
            good.append(load(d.name))
        except (KeyError, ValueError) as e:
            bad.append({"id": d.name, "error": str(e)})
    return good, bad


def load_all() -> list[Project]:
    """Every project there is: what a catalog change (scan, overrides, time zone) has to move picks in."""
    return scan()[0]


def check_all() -> None:
    """Fail if any project folder has an invalid project.json (catalog-wide moves must be all or nothing)."""
    _, bad = scan()
    if bad:
        b = bad[0]
        raise ValueError(f"project {b['id']!r} has an invalid project.json: {b['error']}")


def slug(name: str) -> str:
    """A project id made from a name: "Italy trip 2027!" -> "italy-trip-2027". "project" when nothing of it can be used."""
    s = re.sub(r"[^a-z0-9]+", "-", str(name).lower()).strip("-")[:40].strip("-")
    return s or "project"


def retired(pid: str) -> Path:
    return C.managed(C.PROJECTS_DIR / f".retired-{pid}")


def _free_id(name: str) -> str:
    """The name's slug, or the first of slug-2, slug-3, ... that no folder has yet. Call with _lock held."""
    base, n = slug(name), 1
    pid = base
    while os.path.lexists(C.PROJECTS_DIR / pid) or retired(pid).exists():
        n += 1
        pid = f"{base[:40 - len(str(n)) - 1].rstrip('-')}-{n}"
    return pid


def _new_id(pid, name) -> str:
    """The id a new project gets: the one asked for, which must be a free slug, else one made from the name."""
    if pid is None:
        if not isinstance(name, str) or not name.strip():
            raise ValueError("name must be text")
        return _free_id(name)
    if not isinstance(pid, str) or not ID_RE.match(pid):
        raise ValueError(f"bad project id: {pid!r}")
    if retired(pid).exists():
        raise ValueError("That project id is reserved for a project moved to Trash.")
    if (C.PROJECTS_DIR / pid / "project.json").exists():
        raise ValueError(f"there is already a project {pid!r}")
    if os.path.lexists(C.PROJECTS_DIR / pid):   # a folder with no project.json, a file, a link: never adopted as a project
        raise ValueError(f"there is already something called {pid!r} in the projects folder")
    return pid


def create(pid: str | None, name: str, start: str, end: str, settings: dict | None = None, **video) -> Project:
    """A new, empty project: its folder, project.json and the folders inside. With pid None the id is made from the
    name (slug(), numbered when taken). `settings` is what it starts with instead of new_doc()'s values, in the shape
    of an update(): {"picksPerDay"?, "dayStartsAt"?, "video": {"aspect"?, "defaultFrames"?, "label"?: {...}}}, each
    valid exactly when update() would take it. ValueError if the id is taken or bad, or the name, range or a setting
    is not valid."""
    if settings is not None and (not isinstance(settings, dict) or not isinstance(settings.get("video", {}), dict)):
        raise ValueError("video must be an object")
    with _lock:
        pid = _new_id(pid, name)
        d = C.PROJECTS_DIR / pid
        doc = new_doc(pid, name, start, end, **video)
        if settings:
            doc = _patched(doc, settings, CREATABLE, VIDEO_CREATABLE, "set")
        proj = from_doc(doc, d)   # validates before anything is written
        doc.update(name=proj.name, start=proj.start.isoformat(), end=proj.end.isoformat())
        C.assert_not_source(d)
        try:   # the folder is new (_new_id), so everything in it is this call's to remove
            proj.make_dirs()
            _write_json(proj.file, doc)
        except BaseException:
            shutil.rmtree(d, ignore_errors=True)
            raise
    return proj


def duplicate(src: str, pid: str | None, name: str) -> Project:
    """A new project that is a copy of another: all of its project.json (range, day start, every video setting) under
    a new id and name, its edit lists, long clips, year document and suggestion opt-in, and its music. Not copied: the
    renders (they are made again from the shared segment cache, which cuts nothing new while the format is the same)
    and the edit history (the other project's past).

    The copy is built in a hidden folder beside the projects and renamed into place when it is whole, so there is
    never half a project to list, and a failure leaves nothing. KeyError when there is no project `src`.

    This only copies files. The edit lists must not change underneath it: call edits.duplicate_project(), which holds
    the lock that every catalog change and project move takes."""
    with _lock:
        doc, sdir = _read_doc(src)
        from_doc(doc, sdir)
        pid = _new_id(pid, name)
        d = C.PROJECTS_DIR / pid
        new = {**copy.deepcopy(doc), "id": pid, "name": name}
        proj = from_doc(new, d)
        new["name"] = proj.name
        tmp = C.assert_not_source(C.PROJECTS_DIR / f".{pid}.{os.getpid()}.{threading.get_ident()}.tmp")
        try:
            tmp.mkdir(parents=True)
            for sub, skip in (("edits", shutil.ignore_patterns(".history", ".*.tmp")), ("music", shutil.ignore_patterns(".*"))):
                if (sdir / sub).is_dir():
                    shutil.copytree(sdir / sub, tmp / sub, ignore=skip)
            for sub in ("edits/.history", "renders/clips", "music"):
                (tmp / sub).mkdir(parents=True, exist_ok=True)
            _write_json(tmp / "project.json", new)
            os.rename(tmp, d)
        except BaseException:
            shutil.rmtree(tmp, ignore_errors=True)
            raise
    return proj


CHANGEABLE = ("name", "start", "end", "dayStartsAt", "picksPerDay")   # besides these of video:
VIDEO_CHANGEABLE = ("show", "renderQuality", "aspect", "fitBackground", "defaultFrames", "smoothLive", "label")
CREATABLE = ("dayStartsAt", "picksPerDay")              # what create() takes besides the name and the range, and of video:
VIDEO_CREATABLE = ("aspect", "defaultFrames", "label")


def _patched(doc: dict, patch: dict, keys: tuple, video_keys: tuple, verb: str) -> dict:
    """A project.json with a change applied: the named keys replaced, and of video.label only what the change names
    (the result holds the whole, normalised label). ValueError for a key that is not among keys / video_keys ("cannot
    <verb>: ...") or a label that is not valid; every other value is for from_doc() to judge."""
    unknown = sorted(set(patch) - {"video", *keys}) + sorted(f"video.{k}" for k in set(patch.get("video", {})) - set(video_keys))
    if unknown:
        raise ValueError(f"cannot {verb}: {', '.join(unknown)}")
    video = {**doc.get("video", {}), **patch.get("video", {})}
    if "label" in patch.get("video", {}):
        change = patch["video"]["label"]
        if not isinstance(change, dict):
            raise ValueError("label must be an object")
        label_style(change, strict=True)   # each value on its own, and no unknown key
        was = doc.get("video", {}).get("label")
        video["label"] = label_style({**(was if isinstance(was, dict) else {}), **change})
    return {**doc, **{k: patch[k] for k in keys if k in patch}, "video": video}


def update(pid: str, patch: dict) -> Project:
    """Change a project's settings: {"name"?, "start"?, "end"?, "dayStartsAt"?, "picksPerDay"?, "video": {"show"?,
    "renderQuality"?, "aspect"?, "fitBackground"?, "defaultFrames"?, "smoothLive"?, "label"?: {pattern?, position?, size?, font?,
    color?, shadow?, outline?}}}. A label change names only what changes; the file then holds the whole, normalised
    label. Everything else in project.json is written back as it was. ValueError with a readable message when the
    patch is not valid.

    This only writes the file. A changed dayStartsAt changes which month clips belong to, so the picks have to move
    with it: call edits.update_project(), which does both or neither. Changing the range moves nothing."""
    if not isinstance(patch, dict) or not isinstance(patch.get("video", {}), dict):
        raise ValueError("the change must be an object {name, start, end, dayStartsAt, picksPerDay, video: {...}}")
    with _lock:
        doc, d = _read_doc(pid)
        old = from_doc(doc, d)
        new_doc_ = _patched(doc, patch, CHANGEABLE, VIDEO_CHANGEABLE, "change")
        new = from_doc(new_doc_, d)
        if new != old:
            new_doc_["name"] = new.name
            _write_json(old.file, new_doc_)
        return new


# ---------------------------------------------------------------- the data folder
def init_data(folder: Path) -> None:
    """Make a folder a data folder: its marker file and the library, projects and cache folders. The app's paths
    must already point at it (config.use_data)."""
    if Path(folder).resolve() != C.DATA.resolve():
        raise RuntimeError("config is pointed at another data folder")
    C.make_dirs()
    if not (C.DATA / C.DATA_MARK).exists():
        _write_json(C.DATA / C.DATA_MARK, {"format": C.DATA_FORMAT, "lastProject": None})


def last_project() -> str | None:
    """The project a fresh browser opens (osad-data.json)."""
    try:
        d = json.loads((C.DATA / C.DATA_MARK).read_text())
        p = d.get("lastProject") if d.get("format") == C.DATA_FORMAT else None
        return p if isinstance(p, str) and p else None
    except (OSError, ValueError, AttributeError):
        return None


def set_last_project(pid: str | None) -> None:
    with _lock:
        _write_json(C.DATA / C.DATA_MARK, {"format": C.DATA_FORMAT, "lastProject": pid})
