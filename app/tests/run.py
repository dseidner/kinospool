"""The regression harness's runner:  app/check [fast | SUITE ...] [-v] [--keep] [--list]

Every suite runs in its own Python process against its own temporary data folder (OSAD_DATA), with synthetic clips as
the source folder. Nothing in the repository outside app/ is read; nothing there is written.
Exit status 0 only when every test of every suite passed.
"""
from __future__ import annotations
import json, os, queue, signal, shutil, subprocess, sys, tempfile, threading, time, unittest
from pathlib import Path

APP = Path(__file__).resolve().parent.parent

# name, fixtures, in the fast subset, needs its own copy of the source folder, what it covers
SUITES = [
    ("logic", "tiny", True, False, "geometry, edit lists, settings, keys, long-clip and year documents, the label engine (no rendering)"),
    ("catalog", "tiny", True, True, "scan, capture dates, ids, moved files, overrides moving picks"),
    ("project", "tiny", True, False, "range across New Year, partial months, outside picks, day start, three projects moving together, undo"),
    ("parity", "tiny", True, False, "browser crop/fade/music maths (web/*.js, run in node) against Python; no label drawn in the browser"),
    ("server", "tiny", True, False, "the HTTP API on a spare port, including one small render"),
    ("month", "full", False, False, "month render: every frame, crops, format, sound, label positions, per-day labels, order, skipped picks"),
    ("cache", "full", False, False, "segment cache: what is reused and what is cut again"),
    ("longclips", "full", False, False, "long clips: trim, fades, title, sound fades, format"),
    ("ui", "full", False, True, "browser workflows (Playwright)"),
    ("year", "full", False, False, "the full video: order, music layout and mix, 4K and 720p export, exports under the old file names"),
]


PROGRESS_GAP = 3   # seconds at least between progress lines, so a short suite stays one line


class Result(unittest.TextTestResult):
    """Tell the parent after each test how far the suite is."""
    total = 0

    def startTest(self, test):
        self.problems = len(self.failures) + len(self.errors)
        super().startTest(test)

    def stopTest(self, test):
        super().stopTest(test)
        self.stream.writeln("PROGRESS " + json.dumps({
            "total": self.total, "test": test.id().rsplit(".", 1)[-1],
            "failed": len(self.failures) + len(self.errors) > self.problems}))
        self.stream.flush()


def follow(name: str, lines, show=print, clock=time.monotonic) -> dict[int, str]:
    """Report a suite's progress while it runs: failures at once, and a line about every 10%. lines are (process, line)
    from every process of the suite. Returns the rest of each one's output."""
    out, start = {}, clock()
    last, tenth, done, failed = start, 0, 0, 0
    for who, line in lines:
        if not line.startswith("PROGRESS "):
            out.setdefault(who, []).append(line)
            continue
        p, now = json.loads(line[9:]), clock()
        done += 1
        failed += p["failed"]
        if p["failed"]:
            show(f"{name:10s} FAILED {p['test']}")
        reached = done * 10 // p["total"] if p["total"] else 0
        if tenth < reached < 10 and now - last >= PROGRESS_GAP:
            last, tenth = now, reached
            show(f"{name:10s} {reached * 10:3d}%  {done}/{p['total']} tests  {now - start:.0f} s" + (f"  {failed} failed" if failed else ""))
    return {who: "".join(kept) for who, kept in out.items()}


def merged(procs):
    """(process number, line) from all of them, as the lines arrive."""
    lines = queue.SimpleQueue()

    def read(who, stream):
        for line in stream:
            lines.put((who, line))
        lines.put((who, None))
    for who, proc in enumerate(procs):
        threading.Thread(target=read, args=(who, proc.stdout), daemon=True).start()
    left = len(procs)
    while left:
        who, line = lines.get()
        if line is None:
            left -= 1
        else:
            yield who, line


