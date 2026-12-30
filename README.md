# Kinospool

Kinospool is a Mac app for making one-second-a-day videos. Point it at your clips, pick a moment from each day, and it
cuts them together with date labels and music. It works for trips and other quick-cut videos too.

It runs locally in your browser. Nothing is uploaded, and it doesn't modify your clips.

Requires Apple Silicon and macOS 26 or later.

![Picking one second from a day, auto-picking the rest, and playing the finished month](docs/demo.gif)

## What it does

- **Pick** a moment from each day's filmstrips. Picks are one second by default and can be up to 10. Auto-pick fills the
  days you haven't done, and you can change or undo its picks. Optional suggestions (✦) use Apple's Vision framework to
  find faces and steady shots.
- **Frame** each pick by dragging and zooming a crop. To put a landscape clip in a portrait video, you can also show the
  whole frame over a blurred background.
- **Label** picks with their date, such as `Jan`, `Mar 14` or `Day 3`, or leave the label off.
- **Render** a month at a time. Changing one pick only re-cuts that pick.
- **Join** the months into a full video. This part is a timeline editor: reorder and trim, add longer clips with titles
  and fades, lay your own music underneath, then export at 4K, 1080p or 720p.

Each project covers a date range of up to 36 months. All projects share one library of clips.

## Install

You need [Homebrew](https://brew.sh) and Xcode or its Command Line Tools (`xcode-select --install`), with the macOS 26
SDK or newer. Then, in Terminal:

    brew install ffmpeg python
    eval "$(/opt/homebrew/bin/brew shellenv)"
    git clone https://github.com/dseidner/kinospool.git && cd kinospool
    python3 -m venv .venv && .venv/bin/python -m pip install -e .
    app/run.sh --check

`--check` tells you if anything is missing and how to fix it. When it passes, start the app:

    app/run.sh --open

This opens http://127.0.0.1:4410 in your browser; use Chrome or Safari. Leave Terminal open while you work, and press
`Ctrl-C` there to stop.

The first screen asks where to keep the app's data, then helps you create a project and add your clip folders. Choose a
disk with plenty of room for the data. Don't put it inside your clips folder, or the other way round.

New projects only show clips that match their shape, portrait or landscape. To see everything, choose
**Settings → Timeline → Which clips to show → All clips**.

Press `?` in the app for keyboard shortcuts. The [manual](docs/manual.md) covers everything else, including sample clips
for trying it out.

If files show "Permission denied", allow Terminal in **System Settings → Privacy & Security → Files and Folders**, then
scan again.

## Limits

- Tested only on macOS 27 so far.
- Reads `.mp4` and `.mov` directly. Videos macOS can't play, such as most `.mkv`, `.webm` and `.avi` files, are converted
  to a copy in the app's cache first, which takes time and disk space.
- Portrait (9:16) or landscape (16:9) only.
- Output is 30 fps SDR, H.265, up to 4K. HDR clips are converted to SDR.
- The interface and date labels are English only.

## Where your data lives

Your clips stay where they are. Everything the app makes, including your picks, settings, renders and copies of your
music, goes in the data folder you chose on the first run.

To free up space, stop the app and any renders, then delete `cache/` in that folder. It is rebuilt as needed. The manual
[lists every file](docs/manual.md#where-things-live).

## Contributing and support

This is a personal project. Issues and pull requests are welcome, but I may not get to them.

For a bug, open an issue with the output of `app/run.sh --check`, what you did and what happened, and any errors from
Terminal or the browser console. Remove personal paths first, and please don't attach your own footage. Report security
problems [privately](SECURITY.md).

[CONTRIBUTING.md](CONTRIBUTING.md) covers tests and code changes. See also the [architecture](docs/ARCHITECTURE.md) and
[changelog](CHANGELOG.md).

## Licence

[0BSD](LICENSE). Made by [dseidner](https://github.com/dseidner).
