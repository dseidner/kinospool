# Manual

The full reference: every screen, setting, file and route. For what the app is and how to install it, start with the
[README](../README.md).

A project is a date range (a year, a trip, any span up to 36 months). For each day you pick short moments from that
day's clips (one second each unless the project says otherwise), set where each starts and how it is framed, and render
each month as a 4K portrait (9:16) or landscape (16:9) video. The full video joins the months, with longer clips and
music, and exports it.

Paths in this manual are relative to the repository's folder unless they start with `~` (your home folder) or name the
data folder.

## Install

It runs on a Mac with Apple Silicon, macOS 26 or later. It needs:

- Python 3.11 or later with Starlette, uvicorn and Pillow (listed in `pyproject.toml` at the top of the repository).
  From the repository's folder: `python3 -m venv .venv && .venv/bin/python -m pip install -e .`
  The Python that comes with the command line tools is older; `brew install python` gives a newer one.
- ffmpeg and ffprobe, built with VideoToolbox and x264: `brew install ffmpeg`.
- Xcode or Command Line Tools with the macOS 26 SDK or newer, to compile the Swift helper on the first run: `xcode-select --install`.
  To update an existing installation, use Software Update, or update Xcode and select it in Xcode Settings → Locations.
  `xcrun --sdk macosx --show-sdk-version` prints the SDK version.

`app/run.sh --check` looks at all of this and prints one line per item (the machine, the macOS version, ffmpeg, ffprobe,
the encoders, the helper), with how to fix whatever is missing; it exits 2 if anything is. Two things are settled before
that list, each stopping with its own message and exit 2: a Python that has the three packages, and the helper being
built (so with no compiler, the ffmpeg lines are not reached). `run.sh` runs the same
check, quietly, every time it starts. If the helper or the check fails and Python can serve the page,
the terminal and page both show the problem. Fix it and restart. In this state `GET /api/projects`
reports `startError` and the server blocks editing and scanning.

What is used can be chosen in the environment:

| Variable | What | Otherwise |
|---|---|---|
| `OSAD_PYTHON` | the Python that runs everything | `.venv/bin/python` in the repository, else `python3` on `PATH` |
| `OSAD_FFMPEG`, `OSAD_FFPROBE` | ffmpeg and ffprobe | the ones on `PATH`, else in `/opt/homebrew/bin`, else in `/usr/local/bin` |
| `OSAD_PORT` | the port | 4410 |
| `OSAD_DATA` | the data folder (`--data FOLDER` sets it) | see "Where things live" |
| `OSAD_POINTER` | the file that records where the data folder is | `~/Library/Application Support/OneSecondADay/location.json` |

## Start

    app/run.sh                 # then open http://127.0.0.1:4410
    app/run.sh --open          # same, and opens the browser
    app/run.sh --data FOLDER   # use this data folder (see "Where things live")
    app/run.sh --check         # only the start-up check

It serves on 127.0.0.1 only. Port 4410 by default (`OSAD_PORT=4411 app/run.sh` to change it).
Reload all editor tabs after restarting the server. A tab that was open before a restart cannot
write to a new library at the same address. The page sends a per-run `X-Editor-Session` header
(`serverSession` in closing beacon bodies). A mismatch returns 409. Scripts can omit it.
Only this machine's own use of it is answered: a request must be addressed to `127.0.0.1`, `localhost` or `[::1]` with the
server's port (its `Host` header), and all requests apart from opening the page or listing projects must come from
the app's own page or from no page at all, as `curl` and scripts do (its `Origin`, if it has one, must be one of those
three; without one, `Sec-Fetch-Site` must be absent, `same-origin` or `none`). Anything else is 403 with `{error}`, so a
foreign web page cannot start a render or trigger export migration. Other sites cannot frame the editor.
JSON requests are limited to 8 MiB (413). Invalid JSON and malformed edit lists return 400. To forget all
missing clips, send an explicit empty object. Music uploads stream separately. Only regular managed paths
are served as media. Keep the data folder private and use trusted inputs.
The first run compiles the Swift helper (`app/bin/osadav`) if it's missing, and shows the compiler's messages if that fails.

The first time the app opens Documents, Downloads, the Desktop or an external drive, macOS asks whether Terminal (or
whichever app you started it from) may. If you said no, turn it on in **System Settings → Privacy & Security → Files and
Folders**, then scan again. If the data folder was blocked, restart the app.

## Using it

- The month bar appears once there are months to show. **Previews** counts playback copies as they are
  made. On a narrow screen the count keeps its label and the progress bar disappears.
- Pick a month at the top. Each day of the month has a section (empty days show as empty),
  and each visible clip gets a filmstrip. A still placeholder shows until it loads. New projects show clips matching the video shape by default
  (`video.show` can be auto, vertical, horizontal or all). Picked clips stay visible in either orientation.
- **Show horizontal** (or **Show vertical**) above the clips shows the clips of the other shape too, with how many are hidden. It
  appears when the month has any, and changes the same setting as **Settings → Timeline → Which clips to show**.
- When a new clip is hidden for its shape, the message after a scan says so and **Show** goes to it. A clip that was added
  while the page was closed is pointed out when you open its month. The browser remembers which clips it has seen, so it
  says this once, and not in the first visit to a month.
- **Click a frame** to preview: it loops one second from that frame in the preview ("Previewing · not picked"). Nothing
  is added until you press **+ Pick** (on the clip, in the panel, or `Enter` / `P`). If the clip already has picks, the
  button says **+ Pick again** (another pick from the same clip) and the panel offers **Move #N here** (moves that
  pick to the previewed frame, using the preview’s length and framing too).
- **▶ on a clip** plays the whole clip in the preview with a scrubber; **+ Pick here** picks from the playhead.
- **⤢ Zoom** (`Z`) expands a clip into a detailed contact sheet: every other frame, or up to 120 frames for long clips.
  These are cached in `cache/strips/*.dense.jpg`.
- The right panel previews exactly the picked segment, looping, with sound. Drag the
  window on the timeline to scrub. If you switch picks during a crop or timeline drag,
  moving the mouse no longer changes the next pick. Opening another editor or dialog ends the drag. ←/→ move the start by 1 frame, ⇧←/→ by ¼ s.
- A new pick is as long as the project says (Settings → Timeline → New picks are; 1 s, 30 frames, unless changed). Any
  pick can be set to 1 s, 1.5 s, 2 s or any number of frames up to 300.
- Crop: drag the bright crop window on the preview. ⌥←/→/↑/↓ nudges it, `[` `]` zoom,
  `C` centres, `O` shows the output framing only. The label over the crop window is the picture the render will overlay.
- **Whole frame** (`W`) shows the clip uncropped instead: the whole picture scaled to fit inside the video and centred, for a
  horizontal clip in a vertical video (or the other way round). The preview then shows the output frame. What fills the
  rest of the frame is the project's choice (Settings → Rendering): the same picture blurred and darkened, or black. The
  crop is kept and comes back when Whole frame is switched off.
- **Smooth Live Photo**, in the same Framing menu, is there for a Live Photo when the project smooths them (Settings →
  Rendering). Switch it off for a pick whose made-up frames look wrong (`"smooth": "off"` in the edit list).
- Picks play in filming order. Drag rows in the pick list to reorder; "Sort by time" resets the order.
  Removing and reordering picks still saves and supports undo while you preview an unpicked moment.
