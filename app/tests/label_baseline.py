"""The month label exactly as it was drawn before the label engine, frozen
here: media.label_png with a project's default style must give this picture byte for byte ("Jan", and the rest).
Nothing in the app uses this."""
import threading
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

LABEL_FONT = ("/System/Library/Fonts/Helvetica.ttc", 1)
LABEL_SIZE, LABEL_X, LABEL_TRACK = 202, 62, -1


def label_png(month_label: str, size: tuple[int, int], out: Path) -> Path:
    font = ImageFont.truetype(LABEL_FONT[0], LABEL_SIZE, index=LABEL_FONT[1])
    im = Image.new("RGBA", size, (255, 255, 255, 0))
    mask = Image.new("L", size, 0)
    d = ImageDraw.Draw(mask)
    x = float(LABEL_X)
    for i, ch in enumerate(month_label):
        d.text((x, size[1] - 100), ch, font=font, fill=255, anchor="ls")
        adv = font.getlength(ch)
        if i + 1 < len(month_label):
            pair = month_label[i:i + 2]
            adv += font.getlength(pair) - font.getlength(ch) - font.getlength(month_label[i + 1])  # kerning
        x += adv + LABEL_TRACK
    im.putalpha(mask)
    tmp = out.with_name(f"{out.stem}.{threading.get_ident()}.tmp.png")
    im.save(tmp)
    tmp.replace(out)
    return out
