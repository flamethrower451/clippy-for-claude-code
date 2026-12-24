"""Clippy, a desktop companion that acts out what Claude Code is doing.

Claude Code appends every step of a session to a transcript under ~/.claude/projects.
Clippy tails those files (read-only, nothing leaves this PC) and picks an animation to match.
Sessions with the "clippy" mod also write to the link folder when they are waiting for you or
tidying their memory. Neither adds anything to Claude's requests, so watching uses no tokens.

Click to chat (see chat.py), drag to move, right-click for the menu.
"""
import argparse
import ctypes
import json
import math
import os
import random
import re
import struct
import sys
import time
import tkinter as tk
from collections import OrderedDict
from ctypes import wintypes
from datetime import datetime
from pathlib import Path
from tkinter import messagebox, ttk

from PIL import Image, ImageChops, ImageDraw, ImageFont, ImageTk

import music
import updater
from chat import ICON_SIZES, SIZES, Chat

HERE = Path(__file__).resolve().parent
ART = HERE / "art"  # the original sprites
CONFIG = HERE / "clippy.json"
LINK = HERE / "link"
CELL = 240
KEY = (255, 0, 254)  # colour Windows treats as see-through
KEY_HEX = "#%02x%02x%02x" % KEY
HEAD = (100, 42)  # where the balloon's tail points, in sprite pixels
SLEEP_LOOP = (41, 61)  # frames where he is lying asleep
PHONES_ON, PHONES_OFF = 8, 74  # in "music": from here to there he just listens, then takes them off
LISTENING = (116.5, 64.5, 12, 0.9)  # his head while he listens
GRIP = (104, 54)  # where he holds on while dragged, in sprite pixels
SWING = 4  # degrees between two frames of "hold", which run from -40 to 40

RECENT = 600  # a busy session with no news for this long is treated as stopped
TALLY_LIMIT = 12 * 3600  # how long questions and finished tasks stay on the badges
FRESH = 1800  # a usage reading older than this counts as old
PAPER = 102  # the middle of the lower part of his paper
BATTERY_TOP = 213  # the usage batteries sit under his paper
BADGE_TOP = 62  # just below where his balloon ends, in sprite pixels
WAITING_LIMIT = 1800
SLEEP_AFTER = 300
LONG_COMMAND = 25
LONG_THINK = 60
SAVED = re.compile(r"\bgit\b[^|;&\n]*\b(commit|push)\b|\bgh\s+pr\s+create\b")
BIG_JOB = 300
TURN = 8  # seconds he spends on each session when several are active

# ---------------------------------------------------------------- reading Claude


def short(text, limit=90):
    text = " ".join(str(text or "").split())
    return text if len(text) <= limit else text[: limit - 1].rstrip() + "…"


def take_turns(items, now):
    """(item, " (1 of 3)"): the one whose turn it is, and a note when there are several."""
    i = int(now / TURN) % len(items)
    return items[i], f" ({i + 1} of {len(items)})" if len(items) > 1 else ""


def describe_tool(name, args):
    """Turn a tool call into (state, balloon text)."""
    args = args if isinstance(args, dict) else {}
    file = os.path.basename(
        str(args.get("file_path") or args.get("notebook_path") or "").replace("\\", "/")
    )
    looks = "It looks like Claude is "
    if name in ("AskUserQuestion", "ExitPlanMode"):
        what = "has a question for you" if name == "AskUserQuestion" else "has a plan for you to check"
        return "waiting", f"Psst! Claude {what}."
    if name == "Read":
        return "read", looks + f"reading {file or 'a file'}."
    if name in ("Edit", "Write", "NotebookEdit"):
        return "write", looks + f"{'writing' if name == 'Write' else 'editing'} {file or 'a file'}."
    if name in ("Grep", "Glob", "ToolSearch"):
        what = args.get("pattern") if name != "ToolSearch" else None
        return "dig", looks + (f"digging for “{short(what, 40)}”." if what else "digging through its toolbox.")
    if name in ("Bash", "PowerShell"):
        what = args.get("description")
        return "shell", looks + ("running a command:\n" + short(what) if what else "running a command.")
    if name in ("WebSearch", "WebFetch"):
        what = args.get("query") or args.get("url")
        return "web", looks + "searching the web" + (f":\n{short(what, 70)}" if what else ".")
    if name in ("Agent", "Task"):
        what = args.get("description")
        return "send", looks + "sending out a helper" + (f":\n{short(what, 70)}" if what else ".")
    if name == "Skill":
        return "read", looks + f"looking up how to do this ({short(args.get('skill'), 40)})."
    lower = name.lower()
    if "browser" in lower or "chrome" in lower:
        return "web", looks + "using a browser."
    if "computer-use" in lower:
        return "web", looks + "using an app on your PC."
    if name.startswith("mcp__ccd_"):
        return "think", None  # the app's own bookkeeping
    return "shell", looks + f"using {short(name.split('__')[-1].replace('_', ' '), 40)}."


# What a tool's answer says when its work carries on after Claude stops talking.
LEFT_RUNNING = re.compile(r"Command (?:running in background with|(?:was|did not complete within its \S+ timeout and was) moved to the background \()\s*ID: (\w+)"
                          r"|^Async agent launched")
STOPPED = re.compile(r"Successfully stopped task: (\w+)")


class Session:
    def __init__(self, path):
        self.path = path
        self.offset = 0
        self.partial = b""
        self.title = None
        self.state = "idle"
        self.text = None
        self.at = 0.0
        self.error_at = 0.0
        self.errors = 0  # in a row
        self.saving = None  # a commit, push or pull request being made
        self.saved, self.saved_at = None, 0.0
        self.began = 0.0  # when the prompt being worked on arrived
        self.asking = None  # the question a turn ended on
        self.running = {}  # work left going in the background: tool call -> its task

    def set(self, state, text, at):
        self.state, self.text, self.at = state, text, at

    def feed(self, data):
        lines = (self.partial + data).split(b"\n")
        self.partial = lines.pop()
        for line in lines:
            if self.running and b"<task-notification>" in line:
                for call in re.findall(rb"<tool-use-id>(\w+)", line):
                    self.running.pop(call.decode(), None)
            if b'"user"' in line or b'"assistant"' in line or b"-title" in line:
                try:
                    self.event(json.loads(line))
                except (ValueError, AttributeError, TypeError):
                    pass  # a line in a shape we don't know

    def event(self, e):
        kind = e.get("type")
        if kind in ("custom-title", "ai-title"):
            title = e.get("customTitle") or e.get("aiTitle")
            if title and title != "Untitled session":
                self.title = title
            return
        if kind not in ("user", "assistant") or e.get("isSidechain") or e.get("isMeta"):
            return
        try:
            at = datetime.fromisoformat(e["timestamp"].replace("Z", "+00:00")).timestamp()
        except (KeyError, ValueError):
            at = time.time()
        if not self.title and e.get("cwd"):
            self.title = os.path.basename(e["cwd"].rstrip("\\/"))
        message = e.get("message") or {}
        content = message.get("content")
        blocks = content if isinstance(content, list) else [{"type": "text", "text": content or ""}]
        blocks = [b for b in blocks if isinstance(b, dict)]

        if kind == "user":
            results = [b for b in blocks if b.get("type") == "tool_result"]
            if results:
                for b in results:
                    self.background(b)
                if any(b.get("is_error") for b in results):
                    self.error_at = at
                    self.errors += 1
                else:
                    self.errors = 0
                    if self.saving:
                        self.saved, self.saved_at = self.saving, at
                self.saving = None
                self.set("think", None, at)
                return
            text = " ".join(str(b.get("text") or "") for b in blocks).strip()
            if text.startswith("[Request interrupted"):
                self.set("idle", None, at)
            elif text.startswith("<task-notification>"):
                self.asking = None
                self.set("think", None, at)
            elif not text.startswith(("<local-command", "<command-")):
                self.began, self.errors, self.running, self.asking = at, 0, {}, None
                self.set("prompt", "Ooh, a new job! Claude is thinking it over.", at)
            return

        tools = [b for b in blocks if b.get("type") == "tool_use"]
        for b in tools:
            if str(b.get("name")).endswith("__wrap_up"):  # the question with buttons the app shows under a reply
                ask = (b.get("input") or {}).get("ask")
                self.asking = " ".join(ask.split()) if isinstance(ask, str) and ask.strip() else None
        if tools:
            command = (tools[-1].get("input") or {}).get("command")
            found = SAVED.search(command) if isinstance(command, str) else None
            self.saving = found and {"commit": "Claude saved the work in a commit", "push": "Claude pushed the work online"}.get(
                found[1], "Claude opened a pull request")
            self.set(*describe_tool(tools[-1].get("name") or "", tools[-1].get("input")), at)
        elif message.get("stop_reason") not in (None, "tool_use", "pause_turn") and any(
            b.get("type") == "text" for b in blocks
        ):
            said = " ".join(str(b.get("text") or "") for b in blocks).strip(" \n*_`")
            if not self.asking and said.endswith("?"):
                self.asking = re.split(r"(?<=[.!?:])\s+", " ".join(said.split()))[-1]
            if self.asking:
                self.set("question", "Claude is asking:\n" + short(self.asking, 160), at)
            elif self.running:
                self.set("pause", "Claude has stopped to wait: something is still running in the background.", at)
            elif self.began and at - self.began > BIG_JOB:
                self.set("big_done", "Phew, that was a big one! Claude is finished.", at)
            else:
                self.set("done", "All done! Claude is ready for you.", at)
        elif self.state not in ("prompt", "think"):
            self.set("think", None, at)
        else:
            self.at = at


    def background(self, result):
        said = result.get("content")
        if isinstance(said, list):
            said = " ".join(str(b.get("text") or "") for b in said if isinstance(b, dict))
        said = str(said or "")
        left, stopped = LEFT_RUNNING.search(said[-900:]), STOPPED.search(said[:300])
        if left:
            self.running[result.get("tool_use_id")] = left[1]
        if stopped:
            self.running = {call: task for call, task in self.running.items() if task != stopped[1]}


