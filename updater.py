"""Gets the newest Clippy from GitHub, only when you ask. Your settings, chats, notes and icons are left alone."""
import io
import os
import re
import shutil
import subprocess
import sys
import time
import urllib.request
import zipfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO = "flamethrower451/clippy-for-claude-code"
VERSION_URL = f"https://raw.githubusercontent.com/{REPO}/main/VERSION"
ZIP_URL = f"https://github.com/{REPO}/archive/refs/heads/main.zip"
YOURS = {"clippy.json", "link", "chats", "notes", "icons", "projects", "search", ".git", "python", "ideas.json"}


def here():
    try:
        return (HERE / "VERSION").read_text("utf-8").strip()
    except OSError:
        return "0"


def number(version):
    if not re.fullmatch(r"\d+(\.\d+){0,3}", version):
        raise ValueError("GitHub's answer wasn't a version number.")
    return [int(n) for n in version.split(".")]


def fetch(url, limit):
    with urllib.request.urlopen(urllib.request.Request(url, headers={"User-Agent": "clippy-updater"}), timeout=60) as answer:
        data = answer.read(limit + 1)
    if len(data) > limit:
        raise ValueError("The download is bigger than expected.")
    return data


def newer():
    """The newest version, or None if this is it."""
    latest = fetch(VERSION_URL, 100).decode("utf-8", "replace").strip()
    return latest if number(latest) > number(here()) else None


def is_working_copy():
    return (HERE / ".git").exists()


def install():
    """Download it all and check it before changing anything here."""
    if is_working_copy():
        raise ValueError("This is the copy Clippy is being worked on in, so I won't write over it.")
    fresh = HERE / "update-download"
    shutil.rmtree(fresh, ignore_errors=True)
    try:
        with zipfile.ZipFile(io.BytesIO(fetch(ZIP_URL, 400_000_000))) as z:
            z.extractall(fresh)  # keeps every file inside the folder
        top = next(p for p in fresh.iterdir() if p.is_dir())
        if not (top / "clippy.pyw").exists() or not (top / "VERSION").exists():
            raise ValueError("The download isn't a whole Clippy.")
        for code in (*top.glob("*.py"), *top.glob("*.pyw")):
            compile(code.read_text("utf-8"), code.name, "exec")
        files = [f for f in top.rglob("*") if f.is_file() and f.relative_to(top).parts[0] not in YOURS]
        for file in sorted(files, key=lambda f: f.name == "VERSION"):  # last, so a stopped update is offered again
            to = HERE / file.relative_to(top)
            to.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(file, to)
    finally:
        shutil.rmtree(fresh, ignore_errors=True)


def start_again():
    """Open him again once this one has closed."""
    subprocess.Popen([sys.executable, "-B", str(HERE / "updater.py"), "--start"], cwd=HERE, creationflags=0x00000008)


if __name__ == "__main__" and "--start" in sys.argv:
    time.sleep(3)
    os.startfile(HERE / "Start Clippy.bat")