def summary(outputs: list[str]) -> dict:
    """Add up what the processes of one suite report. One that crashed, or cases nobody ran, is a failure."""
    total = {"run": 0, "failed": 0, "skipped": []}
    expected = 0
    for out in outputs:
        found = [line for line in out.splitlines() if line.startswith("SUMMARY ")]
        one = json.loads(found[-1][8:]) if found else {"run": 0, "failed": 1, "skipped": [], "total": 0}   # did not even load
        total["run"] += one["run"]
        total["failed"] += one["failed"]
        total["skipped"] += [s for s in one["skipped"] if s not in total["skipped"]]
        expected = max(expected, one["total"])
    if len(outputs) > 1 and total["run"] and total["run"] + len(total["skipped"]) < expected and not total["failed"]:
        total["failed"] = 1
    return total


def ui_jobs(pattern: str) -> int:
    """Processes for the browser suite. A few chosen cases, a visible window and WebKit always get one."""
    if pattern or os.getenv("OSAD_UI_HEADED") or os.getenv("OSAD_UI_BROWSER", "chrome") != "chrome":
        return 1
    return max(1, int(os.getenv("OSAD_UI_JOBS") or 3))


def child(module: str, pattern: str = "") -> int:
    """Run one test module here and print a one-line JSON summary last."""
    # A first Ctrl-C asks unittest to stop after cleanup, including the detached HTTP server.
    unittest.installHandler()
    loader = unittest.TestLoader()
    if pattern:
        loader.testNamePatterns = ["*" + pattern + "*"]
    suite = loader.loadTestsFromName(module)
    Result.total = suite.countTestCases()
    res = unittest.TextTestRunner(stream=sys.stdout, verbosity=2, resultclass=Result).run(suite)
    bad = sorted({getattr(t, "test_case", t).id().split(".", 2)[-1] for t, _ in res.failures + res.errors})
    print("SUMMARY " + json.dumps({"total": res.total, "run": res.testsRun, "failed": len(bad),
                                   "skipped": [f"{t.id().split('.', 2)[-1]}: {why}" for t, why in res.skipped],
                                   "bad": bad}))
    return 0 if res.wasSuccessful() else 1


