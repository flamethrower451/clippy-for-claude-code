"""Finds words in your conversations. Keeps a small text-only copy of each in search/, on this PC, so later searches are quick."""
import json
import re
import threading
import time
from pathlib import Path

ASIDE = re.compile(r"<(system-reminder|local-command-[a-z]+|command-[a-z]+|ide_[a-z_]+)>.*?</\1>", re.S)
HEAD = 16  # letters at the start of each file: how much of the conversation has been read


def said(line):
    """What you or Claude said in one line of a saved conversation; not files, commands or their output."""
    if len(line) > 5_000_000 or b'"tool_result"' in line or b'"text"' not in line and b'"content":"' not in line:
        return ""
    try:
        entry = json.loads(line)
        if entry.get("type") not in ("user", "assistant") or entry.get("isMeta") or entry.get("isSidechain"):
            return ""
        content = entry["message"]["content"]
        if not isinstance(content, str):
            content = "\n".join(part["text"] for part in content if part.get("type") == "text")
        return ASIDE.sub("", content).strip().casefold()
    except (ValueError, KeyError, TypeError, AttributeError):
        return ""


def start(word):
    """A pattern for words that begin like this: "hat" finds hats, not "that"."""
    return re.compile((r"\b" if word[0].isalnum() else "") + re.escape(word))


class Index:
    def __init__(self, folder):
        self.folder, self.lock = Path(folder), threading.Lock()

    def file(self, sid):
        return self.folder / f"{sid}.txt"

    def forget(self, sid):
        self.file(sid).unlink(missing_ok=True)

    def text(self, sid, path):
        """Everything said in a conversation, after reading only what is new in it."""
        file, size, old = self.file(sid), path.stat().st_size, b""
        try:
            old = file.read_bytes()
            done = int(old[:HEAD])
        except (OSError, ValueError):
            done = 0
        if done > size:
            done = 0
        before = old[HEAD:].decode("utf-8", "replace") if done else ""
        if done == size:
            return before
        new, at, rested = [], done, done
        with open(path, "rb") as f:
            f.seek(done)
            for line in f:
                if not line.endswith(b"\n"):
                    break  # still being written
                at += len(line)
                words = said(line)
                if words:
                    new.append(words)
                if at - rested > 4_000_000:
                    time.sleep(0.002)  # leave room for his animations
                    rested = at
        text = before + "".join("\n" + words for words in new)
        self.folder.mkdir(exist_ok=True)
        file.write_bytes(str(at).ljust(HEAD).encode() + text.encode("utf-8", "replace"))
        return text

    def find(self, chats, words):
        """{id: how often the words come up} for the chats that hold them all. chats: {id: (path, title and project)}"""
        found, patterns = {}, [start(word) for word in words]
        with self.lock:
            for sid, (path, name) in chats.items():
                try:
                    text = self.text(sid, path)
                except OSError:
                    continue
                counts = [sum(1 for _ in p.finditer(text)) if word in text else 0 for p, word in zip(patterns, words)]
                if all(count or p.search(name) for count, p in zip(counts, patterns)):
                    found[sid] = min(counts)
        return found