class Watcher:
    """Follows every session's transcript and says which one Clippy should act out."""

    def __init__(self, root, link=LINK):
        self.root = Path(root)
        self.link = Path(link)
        self.links = {}  # session id -> what its mod last wrote
        self.open, self.open_times = {}, {}  # session id -> what Claude says about it, for every open one
        self.link_times = {}
        self.sessions = {}
        self.next_scan = 0

    def poll(self):
        now = time.time()
        if now >= self.next_scan:
            self.next_scan = now + 2
            first = not self.sessions
            for path in self.root.glob("*/*.jsonl"):
                if path in self.sessions:
                    continue
                try:
                    stat = path.stat()
                except OSError:
                    continue
                s = self.sessions[path] = Session(path)
                if now - stat.st_mtime > TALLY_LIMIT:
                    s.offset = stat.st_size
                elif first or stat.st_size > 1_000_000:
                    s.offset = max(0, stat.st_size - 400_000)
        for s in self.sessions.values():
            try:
                size = s.path.stat().st_size
                if size < s.offset:
                    s.offset, s.partial = 0, b""
                if size > s.offset:
                    with open(s.path, "rb") as f:
                        f.seek(s.offset)
                        data = f.read(8_000_000)
                    s.offset += len(data)
                    s.feed(data)
            except OSError:
                pass
        self.read_links()
        self.read_open()

    def read_links(self):
        seen = set()
        for path in self.link.glob("*.json"):
            try:
                changed = path.stat().st_mtime_ns
                seen.add(path.stem)
                if self.link_times.get(path.stem) != changed:
                    data = json.loads(path.read_text("utf-8"))
                    if isinstance(data, dict):
                        self.links[path.stem] = data
                        self.link_times[path.stem] = changed
            except (OSError, ValueError):
                pass  # half written; the next look gets it
        for gone in set(self.links) - seen:
            del self.links[gone]
            self.link_times.pop(gone, None)

    def read_open(self):
        """Claude keeps a small file per open session with its name and whether it is busy, idle or waiting."""
        seen = set()
        for path in (self.root.parent / "sessions").glob("*.json"):
            try:
                changed = path.stat().st_mtime_ns
                if self.open_times.get(path.name, (0,))[0] != changed:
                    data = json.loads(path.read_text("utf-8"))
                    self.open[data["sessionId"]] = data
                    self.open_times[path.name] = changed, data["sessionId"]
                seen.add(path.name)
            except (OSError, ValueError, KeyError, TypeError):
                pass  # half written; the next look gets it
        for gone in set(self.open_times) - seen:
            self.open.pop(self.open_times.pop(gone)[1], None)

    def statuses(self):
        """session id -> (status, since when), from Claude itself where it says, else from the mod."""
        found = {sid: (d.get("status"), (d.get("statusAt") or 0) / 1000) for sid, d in self.links.items()
                 if sid in self.open or not self.open}  # a session that crashed leaves its link behind
        for sid, d in self.open.items():
            if d.get("status"):
                found[sid] = d["status"], (d.get("statusUpdatedAt") or 0) / 1000
        return found

    def name(self, s):
        return (self.open.get(s.path.stem) or {}).get("name") or s.title or "Claude"

    def wants_approval(self, sid, s):
        """For a session that is waiting: is it to approve something, rather than to answer a question?"""
        if s and s.state == "waiting":
            return "plan" in (s.text or "")
        why = str((self.open.get(sid) or self.links.get(sid) or {}).get("waitingFor") or "permission")
        return "permission" in why or "approv" in why

    def tally(self, seen, since):
        """What is waiting for you, by kind: lists of (session id, when, name, what it says), newest first."""
        now, found = time.time(), {"approve": [], "ask": [], "finished": []}
        statuses, done = self.statuses(), set()
        for s in sorted(self.sessions.values(), key=lambda s: s.at, reverse=True):
            sid = s.path.stem
            if sid in done or now - s.at > TALLY_LIMIT:
                continue
            done.add(sid)
            status, at = statuses.get(sid, (None, 0))
            if status == "waiting" or s.state == "waiting" and status in (None, "busy") and now - s.at < WAITING_LIMIT:
                approve = self.wants_approval(sid, s)
                text = "wants your OK" if approve else "is waiting for your answer"
                found["approve" if approve else "ask"].append((sid, max(at, s.at), self.name(s), text))
            elif status == "busy" or seen.get(sid, 0) >= s.at:
                pass
            elif s.state == "question":
                found["ask"].append((sid, s.at, self.name(s), s.asking or "has a question"))
            elif s.state in ("done", "big_done") and s.at > since:
                found["finished"].append((sid, s.at, self.name(s), "finished"))
        return found

    def working(self):
        """The ids of the sessions Claude is busy in right now."""
        now, statuses, found, done = time.time(), self.statuses(), set(), set()
        for s in sorted(self.sessions.values(), key=lambda s: s.at, reverse=True):
            sid = s.path.stem
            if sid in done:
                continue
            done.add(sid)
            if (self.open.get(sid) or {}).get("status"):
                busy = statuses[sid][0] == "busy"
            else:
                status, at = statuses.get(sid, (None, 0))
                busy = now - s.at < RECENT and s.state not in ("idle", "done", "big_done", "pause", "question", "waiting") \
                    and not (status == "idle" and at > s.at + 1)
            if busy:
                found.add(sid)
        return found

    def current(self):
        """(key, state, text, title); a new key means something new happened."""
        now = time.time()
        live = sorted(self.sessions.values(), key=lambda s: s.at, reverse=True)
        titles = {s.path.stem: s.title for s in live}
        links, by_id = self.statuses(), {s.path.stem: s for s in live}

        def moved_on(s):  # the mod knows better than an older transcript line
            status, at = links.get(s.path.stem, (None, 0))
            return at > s.at + 1 and (status == "idle" or s.state == "waiting")

        busy = [
            s for s in live
            if s.state not in ("idle", "done", "big_done", "pause", "question", "waiting") and not moved_on(s)
            and (now - s.at < RECENT or links.get(s.path.stem, (None, 0))[0] == "busy" and now - s.at < 6 * RECENT)
        ]
        # Everyone who needs you, each session once.
        waiting = {}
        for s in live:
            if s.state == "waiting" and now - s.at < WAITING_LIMIT and not moved_on(s):
                waiting[s.path.stem] = (s.at, s.text)
        for sid, (status, at) in links.items():
            if status == "waiting" and now - at < WAITING_LIMIT and sid not in waiting:
                asks = self.wants_approval(sid, by_id.get(sid))
                waiting[sid] = (at, "Psst! Claude needs your OK to carry on." if asks
                                else "Psst! Claude is waiting for your answer.")
        if waiting:
            sid, note = take_turns(sorted(waiting), now)
            at, text = waiting[sid]
            return (sid, at), "waiting", text, (titles.get(sid) or "Claude") + note
        for sid, d in self.links.items():
            if d.get("compacting") and now - self.link_times[sid] / 1e9 < RECENT:
                return (sid, "tidy"), "tidy", "Claude's memory is full, so it's tidying up its notes.", titles.get(sid)
        for s in live:
            if s.state in ("done", "big_done", "pause", "question") and now - s.at < (5 if busy else 15):
                return (s.path, s.at), s.state, s.text, s.title
        for s in busy:
            if s.errors >= 3 and now - s.error_at < 9:
                return (s.path, s.error_at), "errors", f"That's {s.errors} errors in a row. I'm coming apart here!", s.title
            if now - s.error_at < 4:
                return (s.path, s.error_at), "error", "Uh-oh, that step hit an error.", s.title
        for s in live:
            if s.saved and now - s.saved_at < 7:
                return (s.path, s.saved_at), "party", s.saved + ". Party time!", s.title
        if busy:
            s, note = take_turns(sorted(busy, key=lambda s: str(s.path)), now)
            title, state, text = (s.title or "Claude") + note, s.state, s.text
            if state in ("think", "prompt") and now - s.at > LONG_THINK:
                state, text = "ponder", "Claude is thinking hard about this one. Coffee?"
            if note and not text:
                text = "Claude is thinking."
            if state == "shell" and now - s.at > LONG_COMMAND:
                state, text = "long", (text or "").replace("running", "still running", 1)
            return (s.path, state), state, text, title
        for sid, d in self.links.items():
            at = (d.get("helloAt") or 0) / 1000
            if now - at < 5:
                return (sid, at), "hello", "Knock knock! I'm connected to Claude.", titles.get(sid)
        last = max((s.at for s in live), default=0)
        state = "sleep" if now - last > SLEEP_AFTER else "idle"
        return (None, state), state, None, None