- Every change saves automatically. Switching months, rendering a month and opening Full all wait for pending changes to save.
  Undo for picks starts fresh in each month. While a month loads, you can still choose another month. Editing resumes when the latest choice arrives.
  If saving fails, it keeps the month open so you can try again. Long and Full also wait for changes to save
  before rendering or exporting, including trims made in Full. A failed save stops the render, including a single month rendered from Full. Full reports Saved only once both the timeline and the clips have saved.
  If you close or reload the tab while changes are unsaved or still saving, the browser can warn you. Cancel to keep editing. For large lists especially, wait for Saved before closing. ⌘Z/⇧⌘Z undo and redo. Press `?` for all shortcuts.
  While a dialog or editor is open, Tab and Enter leave the controls behind it alone. Closing a dialog or editor
  returns focus to the control you used if it is still available. New project returns to the project button. After you Tab to a button, Enter or Space presses it.
  After you Tab to a slider, the arrow keys adjust that slider.
  Space also toggles a checkbox you reach with Tab, including Whole frame in Long and the months in Full.
- **↻ Scan** (`R`) scans the library folders, keeps your picks and position, and tags new clips **NEW**.
- **Render** shows progress and then plays the result in the app. **Rendering took** tells you how long
  the month took to render. For months, long clips and Full, a
  `done` response reports the file status checked after the job finished. If you changed edits during
  rendering, that finished file can already be out of date. A render finishing after you change months
  will not start playback in the new month. If a cut fails, look for the clip name in the error.
  If every source is unavailable, the error names the first one set aside.

**Settings → Rendering → Video shape** switches between portrait and landscape. Duplicate the project first to
try another shape: crop positions stay relative, but every framing needs a check and every segment renders again.
The cache key includes the output size, so projects of different shapes can share the cache safely. Suggestions follow
faces or salient regions on the axis being cropped.
A running render finishes with the settings it started with. After a shape change, an old file can still be played
(the ▶ joined to **Render**, with a dot on it) until you render again; it does not count as a current render in the month navigation.

## Where things live

Everything the app writes is in one **data folder**, apart from the code. It holds a library and caches that every
project shares, and one folder per **project** (a date range with its own edit lists, renders, music and video settings).
Shown here for a project whose id is `2026`:

| What | Where (under the data folder) |
|---|---|
| Marker and the project a fresh browser opens | `osad-data.json` |
| Library settings: source folders, people, camera → person, home timezone, converting videos | `library/settings.json` |
| Clip catalog: every clip found, its path, capture date/time, camera, overrides | `library/catalog.json` |
| The project: id, name, range, day start, picks per day, video settings (shape, clips shown, render quality, new pick length, label) | `projects/2026/project.json` |
| Edit lists (source of truth, human-readable JSON) | `projects/2026/edits/2026-01.json` |
| Rolling backups (last 12 per file, normally one per 90 s, written to fresh files) | `projects/2026/edits/.history/` |
| Long clips (trim, fades, title; human-readable JSON) | `projects/2026/edits/long-clips.json` |
| The full video: months included, soundtrack, mix | `projects/2026/edits/year.json` |
| Months whose ✦ suggestions are on | `projects/2026/edits/suggest-optin.json` |
| Renders | `projects/2026/renders/2026-01.mp4` |
| Rendered long clips | `projects/2026/renders/clips/<id>.mp4` |
| The full video's exports | `projects/2026/renders/full-4k.mp4` (and `full-1080p.mp4`, `full-720p.mp4`) |
| Music for the full video (copies of what you add) | `projects/2026/music/` |
| Caches (safe to delete after stopping the editor and all renders: proxies, the culling grid's loops, filmstrips, converted videos, trimmed copies for rendering, labels, titles, probe index) | `cache/` |
| Source clips (read-only, never written, renamed or moved) | the `folders` in the library settings |

Keep the folders inside the data folder in place. Linked output paths are refused to protect your originals.

**Finding the data folder**: `OSAD_DATA` in the environment (`run.sh --data FOLDER` sets it), else the path in the
pointer file, `~/Library/Application Support/OneSecondADay/location.json` (`{"data": "/full/path"}`).

**Try it with sample clips** on the first screen generates eight silent moving scenes across six days.
`app/try --first-run` starts at that screen on port 4420 and can only open temporary data. Click a frame, pick a second, and press Render.
`POST /api/sample` works only before a data folder exists. Its answer and `GET /api/projects` include
`sample: true` and `sampleSession`. The page includes the latter as a query parameter so an old sample
tab cannot write to another library after restart (409). The sample lives in its own temporary folder with its own library. It leaves the pointer
alone and blocks adding projects, folders and outside videos. Stop with Ctrl-C to remove everything in
the sample, including its renders and exports, then restart to set up your own library.
A forced kill can leave the temporary folder behind. Its name starts with `osad-sample-`.

**The first run**: with neither, or when the folder named has no `osad-data.json`, the server still starts and the page
asks where to keep the data: a path field (filled with `~/Movies/<the app's name>`, or with the folder that was named),
**Choose…** for the macOS folder picker, and **Create**. The folder may be new, empty, or a data folder the app made
before (that one is taken as it is; nothing in it is changed). It may not be inside the app's own folder or around it.
The page then goes straight on: the **New project** dialog opens whenever a data folder has no project, and
**Settings → Library folders** opens whenever the library has no folder, since nothing can be shown until it has one.
Adding a folder there scans it, and the first month with clips opens when the scan ends.
Until then, the picks panel, auto-pick and suggestion tools, Cull and Render stay hidden. Scan or adjust
the dates and they return as soon as the project has clips. If a date change moved the last clip out
of range, **Undo** brings it back and reopens the month. A month with only set-aside picks still opens.
If the last library folder is removed, **Open Settings** lets you reconnect it while your picks stay set aside.
Removing the last set-aside pick can empty the project. Press ⌘Z to put it back.
The months list includes a `setAside` count for months with such picks.
If the clips are outside the project dates, the page shows their dates and offers **Change the project’s dates**.
Use **Timeline** to adjust the first or last day. A date you type is saved when you press Enter or leave the field. In this case `GET /api/p/<id>/months` also returns
`libraryRange` with the first and last project days represented in the library (`start`, `end`) and clip `count`.

`POST /api/data` with `{"path"}` is what **Create** sends. It answers only while the server has no data folder (409
afterwards: a running server never changes from one data folder to another), makes the folder and its marker file,
starts the scan, and answers what `GET /api/projects` answers. It writes the pointer file so the next start finds the
folder, unless `OSAD_DATA` is set (then the environment chose for this run and the pointer file is left alone); if the
pointer file cannot be written the answer has a `warning` with the `--data` command to use next time. 400 with
`{error}`, a sentence the page shows, for a folder that is not empty, a file, a relative path, or the app's own folder.
Until there is a data folder only the page, `GET /api/projects` (which then has `dataFolder: null`, `looked`: the folder
that was named, if any, and `suggested`: the one the page offers), `POST /api/data`, `POST /api/sample` and `POST /api/choose-folder` answer;
everything else is 409.

**The app's name** is written once, `APP_NAME` in `app/osad/config.py`. The page's title and heading, the folder the
first-run screen offers (`~/Movies/<name>`) and `"app"` in `GET /api/projects` all come from it. A project's own name
is what its exports carry (the file's `title` tag) and what a new long-clip title starts as. Not named after the app,
and unchanged if the name changes: the `osad` in file formats, the `OSAD_*` variables, `osadav`, the pointer file's
folder and the browser's `localStorage` keys. Those come from the app's first name, OneSecondADay.

**Projects in the top bar**: the open project's name, under the title, is a menu. It lists the projects (pick one to
switch), then **New project…** (it starts empty and uses the same library; see the presets below) and
**Duplicate “name”…** (a copy with the same settings, picks, long clips, full video and music, to try something without
touching the original; renders are not copied, and rendering the copy reuses the segments already cut).

- **New project** starts from a preset. A preset only fills in fields; nothing records which one was used, and the
  project is an ordinary project afterwards. All three ask for a name and portrait or landscape.

  | Preset | Range | Label | Picks per day | New picks |
  |---|---|---|---|---|
  | A year | 1 Jan to 31 Dec of the year chosen | `{MMM}` | 1 | 1 s |
  | A trip | the two dates given | `{MMM} {d}` | none | 1 s |
  | Custom | the two dates given | one of the label presets | chosen | chosen |
- Switching, and opening a project just made, saves this tab's pending edits and loads the page again in the other
  project. Each browser tab stays in its own project (its id is in every request), so two tabs can have two projects open.
  If another tab saves this month first, the older tab stops saving and shows a warning. Read your change
  on screen and make a note of it if you want to repeat it. **Load latest version** drops this tab’s unsaved
  changes and undo history and opens the saved month. Do this before switching months or projects, rendering,
  or opening Full.
- Long clips and Full also stop on a conflict. Full saves the **long clips** separately from the **timeline and
  soundtrack**. A clip edited there is the same clip you see in Long. The warning names the document that changed.
  **Load latest version** discards this tab’s unsaved changes to that document and clears its undo history.
  If both changed, load each one. A split, its undo and its redo save both files together. If either changed in another tab,
  load both versions before trying the split again.
  You can return to Months and keep editing picks. Reopen the editor marked **Unsaved** to resolve the conflict
  before rendering from it, exporting or switching projects.
  After a canceled tab close, the editor checks for a late save before reporting a conflict.
- A project's folder name (its id) is made from the name it is created with (`Italy trip!` → `italy-trip`, then
  `italy-trip-2`) and never changes. Renaming (Settings → Timeline → Project name) changes only `name` in `project.json`.
