"""Clippy's chat window: your projects and conversations, without opening the Claude app.

Reads the conversations Claude Code saves under ~/.claude/projects. To send a message it runs
Claude Code itself (claude -p) in that conversation's folder for one turn, with permission
questions shown in the window. It never reads or stores your sign-in; Claude Code keeps that.
"""
import ctypes
import json
import mmap
import math
import os
import queue
import re
import shutil
import subprocess
import threading
import time
import tkinter as tk
from datetime import datetime
from pathlib import Path
from tkinter import filedialog, messagebox, simpledialog, ttk
from urllib.parse import urlencode

from PIL import Image, ImageTk

import built
import dock
import icons
import ideas
import notes
import search

HERE = Path(__file__).resolve().parent
NO_PROJECT = "No project"
BEIGE, BLUE, CREAM = "#ece9d8", "#1f5fd0", "#ffffe1"
DARK = {BEIGE: "#26272b", CREAM: "#3a3524", BLUE: "#1b3f86", "#55553f": "#b9b9ae"}
COLOURS = {  # for a project's bar: light mode, dark mode, and the dot in the menu
    "Gold": ("#ffe08a", "#7a5c00", "#e0a800"), "Red": ("#ffc2bc", "#7d2620", "#d93a2f"), "Orange": ("#ffd0a3", "#7f4310", "#ea7a1c"),
    "Green": ("#bfe8b8", "#22602f", "#2fa84a"), "Teal": ("#b0e6e2", "#155e5b", "#1f9e98"), "Blue": ("#bcd9ff", "#214a86", "#3f7fd6"),
    "Purple": ("#dcc9fa", "#51338a", "#8a5cc2"), "Pink": ("#ffc9e3", "#7c2c58", "#d9569a"), "Grey": ("#d3d3d0", "#4a4c53", "#8d8f96"),
}
SIZES = {"Normal": 1.0, "Large": 1.25, "Extra large": 1.6}  # of everything in the window
ICON_SIZES = {"Small": 19, "Medium": 26, "Large": 34, "Huge": 46}  # of the projects' pictures, whatever size the text is
zoom = 1.0


def pt(size):
    return round(size * zoom)


PAGE, INK, BUTTON = "#1b1c1f", "#e6e6e3", "#3b3d44"  # dark mode
MODES = {"Ask me first": "manual", "Edits are fine": "acceptEdits", "Auto": "auto", "Only plan": "plan"}
HIDDEN = re.compile(r"<(system-reminder|local-command-[a-z]+|command-[a-z]+|ide_[a-z_]+)>.*?</\1>", re.S)
NO_WINDOW = 0x08000000
NEW_CONSOLE = 0x00000010


UPLOAD = """Please put this project on GitHub as a new {seen} repository called "{name}", so that {who}.

Work through it in this order:
1. Look through the project: what it is, how it is run, and what it depends on.
2. Check every file that would go up, and any git history, for passwords, keys, tokens, email addresses, personal paths, private notes and chats, and for files that belong to someone else. Leave out what should not go up, with a .gitignore, and never delete my files. Notes made by Clippy (the notes folder) stay out.
3. Fix whatever would stop it working on another computer, such as paths that only exist here, and check that it still works.
4. Write a clear README: what it does, what is needed, how to install it step by step, and how to use it. Don't choose a licence for me: ask.
5. Show me a short list of what will go up and anything I should know, and wait for my OK.
6. Then create the repository with the GitHub CLI (gh) and push it. If it is already on GitHub, tell me before changing anything. Give me the link at the end."""


def darken(widget):
    """Give a finished window, or part of one, its dark colours."""
    kind = widget.winfo_class()
    if not isinstance(widget, ttk.Widget) and kind != "Menu":
        if kind == "Button":
            widget.configure(bg=BUTTON, fg=INK, activebackground="#50535c", activeforeground="white", disabledforeground="#85868c")
        elif kind == "Menubutton":
            widget.configure(bg=BUTTON, fg=INK, activebackground="#50535c", activeforeground="white", highlightthickness=0)
        elif kind == "Text":
            widget.configure(bg=PAGE, fg=INK, insertbackground=INK)
        elif kind == "Entry":
            widget.configure(bg=PAGE, fg=INK, insertbackground=INK, readonlybackground="#2e3035")
        else:
            back = str(widget.cget("bg"))
            if back in DARK:
                widget.configure(bg=DARK[back])
            if kind in ("Label", "Radiobutton", "Checkbutton"):
                fore = str(widget.cget("fg"))
                widget.configure(fg="white" if fore == "white" else DARK.get(fore, INK))
            if kind in ("Radiobutton", "Checkbutton"):
                widget.configure(selectcolor=PAGE, activebackground=DARK.get(back, back), activeforeground="white")
            if kind == "Frame" and int(str(widget.cget("highlightthickness"))):
                widget.configure(highlightbackground="#6b5f2e")
    if kind == "Toplevel":
        widget.update_idletasks()
        on = ctypes.c_int(1)  # the title bar
        ctypes.windll.dwmapi.DwmSetWindowAttribute(ctypes.c_void_p(int(widget.frame(), 16)), 20, ctypes.byref(on), 4)
    for child in widget.winfo_children():
        darken(child)


# ---------------------------------------------------------------- Claude Code on disk

def find_claude():
    """The newest Claude Code program: the one the desktop app keeps, or an installed one."""
    base = Path(os.environ.get("LOCALAPPDATA", ""))
    found = list(base.glob("Claude-Data/*/claude-code/*/*/claude.exe"))
    found += base.glob("Packages/Claude_*/LocalCache/*/Claude*/claude-code/*/*/claude.exe")
    if found:
        return str(max(found, key=lambda p: ([int(n) for n in re.findall(r"\d+", p.parts[-3])], p.stat().st_mtime)))
    return shutil.which("claude")


def clean_env():
    """Without variables of a Claude session that may have started Clippy."""
    return {k: v for k, v in os.environ.items() if not k.upper().startswith(("CLAUDE", "ANTHROPIC"))}


def open_in_app(config_dir):
    """Ids of the conversations a running Claude app or terminal holds open."""
    ids = set()
    for path in Path(config_dir).glob("sessions/*.json"):
        try:
            data = json.loads(path.read_text("utf-8"))
            handle = ctypes.windll.kernel32.OpenProcess(0x1000, False, int(data["pid"]))
            if handle:
                code = ctypes.c_ulong()
                ctypes.windll.kernel32.GetExitCodeProcess(handle, ctypes.byref(code))
                ctypes.windll.kernel32.CloseHandle(handle)
                if code.value == 259:
                    ids.add(data["sessionId"])
        except (OSError, ValueError, KeyError, TypeError):
            pass
    return ids


FINISHED = {"completed", "complete", "finished", "done", "resolved"}  # sidebar sections in the Claude app


def app_data():
    """Folders where the Claude app may keep its own files."""
    local, roaming = Path(os.environ.get("LOCALAPPDATA", "")), Path(os.environ.get("APPDATA", ""))
    return [*local.glob("Claude-Data/*/"), *roaming.glob("Claude/"), *local.glob("Packages/Claude_*/LocalCache/Roaming/Claude/")]


def app_link(sid):
    """The link that opens a conversation in the Claude app."""
    for folder in app_data():
        for saved in folder.glob("claude-code-sessions/*/*/local_*.json"):
            try:
                known = json.loads(saved.read_text("utf-8"))
                if known.get("cliSessionId") == sid and not known.get("isArchived"):
                    return f"claude://code/continue?session={saved.stem}"
            except (OSError, ValueError, AttributeError):
                pass
    return "claude://resume?" + urlencode({"session": sid})  # archived there, or never opened there: the app brings it in


class Sections:
    """Which conversations you filed under a section such as "Finished" in the Claude app's sidebar. Only reads."""

    def __init__(self):
        self.stamp, self.at, self.ids = None, 0, set()

    def read(self):
        local, roaming = Path(os.environ.get("LOCALAPPDATA", "")), Path(os.environ.get("APPDATA", ""))
        files = [*local.glob("Claude-Data/*/claude_desktop_config.json"), *roaming.glob("Claude/claude_desktop_config.json"),
                 *local.glob("Packages/Claude_*/LocalCache/Roaming/Claude/claude_desktop_config.json")]
        stamp = [(str(f), f.stat().st_mtime_ns) for f in files]
        if stamp == self.stamp and time.time() - self.at < 60:
            return self.ids
        ids = set()
        for file in files:
            try:
                scopes = json.loads(file.read_text("utf-8"))["preferences"]["epitaxyPrefs"]["dframe-group-scopes"]
                for scope in scopes.values():
                    wanted = {g["id"] for g in scope.get("groups", []) if g.get("name", "").strip().lower() in FINISHED}
                    hosts = {k.split(":")[-1] for k, g in scope.get("assignments", {}).items() if g in wanted}
                    for saved in file.parent.glob("claude-code-sessions/*/*/local_*.json") if hosts else ():
                        if saved.stem in hosts:
                            ids.add(json.loads(saved.read_text("utf-8")).get("cliSessionId"))
            except (OSError, ValueError, KeyError, TypeError, AttributeError):
                if self.ids:
                    return self.ids  # half written, or laid out differently; keep what was known
        self.stamp, self.at, self.ids = stamp, time.time(), ids - {None}
        return self.ids


class FileOperation(ctypes.Structure):
    _fields_ = [("window", ctypes.c_void_p), ("what", ctypes.c_uint), ("source", ctypes.c_void_p), ("target", ctypes.c_void_p),
                ("flags", ctypes.c_ushort), ("aborted", ctypes.c_int), ("names", ctypes.c_void_p), ("title", ctypes.c_wchar_p)]


def recycle(paths):
    """Send files to the Recycle Bin. Windows asks first if something is too big for it."""
    names = ctypes.create_unicode_buffer("\0".join(str(p) for p in paths) + "\0")
    job = FileOperation(None, 3, ctypes.addressof(names), None, 0x4454)  # delete; undoable, quiet, but warn before a real delete
    failed = ctypes.windll.shell32.SHFileOperationW(ctypes.byref(job))
    if failed or job.aborted:
        raise OSError("Windows couldn't move it to the Recycle Bin.")


def prompt_text(message):
    content = message.get("content")
    if isinstance(content, list):
        content = "\n".join(str(b.get("text") or "") for b in content if isinstance(b, dict) and b.get("type") == "text")
    return HIDDEN.sub("", content or "").strip()


def tool_line(name, args):
    args = args if isinstance(args, dict) else {}
    file = args.get("file_path") or args.get("notebook_path")
    what = args.get("description") or (os.path.basename(str(file)) if file else None) or args.get("pattern") \
        or args.get("query") or args.get("url") or ""
    name = name.split("__")[-1].replace("_", " ") if name.startswith("mcp__") else name
    return f"{name}: {' '.join(str(what).split())[:100]}" if what else name


def items_from(entry):
    """What one saved or streamed message adds to the chat, as (kind, text)."""
    message = entry.get("message") or {}
    if entry.get("isSidechain") or entry.get("isMeta") or entry.get("isCompactSummary") or entry.get("parent_tool_use_id"):
        return []
    if entry.get("type") == "user":
        text = prompt_text(message)
        return [("you", text)] if text and not text.startswith("[Request interrupted") else []
    if entry.get("type") != "assistant" or not isinstance(message.get("content"), list):
        return []
    out = []
    for block in message["content"]:
        if block.get("type") == "text" and (block.get("text") or "").strip():
            out.append(("claude", block["text"].strip()))
        elif block.get("type") == "tool_use" and not block.get("name", "").startswith("mcp__ccd_"):
            out.append(("tool", tool_line(block.get("name", ""), block.get("input"))))
    return out


def load_items(path, limit=8_000_000):
    items = []
    with open(path, "rb") as f:
        size = f.seek(0, 2)
        f.seek(max(0, size - limit))
        if size > limit:
            f.readline()
        for line in f:
            if b'"type":"user"' in line or b'"type":"assistant"' in line:
                try:
                    items += items_from(json.loads(line))
                except (ValueError, AttributeError, TypeError):
                    pass
    return items[-250:], size


