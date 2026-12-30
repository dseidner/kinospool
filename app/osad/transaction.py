"""Undo an interrupted group of JSON replacements. Writers hold the catalog lock.

Publish an fsynced copy of the old bytes before replacing any file. Removing
the journal commits the change. Nested groups extend the same journal so a
settings update, catalog correction and resulting pick moves commit together.
"""
from __future__ import annotations
import base64, hashlib, json, os, re, tempfile
from contextlib import contextmanager
from pathlib import Path

from . import config as C

_ALLOWED = re.compile(
    r"library/(?:catalog|settings)\.json|projects/[a-z0-9][a-z0-9-]{0,39}/"
    r"(?:project|edits/(?:[0-9]{4}-(?:0[1-9]|1[0-2])|long-clips|year))\.json"
)
_active = None
_failed = False


def failed() -> bool:
    return _failed


def _journal() -> Path:
    return C.managed(C.DATA / ".save-journal.json")


def _target(name: str) -> Path:
    if not _ALLOWED.fullmatch(name):
        raise ValueError("Invalid file in save journal")
    return C.managed(C.DATA / name)


def _replace(path: Path, data: bytes) -> None:
    with tempfile.NamedTemporaryFile(dir=path.parent, prefix=".save-", delete=False) as f:
        tmp = Path(f.name)
        try:
            f.write(data)
            f.flush()
            os.fsync(f.fileno())
            os.replace(tmp, path)
        finally:
            tmp.unlink(missing_ok=True)


def _encode(entries: dict) -> bytes:
    checksum = hashlib.sha256(json.dumps(entries, sort_keys=True).encode()).hexdigest()
    return json.dumps({"before": entries, "sha256": checksum}).encode()


def recover() -> None:
    """At startup, before loading any state. A crash during recovery can be retried."""
    global _failed
    journal = _journal()
    if not journal.exists():
        return
    _failed = True
    # Validate the entire journal before applying any part of it.
    raw = journal.read_bytes()
    doc = json.loads(raw)
    entries = doc.get("before") if isinstance(doc, dict) else None
    if not isinstance(entries, dict) or not entries or _encode(entries) != raw:
        raise ValueError("Invalid save journal")
    old = {_target(name): None if data is None else base64.b64decode(data, validate=True)
           for name, data in entries.items()}
    for path, data in old.items():
        if data is None:
            path.unlink(missing_ok=True)
        elif not path.exists() or path.read_bytes() != data:
            _replace(path, data)
    journal.unlink()
    _failed = False


@contextmanager
def atomic(*paths: Path):
    global _active
    journal = _journal()
    outer = _active is None
    if outer:
        if journal.exists() or failed():
            raise OSError("An interrupted save needs recovery. Restart the editor.")
        _active = {}
    try:
        count = len(_active)
        for path in paths:
            name = str(path.relative_to(C.DATA))
            if name not in _active:
                _target(name)
                _active[name] = base64.b64encode(path.read_bytes()).decode() if path.exists() else None
        if count != len(_active):
            _replace(journal, _encode(_active))
        yield
        if outer and _active:
            journal.unlink()
    except BaseException:
        if outer:
            recover()
        raise
    finally:
        if outer:
            _active = None
