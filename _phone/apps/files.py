import os
import shutil
import sys
import time
from datetime import date, datetime, timedelta
from pathlib import Path
from urllib.parse import unquote

from phoneos import U, App, background, call_tool, label, log, open_app
from gi.repository import Gio, GLib, Gtk, Pango

HOME = Path.home()
ROOTS = [HOME / name for name in ("Downloads", "Documents", "Pictures", "Videos", "Music", "Notes")]
TRASH = Path(GLib.get_user_data_dir()) / "Trash"
UNDO_S, KEEP_DAYS, LOW, OUT = 6, 30, 5e9, 1e9
OPENERS = [(t, a) for t, a in (("image/", "Gallery"), ("video/", "Videos"), ("audio/", "Music"), ("text/markdown", "Notes"), ("text/plain", "Notes"))
           if "def tool_open_file" in Path(__file__).with_name(f"{a.lower()}.py").read_text()]
THIS = ("", "this", "that", "it", "this one", "this file")
CSS = f"""
.crumb {{ color: #66667a; font-size: {12 * U}px; margin: {16 * U}px {24 * U}px 0; }}
.heading {{ font-size: {28 * U}px; font-weight: 700; margin: {4 * U}px {24 * U}px 0; }}
.sub {{ color: #9a9aa8; font-size: {14 * U}px; margin: {2 * U}px {24 * U}px {8 * U}px; }}
.sub.low {{ color: #f59e0b; }}
.sub.out {{ color: #ef4444; }}
list {{ background: none; margin: 0 {16 * U}px {16 * U}px; }}
list > row {{ border-radius: {12 * U}px; padding: {9 * U}px {12 * U}px; min-height: {42 * U}px; }}
list > row:not(.highlight) {{ background: none; }}
list > row.highlight {{ background: #1c1c28; }}
.name {{ color: #ffffff; font-size: {17 * U}px; }}
.when, .size {{ color: #9a9aa8; font-size: {13 * U}px; }}
.size {{ margin-left: {8 * U}px; }}
.mark {{ color: #9a9aa8; margin-right: {12 * U}px; }}
.danger .name, .danger .mark {{ color: #ef4444; }}
.empty {{ color: #7a7a8c; font-size: {15 * U}px; margin-top: {80 * U}px; }}
.undo {{ background: #262632; color: #e8e8ee; border: none; box-shadow: none; font-weight: 400; border-radius: {12 * U}px; padding: {10 * U}px {14 * U}px; margin: {8 * U}px {16 * U}px; font-size: {14 * U}px; }}
entry {{ background: #1c1c26; color: #ffffff; border: none; border-radius: {12 * U}px; min-height: {48 * U}px; padding: 0 {12 * U}px; margin: {4 * U}px {24 * U}px 0; font-size: {18 * U}px; caret-color: #3b82f6; }}
"""


def size(n):
    return GLib.format_size(int(n))


def items(n):
    return f"{n} item" if n == 1 else f"{n} items"


def plain(text):
    return str(text).encode("utf-8", "surrogateescape").decode("utf-8", "replace")


def stat(p):
    try:
        return p.lstat()
    except OSError:
        return os.stat_result((0,) * 10)


def visible(folder):
    try:
        return [p for p in folder.iterdir() if not p.name.startswith(".")]
    except OSError:
        return []


def usage(path):
    total = 0
    for top, _, files in os.walk(path):
        for name in files:
            try:
                total += os.lstat(os.path.join(top, name)).st_size
            except OSError:
                pass
    return total


def measure():
    return {**{root: usage(root) for root in ROOTS}, "trash": usage(TRASH / "files")}


def free():
    st = os.statvfs(HOME)
    return st.f_bavail * st.f_frsize, st.f_blocks * st.f_frsize


def changed(p):
    return datetime.fromtimestamp(stat(p).st_mtime)


def day(when):
    days = (date.today() - when.date()).days
    if days == 0:
        return f"Today {when:%H:%M}"
    if days == 1:
        return f"Yesterday {when:%H:%M}"
    if 1 < days < 7:
        return f"{when:%A}"
    return f"{when.day} {when:%b}" if when.year == date.today().year else f"{when:%b %Y}"