- To remove the open project, close it in other tabs and choose **Delete project…** in its menu.
  Check the name and choose **Move to Trash**. This moves the entire folder, including backup edits,
  music copies, renders and exports. The originals, other projects and shared caches stay where they are.
  The sample is removed by stopping the server instead.
- Tabs in the same browser and profile can detect one another through Web Locks. Close other browsers too.
  A busy server refuses the move. A stale tab cannot recreate the old project. Its ID stays reserved
  by a small `.retired-<id>` file, so a new project of the same name gets a new folder.
- To recover, stop the server, put the folder back from Trash under its original name inside `projects/`
  and restart. If the volume has no usable Trash, the operation fails. There is no permanent-delete fallback.
  In `app/try`, the temporary data folder has its own stand-in Trash that goes away when the server stops.

`GET /api/p/<id>/trash` returns a confirmation with the project's name and a revision covering files in the
project. POST that answer to the same route to move it. A changed folder invalidates the confirmation (400).
A file in use can block the operation (409). Obtain a new confirmation after resolving the problem.

### Storage

**Settings → Storage** adds up file sizes across all valid projects. **Refresh** measures again.
**Clear previews** removes playback copies, filmstrips, stills, loops and converted videos. **Trimmed copies for rendering**
are the parts of your clips saved to speed up later renders. **Clear trimmed copies** removes those files. Choose **Cancel** to leave them alone, or **Clear now**. The next preview or render
takes longer. Keep the original clips connected to rebuild these files. Finished month and Long renders,
Full exports, edits, music, suggestions and originals stay in place. These figures omit sidecars and other
small caches. They are logical bytes, so the space the disk releases may differ.

`GET /api/storage` returns byte counts for `previews`, `segments`, `renders` and `exports`.
POST `{"kind":"previews"}` or `{"kind":"segments"}` to clear that cache and measure again.
An active scan, preview job, render, export or file transfer can block clearing (409). Let it finish and retry.
A disk error can leave the cache partly cleared. Refresh to check.

### Restoring earlier edits

In the Picks panel, Long clips or Full, click **History**. Months and Long clips show how many picks or clips
you had then and what restoring would change, such as length, start, framing or sound. **Same as now** has
no Restore button. Choose a different version and click **Restore…**. Cancel leaves the editor alone. Restore keeps a backup of the current file first.
Wait for Saved. Press ⌘Z to undo. The list holds up to 12 backups per file. Times are local to this Mac.
Each editor restores its own list. Restoring the Full timeline leaves the Long clips themselves as they are.
Clips already moved to a different month stay there. Missing source files cannot be recovered from an edit list.
If the file or backup changed, close the dialog, check the latest edits and reopen History.

`GET /api/p/<id>/history/<doc>` lists versions with IDs, times, summaries and a `same` flag for identical edits, the current revision
and a count of unreadable backups. Use a project month, `longclips` or `year` as the document.
POST `{revision,id}` to the same route to back up the current document and fetch the requested `doc`
(plus `setAside` and `pickedClips` for a month). A normal save with the same revision completes the restore.
Stale revisions return 409. A missing or changed backup returns 400.

**Month saves for API clients**. Read the top-level `revision` from `GET /api/p/<id>/month/<month>` or
`GET /api/p/<id>/edits/<month>`. Include it alongside `picks` in the JSON body of `PUT /api/p/<id>/edits/<month>`.
Keep the revision returned by each successful save. A mismatch returns HTTP 409 and leaves the file alone.
After a lost reply, POST the same body to `/api/p/<id>/edits/<month>/check` to compare without writing.
Only use its revision if `matched` is true. For older clients, omitting `revision` still allows an unconditional
save and can overwrite newer edits. Revisions are never written to the edit files.

**Long clips and Full for API clients**. The same rules apply to `/api/p/<id>/longclips` and `/api/p/<id>/year`.
For a split, include `pairedLong: {clips, revision}` in the Full submission and use both returned revisions.
The same pair works with `/check`. A conflict in either file rejects both changes.
Keep the top-level `revision` from each GET or successful save separately. Send it alongside `clips` for Long,
or alongside the fields of the returned `doc` for Full, for example `{...response.doc, revision: response.revision}`.
PUT and POST (including a tab’s closing beacon) both check it and return 409 on a mismatch. Both still accept
unconditional writes without it. POST the submitted body to the same URL with `/check` appended to verify a lost
reply without writing. A match also returns the usual editor data. Refreshing render status, scanning or adding
music files does not change a file’s revision. Restart the server and reload all tabs when upgrading so old tabs
cannot keep making unconditional writes.

