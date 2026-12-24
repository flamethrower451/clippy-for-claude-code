"""The little pictures beside projects and chats in the list."""
import hashlib
import os
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont, ImageOps

HERE = Path(__file__).resolve().parent
OWN = HERE / "icons"  # copies of the ones you chose
NAMES = [f"{name}.{kind}" for name in ("icon", "logo", "app", "favicon") for kind in ("ico", "png")]
PLACES = ("", "assets", "public", "resources", "src", "images", "static")
COLOURS = ("#3f7fd6", "#c4553b", "#8a5cc2", "#c2831f", "#2a8f8f", "#b8477f", "#5b6f8a", "#7a7a2c")
GREEN = "#2fa84a"


def chosen(key):
    return OWN / (hashlib.sha1(key.encode("utf-8")).hexdigest()[:16] + ".png")


def fit(path, size):
    """Any picture as a small square; raises if it isn't one."""
    with Image.open(path) as im:
        if im.width * im.height > 60_000_000:
            raise ValueError("that picture is too big")
        im = im.convert("RGBA")
    seen = im.getchannel("A").point(lambda a: 255 if a > 16 else 0).getbbox()  # without the empty space around it
    im = im.crop(seen) if seen else im
    return ImageOps.pad(im, (size, size), Image.Resampling.LANCZOS, color=(0, 0, 0, 0))


def choose(key, path):
    OWN.mkdir(exist_ok=True)
    fit(path, 96).save(chosen(key))


def forget(key):
    chosen(key).unlink(missing_ok=True)


def found_in(folder):
    """An icon the project already has."""
    for place in PLACES:
        for name in NAMES:
            path = Path(folder, place, name)
            if path.is_file():
                return path
    return next(iter(sorted(Path(folder).glob("*.ico"))), None)


def tile(size, colour, sign, font="tahomabd.ttf"):
    k = 4
    im = Image.new("RGBA", (size * k, size * k))
    draw = ImageDraw.Draw(im)
    draw.rounded_rectangle((0, 0, size * k - 1, size * k - 1), size * k * 0.24, fill=colour)
    draw.text((size * k / 2, size * k / 2), sign, font=ImageFont.truetype(font, round(size * k * 0.68)), fill="white", anchor="mm")
    return im.resize((size, size), Image.Resampling.LANCZOS)


def dot(size, colour):
    """For chats: a green dot for the newest, nothing for the rest."""
    k = 4
    im = Image.new("RGBA", (size * k, size * k))
    if colour:
        edge = size * k * 0.22
        ImageDraw.Draw(im).ellipse((edge, edge, size * k - edge, size * k - edge), fill=colour)
    return im.resize((size, size), Image.Resampling.LANCZOS)


def project(key, name, folder, size):
    if key == "~":
        return tile(size, "#8d8f96", "\u2026")
    if key == "done":
        return tile(size, GREEN, "\u2713", "seguisym.ttf")
    try:
        path = chosen(key)
        path = path if path.exists() else found_in(folder) if folder and os.path.isdir(folder) else None
        if path:
            return fit(path, size)
    except (OSError, ValueError, Image.DecompressionBombError):
        pass  # not a picture after all
    letter = next((c for c in name if c.isalnum()), "?").upper()
    return tile(size, COLOURS[int(hashlib.sha1(key.encode("utf-8")).hexdigest(), 16) % len(COLOURS)], letter)
