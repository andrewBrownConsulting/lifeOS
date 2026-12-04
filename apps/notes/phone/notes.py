import re
import sys
import time
from datetime import date, datetime
from pathlib import Path

from phoneos import U, App, log, open_app
from gi.repository import Gio, GLib, Gtk, Pango

NOTES = Path.home() / "Notes"
TRASH = NOTES / ".trash"
PINS = NOTES / ".pinned"
UNDO_S = 6
MOVES = {"drag-left": (Gtk.MovementStep.LOGICAL_POSITIONS, -1), "drag-right": (Gtk.MovementStep.LOGICAL_POSITIONS, 1), "drag-up": (Gtk.MovementStep.DISPLAY_LINES, -1), "drag-down": (Gtk.MovementStep.DISPLAY_LINES, 1)}
CSS = f"""
.heading {{ font-size: {28 * U}px; font-weight: 700; margin: {16 * U}px {24 * U}px {8 * U}px; }}
list {{ background: none; margin: 0 {16 * U}px {16 * U}px; }}
list > row {{ border-radius: {12 * U}px; padding: {9 * U}px {12 * U}px; min-height: {42 * U}px; }}
list > row.highlight {{ background: #1c1c28; }}
.section {{ color: #7a7a8c; font-size: {12 * U}px; letter-spacing: 0.06em; margin: {14 * U}px {12 * U}px {4 * U}px; }}
.name {{ color: #ffffff; font-size: {17 * U}px; }}
.when, .preview {{ color: #9a9aa8; font-size: {13 * U}px; }}
.name + .when {{ font-size: {15 * U}px; }}
.mark {{ color: #7a7a8c; margin: 0 {8 * U}px; }}
.empty {{ color: #7a7a8c; font-size: {15 * U}px; margin-top: {80 * U}px; }}
.undo {{ background: #262632; color: #e8e8ee; border: none; box-shadow: none; font-weight: 400; border-radius: {12 * U}px; padding: {10 * U}px {14 * U}px; margin: {8 * U}px {16 * U}px; font-size: {14 * U}px; }}
.nav {{ background: none; border: none; box-shadow: none; color: #3b82f6; font-size: {16 * U}px; padding: 0; min-height: 0; }}
.bar {{ margin: {10 * U}px {24 * U}px 0; }}
.stamp {{ color: #7a7a8c; font-size: {13 * U}px; }}
textview, textview text {{ background: none; color: #e8e8ee; caret-color: #3b82f6; font-size: {17 * U}px; }}
textview {{ margin: {6 * U}px {24 * U}px; }}
"""


def ago(when):
    days = (date.today() - when.date()).days
    if days == 0:
        return "Today", when.strftime("%H:%M")
    if days == 1:
        return "Yesterday", when.strftime("%H:%M")
    if days < 7:
        return "Previous 7 days", when.strftime("%a")
    if days < 30:
        return "Previous 30 days", f"{when.day} {when:%b}"
    return when.strftime("%B %Y"), f"{when.day} {when:%b}"


def boxes(text):
    return re.sub(r"^(\s*)- \[([ xX])\] ", lambda m: m[1] + ("□ " if m[2] == " " else "▣ "), text, flags=re.M)


def marks(text):
    return re.sub(r"^(\s*)([□▣]) ", lambda m: m[1] + ("- [ ] " if m[2] == "□" else "- [x] "), text, flags=re.M)


def key(item):
    return item if isinstance(item, Path) else item and item.path


class Note:
    def __init__(self, path):
        self.path = path
        lines = [line.strip() for line in boxes(path.read_text()).splitlines() if line.strip()]
        self.title = lines[0].lstrip("# ") if lines else "New note"
        self.preview = " · ".join(lines[1:4])
        self.when = datetime.fromtimestamp(path.stat().st_mtime)


