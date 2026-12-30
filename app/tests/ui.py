"""Shared setup and actions for browser tests. Only synthetic data under the runner's guard."""
import json
import shutil
import tempfile
import zipfile
from pathlib import Path

from playwright.sync_api import Error, expect, TimeoutError

from .browser_guard import WORK
from . import base as B, test_server as http
from osad import library, media

ROOT = B.C.DATA
TEMPLATE = WORK / "ui" / "prepared"


def prepare():
    B.copy_fixtures()
    B.setup_library("all")
    for month in (B.JAN, B.FEB, B.MAR):
        for clip in library.month_clips(B.PROJ, month):
            media.make_proxy(clip)
            media.ensure_strip(clip)
    ROOT.rename(TEMPLATE)


class UI(B.Case):
    first_run = False
    server_env = None
    new_browser = None

    def seed(self):
        """Optional per-test setup before the server starts."""

    def setUp(self):
        if ROOT.exists():
            shutil.rmtree(ROOT)
        shutil.rmtree(B.SOURCE)
        B.copy_fixtures()
        B.C.POINTER.unlink(missing_ok=True)
        if not self.first_run:
            shutil.copytree(TEMPLATE, ROOT)
        self.seed()
        self.log = ROOT.with_name("server.log")
        self.proc, self.url, self.stream = http.start_server(self.log, self.server_env, app="tests.ui_server:app")
        self.addCleanup(self.stop_server)
        self.console, self.errors = [], []
        if self.new_browser:
            self.browser = self.new_browser()
            self.addCleanup(self.browser.close)
        self.context = self.browser.new_context(service_workers="block", viewport={"width": 1440, "height": 900})
        self.addCleanup(self.context.close)
        self.context.route("**/*", self.route)
        self.context.route_web_socket("**/*", lambda ws: ws.close())
        self.context.on("console", self.message)
        self.context.on("weberror", lambda e: self.errors.append(str(e.error)))
        # Avoid repeated window captures in WebKit. See the WindowServer warning in CONTRIBUTING.
        self.trace_screens = self.browser.browser_type.name != "webkit"
        self.context.tracing.start(screenshots=self.trace_screens, snapshots=True)
        self.page = self.context.new_page()
        self.page.set_default_timeout(5000)
        self.addCleanup(self.finish)
        self.rows = self.page.locator("#pickList li[data-id]")
        if not self.first_run:
            http.wait_for(lambda: http.call("GET", "/api/scan", base=self.url)[1]["state"] == "done", "startup scan")
        self.page.goto(self.url)
        if not self.first_run:
            expect(self.page.locator("#days .day").first).to_be_visible()

    def route(self, route):
        if route.request.url.startswith((self.url + "/", "blob:" + self.url + "/")):
            route.continue_()
        else:
            self.errors.append("Unexpected network request " + route.request.url)
            route.abort()

    def expected_console_error(self, msg):
        return False

    def message(self, msg):
        self.console.append(f"{msg.type} {msg.text} {msg.location}")
        if msg.type == "error" and not self.expected_console_error(msg):
            self.errors.append(self.console[-1])

    def stop_server(self):
        if not self.stream.closed:
            http.stop_server(self.proc, self.stream)

    def doCleanups(self):
        # unittest resets success on entry to each cleanup, even after an assertion failed.
        self.failed = self._outcome is not None and not self._outcome.success
        return super().doCleanups()

    def finish(self):
        # Keep the last screen and trace until shutdown has drained outstanding requests.
        trace = self.log.with_name("trace.zip")
        trace.unlink(missing_ok=True)
        screen = getattr(self, "last_screen", None)
        if self.page.is_closed() and screen is None:
            self.errors.append("Page closed unexpectedly")
        if self.trace_screens and (self.failed or self.errors) and not self.page.is_closed():
            try:
                screen = self.page.screenshot()
            except Error as exc:
                self.errors.append(f"Screenshot failed: {exc}")
        try:
            self.context.tracing.stop(path=trace)
        except Error as exc:
            self.errors.append(f"Trace failed: {exc}")
        try:
            self.context.close()
        except Error as exc:
            self.errors.append(f"Context close failed: {exc}")
        self.stop_server()
        if "Traceback" in self.log.read_text():
            self.errors.append("Server traceback")
        if self.errors or self.failed:
            dest = Path(tempfile.mkdtemp(prefix=f"osad-{self._testMethodName}-"))
            shutil.copy(self.log, dest)
            (dest / "console.log").write_text("\n".join(self.console + self.errors))
            if screen is not None:
                (dest / "page.png").write_bytes(screen)
            if trace.exists():
                trace = trace.rename(dest / trace.name)
                # Chrome can still provide a frame for failures discovered after the tab closes.
                if screen is None and self.trace_screens:
                    with zipfile.ZipFile(trace) as archive:
                        frames = [n for n in archive.namelist() if n.endswith(".jpeg") and "screencast" in n]
                        if frames:
                            (dest / "page.jpeg").write_bytes(archive.read(frames[-1]))
            print("Failure artifacts:", dest, sorted(f.name for f in dest.iterdir()), flush=True)
        self.assertFalse(self.errors, "\n".join(self.errors))

    def card(self, name):
        return self.page.locator(f'#days .clip[data-name="{name}"]')

    def skim(self, name, second):
        tiles = self.card(name).locator(".strip:not(.loading) .tile")
        tiles.first.wait_for()
        times = tiles.evaluate_all("els => els.map(el => Number(el.dataset.t))")
        i = max(i for i, t in enumerate(times) if t <= second)
        end = times[i + 1] if i + 1 < len(times) else B.FXS[name]["duration"]
        tile = tiles.nth(i)
        tile.scroll_into_view_if_needed()
        rect = tile.bounding_box()
        x = rect["x"] + rect["width"] * (second - times[i]) / (end - times[i])
        self.page.mouse.move(round(x), rect["y"] + rect["height"] / 2)

    def cue(self, name="v_a.mov", second=1.4):
        self.skim(name, second)
        self.page.mouse.down()
        self.page.mouse.up()
        expect(self.page.locator("#previewBody")).to_have_attribute("data-mode", "cue")

    def pick(self):
        self.page.locator("#pickBtn").click()

    def wait_saved(self, selector, page=None):
        # Autosave often lands between two widely spaced Playwright assertion retries.
        # Watch the actual status on each frame, then check the same attribute as before.
        page = page or self.page
        page.wait_for_function("s => document.querySelector(s)?.dataset.state === 'saved'", arg=selector)
        expect(page.locator(selector)).to_have_attribute("data-state", "saved")

    def saved(self, month=B.JAN):
        self.wait_saved("#saveState")
        path = B.E.edits_path(B.PROJ, month)
        self.assertTrue(path.exists(), f"The editor reports Saved but {month} has no edit list")
        return json.loads(path.read_text())["picks"]

    def cancel_close(self):
        # Only Chrome captures the screen. In WebKit it could end the macOS session (see CONTRIBUTING).
        if self.trace_screens:
            self.last_screen = self.page.screenshot()
        try:
            with self.page.expect_event("dialog") as warning:
                self.page.close(run_before_unload=True)
        except Error as error:
            self.fail(f"Expected a warning before closing with unsaved changes: {error}")
        self.assertEqual(warning.value.type, "beforeunload", "The unsaved edit should stop the tab closing")
        warning.value.dismiss()

    @property
    def safari(self):
        return self.browser.browser_type.name == "webkit"

    def key(self, keys):
        if self.safari and keys in ("Tab", "Shift+Tab"):
            keys = "Alt+" + keys                 # as in Safari, a plain Tab goes to text fields only
        self.page.keyboard.press(keys)

    def scroll_up(self, px):
        self.page.mouse.move(2, 400)
        start = self.page.evaluate("window.scrollY")
        self.page.mouse.wheel(0, -px)
        try:
            self.page.wait_for_function("y => window.scrollY !== y", arg=start)
        except TimeoutError:
            self.fail(f"Wheel delta {-px} did not move the page from scrollY={start}")
