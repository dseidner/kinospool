"""Finding the command-line tools the app runs (ffmpeg, ffprobe). This module imports nothing of the app, so the tests'
fixture maker can use it without config.py (and with it the data folder) being loaded."""
from __future__ import annotations
import os, shutil

FALLBACK_DIRS = ("/opt/homebrew/bin", "/usr/local/bin")   # Homebrew on Apple Silicon, then on Intel


def find_tool(name: str, env_var: str, env=None, dirs=FALLBACK_DIRS) -> str:
    """Where a tool is: the path in env_var if that is set (used as given, found or not), else the one on PATH, else
    the one in the first of dirs that has it. When it is nowhere, the place it would be in dirs[0]: running it then
    fails naming that path, and the start-up check (preflight.py) says how to install it."""
    env = os.environ if env is None else env
    given = env.get(env_var)
    if isinstance(given, str) and given.strip():
        return os.path.expanduser(given.strip())
    if env.get("PATH"):
        found = shutil.which(name, path=env["PATH"])
        if found:
            return found
    for d in dirs:
        p = os.path.join(d, name)
        if os.path.isfile(p) and os.access(p, os.X_OK):
            return p
    return os.path.join(dirs[0], name)
