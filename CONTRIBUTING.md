# Contributing

Thank you for wanting to improve it. A few rules keep it easy to change safely.

- **Match the check to the change.** All the checks you run must pass at the end.

  | Change | Run |
  |---|---|
  | Wording, comments, small styling | `app/check lint` and a look at the page |
  | A normal fix or feature | the tests for it (`app/check ui -k NAME`), `app/check fast` and `app/check lint` |
  | Rendering | also `app/check month cache longclips year` |
  | Saving, undo, startup, the test harness, or code many features share | everything: `app/check` and `app/check lint`, once at the end |
  | The end of a large batch, or a release | everything |

  When unsure whether code is shared, run everything. Say which checks you ran. The tests assert what the app does today: if one fails after your change, either the change
  is wrong or the recorded value is meant to change, and then the commit message says so.
- **What the harness guarantees.** It makes its own synthetic clips with ffmpeg (`app/tests/fixtures.py`: every frame
  carries its own frame number and position, every slice of sound a tone that names it) and runs the app against a
  temporary data folder on a spare port. It never reads or writes a real data folder or real footage, and
  `app/tests/base.py` refuses to run against a data folder outside its work folder. Keep it that way: tests and manual
  checks use synthetic clips, never anyone's real footage.
- **No new dependencies, and no build step for the browser code, without discussing it first.** The Python side uses
  the standard library plus Starlette, uvicorn and Pillow; the browser code in `app/web/` is plain JavaScript, HTML and
  CSS served as they are, with no bundler and no CDN.
- **Try interface changes in the running app** with `app/try`, which uses synthetic clips and a temporary data folder.
  [docs/checking.md](docs/checking.md) is the short guide. Say what you tried and what you could not.
- Add a test with every bug fix or new feature. Do not add tests for coverage alone.
- **One commit per logical change**, with a short message that says what changed.
- If your change is something a user or the HTTP API sees, update [docs/manual.md](docs/manual.md) in the same commit.

## Browser tests

From the repository root, with the usual Python environment and Google Chrome installed, run

    .venv/bin/python -m pip install -e '.[test]'
    app/check ui
    app/check ui -k test_undo_and_redo -v
    OSAD_UI_HEADED=1 app/check ui

**Save your work before running WebKit on macOS.** A Playwright WebKit run with trace screenshots crashed
WindowServer and logged the user out: macOS ran out of image surfaces while capturing windows. The suite no longer
captures anything in WebKit, and a full run with captures off left the number of surfaces steady. Use headless
Chrome for routine checks.

    .venv/bin/python -m playwright install webkit
    OSAD_UI_BROWSER=webkit app/check ui

Use installed Chrome for H.264. Chrome runs with audio output disabled so an absent sound device cannot
freeze playback. The tests check the media clock and mute state.
WebKit starts a separate browser per case to isolate video playback. It keeps trace snapshots and console
and server logs, and takes no screenshots, not even on failure. The render suites measure actual audio.
The suite is shared between three Chrome processes, each with its own work folder. `OSAD_UI_JOBS=1` runs one
case at a time, to tell a timing problem from a real one. `-k`, a visible window and WebKit always use one.
Playwright is optional. A plain `app/check` includes the suite and prints SKIPPED if the tool or browser
is missing. `app/check fast` omits it. Use `-k` with ui alone to match part of a module, class or test name.

On failure look in the printed folder for the screenshot (if available), console and server logs, and open the trace locally
with `.venv/bin/python -m playwright show-trace /path/to/trace.zip`.

Add cases in `app/tests/ui_*.py` by subclassing `UI` from `tests/ui.py`. Each case starts with January open
in a new context against its own server and a fresh copy of the prepared library. In `seed()`, use
`B.save_month` and `B.pick` or write temporary files before startup. Avoid changing process-wide settings
or catalog caches in the runner. Use clicks, keys and wheel input. Assert visible results and saved data,
wait for conditions, and reserve timed waits for checking that nothing happens within a named interval.
The test server blocks native dialogs and Finder. Keep network intercepts specific to the test origin.
Prove each new test fails for the intended reason by breaking that behavior in a throwaway copy.

## Lint and type checks

These tools are optional and run separately from the tests. With Node 24 and the usual Python environment,
run these commands from the repository root.

    .venv/bin/python -m pip install -e '.[lint]'
    npm ci --prefix app
    app/check lint

The command reports missing tools as SKIPPED and exits nonzero for findings. Ruff checks Python under
`app/osad` and `app/tests` with Pyflakes and Bugbear. It leaves exception chaining and explicit `zip`
length policies to the author. ESLint reads the classic scripts in HTML order as one scope and maps
diagnostics back to their source files. The same script refuses CSS `:has()` on an element that holds all the
clips, such as `body`: the browser then restyles the whole page at every change. TypeScript checks all
`web/*.js` with `checkJs` and writes nothing. Its non-strict mode allows untyped parameters and dynamic objects. Still run the browser tests
to catch initialization order problems and check what actually reaches the screen. Neither lint toolchain
is required to launch the editor.

## Finding browser code

`app/web/index.html` loads classic scripts in the order below. They share a global scope. A handler can
call a later function once loading is complete, but a top-level statement can only use its own script
and earlier scripts. Remember that a frame callback can run while another script is downloading.

| File | Start here for |
| --- | --- |
| `app.js` | Shared helpers, state, notifications |
| `settings.js` | Preferences and Settings sections |
| `edits.js` | Picks, history and saving |
| `months.js` | Month navigation, loading and scans |
| `library.js` | Cards, filmstrips, overrides and multi-select |
| `picks.js` | Refresh, pick list and ordering |
| `preview.js` | Playback, skimming, cropping, scrolling and panel controls |
| `cull.js` | Keyboard shortcuts, culling grid and month player |
| `levels.js` | Audio meters and gain |
| `render.js` | Proxy progress, month rendering and dialogs |
| `suggestions.js` | Day progress and suggestions |
| `drafts.js` | Auto-picks: filling days, reviewing and undoing |
| `projects.js` | Project menu, first run, keyboard registration and startup |
| `versions.js` | Backup list and undoable restores in each editor |
| `clipedit.js` | Long clips |
| `yearedit.js` | Full video, soundtrack and export |
