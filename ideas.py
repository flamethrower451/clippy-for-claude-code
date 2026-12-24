"""Your ideas: a place to write things down, and to turn them into a chat or a project later.

They are kept in ideas.json here and go nowhere until you use one.
"""
import json
import os
import time
import tkinter as tk
from datetime import datetime
from pathlib import Path
from tkinter import messagebox, ttk
from urllib.parse import quote

FILE = Path(__file__).resolve().parent / "ideas.json"
LONGEST = 1800  # letters a link to the Claude app can safely carry


def first_line(text, limit=60):
    line = next((" ".join(part.split()) for part in text.splitlines() if part.strip()), "")
    return line if len(line) <= limit else line[:limit].rsplit(" ", 1)[0] + "…"


class Notebook:
    """The ideas themselves, newest first: {"text", "made", "used": [project names]}"""
    def __init__(self, file=FILE):
        self.file, self.ideas = Path(file), []
        try:
            found = json.loads(self.file.read_text("utf-8"))
            self.ideas = [{"text": str(i["text"]), "made": float(i.get("made", 0)), "used": list(i.get("used", []))} for i in found]
        except FileNotFoundError:
            pass
        except (OSError, ValueError, KeyError, TypeError, AttributeError):  # never write over something that can't be read
            try:
                self.file.replace(self.file.with_name(f"ideas unreadable {int(time.time())}.json"))
            except OSError:
                pass

    def save(self):
        fresh = self.file.with_suffix(".tmp")
        fresh.write_text(json.dumps([i for i in self.ideas if i["text"].strip()], ensure_ascii=False, indent=1), "utf-8")
        os.replace(fresh, self.file)


