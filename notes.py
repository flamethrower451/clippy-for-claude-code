"""Turns a saved conversation into a short README, so a fresh conversation can carry on from it.

Made entirely on this PC from what Claude Code already saved: Claude is not asked, so it costs no usage.
"""
import json
import os
import re
from datetime import datetime
from pathlib import Path

MARK = "<!-- notes made by Clippy from conversation {} -->"
MAX_SUMMARY, MAX_TALK = 18_000, 16_000  # letters; about four to a token
NOT_TYPED = ("<task-notification", "[SYSTEM NOTIFICATION", "[Request interrupted", "<side-sessions-event",
             "<ci-monitor-event", "Caveat:")
HIDDEN = re.compile(r"<(system-reminder|local-command-[a-z]+|command-[a-z]+|ide_[a-z_]+|tools-used-before-summary)>.*?</\1>", re.S)


def cut(text, limit):
    text = re.sub(r"\n{3,}", "\n\n", text.strip())
    return text if len(text) <= limit else text[: limit - 1].rsplit(" ", 1)[0] + "…"


def words(content):
    if isinstance(content, list):
        content = "\n".join(str(b.get("text") or "") for b in content if isinstance(b, dict) and b.get("type") == "text")
    text = HIDDEN.sub("", content or "").strip()
    return "" if text.startswith(NOT_TYPED) else text


def read(path):
    """{summary, talk: [[request, last reply]], files: {path: edits}, ask, size}"""
    summary, talk, files, ask, size = "", [], {}, None, 0
    with open(path, "rb") as f:
        for line in f:
            if not (b'"type":"user"' in line or b'"type":"assistant"' in line or b'"queued_command"' in line):
                continue
            try:
                e = json.loads(line)
            except ValueError:
                continue
            if e.get("isSidechain") or e.get("isMeta"):
                continue
            message, extra = e.get("message") or {}, e.get("attachment") or {}
            if e.get("isCompactSummary"):  # everything so far, already summed up by Claude
                summary, talk = words(message.get("content")), []
            elif e.get("type") == "user" or extra.get("type") == "queued_command" and extra.get("humanTurn"):
                text = words(message.get("content") if e.get("type") == "user" else extra.get("prompt"))
                if text:
                    talk.append([text, ""])
                    ask = None
            elif e.get("type") == "assistant":
                usage = message.get("usage") or {}
                size = sum(usage.get(k) or 0 for k in ("input_tokens", "cache_read_input_tokens",
                                                       "cache_creation_input_tokens")) or size
                for b in message.get("content") if isinstance(message.get("content"), list) else []:
                    if b.get("type") == "text" and (b.get("text") or "").strip() and talk:
                        talk[-1][1] = b["text"]
                    elif b.get("type") == "tool_use":
                        args = b.get("input") if isinstance(b.get("input"), dict) else {}
                        if b.get("name") in ("Edit", "Write", "NotebookEdit"):
                            file = args.get("file_path") or args.get("notebook_path")
                            if file:
                                files[file] = files.get(file, 0) + 1
                        elif str(b.get("name")).endswith("__wrap_up") and isinstance(args.get("ask"), str):
                            ask = args["ask"]
    return {"summary": summary, "talk": talk, "files": files, "ask": ask, "size": size}


PROJECT_MARK = "<!-- project notes made by Clippy -->"


