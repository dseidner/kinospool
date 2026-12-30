"""Eight little alpine postcards drawn locally for the first-run project."""

from math import sin
from pathlib import Path
import random
import subprocess

from PIL import Image, ImageDraw, ImageOps

from . import config as C

# Day, name, subject, sky, horizon, peaks, foothills, lake, shore.
_SCENES = (
    (1, "Balloon", "balloon", "#318dd1 #ffddb1 #8682ac #445887 #4bb6bd #123854"),
    (2, "Regatta", "boat", "#00a3bf #fff4c8 #73c3c2 #247885 #27c7b4 #07485a"),
    (2, "Cable car", "cable", "#fa7868 #ffdb8c #de7973 #9a4f73 #f9977a #492750"),
    (3, "Stargazing", "night", "#10133e #d87ca0 #664178 #402960 #473675 #170f39"),
    (4, "Crossing", "boat", "#6486bc #ffd7b2 #ad7893 #665f92 #528bb3 #242c5d"),
    (4, "First light", "balloon", "#d57892 #ffdc95 #d07672 #9f4264 #f39161 #431f43"),
    (5, "High pass", "cable", "#4ca3f0 #ccfafa #639bca #3b658e #418fba #132e50"),
    (6, "Meteor shower", "night", "#0e2042 #45dad4 #167393 #114874 #216489 #061633"),
)
_W, _H = 432, 768
_LIGHT = "#fff3cd"


def _landscape(index, subject, palette):
    sky, horizon, far, near, lake, shore = palette.split()
    rng = random.Random(index)
    gradient = Image.linear_gradient("L")
    image = Image.new("RGB", (_W, _H))
    image.paste(ImageOps.colorize(gradient, sky, horizon).resize((_W, 480)))
    image.paste(ImageOps.colorize(gradient, lake, shore).resize((_W, _H - 480)), (0, 480))
    d = ImageDraw.Draw(image)
    if subject == "night":
        for _ in range(190):
            d.circle((rng.randrange(_W), rng.randrange(340)), rng.choice((0.5, 1, 2)), _LIGHT)
        d.circle((330, 106), 36, _LIGHT)
    else:
        d.circle((326, 224), 79, _LIGHT)
        for _ in range(19):
            x, y = rng.randrange(-50, _W), rng.randrange(75, 285)
            d.ellipse((x, y, x + rng.randrange(40, 150), y + rng.randrange(2, 10)), horizon)
    # A ridge with snowy caps, wooded slopes and a fringe of firs on the near bank.
    for x in range(-50, _W + 80, 136):
        y = rng.randrange(267, 365)
        d.polygon((x - 190, 480, x - 55, y + 53, x, y, x + 130, 480), far)
        d.polygon(
            (x - 55, y + 53, x, y, x + 32, y + (480 - y) * 32 / 130, x, y + 24, x - 15, y + 47, x - 22, y + 34), horizon
        )
    for side in (-1, 1):
        x = 216 + side * 216
        d.polygon((x, rng.randrange(300, 390), x - side * 180, 448, x - side * 295, 480, x, 480), near)
        d.polygon((x, 663, 216, _H, x, _H), shore)
        for _ in range(32):
            u = rng.randrange(195)
            h = rng.randrange(15, 78) * (1 - u / 240)
            x = 216 + side * (216 - u)
            y = 667 + u * 0.49
            for k in range(4):
                a = h * (k + 3) / 17
                d.polygon((x, y - h + k * h / 5, x + a, y + (k - 3) * h / 5, x - a, y + (k - 3) * h / 5), shore)
    return image


def _frame(base, subject, t):
    image = base.copy()
    d = ImageDraw.Draw(image)
    ink, red = "#192a49", "#ec4136"
    for i in range(54):
        x, y = (i * 79 + 36 * t) % _W, 483 + (i * 51) % 172
        d.line((x, y, x + 12 + 11 * sin(i + 9 * t), y), _LIGHT, 1 + i % 2)
    if subject == "balloon":
        x, y = 92 + t * 133, 238 - t * 113
        d.rectangle((x - 10, y + 82, x + 10, y + 102), ink)
        for r, color in ((68, red), (46, _LIGHT), (24, red)):
            d.ellipse((x - r, y - 68, x + r, y + 56), color)
            d.polygon((x - r * 0.85, y + 26, x + r * 0.85, y + 26, x + r * 0.16, y + 83, x - r * 0.16, y + 83), color)
    elif subject == "boat":
        x, y = 103 + 220 * t, 588 + 4 * sin(11 * t)
        d.line((x, y, x, y - 186), ink, 4)
        d.polygon((x - 8, y - 13, x - 8, y - 173, x - 85, y - 13), _LIGHT)
        d.polygon((x + 6, y - 13, x + 6, y - 140, x + 67, y - 13), red)
        d.polygon((x - 77, y, x + 92, y, x + 72, y + 22, x - 57, y + 22), ink)
        d.line((x - 117, y + 23, x + 93, y + 23), _LIGHT, 3)
    elif subject == "cable":
        x, y = 78 + t * 270, 68 + t * 135
        d.line((0, 29, _W, 245), ink, 4)
        d.line((x, y, x, y + 69), ink, 7)
        d.rounded_rectangle((x - 66, y + 57, x + 66, y + 166), 24, red)
        for k in (-56, -18, 20):
            d.rounded_rectangle((x + k, y + 72, x + k + 35, y + 122), 6, ink)
        d.line((x - 66, y + 132, x + 66, y + 132), _LIGHT, 5)
    else:
        for i in range(4):
            x = 486 - (t * 750 + i * 145) % 640
            y = 10 + i * 39 + (486 - x) * 0.35
            d.polygon((x, y - 2, x + 96, y - 34, x, y + 2), _LIGHT)
            d.circle((x, y), 4, "white")
    return image


def generate(folder: Path) -> None:
    """Write to a new folder in the caller's temporary directory. No input media needed."""
    folder.mkdir()
    frames = 3 * C.FPS
    for index, (day, name, subject, palette) in enumerate(_SCENES):
        base = _landscape(index, subject, palette)
        stamp = f"2031-01-{day:02d}T12:{index * 7:02d}:00Z"
        cmd = [
            C.FFMPEG,
            "-v",
            "error",
            "-n",
            "-f",
            "rawvideo",
            "-pix_fmt",
            "rgb24",
            "-s",
            f"{_W}x{_H}",
            "-r",
            str(C.FPS),
            "-i",
            "-",
            "-c:v",
            "libx264",
            "-preset",
            "veryfast",
            "-pix_fmt",
            "yuv420p",
            "-metadata",
            f"creation_time={stamp}",
            str(folder / (name + ".mp4")),
        ]
        with subprocess.Popen(cmd, stdin=subprocess.PIPE) as proc:
            for i in range(frames):
                frame = _frame(base, subject, i / frames)
                proc.stdin.write((frame if index < 4 else ImageOps.mirror(frame)).tobytes())
            proc.stdin.close()
            if proc.wait():
                raise subprocess.CalledProcessError(proc.returncode, cmd)
