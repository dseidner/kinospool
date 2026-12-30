# Kinospool

A Mac app, used in the browser, for making videos out of very short moments: one second from every day of a year, or
a quick-cut video of a trip or any other stretch of time, built one short pick at a time. You point it at the folders
where your clips already are, choose a moment from each day's clips, frame it and label it, and it renders each month
and joins them, with longer clips and your own music, into one finished video. Everything runs on your Mac: nothing is
uploaded, and your clips are only ever read, never changed or moved.

![Picking one second from a day, letting Auto-pick fill the other five, and playing the finished month. Recorded with the sample clips, waits shortened](docs/demo.gif)

You can try it without any footage of your own: it makes eight short sample clips. It needs a Mac with Apple Silicon and
macOS 26 or later. See [Install and first run](#install-and-first-run).

## What it does

1. **Pick.** Each day of a month shows its clips as filmstrips. Click a frame to preview the second from there, then
   **+ Pick** it. A pick is one second unless the project says otherwise (any length up to 10 s). Optional ✦
   suggestions, from Apple's Vision framework, point at faces, attention and steady moments. **Auto-pick**
   fills the days without a pick in one click; keep them all, change some, or take them back.
2. **Frame.** Drag and zoom a crop window over the clip to frame it for the video's shape, or show the whole frame
   over a blurred copy of itself (or black), which is how a landscape clip goes into a portrait video.
3. **Label.** A short text in a corner of every pick, made from its date: `Jan`, `Mar 14`, `Day 3`, or no label. The
   position, size, colour and pattern are per project.
4. **Render.** Each month becomes one video file; the render reuses whatever it has cut before, so changing one pick
   re-cuts only that pick.
5. **Join with music.** The full video joins the months in order, with longer clips (a toast, a speech) trimmed,
   faded and titled, over a soundtrack of your own tracks with crossfades, and exports it at 4K, 1080p or 720p.

The full video is also a timeline editor: drag months and clips into any order, trim a clip by dragging its edges or
at the playhead, cut it in two (`S`), change its framing, fades, title and sound in place, and trim and crossfade the
music tracks. `⌘Z` undoes all of it.

A project is a date range (up to 36 months) with its own settings: a year (one pick a day, a month label), a trip (no
daily target, a month-and-day label such as `Mar 14`), or anything in between. All projects share one library of clips.

You supply the music, and you are responsible for having the rights to use it.

## Limits

Stated plainly, so you know before you start:

- **macOS 26 or later on Apple Silicon only.** It reads clips with AVFoundation and encodes with the Mac's hardware encoder.
  So far it has been tested on macOS 27 only. It is built for 26 too, but nobody has run it there yet.
- **Clips your Mac can play.** `.mp4` and `.mov` files from phones and cameras work. Others, such as most `.mkv`, `.webm`
  and `.avi` files, need converting first. The scan lists the ones it can't use and says why.
- **30 fps.** Every clip, whatever its frame rate, is read as a constant 30 fps.
- **4K.** Months and long clips render at 2160×3840 (portrait, 9:16) or 3840×2160 (landscape, 16:9). The full video
  can also be exported at 1080p or 720p.
- **Portrait or landscape**, chosen per project. No square or other shapes.
- **8-bit SDR, BT.709.** HDR clips (an iPhone's HLG or Dolby Vision, for example) are converted to SDR.
- **H.265 (HEVC)** video with AAC stereo sound, in `.mp4`.
- **English** user interface, and English month and day names in the label.
- It runs as a local web server on `127.0.0.1` and is used from a browser on the same Mac. It is not meant to be
  reached from another machine.

## Requirements

- A Mac with Apple Silicon.
- macOS 26 or later.
- Xcode or Command Line Tools with the macOS 26 SDK or newer. Install with `xcode-select --install`.
  For an existing installation, update through Software Update or update Xcode and select it in Xcode Settings →
  Locations. Check with `xcrun --sdk macosx --show-sdk-version`. The first run compiles a small Swift helper.
- [Homebrew](https://brew.sh) and its ffmpeg (which has the VideoToolbox and x264 encoders the app needs):
  `brew install ffmpeg`
- Python 3.11 or later: `brew install python`. The one that comes with the command line tools is older.
- Chrome or Safari, which play the H.265 videos it makes. Disk space for the data folder: it keeps preview copies of your clips and the rendered videos.

## Install and first run

First check that Terminal finds the new Python. This should print 3.11 or later:

    eval "$(/opt/homebrew/bin/brew shellenv)" && python3 --version

Then, still in Terminal:

    git clone https://github.com/dseidner/kinospool.git && cd kinospool
    python3 -m venv .venv && .venv/bin/python -m pip install -e .
    app/run.sh --check

The second line makes a Python environment for the app inside the repository (`.venv`) and installs its three
packages into it (Starlette, uvicorn and Pillow, as listed in `pyproject.toml`). The launchers find `.venv` on their
own. If you skip it, or `python3` is too old, `app/run.sh` stops and prints the command that fixes it.

`app/run.sh --check` compiles the Swift helper (into `app/bin/osadav`) if it is not built yet, then prints one line per
item: the machine, the macOS version, ffmpeg, ffprobe, ffmpeg's encoders and the helper, each `ok` or `FAIL` with how
to fix it. It exits with status 2 if anything failed. Missing Python packages and missing or outdated build tools stop it before
that list with a separate message.

Then start it:

    app/run.sh --open

This runs the same check quietly, starts the server on http://127.0.0.1:4410 and opens that page in your browser
(without `--open`, open the address yourself). Leave the terminal open while you use the app; `Ctrl-C` stops it.
If a start-up check fails, the page also shows the problem whenever the server can start.
Another port: `OSAD_PORT=4411 app/run.sh`.

**Try it with sample clips** on the first screen makes eight short mountain scenes on your Mac.
You can also start on that screen any time with `app/try --first-run` at http://127.0.0.1:4420.
Click a frame in a strip to choose the start, press **+ Pick this second**, then **Render Jan**. One pick is enough.
Stop the server with Ctrl-C to remove the sample, its edits and its movies. Restart to use your own clips.

For your own project, the page walks you through three steps:

1. **Where to keep the data.** A path field, filled in with a folder under `~/Movies`, a **Choose…** button and
   **Create**. Pick a disk with room, and keep it apart from your clips: `~/Movies/Kinospool` beside `~/Movies/Clips`,
   say, not one inside the other (see "Where your data lives").
2. **A new project.** Choose a preset (A year, A trip, Custom), a name, and portrait or landscape.
   Choose dates that cover the clips you want.
3. **Library folders.** Add the folder (or folders) where your clips are. The app scans them, including subfolders,
   and opens the first month that has clips behind Settings. Press Escape to close Settings and start picking.

New projects initially show clips matching the project shape. To see both orientations, choose
**Settings → Timeline → Which clips to show → All clips**.

Pick a moment, frame it, press **Render** for a month, and open the **Full** tab (or press `Y`) to join the months, add
music and export. Press `?` in the app for the keyboard shortcuts. The [manual](docs/manual.md) describes every screen,
setting and file.

### If macOS blocks a folder

The first time the app opens Documents, Downloads, the Desktop or an external drive, macOS asks whether **Terminal** may
(or whichever app you started it from). If you said no, or files show "Permission denied", turn it on in **System
Settings → Privacy & Security → Files and Folders**, then scan again. If the data folder was blocked, restart the app.

## Where your data lives

- **Your clips** stay where they are. The app reads them and never writes, renames or moves them.
- **Everything the app writes** goes into one **data folder**, chosen on the first run: the library (the folders to
  scan, the catalog of clips found, people and cameras), one folder per project (its picks, settings, renders, exports
  and a copy of its music), and caches. The caches (`cache/` in the data folder) can be deleted after stopping the editor and all renders. They are
  made again when needed.
- **Where the data folder is** is remembered in `~/Library/Application Support/OneSecondADay/location.json`. To use
  another one for a single run: `app/run.sh --data FOLDER` (or `OSAD_DATA=FOLDER`).
- `OSAD` and `OneSecondADay`, in these names, come from the app's first name.
- The checkout also holds `.venv`, package metadata, Python bytecode and the built helper.

The manual's "Where things live" lists every file.

## Running the tests

    app/check          # every suite, about four minutes with Chrome, 3 min 33 s measured
    app/check fast     # the quick subset, about 17 seconds
    app/check ui       # optional browser suite
    app/check lint     # optional Ruff, ESLint and checkJs checks

The tests make their own synthetic clips with ffmpeg and run the app against a temporary data folder, so they never
read or write your data. They also need `node` for one suite (`parity`), which is skipped with a note when node is
missing. See [CONTRIBUTING.md](CONTRIBUTING.md) for the optional Playwright and lint setup and the
manual’s “Tests” section for what each suite covers.

## Reporting a problem

This is a personal project, shared as it is, with no promised support. Issues and pull requests are welcome, but they
may go unanswered.

Report security problems [privately](SECURITY.md). For other problems, open an issue on the repository
you got this from. Remove personal paths and metadata from anything you post. Include

- the output of `app/run.sh --check`,
- what you did, what you expected and what happened instead,
- anything printed in the terminal running `app/run.sh`, and for a problem in the page, errors from the browser's
  console.

Please do not attach your own footage. If a particular clip is the problem, describe it instead (camera or phone,
length, format, frame rate).

## More

- [docs/manual.md](docs/manual.md): the full manual, including the HTTP API and the file formats.
- [CONTRIBUTING.md](CONTRIBUTING.md): how to change the code.
- [Architecture](docs/ARCHITECTURE.md) and [changes](CHANGELOG.md).

## Licence

Made by [dseidner](https://github.com/dseidner). 0BSD (BSD Zero Clause): see [LICENSE](LICENSE).