def spoken(when):
    said = day(when)
    return said.split(" ")[0].lower() if said.startswith(("Today", "Yesterday")) else said


def kind(p):
    return "inode/directory" if p.is_dir() else Gio.content_type_guess(p.name, None)[0]


def where(p):
    return plain(" › ".join(p.parent.relative_to(HOME).parts) or "the home folder" if HOME in p.parents else p.parent)


def remove(p):
    if p.is_dir() and not p.is_symlink():
        shutil.rmtree(p, ignore_errors=True)
    else:
        p.unlink(missing_ok=True)


def trashed():
    found = []
    for info in (TRASH / "info").glob("*.trashinfo"):
        file = TRASH / "files" / info.stem
        try:
            if not (file.exists() or file.is_symlink()):
                if info.stat().st_mtime < time.time() - 60:
                    info.unlink()
                continue
            fields = dict(line.split("=", 1) for line in info.read_text().splitlines() if "=" in line)
            when = datetime.fromisoformat(fields.get("DeletionDate", ""))
        except ValueError:
            when = datetime.fromtimestamp(stat(info).st_mtime)
        except OSError:
            continue
        found.append({"info": info, "file": file, "path": Path(unquote(fields.get("Path", info.stem), errors="surrogateescape")), "when": when})
    return sorted(found, key=lambda t: t["when"], reverse=True)


def fits(p, sort):
    if sort not in ("folder", "photo", "video", "audio", "note", "document"):
        return True
    t = kind(p)
    return {"folder": t == "inode/directory", "photo": t.startswith("image/"), "video": t.startswith("video/"), "audio": t.startswith("audio/"),
            "note": p.suffix in (".md", ".txt"), "document": t != "inode/directory" and not t.startswith(("image/", "video/", "audio/"))}[sort]


def search(words="", sort="any", days=0):
    words, since, hits = words.casefold().split(), datetime.now().timestamp() - int(days or 0) * 86400, []
    for root in ROOTS:
        for top, dirs, files in os.walk(root):
            dirs[:] = [d for d in dirs if not d.startswith(".")]
            for name in dirs + [f for f in files if not f.startswith(".")]:
                p = Path(top, name)
                score = sum(w in name.casefold() for w in words)
                if (score or not words) and fits(p, sort) and (when := stat(p).st_mtime) and (not days or when >= since):
                    hits.append((score, when, p))
    best = max((h[0] for h in hits), default=0)
    return [p for score, _, p in sorted(hits, key=lambda h: h[1], reverse=True) if score == best]


def bad(name, folder):
    if "/" in name:
        return "Names can't contain /"
    if name.startswith("."):
        return "Names can't start with a dot"
    if (folder / name).exists() or (folder / name).is_symlink():
        return f"There's already a {name} here"
    return ""