**Routes**: what belongs to a project has its id in the URL (`/api/p/2026/months`, `/api/p/2026/edits/2026-01`,
`/p/2026/renders/2026-01.mp4`, `/api/p/2026/year`, `/api/p/2026/longclips`, ...); the server keeps no "current
project". `GET /api/projects` lists them, `GET`/`PUT /api/p/<id>/project` reads the project and changes
`{"name", "start", "end", "dayStartsAt", "picksPerDay", "video": {"show", "renderQuality", "aspect", "fitBackground",
"defaultFrames", "smoothLive", "label": {...}}}` (any subset; a label change names only what changes). The project's payload adds `video.labelKey` (changes when the label would
look different; it is in the label pictures' URLs) and `video.labelFont` (the face that really draws it).
`POST /api/projects` makes one: `{"name", "start", "end"}` an empty project, which may also say what it starts with
(`"picksPerDay"`, `"dayStartsAt"`, and `"video"` with `"aspect"`, `"defaultFrames"` and `"label"`, each valid exactly
when `PUT` would take it); `{"name", "from": "<id>"}` a copy of another (it takes the source's range and settings); `"id"` is optional and otherwise made from the name. It answers 201
with the project, 400 `{error}` when invalid, 404 when `from` is not a project. `POST /api/p/<id>/open` records the
project as the one a fresh browser opens (`lastProject`) and changes nothing else. A project id that is not a
project is 404, and so is a month that is not one of the project's months (malformed, or outside its range). Library
routes have no id: `/api/settings`, `/api/scan`, `/api/catalog`, `/api/overrides`, `/api/strip|frame|proxy/<clip>`,
`/api/proxies`. Titles and labels belong to `/api/p/<id>/title.png` and `/api/p/<id>/label.png`.

**Label** (Settings → Label, or `video.label` in `project.json`): the text in the corner of every one-second clip.

- What it reads is a pattern applied to each clip's project day: `{MMM}` Jan, `{MMMM}` January, `{M}` 1, `{d}` 14,
  `{dd}` 04, `{EEE}` Tue, `{EEEE}` Tuesday, `{yyyy}` 2026, `{yy}` 26, `{n}` the day's number within the project's range
  (from 1), with any other text around them. English only. The presets are patterns: Off (empty), `{MMM}` (what every
  project starts with), `{MMM} {d}`, `{MMMM} {d}`, `{d} {MMM}`, `{M}/{d}`, `{EEE} {MMM} {d}`, `Day {n}`.
- How it looks: `position` (`bottom-left`, `bottom-center`, `bottom-right`, `top-left`, `top-right`), `size` (40 to 600
  output pixels; 202 unless set), `color` (`#rrggbb`), `shadow`, `outline`, and `font`
  (`{"family", "style"}`, by the font's own names; only in `project.json` for now). A font that is not installed is
  replaced by Helvetica, then Arial, then Pillow's built-in face, and the Label tab says so.
- Only the server draws it (`media.label_png`): a transparent picture of the whole output frame, which the render
  overlays and the browser shows scaled (`GET /api/p/<id>/label.png?text=Jan&w=540`, the text drawn exactly as given; for a draft from the settings
  screen `&style={...}`, and `day=YYYY-MM-DD` instead of `text` for what the pattern reads that day). The browser holds
  no label position, size or margin, so preview and render cannot drift apart.
- The label's text and look are part of each cut's cache key. Changing the look or the pattern re-cuts what then reads
  or looks different (the whole project, usually); with a per-day pattern, correcting one clip's date re-cuts that clip.
  A cut with no label does not depend on the look.
- A long clip's label is any short text of its own, drawn in the same look; its title uses the same font.

**Range and day start** (Settings → Timeline, or `project.json`):

- A project runs from `start` to `end`, inclusive, at most 36 calendar months. Edit lists stay one file per calendar
  month; the range decides which months have a tab and which of their days exist. A range from Mar 15 to the next
  Mar 14 has thirteen tabs, "Mar 2026" ... "Mar 2027" (a tab says its year only when two share a name), and the first
  March shows the 15th to the 31st.
- **Picks per day** (`picksPerDay`, 0 to 20, 1 unless set): a month's target is the number of its days in the range
  times this. With None (0) the project has no target, and the month only says how many picks it has. The ring and the
  day strip do not follow it: a day is done as soon as it has one pick.
- **New picks are** (`video.defaultFrames`, 1 to 300 frames, 30 unless set): the length of a pick when it is made.
  Picks that exist keep their own length, and a pick saved without one is still one second. Neither setting is part of
  a cache key: changing them cuts and renders nothing again. ✦ Suggestions score one-second windows whatever this says.
- Changing the range deletes nothing. A pick whose clip is in a month of the project but on a day outside the range is
  set aside as `outside` (listed, not rendered, not counted) and is a normal pick again when the range covers it. The
  edit list of a month that left the range stays on disk and comes back with it.
- `dayStartsAt` (a whole hour, 0 to 11): a clip filmed before it belongs to the day before. With 4, a clip from 01:10
  on the 15th is shown, counted and labelled under the 14th, still with its real time on the card. The
  catalog keeps the wall clock and is shared; the project day is worked out per project, so the same clip can be in
  January in one project and February in another. Changing the hour moves the picks of the clips it re-dates to their
  new month, in that project only, together with the write of `project.json` (both or neither).
- A scan, an override or a new home time zone moves picks in **every** project at once, all or nothing.
  On restart the server rolls back interrupted changes from `.save-journal.json` before scanning. Leave this file in place.
  Only one server can edit a data folder. Another can list projects but returns 409 on other API calls until restarted.

## Source folders and the catalog

Clips do not need renaming. The app scans every folder in the library settings recursively, in place
(skipping dot-files and folders starting with `.`, `@` or `#`), and takes every video it finds. **↻ Scan** (or `R`)
runs a scan; one also runs when the server starts. Only new or changed files are probed, plus retries if a drive or ffprobe disappeared during a scan.
Scan lists files without readable picture dimensions among the failures. It retries incomplete probe replies next time.
A changed size or modification time increments the optional catalog `cacheVersion` so an older preview or cut cannot stand in for the replacement. A file replaced with the same size and timestamp cannot be distinguished by Scan.

- **Capture date**: the iPhone's `com.apple.quicktime.creationdate` as written (local time where it was filmed);
  else `creation_time` (UTC) converted to `homeTimezone`; else the file's modified time (marked
  `dateSource: "filetime"`, i.e. uncertain). If a timestamp falls outside the calendar in your home time zone, Scan tries the next date source.
- **Person**: an override if set, else `cameras[cameraKey]` from settings, else nobody (no badge).
- **Clip id** (the `source` in edit lists): the file's name, or the name plus a short hash when another clip already
  has it. It never changes; a moved file is matched by size + duration + capture timestamp and keeps its id.
  Copies count as one clip. This match can also group different files of equal size and duration when the capture
  time is absent or identical, even if one has been rotated. Clips whose file disappears are kept, marked `missing`, and hidden.
  A failed Forget leaves the catalog unchanged. Forgetting missing clips keeps their ids in `forgotten`, so no other file is ever given one of them.
- A clip whose month changes for any reason (an override, a new home time zone, a file-time-dated file that changed)
  takes its picks and its "removed" entry to that month's edit list. A scan asked for while one runs runs again after it.
- A video macOS cannot play (VP9 from Google Photos, most `.mkv`, `.webm` and `.avi` files) is read through a copy in
  `cache/converted/`: the same video repackaged when that is enough, which is quick and loses nothing, else encoded again as
  high-quality H.265. Your file is never changed and stays the clip's file. Sound that starts late gets silence before it, so it stays in step. **Clear previews** removes the copies; each is made
  again when it is needed. **Settings → Library folders → Convert videos macOS can't play** (`convertVideos`, on by default)
  switches this off. Clips already converted keep working.
- After a scan you start, a window lists the files that could not be added and why. Each has **Show in Finder**, **Ignore**
  and **Try again** (**Convert** when converting is switched off); **Try all again** / **Convert all** and **Ignore all**
  do it for the whole list. It opens after every such scan while a file is on the list. An ignored file is not reported until
  it changes. The scan at start-up only says so in its message. **Review…** in Settings → Library folders opens the same list.
- A file that access was refused to is tried again at every scan. A clip whose sound cannot be decoded is marked **NO SOUND**,
  and is silent in the video.
- Files whose names follow an older import convention (`YYYYMMDD_HHMMSS_WHO_...`) have the date, time and person in
  their name copied into `overrides` once, where the file's metadata disagrees (see `_legacy_overrides` in
  `app/osad/catalog.py` for the exceptions). Any other name is left alone.