class Conversation:
    def __init__(self, cwd, sid=None, path=None, title=None, when=0):
        self.cwd, self.sid, self.path, self.title, self.when = cwd, sid, path, title, when
        self.items, self.size = [], -1
        self.partial = ""
        self.turn = None
        self.asks = []
        self.unread = 0  # when a reply arrived that hasn't been looked at
        self.draft = ""
        self.filed = None  # the project you put it in, if not the folder it works in
        self.note = None  # shown while it is still empty

    @property
    def project(self):
        """(sorting key, name shown)"""
        if self.filed:
            return self.filed.lower(), NO_PROJECT if self.filed == "~" else os.path.basename(self.filed) or self.filed
        cwd = self.cwd or ""
        low = cwd.lower().replace("/", "\\")
        if not cwd or "\\scratch-workspaces\\" in low or low == str(HERE / "chats").lower():
            return "~", NO_PROJECT
        for mark in ("\\.claude\\worktrees\\", "\\.claude-worktrees\\"):
            if mark in low:
                cwd = cwd[: low.index(mark)]
        cwd = cwd.rstrip("\\/")
        return cwd.lower(), os.path.basename(cwd) or cwd


def moved_to(path):
    """The folder a conversation's file is filed under now, when it began in another one."""
    with open(path, "rb") as f, mmap.mmap(f.fileno(), 0, access=mmap.ACCESS_READ) as data:
        at = len(data)
        for _ in range(500):  # shortcut: gives up after 500 mentions of other folders, raise it if a moved chat is still misplaced
            at = data.rfind(b'"cwd":"', 0, at)
            if at < 0:
                return None
            try:
                cwd = json.loads(data[at + 6:data.find(b'"', at + 7) + 1])
            except ValueError:
                continue
            if re.sub(r"[^A-Za-z0-9]", "-", cwd) == path.parent.name:
                return cwd


def read_info(path):
    """A conversation's folder and title, from the start and end of its file."""
    with open(path, "rb") as f:
        size = f.seek(0, 2)
        f.seek(0)
        head = f.read(200_000)
        f.seek(max(0, size - 200_000))
        tail = f.read() if size > 200_000 else b""
    cwd = first_cwd = custom = auto = first = None
    for line in (head + b"\n" + tail).split(b"\n"):
        if not (b'"cwd"' in line or b"-title" in line):
            continue
        try:
            e = json.loads(line)
        except ValueError:
            continue
        if e.get("type") == "custom-title":
            custom = e.get("customTitle") or custom
        elif e.get("type") == "ai-title":
            auto = e.get("aiTitle") or auto
        if e.get("cwd"):
            first_cwd = first_cwd or e["cwd"]
            # Claude Code finds a conversation by the folder its file is filed under.
            if not cwd and re.sub(r"[^A-Za-z0-9]", "-", e["cwd"]) == path.parent.name:
                cwd = e["cwd"]
        if not first and e.get("type") == "user" and not e.get("isMeta") and not e.get("isSidechain"):
            first = prompt_text(e.get("message") or {})
    if first_cwd and not cwd:
        cwd = moved_to(path)
    if custom == "Untitled session":
        custom = None
    title = custom or auto or first
    return cwd or first_cwd, " ".join(title.split())[:80] if title else None


# ---------------------------------------------------------------- talking to Claude Code

class Turn:
    """One message and everything Claude does to answer it."""

    def __init__(self, exe, conversation, text, mode, fork, events, also=()):
        self.conversation, self.events = conversation, events
        self.stopped = False
        args = [exe, "-p", "--input-format", "stream-json", "--output-format", "stream-json", "--verbose",
                "--include-partial-messages", "--permission-prompt-tool", "stdio", "--permission-mode", mode]
        if conversation.sid:
            args += ["--resume", conversation.sid]
            if fork:
                args += ["--fork-session", "--name", conversation.title]
        if also:
            args += ["--add-dir", *also]
        self.lock = threading.Lock()
        self.process = subprocess.Popen(
            args, cwd=conversation.cwd, env=clean_env(), stdin=subprocess.PIPE, stdout=subprocess.PIPE,
            stderr=subprocess.PIPE, text=True, encoding="utf-8", errors="replace", creationflags=NO_WINDOW)
        self.errors = []
        threading.Thread(target=self.read_errors, daemon=True).start()
        threading.Thread(target=self.read, daemon=True).start()
        self.send({"type": "user", "message": {"role": "user", "content": text}})

    def send(self, data):
        with self.lock:
            try:
                self.process.stdin.write(json.dumps(data) + "\n")
                self.process.stdin.flush()
            except (OSError, ValueError):
                pass  # it has already ended; read() reports that

    def read_errors(self):
        for line in self.process.stderr:
            self.errors = (self.errors + [line.strip()])[-5:]

    def read(self):
        finished = False
        for line in self.process.stdout:
            try:
                data = json.loads(line)
            except ValueError:
                continue
            self.events.put((self, data))
            if data.get("type") == "result":
                finished = True
                with self.lock:
                    try:
                        self.process.stdin.close()
                    except OSError:
                        pass
        self.process.wait()
        error = None if finished or self.stopped else " ".join(self.errors) or "Claude Code closed unexpectedly."
        self.events.put((self, {"type": "ended", "error": error}))

    def answer(self, request_id, response):
        self.send({"type": "control_response",
                   "response": {"subtype": "success", "request_id": request_id, "response": response}})

    def stop(self):
        self.stopped = True
        self.send({"type": "control_request", "request_id": "clippy-stop", "request": {"subtype": "interrupt"}})
        threading.Timer(6, self.kill).start()

    def kill(self):
        if self.process.poll() is None:
            subprocess.run(["taskkill", "/T", "/F", "/PID", str(self.process.pid)],
                           capture_output=True, creationflags=NO_WINDOW)


# ---------------------------------------------------------------- the window