# ---------------------------------------------------------------- the paperclip

# state: (played once, then repeated). Nothing to repeat means he goes back to standing around.
# "point" aims at the Claude window; "arrive" is "leave" played backwards.
CAST = {
    "hello": (["wakeup"], []),
    "prompt": (["listen"], ["think"]),
    "think": ([], ["think"]),
    "read": ([], ["read"]),
    "write": ([], ["noted"]),
    "dig": ([], ["showel"]),
    "shell": ([], ["office"]),
    "long": ([], ["coffee"]),
    "music": ([], ["music"]),
    "web": ([], ["spyglass"]),
    "send": ([], ["airplane"]),
    "tidy": ([], ["tired"]),
    "waiting": ([], ["watch front", "point"]),
    "ask": ([], ["watch front"]),
    "type": ([], ["type"]),
    "mail": (["mail"], []),
    "ponder": ([], ["coffee"]),
    "party": (["party"], []),
    "done": (["check"], []),
    "pause": (["wakeup"], []),
    "question": (["watch front", "point"], []),
    "big_done": (["check", "cool", "arrive"], []),
    "error": (["weird"], []),
    "errors": (["eyes"], []),
    "sleep": ([], ["sleep"]),
    "idle": ([], []),
}
STANDING = {"idle", "santa", "watch left", "watch right"}
MEANINGS = """Knocks and waves: a session connected
Perks up: you sent a prompt
Scratches his head: Claude is thinking
Reading glasses: reading a file
Takes notes: editing or writing a file
Shovels paper: searching your code
Folds into a box: running a command
Headphones: you're playing music (he can keep them on while he works: see the menu)
Spyglass: on the web or in a browser
Paper airplane: sent out a helper
Stares, then points at Claude: you're needed in the app
Laptop: Claude is writing back to you
Envelope: there's a reply in your chat
Coffee: a long think, or a command that takes a while
Party hat and somersault: a commit, push or pull request
Santa hat: it's December!
Hangs on: you're dragging him around
Slumps: Claude's memory is full, tidying up
Eyeball mobile: a step hit an error
Comes apart: three or more errors in a row
Checkmark: finished
Checkmark, then a bike ride: finished a big job
Asleep: nothing for five minutes

Red note, or a red ! on his corner: needs you to approve something
Amber note, or an amber ?: has a question for you
Green note, or a green tick: a whole task is finished
Click a badge to see which ones and go there
Batteries: what is left of your 5-hour and weekly limits (click for reset times)"""
# (note, outline, small print); anything else is the usual yellow
PLAIN = "#ffffcc", "black", "#77775a"
DARK = "#2b2d33", "#8a8c94", "#a9abb3"
RED = "#f7b0a6", "#94160c", "#6e2118"
AMBER = "#ffd894", "#8a5200", "#6b4a14"
GREEN = "#bdebb0", "#1c6b28", "#2c5c32"
COLOURS = {"waiting": RED, "ask": RED, "question": AMBER, "done": GREEN, "big_done": GREEN}


def viewed_title():
    """The name of the session you have in front of you in the Claude app, if any."""
    user = ctypes.windll.user32
    title = ctypes.create_unicode_buffer(400)
    user.GetWindowTextW(user.GetForegroundWindow(), title, 400)
    found = re.fullmatch(r"(.+) [-\u2013\u2014] Claude", title.value)
    return found and found[1]


BADGES = {"approve": ("!", (200, 32, 24)), "ask": ("?", (214, 126, 0)), "finished": ("\u2713", (32, 138, 52))}


WINDOWS = {"five_hour": ("fh", "5h", "5-hour", 5 * 3600), "seven_day": ("sd", "Wk", "Weekly", 7 * 86400)}


BATTERY_SIZES = {"Small": (15, 10), "Medium": (19, 11.5), "Large": (23, 13)}  # height, letters


def draw_battery(name, left, scale, size="Small"):
    """A small battery with what is left of a limit; `left` is None when it isn't known."""
    k = 4 * scale
    high, letters = BATTERY_SIZES[size]
    font = ImageFont.truetype("tahomabd.ttf", round(letters * k))
    w, h, nub = font.getlength("Wk 100%") + 12 * k, high * k, 3 * k
    im = Image.new("RGBA", (round(w + nub), round(h)))
    draw = ImageDraw.Draw(im)
    draw.rounded_rectangle((w - 3 * k, h * 0.27, w + nub - 1, h * 0.73), 2 * k, fill="white")
    draw.rounded_rectangle((0, 0, w - 1, h - 1), 4.5 * k, fill="white")
    rim = 1.5 * k
    inside = (rim, rim, w - rim, h - rim)
    draw.rounded_rectangle(inside, 3.2 * k, fill=(62, 64, 74))
    if left:
        colour = (200, 32, 24) if left <= 15 else (206, 118, 0) if left <= 40 else (32, 138, 52)
        light = tuple(round(c + (255 - c) * 0.28) for c in colour)
        full = Image.new("RGBA", im.size)
        paint = ImageDraw.Draw(full)
        paint.rounded_rectangle(inside, 3.2 * k, fill=colour)
        paint.rounded_rectangle((3 * k, 2.5 * k, w - 3 * k, h * 0.42), 2 * k, fill=light)
        edge = round(rim + (w - 2 * rim) * max(left, 3) / 100)
        im.alpha_composite(full.crop((0, 0, edge, im.height)))
    text = f"{name} {'?' if left is None else f'{left}%'}"
    for dx, dy, fill in ((0.8 * k, 0.8 * k, (20, 20, 26)), (0, 0, "white")):
        draw.text((w / 2 + dx, h / 2 + dy), text, font=font, fill=fill, anchor="mm")
    im = im.resize((round(im.width / 4), round(im.height / 4)), Image.Resampling.LANCZOS)
    im.putalpha(im.getchannel("A").point(lambda a: 255 if a >= 128 else 0))
    return im