class Notes(App):
    name = "Notes"
    css = CSS

    def build(self):
        NOTES.mkdir(exist_ok=True)
        TRASH.mkdir(exist_ok=True)
        self.notes, self.at, self.note, self.deleted, self.saver, self.undo_timer, self.loading, self.dir, self.pinned = [], None, None, None, 0, 0, False, NOTES, set()
        self.list = Gtk.ListBox(selection_mode=Gtk.SelectionMode.NONE, activate_on_single_click=True)
        self.list.connect("row-activated", lambda _, row: self.pick(self.notes[row.get_index()]))
        self.list.set_header_func(self.header)
        self.empty = Gtk.Label(label="No notes yet", justify=Gtk.Justification.CENTER, css_classes=["empty"])
        self.undo = Gtk.Button(css_classes=["undo"], visible=False)
        self.undo.connect("clicked", lambda _: self.restore())
        self.scroll = Gtk.ScrolledWindow(child=self.list, vexpand=True, hscrollbar_policy=Gtk.PolicyType.NEVER)
        self.heading = Gtk.Label(label="Notes", xalign=0, ellipsize=Pango.EllipsizeMode.END, css_classes=["heading"])
        browse = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        for widget in (self.heading, self.empty, self.scroll, self.undo):
            browse.append(widget)

        self.buffer = Gtk.TextBuffer()
        self.title_tag = self.buffer.create_tag("title", weight=700, scale=28 / 17, pixels_below_lines=int(8 * U))
        self.done_tag = self.buffer.create_tag("done", strikethrough=True, foreground="#7a7a8c")
        self.buffer.connect("changed", self.edited)
        self.buffer.connect("notify::cursor-position", lambda *_: self.hints())
        self.text = Gtk.TextView(buffer=self.buffer, wrap_mode=Gtk.WrapMode.WORD_CHAR, vexpand=True, pixels_inside_wrap=int(4 * U), pixels_below_lines=int(6 * U))
        click = Gtk.GestureClick(propagation_phase=Gtk.PropagationPhase.CAPTURE)
        click.connect("released", self.clicked)
        self.text.add_controller(click)
        back = Gtk.Button(label="‹ Notes", css_classes=["nav"])
        back.connect("clicked", lambda _: self.close())
        self.stamp = Gtk.Label(hexpand=True, xalign=1, css_classes=["stamp"])
        bar = Gtk.Box(css_classes=["bar"])
        bar.append(back)
        bar.append(self.stamp)
        edit = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        edit.append(bar)
        edit.append(Gtk.ScrolledWindow(child=self.text, vexpand=True, hscrollbar_policy=Gtk.PolicyType.NEVER))

        self.pages = Gtk.Stack(transition_type=Gtk.StackTransitionType.SLIDE_LEFT_RIGHT, transition_duration=150)
        self.pages.add_named(browse, "list")
        self.pages.add_named(edit, "edit")
        self.load()
        return self.pages

    def load(self, keep=None):
        self.list.remove_all()
        self.dir.mkdir(parents=True, exist_ok=True)
        self.pinned = {NOTES / line for line in PINS.read_text().splitlines() if line} if PINS.exists() else set()
        folders = sorted((p for p in self.dir.iterdir() if p.is_dir() and not p.name.startswith(".")), key=lambda p: p.name.casefold())
        notes = sorted((Note(p) for p in self.dir.glob("*.md")), key=lambda n: (n.path in self.pinned, n.when), reverse=True)
        self.notes = [None, *folders, *notes]
        self.heading.set_label("Notes" if self.dir == NOTES else self.dir.name)
        for note in self.notes:
            if note is None:
                self.list.append(Gtk.Label(label="+ New note", xalign=0, css_classes=["name"]))
                continue
            top = Gtk.Box()
            if isinstance(note, Path):
                top.append(Gtk.Image(icon_name="folder-symbolic", pixel_size=int(20 * U), css_classes=["mark"]))
                top.append(Gtk.Label(label=note.name, xalign=0, hexpand=True, ellipsize=Pango.EllipsizeMode.END, css_classes=["name"]))
                top.append(Gtk.Label(label=str(len(list(note.glob("*.md")))), css_classes=["when"]))
                self.list.append(top)
                continue
            top.append(Gtk.Label(label=note.title, xalign=0, hexpand=True, ellipsize=Pango.EllipsizeMode.END, css_classes=["name"]))
            if note.path in self.pinned:
                top.append(Gtk.Image(icon_name="view-pin-symbolic", pixel_size=int(14 * U), css_classes=["mark"]))
            top.append(Gtk.Label(label=ago(note.when)[1], css_classes=["when"]))
            row = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
            row.append(top)
            if note.preview:
                row.append(Gtk.Label(label=note.preview, xalign=0, ellipsize=Pango.EllipsizeMode.END, css_classes=["preview"]))
            self.list.append(row)
        self.empty.set_visible(len(self.notes) == 1)
        paths = [key(n) for n in self.notes]
        self.at = None
        if keep in paths:
            self.highlight(paths.index(keep))
        self.hints()

    def section(self, item):
        if item is None:
            return None
        if isinstance(item, Path):
            return "Folders"
        return "Pinned" if item.path in self.pinned else ago(item.when)[0]

    def header(self, row, before):
        section = self.section(self.notes[row.get_index()])
        if section and section != (before and self.section(self.notes[before.get_index()])):
            row.set_header(Gtk.Label(label=section.upper(), xalign=0, css_classes=["section"]))
        else:
            row.set_header(None)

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
            adj = self.scroll.get_vadjustment()
            adj.clamp_page(bounds.get_y() - 30 * U, bounds.get_y() + bounds.get_height() + 8 * U)

    def hints(self):
        if self.pages.get_visible_child_name() == "edit":
            box = re.match(r"\s*([□▣]) ", self.line()[1])
            return self.hint(wheel="1", tap="input-keyboard-symbolic", down="input-keyboard-symbolic", right="checkbox-checked-symbolic" if box and box[1] == "□" else "checkbox-symbolic")
        item = self.notes[self.at] if self.at is not None else None
        picked, folder = isinstance(item, Note), isinstance(item, Path)
        tap = "document-new-symbolic" if self.at == 0 else "go-next-symbolic" if picked else "folder-open-symbolic" if folder else ""
        self.hint(navigate="1", tap=tap, left="user-trash-symbolic" if picked else "", right="edit-undo-symbolic" if self.deleted else "", down="view-pin-symbolic" if picked else "")

    def gesture(self, gesture):
        if self.pages.get_visible_child_name() == "edit":
            if gesture == "back":
                self.close()
            elif gesture in ("tap", "down"):
                self.type()
            elif gesture == "right":
                self.tick()
            elif gesture in MOVES:
                self.text.grab_focus()
                self.caret(*MOVES[gesture])
            elif gesture.startswith("wheel-"):
                self.text.grab_focus()
                self.caret(Gtk.MovementStep.WORDS, min(int(gesture.split(":")[1]), 20) * (1 if gesture.startswith("wheel-next") else -1))
        elif gesture == "back" and self.dir != NOTES:
            self.dir = self.dir.parent
            self.load(keep=self.dir / self.heading.get_label())
        elif gesture == "back":
            open_app("org.phoneos.Home")
        elif gesture in ("drag-up", "drag-down") and self.notes:
            step = -1 if gesture == "drag-up" else 1
            self.highlight(0 if self.at is None else min(max(self.at + step, 0), len(self.notes) - 1))
        elif gesture == "tap" and self.at is not None:
            self.pick(self.notes[self.at])
        elif gesture == "left" and self.at is not None and isinstance(self.notes[self.at], Note):
            self.delete(self.notes[self.at])
        elif gesture == "down" and self.at is not None and isinstance(self.notes[self.at], Note):
            self.pin(self.notes[self.at].path)
        elif gesture == "right" and self.deleted:
            self.restore()

    def pick(self, item):
        if isinstance(item, Path):
            self.dir = item
            self.load()
        else:
            self.open(item)

    def pin(self, path):
        self.pinned ^= {path}
        PINS.write_text("".join(f"{p.relative_to(NOTES)}\n" for p in sorted(self.pinned)))
        self.load(keep=path)

    def line(self, at=None):
        start = at.copy() if at else self.buffer.get_iter_at_mark(self.buffer.get_insert())
        start.set_line_offset(0)
        end = start.copy()
        if not end.ends_line():
            end.forward_to_line_end()
        return start, self.buffer.get_text(start, end, False)

    def tick(self, at=None):
        start, text = self.line(at)
        box = re.match(r"\s*([□▣] )?", text)
        start.forward_chars(box.end() - (2 if box[1] else 0))
        if box[1]:
            end = start.copy()
            end.forward_char()
            self.buffer.delete(start, end)
            self.buffer.insert(start, "▣" if box[1][0] == "□" else "□")
        else:
            self.buffer.insert(start, "□ ")
        self.hints()

    def clicked(self, click, n, x, y):
        bx, by = self.text.window_to_buffer_coords(Gtk.TextWindowType.WIDGET, int(x), int(y))
        ok, at = self.text.get_iter_at_location(bx, by)
        box = ok and re.match(r"\s*[□▣] ", self.line(at)[1])
        if box and at.get_line_offset() < box.end():
            click.set_state(Gtk.EventSequenceState.CLAIMED)
            self.tick(at)

    def open(self, note):
        self.note = note.path if note else self.dir / f"{datetime.now():%Y%m%d-%H%M%S}.md"
        self.loading = True
        self.buffer.set_text(boxes(self.note.read_text()) if note else "")
        self.loading = False
        self.style_title()
        self.buffer.place_cursor(self.buffer.get_end_iter())
        self.stamp.set_label(f"{datetime.now() if not note else note.when:%-d %B %Y at %H:%M}")
        self.pages.set_visible_child_name("edit")
        self.hints()
        self.type()

    def type(self):
        self.text.grab_focus()
        self.keyboard(True)

    def edited(self, _):
        if self.loading:
            return
        self.style_title()
        self.stamp.set_label("Editing")
        if self.saver:
            GLib.source_remove(self.saver)
        self.saver = GLib.timeout_add(400, self.save)

    def style_title(self):
        start, end = self.buffer.get_bounds()
        self.buffer.remove_tag(self.title_tag, start, end)
        line_end = start.copy()
        line_end.forward_to_line_end()
        self.buffer.apply_tag(self.title_tag, start, line_end)
        self.buffer.remove_tag(self.done_tag, *self.buffer.get_bounds())
        for done in re.finditer(r"^\s*▣ .*", self.buffer.get_text(*self.buffer.get_bounds(), False), re.M):
            self.buffer.apply_tag(self.done_tag, self.buffer.get_iter_at_offset(done.start()), self.buffer.get_iter_at_offset(done.end()))

    def save(self):
        self.saver = 0
        text = marks(self.buffer.get_text(*self.buffer.get_bounds(), False))
        if text.strip() or NOTES not in self.note.parents:
            tmp = self.note.with_suffix(".tmp")
            tmp.write_text(text if text.endswith("\n") else text + "\n")
            tmp.replace(self.note)
            self.stamp.set_label("Saved")
        elif self.note.exists():
            self.note.unlink()
        log(f"saved {self.note.name} {len(text)}")
        return False

    def close(self):
        if self.saver:
            GLib.source_remove(self.saver)
            self.save()
        self.win.set_focus(None)
        self.keyboard(False)
        self.pages.set_visible_child_name("list")
        self.load(keep=self.note)

    def delete(self, note):
        target = TRASH / note.path.name
        note.path.replace(target)
        self.deleted = (target, note.path)
        self.undo.set_label(f"Deleted “{note.title}”  ·  Pad › to undo")
        self.undo.set_visible(True)
        if self.undo_timer:
            GLib.source_remove(self.undo_timer)
        self.undo_timer = GLib.timeout_add_seconds(UNDO_S, self.forget)
        at = self.at
        self.load()
        if self.notes:
            self.highlight(min(at, len(self.notes) - 1))

    def restore(self):
        target, path = self.deleted
        target.replace(path)
        self.forget()
        self.load(keep=path)

    def forget(self):
        self.deleted, self.undo_timer = None, 0
        self.undo.set_visible(False)
        self.hints()
        return False

    def tool_new_note(self, call_id, text, folder=""):
        target = (NOTES / folder.strip("/. ")).resolve()
        inside = target == NOTES.resolve() or NOTES.resolve() in target.parents
        self.dir = target if inside and not any(part.startswith(".") for part in target.relative_to(NOTES.resolve()).parts) else NOTES
        self.dir.mkdir(parents=True, exist_ok=True)
        lines = text.strip().split("\n", 1)
        path = self.dir / f"{datetime.now():%Y%m%d-%H%M%S}.md"
        path.write_text(f"# {lines[0]}\n" + (lines[1].strip() + "\n" if len(lines) > 1 else ""))
        self.open(Note(path))
        return f"Noted: {lines[0]}"

    def tool_read_note(self, call_id, words=""):
        notes = sorted((Note(p) for p in NOTES.rglob("*.md") if TRASH not in p.parents), key=lambda n: n.when, reverse=True)
        hit = next((n for n in notes if all(w in n.path.read_text().casefold() for w in words.casefold().split())), None)
        if not hit:
            return f"No note mentions {words}" if words else "There are no notes"
        return " ".join(line.strip("# ") for line in hit.path.read_text().splitlines() if line.strip())

    def tool_open_file(self, call_id, path):
        self.open(Note(Path(path)))
        return f"Opened {Path(path).name}"

    def shown(self, active):
        if not active and self.pages.get_visible_child_name() == "edit":
            self.keyboard(False)
        if active and self.pages.get_visible_child_name() == "list":
            self.load(keep=key(self.notes[self.at]) if self.at is not None and self.at < len(self.notes) else None)


Notes().run(sys.argv)