class Ideas:
    """The window. `chat` is Clippy's chat, which knows the projects."""
    def __init__(self, chat, file=FILE):
        self.chat, self.book, self.win, self.current, self.waiting = chat, Notebook(file), None, None, None

    def is_open(self):
        return self.win is not None and self.win.winfo_exists()

    def open(self):
        if self.is_open():
            self.win.deiconify()
            self.win.lift()
            return self.text.focus_force()
        import chat as ui
        self.ui = ui
        pt, beige, k = ui.pt, ui.BEIGE, self.chat.root.winfo_fpixels("1i") / 96 * ui.zoom
        font = ("Tahoma", pt(9))
        self.win = win = tk.Toplevel(self.chat.root, bg=beige, padx=8, pady=8)
        win.title("Ideas")
        win.minsize(round(330 * k), round(320 * k))
        wide, high = round(400 * k), round(460 * k)
        x, y = self.chat.win.winfo_rootx() + 40, self.chat.win.winfo_rooty() + 60
        win.geometry(self.chat.config.get("ideas_at") or f"{wide}x{high}+{x}+{y}")
        win.protocol("WM_DELETE_WINDOW", self.close)
        win.bind("<Escape>", lambda e: self.close())

        top = tk.Frame(win, bg=beige)
        top.pack(fill="x", pady=(0, 5))
        tk.Button(top, text="New idea", font=font, command=self.new).pack(side="left")
        self.delete_button = tk.Button(top, text="Delete…", font=font, command=self.delete)
        self.delete_button.pack(side="right")
        self.hint = tk.Label(top, bg=beige, fg="#55553f", font=("Tahoma", pt(8)))
        self.hint.pack(side="left", padx=8)

        foot = tk.Frame(win, bg=beige)
        foot.pack(side="bottom", fill="x", pady=(5, 0))
        self.copy_button = tk.Button(foot, text="Copy", font=font, command=self.copy)
        self.send_button = tk.Button(foot, text="Use in a project…", font=font, command=self.choose)
        self.make_button = tk.Button(foot, text="New project…", font=font, command=self.make)
        for button in (self.copy_button, self.send_button, self.make_button):
            button.pack(side="left", padx=(0, 5))

        style = "Dark.Clippy." if self.chat.dark else ""
        holder = tk.Frame(win)
        holder.pack(fill="x")
        self.list = ttk.Treeview(holder, show="tree", selectmode="browse", height=7, style=(style or "Clippy.") + "Treeview")
        bar = ttk.Scrollbar(holder, style=style + "Vertical.TScrollbar", command=self.list.yview)
        self.list.configure(yscrollcommand=bar.set)
        bar.pack(side="right", fill="y")
        self.list.pack(side="left", fill="both", expand=True)
        self.list.bind("<<TreeviewSelect>>", self.picked)
        self.list.bind("<Delete>", lambda e: self.delete())

        write = tk.Frame(win, bg=beige)
        write.pack(fill="both", expand=True, pady=(5, 0))
        tk.Button(write, text="\U0001F3A4", width=3, font=("Segoe UI Emoji", pt(12)),
                  command=lambda: self.chat.dictate(self.text)).pack(side="right", fill="y", padx=(5, 0))
        self.text = tk.Text(write, height=4, width=10, font=("Tahoma", pt(10)), wrap="word", relief="solid", bd=1, padx=6, pady=5, undo=True)
        self.text.pack(side="left", fill="both", expand=True)
        self.text.bind("<<Modified>>", self.typed)

        win.update_idletasks()
        if self.chat.dark:
            ui.darken(win)
        self.fill()
        self.show(self.current if self.current in self.book.ideas else None)
        self.text.focus_force()

    def close(self):
        self.keep()
        self.chat.config["ideas_at"] = self.win.geometry()
        self.chat.save()
        self.win.destroy()
        self.win = None

    def redraw(self):
        """The colours or the size changed."""
        if self.is_open():
            self.close()
            self.open()

    # writing
    def typed(self, _=None):
        """Everything typed is kept by itself, a moment after you stop."""
        if not self.text.edit_modified():
            return
        self.text.edit_modified(False)
        text = self.text.get("1.0", "end-1c")
        if self.current is None:
            if not text.strip():
                return
            self.current = {"text": text, "made": time.time(), "used": []}
            self.book.ideas.insert(0, self.current)
        self.current["text"] = text
        self.fill()
        if self.waiting:
            self.win.after_cancel(self.waiting)
        self.waiting = self.win.after(600, self.keep)

    def keep(self):
        if self.waiting:
            self.win.after_cancel(self.waiting)
            self.waiting = None
        text = self.text.get("1.0", "end-1c")
        if self.current:
            self.current["text"] = text
        elif text.strip():
            self.current = {"text": text, "made": time.time(), "used": []}
            self.book.ideas.insert(0, self.current)
        try:
            self.book.save()
        except OSError as error:
            messagebox.showerror("Clippy", f"I couldn't save your ideas: {error}", parent=self.win)

    def fill(self):
        """Bring the list in line with the notebook."""
        rows = {}
        for idea in self.book.ideas:
            day = datetime.fromtimestamp(idea["made"])
            when = f"{day:%H:%M}" if day.date() == datetime.now().date() else f"{day.day} {day:%b}"
            used = f"  → {', '.join(idea['used'])}" if idea["used"] else ""
            rows[str(id(idea))] = f" {first_line(idea['text']) or '(empty)'}{used}  · {when}", idea
        self.nodes = {node: idea for node, (_, idea) in rows.items()}
        stale = [node for node in self.list.get_children() if node not in rows]
        if stale:
            self.list.delete(*stale)
        for place, (node, (label, _)) in enumerate(rows.items()):
            if self.list.exists(node):
                self.list.item(node, text=label)
                self.list.move(node, "", place)
            else:
                self.list.insert("", place, node, text=label)
        self.mark()

    def mark(self):
        node = str(id(self.current)) if self.current else ""
        if self.list.selection() != ((node,) if node else ()):
            self.list.selection_set(node) if node else self.list.selection_set(())
        if node:
            self.list.see(node)
        for button in (self.copy_button, self.send_button, self.make_button, self.delete_button):
            button.configure(state="normal" if self.current else "disabled")
        self.hint.configure(text="" if self.current else "Write it below. It saves itself.")

    def show(self, idea):
        self.current = idea
        self.text.delete("1.0", "end")
        self.text.insert("1.0", idea["text"] if idea else "")
        self.text.edit_reset()
        self.text.edit_modified(False)
        self.mark()

    def leave(self):
        """Before moving to another idea: save this one, or drop it if it was emptied."""
        self.keep()
        self.book.ideas = [i for i in self.book.ideas if i["text"].strip()]

    def picked(self, _=None):
        idea = self.nodes.get((self.list.selection() or ("",))[0])
        if idea is not None and idea is not self.current:
            self.leave()
            self.show(idea)
            self.fill()

    def new(self):
        self.leave()
        self.show(None)
        self.fill()
        self.text.focus_set()

    def delete(self):
        if self.current and messagebox.askyesno("Clippy", f"Delete this idea?\n\n{first_line(self.current['text'])}", parent=self.win):
            self.book.ideas = [i for i in self.book.ideas if i is not self.current]
            self.show(None)
            self.keep()
            self.fill()

    # using
    def copy(self):
        """What is marked in the text, or else all of it."""
        self.keep()
        marked = self.text.get("sel.first", "sel.last") if self.text.tag_ranges("sel") else ""
        self.win.clipboard_clear()
        self.win.clipboard_append(marked or self.current["text"].strip())
        self.hint.configure(text="Copied the marked part." if marked else "Copied.")

    def choose(self):
        self.keep()
        names, menu = getattr(self.chat, "names", {}), tk.Menu(self.win, tearoff=False)
        for key, name in sorted(names.items(), key=lambda n: (n[0] == "~", n[1].lower())):
            menu.add_command(label=name, command=lambda key=key: self.use(key))
        if "~" not in names:
            menu.add_command(label=self.ui.NO_PROJECT, command=lambda: self.use("~"))
        menu.tk_popup(self.send_button.winfo_rootx(), self.send_button.winfo_rooty() + self.send_button.winfo_height())

    def use(self, key):
        """A new chat in that project with the idea typed in. Nothing is sent until you press Send."""
        self.begin(self.current, self.chat.folder_of(key), getattr(self.chat, "names", {}).get(key, self.ui.NO_PROJECT))

    def make(self):
        self.keep()
        idea = self.current
        name = first_line(idea["text"], 40).rstrip("….,:;!? ")
        self.chat.new_project(called=name, over=self.win, then=lambda name, folder: self.begin(idea, folder, name))

    def begin(self, idea, folder, name):
        chat, text = self.chat, idea["text"].strip()
        new = self.ui.Conversation(folder)
        new.draft = text
        if chat.list_only and len(quote(text)) > LONGEST:
            self.win.clipboard_clear()
            self.win.clipboard_append(text)
            new.draft = ""
            messagebox.showinfo("Clippy", "This idea is too long to hand to the Claude app, so I've copied it.\n\n"
                                "Press Ctrl+V in the new chat.", parent=self.win)
        if name not in idea["used"]:
            idea["used"].append(name)
        self.keep()
        self.fill()
        chat.begin(new)
        if not chat.list_only:
            chat.win.deiconify()
            chat.win.lift()
            chat.entry.focus_force()