def ago(seconds):
    minutes = round(seconds / 60)
    if minutes < 1:
        return "just now"
    if minutes < 60:
        return f"{minutes} min ago"
    return f"{round(minutes / 60)} h ago" if minutes < 48 * 60 else f"{round(minutes / 1440)} days ago"


class Usage:
    """How much of the plan's limits is used, from what Claude already keeps on this PC: nothing is asked online.

    Exact figures come from sessions the mod runs in; the Claude app's own history fills in, but it is
    only added to now and then. The newest reading wins.
    """

    def __init__(self, saved=None):
        self.readings = {k: v for k, v in (saved or {}).items() if k in WINDOWS}  # kind -> [when, used, resets at]
        self.history, self.changed = None, 0

    def take(self, kind, at, used, resets=None):
        old = self.readings.get(kind)
        if old and at <= old[0]:
            return False
        if resets is None and old and old[2] and old[2] > at and used >= old[1]:
            resets = old[2]  # still the same window
        self.readings[kind] = [at, used, resets]
        return True

    def read(self, links):
        """Look for newer figures; true if there were any."""
        new = False
        for link in links.values():
            for window in link.get("usage") or []:
                try:
                    resets = window.get("resetsAt")
                    resets = datetime.fromisoformat(resets).timestamp() if resets else None
                    if window["kind"] in WINDOWS:
                        new |= self.take(window["kind"], link["usageAt"] / 1000, float(window["used"]), resets)
                except (KeyError, TypeError, ValueError, AttributeError):
                    pass
        try:
            if self.history is None or not self.history.exists():
                local, roaming = Path(os.environ["LOCALAPPDATA"]), Path(os.environ["APPDATA"])
                found = [*local.glob("Claude-Data/*/plan-usage-history.json"), *roaming.glob("Claude/plan-usage-history.json"),
                         *local.glob("Packages/Claude_*/LocalCache/Roaming/Claude/plan-usage-history.json")]
                self.history = max(found, key=lambda p: p.stat().st_mtime, default=None)
            if self.history and self.history.stat().st_mtime_ns != self.changed:
                changed = self.history.stat().st_mtime_ns
                last = json.loads(self.history.read_text("utf-8"))["samples"][-1]
                for kind, (key, *_) in WINDOWS.items():
                    if key in last["u"]:
                        new |= self.take(kind, last["t"] / 1000, float(last["u"][key]))
                self.changed = changed
        except (OSError, KeyError, IndexError, TypeError, ValueError):
            pass
        return new

    def newest(self):
        return max((r[0] for r in self.readings.values()), default=0)

    def left(self, kind, now, active):
        """(percent left or None, a line about it); `active` is when Claude last did anything."""
        _, _, name, length = WINDOWS[kind]
        if kind not in self.readings:
            return None, f"{name} limit: no reading yet"
        at, used, resets = self.readings[kind]
        if not resets and now - at > length / 10:  # from the app's history, which doesn't say when it resets
            return None, f"{name} limit: no recent reading (last one {ago(now - at)})"
        if resets and now >= resets:
            if active < resets:
                return 100, f"{name} limit: full, it has reset"
            return None, f"{name} limit: it has reset, no new reading yet"
        left = max(0, min(100, round(100 - used)))
        line = f"{name} limit: {left}% left"
        if resets:
            when = datetime.fromtimestamp(resets)
            hours, minutes = divmod(round((resets - now) / 60), 60)
            wait = f"{hours}h {minutes}m" if hours < 24 else f"{hours // 24}d {hours % 24}h"
            line += f", resets {when:%a %H:%M} (in {wait})"
        return left, f"{line}  \u00b7  read {ago(now - at)}"


def draw_badge(kind, count, scale, smooth=False):
    """A small glossy pill: the sign, then how many. Without a count, only the sign."""
    sign, colour = BADGES[kind]
    k = 4 * scale
    number = "" if count is None else str(count) if count < 100 else "99+"
    bold, tick = ImageFont.truetype("tahomabd.ttf", round(17 * k)), ImageFont.truetype("seguisym.ttf", round(17 * k))
    font = tick if kind == "finished" else bold
    wide = max(font.getlength(sign) + bold.getlength(number) + (22 if number else 16) * k, 27 * k)
    im = Image.new("RGBA", (round(wide), round(27 * k)))
    draw = ImageDraw.Draw(im)
    w, h = im.width - 1, im.height - 1
    draw.rounded_rectangle((0, 0, w, h), h / 2, fill=(255, 255, 255, 255))
    draw.rounded_rectangle((2 * k, 2 * k, w - 2 * k, h - 2 * k), h / 2 - 2 * k, fill=colour)
    light = tuple(round(c + (255 - c) * 0.28) for c in colour)
    draw.rounded_rectangle((6 * k, 3.4 * k, w - 6 * k, 10 * k), 3.3 * k, fill=light)
    draw.text((8 * k, h / 2) if number else (w / 2, h / 2), sign, font=font, fill="white", anchor="lm" if number else "mm")
    draw.text((w - 8 * k, h / 2), number, font=bold, fill="white", anchor="rm")
    im = im.resize((round(im.width / 4), round(im.height / 4)), Image.Resampling.LANCZOS)
    if not smooth:  # his own window can only be solid or see-through
        im.putalpha(im.getchannel("A").point(lambda a: 255 if a >= 128 else 0))
    return im


