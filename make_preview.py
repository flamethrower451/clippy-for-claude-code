"""Builds "All of Clippys moves.gif": every move and what it means."""
import time
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

HERE = Path(__file__).resolve().parent
MOVES = [("santa", "Nothing going on"), ("sleep", "Quiet for\n5 minutes"), ("music", "You're playing music\nand nothing's going on"), ("hold", "You're dragging\nhim around"), ("wakeup", "A session\nconnected"),
         ("listen", "You sent\na prompt"), ("think", "Thinking"), ("coffee", "A long think or\na slow command"), ("read", "Reading a file"), ("noted", "Editing or\nwriting a file"),
         ("showel", "Searching\nyour code"), ("office", "Running a\ncommand"), ("spyglass", "On the web"), ("airplane", "Sent out\na helper"), ("type", "Claude is\nwriting back"),
         ("mail", "You have\na reply"), ("watch front", "Needs you"), ("point right", "Points at the\nClaude window"), ("weird", "A step hit\nan error"), ("eyes", "3 or more\nerrors in a row"),
         ("tired", "Memory full,\ntidying up"), ("check", "Finished"), ("cool", "Finished\na big job"), ("party", "Commit, push or\npull request"), ("leave", "Goodbye")]
SIZE, ROW = 160, 194


def frames(name):
    december = time.localtime().tm_mon == 12
    places = [HERE / "sheets" / f"clip ({name} december)_sheet.png"] * december + [folder / f"clip ({name})_sheet.png" for folder in (HERE / "sheets", HERE / "art" / "sheets")]
    sheet = Image.open(next(p for p in places if p.exists())).convert("RGBA")
    all_ = [sheet.crop((x, 0, x + 240, 240)).resize((SIZE, SIZE), 0) for x in range(0, sheet.width, 240)]
    return (all_ + all_[::-1] if name == "hold" else all_)[::2]


font, art, out = ImageFont.truetype("tahoma.ttf", 12), {n: frames(n) for n, _ in MOVES}, []
for i in range(max(map(len, art.values()))):
    im = Image.new("RGB", (5 * SIZE, 5 * ROW), (58, 110, 165))
    draw = ImageDraw.Draw(im)
    for k, (name, text) in enumerate(MOVES):
        x, y, a = k % 5 * SIZE, k // 5 * ROW, art[name]
        j = i % (len(a) + (0 if name == "hold" else 3))
        cell = a[j] if j < len(a) else a[0]
        im.paste(cell, (x, y), cell)
        draw.text((x + SIZE / 2, y + SIZE + 2), text, font=font, fill="white", anchor="ma", align="center")
    out.append(im)
palette = out[10].quantize(255, dither=0)
out = [o.quantize(palette=palette, dither=0) for o in out]
out[0].save(HERE / "All of Clippys moves.gif", save_all=True, append_images=out[1:], duration=140, loop=0)