API: `GET/PUT /api/settings` (partial PUT, 400 `{error}` when invalid; a new person sent without `id` gets one from
the name, e.g. `ZOE`, which never changes; deleting a person clears per-clip `who` overrides naming them), `POST/GET /api/scan`,
`GET /api/catalog` (cameras seen, clips and missing per folder, `missingOutside`, clips per person, `unreadable`: `{path, error, ignored, convertible}`),
`POST /api/rejected` (`{"action": "retry" | "ignore" | "reveal", "paths"}` for those files; `retry` starts a scan that may convert them),
`POST /api/overrides` (below), `POST /api/catalog/forget-missing` (`{}`, `{"folder"}` or `{"outside": true}` = only clips under no
current folder), `POST /api/choose-folder` (native macOS folder picker: `{"status": "ok", "path"}`, `"cancelled"`, `"busy"`,
`"unavailable"` off macOS, or `"error"`).

Edit list entry:

    {"id": "p_x1y2", "source": "20260105_174832_ANA_1920x1440_V.MOV",
     "in": 0.5, "inFrame": 15, "frames": 30,
     "crop": {"x": 0.5, "y": 0.5, "zoom": 1.0}, "order": 3, "note": ""}

`inFrame` is authoritative (frames at 30 fps from the clip start). `in` = inFrame/30 is
there for readability. `crop.x`/`crop.y` place the project-aspect window inside the free space
(0 = left/top, 0.5 = centred, 1 = right/bottom). `zoom` ≥ 1 shrinks the window.
`customOrder: true` means `order` is used; otherwise picks are sorted by filming time.
`gain` (optional, dB, −24…+24 in 0.1 steps) raises or lowers that pick's audio in the render; it is only
written when non-zero, so a pick without it plays at its original level. Boosts go through a limiter
(peaks ≤ −1 dBFS) so they cannot clip.
`"fit": "fit"` (optional) shows the whole frame, scaled to fit inside the video, instead of the crop (which is kept). The format is `osad-edit-list/2`; a `/1` file is the same without `fit` and loads unchanged.

## Pick suggestions (✦)
- Opt in per month with **✦ Show suggestions** in the bar above the clips. The month's clips (except removed ones) are analysed in the
  background, two at a time; the "✦ Analysing n/N" pill shows progress and ✦ markers appear as each clip finishes.
  A month of about 110 clips took about 2½ minutes. Once a month is opted in, new clips found by Rescan are analysed too.
- It then becomes a **✦ Suggestions** switch (next to "Show removed") that shows or hides the markers; the analysis is kept in `cache/suggest/`.
- Each suggestion is an exact start frame. It shows as a ✦ chip on the row under the filmstrip (placed by time, so it
  is the same in the zoomed contact sheet) and as a ✦ badge, with the exact time, on the tile that contains it.
  Hover for why it was chosen and the scores; click to preview that second with its suggested crop, then **+ Pick**.
- Live Photos: the suggestion starts at the key photo (the moment the shutter was pressed, read from the clip's
  metadata), cropped around the face(s) or the salient area.
- Other clips: `osadav suggest` runs Apple Vision on 5 frames per second (faces with head angle and capture quality,
  attention saliency, aesthetics), plus motion and audio level. `app/osad/suggest.py` scores every 1-second window from
  those features (face toward the camera weighs most, then aesthetics, sound, motion, steadiness) and keeps the
  best 1–3, at least 2 s apart. Scoring runs on each request, so weights can be changed without re-analysing.

### Auto-pick the days without a pick

**Auto-pick 6 days**, above the clips, says how many days have clips but no pick. Click it or press **D** to add the
best suggested second of each to your video. This opts the month into suggestions, and you can hide the ✦ markers and
still use it. If analysis is needed, a line shows how far it is. **Cancel** or **Esc** stops it before anything is added.
It also cancels queued work started just for this. A clip already being analysed can finish. Changing months or projects
during analysis abandons it. Analysis can continue. A pick you remove meanwhile is not filled in again.

Your own picks stay as they are, including days reserved by set-aside picks whose dates are known.
An auto-pick uses the suggested start and crop, even if you usually pick a different length. The highest overall
score wins. A Live Photo key moment counts as zero and ties follow filming order. Scores are relative to each
clip, so check the choices. Days with clips but nothing suitable are listed for you to pick yourself. Removed clips, failed
analysis, incomplete seconds, negative scores and moments flagged as mostly document-like are left out.

**Auto-picks are in your video at once.** They count in the ring and day strip and render like any pick, so reviewing them
is optional. Cull opens at the first new one, unless you started working on a clip during the analysis. **Auto** marks each
one you have not reviewed, there and in the pick list. The bar at the top of Cull, and at the foot of the clips in the
month, has what you can do with them all:

- **Keep all** accepts every one that is left.
- **Undo auto-pick** takes back what was just added. Once you have done something else, the button is **Remove 4 auto-picks**
  and removes the ones you have not kept or changed. If older ones are still waiting, it says **Undo the last 3**. Your own picks and the ones you kept stay. It works after a reload too.
- **Review**, in the month, opens Cull at the first one.

In Cull, under the player:

- **Keep** (**K**) accepts the auto-pick and goes to the next. On another pick the button is **Next auto-pick**.
- **Try another** (**S**) goes through the other suggestions of that day. It stays an auto-pick. **Only suggestion** means there is no other.
- **Cut this one** (**Delete** or **X**) drops the pick. **Enter** opens it for editing.

Changing the moment, framing, gain or length, or dragging the pick to another position, accepts it too. **Level all** and
**Reset** do not. **⌘Z** undoes each of these, a whole **Keep all** or **Remove** in one step. The month's confetti waits until no
auto-pick is left to review. If every day has a pick by then, the bar offers to render.

If the save fails, the auto-picks stay on screen, marked not saved, and the editor retries. If another tab saved the month,
load the latest edits and try again. If the dates changed, scan again.

The edit list stores `"draft": true` only while an auto-pick awaits review. Month and history responses can include
`setAsideDays` by source. Suggestion responses include project `days` by source and a `scores.utility` flag.
POST to the month's suggestion route with `on` true to retry failures. An optional `draftId` lets the same
requester cancel its own new opt-in with `on` false, unless another tab has since opted in.

## Day progress
- The day strip shows three states: dim = no footage (or every clip removed), outlined with a hollow dot = has
  footage but no pick yet, amber with a solid dot = picked. Hover a day for its counts.
- The ring in the top bar fills as days with footage get a pick ("6/26 days"). Click it, or press **N**, to jump to
  the next day with footage and no pick: it scrolls there and cues the day's first clip, at its ✦ suggestion when the
  month has suggestions. **⇧N** goes backwards. Both wrap around the month.
- When the last open day gets a pick, the ring turns green with a ✓ and there's a short confetti burst
  (skipped with Reduce Motion on). With auto-picks among them, it comes when the last is reviewed.
- The foot of the side panel is always on screen: the days done (click for the next day without a pick) and, while the top
  bar is scrolled out of sight, **Cull** and **Render**. Render turns amber once every day with footage has a pick.
- The top bar scrolls away with the page. Keep scrolling up (about 150 px without a pause) and it comes back wherever you
  are; scroll down and it goes. Jumps the app makes (N, a day, a pick) do not bring it.

## Culling center and audio levels
- **Cull** (`X`) opens the culling center. Every pick is shown as its first frame, cropped as it will render. The stills
  are cached in `cache/frames/`. The cards play their picks on a loop, from small files of just that pick
  (`GET /api/loop/<clip>`, cached in `cache/loops/`, about 0.3 MB a pick), made when a month is opened or the grid first needs them.
- **Play month** starts from the first pick every time, using the preview files without a render.
- Delete cuts the pick, ⌘Z undoes, and double-click or Enter opens the pick in the editor.
  Undoing a cut selects the restored pick and shows it in the player, including auto-picks. Redo returns to the pick you saw after the cut.
