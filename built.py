"""Works out which folder the thing made in a conversation lives in, from the files Claude touched there."""
import json
import os
import re
from collections import Counter
from pathlib import Path

PATHS = re.compile(r"""(?<![\w/\\])(?:[A-Za-z]:[\\/]|/[a-z]/)[^\s"'`<>|*?:;,()\[\]{}=$]+(?: [^\s"'`<>|*?:;,()\[\]{}=$\\/-]+(?=[\\/]))*[^\s"'`<>|*?:;,()\[\]{}=$]*""")
QUOTED = re.compile(r"""["'](?:[A-Za-z]:[\\/]|/[a-z]/)[^"'<>|*?\r\n]+["']""")
SIGNS = {".git", "package.json", "pyproject.toml", "requirements.txt", "cargo.toml", "build.gradle", "build.gradle.kts",
         "pom.xml", "cmakelists.txt", "makefile", "go.mod", "readme.md", "readme.txt", "claude.md"}
SKIP = ("\\appdata\\", "\\.claude", "\\windows\\", "\\program files", "\\programdata\\", "\\temp\\", "\\tmp\\", "\\cache\\",
        "\\node_modules\\", "\\site-packages\\", "\\$recycle.bin\\")
SHARED = {"desktop", "documents", "downloads", "pictures", "videos", "music", "onedrive"}  # hold many things


def is_shared(folder):
    """Drives, S:\\Dev, Downloads and so on: places projects sit in, not projects."""
    parts = folder.parts
    if len(parts) < 3:
        return True
    if parts[1].lower() == "users":
        return len(parts) < 4 or len(parts) == 4 and parts[3].lower() in SHARED
    return False


def has_sign(folder):
    try:
        return any(e.name.lower() in SIGNS or e.name.lower().endswith((".sln", ".csproj", ".spec")) for e in os.scandir(folder))
    except OSError:
        return False


def touched(path):
    """Paths in a conversation and how much they count: files written most, ones named in commands less."""
    seen = Counter()
    with open(path, "rb") as f:
        for line in f:
            if b'"tool_use"' not in line or b'"type":"assistant"' not in line:
                continue
            try:
                content = (json.loads(line).get("message") or {}).get("content")
            except ValueError:
                continue
            for b in content if isinstance(content, list) else []:
                args = b.get("input") if isinstance(b, dict) and b.get("type") == "tool_use" else None
                if not isinstance(args, dict):
                    continue
                file = args.get("file_path") or args.get("notebook_path")
                if file:
                    seen[str(file)] += 6 if b.get("name") in ("Edit", "Write", "NotebookEdit") else 1
                command = args.get("command")
                if isinstance(command, str):
                    quoted = [q[1:-1] for q in QUOTED.findall(command[:20_000])]
                    for found in {*quoted, *PATHS.findall(QUOTED.sub(" ", command[:20_000]))}:
                        seen[found] += 1
    return seen


def folder_of(path, cwd=None):
    """The likeliest project folders, best first: [(folder, share of the work there)]."""
    score, exists = Counter(), {}
    for name, weight in touched(path).items():
        name = re.sub(r"^/([a-z])/", lambda m: m[1].upper() + ":/", name.replace("\\\\", "\\"))
        name = os.path.normpath(name.rstrip(" .\\/"))
        if any(skip in name.lower() + "\\" for skip in SKIP) or not re.match(r"[A-Za-z]:\\", name):
            continue
        for folder in (Path(name), *Path(name).parents):
            if is_shared(folder):
                break
            if folder not in exists:
                exists[folder] = folder.is_dir()
            if exists[folder]:
                score[folder] += weight
    total = sum(n for folder, n in score.items() if is_shared(folder.parent))
    best = []
    for top, n in sorted(((f, n) for f, n in score.items() if is_shared(f.parent)), key=lambda f: -f[1])[:12]:
        folder = top
        while not has_sign(folder):  # S:\Games\Tools\MyApp: go down while nearly everything happened in one place
            inner = [f for f, m in score.items() if f.parent == folder and m >= 0.8 * score[folder]]
            if not inner or inner[0].name.lower() in ("src", "source", "app", "lib", "dist", "build"):
                break
            folder = inner[0]
        best.append((str(folder), n / total))
    return best
