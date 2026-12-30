"""Check the runner's exact paths before importing config in either UI process."""
import os
from pathlib import Path
import tempfile

WORK = Path(os.environ["OSAD_CHECK_WORK"])
if WORK.parent != Path(tempfile.gettempdir()).resolve() or not WORK.name.startswith("osad-check-"):
    raise SystemExit("Browser tests require app/check's temporary work folder")

for key, relative in [("OSAD_DATA", "root"), ("OSAD_CHECK_SOURCE", "src"), ("OSAD_POINTER", "pointer/location.json")]:
    expected = WORK / "ui" / relative
    if Path(os.environ[key]) != expected or expected.resolve() != expected:
        raise SystemExit(f"Refusing unexpected {key} outside the browser test folder")