def main(argv: list[str]) -> int:
    if argv[:1] == ["--child"]:
        return child(*argv[1:])
    pattern = ""
    if "-k" in argv:
        i = argv.index("-k")
        if i + 1 >= len(argv) or not argv[i + 1] or argv[i + 1].startswith("-") or argv.count("-k") != 1:
            print("Usage: app/check ui -k NAME")
            return 2
        pattern = argv.pop(i + 1)
        argv.pop(i)
    flags = {a for a in argv if a.startswith("-")}
    names = [a for a in argv if not a.startswith("-")]
    if pattern and names != ["ui"]:
        print("Use -k only with app/check ui")
        return 2
    if "--list" in flags or "-h" in flags or "--help" in flags:
        print(__doc__)
        for n, _, fast, _, what in SUITES:
            print(f"  {n:10s} {'fast' if fast else 'full'}  {what}")
        return 0
    known = {s[0] for s in SUITES}
    bad = [n for n in names if n not in known and n != "fast"]
    if bad:
        print(f"unknown suite: {', '.join(bad)} (try --list)")
        return 2
    chosen = [s for s in SUITES if not names or s[0] in names or ("fast" in names and s[2])]
    verbose = "-v" in flags

    sys.path.insert(0, str(APP))
    from tests import fixtures as FX
    if not (APP / "bin" / "osadav").exists():
        print("app/bin/osadav is missing: run app/check (it builds it) rather than tests/run.py directly")
        return 2
    t0 = time.time()
    fx_dirs = {k: FX.ensure(k, lambda s: print("· " + s, flush=True)) for k in sorted({s[1] for s in chosen})}
    work = Path(os.path.realpath(tempfile.mkdtemp(prefix="osad-check-")))
    works = [work]     # the browser suite's other processes get one each
    totals = {"run": 0, "failed": 0, "skipped": []}
    failed_suites, omitted = [], []
    print(f"work folder: {work}", flush=True)
    try:
        for name, fx, _, copy, what in chosen:
            t = time.time()
            procs = []
            jobs = ui_jobs(pattern) if name == "ui" else 1
            try:
                for k in range(jobs):
                    if k == len(works):
                        works.append(Path(os.path.realpath(tempfile.mkdtemp(prefix="osad-check-"))))
                    w = works[k]
                    root = w / name / "root"
                    root.mkdir(parents=True)
                    env = {**os.environ, "OSAD_CHECK_WORK": str(w), "OSAD_DATA": str(root),
                           "OSAD_POINTER": str(w / name / "pointer" / "location.json"),   # never the real pointer file
                           "OSAD_CHECK_SOURCE": str(w / name / "src") if copy else str(fx_dirs[fx] / "clips"),
                           "OSAD_CHECK_FIXTURES": fx, "OSAD_CHECK_PART": f"{k}/{jobs}", "PYTHONDONTWRITEBYTECODE": "1"}
                    env.pop("OSAD_PORT", None)
                    env["no_proxy"] = "127.0.0.1,localhost,::1"
                    procs.append(subprocess.Popen(
                        [sys.executable, "-m", "tests.run", "--child", f"tests.test_{name}", pattern], cwd=APP, env=env,
                        stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, start_new_session=True))
                outputs = follow(name, merged(procs), lambda s: print(s, flush=True))
                for r in procs:
                    r.wait()
            except KeyboardInterrupt:
                # Each child owns a browser and a separate server process group.
                # Let its cleanup finish before removing its work folder. (merged's threads keep its output flowing.)
                for r in procs:
                    if r.poll() is None:
                        r.send_signal(signal.SIGINT)
                for r in procs:
                    r.wait()
                raise
            took = time.time() - t
            out = "\n".join(outputs.get(k, "") for k in range(jobs))
            summ = summary([outputs.get(k, "") for k in range(jobs)])
            if name == "ui" and "Error occurred in event listener" in out:
                summ["failed"] += 1
            ok = not any(r.returncode for r in procs) and not summ["failed"]
            if ok and summ["run"] == 0 and summ["skipped"]:
                omitted.append(name)
                print(f"{name:10s} SKIPPED  " + summ["skipped"][0].partition(": ")[2], flush=True)
                continue
            totals["run"] += summ["run"]
            totals["failed"] += summ["failed"]
            totals["skipped"] += [f"{name}: {s}" for s in summ["skipped"]]
            print(f"{name:10s} {'ok  ' if ok else 'FAIL'}  {summ['run']:3d} tests  {took:6.1f} s   {what}"
                  + (f"   [{len(summ['skipped'])} skipped]" if summ["skipped"] else ""), flush=True)
            if not ok:
                failed_suites.append(name)
            if verbose or not ok:
                print("-" * 100)
                print(out.rstrip())
                print("-" * 100)
    finally:
        if "--keep" in flags:
            print(f"kept: {', '.join(map(str, works))}")
        else:
            for w in works:
                shutil.rmtree(w, ignore_errors=True)
    for s in totals["skipped"]:
        print(f"skipped: {s}")
    if not totals["run"] and not failed_suites:
        return 0
    passed = totals["run"] - totals["failed"] - len(totals["skipped"])
    print(f"\n{'FAILED' if failed_suites else 'OK'}: {totals['run']} tests in {len(chosen) - len(omitted)} suites, {passed} passed, "
          f"{totals['failed']} failed, {len(totals['skipped'])} skipped, {time.time() - t0:.0f} s"
          + (f"   (SKIPPED suites: {', '.join(omitted)})" if omitted else "")
          + (f"   (failing: {', '.join(failed_suites)})" if failed_suites else ""))
    return 1 if failed_suites else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