def claude_window():
    """(handle, centre x, centre y) of the biggest Claude window, or None."""
    user, kernel = ctypes.windll.user32, ctypes.windll.kernel32
    found = []

    @ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
    def each(hwnd, _):
        if user.IsWindowVisible(hwnd) and user.GetWindowTextLengthW(hwnd):
            pid = wintypes.DWORD()
            user.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
            process = kernel.OpenProcess(0x1000, False, pid)
            if process:
                name, size = ctypes.create_unicode_buffer(1024), wintypes.DWORD(1024)
                kernel.QueryFullProcessImageNameW(process, 0, name, ctypes.byref(size))
                kernel.CloseHandle(process)
                if name.value.lower().endswith("\\claude.exe"):
                    box = wintypes.RECT()
                    user.GetWindowRect(hwnd, ctypes.byref(box))
                    area = (box.right - box.left) * (box.bottom - box.top)
                    found.append((area, hwnd, (box.left + box.right) // 2, (box.top + box.bottom) // 2))
        return True

    user.EnumWindows(each, 0)
    return max(found)[1:] if found else None


def ase_durations(path):
    """Per-frame times in ms, from the Aseprite file's frame headers."""
    times = []
    with open(path, "rb") as f:
        count = struct.unpack_from("<H", f.read(128), 6)[0]
        for _ in range(count):
            start = f.tell()
            size, _, _, ms = struct.unpack("<IHHH", f.read(10))
            times.append(ms)
            f.seek(start + size)
    return times


class Art:
    """Loads animations on demand and keeps the last few, as all 25 are large in memory."""

    def __init__(self, scale):
        self.scale = scale
        self.cache = OrderedDict()
        self.poses, self.pictures = {}, {}
        try:
            self.places = json.loads((HERE / "sheets" / "headphones.json").read_text("utf-8"))
        except (OSError, ValueError):
            self.places = {}

    def pose(self, kind, angle, size):
        """(picture, its solid part, where its corner is from his head's middle), ready to draw."""
        key = kind, angle, size
        if key not in self.poses:
            if kind not in self.pictures:
                self.pictures[kind] = Image.open(HERE / "sheets" / f"{kind}.png").convert("RGBa")
            w, room = round(CELL * size * self.scale), round(CELL * self.scale * 1.5)
            big = Image.new("RGBa", (room, room))
            big.paste(self.pictures[kind].resize((w, w), Image.Resampling.BICUBIC), (round((room - w) / 2),) * 2)
            big = big.rotate(-angle, Image.Resampling.BICUBIC).convert("RGBA")
            solid = big.getchannel("A").point(lambda v: 255 if v >= 128 else 0)
            box = solid.getbbox() or (0, 0, 1, 1)
            if len(self.poses) > 250:
                self.poses.clear()
            self.poses[key] = big.crop(box).convert("RGB"), solid.crop(box), box[0] - room / 2, box[1] - room / 2
        return self.poses[key]

    def wear(self, frame, kind, place, drop=0):
        """A copy of the frame with something behind him: on the paper and background, never on his wire, hat or a prop."""
        x, y, angle, size = place
        picture, solid, dx, dy = self.pose(kind, angle, size)
        left, top = round(x * self.scale + dx), round((y + drop) * self.scale + dy)
        frame = frame.copy()
        under = frame.crop((left, top, left + picture.width, top + picture.height))
        red, green, blue = under.split()
        more_blue, more_green = ImageChops.subtract(red, blue), ImageChops.subtract(red, green)
        # Paper is yellow, or greyish where it is shaded or ruled; the bright greyish parts are the hat's trim.
        dull = ImageChops.darker(more_blue.point(lambda v: 255 if v > 1 else 0), red.point(lambda v: 255 if v < 186 else 0))
        yellow = ImageChops.lighter(more_blue.point(lambda v: 255 if v > 14 else 0), dull)
        paper = ImageChops.darker(yellow, more_green.point(lambda v: 0 if v > 24 else 255))
        empty = ImageChops.darker(more_green.point(lambda v: 255 if v == 255 else 0), blue.point(lambda v: 255 if v == KEY[2] else 0))
        frame.paste(picture, (left, top), ImageChops.darker(ImageChops.lighter(paper, empty), solid))
        return frame

    def get(self, name):
        festive = f"{name} december"
        if time.localtime().tm_mon == 12 and (HERE / "sheets" / f"clip ({festive})_sheet.png").exists():
            name = festive
        if name in self.cache:
            self.cache.move_to_end(name)
            return self.cache[name]
        size = round(CELL * self.scale)
        frames = []
        own = HERE / "sheets" / f"clip ({name})_sheet.png"
        with Image.open(own if own.exists() else ART / "sheets" / own.name) as sheet:
            sheet = sheet.convert("RGBA")
            for x in range(0, sheet.width, CELL):
                cell = sheet.crop((x, 0, x + CELL, CELL))
                if size != CELL:
                    cell = cell.convert("RGBa").resize((size, size), Image.Resampling.BICUBIC).convert("RGBA")
                mask = cell.getchannel("A").point(lambda a: 255 if a >= 128 else 0)
                frame = Image.new("RGB", (size, size), KEY)
                frame.paste(cell.convert("RGB"), (0, 0), mask)
                frames.append(frame)
        try:
            times = ase_durations(ART / "ase" / f"clip ({name.removesuffix(' december')}).ase")
        except (OSError, struct.error):
            times = []
        times = (times + [70] * len(frames))[: len(frames)]
        self.cache[name] = (frames, times)
        while len(self.cache) > 4:
            self.cache.popitem(last=False)
        return self.cache[name]


class Balloon:
    def __init__(self, root, dpi):
        self.k = dpi
        self.win = tk.Toplevel(root)
        self.win.withdraw()
        self.win.overrideredirect(True)
        self.win.attributes("-topmost", True, "-transparentcolor", KEY_HEX)
        self.canvas = tk.Canvas(self.win, bg=KEY_HEX, highlightthickness=0)
        self.canvas.pack()
        self.shown = None

    def hide(self):
        if self.shown:
            self.shown = None
            self.win.withdraw()

    def show(self, text, title, head, screen, colours):
        wanted = (text, title, head, colours)
        if wanted == self.shown:
            return
        self.shown = wanted
        k, c = self.k, self.canvas
        pad, tail, r = round(10 * k), round(14 * k), round(8 * k)
        c.delete("all")
        body = c.create_text(0, 0, text=text, anchor="nw", width=round(210 * k), font=("Tahoma", 9), fill="#ececea" if colours == DARK else "black")
        x0, y0, x1, y1 = c.bbox(body)
        w, h = x1 - x0, y1 - y0
        foot = None
        if title:
            foot = c.create_text(0, 0, text=title if len(title) <= 34 else short(title[:-9], 25) + title[-9:] if title.endswith(")") else short(title, 34), anchor="nw", font=("Tahoma", 8), fill=colours[2])
            fx0, fy0, fx1, fy1 = c.bbox(foot)
            w, h = max(w, fx1 - fx0), h + fy1 - fy0 + round(4 * k)
        w, h = max(w, round(70 * k)) + 2 * pad, h + 2 * pad
        sx, sy, sw, sh = screen
        x = min(max(head[0] - w // 2, sx + 4), sx + sw - w - 4)
        below = head[1] - h - tail < sy
        y = head[1] + round(150 * k) if below else head[1] - h - tail
        top = tail if below else 0
        a, b = 1, top + 1
        d, e = w - 2, top + h - 2
        tx = min(max(head[0] - x, r + tail), w - r - tail)
        half = round(6 * k)
        up = [tx - half, b, tx, 1, tx + half, b] if below else []
        down = [] if below else [tx + half, e, tx, e + tail - 1, tx - half, e]

        def corner(cx, cy, quarter):
            return [v for i in range(5) for v in (
                cx + r * math.cos(math.radians(quarter + i * 22.5)),
                cy + r * math.sin(math.radians(quarter + i * 22.5)))]

        points = (corner(a + r, b + r, 180) + up + corner(d - r, b + r, 270)
                  + corner(d - r, e - r, 0) + down + corner(a + r, e - r, 90))
        shape = c.create_polygon(points, fill=colours[0], outline=colours[1], width=1 if colours in (PLAIN, DARK) else 2)
        c.tag_lower(shape)
        c.coords(body, pad, top + pad)
        if foot:
            c.coords(foot, pad, top + h - pad - (fy1 - fy0))
        c.configure(width=w, height=h + tail)
        self.win.geometry(f"{w}x{h + tail}+{x}+{y}")
        self.win.deiconify()
        self.win.lift()


class Clippy:
    def __init__(self, watcher, exe=None):
        self.watcher = watcher
        try:
            self.config = json.loads(CONFIG.read_text("utf-8"))
        except (OSError, ValueError):
            self.config = {}
        self.root = root = tk.Tk()
        root.title("Clippy")
        root.overrideredirect(True)
        root.attributes("-topmost", True, "-transparentcolor", KEY_HEX)
        self.dpi = root.winfo_fpixels("1i") / 96
        self.scale = self.config.get("scale") or (1 if self.dpi < 1.4 else 1.5 if self.dpi < 1.9 else 2)
        self.art = Art(self.scale)
        self.label = tk.Label(root, bg=KEY_HEX, bd=0, highlightthickness=0)
        self.label.pack()
        self.balloon = Balloon(root, self.dpi)

        self.talk = tk.BooleanVar(value=self.config.get("balloons", True))
        self.phones = tk.BooleanVar(value=self.config.get("headphones", True))
        self.charging = tk.BooleanVar(value=self.config.get("batteries", True))
        size = self.config.get("battery_size")
        self.battery_size = tk.StringVar(value=size if size in BATTERY_SIZES else "Small")
        self.fresh_only = tk.BooleanVar(value=self.config.get("fresh_only", False))
        self.dark_notes = tk.BooleanVar(value=self.config.get("dark_notes", False))
        self.dark = tk.BooleanVar()
        self.settings = None
        self.size = tk.DoubleVar(value=float(self.scale))
        self.menu = menu = tk.Menu(root, tearoff=0)
        menu.add_command(label="Chat with Claude", command=lambda: self.chat.open())
        menu.add_command(label="Ideas\u2026", command=self.open_ideas)
        menu.add_command(label="Bring up the Claude app", command=self.show_claude)
        menu.add_command(label="What do my moves mean?", command=lambda: messagebox.showinfo("Clippy", MEANINGS))
        menu.add_command(label="Settings\u2026", command=self.open_settings)
        menu.add_separator()
        menu.add_command(label="Goodbye", command=self.leave)

        self.label.bind("<Button-1>", self.press)
        self.label.bind("<B1-Motion>", self.drag)
        self.label.bind("<ButtonRelease-1>", self.release)
        self.label.bind("<Button-3>", lambda e: menu.tk_popup(e.x_root, e.y_root))

        self.chat = Chat(root, watcher.root, self.config, self.save, exe)
        self.chat.claude_window, self.chat.draw_badge = claude_window, draw_badge
        self.chat.go, self.chat.open_badge = self.go, self.open_badge
        self.place()
        self.key = self.state = self.text = self.title = None
        self.leaving = False
        self.step = 0
        self.say_until, self.say_text = 0, None
        self.rest_until = 0
        self.held, self.angle, self.spin, self.was_x = False, 0.0, 0.0, None
        self.listener, self.beat, self.listening = music.Listener(), music.Beat(), False
        self.listener.added, self.listener.browsers = set(self.config.get("music_apps", [])), self.config.get("browser_music", True)
        self.shown, self.look = None, None
        self.seen = {k: v for k, v in (self.config.get("seen") or {}).items() if time.time() - v < TALLY_LIMIT}
        self.since = self.config.setdefault("counting_since", time.time())
        self.waiting, self.counts, self.pills = {}, (), []
        self.usage_lines = [(None, "")]
        self.usage, self.charge, self.batteries, self.usage_at = Usage(self.config.get("usage")), None, [], 0
        self.photo = None
        self.config["away"] = False
        self.save()
        self.play("arrive")
        self.say("Hi! Click me to chat with Claude.", 5)
        self.watch()
        self.listen()
        self.tick()

    def open_ideas(self):
        if self.chat.win is None:
            self.chat.open()
        self.chat.ideas.open()

    # position and settings
    def screen(self):
        return tuple(ctypes.windll.user32.GetSystemMetrics(i) for i in (76, 77, 78, 79))

    def place(self):
        size = round(CELL * self.scale)
        x, y = self.config.get("x"), self.config.get("y")
        sx, sy, sw, sh = self.screen()
        if x is None or not (sx - size / 2 < x < sx + sw - size / 2 and sy - size / 2 < y < sy + sh - size / 2):
            x = self.root.winfo_screenwidth() - size - 20
            y = self.root.winfo_screenheight() - size - 20
        self.x, self.y = int(x), int(y)
        self.root.geometry(f"{size}x{size}+{self.x}+{self.y}")

    def save(self):
        self.config.update(x=self.x, y=self.y, scale=self.size.get(), balloons=self.talk.get(), headphones=self.phones.get(), batteries=self.charging.get(), fresh_only=self.fresh_only.get(), battery_size=self.battery_size.get(), dark_notes=self.dark_notes.get(), usage=self.usage.readings, seen=self.seen, counting_since=self.since)
        try:
            CONFIG.write_text(json.dumps(self.config, indent=2), "utf-8")
        except OSError:
            pass

    def resize(self):
        old, self.scale = self.scale, self.size.get()
        self.x += round(CELL * (old - self.scale) / 2)
        self.y += round(CELL * (old - self.scale) * 0.8)
        self.art = Art(self.scale)
        self.photo, self.counts, self.charge = None, (), None
        self.save()
        self.place()
        self.play("wakeup")

    # mouse
    def press(self, e):
        self.grab, self.moved = (e.x_root - self.x, e.y_root - self.y), False

    def drag(self, e):
        x, y = e.x_root - self.grab[0], e.y_root - self.grab[1]
        if self.moved or abs(x - self.x) + abs(y - self.y) > 4:
            if not self.moved:
                self.moved = self.held = True
                self.angle = self.spin = 0.0
                self.was_x = x
                self.say("Whoa! Hold on!", 2)
            self.x, self.y = round(x), round(y)
            self.root.geometry(f"+{self.x}+{self.y}")
            self.update_balloon()

    def release(self, e):
        self.held = False
        badge = self.badge_at(e.x_root - self.x, e.y_root - self.y)
        if self.moved:
            self.save()
        elif badge == "usage":
            self.show_usage(e.x_root, e.y_root)
        elif badge:
            self.open_badge(badge, e.x_root, e.y_root)
        else:
            self.chat.open()

    def swing(self):
        """Hang from the mouse by his arm, trailing behind it; True until he has settled."""
        if self.held:  # slide his grip to the mouse
            goal = GRIP[0] * self.scale, GRIP[1] * self.scale
            self.grab = tuple(g + (to - g) * 0.35 for g, to in zip(self.grab, goal))
            px, py = self.root.winfo_pointerxy()
            self.x, self.y = round(px - self.grab[0]), round(py - self.grab[1])
            self.root.geometry(f"+{self.x}+{self.y}")
            self.update_balloon()
        speed, self.was_x = self.x - self.was_x, self.x
        lean = max(-40, min(40, -1.3 * speed))
        self.spin += (lean - self.angle) * 0.16 - self.spin * 0.14
        self.angle = max(-40.0, min(40.0, self.angle + self.spin))
        frames, _ = self.art.get("hold")
        i = max(0, min(len(frames) - 1, round((self.angle + 40) / SWING)))
        self.show("hold", frames[i], i)
        if not self.held and abs(self.angle) < 3 and abs(self.spin) < 1.5:
            self.was_x = None
        return self.was_x is not None

    def show_claude(self):
        window = claude_window()
        if window:
            if ctypes.windll.user32.IsIconic(window[0]):
                ctypes.windll.user32.ShowWindow(window[0], 9)
            ctypes.windll.user32.SetForegroundWindow(window[0])

    # following Claude
    def notice(self):
        self.watcher.poll()
        key, state, text, title = self.chat.status() or self.watcher.current()
        if state in ("idle", "sleep") and self.listening:
            key, state = "music", "music"
        if key != self.key:
            if self.key:
                self.say_until = 0  # an answer to a click is out of date now
            self.key, self.step, self.rest_until = key, 0, 0
        self.state, self.text, self.title = state, text, title
        self.update_balloon()
        self.count()
        self.check_usage()

    def check_usage(self):
        """Keep the two batteries up to date."""
        now = time.time()
        if now - self.usage_at < 3 and self.charge is not None:
            return
        self.usage_at = now
        if self.usage.read(self.watcher.links):
            self.save()
        active = max((s.at for s in self.watcher.sessions.values()), default=0)
        self.usage_lines = [self.usage.left(kind, now, active) for kind in WINDOWS]
        charge = tuple(left for left, _ in self.usage_lines) if self.charging.get() else ()
        if self.fresh_only.get() and now - self.usage.newest() > FRESH:
            charge = ()
        if charge != self.charge:
            self.charge, self.batteries = charge, []
            drawn = [draw_battery(WINDOWS[kind][1], left, max(self.scale, 0.8), self.battery_size.get()) for kind, left in zip(WINDOWS, charge)]
            gap = round(4 * self.scale)
            x = max(0, round(PAPER * self.scale - (sum(b.width for b in drawn) + gap) / 2))
            for b in drawn:
                self.batteries.append((None, b, x, round(BATTERY_TOP * self.scale)))
                x += b.width + gap
            self.refresh(True)

    def show_usage(self, x, y):
        menu = tk.Menu(self.root, tearoff=False)
        for _, line in self.usage_lines:
            menu.add_command(label=line)
        menu.tk_popup(x, y)

    def toggle_usage(self):
        self.charge = None
        self.check_usage()
        self.save()

    def set_browsers(self, on):
        self.config["browser_music"] = self.listener.browsers = on
        self.save()

    def pick_music(self, x, y):
        """Offer what is making sound now, so nobody has to know a program's file name."""
        try:
            playing = sorted({name for name, _ in music.sounds() if name and not self.listener.counts(name) and name not in music.BROWSERS})
        except OSError:
            playing = []
        menu = tk.Menu(self.root, tearoff=False)
        for name in playing:
            menu.add_command(label=f"Add  {name}", command=lambda name=name: self.set_music(name, True))
        if not playing:
            menu.add_command(label="Play something in the app first, then click here again", state="disabled")
        if self.listener.added:
            menu.add_separator()
            for name in sorted(self.listener.added):
                menu.add_command(label=f"Remove  {name}", command=lambda name=name: self.set_music(name, False))
        menu.tk_popup(x, y)

    def set_music(self, name, on):
        (self.listener.added.add if on else self.listener.added.discard)(name)
        self.config["music_apps"] = sorted(self.listener.added)
        self.save()

    def check_updates(self, button):
        """Only ever when you press it."""
        def say(text, ready=True):
            if button.winfo_exists():
                button.configure(text=text, state="normal" if ready else "disabled")

        def checked(latest):
            say("Check for updates")
            if isinstance(latest, Exception):
                messagebox.showerror("Clippy", f"I couldn't check for updates: {latest}")
            elif not latest:
                messagebox.showinfo("Clippy", "You have the newest version.")
            elif updater.is_working_copy():
                messagebox.showinfo("Clippy", f"Version {latest} is on GitHub. This is the copy I'm being worked on in, so I won't write over it.")
            elif any(c.turn for c in self.chat.conversations):
                messagebox.showinfo("Clippy", "There's a new version, but Claude is still working in one of your chats. Try again when it's done.")
            elif messagebox.askyesno("Clippy", f"Version {latest} is out. Get it from GitHub and restart me?\n\nYour settings, chats and notes stay."):
                say("Updating\u2026", False)
                self.chat.run_quietly(updater.install, done)

        def done(result):
            say("Check for updates")
            if isinstance(result, Exception):
                messagebox.showerror("Clippy", f"The update didn't work: {result}")
                return
            self.save()
            updater.start_again()
            self.chat.shut_down()
            self.root.destroy()

        say("Checking\u2026", False)
        self.chat.run_quietly(updater.newer, checked)

    def open_settings(self):
        if self.settings and self.settings.winfo_exists():
            self.settings.deiconify()
            self.settings.lift()
            self.settings.focus_force()
            return
        self.settings = win = tk.Toplevel(self.root)
        win.title("Clippy settings")
        win.resizable(False, False)
        try:
            win.iconbitmap(HERE / "icon.ico")
        except tk.TclError:
            pass
        pad = round(12 * self.dpi)
        body = ttk.Frame(win, padding=pad)
        body.pack(fill="both", expand=True)

        def section(title):
            box = ttk.LabelFrame(body, text=title, padding=pad)
            box.pack(fill="x", pady=(0, pad))
            return box

        def option(box, text, variable, command):
            button = ttk.Checkbutton(box, text=text, variable=variable, command=command)
            button.pack(anchor="w", pady=2)
            return button

        box = section("Size")
        for value, text in ((1.0, "Small"), (1.5, "Medium"), (2.0, "Large")):
            ttk.Radiobutton(box, text=text, value=value, variable=self.size, command=self.resize).pack(side="left", padx=(0, pad))
        box = section("What he does")
        option(box, "Show speech balloons", self.talk, self.save)
        option(box, "Keep headphones on while music plays", self.phones, self.save)
        web = tk.BooleanVar(win, self.listener.browsers)
        option(box, "Count sound from web browsers as music (YouTube Music, Spotify in a tab...)", web, lambda: self.set_browsers(web.get()))
        add = ttk.Button(box, text="Add a music app\u2026")
        add.configure(command=lambda: self.pick_music(add.winfo_rootx(), add.winfo_rooty() + add.winfo_height()))
        add.pack(anchor="w", pady=(4, 0))
        box = section("Chat window")
        for label, names, now, act in (
                ("Size of text:", list(SIZES), self.config.get("chat_size") or "Normal", self.chat.set_size),
                ("Size of project icons:", list(ICON_SIZES), self.config.get("icon_size") or "Medium", self.chat.set_icon_size),
                ("Projects in order of:", ["Newest", "A to Z"], "A to Z" if self.config.get("by_name") else "Newest",
                 lambda name: self.chat.set_order(name == "A to Z"))):
            row = ttk.Frame(box)
            row.pack(anchor="w", pady=2)
            ttk.Label(row, text=label).pack(side="left", padx=(0, pad))
            picked = tk.StringVar(win, now)
            for name in names:
                ttk.Radiobutton(row, text=name, value=name, variable=picked,
                                command=lambda act=act, name=name: act(name)).pack(side="left", padx=(0, pad))
            row.picked = picked
        self.dark.set(self.chat.dark)
        option(box, "Dark chat window", self.dark, self.chat.switch_dark)
        glow = tk.BooleanVar(win, self.config.get("glow", True))
        option(box, "Pulsing green line beside projects Claude is working on", glow, lambda: (self.config.update(glow=glow.get()), self.save()))
        option(box, "Dark speech balloons (red, amber and green ones stay)", self.dark_notes, lambda: (self.save(), self.update_balloon()))
        box = section("Usage batteries")
        lines = ttk.Label(box, justify="left")

        def changed():
            old.state(["!disabled" if self.charging.get() else "disabled"])
            self.toggle_usage()

        option(box, "Show what is left of my 5-hour and weekly limits", self.charging, changed)
        old = option(box, "Hide them when the reading is over 30 minutes old", self.fresh_only, changed)
        old.state(["!disabled" if self.charging.get() else "disabled"])
        row = ttk.Frame(box)
        row.pack(anchor="w", pady=2)
        ttk.Label(row, text="Battery size:").pack(side="left", padx=(0, pad))
        for name in BATTERY_SIZES:
            ttk.Radiobutton(row, text=name, value=name, variable=self.battery_size, command=self.toggle_usage).pack(side="left", padx=(0, pad))
        lines.pack(anchor="w", pady=(pad // 2, 0))

        def keep_current():
            if win.winfo_exists():
                lines.configure(text="\n".join(line for _, line in self.usage_lines))
                win.after(3000, keep_current)

        keep_current()
        foot = ttk.Frame(body)
        foot.pack(fill="x")
        ttk.Button(foot, text="Close", command=win.destroy).pack(side="right")
        update = ttk.Button(foot, text="Check for updates")
        update.configure(command=lambda: self.check_updates(update))
        update.pack(side="left")
        ttk.Label(foot, text=f"Version {updater.here()}").pack(side="left", padx=pad)
        win.bind("<Escape>", lambda e: win.destroy())

    def count(self):
        """Work out the badges on his corner."""
        found = self.watcher.tally(self.seen, self.since)
        view, chat = viewed_title(), self.chat.viewed()
        looked_at = [(sid, at) for sid, at, name, _ in found["finished"] if name == view or sid == chat]
        if looked_at:
            self.seen.update(looked_at)
            self.save()
            found["finished"] = [f for f in found["finished"] if f[0] not in self.seen]
        for sid, at, title, approve in self.chat.waiting():
            for kind in ("approve", "ask"):
                found[kind] = [f for f in found[kind] if f[0] != sid]
            found["approve" if approve else "ask"].insert(0, (sid, at, title, "wants your OK" if approve else "has a question"))
        self.waiting = found
        self.chat.set_working(self.watcher.working())
        self.chat.set_badges({item[0]: (kind, item) for kind in reversed(BADGES) for item in found[kind]})
        counts = tuple((kind, len(found[kind])) for kind in BADGES if found[kind])
        if counts != self.counts:
            self.counts, self.pills = counts, []
            y = BADGE_TOP * self.scale
            for kind, n in counts:
                pill = draw_badge(kind, n, max(self.scale, 0.8))
                x = round(CELL * self.scale) - pill.width - 1
                self.pills.append((kind, pill, x, round(y)))
                y += pill.height + 2
            self.refresh(True)

    def badge_at(self, x, y):
        return next((kind or "usage" for kind, pill, left, top in self.pills + self.batteries
                     if left <= x < left + pill.width and top <= y < top + pill.height), None)

    def open_badge(self, kind, x, y, items=None):
        """List what a badge counts; picking one goes to it. `items` are only those of one project."""
        items = self.waiting.get(kind, []) if items is None else items
        menu = tk.Menu(self.root, tearoff=False)
        menu.add_command(label={"approve": "Needs your OK", "ask": "Has a question for you", "finished": "Finished"}[kind], state="disabled")
        for sid, at, name, text in items[:15]:
            label = short(name, 40) if kind == "finished" else f"{short(name, 34)}:  {short(text, 70)}"
            menu.add_command(label=label, command=lambda sid=sid, at=at: self.go(kind, sid, at))
        if kind != "approve":
            menu.add_separator()
            menu.add_command(label="Clear these", command=lambda: self.clear(items))
        menu.tk_popup(x, y)

    def clear(self, items):
        self.seen.update((sid, at) for sid, at, *_ in items)
        self.save()
        self.count()

    def go(self, kind, sid, at):
        """Bring up that very session: in the Claude app if it is open there, else in Clippy's own chat."""
        if kind == "finished":
            self.clear([(sid, at)])
        host = str((self.watcher.open.get(sid) or {}).get("hostSessionId") or "")
        if re.fullmatch(r"local_[\w-]+", host):
            os.startfile(f"claude://code/continue?session={host}")
            self.root.after(700, self.show_claude)  # in case the app has such links turned off
        else:
            self.chat.open_session(sid)

    def watch(self):
        self.notice()
        self.root.after(400, self.watch)

    def listen(self):
        """Follows the music: about 20 times a second while it plays, a few times a second otherwise."""
        now = time.time()
        self.beat.hear(self.listener.level(now), now)
        if self.beat.on != self.listening:
            self.listening = self.beat.on
            self.notice()
        if self.listening or self.look:
            self.refresh()
        self.root.after(50 if self.listening else 250, self.listen)

    def wearing(self):
        """Headphones stay on whatever he does, while music plays."""
        return self.listening and self.phones.get()

    def say(self, text, seconds):
        self.say_text, self.say_until = text, time.time() + seconds
        self.update_balloon()

    def update_balloon(self):
        if self.leaving:
            return self.balloon.hide()
        text, title = (self.text, self.title) if self.talk.get() else (None, None)
        plain = DARK if self.dark_notes.get() else PLAIN
        colours = COLOURS.get(self.state, plain)
        if colours == RED and re.search("question|answer", self.text or ""):
            colours = AMBER
        if time.time() < self.say_until:
            text, title, colours = self.say_text, None, plain
        if not text:
            return self.balloon.hide()
        head = (self.x + round(HEAD[0] * self.scale), self.y + round(HEAD[1] * self.scale))
        self.balloon.show(text, title, head, self.screen(), colours)

    # animation
    def play(self, name):
        if self.leaving:
            return
        backwards = name == "arrive"
        frames, times = self.art.get("leave" if backwards else name)
        had = self.look is not None
        self.name, self.i = name, PHONES_ON if name == "music" and had else 0
        self.frames, self.times = (frames[::-1], times[::-1]) if backwards else (frames, times)
        self.started, self.rest_until, self.hurry = time.time(), 0, False

    def point(self):
        window = claude_window()
        if not window:
            return "watch front"
        dx = window[1] - (self.x + CELL * self.scale / 2)
        dy = window[2] - (self.y + CELL * self.scale / 2)
        if abs(dx) >= abs(dy):
            return "point right" if dx > 0 else "point left"
        return "point down" if dy > 0 else "point up"

    def finished(self):
        """Whether he has acted out the moment and is just standing around."""
        once, repeat = CAST[self.state]
        return not repeat and self.step >= len(once)

    def choose(self):
        """The next animation for what is going on."""
        once, repeat = CAST[self.state]
        if self.finished():
            dx = self.root.winfo_pointerx() - (self.x + CELL * self.scale / 2)
            if abs(dx) > 250 and random.random() < 0.4:  # glance towards your mouse
                return "watch right" if dx > 0 else "watch left"
            return "santa" if time.localtime().tm_mon == 12 else "idle"
        name = once[self.step] if self.step < len(once) else repeat[(self.step - len(once)) % len(repeat)]
        self.step += 1
        return self.point() if name == "point" else name

    def fits(self):
        """Whether what is playing still suits what Claude is doing."""
        if self.leaving or self.name in ("arrive", "wakeup"):
            return True
        once, repeat = CAST[self.state]
        names = once + repeat
        return (self.name in names or "point" in names and self.name.startswith("point")
                or self.name in STANDING and self.finished())

    def draw(self):
        self.show(self.name, self.frames[self.i], self.i)

    def show(self, name, frame, i):
        self.shown, self.look = (name, frame, i), None
        self.refresh(True)

    def refresh(self, always=False):
        """Draw the current frame with whatever the music adds: headphones, the beat, the lines."""
        if not self.shown:
            return
        name, frame, i = self.shown
        pulse = self.beat.pulse if self.listening else 0
        lines, dip = math.ceil(pulse * 3 - 0.2), round(pulse * 4)
        if name == "music" and PHONES_ON <= i < PHONES_OFF:
            look = "groove", lines, dip
        elif self.wearing() and name != "music":
            look = "headphones", lines, round(pulse * 2)
        else:
            look = None
        if look == self.look and not always:
            return
        self.look = look
        if look and look[0] == "groove":
            frame = self.art.get("groove")[0][dip]
            if lines:
                frame = self.art.wear(frame, f"lines {lines}", LISTENING, dip * 1.5)
        elif look:
            places = self.art.places.get("leave" if name == "arrive" else name)
            place = places and places[len(places) - 1 - i if name == "arrive" else i]
            if place:
                frame = self.art.wear(frame, f"headphones {lines}", place, look[2])
        if self.pills or self.batteries:
            frame = frame.copy()
            for _, pill, x, y in self.pills + self.batteries:
                frame.paste(pill.convert("RGB"), (x, y), pill.getchannel("A"))
        self.paint(frame)

    def paint(self, frame):
        if self.photo is None:
            self.photo = ImageTk.PhotoImage(frame)
            self.label.configure(image=self.photo)
        else:
            self.photo.paste(frame)

    def tick(self):
        now = time.time()
        if self.was_x is not None and not self.leaving and self.swing():
            self.root.after(33, self.tick)
            return
        if self.rest_until > now and self.fits():
            self.root.after(120, self.tick)
            return
        if self.i >= len(self.frames):
            if self.leaving:
                self.root.destroy()
                return
            calm = self.state in ("waiting", "ask") or self.finished()
            if calm and not self.rest_until and self.fits():
                self.rest_until = now + (1.5 if self.state in ("waiting", "ask") else random.uniform(2, 6))
                self.root.after(120, self.tick)
                return
            self.play(self.choose())
        self.draw()
        delay = self.times[self.i]
        # When Claude has moved on, fast-forward to the end instead of cutting the pose.
        if not self.hurry and not self.fits() and (now - self.started > 1.2 or self.state in ("waiting", "ask", "mail", "party", "done", "big_done")):
            self.hurry = True
        if self.name == "music" and PHONES_ON <= self.i < PHONES_OFF:
            if self.fits():
                self.i, delay = PHONES_ON, 100  # refresh() does the moving, to the beat
            elif self.wearing():
                self.i = len(self.frames)  # straight to the next move, keeping them on
            else:
                self.i, delay = PHONES_OFF, 30
        elif self.name == "music" and self.i >= PHONES_OFF:
            self.i, delay = self.i + 1, 40
        elif self.hurry:
            last = len(self.frames) - 1
            self.i = min(self.i + 4, last) if self.i < last else last + 1
            delay = 30
        else:
            self.i += 1
            if self.name == "sleep" and self.i > SLEEP_LOOP[1]:
                self.i, delay = SLEEP_LOOP[0], 200
        self.root.after(delay, self.tick)

    def leave(self):
        busy = sum(1 for c in self.chat.conversations if c.turn)
        if busy and not messagebox.askyesno("Clippy", "Claude is still working on something in your chats. Stop it and leave?"):
            return
        self.chat.shut_down()
        self.config["away"] = True  # the mod won't bring him back until he's started by hand
        self.save()
        self.play("leave")
        self.leaving = True
        self.balloon.hide()


def main():
    parser = argparse.ArgumentParser()
    base = os.environ.get("CLAUDE_CONFIG_DIR") or Path.home() / ".claude"
    parser.add_argument("--projects", default=Path(base) / "projects", help="folder of Claude Code transcripts")
    args = parser.parse_args()
    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel.CreateMutexW(None, False, "ClippyClaudeCompanion")
    if ctypes.get_last_error() == 183:
        sys.exit("Clippy is already running.")
    try:
        ctypes.windll.shcore.SetProcessDpiAwareness(1)
    except (AttributeError, OSError):
        pass
    Clippy(Watcher(args.projects)).root.mainloop()


if __name__ == "__main__":
    main()
