"""Makes Clippy-Setup.exe:  python installer/build.py [folder to put it in]

Only files that are in git go in, so nothing of yours can. Python and Pillow are copied from the ones running this,
and the program around them is made with the C# compiler that comes with Windows. Nothing is downloaded.
"""
import shutil
import subprocess
import sys
import zipfile
from pathlib import Path

import PIL

HERE = Path(__file__).resolve().parent
ROOT, BASE = HERE.parent, Path(sys.base_prefix)
OUT = Path(sys.argv[1] if len(sys.argv) > 1 else HERE / "out").resolve()
CSC = Path(r"C:\Windows\Microsoft.NET\Framework64\v4.0.30319\csc.exe")
LEFT_OUT = ("installer/", "screenshots/", "make_", ".git", "Install Clippy.bat", "All of Clippys", "mod/hooks/register.test")
NOT_NEEDED = {"test", "idlelib", "ensurepip", "turtledemo", "site-packages", "__pycache__", "pydoc_data", "demos"}
PTH = f"python{sys.version_info.major}{sys.version_info.minor}"


def runtime():
    """(file, place) of a Python that needs nothing on the PC and ignores any other Python there."""
    for name in ("python.exe", "pythonw.exe", "python3.dll", PTH + ".dll", "vcruntime140.dll", "vcruntime140_1.dll", "LICENSE.txt"):
        yield BASE / name, f"python/{name}"
    for top in ("Lib", "DLLs", "tcl"):
        for file in (BASE / top).rglob("*"):
            inside = file.relative_to(BASE)
            if file.is_file() and not NOT_NEEDED & set(inside.parts) and not file.name.startswith(("_test", "_ctypes_test")) and file.suffix not in (".lib", ".pdb"):
                yield file, "python/" + inside.as_posix()
    packages = Path(PIL.__file__).parent.parent
    for folder in (packages / "PIL", *packages.glob("pillow-*.dist-info")):
        for file in folder.rglob("*"):
            if file.is_file() and "__pycache__" not in file.parts and file.name not in ("RECORD", "INSTALLER", "direct_url.json"):
                yield file, "python/Lib/site-packages/" + file.relative_to(packages).as_posix()


def compile_to(exe, *more):
    version = (ROOT / "VERSION").read_text("utf-8").strip()
    about = OUT / "about.cs"
    about.write_text(f'[assembly: System.Reflection.AssemblyVersion("{version}")]\n[assembly: System.Reflection.AssemblyTitle("Clippy for Claude Code")]\n'
                     '[assembly: System.Reflection.AssemblyProduct("Clippy for Claude Code (unofficial fan project)")]\n', "utf-8")
    wpf = [f"/r:{name}.dll" for name in ("System.Windows.Forms", "System.Drawing", "System.IO.Compression", "System.IO.Compression.FileSystem", "System.Core")]
    subprocess.run([str(CSC), "/nologo", "/target:winexe", "/platform:x64", "/optimize", f"/out:{exe}", f"/win32icon:{ROOT / 'icon.ico'}",
                    f"/win32manifest:{HERE / 'app.manifest'}", *wpf, *more, str(HERE / "Setup.cs"), str(about)], check=True)
    about.unlink()


def main():
    OUT.mkdir(parents=True, exist_ok=True)
    payload, uninstaller, picture = OUT / "payload.zip", OUT / "uninstaller.exe", OUT / "picture.png"
    ours = subprocess.run(["git", "ls-files", "-z"], cwd=ROOT, capture_output=True, check=True).stdout.decode("utf-8").split("\0")
    with zipfile.ZipFile(payload, "w", zipfile.ZIP_DEFLATED, compresslevel=9) as z:
        for name in ours:
            if name and not name.startswith(LEFT_OUT):
                z.write(ROOT / name, name)
        for file, place in runtime():
            z.write(file, place)
        z.writestr(f"python/{PTH}._pth", "Lib\nDLLs\nLib/site-packages\n..\n")
    from PIL import Image
    with Image.open(ROOT / "icon.ico") as icon:
        icon.convert("RGBA").save(picture)
    compile_to(uninstaller, f"/resource:{picture},picture")
    compile_to(OUT / "Clippy-Setup.exe", f"/resource:{payload},payload", f"/resource:{uninstaller},uninstaller", f"/resource:{picture},picture")
    for file in (payload, uninstaller, picture):
        file.unlink()
    print(OUT / "Clippy-Setup.exe", f"{(OUT / 'Clippy-Setup.exe').stat().st_size / 1e6:.1f} MB")


if __name__ == "__main__":
    main()
