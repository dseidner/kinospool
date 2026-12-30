"""Optional browser suite. Individual cases get a clean context and server."""
import importlib
import os
from pathlib import Path
import unittest


def cases(suite):
    for test in suite:
        if isinstance(test, unittest.TestSuite):
            yield from cases(test)
        else:
            yield test


class BrowserSuite(unittest.TestSuite):
    def run(self, result, debug=False):
        try:
            from playwright.sync_api import sync_playwright, Error
        except ModuleNotFoundError:
            return self.skip(result, ".venv/bin/python -m pip install -e '.[test]'")
        from . import ui
        engine = os.getenv("OSAD_UI_BROWSER", "chrome")
        if engine not in {"chrome", "webkit"}:
            raise ValueError("OSAD_UI_BROWSER must be chrome or webkit")
        with sync_playwright() as pw:
            args = {"headless": not os.getenv("OSAD_UI_HEADED"), "handle_sigint": False}
            try:
                if engine == "webkit":
                    browser = pw.webkit.launch(**args)
                else:
                    # Without an audio device an unmuted preview can stall at its first frame.
                    browser = pw.chromium.launch(channel="chrome", args=["--disable-audio-output"], **args)
            except Error as exc:
                if "doesn't exist" in str(exc) or "not found" in str(exc):
                    return self.skip(result, f".venv/bin/python -m playwright install {engine}")
                raise
            with browser:
                ui.UI.browser = browser
                if engine == "webkit":
                    # Media loads could stall in later contexts after playing a render.
                    # Isolate WebKit processes as well as their browsing data.
                    def new_webkit():
                        if browser.is_connected():
                            return browser
                        return pw.webkit.launch(**args)

                    ui.UI.new_browser = staticmethod(new_webkit)
                ui.prepare()
                for file in sorted(Path(__file__).parent.glob("ui_*.py")):
                    if file.stem != "ui_server":
                        mod = importlib.import_module("." + file.stem, __package__)
                        self.addTests(self.loader.loadTestsFromModule(mod))
                result.total = self.countTestCases()   # known only now that the cases are loaded (run.py's progress lines)
                if not result.total:
                    raise ValueError("No UI tests matched")
                part, parts = map(int, os.getenv("OSAD_CHECK_PART", "0/1").split("/"))
                self._tests = list(cases(self))[part::parts]   # the other processes take the rest
                return super().run(result, debug)

    def skip(self, result, command):
        result.addSkip(unittest.FunctionTestCase(lambda: None), "Install with " + command)
        return result


def load_tests(loader, tests, pattern):
    suite = BrowserSuite()
    suite.loader = loader
    return suite