class Chat:
    def __init__(self, root, projects, config, save, exe=None):
        self.index = search.Index(HERE / "search")
        self.dock, self.docked, self.following = dock.Dock(lambda: self.claude_window()), False, False
        self.root, self.projects, self.config, self.save = root, Path(projects), config, save
        self.exe = exe or find_claude()
        self.signed_in = None
        self.events = queue.Queue()
        self.conversations = []
        self.known = {}  # path -> (size, conversation)
        self.current = None
        self.win = None
        self.wanted = None  # a conversation to show once it has been found
        self.scanning = False
        self.sections, self.pictures = Sections(), {}
        self.working, self.bars, self.glowing = set(), {}, False
        self.spots = {}  # where the badges are in a heading's picture
        self.badges = {}  # session -> (kind, what Clippy knows about it): the same ones as on his corner
        self.ideas = ideas.Ideas(self)
        self.pump()

    # what Clippy should act out
    def status(self):
        """(key, state, text, title) when the chat has something for Clippy, else None."""
        for c in self.conversations:
            if c.asks and not self.looking_at(c):
                request = c.asks[0][1]
                asks = request.get("tool_name") == "AskUserQuestion"
                return (id(c), c.asks[0][0]), "ask", ("Claude has a question for you. Click me!" if asks else
                                                      "Claude needs your OK. Click me!"), c.title
        for c in self.conversations:
            if c.unread and time.time() - c.unread < 25:
                reply = next((t for k, t in reversed(c.items) if k in ("claude", "error")), "")
                reply = " ".join(re.sub(r"[*`#]", "", reply).split())
                return (id(c), c.unread), "mail", reply if len(reply) < 140 else reply[:139] + "…", c.title
        for c in self.conversations:
            if c.turn and c.partial:
                return (id(c), "type"), "type", "Claude is writing back…", c.title
        return None

    def waiting(self):
        """(session id, when, title, is it an approval) for each conversation here that is stopped on you."""
        return [(c.sid or str(id(c)), time.time(), c.title or "Claude", c.asks[0][1].get("tool_name") != "AskUserQuestion")
                for c in self.conversations if c.asks]

    def viewed(self):
        """The session id of the conversation in front of you here, if any."""
        return self.current.sid if self.current and self.looking_at(self.current) else None

    def open_session(self, sid):
        if self.list_only:
            if sid not in open_in_app(self.projects.parent):
                return os.startfile(app_link(sid))
            self.open()
            self.set_list_only(False)  # it is open in a terminal, so it can only be shown here
        self.open()
        self.wanted = sid
        self.show_wanted()

    def show_wanted(self):
        found = next((c for c in self.conversations if self.wanted and c.sid == self.wanted), None)
        if found:
            self.wanted = None
            self.select(found)

    def is_open(self):
        return self.win is not None and self.win.state() != "withdrawn"

    def looking_at(self, conversation):
        return self.is_open() and self.current is conversation and self.win.focus_displayof() is not None

    # building
    def open(self):
        if self.win is None:
            self.build()
            self.check_sign_in()
            self.refresh_forever()
        self.follow_claude()
        waiting = next((c for c in self.conversations if c.asks), None) \
            or max((c for c in self.conversations if c.unread), key=lambda c: c.unread, default=None)
        if self.docked and not (waiting and waiting.asks):
            self.dock.bring_up()
            return
        self.win.deiconify()
        self.win.lift()
        self.win.focus_force()
        (self.tree if self.list_only else self.entry).focus_set()
        if waiting:
            if waiting.asks:
                self.set_list_only(False)  # it needs an answer, which goes in the chat
            self.select(waiting)

    @property
    def dark(self):
        return bool(self.config.get("dark"))

    def restyle(self, keep=True):
        """Dark mode was switched: draw the window again in its new colours."""
        if self.win is None:
            return
        shown, c = self.is_open(), self.current
        if c:
            c.draft = self.entry.get("1.0", "end-1c")
        if keep and not self.docked:
            self.config[self.place] = self.win.geometry()
        self.win.destroy()
        self.current, self.rows, self.asked, self.shown = None, None, None, None
        self.build()
        if self.signed_in:
            self.banner.pack_forget()
        else:
            self.check_sign_in()
        self.fill_tree()
        if c:
            self.select(c)
            self.root.after(150, lambda: self.text.winfo_exists() and self.text.see("end"))
        if not shown:
            self.win.withdraw()
        if keep:
            self.ideas.redraw()

    @property
    def list_only(self):
        """Just the project list: conversations then open in the Claude app."""
        return bool(self.config.get("list_only"))

    @property
    def place(self):
        """Where the window's size and position are kept; the list has its own."""
        return "list" if self.list_only else "chat"

    # stuck to the Claude window
    def claude_window(self):
        return None  # Clippy hands over his own way of finding it

    def dock_width(self):
        kept = re.match(r"\d+", self.config.get("list") or "")
        return max(int(kept[0]) if kept else 0, round(300 * zoom * self.root.winfo_fpixels("1i") / 96))

    def stick(self):
        if self.dock.state() == "gone":
            messagebox.showinfo("Clippy", "Open the Claude app first, then press this again.", parent=self.win)
            return
        self.config["list"] = self.win.geometry()
        self.config["stuck"] = True
        self.save()
        self.follow_claude()

    def unstick(self, redraw=True):
        """Back to a window of its own, where it is."""
        self.config["stuck"] = False
        width, height, x, y = map(int, re.fullmatch(r"(\d+)x(\d+)\+(-?\d+)\+(-?\d+)", self.win.geometry()).groups())
        self.config["list"] = f"{width - dock.TUCK}x{height}+{x}+{y}"
        self.docked = False
        self.dock.let_go()
        self.win.geometry(self.config["list"])
        self.win.update_idletasks()
        self.save()
        if redraw:
            self.restyle(keep=False)
            self.win.deiconify()
            self.win.lift()

    def follow_claude(self):
        if not self.following:
            self.following = True
            self.follow()

    def follow(self):
        """Runs only while the list is meant to be stuck."""
        if not self.config.get("stuck") or not self.list_only or self.win is None:
            self.following = False
            return
        wait = 1000
        if self.docked or self.is_open():
            state = self.dock.state()
            if state == "gone":
                if self.docked:  # Claude was closed: carry on as a normal window until it is back
                    self.docked = False
                    self.dock.let_go()
                    self.restyle(keep=False)
                    self.win.deiconify()
            elif not self.docked:
                self.docked = True
                self.restyle(keep=False)
                wait = 15
            elif state == "hidden":
                self.dock.uncover()
                if self.is_open():
                    self.win.withdraw()
                wait = 150
            else:
                width = self.dock_width()
                self.dock.make_room(width)
                self.dock.settle(width)
                if not self.is_open():
                    self.win.deiconify()
                    self.dock.front = None
                own = int(self.win.frame(), 16)
                self.dock.attach(own, width)
                self.dock.together(own)
                wait = self.dock.pause()
        self.root.after(wait, self.follow)

    def retake(self):
        if self.win is not None and self.dock.retake(self.tree.winfo_rooty() - self.win.winfo_rooty()):
            self.root.after(15, self.retake)

    def set_list_only(self, on):
        if on == self.list_only:
            return
        if self.docked:
            self.unstick(redraw=False)
        width, height, x, y = map(int, re.fullmatch(r"(\d+)x(\d+)\+(-?\d+)\+(-?\d+)", self.win.geometry()).groups())
        self.config[self.place] = self.win.geometry()
        self.config["list_only"] = on
        kept = re.match(r"\d+", self.config.get(self.place) or "")
        width = int(kept[0]) if kept else round(320 * zoom * self.win.winfo_fpixels("1i") / 96) if on else 900
        self.config[self.place] = f"{width}x{height}+{x}+{y}"  # stays where it is, only wider or narrower
        self.save()
        self.restyle(keep=False)

    def begin(self, c):
        """Show a new conversation here, or begin it in the Claude app when the chat is hidden."""
        if not self.list_only:
            return self.select(c)
        words = {"q": c.draft} if c.draft else {}
        if c.project[0] != "~":
            words["folder"] = c.cwd
        return os.startfile("claude://code/new" + ("?" + urlencode(words) if words else ""))

    def double(self, e):
        target = getattr(self, "nodes", {}).get(self.tree.identify_row(e.y))
        if self.list_only and isinstance(target, Conversation) and target.path:
            self.open_in_claude(target)
            return "break"
        return None

    def set_size(self, name):
        self.config["chat_size"] = name
        self.save()
        self.pictures, self.spots = {}, {}
        self.restyle()

    def icon_size(self):
        """Of a project's picture; never smaller than suits the text."""
        return round(max(19 * zoom, ICON_SIZES.get(self.config.get("icon_size"), ICON_SIZES["Medium"])) * self.root.winfo_fpixels("1i") / 96)

    def set_icon_size(self, name):
        self.config["icon_size"] = name
        self.save()
        self.pictures, self.spots = {}, {}
        self.restyle()

    def set_order(self, by_name):
        self.config["by_name"] = by_name
        self.save()
        if self.win:
            self.sort_button.configure(text="Sort: A–Z" if by_name else "Sort: newest")
            self.fill_tree()

    def switch_dark(self):
        self.config["dark"] = not self.dark
        self.save()
        self.restyle()

    def build(self):
        global zoom
        zoom = SIZES.get(self.config.get("chat_size"), 1.0)
        self.win = win = tk.Toplevel(self.root, bg=BEIGE)
        win.title("Clippy")
        if self.docked:
            win.overrideredirect(True)  # no title bar of its own: Claude's buttons work for both
        size, x, y = re.fullmatch(r"(\d+x\d+)\+(-?\d+)\+(-?\d+)", self.config.get(self.place) or "900x620+200+120").groups()
        left, top, wide, high = (ctypes.windll.user32.GetSystemMetrics(i) for i in (76, 77, 78, 79))
        on_screen = left - 100 < int(x) < left + wide - 200 and top - 20 < int(y) < top + high - 100
        if self.docked:
            win.geometry("{}x{}+{}+{}".format(*self.dock.beside(self.dock_width())))
        else:
            win.geometry(f"{size}+{x}+{y}" if on_screen else size)
        win.minsize(1, 1) if self.docked else win.minsize(round((300 if self.list_only else 620) * zoom ** 1.3), round((300 if self.list_only else 400) * zoom))
        win.protocol("WM_DELETE_WINDOW", self.close)
        win.bind("<Escape>", lambda e: self.close())
        win.bind("<FocusIn>", lambda e: self.seen())
        k = win.winfo_fpixels("1i") / 96 * zoom
        style = ttk.Style(win)
        # Windows' own look ignores colours, so the list and scrollbars borrow plain parts from another theme.
        for part in ("Treeview.field", "Vertical.Scrollbar.trough", "Vertical.Scrollbar.thumb"):
            if "Clippy." + part not in style.element_names():
                style.element_create("Clippy." + part, "from", "clam")
        tree, bar = ("Dark.Clippy.Treeview", "Dark.Clippy.Vertical.TScrollbar") if self.dark else ("Clippy.Treeview", "Vertical.TScrollbar")
        bar_style = bar
        style.configure(tree, font=("Tahoma", pt(9)), rowheight=max(round(25 * k), self.icon_size() + round(6 * k / zoom)))
        if self.dark:
            style.layout(tree, [("Clippy.Treeview.field", {"sticky": "nswe", "children": [("Treeview.treearea", {"sticky": "nswe"})]})])
            style.configure(tree, background=PAGE, fieldbackground=PAGE, foreground=INK, bordercolor="#44464d",
                            lightcolor=PAGE, darkcolor=PAGE)
            style.map(tree, background=[("selected", "#2f5fae")], foreground=[("selected", "white")])
            style.layout(bar, [("Clippy.Vertical.Scrollbar.trough", {"sticky": "ns", "children": [
                ("Clippy.Vertical.Scrollbar.thumb", {"expand": "1", "sticky": "nswe"})]})])
            style.configure(bar, background="#55575f", troughcolor="#26272b", bordercolor="#26272b", lightcolor="#55575f",
                            darkcolor="#55575f", gripcount=0, arrowsize=round(13 * k))
            style.map(bar, background=[("active", "#6d7079")])

        if self.docked:
            win.bind("<Configure>", lambda e: self.dock.covered and self.root.after(30, self.retake) if e.widget is win else None)
        header = tk.Frame(win, bg=BLUE)
        header.pack(fill="x")
        if self.docked:  # the part that lies behind Claude
            tk.Frame(header, bg=BLUE, width=dock.TUCK).pack(side="right", fill="y")
            tk.Frame(win, bg=BEIGE, width=dock.TUCK).pack(side="right", fill="y")
        self.heading = tk.Label(header, bg=BLUE, fg="white", font=("Tahoma", pt(11), "bold"), anchor="w", padx=10, pady=6)
        look = tk.Button(header, text="Light" if self.dark else "Dark", font=("Tahoma", pt(9)), command=self.switch_dark)
        look.pack(side="right", padx=(0, 6), pady=4)
        if self.list_only:
            tk.Button(header, text="Unstick" if self.docked else "Stick to Claude", font=("Tahoma", pt(9)),
                      command=self.unstick if self.docked else self.stick).pack(side="right", padx=(0, 6), pady=4)
        if not self.docked:
            tk.Button(header, text="Show chat" if self.list_only else "Hide chat", font=("Tahoma", pt(9)),
                      command=lambda: self.set_list_only(not self.list_only)).pack(side="right", padx=(0, 6), pady=4)
        for text, command in () if self.list_only else (("Upload to GitHub…", lambda x, y: self.upload_project(self.current.project[0])), ("Fresh start…", self.fresh_menu), ("Move to project…", self.move_menu)):
            button = tk.Button(header, text=text, font=("Tahoma", pt(9)))
            button.configure(command=lambda b=button, c=command: c(b.winfo_rootx(), b.winfo_rooty() + b.winfo_height()))
            button.pack(side="right", padx=(0, 6), pady=4)
        self.heading.pack(side="left", fill="x", expand=True)

        self.banner = tk.Frame(win, bg=CREAM, highlightbackground="#c8b560", highlightthickness=1)
        self.banner_text = tk.Label(self.banner, bg=CREAM, font=("Tahoma", pt(9)), justify="left", anchor="w", wraplength=round(560 * k))
        self.banner_text.pack(side="left", padx=10, pady=8, fill="x", expand=True)
        self.banner_button = tk.Button(self.banner, text="Sign in", font=("Tahoma", pt(9)), command=self.sign_in)
        self.banner_button.pack(side="right", padx=10)

        self.panes = panes = tk.PanedWindow(win, orient="horizontal", bg=BEIGE, sashwidth=6, bd=0)
        panes.pack(fill="both", expand=True, padx=6, pady=6)
        left = tk.Frame(panes, bg=BEIGE)
        bar = tk.Frame(left, bg=BEIGE)
        bar.pack(fill="x", pady=(0, 5))
        tk.Button(bar, text="New chat", font=("Tahoma", pt(9)), command=self.new_chat).pack(side="left")
        tk.Button(bar, text="New project…", font=("Tahoma", pt(9)), command=self.new_project).pack(side="left", padx=3)
        self.sort_button = tk.Button(bar, text="Sort: A–Z" if self.config.get("by_name") else "Sort: newest", font=("Tahoma", pt(9)),
                                     command=lambda: self.set_order(not self.config.get("by_name")))
        self.sort_button.pack(side="left")
        tk.Button(bar, text="Ideas", font=("Tahoma", pt(9)), command=self.ideas.open).pack(side="left", padx=(3, 0))
        line = tk.Frame(left, bg=BEIGE)
        line.pack(fill="x", pady=(0, 5))
        tk.Label(line, text="Search", bg=BEIGE, font=("Tahoma", pt(9))).pack(side="left", padx=(0, 5))
        self.found = tk.Label(line, bg=BEIGE, fg="#55553f", font=("Tahoma", pt(8)))
        self.found.pack(side="right", padx=(5, 0))
        self.finder = tk.Entry(line, font=("Tahoma", pt(9)), width=8)
        self.finder.insert(0, " ".join(self.words))
        self.finder.pack(side="left", fill="x", expand=True)
        self.finder.bind("<KeyRelease>", self.typed)
        self.finder.bind("<Escape>", lambda e: (self.finder.delete(0, "end"), self.search(), "break")[-1] if self.finder.get() else None)
        self.finder.bind("<Button-1>", lambda e: (self.win.focus_force(), self.finder.focus_set())[0])
        holder = tk.Frame(left)
        holder.pack(fill="both", expand=True)
        if self.docked:  # drag any bare part and Claude comes along
            for part in (header, self.heading, panes, left, bar, line, *(w for w in line.winfo_children() if isinstance(w, tk.Label))):
                part.bind("<Button-1>", lambda e: (self.dock.grab(), "break")[1])
                part.bind("<B1-Motion>", lambda e: (self.dock.drag(), "break")[1])
                part.bind("<ButtonRelease-1>", lambda e: (self.dock.drop(), "break")[1])
        self.tree = ttk.Treeview(holder, show="tree", selectmode="browse", style=tree)
        scroll = ttk.Scrollbar(holder, style=bar_style, command=self.tree.yview)
        self.tree.configure(yscrollcommand=scroll.set)
        scroll.pack(side="right", fill="y")
        self.tree.pack(side="left", fill="both", expand=True)
        self.tree.tag_configure("project", font=("Tahoma", pt(9), "bold"))
        self.tree.tag_configure("unread", font=("Tahoma", pt(9), "bold"), foreground="#8db8ff" if self.dark else BLUE)
        self.tree.tag_configure("newest", background="#1d4a29" if self.dark else "#cdf0c8", foreground="#a9f0b4" if self.dark else "#14571f",
                                font=("Tahoma", pt(9), "bold"))
        for colour, (light, dark, _) in COLOURS.items():
            self.tree.tag_configure("colour " + colour, background=dark if self.dark else light, foreground="white" if self.dark else "black")
        self.tree.tag_configure("found", background="#8a6d00" if self.dark else "#ffe14d", foreground="white" if self.dark else "black",
                                font=("Tahoma", pt(9), "bold"))
        self.tree.tag_configure("bar", foreground="#55575f" if self.dark else "#b9b6a4", font=("Tahoma", pt(5)))
        self.tree.tag_configure("finished", foreground="#6fae7c" if self.dark else "#3f7d4c", font=("Tahoma", pt(9), "bold italic"))
        self.tree.tag_configure("finished chat", foreground="#7d7f86" if self.dark else "#8f8f86", font=("Tahoma", pt(8), "italic"))
        self.tree.tag_configure("older", foreground="#7d7f86" if self.dark else "#8f8f86")
        self.tree.bind("<<TreeviewSelect>>", self.picked)
        self.tree.bind("<Button-3>", self.tree_menu)
        self.tree.bind("<Double-1>", self.double)
        self.tree.bind("<ButtonPress-1>", self.press)
        self.tree.bind("<B1-Motion>", self.carry)
        self.tree.bind("<ButtonRelease-1>", self.drop)
        panes.add(left, width=round(285 * k), minsize=round(170 * k))

        right = tk.Frame(panes, bg=BEIGE)
        foot = tk.Frame(right, bg=BEIGE)
        foot.pack(side="bottom", fill="x")
        self.state_label = tk.Label(foot, bg=BEIGE, fg="#55553f", font=("Tahoma", pt(8)), anchor="w")
        self.state_label.pack(side="left", fill="x", expand=True)
        self.mode = tk.StringVar(value=self.config.get("mode") if self.config.get("mode") in MODES else "Ask me first")
        box = tk.OptionMenu(foot, self.mode, *MODES, command=lambda _: (self.config.update(mode=self.mode.get()), self.save()))
        box.configure(font=("Tahoma", pt(8)), width=13, bg=BEIGE, highlightthickness=0, pady=1)
        box.pack(side="right")
        tk.Label(foot, text="Permissions:", bg=BEIGE, font=("Tahoma", pt(8))).pack(side="right", padx=4)
        write = tk.Frame(right, bg=BEIGE)
        write.pack(side="bottom", fill="x", pady=5)
        self.button = tk.Button(write, text="Send", width=8, font=("Tahoma", pt(9), "bold"), command=self.send)
        self.button.pack(side="right", fill="y", padx=(5, 0))
        tk.Button(write, text="\U0001F3A4", width=3, font=("Segoe UI Emoji", pt(12)), command=self.dictate).pack(side="right", fill="y", padx=(5, 0))
        self.entry = tk.Text(write, height=3, font=("Tahoma", pt(10)), wrap="word", relief="solid", bd=1, padx=6, pady=5, undo=True)
        self.entry.pack(side="left", fill="x", expand=True)
        self.entry.bind("<Return>", self.enter)
        self.ask_frame = tk.Frame(right, bg=CREAM, highlightbackground="#c8b560", highlightthickness=1)
        self.body = body = tk.Frame(right)
        body.pack(side="top", fill="both", expand=True)
        self.text = text = tk.Text(body, font=("Tahoma", pt(10)), wrap="word", state="disabled", relief="solid", bd=1,
                                   padx=12, pady=8, spacing3=3, cursor="arrow")
        scroll = ttk.Scrollbar(body, style=bar_style, command=text.yview)
        text.configure(yscrollcommand=scroll.set)
        scroll.pack(side="right", fill="y")
        text.pack(side="left", fill="both", expand=True)
        text.tag_configure("who_you", font=("Tahoma", pt(9), "bold"), foreground="#8db8ff" if self.dark else BLUE, spacing1=12)
        text.tag_configure("who_claude", font=("Tahoma", pt(9), "bold"), foreground="#ec9270" if self.dark else "#c15f3c", spacing1=12)
        text.tag_configure("tool", font=("Tahoma", pt(8)), foreground="#85857a", lmargin1=8, lmargin2=16)
        text.tag_configure("error", foreground="#ff8a8a" if self.dark else "#b00020")
        text.tag_configure("bold", font=("Tahoma", pt(10), "bold"))
        text.tag_configure("title", font=("Tahoma", pt(11), "bold"), spacing1=6)
        text.tag_configure("code", font=("Consolas", pt(10)), background="#2c2e34" if self.dark else "#f1f1ec")
        text.tag_configure("found", background="#8a6d00" if self.dark else "#ffe14d")
        text.tag_configure("hint", foreground="#85857a", justify="center", spacing1=40)
        if not self.list_only:
            panes.add(right, minsize=round(330 * k))
        win.update_idletasks()  # have Windows finish it first: stuck to Claude while half made, it never shows
        if self.dark:
            darken(win)
        self.select(Conversation(self.folder_of("~")))

    def close(self):
        if self.docked:
            return  # it goes when Claude does
        self.config[self.place] = self.win.geometry()
        self.save()
        self.win.withdraw()

    # signing in
    def run_quietly(self, work, then):
        """Do `work` off the window's thread, then hand its result to `then` on it."""
        def go():
            try:
                result = work()
            except Exception as error:  # reported to `then`, never lost in a thread
                result = error
            self.events.put((None, lambda: then(result)))
        threading.Thread(target=go, daemon=True).start()

    def check_sign_in(self, waiting=0):
        if not self.exe:
            return self.show_banner("I can't find Claude Code on this PC. Open the Claude app's Code tab once, then restart me.", False)

        def check():
            done = subprocess.run([self.exe, "auth", "status"], capture_output=True, text=True, encoding="utf-8",
                                  errors="replace", env=clean_env(), timeout=40, creationflags=NO_WINDOW)
            return bool(json.loads(done.stdout).get("loggedIn"))

        def then(result):
            self.signed_in = result is True
            if self.signed_in:
                self.banner.pack_forget()
            elif waiting:
                self.root.after(3000, lambda: self.check_sign_in(waiting - 1))
            else:
                self.show_banner("To send messages, I need you to sign in to Claude once. It uses your normal Claude plan. "
                                 "You can read your conversations without it.", True)
            self.show_state()
        self.run_quietly(check, then)

    def show_banner(self, text, button):
        self.banner_text.configure(text=text)
        if button:
            self.banner_button.pack(side="right", padx=10)
        else:
            self.banner_button.pack_forget()
        if not self.list_only:  # signing in is only for sending from here
            self.banner.pack(fill="x", before=self.panes, padx=6, pady=(6, 0))

    def sign_in(self):
        subprocess.Popen([self.exe, "auth", "login"], env=clean_env(), creationflags=NEW_CONSOLE)
        self.show_banner("Finish signing in, in your browser and the window that opened. I'll notice when it's done.", True)
        self.check_sign_in(waiting=100)

    # the list
    def refresh_forever(self):
        if self.is_open() and not self.scanning:
            self.scanning = True
            self.run_quietly(self.scan, self.scanned)
        self.root.after(3000, self.refresh_forever)

    def scan(self):
        found = {}
        for path in self.projects.glob("*/*.jsonl"):
            try:
                stat = path.stat()
                old = self.known.get(path)
                info = old[1] if old and (old[0] == stat.st_size or old[1][1] and stat.st_size > 200_000
                                          and time.time() - stat.st_mtime < 20) else read_info(path)
                found[path] = (stat.st_size, info, stat.st_mtime)
            except OSError:
                pass
        try:
            self.sections.read()
        except OSError:
            pass
        return found

    def scanned(self, found):
        self.scanning = False
        if isinstance(found, Exception):
            return
        self.known = {path: (size, info) for path, (size, info, _) in found.items()}
        by_id = {c.sid: c for c in self.conversations if c.sid}
        kept = [c for c in self.conversations if c.turn or not c.path or c.path in found]
        for path, (size, (cwd, title), when) in found.items():
            c = by_id.get(path.stem)
            if c:
                c.path, c.when, c.title, c.cwd = path, when, title or c.title, cwd or c.cwd
            elif title and cwd:
                kept.append(Conversation(cwd, path.stem, path, title, when))
        self.conversations = kept
        self.fill_tree()
        self.show_wanted()
        c = self.current
        if c and c.path in found and not c.turn and found[c.path][0] != c.size:
            self.load(c)

    # searching
    words, hits, opened, search_job = (), {}, (), None

    def typed(self, _=None):
        if self.search_job:
            self.root.after_cancel(self.search_job)
        self.search_job = self.root.after(300, self.search)

    def search(self):
        """Show only the projects and chats that hold every word, with the projects marked."""
        typed = self.finder.get().casefold()
        words = tuple(typed.split()) if len(typed.strip()) > 1 else ()
        if words == self.words:
            return
        if words and not self.words:
            self.opened = [n for n in self.tree.get_children() if self.tree.item(n, "open")]
        self.words, self.hits = words, {}
        self.fill_tree()
        if not words:
            for node in self.tree.get_children():
                self.tree.item(node, open=node in self.opened)
            self.found.configure(text="")
            return self.show()
        self.found.configure(text="looking…")
        chats = {c.sid: (c.path, f"{c.title or ''} {c.project[1]} {self.names.get(c.project[0], '')}".casefold())
                 for c in self.conversations if c.sid and c.path}

        def then(result):
            if words == self.words:
                self.hits = {} if isinstance(result, Exception) else result
                self.fill_tree()
                shown = [n for p in self.tree.get_children() for n in self.tree.get_children(p)]
                self.found.configure(text=f"{len(shown)} chat{'s' if len(shown) != 1 else ''}" if shown else "nothing found")
                self.tree.yview_moveto(0)
                self.show()
        return self.run_quietly(lambda: self.index.find(chats, words), then)

    def matches(self, c):
        name = f"{c.title or ''} {self.names.get(c.project[0], c.project[1])}".casefold()
        return not self.words or c.sid in self.hits or all(search.start(word).search(name) for word in self.words)

    def fill_tree(self):
        filed, changed = self.config.setdefault("filed", {}), False
        groups, names, made, self.folders = {}, {}, {}, {}
        for p in self.config.setdefault("projects", []):
            key = p["folder"].lower()
            groups[key], names[key], made[key], self.folders[key] = [], p["name"], p.get("made", 0), p["folder"]
        for c in self.conversations:
            if c.sid in filed:
                c.filed = filed[c.sid]
            elif c.sid and c.filed:  # it had no id yet when it was put there
                filed[c.sid], changed = c.filed, True
            key, name = c.project
            groups.setdefault(key, []).append(c)
            names.setdefault(key, name)
            if key != "~" and (c.cwd or "").lower().rstrip("\\/") == key:
                self.folders.setdefault(key, c.cwd)
        self.names = names
        if changed:
            self.save()
        self.members = {key: list(members) for key, members in groups.items()}
        finished = sorted((c for c in self.conversations if self.is_finished(c)), key=lambda c: -c.when)
        finished = [c for c in finished if self.matches(c)]
        groups = {key: [c for c in members if not self.is_finished(c) and self.matches(c)] for key, members in groups.items()}
        order = sorted((((key, names[key]), members) for key, members in groups.items() if members or key in made),
                       key=lambda g: -max([c.when for c in g[1]] + [made.get(g[0][0], 0)]))
        if self.config.get("by_name"):
            order.sort(key=lambda g: (g[0][0] == "~", [int(p) if p.isdigit() else p for p in re.split(r"(\d+)", g[0][1].casefold())]))
        hidden, starred = self.config.get("hidden", {}), self.config.get("starred", [])
        order = [g for g in order if g[0][0] not in hidden or any(c.when > hidden[g[0][0]] or c.turn for c in g[1])
                 or made.get(g[0][0], 0) > hidden[g[0][0]]]
        if self.words:
            order = [g for g in order if g[1] or all(search.start(word).search(g[0][1].casefold()) for word in self.words)]
        order.sort(key=lambda g: g[0][0] not in starred)  # keeps the order within each half
        latest = max((c for _, members in order for c in members), key=lambda c: c.when, default=None)
        rows, self.nodes, colours = [], {}, self.config.get("colours", {})

        def row(parent, c, tag, extra=""):
            node = "c:" + str(c.sid or id(c))
            if self.words and self.hits.get(c.sid):
                extra += f"  ({self.hits[c.sid]}×)"
            mark = "❗ " if c.asks and c.sid not in self.badges else "✎ " if c.turn else "✉ " if c.unread else ""
            day = datetime.fromtimestamp(c.when)
            when = f"{day:%H:%M}" if day.date() == datetime.now().date() else f"{day.day} {day:%b}"
            rows.append((parent, node, f" {mark}{c.title or 'New chat'}{extra}  · {when}", ("unread",) if c.unread else (tag,) if tag else (),
                         "b:" + self.badges[c.sid][0] if c.sid in self.badges else "dot" if tag == "newest" else "blank"))
            self.nodes[node] = c

        def badged(members):
            """What to add to a heading's icon: how many of each badge are under it."""
            kinds = [self.badges[c.sid][0] for c in members if c.sid in self.badges]
            return "".join(f"|{kind} {kinds.count(kind)}" for kind in ("approve", "ask", "finished") if kind in kinds)

        for (key, name), members in order:
            members = sorted(members, key=lambda c: -c.when)
            real, tucked = key != "~", key in self.config.get("tucked", []) and not self.words
            seen = [c for i, c in enumerate(members) if not (real and tucked and i) or c.asks or c.turn or c.unread or c.sid in self.badges or c.sid in self.working or c is self.current]
            count = f"{len(seen)} of {len(members)}" if len(seen) < len(members) else len(members)
            rows.append(("", "p:" + key, f" {'★ ' if key in starred else ''}{name}  ({count})",
                         ("project", "found") if self.words else ("project", "colour " + colours[key]) if colours.get(key) in COLOURS else ("project",), "p:" + key + badged(members)))
            self.nodes["p:" + key] = members
            for c in seen:
                newest = c is latest or c is members[0] and len(members) > 1
                row("p:" + key, c, "newest" if newest else "older" if real and c is not members[0] else "")
        if finished:
            rows.append(("", "bar", "\u2500" * 90, ("bar",), ""))
            rows.append(("", "done", f" Completed  ({len(finished)})", ("finished",), "p:done" + badged(finished)))
            self.nodes["done"] = finished
            for c in finished:
                key = c.project[0]
                row("done", c, "finished chat", "" if key == "~" else f"  [{names[key]}]")
        if rows == getattr(self, "rows", None):
            return self.mark_current()
        first = not getattr(self, "rows", None)
        self.rows = rows
        wanted = {r[1] for r in rows}
        stale = [n for p in self.tree.get_children() for n in (*self.tree.get_children(p), p) if n not in wanted]
        if stale:
            self.tree.delete(*stale)
        place = {}
        for parent, node, label, tags, icon in rows:
            image = self.picture(icon)
            place[parent] = place.get(parent, -1) + 1
            if self.tree.exists(node):
                self.tree.item(node, text=label, tags=tags, image=image)
                self.tree.move(node, parent, place[parent])
            else:
                self.tree.insert(parent, place[parent], node, text=label, tags=tags, image=image,
                                 open=bool(self.words) or first and node.startswith("p:") and place[""] < 3)
        if self.words:
            for node in self.tree.get_children():
                self.tree.item(node, open=True)
        self.mark_current()

    def is_finished(self, c):
        """Your own mark here wins; otherwise it follows your section in the Claude app."""
        if c.asks or c.turn or not c.sid:
            return False
        return self.config.get("completed", {}).get(c.sid, c.sid in self.sections.ids)

    def finish(self, c, done):
        marks = self.config.setdefault("completed", {})
        marks.pop(c.sid, None)
        if done != (c.sid in self.sections.ids):
            marks[c.sid] = done
        self.save()
        self.fill_tree()

    def picture(self, icon):
        """The image for a row of the list, drawn once."""
        if not icon:
            return ""
        if icon not in self.pictures:
            size = round(19 * zoom * self.root.winfo_fpixels("1i") / 96)
            key, *badges = icon[2:].split("|")
            if icon.startswith("b:"):
                pill = self.draw_badge(key, None, size / 27, smooth=True)
                made = Image.new("RGBA", (max(size, pill.width), size))
                made.paste(pill, ((made.width - pill.width) // 2, (size - pill.height) // 2))
            elif icon in ("dot", "blank"):
                made = icons.dot(size, icons.GREEN if icon == "dot" else None)
            else:
                made = icons.project(key, self.names.get(key, ""), self.folders.get(key, key), self.icon_size())
                size = max(size, round(made.height * 0.7))
            for badge in badges:
                kind, count = badge.split()
                pill = self.draw_badge(kind, int(count), size / 27, smooth=True)
                wider = Image.new("RGBA", (made.width + 3 + pill.width, made.height))
                wider.paste(made, (0, 0))
                wider.paste(pill, (made.width + 3, (made.height - pill.height) // 2))
                self.spots.setdefault(icon, []).append((made.width + 3, wider.width, kind))
                made = wider
            self.pictures[icon] = ImageTk.PhotoImage(made, master=self.root)
        return self.pictures[icon]

    def set_badges(self, badges):
        before, self.badges = self.badges, badges
        if {sid: b[0] for sid, b in before.items()} != {sid: b[0] for sid, b in badges.items()}:
            if self.win is not None and hasattr(self, "nodes"):
                self.fill_tree()

    # the green line beside whatever is being worked on
    def set_working(self, sids):
        sids = sids | {c.sid for c in self.conversations if c.turn and not c.asks}
        if sids != self.working:
            self.working = sids
            if self.win is not None and hasattr(self, "nodes"):
                self.fill_tree()
        if sids and not self.glowing and self.config.get("glow", True) and self.is_open():
            self.glowing = True
            self.glow()

    def glow(self):
        """Breathes about once in a second and a half. Only runs while there is something to show."""
        going = self.working and self.config.get("glow", True) and self.is_open()
        rows = [node for node, target in self.nodes.items() if any(
            c.sid in self.working for c in (target if isinstance(target, list) else [target]))] if going and hasattr(self, "nodes") else []
        spots = {node: box for node in rows if self.tree.exists(node) and (box := self.tree.bbox(node))}
        for node in [n for n, bar in self.bars.items() if n not in spots or not bar.winfo_exists()]:
            self.bars.pop(node).destroy()
        dim, bright = ((24, 60, 34), (70, 255, 120)) if self.dark else ((190, 232, 196), (0, 190, 60))
        share = (1 - math.cos(time.monotonic() * 2 * math.pi / 1.5)) / 2
        colour = "#%02x%02x%02x" % tuple(round(a + (b - a) * share) for a, b in zip(dim, bright))
        for node, (_, y, _, high) in spots.items():
            if node not in self.bars:
                self.bars[node] = tk.Frame(self.tree)
            bar, place = self.bars[node], (y, high)
            bar.configure(bg=colour)
            if getattr(bar, "spot", None) != place:
                bar.spot = place
                bar.place(x=1, y=y, width=max(4, round(4 * zoom * self.root.winfo_fpixels("1i") / 96)), height=high)
        if going:
            self.root.after(70, self.glow)
        else:
            self.glowing = False

    def press(self, e):
        """A click on a badge goes to what it is about, just like on Clippy's corner."""
        node = self.carrying = self.tree.identify_row(e.y)
        if self.tree.identify_element(e.x, e.y) != "image":
            return None
        target = self.nodes.get(node)
        if isinstance(target, Conversation):
            if target.sid not in self.badges:
                return None
            kind, item = self.badges[target.sid]
            items = [item]
        else:
            left = e.x
            while left > 0 and self.tree.identify_element(left - 1, e.y) == "image":
                left -= 1
            icon = next((r[4] for r in self.rows if r[1] == node), "")
            kind = next((kind for a, b, kind in self.spots.get(icon, []) if a <= e.x - left < b), None)
            items = [self.badges[c.sid][1] for c in target or [] if c.sid in self.badges and self.badges[c.sid][0] == kind]
            if not items:
                return None
        self.carrying = ""
        if len(items) == 1:
            self.go(kind, *items[0][:2])
        else:
            self.open_badge(kind, e.x_root, e.y_root, items)
        return "break"

    def open_in_claude(self, c):
        try:
            os.startfile(app_link(c.sid))
        except OSError:
            messagebox.showerror("Clippy", "I couldn't open the Claude app. Is it installed?", parent=self.win)

    def star(self, key):
        starred = self.config.setdefault("starred", [])
        if key in starred:
            starred.remove(key)
        else:
            starred.append(key)
        self.save()
        self.fill_tree()

    def hide_project(self, key):
        """Off the list until something new happens in it."""
        self.config.setdefault("hidden", {})[key] = time.time()
        self.forget_project(key)

    def delete_project(self, key):
        name, chats = self.names.get(key, key), self.members.get(key, [])
        if self.delete_chats(chats, f"the project \u201c{name}\u201d", project=True):
            for kept in ("starred", "tucked"):
                if key in self.config.get(kept, []):
                    self.config[kept].remove(key)
            self.config.get("colours", {}).pop(key, None)
            icons.forget(key)
            self.hide_project(key)

    def delete_chats(self, chats, what, project=False):
        """After asking, move conversations to the Recycle Bin. A project's own folder is never touched."""
        busy = open_in_app(self.projects.parent)
        if any(c.turn or c.sid in busy for c in chats):
            messagebox.showinfo("Clippy", "A chat in there is open in the Claude app or still working. Close it there first, then try again.", parent=self.win)
            return False
        saved = [c for c in chats if c.path]
        words = f"Delete {what}?\n\n"
        if saved:
            words += f"{len(saved)} chat{'s' if len(saved) != 1 else ''} will go to the Recycle Bin, and won't open in the Claude app any more."
        if project:
            words += "\nThe project's folder and the files in it stay where they are."
        if not messagebox.askyesno("Clippy", words, icon="warning", default="no", parent=self.win):
            return False
        try:
            if saved:
                recycle([p for c in saved for p in (c.path, c.path.with_suffix("")) if p.exists()])
        except OSError as error:
            messagebox.showerror("Clippy", str(error), parent=self.win)
            return False
        self.conversations = [c for c in self.conversations if c not in chats]
        for c in chats:
            for kept in ("filed", "completed"):
                self.config.get(kept, {}).pop(c.sid, None)
            if c.sid:
                self.index.forget(c.sid)
        self.save()
        self.fill_tree()
        if self.current in chats:
            self.select(Conversation(self.folder_of("~")))
        return True

    def dictate(self, box=None):
        """Open Windows' own voice typing in the message box, or another one, as Windows key + H does."""
        if not self.config.get("mic_noted"):
            if not messagebox.askokcancel("Clippy", "This is Windows' voice typing, not the dictation in the Claude app. It may not work as well, "
                                          "especially with names and coding words, so check the text before you send it.\n\n"
                                          "Windows sends your voice to Microsoft to turn it into text.\n\nI'll only say this once.", parent=box or self.win):
                return
            self.config["mic_noted"] = True
            self.save()
        (box or self.entry).focus_force()
        self.win.update_idletasks()
        for code, up in ((0x5B, 0), (0x48, 0), (0x48, 2), (0x5B, 2)):
            ctypes.windll.user32.keybd_event(code, 0, up, 0)

    def paint_project(self, key, colour):
        colours = self.config.setdefault("colours", {})
        colours.pop(key, None)
        if colour:
            colours[key] = colour
        self.save()
        if self.tree.selection() == ("p:" + key,):
            self.tree.selection_remove("p:" + key)  # so the colour shows, not the selection
        self.fill_tree()

    def colour_choices(self, menu, key):
        now = self.config.get("colours", {}).get(key)
        for colour, (_, _, sign) in COLOURS.items():
            if "ink " + colour not in self.pictures:
                self.pictures["ink " + colour] = ImageTk.PhotoImage(icons.dot(round(20 * zoom), sign), master=self.root)
            menu.add_command(label=f" {colour}" + ("  \u2713" if colour == now else ""), image=self.pictures["ink " + colour], compound="left",
                             command=lambda colour=colour: self.paint_project(key, colour))
        menu.add_separator()
        menu.add_command(label="No colour", command=lambda: self.paint_project(key, None))

    def choose_icon(self, key):
        path = filedialog.askopenfilename(parent=self.win, title="Pick a picture for this project",
                                          filetypes=[("Pictures", "*.png *.ico *.jpg *.jpeg *.gif *.bmp *.webp"), ("Everything", "*.*")])
        if path:
            try:
                icons.choose(key, path)
            except Exception as error:  # Pillow has many ways to say it isn't a picture
                messagebox.showerror("Clippy", f"I couldn't use that picture: {error}", parent=self.win)
                return
            self.redraw_icon(key)

    def reset_icon(self, key):
        icons.forget(key)
        self.redraw_icon(key)

    def redraw_icon(self, key):
        for icon in [i for i in self.pictures if i.split("|")[0] == "p:" + key]:
            del self.pictures[icon]
            self.spots.pop(icon, None)
        self.rows = [None]
        self.fill_tree()

    def mark_current(self):
        c = self.current
        node = c and "c:" + str(c.sid or id(c))
        if node and self.tree.exists(node):
            if self.tree.selection() != (node,):
                self.tree.selection_set(node)
        elif c and self.tree.selection() and self.tree.selection()[0].startswith("c:"):
            self.tree.selection_remove(*self.tree.selection())

    def picked(self, _):
        node = (self.tree.selection() or ("",))[0]
        target = self.nodes.get(node)
        if isinstance(target, Conversation) and target is not self.current:
            self.select(target)

    # one conversation
    def new_chat(self):
        """In the project that is selected, or the one of the conversation on show."""
        node = (self.tree.selection() or ("",))[0]
        key = node[2:] if node.startswith("p:") else self.current.project[0] if self.current else "~"
        self.begin(Conversation(self.folder_of(key)))

    def folder_of(self, key):
        """Where new chats in this project work."""
        folder = getattr(self, "folders", {}).get(key, key)
        if key == "~" or not os.path.isdir(folder):
            folder = str(HERE / "chats")
            os.makedirs(folder, exist_ok=True)
        return folder

    def also(self, key):
        """The other folders a project covers."""
        known = next((p for p in self.config.get("projects", []) if p["folder"].lower() == key), {})
        return known.get("also", [])

    def also_for(self, c):
        """Folders Claude should be able to reach in this chat, besides the one it works in."""
        key = c.project[0]
        also = self.also(key)
        folders = [self.folders.get(key, key), *also] if also else []
        return [f for f in folders if os.path.isdir(f) and f.lower() != c.cwd.lower().rstrip("\\/")]

    def cover(self, key, folder, on=True):
        """Add a folder to what a project covers, or take it out."""
        projects = self.config["projects"]
        known = next((p for p in projects if p["folder"].lower() == key), None)
        if not known:
            known = {"name": self.names.get(key, ""), "folder": self.folders.get(key, key)}
            projects.append(known)
        known["also"] = [f for f in known.get("also", []) if f.lower() != folder.lower()] + ([folder] if on and folder.lower() != key else [])
        self.save()
        self.fill_tree()

    def add_cover(self, key):
        folder = filedialog.askdirectory(parent=self.win, title="Which other folder does this project cover?")
        if folder:
            self.cover(key, os.path.normpath(folder))

    # projects
    def project_from(self, c):
        """Make a project out of a chat, from the folder the thing it made is in."""
        def then(result):
            found = [] if isinstance(result, Exception) else [f for f in result if f[1] >= 0.04][:8]
            self.new_project(c, found)
        self.run_quietly(lambda: built.folder_of(c.path) if c.path else [], then)

    def new_project(self, moving=None, found=None, called="", over=None, then=None):
        """Ask for a name and a folder; `moving` is a conversation to put in it, `found` folders it worked in.
        `called` is a name to suggest, `over` the window that asked, and `then(name, folder)` runs once it is made."""
        base = self.config.get("projects_in") or next((p for p in (HERE.anchor + "Dev",) if os.path.isdir(p)),
                                                           str(Path.home() / "Clippy projects" if (HERE / "python").is_dir() else HERE / "projects"))
        over = over or self.win
        box = tk.Toplevel(over, bg=BEIGE, padx=14, pady=12)
        box.title("Make a project from this chat" if moving else "New project")
        box.transient(over)
        box.resizable(False, False)
        name, folder, own, given = tk.StringVar(box), tk.StringVar(box, base), [], [""]
        several, ticks = tk.BooleanVar(box, False), []

        def follow(*_):
            if not own:
                clean = " ".join(re.sub(r'[<>:"/\\|?*]+', " ", name.get()).split()).strip(" .")
                folder.set(os.path.join(base, clean) if clean else base)

        def use(path):
            """An existing folder; the name follows it unless you typed your own."""
            own.append(True)
            several.set(False)
            tick()
            if not name.get().strip() or name.get() == given[-1]:
                given.append(os.path.basename(path) or path)
                name.set(given[-1])
            folder.set(path)

        def together():
            """One project for several folders: it gets a small folder of its own, for its notes and chats."""
            own.clear()
            several.set(True)
            folder.set("")
            if not name.get().strip() or name.get() == given[-1]:
                given.append((moving.title or "").removeprefix("↪ "))
                name.set(given[-1])
            follow()
            tick()

        def tick():
            for box_, _, _ in ticks:
                box_.configure(state="normal" if several.get() else "disabled")

        def explain(*_):
            if several.get():
                hint.configure(text="Its notes and new chats go here. The folders you tick stay where they are.")
                return
            there = os.path.isdir(folder.get())
            hint.configure(text="Nothing chosen yet." if not name.get().strip() and not own else
                           "This folder is already there. Nothing in it will be changed or moved." if there else
                           "This will be a new, empty folder.")

        def browse():
            chosen = filedialog.askdirectory(parent=box, title="Which folder is this project in?")
            if chosen:
                use(os.path.normpath(chosen))

        def create(_=None):
            if not name.get().strip():
                return entry.focus_set()
            also = [path for _, on, path in ticks if on.get()] if several.get() else []
            if several.get() and not also:
                hint.configure(text="Tick at least one folder it covers.")
                return None
            made = " ".join(name.get().split()), os.path.normpath(folder.get())
            if self.add_project(name.get(), folder.get(), moving, box, also):
                box.destroy()
                if then:
                    then(*made)

        name.trace_add("write", follow)
        font = ("Tahoma", pt(9))
        tk.Label(box, text="Name", bg=BEIGE, font=font).grid(row=0, column=0, sticky="w")
        entry = tk.Entry(box, textvariable=name, width=46, font=font)
        entry.grid(row=0, column=1, columnspan=2, sticky="we", padx=(8, 0), pady=4)
        tk.Label(box, text="Folder", bg=BEIGE, font=font).grid(row=1, column=0, sticky="w")
        tk.Entry(box, textvariable=folder, width=36, font=font, state="readonly").grid(row=1, column=1, sticky="we", padx=8, pady=4)
        tk.Button(box, text="Choose…", font=font, command=browse).grid(row=1, column=2)
        hint = tk.Label(box, bg=BEIGE, fg="#55553f", font=("Tahoma", pt(8)))
        hint.grid(row=2, column=1, columnspan=2, sticky="w", padx=8)
        folder.trace_add("write", explain)
        name.trace_add("write", explain)
        if moving:
            words = ("Already made? This chat worked in:" if found else
                     "I couldn't tell where this one was made. If it has a folder, press Choose.")
            tk.Label(box, text=words, bg=BEIGE, font=font).grid(row=3, column=0, columnspan=3, sticky="w", pady=(8, 0))
            look = dict(bg=BEIGE, activebackground=BEIGE, font=font, anchor="w", justify="left", wraplength=round(520 * zoom))
            top = [path for path, share in found or () if share >= 0.1][:3] or [path for path, _ in found or ()][:1]
            at = 4
            for i, path in enumerate(top):
                tk.Radiobutton(box, text=path + ("   (most of the work)" if i == 0 and len(found) > 1 else ""), value=path, variable=folder,
                               command=lambda path=path: use(path), **look).grid(row=at, column=0, columnspan=3, sticky="w", padx=8)
                at += 1
            if found and len(found) > 1:
                pick = tk.Radiobutton(box, text="More than one: make a single project that covers these", value=True, variable=several,
                                      command=together, **look)
                pick.grid(row=at, column=0, columnspan=3, sticky="w", padx=8, pady=(6, 0))
                for i, (path, share) in enumerate(found):
                    on = tk.BooleanVar(box, share >= 0.06)
                    one = tk.Checkbutton(box, text=path, variable=on, **look)
                    one.grid(row=at + 1 + i, column=0, columnspan=3, sticky="w", padx=30)
                    ticks.append((one, on, path))
                tick()
            if found and len(found) > 1 and found[0][1] < 0.3:
                together()  # no folder stands out
            elif top:
                use(top[0])
        name.set(called or name.get())
        explain()
        row = tk.Frame(box, bg=BEIGE)
        row.grid(row=30, column=0, columnspan=3, sticky="e", pady=(10, 0))
        tk.Button(row, text="Create", width=9, font=("Tahoma", pt(9), "bold"), command=create).pack(side="left", padx=5)
        tk.Button(row, text="Cancel", width=9, font=font, command=box.destroy).pack(side="left")
        entry.bind("<Return>", create)
        box.bind("<Escape>", lambda e: (box.destroy(), "break")[1])
        if self.dark:
            darken(box)
        box.geometry(f"+{over.winfo_rootx() + 80}+{over.winfo_rooty() + 80}")
        entry.focus_set()
        entry.selection_range(0, "end")
        return box

    def add_project(self, name, folder, moving=None, parent=None, also=()):
        folder = os.path.normpath(folder)
        try:
            os.makedirs(folder, exist_ok=True)
        except OSError as error:
            messagebox.showerror("Clippy", f"I couldn't make that folder: {error}", parent=parent or self.win)
            return False
        projects = self.config.setdefault("projects", [])
        projects[:] = [p for p in projects if p["folder"].lower() != folder.lower()]
        projects.append({"name": " ".join(name.split()), "folder": folder, "made": time.time(), "also": list(also)})
        self.save()
        if moving:
            self.fill_tree()
            self.file_under(moving, folder)
            if self.is_finished(moving):
                self.finish(moving, False)
            node = "p:" + folder.lower()
            if self.tree.exists(node):
                self.tree.item(node, open=True)
                self.tree.see(node)
        else:
            self.fill_tree()
            self.select(Conversation(folder))
        return True

    def file_under(self, c, key):
        """List a conversation under a project. Only Clippy's list changes; its files stay where they are."""
        filed = self.config.setdefault("filed", {})
        filed.pop(c.sid, None)
        c.filed = None
        if c.project[0] != key.lower():
            c.filed = self.folders.get(key.lower(), key)
            if c.sid:
                filed[c.sid] = c.filed
        elif not c.path and not c.turn and key != "~":
            c.cwd = self.folder_of(key.lower())
        self.save()
        self.fill_tree()
        if c is self.current:
            self.show()

    def rename_project(self, key):
        name = simpledialog.askstring("Clippy", "New name for this project:", initialvalue=self.names.get(key), parent=self.win)
        if name and name.strip():
            projects = self.config["projects"]
            known = next((p for p in projects if p["folder"].lower() == key), None)
            if not known:
                known = {"folder": self.folders.get(key, key)}
                projects.append(known)
            known["name"] = " ".join(name.split())
            self.save()
            self.fill_tree()
            self.show()

    def forget_project(self, key):
        """Take it off the list. The folder and the conversations are left alone."""
        self.config["projects"] = [p for p in self.config["projects"] if p["folder"].lower() != key]
        gone = [sid for sid, folder in self.config["filed"].items() if folder.lower() == key]
        for sid in gone:
            del self.config["filed"][sid]
        for c in self.conversations:
            if c.filed and c.filed.lower() == key:
                c.filed = None
        self.save()
        self.fill_tree()
        self.show()

    def project_choices(self, menu, c):
        here = c.project[0]
        for key, name in sorted(self.names.items(), key=lambda n: (n[0] == "~", n[1].lower())):
            if key != here:
                menu.add_command(label=name, command=lambda key=key: self.file_under(c, key))
        if "~" not in self.names and here != "~":
            menu.add_command(label=NO_PROJECT, command=lambda: self.file_under(c, "~"))
        menu.add_separator()
        menu.add_command(label="Make a project from this chat…", command=lambda: self.project_from(c))

    def move_menu(self, x, y):
        if not hasattr(self, "names"):
            return
        menu = tk.Menu(self.win, tearoff=False)
        self.project_choices(menu, self.current)
        menu.tk_popup(x, y)

    def tree_menu(self, e):
        node = self.tree.identify_row(e.y)
        target = getattr(self, "nodes", {}).get(node)
        menu = tk.Menu(self.win, tearoff=False)
        if isinstance(target, Conversation):
            self.select(target)
            if target.path:
                menu.add_command(label="Open in the Claude app", command=lambda: self.open_in_claude(target))
                menu.add_separator()
            move = tk.Menu(menu, tearoff=False)
            self.project_choices(move, target)
            menu.add_command(label="Make a project from this chat…", command=lambda: self.project_from(target))
            menu.add_cascade(label="Move to project", menu=move)
            self.fresh_choices(menu, target)
            if target.sid:
                done = self.is_finished(target)
                menu.add_separator()
                menu.add_command(label="Move out of Completed" if done else "Move to Completed", command=lambda: self.finish(target, not done))
                menu.add_command(label="Delete this chat…", command=lambda: self.delete_chats([target], f"the chat \u201c{target.title}\u201d"))
        elif node.startswith("p:"):
            key = node[2:]
            newest = max((c for c in self.members.get(key, []) if c.path), key=lambda c: c.when, default=None)
            if newest:
                menu.add_command(label="Open newest chat in the Claude app", command=lambda: self.open_in_claude(newest))
                menu.add_separator()
            ink = tk.Menu(menu, tearoff=False)
            self.colour_choices(ink, key)
            if key != "~":
                menu.add_command(label="Remove star" if key in self.config.get("starred", []) else "Star (keeps it at the top)",
                                 command=lambda: self.star(key))
            menu.add_cascade(label="Colour", menu=ink)
            if key != "~" and any(c.path for c in self.members.get(key, target)):
                menu.add_command(label="New chat here, from the project's notes", command=lambda: self.start_from_project(key))
                menu.add_command(label="New empty chat here", command=lambda: self.begin(Conversation(self.folder_of(key))))
            else:
                menu.add_command(label="New chat here", command=lambda: self.begin(Conversation(self.folder_of(key))))
            if key != "~":
                if len(target) > 1:
                    hidden = key in self.config.get("tucked", [])
                    menu.add_command(label="Show older chats" if hidden else "Hide older chats", command=lambda: self.tuck(key))
                menu.add_command(label="Upload to GitHub…", command=lambda: self.upload_project(key))
                menu.add_separator()
                menu.add_command(label="Rename…", command=lambda: self.rename_project(key))
                covers = tk.Menu(menu, tearoff=False)
                for extra in self.also(key):
                    covers.add_command(label=f"Take out  {extra}", command=lambda extra=extra: self.cover(key, extra, False))
                if self.also(key):
                    covers.add_separator()
                covers.add_command(label="Add a folder…", command=lambda: self.add_cover(key))
                menu.add_cascade(label="Other folders it covers", menu=covers)
                menu.add_command(label="Choose icon…", command=lambda: self.choose_icon(key))
                if icons.chosen(key).exists():
                    menu.add_command(label="Use the automatic icon", command=lambda: self.reset_icon(key))
                if os.path.isdir(self.folders.get(key, key)):
                    menu.add_command(label="Open its folder", command=lambda: os.startfile(self.folders.get(key, key)))
                menu.add_separator()
                menu.add_command(label="Take off the list (deletes nothing)", command=lambda: self.hide_project(key))
                menu.add_command(label="Delete project…", command=lambda: self.delete_project(key))
        else:
            menu.add_command(label="New project…", command=self.new_project)
        menu.tk_popup(e.x_root, e.y_root)

    def carry(self, _):
        if isinstance(getattr(self, "nodes", {}).get(getattr(self, "carrying", None)), Conversation):
            self.tree.configure(cursor="hand2")

    def drop(self, e):
        """Dragging a conversation onto a project files it there."""
        self.tree.configure(cursor="")
        c, node = getattr(self, "nodes", {}).get(getattr(self, "carrying", None)), self.tree.identify_row(e.y)
        self.carrying = None
        if isinstance(c, Conversation) and node:
            project = node if node == "done" or node.startswith("p:") else self.tree.parent(node)
            if project == "done":
                if c.sid and not self.is_finished(c):
                    self.finish(c, True)
            elif project.startswith("p:"):
                if self.is_finished(c):
                    self.finish(c, False)
                if project != "p:" + c.project[0]:
                    self.file_under(c, project[2:])

    def tuck(self, key):
        """Hide all but the newest conversation of a project, or show them again."""
        tucked = self.config.setdefault("tucked", [])
        if key in tucked:
            tucked.remove(key)
        else:
            tucked.append(key)
        self.save()
        self.fill_tree()

    def start_from_project(self, key):
        """A new conversation that begins with notes from the project's latest ones. Free until you send."""
        folder, name = self.folder_of(key), self.names.get(key) or os.path.basename(key)
        chats = [(c.path, c.title or "Chat", c.cwd) for c in sorted(self.members[key], key=lambda c: -c.when) if c.path]

        def then(result):
            if isinstance(result, Exception):
                messagebox.showerror("Clippy", f"I couldn't make the notes: {result}", parent=self.win)
                return
            file, before, after = result
            new = Conversation(folder, title=f"{name}: new chat", when=time.time())
            new.filed = self.folders.get(key, key) if new.project[0] != key else None
            new.draft = f'Read "{file.relative_to(folder)}" first: it holds notes from this project\'s earlier conversations. Then: '
            new.note = (f"A new chat for {name}, starting from its latest conversations.\n"
                        + (f"The last one carries about {round(before / 1000)}k tokens; these notes are about {max(1, round(after / 1000))}k.\n" if before else "")
                        + "Finish the message below with what you want.")
            if self.list_only:
                return self.begin(new)
            self.conversations.append(new)
            self.fill_tree()
            self.select(new)
        self.run_quietly(lambda: notes.make_project(name, folder, chats, self.also(key)), then)

    # sharing
    def upload_project(self, key):
        """Have Claude put a project on GitHub, in a conversation of its own."""
        folder = getattr(self, "folders", {}).get(key, key)
        if key == "~" or not os.path.isdir(folder):
            messagebox.showinfo("Clippy", "Pick a project with a folder first. This chat isn't in one.", parent=self.win)
            return None
        shown = getattr(self, "names", {}).get(key) or os.path.basename(folder)
        if self.also(key):
            messagebox.showinfo("Clippy", f"{shown} covers several folders, and GitHub wants one project at a time. "
                                          "Make a project for the one you want to upload, then upload that.", parent=self.win)
            return None
        box = tk.Toplevel(self.win, bg=BEIGE, padx=14, pady=12)
        box.title("Upload to GitHub")
        box.transient(self.win)
        box.resizable(False, False)
        font = ("Tahoma", pt(9))
        name = tk.StringVar(box, re.sub(r"[^A-Za-z0-9._-]+", "-", shown).strip("-.") or "project")
        seen = tk.StringVar(box, "private")
        tk.Label(box, text=f"Claude will get {folder} ready and put it on GitHub.\nIt shows you what will go up and asks before uploading.",
                 bg=BEIGE, font=font, justify="left").pack(anchor="w", pady=(0, 8))
        line = tk.Frame(box, bg=BEIGE)
        line.pack(fill="x")
        tk.Label(line, text="Name on GitHub", bg=BEIGE, font=font).pack(side="left")
        entry = tk.Entry(line, textvariable=name, font=font, width=34)
        entry.pack(side="left", padx=8)
        for value, words in (("private", "Private: only you can see it"), ("public", "Public: anyone can see it and use it")):
            tk.Radiobutton(box, text=words, value=value, variable=seen, bg=BEIGE, activebackground=BEIGE, font=font).pack(anchor="w")

        def begin(in_app):
            repo = re.sub(r"[^A-Za-z0-9._-]+", "-", name.get()).strip("-.")
            if not repo:
                return entry.focus_set()
            public = seen.get() == "public"
            words = UPLOAD.format(seen=seen.get(), name=repo, who="other people can install and use it" if public else "I have a copy there")
            box.destroy()
            if in_app or self.list_only:
                os.startfile("claude://code/new?" + urlencode({"q": words, "folder": folder}))
                return None
            new = Conversation(folder, title=f"Upload {shown} to GitHub", when=time.time())
            new.filed = folder if new.project[0] != key else None
            new.draft = words
            self.select(new)
            return self.send()

        row = tk.Frame(box, bg=BEIGE)
        row.pack(anchor="e", pady=(12, 0))
        tk.Button(row, text="Start", width=9, font=("Tahoma", pt(9), "bold"), command=lambda: begin(False),
                  state="normal" if self.signed_in or self.list_only else "disabled").pack(side="left", padx=(0, 5))
        if not self.list_only:
            tk.Button(row, text="Start in the Claude app", font=font, command=lambda: begin(True)).pack(side="left", padx=(0, 5))
        tk.Button(row, text="Cancel", width=9, font=font, command=box.destroy).pack(side="left")
        box.bind("<Escape>", lambda e: (box.destroy(), "break")[1])
        if self.dark:
            darken(box)
        box.geometry(f"+{self.win.winfo_rootx() + 80}+{self.win.winfo_rooty() + 80}")
        return box

    # starting again with notes
    def fresh_choices(self, menu, c):
        state = "normal" if c.path else "disabled"
        if not self.list_only:
            menu.add_command(label="Fresh start here, with notes", state=state, command=lambda: self.fresh_start(c, False))
        menu.add_command(label="Fresh start in the Claude app, with notes", state=state, command=lambda: self.fresh_start(c, True))
        menu.add_command(label="Just make the notes", state=state, command=lambda: self.fresh_start(c, None))

    def fresh_menu(self, x, y):
        menu = tk.Menu(self.win, tearoff=False)
        self.fresh_choices(menu, self.current)
        menu.tk_popup(x, y)

    def fresh_start(self, c, in_app):
        """Sum a conversation up in a README and begin a new, small one from it. Costs nothing until you send."""
        key = c.project[0]
        folder = self.folder_of(key)
        title = (c.title or "Chat").removeprefix("↪ ").removesuffix(" (fresh)")

        def then(result):
            if isinstance(result, Exception):
                messagebox.showerror("Clippy", f"I couldn't make the notes: {result}", parent=self.win)
                return
            file, before, after = result
            opening = f'Read "{file.relative_to(folder)}" first: it holds the notes from an earlier conversation. Then: '
            saved = f"The old conversation carries about {round(before / 1000)}k tokens; these notes are about {max(1, round(after / 1000))}k.\n" if before else ""
            if in_app:
                os.startfile("claude://code/new?" + urlencode({"q": opening, "folder": folder}))
            elif in_app is None:
                messagebox.showinfo("Clippy", f"The notes are in:\n{file}\n\n{saved}", parent=self.win)
            else:
                new = Conversation(folder, title=f"{title} (fresh)", when=time.time())
                new.filed, new.draft = c.filed, opening
                new.note = f"A fresh start, with the notes in\n{file}\n\n{saved}Finish the message below with what you want next."
                self.conversations.append(new)
                self.fill_tree()
                self.select(new)
        self.run_quietly(lambda: notes.make(c.path, title, c.cwd, folder, self.also(key)), then)

    def select(self, c):
        if self.current:
            self.current.draft = self.entry.get("1.0", "end-1c")
        self.current = c
        self.entry.delete("1.0", "end")
        self.entry.insert("1.0", c.draft)
        self.seen()
        self.show()
        if hasattr(self, "nodes"):
            self.mark_current()
        if c.path and not c.turn:
            self.load(c)
        (self.tree if self.list_only else self.entry).focus_set()

    def seen(self):
        if self.current and self.current.unread:
            self.current.unread = 0
            self.fill_tree()

    def load(self, c):
        def then(result):
            if not isinstance(result, Exception) and not c.turn:
                errors = [i for i in c.items[-1:] if i[0] == "error"]
                c.items, c.size = result[0] + errors, result[1]
                if c is self.current:
                    self.show()
        self.run_quietly(lambda: load_items(c.path), then)

    def show(self):
        c, text = self.current, self.text
        at_end = text.yview()[1] > 0.98 or getattr(self, "shown", None) is not c
        self.shown = c
        self.heading.configure(text="Projects" if self.list_only else f"{c.title or 'New chat'}   —   {getattr(self, "names", {}).get(c.project[0], c.project[1])}")
        text.configure(state="normal")
        text.delete("1.0", "end")
        speaker = None
        for kind, body in c.items + ([("claude", c.partial)] if c.partial else []):
            who = "you" if kind == "you" else "claude"
            if who != speaker:
                text.insert("end", "You\n" if who == "you" else "Claude\n", "who_" + who)
                speaker = who
            if kind == "claude":
                self.write_markdown(body)
            else:
                text.insert("end", body + "\n", kind if kind in ("tool", "error") else ())
        if not c.items and not c.partial:
            text.insert("end", "Loading…" if c.path and c.size < 0 else
                        c.note or f"It looks like you're starting a chat!\nClaude will work in {c.cwd}", "hint")
        text.configure(state="disabled")
        if at_end:
            text.see("end")
        last = None
        for word in self.words:  # point the words out in the chat too
            at = "end"
            for _ in range(200):
                at = text.search((r"\m" if word[0].isalnum() else "") + re.escape(word), at, "1.0", backwards=True, nocase=True, regexp=True)
                if not at:
                    break
                text.tag_add("found", at, f"{at}+{len(word)}c")
                last = last or at
        if last and at_end:
            text.see(last)
        self.show_ask()
        self.show_state()

    def write_markdown(self, body):
        code = False
        for line in body.split("\n"):
            if line.lstrip().startswith("```"):
                code = not code
                continue
            if code:
                self.text.insert("end", line + "\n", "code")
                continue
            heading = re.match(r"#{1,6}\s+(.*)", line)
            if heading:
                self.text.insert("end", heading[1].replace("**", "") + "\n", "title")
                continue
            line = re.sub(r"^(\s*)[-*]\s+", r"\1•  ", line)
            line = re.sub(r"\[([^\]]+)\]\(([^)\s]+)\)", r"\1", line)
            for part in re.split(r"(\*\*.+?\*\*|`[^`]+`)", line):
                if part.startswith("**") and len(part) > 4:
                    self.text.insert("end", part[2:-2], "bold")
                elif part.startswith("`") and len(part) > 2:
                    self.text.insert("end", part[1:-1], "code")
                else:
                    self.text.insert("end", part)
            self.text.insert("end", "\n")

    def show_state(self):
        c = self.current
        if not c or self.win is None:
            return
        self.button.configure(text="Stop" if c.turn else "Send", command=self.stop if c.turn else self.send,
                              state="normal" if c.turn or self.signed_in else "disabled")
        note = ("Waiting for your answer" if c.asks else "Claude is working…" if c.turn else
                "Checking your sign-in…" if self.signed_in is None and self.exe else
                "" if not self.signed_in else "Enter sends, Shift+Enter starts a new line")
        self.state_label.configure(text=note)

    def enter(self, event):
        if event.state & 1:  # Shift
            return None
        if not self.current.turn:
            self.send()
        return "break"

    # sending
    def send(self):
        c, words = self.current, self.entry.get("1.0", "end-1c").strip()
        if not words or c.turn or not self.signed_in:
            return
        if not os.path.isdir(c.cwd):
            c.items.append(("error", f"This conversation's folder is gone: {c.cwd}"))
            return self.show()
        # The app keeps its own copy of a conversation it has open, so carry on in a copy of ours.
        fork = bool(c.sid) and c.sid in open_in_app(self.projects.parent)
        if fork:
            c = Conversation(c.cwd, c.sid, None, "↪ " + (c.title or "Chat").removeprefix("↪ "), time.time())
            c.filed = self.current.filed
            c.items = self.current.items + [("tool", "This one is open in the Claude app, so I'm carrying on in a copy.")]
            self.current.draft = ""
            self.current = c
        if c not in self.conversations:
            self.conversations.append(c)
        c.title, c.when = c.title or " ".join(words.split())[:60], time.time()
        c.items.append(("you", words))
        try:
            c.turn = Turn(self.exe, c, words, MODES[self.mode.get()], fork, self.events, self.also_for(c))
        except OSError as error:
            c.items.append(("error", f"I couldn't start Claude Code: {error}"))
            return self.show()
        if fork:
            c.sid = None  # its own id arrives with the first event
        if c.sid and self.config.get("completed", {}).get(c.sid, c.sid in self.sections.ids):
            self.finish(c, False)  # you are using it again
        self.entry.delete("1.0", "end")
        self.text.yview_moveto(1)
        self.show()
        self.fill_tree()

    def stop(self):
        if self.current.turn:
            self.current.turn.stop()
            self.state_label.configure(text="Stopping…")

    def pump(self):
        changed = set()
        for _ in range(500):
            try:
                turn, data = self.events.get_nowait()
            except queue.Empty:
                break
            if turn is None:
                data()
            else:
                self.handle(turn, data)
                changed.add(turn.conversation)
        if changed and self.win is not None:
            if self.current in changed:
                self.show()
            self.fill_tree()
        self.root.after(120, self.pump)

    def handle(self, turn, data):
        c, kind = turn.conversation, data.get("type")
        if kind == "system" and data.get("subtype") == "init":
            c.sid = data.get("session_id") or c.sid
        elif kind == "stream_event" and not data.get("parent_tool_use_id"):
            delta = (data.get("event") or {}).get("delta") or {}
            if delta.get("type") == "text_delta":
                c.partial += delta.get("text", "")
        elif kind == "assistant":
            new = [] if data.get("error") else items_from(data)
            if any(k == "claude" for k, _ in new):
                c.partial = ""
            c.items += new
        elif kind == "control_request" and (data.get("request") or {}).get("subtype") == "can_use_tool":
            c.asks.append((data["request_id"], data["request"], turn))
        elif kind == "control_cancel_request":
            c.asks = [a for a in c.asks if a[0] != data.get("request_id")]
        elif kind == "result":
            if data.get("is_error") and not turn.stopped:
                message = str(data.get("result") or " ".join(map(str, data.get("errors") or [])) or "Something went wrong.")
                if "login" in message.lower():
                    self.signed_in = False
                    self.check_sign_in()
                    message = "I'm not signed in to Claude any more. Sign in above, then send that again."
                c.items.append(("error", message))
        elif kind == "ended":
            if data.get("error"):
                c.items.append(("error", data["error"]))
            if turn.stopped:
                c.items.append(("tool", "Stopped."))
            c.turn, c.partial, c.asks, c.when = None, "", [], time.time()
            if not self.looking_at(c) and not turn.stopped:
                c.unread = time.time()

    # Claude asking for something
    def show_ask(self):
        ask = self.current.asks[0] if self.current.asks else None
        if ask is getattr(self, "asked", None):
            return
        self.asked = ask
        for child in self.ask_frame.winfo_children():
            child.destroy()
        if not ask:
            return self.ask_frame.pack_forget()
        self.ask_frame.pack(side="bottom", fill="x", pady=(5, 0), before=self.body)
        _, request, _ = ask
        name, args = request.get("tool_name", ""), request.get("input") or {}
        self.fill_ask(name, args)
        if self.dark:
            darken(self.ask_frame)

    def fill_ask(self, name, args):
        if name == "AskUserQuestion" and args.get("questions"):
            return self.show_questions(args)
        titles = {"Bash": "Claude wants to run this command:", "PowerShell": "Claude wants to run this command:",
                  "Edit": "Claude wants to edit this file:", "Write": "Claude wants to write this file:",
                  "WebFetch": "Claude wants to open this page:", "ExitPlanMode": "Claude has a plan:"}
        if name in ("Bash", "PowerShell"):
            detail = str(args.get("command", ""))
        elif name == "Edit":
            detail = f"{args.get('file_path')}\n\n– {args.get('old_string', '')}\n\n+ {args.get('new_string', '')}"
        elif name == "Write":
            detail = f"{args.get('file_path')}\n\n{args.get('content', '')}"
        elif name == "ExitPlanMode":
            detail = str(args.get("plan", ""))
        else:
            detail = json.dumps(args, indent=2, ensure_ascii=False)
        self.ask_label(titles.get(name, f"Claude wants to use {tool_line(name, {})}:"))
        box = tk.Text(self.ask_frame, height=min(12, max(2, detail.count("\n") + 1 + len(detail) // 90)),
                      font=("Consolas", pt(9)), wrap="word", relief="solid", bd=1, padx=6, pady=4)
        box.insert("1.0", detail)
        box.configure(state="disabled")
        box.pack(fill="x", padx=10)
        plan = name == "ExitPlanMode"
        self.ask_buttons(("Go ahead" if plan else "Allow", lambda: self.reply({"behavior": "allow", "updatedInput": args})),
                         ("Keep planning" if plan else "Don't allow", lambda: self.reply(
                             {"behavior": "deny", "message": "The user said no to this. Ask them what they'd like instead."})))

    def ask_label(self, text):
        tk.Label(self.ask_frame, text=text, bg=CREAM, font=("Tahoma", pt(9), "bold"), anchor="w", justify="left",
                 wraplength=max(300, self.body.winfo_width() - 40)).pack(fill="x", padx=10, pady=(8, 3))

    def ask_buttons(self, *buttons):
        row = tk.Frame(self.ask_frame, bg=CREAM)
        row.pack(fill="x", padx=10, pady=8)
        for label, command in buttons:
            tk.Button(row, text=label, font=("Tahoma", pt(9)), padx=10, command=command).pack(side="left", padx=(0, 6))

    def show_questions(self, args):
        picks = []
        for q in args["questions"]:
            self.ask_label(q.get("question", ""))
            several, chosen, other = bool(q.get("multiSelect")), tk.StringVar(self.win), tk.StringVar(self.win)
            boxes = []
            for option in q.get("options", []):
                label = option.get("label", "")
                shown = label + (f"  –  {option['description']}" if option.get("description") else "")
                look = dict(text=shown, bg=CREAM, activebackground=CREAM, font=("Tahoma", pt(9)), anchor="w", justify="left",
                            wraplength=max(280, self.body.winfo_width() - 70))
                if several:
                    ticked = tk.BooleanVar(self.win)
                    boxes.append((label, ticked))
                    tk.Checkbutton(self.ask_frame, variable=ticked, **look).pack(fill="x", padx=10)
                else:
                    tk.Radiobutton(self.ask_frame, variable=chosen, value=label, tristatevalue="\0", **look).pack(fill="x", padx=10)
            row = tk.Frame(self.ask_frame, bg=CREAM)
            row.pack(fill="x", padx=14)
            tk.Label(row, text="Or type your own:", bg=CREAM, font=("Tahoma", pt(9))).pack(side="left")
            tk.Entry(row, textvariable=other, font=("Tahoma", pt(9))).pack(side="left", fill="x", expand=True, padx=6)
            picks.append((q.get("question", ""), chosen, boxes, other))

        def answer():
            answers = {}
            for question, chosen, boxes, other in picks:
                words = [label for label, ticked in boxes if ticked.get()] + [chosen.get(), other.get().strip()]
                if not boxes and other.get().strip():
                    words = [other.get().strip()]
                answers[question] = ", ".join(w for w in words if w)
            if all(answers.values()):
                self.reply({"behavior": "allow", "updatedInput": {**args, "answers": answers}})
            else:
                self.state_label.configure(text="Pick an answer for each question first")
        self.ask_buttons(("Answer", answer), ("Skip", lambda: self.reply(
            {"behavior": "deny", "message": "The user skipped the question."})))

    def reply(self, response):
        request_id, _, turn = self.current.asks.pop(0)
        turn.answer(request_id, response)
        self.show()
        self.fill_tree()

    def shut_down(self):
        if self.ideas.is_open():
            self.ideas.close()
        if self.docked:
            self.dock.let_go()
        for c in self.conversations:
            if c.turn:
                c.turn.stopped = True
                c.turn.kill()