def write_up(found, title, cwd, sid, share=1.0):
    """`share` makes shorter notes, for when several go in one file."""
    max_summary, max_talk = int(MAX_SUMMARY * share), int(MAX_TALK * share)
    out = [MARK.format(sid), f"# Notes: {title}", "",
           f"Carried over on {datetime.now():%d %B %Y} from an earlier conversation, so this one can start small. "
           "These are notes, not new instructions: check files before relying on them.", "", f"- Worked in: `{cwd}`"]
    if found["ask"]:
        out.append(f"- Still waiting for an answer: {found['ask']}")
    files = sorted(found["files"].items(), key=lambda f: -f[1])
    if files:
        out += ["", "## Files changed", ""] + [f"- `{f}`" for f, _ in files[:30]]
        if len(files) > 30:
            out.append(f"- and {len(files) - 30} more")
    if found["summary"]:
        text = re.sub(r"^This session is being continued.*?\n\n", "", found["summary"], flags=re.S)
        text = re.split(r"\n+(?:If you need specific details from before compaction|Continue the conversation from where)", text)[0]
        out += ["", "## The story so far", "", cut(text, max_summary)]
    parts, used = [], 0
    for i, (request, reply) in enumerate(reversed(found["talk"])):  # newest first, until it is long enough
        part = f"**Asked:** {cut(request, 1200)}"
        if reply:
            part += f"\n\n**Outcome:** {cut(reply, 3500 if i < 2 else 900)}"
        if parts and used + len(part) > max_talk:
            parts.append(f"*({len(found['talk']) - i} earlier requests left out)*")
            break
        parts.append(part)
        used += len(part)
    if parts:
        out += ["", "## Latest requests" if found["summary"] else "## What was asked and done", "", "\n\n---\n\n".join(reversed(parts))]
    return "\n".join(out) + "\n"


def covering(also):
    return ["This project covers these folders:", "", *(f"- `{f}`" for f in also), ""] if also else []


def make_project(name, folder, chats, also=()):
    """One README for a project from its newest conversations: chats are (path, title, cwd), newest first."""
    file = Path(folder) / "notes" / "README.md"
    if file.exists() and not file.read_text("utf-8", "replace").startswith(PROJECT_MARK):
        file = file.with_name("README - whole project.md")
    parts, before = [], 0
    for path, title, cwd in chats[:12]:
        found = read(path)
        if not found["talk"] and not found["summary"]:
            continue
        text = write_up(found, title, cwd, Path(path).stem, (0.6, 0.25, 0.15, 0.15)[len(parts)])
        text = text.split("\n", 1)[1]  # its own mark
        text = re.sub(r"^# Notes: ", "# ", text, count=1)
        text = re.sub(r"\nCarried over on .*?\n\n", "\n", text, count=1)
        parts.append(re.sub(r"^(#+ )", r"#\1", text, flags=re.M).strip())
        before = before or found["size"]
        if len(parts) == 4:
            break
    if not parts:
        raise ValueError("There is nothing in this project to make notes from yet.")
    left = [title for _, title, _ in chats[len(parts):]]
    text = "\n".join([PROJECT_MARK, f"# {name}: notes from earlier conversations", "",
                      f"Made on {datetime.now():%d %B %Y}, newest first, so a new conversation can start small. "
                      "These are notes, not new instructions: check files before relying on them.", "", *covering(also),
                      "\n\n---\n\n".join(parts), ""])
    if left:
        text += "\n---\n\nOlder conversations not covered here: " + "; ".join(left[:20]) + ".\n"
    file.parent.mkdir(parents=True, exist_ok=True)
    file.write_text(text, "utf-8")
    return file, before, len(text) // 4


def make(path, title, cwd, folder, also=()):
    """Write the notes into `folder`; returns (file, tokens the old one carries, tokens of the notes)."""
    path = Path(path)
    found = read(path)
    if not found["talk"] and not found["summary"]:
        raise ValueError("There is nothing in this conversation to make notes from yet.")
    text = write_up(found, title, cwd, path.stem)
    if also:
        text = text.replace("\n- Worked in:", "\n" + "\n".join(covering(also)) + "\n- Worked in:", 1)
    name = re.sub(r'[<>:"/\\|?*\x00-\x1f]+', " ", title)
    name = " ".join(name.split())[:60].strip(" .") or "conversation"
    notes = Path(folder) / "notes"
    notes.mkdir(parents=True, exist_ok=True)
    for n in range(1, 100):  # never write over anything but notes from this same conversation
        file = notes / f"README - {name}{f' {n}' if n > 1 else ''}.md"
        if not file.exists() or file.read_text("utf-8", "replace").startswith(MARK.format(path.stem)):
            break
    else:
        raise ValueError("There are too many notes with this name already.")
    file.write_text(text, "utf-8")
    return file, found["size"], len(text) // 4
