"""The start-up check: is this a machine the app can run on, and is everything it needs installed?

    app/run.sh --check          one line per item, exit status 2 if any failed
    python -m osad.preflight    the same (--quiet: only the failures, which is what run.sh does before the server)

Looks at the machine and the tools only; no data folder is read or needed."""
from __future__ import annotations
import os, platform, shutil, subprocess, sys

from . import config as C

MIN_MACOS = (26, 0)
ENCODERS = ("hevc_videotoolbox", "libx264")   # renders and exports; proxies
FFMPEG_FIX = "install it with `brew install ffmpeg` (https://brew.sh), or set {var} to where it is"


def _apple_silicon() -> bool:
    """True on an Apple Silicon Mac, also for an Intel Python running under Rosetta."""
    if platform.machine() == "arm64":
        return True
    try:
        return subprocess.run(["sysctl", "-n", "hw.optional.arm64"], capture_output=True, text=True, timeout=10).stdout.strip() == "1"
    except (OSError, subprocess.SubprocessError):
        return False


def _version(s: str) -> tuple[int, ...]:
    return tuple(int(x) for x in s.split(".") if x.isdigit())


def encoders(ffmpeg: str) -> set[str]:
    """The encoders this ffmpeg was built with (`ffmpeg -encoders`: " V....D libx264   ..." per line)."""
    out = subprocess.run([ffmpeg, "-hide_banner", "-encoders"], capture_output=True, text=True, timeout=30).stdout
    return {f[1] for f in (line.split() for line in out.splitlines()) if len(f) >= 2 and len(f[0]) == 6 and f[0] != "------"}


def checks(ffmpeg: str | None = None, ffprobe: str | None = None, helper=None, system: str | None = None,
           macos: str | None = None, arm: bool | None = None) -> list[tuple[bool, str, str]]:
    """Every item as (ok, what was looked at and found, how to fix it when it is not ok). The arguments stand in for
    what the machine says (the tests use them)."""
    ffmpeg, ffprobe = ffmpeg or C.FFMPEG, ffprobe or C.FFPROBE
    helper = str(helper or C.OSADAV)
    system = system or sys.platform
    out = []
    mac = system == "darwin"
    arm = _apple_silicon() if arm is None and mac else bool(arm)
    out.append((mac and arm, "a Mac with Apple Silicon" if mac and arm else
                f"not a Mac with Apple Silicon ({'an Intel Mac' if mac else system})",
                "the app needs macOS on Apple Silicon: it reads clips with AVFoundation and encodes with the Mac's hardware encoder"))
    if mac:
        ver = macos if macos is not None else platform.mac_ver()[0]
        need = ".".join(str(n) for n in MIN_MACOS[:1])
        out.append((_version(ver) >= MIN_MACOS, f"macOS {ver or '(version unknown)'} ({need} or later is needed)",
                    f"update macOS to {need} or later"))
    found = {}
    for name, path, var in (("ffmpeg", ffmpeg, "OSAD_FFMPEG"), ("ffprobe", ffprobe, "OSAD_FFPROBE")):
        found[name] = shutil.which(path)
        out.append((bool(found[name]), f"{name}: {found[name]}" if found[name] else f"{name}: not found (looked for {path})",
                    FFMPEG_FIX.format(var=var)))
    if found["ffmpeg"]:
        try:
            have = encoders(found["ffmpeg"])
            missing = [e for e in ENCODERS if e not in have]
            out.append((not missing, f"ffmpeg encoders: {', '.join(ENCODERS)}" if not missing else
                        f"ffmpeg at {found['ffmpeg']} has no {' or '.join(missing)} encoder",
                        "use an ffmpeg built with VideoToolbox and x264; Homebrew's is: `brew install ffmpeg`"))
        except (OSError, subprocess.SubprocessError) as e:
            out.append((False, f"ffmpeg at {found['ffmpeg']} could not be run ({e})", FFMPEG_FIX.format(var="OSAD_FFMPEG")))
    ok = os.path.isfile(helper) and os.access(helper, os.X_OK)
    out.append((ok, f"helper: {helper}" if ok else f"helper: not built (looked for {helper})",
                "run app/run.sh, which builds it; that needs the Xcode command line tools: `xcode-select --install`"))
    return out


def main(argv: list[str]) -> int:
    quiet = "--quiet" in argv
    bad = 0
    for ok, what, fix in checks():
        bad += not ok
        if not ok:
            print(f"FAIL  {what}\n      To fix: {fix}", file=sys.stderr, flush=True)
        elif not quiet:
            print(f"ok    {what}", flush=True)
    if bad:
        print(f"{bad} start-up check{'s' if bad > 1 else ''} failed.", file=sys.stderr, flush=True)
    return 2 if bad else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
