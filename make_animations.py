"""Builds Clippy's extra animations out of the original sprites, into the sheets folder here.

The originals were 3D renders about 150 pixels wide, enlarged. Props are made the same way: modelled
as solid shapes, lit from the upper left like his eyes, rendered small with a little grain and a
muted palette, then enlarged. No outlines. Clippy himself is always the original art.
Needs numpy; Clippy only needs the finished sheets.
"""
import json
import math
import random
import sys
from functools import lru_cache
from multiprocessing import Pool
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw, ImageFilter

HERE = Path(__file__).resolve().parent
ORIGINALS, OUT = HERE / "art" / "sheets", HERE / "sheets"
N, LOW = 240, 150  # frame size, and the size props are rendered at before enlarging
CENTRE = (101, 112)
LIGHT = np.array([-0.48, -0.66, 0.58])
PAPER_YELLOW, CREAM, PORCELAIN = (226, 223, 160), (232, 226, 206), (206, 206, 222)
RED, NAVY, SHELL = (158, 52, 48), (74, 82, 140), (74, 74, 90)


def frames(name):
    with Image.open(ORIGINALS / f"clip ({name})_sheet.png") as sheet:
        sheet = sheet.convert("RGBA")
        return [sheet.crop((x, 0, x + N, N)) for x in range(0, sheet.width, N)]


def biggest_blob(mask):
    """Keep only the largest connected shape."""
    px, seen, best = mask.load(), set(), []
    for y in range(N):
        for x in range(N):
            if px[x, y] and (x, y) not in seen:
                seen.add((x, y))
                blob, todo = [], [(x, y)]
                while todo:
                    cx, cy = todo.pop()
                    blob.append((cx, cy))
                    for p in ((cx + dx, cy + dy) for dx in (-1, 0, 1) for dy in (-1, 0, 1)):
                        if 0 <= p[0] < N and 0 <= p[1] < N and p not in seen and px[p]:
                            seen.add(p)
                            todo.append(p)
                best = max(best, blob, key=len)
    out = Image.new("L", (N, N))
    for p in best:
        out.putpixel(p, 255)
    return out


PAPER = frames("cool")[50]
PAPER.putalpha(biggest_blob(PAPER.getchannel("A")))


def lift(frame):
    """(Clippy alone, the paper with his shadow) from a frame where he stands on it."""
    a, b = np.array(frame).astype(int), np.array(PAPER).astype(int)
    rgb = a[..., :3]
    changed = (b[..., 3] == 0) | (np.abs(rgb - b[..., :3]).sum(-1) > 20)
    wire = (rgb[..., 2] >= rgb[..., 0] - 6) | (rgb.max(-1) < 60)
    mask = Image.fromarray(((a[..., 3] > 0) & changed & wire).astype(np.uint8) * 255)
    solid = np.array(mask.filter(ImageFilter.MinFilter(3)).filter(ImageFilter.MaxFilter(5))) > 0
    dark = (rgb.max(-1) < 60) & (a[..., 3] > 0)  # keep thin eyebrows, lose specks along the paper's edge
    mask = biggest_blob(Image.fromarray((np.array(mask) > 0).astype(np.uint8) * (solid | dark) * np.uint8(255)))
    clip = Image.new("RGBA", (N, N))
    clip.paste(frame, (0, 0), mask)
    ground = frame.copy()
    ground.paste(PAPER, (0, 0), mask)
    return clip, ground


IDLE = frames("idle")
ARM = frames("point right")  # his wire's free end reaches out as an arm; 15 is fully out, 4 is half way


@lru_cache(None)
def lifted(kind, i):
    return lift({"idle": IDLE, "arm": ARM}[kind][i])


@lru_cache(None)
def hand(i):
    """Where the tip of his arm is in ARM[i]."""
    a = np.array(lifted("arm", i)[0].getchannel("A"))
    ys, xs = np.nonzero(a[95:135, 140:])
    if not len(xs):
        return None
    tip = xs.max()
    return 140 + int(tip), 95 + float(ys[xs >= tip - 5].mean())


@lru_cache(None)
def head(kind, i):
    """The top of his loop."""
    a = np.array(lifted(kind, i)[0].getchannel("A"))[:, 75:130]
    ys, xs = np.nonzero(a)
    return 75 + float(xs[ys <= ys.min() + 3].mean()), float(ys.min())


# ---------------------------------------------------------------- a very small 3D renderer
# Shapes are distance functions of points (x right, y down, z towards you), in sprite pixels.

def turn(p, x=0, y=0, z=0):
    """Points as seen by an object turned by these angles (degrees) about each axis."""
    for angle, (i, j) in ((z, (0, 1)), (x, (1, 2)), (y, (2, 0))):
        if angle:
            c, s = math.cos(math.radians(angle)), math.sin(math.radians(angle))
            p = p.copy()
            p[:, i], p[:, j] = c * p[:, i] + s * p[:, j], c * p[:, j] - s * p[:, i]
    return p


def box(p, w, h, d, r=1.0):
    q = np.abs(p) - np.array([w / 2 - r, h / 2 - r, d / 2 - r])
    return np.linalg.norm(np.maximum(q, 0), axis=1) + np.minimum(q.max(1), 0) - r


def drum(p, radius, height, r=1.0):
    """An upright cylinder; the radius may differ point by point."""
    q = np.stack([np.hypot(p[:, 0], p[:, 2]) - radius + r, np.abs(p[:, 1]) - height / 2 + r], 1)
    return np.linalg.norm(np.maximum(q, 0), axis=1) + np.minimum(q.max(1), 0) - r


def fuzz(p, size, amount):
    return amount * np.sin(p[:, 0] * size) * np.sin(p[:, 1] * size * 1.1 + 1) * np.sin(p[:, 2] * size * 0.9 + 2)


