"""Space used by finished movies and the two caches that Settings can clear."""
import os
import re
import stat
from contextlib import ExitStack

from . import catalog as K
from . import config as C
from . import project as P

# Match what library.Clip.cache_stem and media write, including superseded versions.
_EXT = "|".join(re.escape(ext) for ext in sorted(K.VIDEO_EXTS))
_STEM = rf"(?:(?is:.+(?:{_EXT}))|clip-[0-9a-f]{{64}})\.-?[0-9]+(?:\.r[0-9]+)?"
_EXPORT = re.compile(r"(?:full|[0-9]{4}-year)-(?:720p|1080p|4k)\.mp4")


def _folders(kind):
    if kind == "segments":
        return [(C.SEGMENT_DIR, r"(?:lc_)?[0-9a-f]{20}\.mov")]
    if kind == "previews":
        return [(C.PROXY_DIR, _STEM + r"\.mp4"),
                (C.STRIP_DIR, _STEM + r"(?:\.dense)?\.jpg"),
                (C.FRAME_DIR, _STEM + r"\.f[0-9]+\.jpg"),
                (C.LOOP_DIR, _STEM + r"\.f[0-9]+n[0-9]+h[0-9]+(?:s2?)?\.mp4"),
                (C.CONVERTED_DIR, r"[0-9a-f]{20}\.mp4")]
    raise ValueError("Only previews and trimmed copies can be cleared.")


def _cache(kind, remove=False):
    """Open every folder first. Never recurse or use an absolute path to unlink a cache entry."""
    total = 0
    with ExitStack() as stack:
        opened = []
        for path, pattern in _folders(kind):
            fd = os.open(C.managed(path), os.O_DIRECTORY | os.O_NOFOLLOW)
            stack.callback(os.close, fd)
            opened.append((fd, re.compile(pattern)))
        for fd, pattern in opened:
            for name in os.listdir(fd):
                if not pattern.fullmatch(name):
                    continue
                try:
                    info = os.stat(name, dir_fd=fd, follow_symlinks=False)
                except FileNotFoundError:
                    continue
                if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
                    continue
                total += info.st_size
                if remove:
                    os.unlink(name, dir_fd=fd)
    return total


def clear(kind):
    """The caller excludes pending and running work for the duration of this operation."""
    _cache(kind, remove=True)


def usage():
    """Logical bytes of the managed files across all projects, without migrating old exports."""
    totals = {kind: _cache(kind) for kind in ("previews", "segments")}
    totals.update(renders=0, exports=0)
    for project in P.load_all():
        for folder in (project.renders_dir, project.clips_dir):
            if not C.managed(folder).is_dir():
                continue
            for path in folder.iterdir():
                if path.name.startswith(".") or path.suffix != ".mp4":
                    continue
                try:
                    info = path.lstat()
                except FileNotFoundError:
                    continue
                if stat.S_ISREG(info.st_mode):
                    export = folder == project.renders_dir and _EXPORT.fullmatch(path.name)
                    totals["exports" if export else "renders"] += info.st_size
    return totals
