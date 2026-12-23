"""Sets Clippy up on this PC: the picture library he needs, and his add-on in Claude Code. Safe to run again.

    python setup.py            set up and start him
    python setup.py --remove   take the add-on out of Claude Code
"""
import importlib.util
import os
import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
ADD_ON = "clippy@clippy-desktop"


def claude(exe, *args):
    done = subprocess.run([exe, "plugin", *args], capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=120)
    return done.returncode == 0, (done.stdout + done.stderr).strip()


def main():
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
    exe = find_claude()
    if not exe:
        print("Claude Code was not found. Clippy will still start; run this again once Claude Code is installed.")
    elif remove:
        print(claude(exe, "uninstall", ADD_ON)[1])
        print(claude(exe, "marketplace", "remove", ADD_ON.split("@")[1])[1])
        return None
    else:
        print("Adding his add-on to Claude Code...")
        claude(exe, "marketplace", "add", str(HERE / "mod"))  # says no when it is there already, which is fine
        worked, said = claude(exe, "install", ADD_ON, "--scope", "user")
        if not worked and "already" not in said.lower():
            print(f"That did not work, so the batteries and approval badges may lag behind. Claude Code said:\n{said}")
    if not remove and "--no-start" not in sys.argv:
        os.startfile(HERE / "Start Clippy.bat")
        print("Done. Clippy is on your desktop. Click him to chat, right-click him for his menu.")
    return None


if __name__ == "__main__":
    problem = main()
    if problem:
        print(problem)
        sys.exit(1)