def render(shape, colour, at, reach, shine=0.25, grain=5.0, seed=1, size=1.0):
    """Draw `shape` centred on `at` as a full frame. `colour` gives each point its own colour."""
    if size != 1:  # further away
        near, paint = shape, colour
        shape, colour, reach = (lambda p: near(p / size) * size), (lambda p: paint(p / size)), max(6, reach * size)
    k, ss = N / LOW, 3
    x0, y0 = (max(0, int((at[i] - reach) / k)) for i in (0, 1))
    x1, y1 = (min(LOW, int((at[i] + reach) / k) + 1) for i in (0, 1))
    small = np.zeros((LOW, LOW, 4))
    if x1 <= x0 or y1 <= y0:
        return Image.new("RGBA", (N, N))
    xs = (np.arange(x0 * ss, x1 * ss) + 0.5) * k / ss - at[0]
    ys = (np.arange(y0 * ss, y1 * ss) + 0.5) * k / ss - at[1]
    gx, gy = np.meshgrid(xs, ys)
    p = np.stack([gx.ravel(), gy.ravel(), np.full(gx.size, float(reach))], 1)
    live, hit = np.arange(len(p)), np.zeros(len(p), bool)
    for _ in range(70):
        d = shape(p[live])
        p[live, 2] -= np.maximum(d, 0.02) * 0.85
        done = d < 0.06
        hit[live[done]] = True
        live = live[~done & (p[live, 2] > -reach)]
        if not len(live):
            break
    rgba = np.zeros((len(p), 4))
    if hit.any():
        q = p[hit]
        e = 0.35
        n = np.stack([shape(q + np.eye(3)[i] * e) - shape(q - np.eye(3)[i] * e) for i in range(3)], 1)
        n /= np.linalg.norm(n, axis=1, keepdims=True) + 1e-9
        light = LIGHT / np.linalg.norm(LIGHT)
        lit = np.clip((n @ light + 0.25) / 1.25, 0, 1)
        nook = np.clip(shape(q + n * 5) / 5, 0.25, 1) * 0.5 + 0.5  # darker in corners
        half = light + np.array([0, 0, 1])
        glint = np.clip(n @ (half / np.linalg.norm(half)), 0, 1) ** 22
        tint = colour(q) * (0.34 + 0.82 * lit)[:, None] * nook[:, None]
        tint += np.array([10, 10, 26]) * (1 - lit)[:, None]  # his bluish shade
        rgba[hit, :3] = tint + 255 * shine * glint[:, None]
        rgba[hit, 3] = 1
    rgba = rgba.reshape(len(ys), len(xs), 4)
    rgba[..., :3] *= rgba[..., 3:]
    rgba = rgba.reshape(len(ys) // ss, ss, len(xs) // ss, ss, 4).mean((1, 3))
    solid = np.maximum(rgba[..., 3:], 1e-6)
    noise = np.random.default_rng(seed).normal(0, grain, (LOW, LOW, 1))[y0:y1, x0:x1]
    rgb = np.clip(rgba[..., :3] / solid + noise, 0, 255)
    rgb = np.round(rgb / 7) * 7  # few colours, as in the originals
    small[y0:y1, x0:x1, :3], small[y0:y1, x0:x1, 3] = np.clip(rgb, 0, 255), rgba[..., 3] * 255
    im = Image.fromarray(small.astype(np.uint8), "RGBA").convert("RGBa")
    return im.resize((N, N), Image.Resampling.BICUBIC).convert("RGBA")


def plain(*rgb):
    return lambda p: np.tile(np.array(rgb, float), (len(p), 1))


# ---------------------------------------------------------------- props

@lru_cache(None)
def mug(x, y, tip, size=1.0):
    """A porcelain mug whose handle is at (x, y). Tipping it lifts its base towards you, as he drinks from the far side."""
    centre = np.array([-21.0, 1.0, 0.0])  # from the handle

    def local(p):
        return turn(p, z=tip * 0.12) - centre

    def pose(p):
        return turn(local(p), x=-24 + tip)

    def parts(p):
        q = pose(p)
        radius = 14.2 + q[:, 1] * -0.05
        cup = drum(q, radius, 31, 2.2)
        hole = drum(q - np.array([0, -11, 0]), radius - 2.6, 26, 0.5)
        coffee = drum(q - np.array([0, 2, 0]), 11.6, 20, 0.3)
        ring = q - np.array([15.0, 0.5, 0])
        ear = np.hypot(np.hypot(ring[:, 0] * 1.05, ring[:, 1] * 0.9) - 7.6, ring[:, 2]) - 2.3
        return np.minimum(np.maximum(cup, -hole), np.maximum(ear, -(drum(q, radius - 1.5, 40)))), coffee

    def colour(p):
        china, coffee = parts(p)
        q = pose(p)
        out = np.tile(np.array(PORCELAIN, float), (len(p), 1))
        band = (np.abs(q[:, 1] - 4) < 3.4) & (np.hypot(q[:, 0], q[:, 2]) > 12.5) & (q[:, 0] < 14.5)
        out[band] = NAVY
        out[coffee < china] = (84, 54, 36)
        return out

    return render(lambda p: np.minimum(*parts(p)), colour, (x, y), 48, shine=0.35, grain=3, size=size)


@lru_cache(None)
def laptop(x, y, size=1.0):
    """A chunky, glossy black laptop, seen from behind its screen."""
    def pose(p):
        return turn(p, y=-20, x=-13)

    def parts(p):
        q = pose(p)
        lid = box(q, 78, 48, 7, 3.2)
        step = box(q - np.array([0, -1, 3.2]), 60, 32, 2.0, 1)
        badge = drum(turn(q - np.array([0, -2, 4.4]), x=90), 5.2, 2, 0.8)
        base = box(turn(q - np.array([0, 26, -14]), x=-10), 84, 7, 40, 2.4)
        hinge = drum(turn(q - np.array([0, 24, -1]), z=90), 3.4, 62, 1)
        return np.minimum.reduce([lid, step, base, hinge]), badge

    def colour(p):
        shell, badge = parts(p)
        out = np.tile(np.array(SHELL, float), (len(p), 1))
        out[badge < shell] = (222, 122, 84)
        return out

    return render(lambda p: np.minimum(*parts(p)), colour, (x, y), 62, shine=0.5, grain=2.5, size=size)


@lru_cache(None)
def envelope(x, y, rx, ry, rz, flap, letter, size=1.0):
    """`flap`: 0 sealed to 1 open. `letter`: how far the page inside has come up, in pixels."""
    w, h = 54.0, 35.0

    def pose(p):
        return turn(p, x=rx, y=ry, z=rz)

    def wedge(q, height, z, thick=1.6):
        """A triangle hanging from the top edge, or standing on it for a negative height."""
        down = (q[:, 1] + h / 2) * np.sign(height)
        side = np.abs(q[:, 0]) - (w / 2 - 1) * (1 - down / abs(height))
        slope = math.hypot(1, (w / 2) / abs(height))
        return np.maximum.reduce([side / slope, -down, np.abs(q[:, 2] - z) - thick / 2])

    def parts(p):
        q = pose(p)
        body = box(q, w, h, 4.4, 1.2)
        far = np.full(len(p), 1e3)
        cover, seal, page = far, far, far
        if flap < 0.5:
            tall = 21 * (1 - 1.5 * flap)
            cover = wedge(q, tall, 2.6)
            if flap == 0:
                seal = np.linalg.norm((q - np.array([0, 3, 3.4])) * np.array([1, 1, 2.2]), axis=1) - 5
                seal *= 0.45
        else:
            cover = wedge(q, -21 * (2 * flap - 1) - 0.5, -1.6)
            mouth = wedge(q, 14, 1.8, 3.2)
            body = np.maximum(body, -mouth)
            page = box(q - np.array([0, 2 - letter, 0.1]), w - 8, h - 5, 1.2, 0.4)
        return body, cover, seal, page

    def colour(p):
        body, cover, seal, page = parts(p)
        q = pose(p)
        out = np.tile(np.array(CREAM, float), (len(p), 1))
        near = np.argmin(np.stack([body, cover, seal, page], 1), 1)
        seam = (near == 0) & (np.abs(np.abs(q[:, 0]) * 0.62 + 0 - (q[:, 1] - 1)) < 0.9) & (q[:, 1] > 2)
        out[seam] *= 0.8
        out[near == 1] *= 0.94
        out[near == 2] = RED
        line = q[:, 1] + letter
        ink = (near == 3) & (np.abs(line % 5.4 - 2.7) < 0.95) & (np.abs(q[:, 0] + 1) < 18 + 2 * np.sin(np.floor(line / 5.4) * 2.3))
        out[near == 3] = (240, 238, 226)
        out[ink] = (128, 130, 160)
        return out

    return render(lambda p: np.minimum.reduce(parts(p)), colour, (x, y), 58, shine=0.05, grain=3, size=size)


@lru_cache(None)
def party_hat(x, y, spin, size=1.0):
    """A cone rolled from his own yellow paper. (x, y) is where it sits on his loop."""
    def pose(p):
        return turn(p, z=spin, x=0)

    def parts(p):
        q = turn(pose(p) - np.array([0, -17, 0]), x=-12)
        t = np.clip((q[:, 1] + 21) / 42, 0, 1)
        cone = np.maximum((np.hypot(q[:, 0], q[:, 2]) - 17.5 * t - 0.6) * 0.9, np.abs(q[:, 1]) - 21)
        ball = np.linalg.norm(q - np.array([0, -22, 0]), axis=1) - 5 + fuzz(q, 1.5, 1.1)
        return cone, ball * 0.7

    def colour(p):
        cone, ball = parts(p)
        q = turn(pose(p) - np.array([0, -17, 0]), x=-12)
        out = np.tile(np.array(PAPER_YELLOW, float), (len(p), 1))
        wind = (q[:, 1] / 9 + np.arctan2(q[:, 2], q[:, 0]) / (2 * math.pi)) % 1.0
        out[wind < 0.36] = RED
        out[(wind > 0.6) & (wind < 0.72)] = NAVY
        out[ball < cone] = (214, 212, 226)
        return out

    return render(lambda p: np.minimum(*parts(p)), colour, (x, y), 50, shine=0.08, grain=5, size=size)


@lru_cache(None)
def santa_hat(x, y):
    path = [(0, -4, 15), (0, -11, 13.5), (2, -18, 11.5), (6, -24, 9.5), (12, -28, 7.6), (19, -28, 6), (25, -24, 4.8), (29, -18, 3.8)]

    def parts(p):
        felt = np.full(len(p), 1e3)
        for (ax, ay, ar), (bx, by, br) in zip(path, path[1:]):
            a, b = np.array([ax, ay, 0.0]), np.array([bx, by, 0.0])
            t = np.clip((p - a) @ (b - a) / ((b - a) @ (b - a)), 0, 1)
            felt = np.minimum(felt, np.linalg.norm(p - a - t[:, None] * (b - a), axis=1) - (ar + (br - ar) * t))
        felt = np.maximum(felt + fuzz(p, 0.5, 0.7), p[:, 1] - 1)
        r = turn(p, x=-14)
        trim = np.hypot(np.hypot(r[:, 0], r[:, 2]) - 14, r[:, 1]) - 5 + fuzz(p, 1.25, 1.2)
        ball = np.linalg.norm(p - np.array([31, -13, 0]), axis=1) - 6.4 + fuzz(p, 1.25, 1.2)
        return felt, np.minimum(trim, ball) * 0.7

    def colour(p):
        felt, fur = parts(p)
        out = np.tile(np.array((166, 40, 42), float), (len(p), 1))
        out[fur < felt] = (222, 220, 232)
        return out

    return render(lambda p: np.minimum(*parts(p)), colour, (x, y), 52, shine=0.04, grain=6)


def scrap(x, y, size, colour, rx, ry, rz):
    """A torn bit of paper."""
    return render(lambda p: box(turn(p, rx, ry, rz), size, size * 0.72, 1.6, 0.5), plain(*colour), (x, y), size, shine=0, grain=8,
                  seed=int(size * 10))


# ---------------------------------------------------------------- putting a frame together

def shadow(im, prop, dx=9, dy=5, strength=0.32):
    """Let a prop darken whatever is behind it, softly, down and to the right."""
    shade = Image.new("L", (N, N))
    shade.paste(prop.getchannel("A"), (dx, dy))
    shade = shade.filter(ImageFilter.GaussianBlur(4)).point(lambda a: round(a * strength))
    alpha = im.getchannel("A")
    im.paste((50, 50, 66, 255), (0, 0, N, N), shade)
    im.putalpha(alpha)


def put(im, prop, cast=True):
    if cast:
        shadow(im, prop)
    im.alpha_composite(prop)
    return im


def moved(im, dx=0, dy=0):
    out = Image.new("RGBA", (N, N))
    out.paste(im, (round(dx), round(dy)))
    return out


def ease(t):
    t = min(max(t, 0), 1)
    return t * t * (3 - 2 * t)


def steam(im, x, y, i, amount=1.0):
    """Two faint wisps, blended into whatever is behind them."""
    a = np.array(im).astype(float)
    yy, xx = np.mgrid[0:N, 0:N]
    rise = y - yy
    fade = np.clip(rise / 5, 0, 1) * np.clip((40 - rise) / 26, 0, 1)
    thick = np.zeros((N, N))
    for side, phase in ((-5, 0), (5, 2.2)):
        middle = x + side + (2 + rise * 0.1) * np.sin(rise / 6.5 - i * 0.42 + phase)
        width = 1.7 + np.maximum(rise, 0) * 0.075
        thick += np.exp(-((xx - middle) / width) ** 2)
    thick = np.clip(thick * fade * 0.62 * amount, 0, 0.75)
    thick = np.where(a[..., 3] > 0, thick, 0)[..., None]
    a[..., :3] = a[..., :3] * (1 - thick) + np.array([232, 232, 242]) * thick
    return Image.fromarray(a.astype(np.uint8), "RGBA")


def save(name, images):
    sheet = Image.new("RGBA", (N * len(images), N))
    for i, im in enumerate(images):
        im = im.copy()
        im.putalpha(im.getchannel("A").point(lambda a: 255 if a >= 128 else 0))
        sheet.paste(im, (i * N, 0))
    OUT.mkdir(exist_ok=True)
    sheet.save(OUT / f"clip ({name})_sheet.png", optimize=True)


def hook(im, i, prop):
    """Hang a prop on his arm, with the tip curling through it."""
    put(im, prop)
    x, y = hand(i)
    clip = lifted("arm", i)[0]
    finger = clip.crop((x - 7, 0, N, N))
    im.alpha_composite(finger, (x - 7, 0))
    return im


# ---------------------------------------------------------------- the animations

OUT_ARM = [(113, 170), (119.5, 165), (125, 155), (126.5, 140), (127, 122), (137, 113.5), (152, 113)]  # ARM[4], bottom to tip
SIP_ARM = [(113, 170), (119.5, 165), (129, 157), (139, 145), (143, 131), (137, 119), (121, 117)]  # bent back, hand in front of his face


@lru_cache(None)
def armless():
    """ARM[4] without the arm above its bend (and that arm's outline cleaned off the paper)."""
    near = Image.new("L", (N, N))
    near.paste(255, (118, 107, 165, 164))
    near.paste(0, (118, 107, 124, 118))  # his eye's edge
    clip = lifted("arm", 4)[0].getchannel("A").filter(ImageFilter.MaxFilter(5))
    gone = np.array(near) * (np.array(clip) > 0)
    # fill with paper, as shaded by his shadow as the paper around it
    a, b = np.array(ARM[4]).astype(float), np.array(PAPER).astype(float)
    known = ((np.array(clip) == 0) & (a[..., 3] > 0) & (b[..., 3] > 0)).astype(float)

    def soft(x):
        bell = np.exp(-(np.arange(-12, 13) / 4) ** 2 / 2)
        for axis in (0, 1):
            x = np.apply_along_axis(np.convolve, axis, x, bell / bell.sum(), "same")
        return x

    dim = soft(a[..., :3].sum(-1) * known) / np.maximum(soft(b[..., :3].sum(-1) * known), 1e-3)
    fill = np.dstack([np.clip(b[..., :3] * np.clip(dim, 0.4, 1.1)[..., None], 0, 255), a[..., 3]])
    return Image.fromarray(np.where(gone[..., None] > 0, fill, a).astype(np.uint8), "RGBA")


def wire(points, thick=3.3):
    """A piece of his wire along a smooth curve, lit from the upper left like the rest of him."""
    p = [np.array(q, float) for q in points]
    p = [2 * p[0] - p[1], *p, 2 * p[-1] - p[-2]]
    line = []
    for a, b, c, d in zip(p, p[1:], p[2:], p[3:]):
        for t in np.linspace(0, 1, 24, endpoint=False):
            line.append(0.5 * (2 * b + (c - a) * t + (2 * a - 5 * b + 4 * c - d) * t * t + (3 * b - a - 3 * c + d) * t ** 3))
    line = np.array(line)[24:]  # the first stretch only sets its direction
    yy, xx = np.mgrid[0:N, 0:N]
    away = np.stack([xx, yy], -1)[:, :, None] - line
    far = np.hypot(away[..., 0], away[..., 1])
    near = far.argmin(-1)
    side = np.take_along_axis(away, near[..., None, None], 2)[:, :, 0] / thick
    far = far.min(-1)
    up = np.sqrt(np.clip(1 - (side ** 2).sum(-1), 0, 1))
    light = np.clip(side[..., 0] * LIGHT[0] + side[..., 1] * LIGHT[1] + up * LIGHT[2], 0, 1)[..., None]
    grain = np.random.default_rng(3).normal(0, 4, (N, N, 1))
    rgb = np.array([98, 102, 134]) + light * np.array([84, 83, 74]) + grain
    out = np.dstack([np.clip(rgb, 0, 255), np.where(far <= thick, 255, 0)])
    return Image.fromarray(out.astype(np.uint8), "RGBA")


def sip(near, tip, t):
    """`near`: 0 the mug is held out, 1 it is in front of his face."""
    arm = [(a[0] + (b[0] - a[0]) * near, a[1] + (b[1] - a[1]) * near) for a, b in zip(OUT_ARM, SIP_ARM)]
    x, y = arm[-1]
    im = put(armless().copy(), wire(arm))
    x, y = round(x), round(y)
    put(im, mug(x - 1, y, tip))
    im.alpha_composite(wire(arm).crop((x - 5, 0, N, N)), (x - 5, 0))
    return steam(im, x - 22, y - 17, t, 1 - tip / 30) if tip < 30 else im


def make_coffee():
    """A long think: he reaches for a mug, brings it to his face, drinks, and puts it back."""
    reach = [0, 1, 2, 3, 4, 5, 6, 7, 8, 9, 15]
    out = [ARM[i].copy() for i in reach]
    for k in range(11):
        away, i = 1 - ease(k / 10), 15 + k % 3
        x, y = hand(i)
        out.append(put(ARM[i].copy(), mug(round(x - 1 + 34 * away), round(y - 74 * away), 0, round(1 - 0.92 * away, 3))))
    bring = []
    for i in (9, 8, 7, 6, 5):
        x, y = hand(i)
        bring.append((i, x, y))
    for i, x, y in bring:
        out.append(steam(hook(ARM[i].copy(), i, mug(x - 1, round(y), 0)), x - 22, y - 17, len(out)))
    up = [ease(k / 8) for k in range(9)]
    tips = [round(56 * ease(k / 6) / 4) * 4 for k in range(7)]
    drink = [(n, 0) for n in up] + [(1, 0)] * 3
    for _ in range(2):
        drink += [(1, a) for a in tips] + [(1, 56)] * 7 + [(1, a) for a in tips[::-1]] + [(1, 0)] * 5
    drink += [(n, 0) for n in up[::-1]] + [(0, 0)] * 4
    for near, tip in drink:
        out.append(sip(near, tip, len(out)))
    for i, x, y in bring[::-1]:
        out.append(steam(hook(ARM[i].copy(), i, mug(x - 1, round(y), 0)), x - 22, y - 17, len(out)))
    for k in range(11):
        away = ease(k / 10)
        x, y = hand(15)
        out.append(put(ARM[15].copy(), mug(round(x - 1 + 34 * away), round(y - 74 * away), 0, round(1 - 0.92 * away, 3))))
    out += [ARM[i].copy() for i in reach[::-1]]
    save("coffee", out)


def make_type():
    """Claude is writing back to you: he works at a laptop."""
    out, total = [], 62
    for i in range(total):
        away = 1 - ease(i / 9) if i < 10 else ease((i - total + 10) / 9) if i >= total - 10 else 0
        busy = away == 0
        bob = (0, 1, 1, 0, 0, 1, 0, 1)[i % 8] if busy else 0
        k = i % len(IDLE)
        clip, ground = lifted("idle", k)
        im = ground.copy()
        body = moved(clip, 0, bob)
        if busy:  # the screen lights him from below, flickering a little
            a = np.array(body).astype(float)
            glow = np.clip((np.arange(N) - 85) / 60, 0, 1)[:, None, None] * (0.24 + 0.05 * math.sin(i * 1.7))
            a[..., :3] = a[..., :3] * (1 - glow) + np.array([150, 200, 245]) * glow
            body = Image.fromarray(a.astype(np.uint8), "RGBA")
        im.alpha_composite(body)
        size = round(1 - 0.92 * away, 3)
        put(im, moved(laptop(round(108 + 100 * away), round(158 - 118 * away), size), dy=1 if busy and i % 5 == 0 else 0))
        out.append(im)
    save("type", out)


def make_mail():
    """There is a reply for you: a letter flies in, he catches it and it opens."""
    reach = [0, 1, 2, 3, 4, 5, 6, 7, 8, 9, 15]
    out = []

    def frame(i, *pose, off=(4, 0)):
        im = ARM[i].copy()
        x, y = hand(i)
        return put(im, envelope(round(x + off[0]), round(y + off[1]), *pose))

    for t in range(18):
        i = reach[min(t, 10)]
        im = ARM[i].copy()
        u = ease(t / 18)
        x, y = 182 + 18 * math.sin(u * math.pi * 2) + 26 * (1 - u), 24 + 89 * u
        out.append(put(im, envelope(round(x), round(y), round(70 * (1 - u) * math.cos(t / 2.2)), round(300 * (1 - u)),
                                    round(40 * (1 - u) * math.sin(t / 2.5)), 0, 0, round(0.1 + 0.9 * u, 3))))
    for t in range(6):
        out.append(frame(15 + t % 3, 0, 0, round(9 * math.sin(t * 1.4) * (1 - t / 6)), 0, 0))
    for i in (9, 8, 7, 7, 7, 7):
        out.append(frame(i, 0, 0, 0, 0, 0))
    for flap in (0.15, 0.3, 0.45, 0.65, 0.85, 1):
        out.append(frame(7, 0, 0, 0, flap, 0))
    out += [frame(7, 0, 0, 0, 1, round(24 * ease(k / 8))) for k in range(9)]
    out += [frame(7 + (k // 8) % 2, 0, 0, 0, 1, 24) for k in range(20)]
    out += [frame(7, 0, 0, 0, 1, round(24 * (1 - ease(k / 5)))) for k in range(6)]
    for i in (8, 9, 15):
        out.append(frame(i, 0, 0, 0, 0, 0))
    for t in range(8):
        u = ease(t / 7)
        x, y = hand(15)
        out.append(put(ARM[15].copy(), envelope(round(x + 4 + 34 * u), round(y - 84 * u), 0, round(150 * u), round(-25 * u), 0, 0, round(1 - 0.92 * u, 3))))
    out += [ARM[i].copy() for i in reach[::-1]]
    save("mail", out)


def party_pose(i):
    """(height, spin, squash) of his hops and somersault."""
    if 12 <= i < 15 or 29 <= i < 32:
        return 0.0, 0, 0.12
    if 15 <= i < 29:
        t = (i - 15) / 13
        return -50 * math.sin(math.pi * t), round(-360 * ease(t)) % 360, 0.0
    if 36 <= i < 56:
        return -11 * abs(math.sin(math.pi * (i - 36) / 5)), 0, 0.0
    return 0.0, 0, 0.0


def make_party():
    """Work was saved for good (a commit, a push, a pull request): hat on, somersault, paper scraps."""
    rng = random.Random(7)
    shades = [PAPER_YELLOW, PAPER_YELLOW, CREAM, RED, NAVY, (112, 140, 104)]
    bits = [(rng.uniform(18, 212), rng.uniform(-110, -4), rng.uniform(2.8, 4.6), rng.choice(shades), rng.uniform(5.5, 9),
             rng.randrange(360), rng.uniform(9, 22)) for _ in range(34)]
    clip, ground = lifted("idle", 0)
    blink = min(range(8, 18), key=lambda k: sum(
        1 for x in range(75, 126) for y in range(76, 104)
        if lifted("idle", k)[0].getpixel((x, y))[3] and max(lifted("idle", k)[0].getpixel((x, y))[:3]) < 60))
    hx, hy = head("idle", 0)
    out = []
    for i in range(70):
        y, spin, squash = party_pose(i)
        body = lifted("idle", blink)[0] if i in (30, 31, 32) else clip
        if squash:
            tall, wide = round(N * (1 - squash)), round(N * (1 + squash * 0.6))
            small = body.convert("RGBa").resize((wide, tall), Image.Resampling.BICUBIC).convert("RGBA")
            body = moved(small, CENTRE[0] * (1 - wide / N), 175 * squash)
        if spin:
            body = body.convert("RGBa").rotate(-spin, Image.Resampling.BICUBIC, center=CENTRE).convert("RGBA")
        body = moved(body, 0, y)
        airborne = y < -2
        im = (PAPER if airborne else ground).copy()
        if airborne:
            shadow(im, body, dx=16, dy=round(8 - y * 0.55), strength=0.34)
        im.alpha_composite(body)
        a = math.radians(spin)
        ox, oy = hx - CENTRE[0], hy + 9 - CENTRE[1]
        x1 = CENTRE[0] + ox * math.cos(a) - oy * math.sin(a)
        y1 = CENTRE[1] + ox * math.sin(a) + oy * math.cos(a) + y + squash * 130
        off = 1 - ease(i / 9) if i < 10 else ease((i - 58) / 7) if i >= 58 else 0
        if i < 65:
            im.alpha_composite(party_hat(round(x1 + 60 * off), round(y1 - 34 * off), round(spin + 200 * off), round(1 - 0.92 * off, 3)))
        for x, start, speed, shade, size, phase, whirl in bits:
            fall = start + (i - 13) * speed
            if i >= 13 and -6 < fall < 232:
                im.alpha_composite(scrap(round(x + 6 * math.sin(phase + i / 4)), round(fall), size, shade,
                                         phase + whirl * i, whirl * 1.4 * i, phase))
        out.append(im)
    save("party", out)


def make_santa():
    """How he stands around in December."""
    rng = random.Random(3)
    flakes = [(rng.uniform(12, 224), rng.randrange(66), rng.uniform(2.6, 4)) for _ in range(13)]
    out = []
    for i in range(66):
        k = i % len(IDLE)
        im = IDLE[k].copy()
        x, y = head("idle", k)
        im.alpha_composite(santa_hat(round(x), round(y + 6)))
        for fx, start, r in flakes:
            y = ((i + start) % 66) * 3.6
            at = round(fx + 5 * math.sin((i + start) * 2 * math.pi / 33)), round(y)
            im.alpha_composite(render(lambda p: np.linalg.norm(p, axis=1) - r, plain(224, 226, 240), at, 7, shine=0, grain=7))
        out.append(im)
    save("santa", out)


def make_hold():
    """Dragged about: he hangs on by his arm. One frame per angle, from -40 to 40 degrees."""
    clip, _ = lift(frames("point up")[14])
    a = np.array(clip.getchannel("A"))
    ys, xs = np.nonzero(a)
    top = int(ys.min())
    grip = float(xs[ys <= top + 2].mean()), float(top + 2)
    out = []
    for angle in range(-40, 41, 4):
        im = moved(PAPER, 4, 22).convert("RGBa").rotate(angle * 0.7, Image.Resampling.BICUBIC, center=grip).convert("RGBA")
        body = clip.convert("RGBa").rotate(angle, Image.Resampling.BICUBIC, center=grip).convert("RGBA")
        shadow(im, body, dx=10, dy=10, strength=0.3)
        im.alpha_composite(body)
        out.append(im)
    save("hold", out)
    print("grip at", grip)


# ---------------------------------------------------------------- December: the hat, on everything

def wire_map(im):
    """How wire-like each pixel is, at half size: his bluish greys, but not the yellow paper."""
    a = np.array(im).astype(float)
    r, b, alpha = a[..., 0], a[..., 2], a[..., 3]
    wire = (alpha > 127) & (b >= r - 4) & (a[..., :3].max(-1) > 60)
    return wire.reshape(120, 2, 120, 2).mean((1, 3))


@lru_cache(None)
def loop_patterns():
    """His loop at several angles and sizes, as patterns to look for: (angle, size, offset of the top, spectrum)."""
    clip, _ = lifted("idle", 0)
    hx, hy = head("idle", 0)
    part = Image.new("RGBA", (N, N))
    region = (72, int(hy) - 2, 132, int(hy) + 30)
    part.paste(clip.crop(region), region[:2])
    middle = hx, hy + 14
    part = moved(part, 120 - middle[0], 120 - middle[1])
    room = Image.new("L", (N, N))
    room.paste(255, (120 - 36, 120 - 24, 120 + 36, 120 + 14))
    out = []
    for size in (0.8, 0.9, 1.0, 1.15, 1.3, 1.5):
        for angle in range(-60, 61, 12):
            def pose(im):
                w = round(N * size)
                big = im.resize((w, w), Image.Resampling.BICUBIC)
                at = round(120 - 120 * size)
                sheet = Image.new(im.mode, (N, N))
                sheet.paste(big, (at, at))
                return sheet.rotate(-angle, Image.Resampling.BICUBIC, center=(120, 120))
            wire = wire_map(pose(part))
            near = np.array(pose(room)).astype(float).reshape(120, 2, 120, 2).mean((1, 3)) / 255
            pattern = wire / wire.sum() - 1.1 * near * (1 - wire) / (near * (1 - wire)).sum()
            out.append((angle, size, np.conj(np.fft.rfft2(np.fft.ifftshift(pattern)))))
    return out


def find_head(im, last=None):
    """(x, y of the loop's middle, angle, size) and how sure we are."""
    seen = np.fft.rfft2(wire_map(im))
    best = (-1.0, None)
    for angle, size, pattern in loop_patterns():
        score = np.fft.irfft2(seen * pattern, (120, 120))
        if last:  # prefer staying where he was
            yy, xx = np.mgrid[0:120, 0:120]
            score = score - 0.004 * np.minimum(np.hypot(xx - last[0] / 2, yy - last[1] / 2), 30) \
                - abs(angle - last[2]) * 0.002 - abs(size - last[3]) * 0.15
        at = np.unravel_index(score.argmax(), score.shape)
        if score[at] > best[0]:
            best = float(score[at]), (at[1] * 2 + 0.5, at[0] * 2 + 0.5, angle, size)
    return best


@lru_cache(None)
def tilted_hat(angle, size, flip=False):
    hat = santa_hat(120, 112)  # sitting on a loop whose middle is the centre of the frame
    if flip:
        hat = hat.transpose(Image.Transpose.FLIP_LEFT_RIGHT)
    w = round(N * size)
    big = hat.convert("RGBa").resize((w, w), Image.Resampling.BICUBIC).convert("RGBA")
    out = Image.new("RGBA", (N, N))
    at = round(120 - 120 * size)
    out.paste(big, (at, at))
    return out.convert("RGBa").rotate(-angle, Image.Resampling.BICUBIC, center=(120, 120)).convert("RGBA")


# Where he folds into something else: up to which frame to go by his loop, by his eyes, or leave the hat off.
FOLDS = {
    "check": [(2, "loop"), (30, "eyes"), (99, "loop")],
    "cool": [(4, "loop"), (99, "off")],
    "eyes": [(53, "loop"), (97, "off"), (999, "loop")],
    "office": [(4, "loop"), (64, "eyes"), (99, "loop")],
    "point down": [(4, "loop"), (25, "eyes"), (99, "loop")],
    "point up": [(2, "loop"), (27, "eyes"), (99, "loop")],
    "read": [(3, "loop"), (129, "eyes"), (999, "loop")],
    "showel": [(2, "loop"), (82, "eyes"), (99, "loop")],
    "sleep": [(100, "loop"), (140, "eyes"), (999, "loop")],
    "weird": [(0, "loop"), (41, "off"), (99, "loop")],
}


def find_eyes(im):
    """The point midway between his eyes: the big bright bluish-white patches."""
    a = np.array(im).astype(int)
    white = (a[..., 3] > 0) & (a[..., :3].min(-1) > 158) & (a[..., 2] >= a[..., 0] + 2)
    left = Image.fromarray(white.astype(np.uint8) * 255).filter(ImageFilter.MinFilter(3)).filter(ImageFilter.MaxFilter(5))
    spots = []
    for _ in range(2):
        if left.getbbox() is None:
            break
        blob = biggest_blob(left)
        ys, xs = np.nonzero(np.array(blob))
        if len(xs) < (70 if not spots else 45):
            break
        spots.append(((xs.min() + xs.max()) / 2, (ys.min() + ys.max()) / 2))
        left = Image.fromarray(np.where(np.array(blob) > 0, 0, np.array(left)).astype(np.uint8))
    if len(spots) < 2 or math.dist(*spots) > 60:
        return None
    return sum(p[0] for p in spots) / 2, sum(p[1] for p in spots) / 2


def find_pupils(im):
    """The point midway between his pupils: the two dark patches ringed with white."""
    a = np.array(im).astype(int)
    rgb = a[..., :3]
    white = (a[..., 3] > 0) & (rgb.min(-1) > 135) & (rgb[..., 2] >= rgb[..., 0])
    left, found = Image.fromarray(((a[..., 3] > 0) & (rgb.max(-1) < 70)).astype(np.uint8) * 255), []
    for _ in range(12):
        if left.getbbox() is None:
            break
        blob = biggest_blob(left)
        on = np.array(blob) > 0
        ring = (np.array(blob.filter(ImageFilter.MaxFilter(7))) > 0) & ~(np.array(blob.filter(ImageFilter.MaxFilter(3))) > 0)
        if on.sum() < 15:
            break
        ys, xs = np.nonzero(on)
        found.append((white[ring].mean(), xs.mean(), ys.mean()))
        left = Image.fromarray(np.where(on, 0, np.array(left)).astype(np.uint8))
    best = sorted(found)[-2:]
    if len(best) < 2 or best[0][0] < 0.35:
        return None
    return (best[0][1] + best[1][1]) / 2, (best[0][2] + best[1][2]) / 2


GRIP = 103.8, 54.0  # where he hangs from in "hold"
FLIPPED = {"hold"}  # his arm goes up on the right, so the hat flops to the left


def hanging(above):
    """For each frame of "hold": the point this far above the middle of his eyes, which swings and tilts with him."""
    x, y = find_pupils(frames("point up")[14])
    out = []
    for angle in range(-40, 41, 4):
        a, ox, oy = math.radians(-angle), x - GRIP[0], y - above - GRIP[1]  # his picture turns the other way
        out.append((GRIP[0] + ox * math.cos(a) - oy * math.sin(a), GRIP[1] + ox * math.sin(a) + oy * math.cos(a), -angle, 0.9))
    return out


def follow_head(images, name):
    """Where something on his head goes in each frame: (x, y, angle, size), or None.
    It hops off while he is some other shape. Also counts the frames where it is really on."""
    if name == "hold":
        return hanging(14), len(images)
    spots, last, looked = [], None, []
    for i, im in enumerate(images):
        way = next(w for until, w in FOLDS.get(name, [(9999, "loop")]) if i <= until)
        if way == "loop":
            sure, spot = find_head(im, last)
            last = spot if sure > 0.52 else None
        elif way == "eyes":
            eyes = (find_pupils if name == "point up" else find_eyes)(im)
            last = eyes and (eyes[0] + 2, eyes[1] - {"showel": 27, "point up": 14}.get(name, 19), 0, 0.9)
        else:
            last = None
        spots.append(last)
        looked.append(way)
    for i, way in enumerate(looked):  # his eyes are shut or covered for a moment: stay put
        if way == "eyes" and spots[i] is None and i and spots[i - 1] and any(spots[i + 1:i + 9]):
            spots[i] = spots[i - 1]
    steady = list(spots)
    for i in range(1, len(spots) - 1):
        near = spots[i - 1:i + 2]
        if looked[i] == "eyes" and all(near):
            steady[i] = (sum(p[0] for p in near) / 3, sum(p[1] for p in near) / 3, *spots[i][2:])
    spots = steady
    for i in range(1, len(spots) - 1):  # fill one or two missed frames, drop lone guesses
        if spots[i] is None and spots[i - 1] and any(spots[i + 1:i + 3]):
            spots[i] = spots[i - 1]
        elif spots[i] and not spots[i - 1] and not spots[i + 1]:
            spots[i] = None
    out = []
    for i, spot in enumerate(spots):
        away = 0.0
        if spot is None:  # flying off, or coming back
            for k in range(1, 5):
                if i - k >= 0 and spots[i - k]:
                    spot, away = spots[i - k], k / 5
                    break
                if i + k < len(spots) and spots[i + k]:
                    spot, away = spots[i + k], k / 5
                    break
        if spot:
            x, y, angle, size = spot
            spot = float(x + 40 * away), float(y - 60 * away), round((angle + 90 * away) / 6) * 6, round(size * (1 - 0.8 * away), 2)
        out.append(spot)
    return out, sum(s is not None for s in spots)


def wear_hat(images, name):
    places, worn = follow_head(images, name)
    out = []
    for im, place in zip(images, places):
        im = im.copy()
        if place:
            x, y, angle, size = place
            im.alpha_composite(moved(tilted_hat(angle, size, name in FLIPPED), x - 120, y - 120))
        out.append(im)
    return out, worn


def load(name):
    own = OUT / f"clip ({name})_sheet.png"
    with Image.open(own if own.exists() else ORIGINALS / own.name) as sheet:
        sheet = sheet.convert("RGBA")
        return [sheet.crop((x, 0, x + N, N)) for x in range(0, sheet.width, N)]


def headphones():
    """His own headphones, lifted from the original music animation; the loop's middle is the centre of the frame."""
    at = 55, 40  # the outlines below were traced at four times the size from this corner
    left = [(97, 118), (118, 140), (135, 150), (133, 215), (122, 325), (105, 328), (70, 290), (60, 240), (60, 190), (78, 145)]
    right = [(318, 215), (367, 215), (345, 235), (340, 290), (320, 350), (280, 365), (264, 320), (270, 262), (285, 230)]
    band = [(97, 125), (104, 95), (122, 71), (165, 50), (215, 40), (270, 54), (320, 100), (352, 155), (360, 215)]
    im = Image.new("RGBA", (480, 480))
    draw = ImageDraw.Draw(im)
    draw.line(band, fill=(22, 22, 25, 255), width=9, joint="curve")
    cups = Image.new("L", (480, 480))
    for cup in (left, right):
        draw.polygon(cup, fill=(24, 24, 28, 255))
        ImageDraw.Draw(cups).polygon(cup, fill=255)
    im, cups = im.resize((120, 120), Image.Resampling.BOX), np.array(cups.resize((120, 120), Image.Resampling.BOX)) > 127
    real = frames("music")[20].crop((*at, at[0] + 120, at[1] + 120))
    a = np.array(real).astype(int)
    rgb = a[..., :3]
    grey = (a[..., 3] > 0) & (np.abs(rgb[..., 0] - rgb[..., 2]) < 24)
    yy, xx = np.mgrid[0:120, 0:120]
    shine = (xx > 16) & (xx < 26) & (yy > 42) & (yy < 60)
    keep = grey & (cups & (rgb.max(-1) < 125) | shine & cups)
    im.paste(real, (0, 0), Image.fromarray((keep * 255).astype(np.uint8)))
    out = Image.new("RGBA", (N, N))
    out.paste(im, (round(120 - 116.5 + at[0]), round(120 - 64.5 + at[1])))
    out = out.convert("RGBa").rotate(12, Image.Resampling.BICUBIC, center=(120, 120))
    w = round(N / 0.9)
    return out.resize((w, w), Image.Resampling.BICUBIC).crop(((w - N) // 2,) * 2 + ((w - N) // 2 + N,) * 2).convert("RGBA")


# Folded up, his eyes sit lower than his "head", so the ear cups go up by this much: move, frames.
RAISE = {name: [(start + 1, until) for (start, _), (until, way) in zip([(-1, "")] + folds, folds) if way == "eyes"]
         for name, folds in FOLDS.items()} | {"tired": [(88, 128)], "sleep": [(26, 141)]}


def sound_lines(count):
    """The first `count` of the three lines the original drew coming off each ear cup, lined up with headphones()."""
    im = Image.new("RGBA", (N * 4, N * 4))
    draw = ImageDraw.Draw(im)
    for x, y, middle in ((87, 141, 172), (153, 147, 8)):  # the outer face of each cup
        for k in range(count):
            reach = 14 + 8 * k
            wide = 34 - 3 * k
            box = [4 * (x - reach), 4 * (y - reach * 1.25), 4 * (x + reach), 4 * (y + reach * 1.25)]
            draw.arc(box, middle - wide, middle + wide, fill=(34, 34, 38, 255), width=round(4 * (2.6 - 0.4 * k)))
    return im.resize((N, N), Image.Resampling.BOX)


def make_groove():
    """Listening to music: him with his own headphones on, nodding lower from frame to frame. Clippy picks by the beat."""
    clip, ground = lift(frames("music")[14])
    out = []
    for dip in range(5):  # squashed towards his feet, so his head goes down by up to 7 pixels
        low, top = 165, 48
        squash = 1 - dip * 1.75 / (low - top)
        body = clip.convert("RGBa").transform((N, N), Image.Transform.AFFINE, (1, 0, 0, 0, 1 / squash, low - low / squash),
                                              Image.Resampling.BICUBIC).convert("RGBA")
        im = ground.copy()
        im.alpha_composite(body)
        out.append(im)
    save("groove", out)
    hatted = []
    for dip, im in enumerate(out):  # placed by hand rather than found, so the hat moves exactly with him
        im = im.copy()
        im.alpha_composite(moved(tilted_hat(12, 0.9), 116.5 - 120, 64.5 + dip * 1.5 - 120))
        hatted.append(im)
    save("groove december", hatted)


def places_of(name):
    places, worn = follow_head(load(name), name)
    if name == "party":  # his party hat hides his loop, but where it is is known
        places = []
        for i in range(70):
            y, spin, squash = party_pose(i)
            a, ox, oy = math.radians(spin), 98.5 - CENTRE[0], 64.5 - CENTRE[1]
            places.append((CENTRE[0] + ox * math.cos(a) - oy * math.sin(a),
                           CENTRE[1] + ox * math.sin(a) + oy * math.cos(a) + y + squash * 110, round(spin / 6) * 6 % 360, 1.0))
    if name == "hold":
        places = hanging(32)
    for first, until in RAISE.get(name, []):
        for i in range(first, min(until + 1, len(places))):
            if places[i]:
                x, y, angle, size = places[i]
                places[i] = x - 1, y - {"showel": 7, "point up": 18}.get(name, 13), angle, size
    return name, [p and [round(v, 2) for v in p] for p in places], worn


def make_headphones():
    """Headphones to wear during any move: the pair itself, and where it goes in every frame. Clippy puts them on."""
    pair = headphones()
    for count in range(4):
        lines = sound_lines(count)
        lines.save(OUT / f"lines {count}.png")
        lines.alpha_composite(pair)
        lines.save(OUT / f"headphones {count}.png")
    names = sorted({f.name[6:f.name.index(")")] for folder in (OUT, ORIGINALS) for f in folder.glob("clip (*)_sheet.png")})
    names = [n for n in names if n not in ("music", "groove") and not n.endswith(" december")]
    with Pool(4) as pool:
        found = pool.map(places_of, names, chunksize=1)
    (OUT / "headphones.json").write_text(json.dumps({n: p for n, p, _ in found}), "utf-8")
    print({n: f"{worn}/{len(p)}" for n, p, worn in found})


def make_december(name):
    images = load(name)
    images, worn = wear_hat(images, name)
    save(f"{name} december", images)
    print(f"{name}: hat on in {worn} of {len(images)} frames")


ALL = {"groove": make_groove, "headphones": make_headphones, "hold": make_hold, "coffee": make_coffee, "type": make_type, "mail": make_mail, "party": make_party, "santa": make_santa}

if __name__ == "__main__":
    # "december" makes the hatted version of everything; "december:read" just that one.
    everything = sorted({p.name[6:-11] for d in (ORIGINALS, OUT) for p in d.glob("clip (*)_sheet.png") if "december" not in p.name}
                        - {"santa", "party", "groove"})
    for job in sys.argv[1:] or [*ALL, "december"]:
        if job.startswith("december"):
            for name in [job[9:]] if ":" in job else everything:
                make_december(name)
        else:
            ALL[job]()
            print(job, "-", ALL[job].__doc__)