- The **Audio levels** panel above the cull grid charts each pick's loudness (RMS dBFS of exactly its segment in the
  source, measured by `GET /api/p/<id>/loudness/<month>`; silent picks are hatched). The orange tick is the level after gain,
  the dashed line the target. Click a bar to select that pick.
- **Level all** sets each pick's gain so it lands on the target (default: the median of the picks), boosting by at most
  +12 dB and never pushing the measured peak above −1 dBFS. **Reset** sets every gain back to 0. Both are one undo step.
- The current pick has a gain slider; `-` / `=` nudge it by 1 dB. Cards with a gain show a badge.
- The month player applies the gains (Web Audio, with a limiter), so you hear the levelling before rendering.

## Settings
- The gear in the top bar (or `,`) opens Settings. Everything saves as you change it, and the month behind updates.
  - **Library folders**: add a folder by path or with **Choose…** (macOS picker); remove one (its clips leave the timeline,
    files and picks are untouched). Either starts a scan, shown in place. Clips left in no folder can be forgotten.
  - **People**: add, rename, recolour, delete. Optional: with nobody set up, clips just have no badge.
  - **Cameras**: every camera the scan found, each mapped to a person or Nobody. Cameras with no clips left are dimmed.
  - **Timeline**: the project's name, its date range and day-start hour, which clips to show (automatic by shape, vertical only, horizontal only, all; `video.show` in `project.json`,
    so per project) and the home time zone.
  - **Rendering**: video quality, **High** (q80, default) or **Smaller files** (q75), `video.renderQuality` in the project's `project.json`.
    Changing it marks every month, long clip and export as changed; they render again at the new quality (about 10 s a month).
    **Behind a whole frame**: what fills the frame around a pick or long clip set to Whole frame, the same picture blurred
    (default) or black (`video.fitBackground`). Changing it renders those picks again and no others.
    **Smooth Live Photos** (`video.smoothLive`, off unless set): a Live Photo skips frames, and a render normally shows the
    frame before twice. On, the missing frames are made from the real ones on both sides, by macOS's own frame-rate
    converter; frames that are there stay as they are where they fall on the video's 30 fps beat (a clip filmed off that
    beat gets more made-up ones), and a gap longer than 0.1 s is still held. Only
    Live Photos: other clips, 24 fps ones too, are cut as always. It shows in renders and in the culling grid's loops, not in the
    preview or the month player. Changing it renders the picks and long clips from Live Photos again and no others.
  - **Preferences**: kept in this browser (`localStorage` key `osad.settings`). The ✦ Suggestions and Show removed
    switches above the clips are the same settings.
- Picks whose clip isn't available (folder removed, file missing or forgotten, a day outside the project's range) are kept in the edit list,
  in their place, and come back with their clip. They are not rendered, measured or counted (the render says how many it
  skipped). A line under the pick list says how many are set aside; click it to see each one and why, and remove it (⌘Z undoes).
- **Hover to skim** (on by default): moving the mouse across a clip's frames, or the thin bar under them, shows that
  moment in the preview, paused and muted, without changing anything. Leaving the frames and
  the bar puts the preview back as it was (resuming playback); resting in the thin gap between two frames keeps the moment. Click a frame or a ✦ suggestion to watch that second: it
  loops while the mouse stays where you clicked; move along the frames or the bar to skim again, and off them to go back
  to it. **+ Pick** and Enter pick the clicked second, not the skimmed one. After ▶ the clip is not skimmed until the
  mouse leaves it, so the whole clip plays on.

## Correcting dates, times and people (overrides)
- **Click a clip's time** (or its person badge, or the date line under the preview) to open its editor: date, time
  (with seconds) and person (From camera / Nobody / a person). The date is the day the clip counts for in this project
  (the column it is under); with a day start after midnight that can be the day before the clock's date, and the server
  works out the date it stores. It shows what the file says and where that came from
  (phone's local time, recorded UTC shown in the home time zone, or the file's modified date when the file has no
  capture date). **Reset to file's date** clears the date and time you set. Only the catalog changes, never the file.