class Files(App):
    name = "Files"
    css = CSS

    def build(self):
        for root in ROOTS:
            root.mkdir(exist_ok=True)
        self.screen, self.dir, self.items, self.at, self.naming, self.confirming = "root", None, [], None, None, False
        self.deleted, self.timers, self.sizes, self.back_to, self.found = None, {}, {}, None, ("", [])
        self.purged, self.swept, self.from_found, self.moves = 0, None, None, []
        self.list = Gtk.ListBox(selection_mode=Gtk.SelectionMode.NONE, activate_on_single_click=True, can_focus=False)
        self.list.connect("row-activated", lambda _, row: self.highlight(row.get_index()) or self.tap())
        self.crumb = label("", "crumb")
        self.heading = label("Files", "heading")
        self.entry = Gtk.Entry()
        self.entry.connect("activate", lambda _: self.commit())
        self.top = Gtk.Stack()
        self.top.add_named(self.heading, "heading")
        self.top.add_named(self.entry, "entry")
        self.sub = label("", "sub")
        self.empty = Gtk.Label(label="Nothing here yet", css_classes=["empty"])
        self.scroll = Gtk.ScrolledWindow(child=self.list, vexpand=True, hscrollbar_policy=Gtk.PolicyType.NEVER)
        self.undo = Gtk.Button(css_classes=["undo"], visible=False)
        self.undo.connect("clicked", lambda _: self.put_back())
        self.notice = Gtk.Label(css_classes=["undo"], visible=False, wrap=True, xalign=0)
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        for widget in (self.crumb, self.top, self.sub, self.empty, self.scroll, self.notice, self.undo):
            box.append(widget)
        self.load()
        self.count()
        return box

    def purge(self):
        old = [t for t in trashed() if t["when"] < datetime.now() - timedelta(days=KEEP_DAYS)]
        for t in old:
            remove(t["file"])
            t["info"].unlink(missing_ok=True)
        if old:
            log(f"purged {len(old)} from the trash")
        return len(old)

    def count(self):
        background(measure, self.counted)

    def counted(self, sizes):
        if isinstance(sizes, dict):
            self.sizes = sizes
            if self.screen in ("root", "trash") and self.naming is None:
                self.load(keep=self.item())

    def cancel(self, name):
        if timer := self.timers.pop(name, None):
            GLib.source_remove(timer)

    def later(self, name, seconds, then):
        self.cancel(name)
        self.timers[name] = GLib.timeout_add(int(seconds * 1000), lambda: self.timers.pop(name) and then() and False)

    def say(self, text):
        self.notice.set_label(text)
        self.notice.set_visible(True)
        self.later("note", 4, lambda: self.notice.set_visible(False))
        return text

    def item(self):
        return self.items[self.at] if self.at is not None and self.at < len(self.items) else None

    def load(self, keep=None):
        self.list.remove_all()
        if self.screen == "folder":
            while self.dir not in ROOTS and not self.dir.is_dir():
                self.dir = self.dir.parent
            self.dir.mkdir(exist_ok=True)
            self.items = [None, *sorted(visible(self.dir), key=lambda p: (not p.is_dir(), -stat(p).st_mtime))]
        elif self.screen == "trash":
            bin = trashed()
            self.items = (["empty"] if bin else []) + bin
        elif self.screen == "found":
            self.items = [p for p in self.found[1] if p.exists() or p.is_symlink()]
        else:
            self.items = [*ROOTS, "trash"]
        for item in self.items:
            self.list.append(self.row(item))
        self.headings()
        self.undo.set_visible(bool(self.deleted) and self.screen in ("folder", "found"))
        self.empty.set_label("The trash is empty" if self.screen == "trash" else "Nothing found")
        self.empty.set_visible(not self.items)
        self.at = None
        if keep in self.items:
            self.highlight(self.items.index(keep))
        self.hints()

    def headings(self):
        self.sub.set_css_classes(["sub"])
        if self.screen == "root":
            left, total = free()
            self.crumb.set_label("")
            self.heading.set_label("Files")
            self.sub.set_label(f"{size(left)} free of {size(total)}")
            self.sub.set_css_classes(["sub", "out"] if left < OUT else ["sub", "low"] if left < LOW else ["sub"])
        elif self.screen == "trash":
            self.crumb.set_label("Files")
            self.heading.set_label("Trash")
            self.sub.set_label(f"{self.binned('…')} · emptied after {KEEP_DAYS} days" + (f" · {items(self.purged)} cleared" if self.purged else ""))
        elif self.screen == "found":
            self.crumb.set_label("Files")
            self.heading.set_label(f"Found: {self.found[0] or 'files'}")
            self.sub.set_label(f"{len(self.items)} found")
        else:
            self.crumb.set_label(plain(" › ".join(("Files", *self.dir.parent.relative_to(HOME).parts))))
            self.heading.set_label(plain(self.dir.name))
            self.sub.set_label(items(len(self.items) - 1) if len(self.items) > 1 else "Nothing here yet")
        self.crumb.set_visible(bool(self.crumb.get_label()))

    def row(self, item):
        if item is None:
            return self.line("folder-new-symbolic", "New folder")
        if item == "empty":
            return self.line("user-trash-full-symbolic", self.confirm_text() if self.confirming else "Empty trash", danger=True)
        if item == "trash":
            return self.line("user-trash-symbolic", "Trash", f"Emptied after {KEEP_DAYS} days", self.binned("…"))
        if isinstance(item, dict):
            return self.line(Gio.content_type_get_symbolic_icon(kind(item["file"])), plain(item["path"].name), f"from {where(item['path'])} · deleted {day(item['when'])}")
        if self.screen == "root":
            return self.line("folder-symbolic", item.name, items(len(visible(item))), size(self.sizes[item]) if item in self.sizes else "…")
        folder = item.is_dir()
        when = day(changed(item))
        sub = f"{items(len(visible(item)))} · {when}" if folder else f"{size(stat(item).st_size)} · {when}"
        if self.screen == "found":
            sub += f" · in {where(item)}"
        return self.line("folder-symbolic" if folder else Gio.content_type_get_symbolic_icon(kind(item)), plain(item.name), sub)

    def line(self, icon, name, sub="", right="", danger=False):
        image = Gtk.Image(pixel_size=int(22 * U), css_classes=["mark"])
        image.set_from_icon_name(icon) if isinstance(icon, str) else image.set_from_gicon(icon)
        words = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, hexpand=True, valign=Gtk.Align.CENTER)
        words.append(label(name, "name", ellipsize=Pango.EllipsizeMode.MIDDLE))
        if sub:
            words.append(label(sub, "when"))
        box = Gtk.Box(css_classes=["danger"] if danger else [])
        for widget in (image, words, label(right, "size")):
            box.append(widget)
        return box

    def highlight(self, at):
        if self.at is not None and (old := self.list.get_row_at_index(self.at)):
            old.remove_css_class("highlight")
        self.at = at
        row = self.list.get_row_at_index(at)
        row.add_css_class("highlight")
        GLib.idle_add(self.reveal, row)
        self.hints()

    def reveal(self, row):
        ok, bounds = row.compute_bounds(self.list)
        if ok:
            self.scroll.get_vadjustment().clamp_page(bounds.get_y() - 30 * U, bounds.get_y() + bounds.get_height() + 8 * U)

    def binned(self, unknown="everything"):
        return size(self.sizes["trash"]) if "trash" in self.sizes else unknown

    def confirm_text(self):
        return f"Hold to delete {self.binned()}"

    def hints(self):
        item = self.item()
        path = isinstance(item, Path)
        if self.naming is not None:
            self.hint(tap="object-select-symbolic", down="input-keyboard-symbolic")
        elif self.confirming:
            self.hint(hold="user-trash-full-symbolic", confirm="1", label=self.binned())
        elif self.screen == "root":
            self.hint(navigate="1", tap="user-trash-symbolic" if item == "trash" else "folder-open-symbolic" if item else "")
        elif self.screen == "trash":
            self.hint(navigate="1", tap="user-trash-full-symbolic" if item == "empty" else "edit-undo-symbolic" if item else "")
        else:
            new = self.screen == "folder" and self.at == 0
            tap = "folder-new-symbolic" if new else "folder-open-symbolic" if path and item.is_dir() else "document-open-symbolic" if path else ""
            self.hint(navigate="1", tap=tap, left="user-trash-symbolic" if path else "", right="edit-undo-symbolic" if self.deleted else "",
                      down="document-edit-symbolic" if path else "")
        if self.screen == "folder":
            place = f"in {where(self.dir / 'x')}"
        else:
            place = {"root": "the folder list", "trash": f"Trash, {items(sum(isinstance(i, dict) for i in self.items))}", "found": f"found files for {self.found[0]}"}[self.screen]
        what = f", highlighted {plain(item.name)} ({Gio.content_type_get_description(kind(item))}{'' if item.is_dir() else ', ' + size(stat(item).st_size)})" if path and (item.exists() or item.is_symlink()) else ""
        self.state_text(f"Files: {place}{what}")

    def gesture(self, gesture):
        moves, self.moves = self.moves, self.moves + [(gesture, time.monotonic(), self.at)] if gesture.startswith("drag-") and gesture != "drag-end" else []
        if gesture == "drag-end" and len(moves) == 1 and time.monotonic() - moves[0][1] < 0.05 and moves[0][0] != "drag-up":
            was = moves[0][2]
            if moves[0][0] != "drag-down" or self.screen != "root" and was is not None and isinstance(self.items[was], Path):
                if was is not None:
                    self.highlight(was)
                gesture = moves[0][0][5:]
        if self.naming is not None:
            if gesture == "back":
                self.stop_naming()
            elif gesture == "tap":
                self.commit()
            elif gesture == "down":
                self.type()
            return
        if self.confirming:
            if gesture == "hold":
                self.empty_trash()
            elif gesture == "back":
                self.unconfirm()
            return
        item = self.item()
        if gesture == "back":
            self.up()
        elif gesture in ("drag-up", "drag-down") and self.items:
            step = -1 if gesture == "drag-up" else 1
            self.highlight(0 if self.at is None else min(max(self.at + step, 0), len(self.items) - 1))
        elif gesture == "tap" and self.at is not None:
            self.tap()
        elif gesture == "left" and isinstance(item, Path) and self.screen != "root":
            self.delete(item)
        elif gesture == "down" and isinstance(item, Path) and self.screen != "root":
            self.ask_name(item)
        elif gesture == "right" and self.deleted:
            self.put_back()

    def go(self, screen, folder=None, keep=None):
        if self.naming is not None:
            self.stop_naming()
        if self.confirming:
            self.confirming = False
            self.cancel("confirm")
        if self.screen == "trash":
            self.purged = 0
        if screen in ("root", "trash"):
            self.from_found = None
        self.screen, self.dir = screen, folder
        self.load(keep=keep)

    def up(self):
        if self.screen == "found":
            self.from_found = None
            self.go(*self.back_to)
        elif self.screen == "folder" and self.dir == self.from_found:
            self.go("found", keep=self.dir)
        elif self.screen == "folder" and self.dir not in ROOTS:
            self.go("folder", self.dir.parent, self.dir)
        elif self.screen != "root":
            self.go("root", keep=self.dir if self.screen == "folder" else "trash")
        else:
            open_app("org.phoneos.Home")

    def tap(self):
        item = self.item()
        if item == "trash":
            self.count()
            self.go("trash")
        elif item == "empty":
            self.confirm(5)
        elif isinstance(item, dict):
            self.say(self.restore(item)[1])
            self.load()
        elif item is None and self.screen == "folder" and self.at == 0:
            self.ask_name(None)
        elif isinstance(item, Path) and not (item.exists() or item.is_symlink()):
            self.say(f"{plain(item.name)} isn't there any more")
            self.load()
        elif isinstance(item, Path) and item.is_dir():
            if self.screen == "root":
                self.count()
            if self.screen == "found":
                self.from_found = item
            self.go("folder", item)
        elif isinstance(item, Path):
            self.say(self.launch(item))

    def launch(self, p):
        try:
            t = Gio.File.new_for_path(str(p)).query_info("standard::content-type", Gio.FileQueryInfoFlags.NONE, None).get_content_type()
        except GLib.Error:
            return f"{plain(p.name)} isn't there any more"
        app = next((a for prefix, a in OPENERS if t.startswith(prefix)), None)
        if app:
            self.hand(app, p)
            return f"Opening {plain(p.name)}"
        default = Gio.AppInfo.get_default_for_type(t, False)
        if default and default.launch_uris([p.as_uri()], None):
            return f"Opening {plain(p.name)}"
        desc = Gio.content_type_get_description(t)
        return f"No app opens {desc}s yet" if desc.endswith("document") else f"No app opens {desc} files yet"

    def hand(self, app, path):
        watch = {}

        def appeared(*_):
            Gio.bus_unwatch_name(watch.pop("id"))
            GLib.source_remove(watch.pop("timer"))
            try:
                call_tool(app, "open_file", path=str(path))
            except GLib.Error:
                self.say(f"{app} didn't open; try again")

        def late():
            Gio.bus_unwatch_name(watch.pop("id"))
            watch.pop("timer")
            self.say(f"{app} didn't open; try again")

        log(f"open {plain(path)} in {app}")
        open_app(f"org.phoneos.{app}")
        watch["timer"] = GLib.timeout_add_seconds(5, late)
        watch["id"] = Gio.bus_watch_name(Gio.BusType.SESSION, f"org.phoneos.{app}", Gio.BusNameWatcherFlags.NONE, appeared, None)

    def ask_name(self, item):
        self.naming = item if item else "new"
        text = plain(item.name) if item else "New folder"
        self.entry.set_text(text)
        self.top.set_visible_child_name("entry")
        self.sub.set_label("Rename" if item else "Name the new folder")
        self.type()
        self.entry.select_region(0, len(item.stem if item and item.is_file() and item.suffix else text))
        self.hints()

    def type(self):
        self.entry.grab_focus()
        self.keyboard(True)

    def stop_naming(self):
        self.naming = None
        self.top.set_visible_child_name("heading")
        self.win.set_focus(None)
        self.keyboard(False)
        self.headings()
        self.hints()

    def commit(self):
        text, old = self.entry.get_text().strip(), self.naming
        if not text or (isinstance(old, Path) and text == plain(old.name)):
            return self.stop_naming()
        folder = old.parent if isinstance(old, Path) else self.dir
        if problem := bad(text, folder):
            return self.say(problem)
        target = folder / text
        try:
            old.rename(target) if isinstance(old, Path) else target.mkdir()
        except OSError as e:
            return self.say(f"Couldn't {'rename' if isinstance(old, Path) else 'make'} {text}: {e.strerror}")
        self.stop_naming()
        self.renamed(old, target)
        self.say(f"Renamed to {text}" if isinstance(old, Path) else f"Made {text}")

    def renamed(self, old, target):
        self.found = (self.found[0], [target if p == old else p for p in self.found[1]])
        self.load(keep=target)

    def delete(self, p):
        try:
            Gio.File.new_for_path(str(p)).trash(None)
        except GLib.Error as e:
            return self.say(f"Couldn't move {plain(p.name)}: {e.message}")
        self.deleted = p
        self.undo.set_label(f"Moved “{plain(p.name)}” to the trash  ·  Pad › to undo")
        self.undo.set_visible(True)
        self.later("undo", UNDO_S, self.forget)
        at = self.at
        self.load()
        if self.items and at is not None:
            self.highlight(min(at, len(self.items) - 1))
        self.count()
        return f"Moved {plain(p.name)} to the trash; say put it back to undo"

    def forget(self):
        self.cancel("undo")
        self.deleted = None
        self.undo.set_visible(False)
        self.hints()

    def restore(self, entry):
        target, n = entry["path"], 2
        while target.exists() or target.is_symlink():
            target, n = entry["path"].with_name(f"{entry['path'].stem} ({n}){entry['path'].suffix}"), n + 1
        try:
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.move(entry["file"], target)
        except OSError as e:
            return None, f"Couldn't put back {plain(entry['path'].name)}: {e.strerror or e}"
        entry["info"].unlink(missing_ok=True)
        self.count()
        return target, f"Put {plain(target.name)} back in {where(target)}"

    def put_back(self):
        entry = next((t for t in trashed() if t["path"] == self.deleted), None)
        target, text = self.restore(entry) if entry else (None, f"{plain(self.deleted.name)} isn't in the trash any more")
        self.say(text)
        self.forget()
        self.load(keep=target)

    def confirm(self, seconds):
        self.confirming = True
        self.later("confirm", seconds, self.unconfirm)
        self.load(keep="empty")

    def unconfirm(self):
        self.confirming = False
        self.cancel("confirm")
        self.load(keep="empty")

    def empty_trash(self):
        gone = self.binned()
        for folder in ("files", "info"):
            for p in (TRASH / folder).glob("*") if (TRASH / folder).is_dir() else []:
                remove(p)
        (TRASH / "directorysizes").unlink(missing_ok=True)
        self.confirming = False
        self.cancel("confirm")
        self.sizes["trash"] = 0
        self.load()
        self.say(f"Deleted {gone} for good")
        log("trash emptied")

    def shown(self, active):
        if not active and self.naming is not None:
            self.keyboard(False)
        if active and self.swept != date.today():
            self.swept, self.purged = date.today(), self.purged + self.purge()
            self.count()
        if active and self.naming is None and not self.confirming:
            self.load(keep=self.item())

    def reply(self, call_id, work, then):
        def done(result):
            try:
                text = f"That didn't work: {result}" if isinstance(result, Exception) else then(result)
            except Exception as e:
                text = f"That didn't work: {e}"
            self.answer(call_id, plain(text))

        background(work, done)

    def named(self, call_id, file, then):
        if file.casefold().strip() in THIS:
            item = self.item()
            return then([item] if isinstance(item, Path) and item not in ROOTS else [], file)
        self.reply(call_id, lambda: search(file), lambda hits: then([p for p in hits if file.casefold() in (p.name.casefold(), p.stem.casefold())] or hits, file))

    def nothing(self, file):
        return "Nothing is highlighted in Files" if file.casefold().strip() in THIS else f"Nothing called {file}"

    def one(self, hits, file):
        if len(hits) > 1:
            return None, "Which one: " + ", ".join(f"{plain(p.name)} in {where(p)}" for p in hits[:4]) + "?"
        return (hits[0], "") if hits else (None, self.nothing(file))

    def tool_find_files(self, call_id, name="", kind="any", days=0):
        self.reply(call_id, lambda: search(name, kind or "any", days), lambda hits: self.show_found(hits, name, kind))

    def show_found(self, hits, name, kind):
        if self.screen != "found":
            self.back_to, self.from_found = (self.screen, self.dir, self.item()), None
        self.found = (name or (kind if kind != "any" else "") or "files", hits)
        self.go("found")
        if not hits:
            return f"Nothing called {name}" if name else "Nothing found"
        said = ", ".join(f"{plain(p.name)} in {where(p)} from {spoken(changed(p))}" for p in hits[:3])
        return f"{len(hits)} found: {said}" + (", and more" if len(hits) > 3 else "")

    def tool_open_file(self, call_id, file=""):
        return self.named(call_id, file, self.opened)

    def opened(self, hits, file):
        if not hits:
            return self.nothing(file)
        return self.launch(hits[0]) if not hits[0].is_dir() else self.go("folder", hits[0]) or f"Showing the {plain(hits[0].name)} folder"

    def tool_delete_file(self, call_id, file=""):
        return self.named(call_id, file, lambda hits, file: (lambda p, problem: problem or self.delete(p))(*self.one(hits, file)))

    def tool_restore_file(self, call_id, file=""):
        bin = trashed()
        if not bin:
            return "The trash is empty"
        hits = [t for t in bin if all(w in t["path"].name.casefold() for w in file.casefold().split())] if file.casefold().strip() not in THIS else bin
        if not hits:
            return f"Nothing called {file} in the trash"
        target, text = self.restore(hits[0])
        if target and self.deleted == hits[0]["path"]:
            self.forget()
        self.load(keep=target)
        return text

    def tool_rename_file(self, call_id, new_name, file=""):
        return self.named(call_id, file, lambda hits, file: self.rename(*self.one(hits, file), new_name.strip()))

    def rename(self, p, problem, new_name):
        if problem:
            return problem
        if p.is_file() and not Path(new_name).suffix:
            new_name += p.suffix
        if problem := bad(new_name, p.parent):
            return problem.replace(" here", f" in {where(p)}")
        p.rename(p.parent / new_name)
        self.renamed(p, p.parent / new_name)
        return f"Renamed to {new_name}"

    def tool_make_folder(self, call_id, name, inside="Documents"):
        inside = (inside or "Documents").strip()
        root = next((r for r in ROOTS if r.name.casefold() == inside.casefold()), None)
        if root:
            return self.make(root, name.strip())
        self.reply(call_id, lambda: search(inside, "folder"), lambda hits: self.make(next(iter(hits), HOME / "Documents"), name.strip()))

    def make(self, folder, name):
        if problem := bad(name, folder):
            return problem.replace(" here", f" in {plain(folder.name)}")
        (folder / name).mkdir()
        self.go("folder", folder, folder / name)
        return f"Made {name} in {plain(folder.name)}"

    def tool_free_space(self, call_id):
        if "trash" in self.sizes:
            self.count()
            return self.spaced(self.sizes)
        self.reply(call_id, measure, lambda sizes: self.counted(sizes) or self.spaced(sizes))

    def spaced(self, sizes):
        left, total = free()
        used = sorted(((sizes[r], r.name) for r in ROOTS), reverse=True)[:3] + [(sizes["trash"], "the trash")]
        return f"{size(left)} free of {size(total)}. " + ", ".join(f"{name} uses {size(n)}" for n, name in used if n)

    def tool_empty_trash(self, call_id):
        if not trashed():
            return "The trash is empty"
        self.go("trash")
        self.confirm(30)
        return f"Close this, then hold the Pad to empty {self.binned()} from the trash"


Files().run(sys.argv)
