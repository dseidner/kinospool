"""Readable copies of the videos macOS cannot open as they are (cache/converted/<key>.mp4).

The source stays untouched and stays the clip's file. Where the app reads pictures or sound it uses Clip.file, which is
the copy for such a clip (its catalog entry says "converted", the key of the copy, made from
what is in the file: a moved file keeps its copy and a replaced one gets its own). The copy holds the same packets in an .mp4 when
that is enough (VP9 from Google Photos, H.264 in .mkv): quick and without loss. Else the video is encoded again. A copy
that was cleared with the previews is made again when it is needed."""
from __future__ import annotations
import hashlib, subprocess, threading
from contextlib import contextmanager
from pathlib import Path

from . import config as C

REPACK = {"h264", "hevc", "vp9", "av1", "prores", "mjpeg"}   # worth trying in an .mp4 without encoding again (not old MPEG-4: its frame times and pixel shape suffer)
_slots = threading.Semaphore(2)
_lock = threading.Lock()
_making: dict[str, threading.Lock] = {}
_active: list[str] = []


class ConvertError(RuntimeError):
    """retry: the reason may go away without the file changing (a full disk, a drive that was disconnected)."""
    def __init__(self, message: str, retry: bool = False):
        super().__init__(message)
        self.retry = retry


def path(k: str) -> Path:
    return C.CONVERTED_DIR / f"{k}.mp4"


def key(src: str) -> str:
    """Identifies what is in a file by its size and its first, middle and last 4 MB."""
    part = 4 << 20
    with open(src, "rb") as f:
        size = f.seek(0, 2)
        h = hashlib.sha1(str(size).encode())
        for at in sorted({0, max(0, size // 2 - part // 2), max(0, size - part)}):
            f.seek(at)
            h.update(f.read(part))
    return h.hexdigest()[:20]


def odd(v: dict) -> bool:
    """An odd width or height, which the raw frames between the helper and ffmpeg cannot have."""
    return bool((v.get("width") or 0) % 2 or (v.get("height") or 0) % 2)


def _plain(v: dict) -> bool:
    """Whole pictures of square pixels: what the app takes every video to be."""
    return not odd(v) and v.get("sample_aspect_ratio") in (None, "", "1:1", "0:1") \
        and v.get("field_order") in (None, "", "unknown", "progressive")


def active() -> list[str]:
    """The names of the files being converted now."""
    with _lock:
        return list(_active)


@contextmanager
def _shown(name: str):
    with _lock:
        _active.append(name)
    try:
        yield
    finally:
        with _lock:
            _active.remove(name)


def decodes(path) -> bool | None:
    """Can the helper decode this file's first frame? None when that could not be found out."""
    try:
        out = subprocess.run([str(C.OSADAV), "decode", str(path), "--frames", "1"], stdout=subprocess.DEVNULL,
                             stderr=subprocess.DEVNULL, timeout=60)
    except (OSError, subprocess.TimeoutExpired):
        return None
    return None if out.returncode < 0 else out.returncode == 0


def ensure(src: str, k: str) -> str:
    """The readable copy of src, made when it is not there. Two callers wait for the same one."""
    out = path(k)
    with _lock:
        lock = _making.setdefault(k, threading.Lock())
    with lock:
        if not out.exists():
            try:
                same = key(src) == k
            except OSError as e:
                raise ConvertError(f"The video could not be read: {C.os_error(e)}", retry=True) from e
            if not same:
                raise ConvertError("The file has changed. Scan again.", retry=True)
            with _slots, _shown(Path(src).name):
                _make(src, out)
    return str(out)


def _make(src: str, out: Path) -> None:
    from . import library as L   # library imports this module
    try:
        streams = L._probe(src).get("streams", [])
        vids = [s for s in streams if s.get("codec_type") == "video" and not (s.get("disposition") or {}).get("attached_pic")]
        if not vids:
            raise ConvertError("The video could not be read.", retry=not Path(src).is_file())
        v = max(vids, key=lambda s: (s.get("width") or 0) * (s.get("height") or 0))
        sound, _, _ = L._sound(src, streams)
    except (OSError, ValueError, subprocess.TimeoutExpired) as e:
        raise ConvertError(f"The video could not be read ({e}).", retry=True) from e
    ways = [_encoded(v)]
    if v.get("codec_name") in REPACK and _plain(v):
        ways.insert(0, ["-c:v", "copy", *(["-tag:v", "hvc1"] if v["codec_name"] == "hevc" else [])])
    tmp = C.assert_not_source(C.TMP_DIR / f"{out.stem}.{threading.get_ident()}.tmp.mp4")
    cmd = [C.FFMPEG, "-v", "error", "-nostdin", "-y", "-fflags", "+genpts", "-i", src, "-map", f"0:{v['index']}"]
    if sound is not None:
        # Renders count samples from the start, so silence fills what is missing before and between the sounds. ALAC loses nothing.
        cmd += ["-map", f"0:{sound}", "-af", "aresample=async=1:first_pts=0", "-c:a", "alac", "-sample_fmt", "s16p"]
    error = ""
    try:
        for way in ways:
            r = subprocess.run([*cmd, *way, "-map_metadata", "0", "-map_chapters", "-1", "-movflags", "+faststart", str(tmp)],
                               capture_output=True, text=True, errors="replace", timeout=6 * 3600)
            good = decodes(tmp) if r.returncode == 0 else False
            if r.returncode < 0 or good is None:
                raise ConvertError("The conversion was interrupted.", retry=True)
            if good:
                tmp.replace(C.managed(out))
                return
            error = (r.stderr.strip().splitlines() or ["the converted video did not open"])[-1][:200]
            if "No space left" in r.stderr:
                raise ConvertError("The disk is full, so there was no room to convert this video.", retry=True)
        raise ConvertError(f"The app could not convert this video ({error}).", retry=not Path(src).is_file())
    except (OSError, subprocess.TimeoutExpired) as e:
        raise ConvertError(f"The app could not convert this video ({e}).", retry=True) from e
    finally:
        tmp.unlink(missing_ok=True)


def _encoded(v: dict) -> list[str]:
    """H.265 from the hardware encoder at high quality, in the source's own frame times. Upright, with square pixels
    and an even size; interlaced pictures are made whole. More than 8 bits stay 10, so HDR stays HDR."""
    deep = any(n in (v.get("pix_fmt") or "") for n in ("p10", "p12", "p14", "p16", "p010", "p016"))
    return ["-vf", "yadif=deint=interlaced,scale=trunc(iw*sar/2)*2:trunc(ih/2)*2,setsar=1", "-fps_mode", "vfr",
            "-c:v", "hevc_videotoolbox", "-q:v", "80", "-profile:v", "main10" if deep else "main",
            "-pix_fmt", "p010le" if deep else "yuv420p", "-tag:v", "hvc1"]