- On the cards, **✎** after the time = date/time set by you; a dashed **DATE?** badge = the file has no capture date
  (the file's modified date is used) and you haven't set one; an underlined person badge = person set by you.
- Wait for a date change to save before picking, dragging a crop or changing a start frame. You can switch months while the change saves.
- A clip whose new date is in another month moves there, taking its picks and its "removed" entry with it (into
  that month's edit list; a month outside the project's range just isn't shown), in every project. Each change shows a
  toast with **Undo**, which puts back the previous overrides of exactly those clips (moving picks back too, in every
  project). One level; ⌘Z is only for the edit list.

## Selecting several clips
- **⌘-click** (or Ctrl-click) a clip, or tick the box in the margin left of it, to select it. With something selected,
  **⇧-click** adds the range from the last one in timeline order, and **Select day** (in each day's header) selects a whole
  day. Plain clicks keep previewing / picking as usual; **Esc** clears the selection.
- The bar at the bottom: **Remove** / **Restore** (one ⌘Z step), **Set day…** (each keeps its own time of day),
  **Shift time…** (± hours and minutes from each clip's current date and time, rolling over midnight), **Set person…**,
  **Reset date**, and ✕ to clear.

`POST /api/p/<id>/overrides` (what the editor uses), or `POST /api/overrides` (wall clock only):

    {"ids": ["IMG_1234.MOV"], "set": {"date": "2026-06-07", "time": "14:54:25", "who": "ANA"}, "clear": ["who"], "shift": -90}
    {"restore": {"IMG_1234.MOV": {"date": "2026-06-07"}}}   # set exactly these overrides (used by Undo)

Applied per clip as clear, then set, then shift (minutes, from the effective date+time); `who: null` = nobody. Any
override equal to the file's own value (or the camera's person) is dropped. The catalog and the affected edit lists change
together, in every project (all or nothing). Reply: `{"clips": [{id, overrides, date, time}], "previous": {id: overrides}, "moved":
[{project, id, from, to, picks, hidden}]}`; 400 `{error}` when invalid, 404 for an unknown clip.

On the project route, `set` may hold `"day": "2026-06-14"` instead of `date`: the day of that project the clips are to
belong to. The server turns it into each clip's wall-clock date from the clip's time (after `set.time`): with a 4 am
day start, a 01:10 clip set to the 14th is stored as the 15th. Each clip in the reply then has `day` as well. `date`,
`time`, `previous` and `restore` are always the wall clock, so Undo is the same request on either route.

## Long clips (trim, fades, title)
For a clip that runs longer than a second or two, such as a toast or a speech.
- **✂ Long clips** above the clips, next to Scan (or `L`), opens the editor. **+ Add a clip** lists every clip in the library (filter by
  length); the **✂** button on a clip in a month opens that clip there (its long clip if it already has one).
- The big picture is the project's output frame (9:16 or 16:9) exactly as it will render: drag it to reframe, scroll to zoom, or switch on
  **Whole frame** under Framing to show the clip uncropped over the project's fit background (`"fit": "fit"` in the document). Fades and the
  title show live while it plays, and the sound follows its volume and fades.
- Timeline: the filmstrip with the two orange trim handles, then one lane each for the picture (fade in, fade to black),
  the title and the sound. Drag a bar to move it and its right edge to change its length; click the filmstrip to move
  the playhead. **Kept part / Whole clip** switches what the timeline shows.
- At the playhead: **Start here** (`I`), **End here** (`O`), **Fade from here** (`F`), **Title here** (`T`).
- The panel on the right has the same things as numbers (seconds), plus title text, size, height and shadow, volume,
  and an optional label (any short text, drawn like the months' label). Number boxes apply on Enter or when you leave them. Everything saves as you change it. Closing the editor or opening Help ends a trim or crop drag. A drag counts as one undo step even if you pause midway. ⌘Z / ⇧⌘Z undo and redo.
  Picture fades and titles follow the displayed source frame, even when you seek between frame boundaries.
- **Fade to black** has a start and a length; the picture stays black after it, and if it is longer than what is left
  of the clip, the clip ends before full black. The sound is separate: it keeps playing under
  the black picture and has its own fade in and fade out.
- The **title** is white Helvetica Bold, centred, one or more lines, drawn over the faded picture so it stays white.
  The editor shows the very image the render uses (`GET /api/p/<id>/title.png`), so position and size match.
- **Render clip** writes `renders/clips/<id>.mp4` in exactly the months' format (2160×3840 or 3840×2160, 30 fps, H.265, AAC), so
  it can be joined to month renders without re-encoding. About 4 s of rendering per second of clip. Pressing Render again while one runs renders once more from the clip as it is then. The top bar says
  whether the file is up to date ("Rendered ✓") or the clip was changed since.

Entry in `edits/long-clips.json` (frames at 30 fps, all counted from the start of the *source* clip, so re-trimming
never shifts a fade or the title against the picture):

    {"id": "lc_x1y2", "name": "NYE toast", "source": "IMG_1234.MOV", "inFrame": 90, "frames": 1350,
     "crop": {"x": 0.5, "y": 0.5, "zoom": 1}, "gain": 0, "label": "",
     "fadeIn": 0, "fadeOut": {"start": 420, "frames": 900}, "audioFadeIn": 0, "audioFadeOut": 90,
     "title": {"text": "2026", "start": 360, "end": null, "fade": 45, "size": 240, "y": 0.335, "shadow": true}}

API: `GET/PUT /api/p/<id>/longclips` (the reply adds `info` per source clip and `renders` per long clip),
`GET /api/p/<id>/longclips/candidates?min=20`, `POST/GET /api/p/<id>/longclips/<clip>/render`, `GET /p/<id>/renders/clips/<clip>.mp4`,
`GET /api/p/<id>/title.png?text=&size=&y=&shadow=&w=`.

## Full video (join the months, add music, export)
The whole project as one video: a year, a trip, whatever its range is. (It was the "year video" when a project was
always a year; the code and the files still say `year`: `edits/year.json`, `/api/p/<id>/year`, `yearedit.js`.)

- **Full**, at the end of the month tabs (or `Y`), opens its editor. It works at any point: every month that
  has picks is in the video, months without picks are simply left out, and any month can be switched off.
- **Months**: each month shows its picks, its length and whether its render is up to date ("Rendered ✓", "Changed since its
  render", "Not rendered yet"). **Render** does one month, **Render N months** all that need it, and **Export** renders
  whatever is still out of date before joining. A month render writes `renders/<month>.json` next to the file, which is
  how the editor knows.
- **The order**: every block on the timeline's Video lane, month or clip, can be dragged. A line shows where it will go;
  let go and it plays there. Closing Full or opening Help ends a trim and cancels a pending block drag. Click a block to select it: `Delete` takes it out of the video, `Enter` (or a double click)
  opens it for editing, `[` and `]` move it one place earlier or later. A block dragged off the timeline is taken out.
  Until something is dragged the months play in calendar order; after that the order is kept in `year.json`
  (`sequence`), and a month that gets its first picks later goes after the month before it. **Back to calendar
  order** (shown while the months are out of it) sorts the months again; each clip stays behind the month it follows.
- **What the blocks show**: a month's block is a row of stills, each the first frame of the pick playing at that point;
  a clip's block is its filmstrip. Zoomed in until every pick has room, each pick is its own cell, as wide as it lasts,
  and a double click on one opens the month at that pick (`Enter` on a selected month opens it at the pick the playhead is
  on). A thin orange line along the bottom of a block says its render is behind.
- **Clips**: every long clip of the project, in the video or not. Drag one onto the Video lane to put it where it should
  play, or use **Add** (at the end) and **Take out**. **+ Add clip** takes a clip from the library.
- **Changing a clip here**: click a clip (its block or its card) and its controls show under the list of clips: name,
  trim, framing, picture fades, title, sound, label, the same ones as in the long clips editor, changing the same clip.
  Stepping across a cut shows the first frame of the next part. Closing Full ends any drag on the video or music lane.
  On the Video lane, drag an edge of its block to trim it (the preview shows the frame at that edge); `I` and `O`, or
  **Start here** / **End here**, trim it at the playhead. **Close-up** (`Enter`, or a double click) opens the long
  clips editor on it, for a large picture to drag when reframing and its fades and title on a timeline of their own;
  it comes back here.
- **Cut a clip in two**: `S` (or `⌘B`, or **Split here**) cuts the selected clip at the playhead. The part from there on
  becomes a clip of its own from the same source, playing right behind the first, so either half can be moved or taken
  out. The picture's fade in and the sound's fade in stay with the first half, the sound's fade out goes to the second;
  a fade to black or a title stays with the half it starts in, and a title that is showing at the cut goes on in the
  second half. One `⌘Z` undoes it.
- `⌘Z` here undoes clip changes and changes to the full video in the order they were made. Once the close-up has been
  opened, the clip changes made before that are undone there, not here.
- **A video from anywhere on the disk**: **Add a file…** (a file picker), or drop a video on the page (on the timeline to
  put it straight into the video). It stays where it is and is never changed (one macOS cannot play is converted to a copy in the cache, whatever the setting says). A web page is
  not told where a dropped file comes from, only its name and size, so the app looks for it: among the library's clips
  first, then with Spotlight. When neither finds it (Spotlight does not index every disk) it says so and offers the file
  picker. A video outside the library folders appears only here and in the long clips editor, never in a month, and is
  listed as "not in the library" when choosing a clip. If its folder is later added to the library, it is that same clip.
- **Soundtrack**: **+ Add music** (or drop MP3 / M4A / WAV files on the page) copies them into the project's `music/` folder
  (files put there by hand show up too). Tracks play one after another under the clips' own sound. Click a track to trim it
  (drag the orange handles on its waveform, type the seconds, or `I` / `O` at the playhead), set its volume and how long it
  **crossfades** into the next track. On the timeline, drag a track to move it against the one before (that changes the
  crossfade; the first track moves where the music starts) and drag its edges to trim. The music is yours to supply, and
  so are the rights to use it.
- **Mix**: music volume and clips' sound volume (both are always in the mix, behind a limiter), where the music starts, its
  fade in and its fade out. The music fades out with the video wherever it is by then.
- The preview plays the month renders in order with the soundtrack mixed live. A month that changed since its render plays
  its old file with a warning, even if you just left to edit that month and came back. A month without a render shows a slate. A clip needs no render to be seen: it plays from
  its preview file with its framing, fades, title, label and volume applied as it goes, so it always shows the clip as
  it is now. (The export still renders it.)
- **Export**: 720p, 1080p or 4K (short side 720, 1080 or 2160 pixels, in the project’s aspect) to `renders/full-<size>.mp4`
  (`full-4k.mp4`, `full-1080p.mp4`, `full-720p.mp4`: no year and no name, so renaming the project or moving its range
  never leaves a file behind). **Show in Finder**, under the finished export, selects the file there. Saved from the
  browser, an export is called after the project (`Italy trip 4K.mp4`) and a month's render `<project> <tab>.mp4`
  (`Italy trip Jun.mp4`); the files on disk keep their own names. An export from an earlier version of the app
  (`renders/<year>-year-<size>.mp4`) is renamed to the new name, with its sidecar, the first time the editor or an
  export looks for it, and stays up to date if it was. 4K copies the months'
  video as it is (only the sound is mixed, so it takes seconds); 1080p and 720p scale it down in one pass with the same hardware encoder and quality.
- **Layout**: *Vertical* puts the preview on the left as tall as the window with the tools on the right; *Landscape* puts
  the preview on top and the tools below. It is kept in this browser (`osad.yearLayout`).

Document, `edits/year.json` (seconds; see `app/osad/year.py`):

    {"skip": ["2026-03"], "longClips": [{"id": "lc_x1y2", "after": "end"}],
     "sequence": [{"month": "2026-01"}, {"clip": "lc_x1y2"}, {"month": "2026-02"}],
     "music": [{"id": "m_ab12", "file": "Song.mp3", "in": 4.0, "out": 183.5, "gain": 0, "xfade": 3.0}],
     "musicStart": 0, "musicFadeIn": 0, "musicFadeOut": 4, "musicGain": -8, "clipGain": 0, "resolution": 2160}

`sequence` is only there once something was dragged; without it the months play in calendar order with each long clip where
its `after` says (`start`, `end` or a month). With it, `skip` and `longClips` still say what is in the video and `sequence`
says where; what it does not list is placed (a month after the nearest earlier month, a clip by its `after`).

A video brought in from outside the library folders is an entry of `library/catalog.json` like any clip, with
`"outside": true`. `POST /api/videos/add` (`{"paths": [...]}`), `POST /api/videos/choose` (the macOS file picker, then
the same) and `POST /api/videos/find` (`{"files": [{"name", "size"}]}`: what a drop knows) catalogue such files and
answer with their clip ids.

API: `GET/PUT /api/p/<id>/year` (the reply adds every month's state, the play order, the music files and the exports),
`POST /api/p/<id>/year/render` (`{"what": "months" | "export", "resolution": 720 | 1080 | 2160}`; progress is `job` in `GET /api/p/<id>/year`),
`POST /api/p/<id>/year/music?name=` (body: the file), `GET /api/p/<id>/year/music/<file>`, `GET /api/p/<id>/year/peaks/<file>`, `GET /p/<id>/renders/year/<size>.mp4` (`4k`, `1080p`, `720p`), `POST /api/p/<id>/year/reveal/<size>` (shows that export in the Finder; 404 when there is none).

## Render from the command line

    app/render 2026-01
    app/render 2026-01 --edits other-list.json --out test-2026-01.mp4

Choose a new filename for `--out`. An explicit output never replaces an existing file.
Month renders and Full exports work with apostrophes and line breaks in the data folder name.
Without that flag the command updates the normal month render.

It renders into the project in `osad-data.json` (`lastProject`), or the only project if there is one (`--project ID` for another, `--data FOLDER` for another data folder).
`--jobs N` sets how many clips are cut at once (default 8, or the number of CPU cores if that is lower).

Output: 2160×3840 (portrait) or 3840×2160 (landscape), constant 30 fps, H.265/HEVC Main (Apple's hardware encoder, `hevc_videotoolbox -q:v 80` or `75` as chosen in
Settings → Rendering, `hvc1` tag), SDR BT.709 tags, AAC 256k 48 kHz stereo,
hard cuts, each clip's own audio (silence if it has none), and the project's label on every frame (none when it is off).
A pick is cropped to the frame, or, set to Whole frame, scaled to fit inside it over a blurred copy of itself or black.

## Tests

    app/check            # everything including Chrome, 3 min 33 s measured (allow about 10 s more to make the first test clips)
    app/check fast       # the quick subset: about 17 s
    app/check ui         # browser tests in Chrome (see CONTRIBUTING.md for setup and WebKit)
    app/try              # the editor itself on throwaway test clips, port 4420, to try a change by hand (docs/checking.md)
    app/check month -v   # one suite, every test listed (`--list` names the suites, `--keep` keeps the work folder)

Longer suites print a line about every 10% of their tests, and name a failing test at once.
It exits non-zero if anything fails and prints the failing tests. [CONTRIBUTING.md](../CONTRIBUTING.md) says which checks
suit which change; most need only their own tests and the fast suite. The tests assert what the app does today; a test that fails after a change means
the output changed, so either the change is wrong or the test's recorded value has to be updated on purpose.

- Nothing of yours is read or written: the tests generate their own clips with ffmpeg into the system temp folder and run
  the app against a temporary data folder (`OSAD_DATA`) holding one project, the year 2031. The HTTP tests start their own
  server on a spare port, never 4410. `tests/base.py` refuses to run against a data folder outside the tests' work folder.
- The synthetic clips describe themselves (`app/tests/fixtures.py`): every frame carries its frame number as a flat colour,
  its position as a zigzag brightness pattern, and each 1/30 s of sound is a tone that names it. So a render is checked
  by decoding it: which source frame each output frame is, where the crop sits (to a third of a pixel), where the label
  is, and the sound sample by sample. File bytes and sizes are never compared (the hardware encoder is not repeatable).
- Suites (`app/tests/test_<name>.py`, each in its own process and root): `logic` (crop geometry, edit lists, settings, capture-date
  rules, long-clip and year documents, `project.json` and finding the data folder, the fit rectangle and the filters that frame a cut, and the label engine: the default
  label byte for byte against the old drawing frozen in `tests/label_baseline.py`, the pattern table, positions, look,
  font fallback), `catalog` (scan, ids, moved / copied / deleted files, overrides and time zone moving
  picks, a picked clip shown whatever the project shows), `parity` (the browser's crop, fit-rectangle, fade and music-layout maths, cut out of `web/*.js` and run in node, against
  Python; and that the browser draws no label of its own, only the server's picture), `project` (three projects over one library: a range across New Year, partial months, picks set aside as outside
  the range and coming back, a 01:00 clip under a 4 am day start, changing the day start, a date set from the editor,
  one catalog change moving picks in every project or in none, undo, a duplicated project), `server` (the HTTP API, with one small render), `month`, `cache`, `longclips`, `year` (real renders; `month` also renders picks shown whole, once over each background, and measures the picture's rectangle from the zigzag, the black around it, and the blurred background's chroma, which is the frame's own code dimmed and is only right if nothing went through RGB).
- The suites use `unittest`. The optional `ui` suite uses Playwright for real mouse, keyboard, playback and render checks. Needs ffmpeg/ffprobe with libx264 and libx265 (to make the
  test clips), and node for the `parity` suite (skipped with a note when it is missing).
- Not covered: clean-aperture (Live Photo) files end to end (only the filter
  chain is checked), pick suggestions (`osadav suggest`, Vision), the native folder picker and Trash.

## Layout

    app/run.sh, app/render        launchers (app/check runs the tests; app/try starts the editor on test clips; app/common.zsh is what they share)
    app/osad/                     Python: config (the data folder, shared library and cache paths), project (project.json:
                                  the range, the video settings, its edits / renders / music folders; passed explicitly
                                  to everything), settings, catalog (folder scan, capture dates),
                                  convert (readable copies of videos macOS cannot play),
                                  library (clips + probe), media (geometry,
                                  strips, proxies, label), edits, versions, transaction, storage, sample, render,
                                  longclips, year, suggest, server, preflight (the start-up check)
    app/swift/osadav.swift        AVFoundation decoder (HDR→SDR, CFR 30) → app/bin/osadav
    app/web/                      index.html, styles.css and classic scripts (see CONTRIBUTING.md for the file map)
    app/tests/                    the harness (see "Tests")
    docs/ARCHITECTURE.md          how the pieces fit together
