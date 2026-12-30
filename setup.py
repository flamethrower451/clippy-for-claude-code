"""Sets Clippy up on this PC: the picture library he needs, and his add-on in Claude Code. Safe to run again.

    python setup.py            set up and start him
    python setup.py --remove   take the add-on out of Claude Code
"""
import importlib.util
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
ADD_ON = "clippy@clippy-desktop"


def claude(exe, *args):
    done = subprocess.run([exe, "plugin", *args], capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=120)
    return done.returncode == 0, (done.stdout + done.stderr).strip()


def other_copy():
    """The folder of another Clippy that Claude Code is connected to, if there is one."""
    base = Path(os.environ.get("CLAUDE_CONFIG_DIR") or Path.home() / ".claude")
    try:
        known = json.loads((base / "plugins" / "known_marketplaces.json").read_text("utf-8"))
        folder = Path(known[ADD_ON.split("@")[1]]["source"]["path"]).parent
    except (OSError, ValueError, KeyError, TypeError):
        return None
    return None if os.path.normcase(folder) == os.path.normcase(HERE) else folder


def bring_over(old):
    """Settings, ideas, notes and icons from the Clippy there was before. Copies only, and never over ones that are here."""
    for name in ("clippy.json", "ideas.json", "notes", "icons"):
        if (old / name).is_file() and not (HERE / name).exists():
            shutil.copyfile(old / name, HERE / name)
        elif (old / name).is_dir() and not (HERE / name).exists():
            shutil.copytree(old / name, HERE / name)


def main():
    for stream in (sys.stdout, sys.stderr):
        stream.reconfigure(encoding="utf-8", errors="replace")
    if sys.platform != "win32":
        return "Clippy only works on Windows."
    if sys.version_info < (3, 12):
        return f"Clippy needs Python 3.12 or newer; this is {sys.version.split()[0]}. Get it from https://www.python.org/downloads/"
    if importlib.util.find_spec("tkinter") is None:
        return "This Python came without tkinter. Install Python again from https://www.python.org/downloads/"
    remove = "--remove" in sys.argv
    if not remove and importlib.util.find_spec("PIL") is None:
        print("Getting Pillow, which he needs to draw himself...")
        if subprocess.run([sys.executable, "-m", "pip", "install", "--user", "pillow"]).returncode:
            return "Pillow could not be installed. Check your internet connection and try again."
        importlib.invalidate_caches()
    if not remove and not any((HERE / "art" / "sheets").glob("*_sheet.png")):
        return f"His pictures are missing from {HERE / 'art' / 'sheets'}. See README.md."

    from chat import find_claude
    exe, old = find_claude(), other_copy()
    if not exe:
        print("NOTE: I couldn't find Claude Code on this PC. Clippy still works, but he has nothing to watch until you have it. "
              "Run this setup again once it's installed.")
    elif remove and old:
        print("Claude Code is connected to another copy of Clippy, so that is left alone.")
    elif remove:
        print(claude(exe, "uninstall", ADD_ON)[1])
        print(claude(exe, "marketplace", "remove", ADD_ON.split("@")[1])[1])
        return None
    else:
        print("Adding his add-on to Claude Code...")
        if old:
            bring_over(old)
            claude(exe, "marketplace", "remove", ADD_ON.split("@")[1])
        claude(exe, "marketplace", "add", str(HERE / "mod"))  # says no when it is there already, which is fine
        worked, said = claude(exe, "install", ADD_ON, "--scope", "user")
        if not worked and "already" not in said.lower():
            print(f"NOTE: His add-on could not be added, so the batteries and approval badges may lag behind. Claude Code said:\n{said}")
    if not remove and "--no-start" not in sys.argv:
        os.startfile(HERE / "Start Clippy.bat")
        print("Done. Clippy is on your desktop. Click him to chat, right-click him for his menu.")
    return None


if __name__ == "__main__":
    problem = main()
    if problem:
        print(problem)
        sys.exit(1)
