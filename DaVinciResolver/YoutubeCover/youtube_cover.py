# YoutubeCover (PipelineService module).
# The free Resolve's Lua sandbox has no file I/O, processes, HTTP or UI, so "YoutubeCover.lua" writes a
# COVER_REQ line into Resolve's log (printerr); PipelineService shows this title form and answers with tiny marker
# WAVs in the queue whose names carry the percent-encoded title and style (read via MediaStorage:GetFileList).
# The Lua script then builds the Text+ cover on the first frame(s).
# The title comes from the episode's localization (ChannelMetadata, language of the active timeline); a title edited here
# is saved back there (SmmPublisher reads it from there too).
import ctypes, datetime, glob, json, os, re, time, traceback, wave
import tkinter as tk
from tkinter import ttk, messagebox, colorchooser

# Everything lives under Documents: Resolve's MediaStorage can't list AppData, and AppData writes made
# from packaged (MSIX) apps can be virtualized and invisible to other processes.
import pipeline_core as core

PREFIXES = ["COVER"]
TITLE = "YoutubeCover"
PLUGIN = "YoutubeCover"
APP_DIR = core.Paths.plugin_dir(PLUGIN)
QUEUE = core.QUEUE
LOG = core.LOG
CHUNK = 150

# Look of the YouTube Cover Editor covers: Montserrat Black, white Sentence case text, red box behind each line,
# lower part of the 1080x1920 frame.
DEFAULTS = {
    "font": "Montserrat",
    "font_style": "Black",
    "size": 0.1,
    "line_spacing": 1.0,
    "case": "Sentence case",
    "max_chars": 16,
    "text_color": "#FFFFFF",
    "box": True,
    "box_color": "#FF0000",
    "box_opacity": 1.0,
    "box_pad_x": 0.02,
    "box_pad_y": 0.012,
    "box_round": 0.1,
    "outline": 0.0,
    "outline_color": "#000000",
    "pos_y": 0.2,
    "frames": 1,
}
STYLE_KEYS = [k for k in DEFAULTS if k not in ("case", "max_chars")]
CASES = ["Sentence case", "Title Case", "UPPERCASE", "As typed"]


def load_config(ctx=None):
    cfg = core.plugin_config(PLUGIN, DEFAULTS, ctx)
    cfg.pop("uppercase", None)  # replaced by "case"
    if cfg["case"] not in CASES:
        cfg["case"] = DEFAULTS["case"]
    return cfg


def save_config(cfg):
    core.save_plugin_config(PLUGIN, {k: cfg[k] for k in DEFAULTS if k in cfg})


def log_error(where, exc_info=None):
    try:
        os.makedirs(APP_DIR, exist_ok=True)
        if os.path.exists(LOG) and os.path.getsize(LOG) > 512 * 1024:
            os.replace(LOG, LOG + ".old")
        with open(LOG, "a", encoding="utf-8") as f:
            f.write(f"{datetime.datetime.now():%Y-%m-%d %H:%M:%S} {where}\n")
            f.write("".join(traceback.format_exception(*exc_info)) if exc_info else traceback.format_exc())
    except Exception:
        pass


SAFE = set(b"ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789 ._()-")


def encode(s):
    """GetFileList returns non-ASCII names as '?', so payloads travel percent-encoded."""
    return "".join(chr(b) if b in SAFE else "%%%02X" % b for b in s.encode("utf-8"))


def write_marker(name):
    """Tiny silent WAV in the queue: only its name matters (GetFileList lists media files only)."""
    os.makedirs(QUEUE, exist_ok=True)
    tmp = os.path.join(QUEUE, "tmp_" + str(os.getpid()) + "_" + str(time.time_ns()))
    with wave.open(tmp, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(8000)
        w.writeframes(b"\x00\x00" * 80)
    os.replace(tmp, os.path.join(QUEUE, name))


def cover_file(ctx):
    """Where a saved cover image goes: <episode>\\Covers\\<timeline>_cover.png (old projects: Videos\\Projects\\<project>)."""
    folder = core.episode_subdir(ctx, "Covers") or core.legacy_project_dir(ctx.get("project") or "Untitled")
    os.makedirs(folder, exist_ok=True)
    return os.path.join(folder, core.safe_name(ctx.get("timeline") or "Timeline") + "_cover.png")


def send_file_only(req_id, path):
    """Save the cover that is already on the timeline: m = save (no new title), f = image path."""
    for kind, value in (("m", "save"), ("f", path)):
        enc = encode(value)
        for n in range(0, len(enc), CHUNK):
            write_marker(f"res_{req_id}_{kind}{n // CHUNK:04d}_{enc[n:n + CHUNK]}.wav")
    write_marker(f"res_{req_id}_end.wav")


def send_answer(req_id, cfg=None, title="", plain="", file=""):
    """res_<id>_sNNNN_<chunk>.wav = style, _tNNNN_ = cover text, _rNNNN_ = one-line title saved for SmmPublisher,
    _fNNNN_ = image file to save the cover to (only when asked), then res_<id>_end / _cancel."""
    if cfg is not None and title:
        parts = []
        for k in STYLE_KEYS:
            v = cfg[k]
            if isinstance(v, bool):
                v = "1" if v else "0"
            elif isinstance(v, str) and v.startswith("#"):
                v = v[1:]
            parts.append(f"{k}={v}")
        values = [("s", ";".join(parts)), ("t", title), ("r", plain or " ".join(title.split()))]
        if file:
            values.append(("f", file))
        for kind, value in values:
            enc = encode(value)
            for n in range(0, len(enc), CHUNK):
                write_marker(f"res_{req_id}_{kind}{n // CHUNK:04d}_{enc[n:n + CHUNK]}.wav")
        write_marker(f"res_{req_id}_end.wav")
    else:
        write_marker(f"res_{req_id}_cancel.wav")


def greedy(words, width):
    lines, cur = [], ""
    for w in words:
        if cur and len(cur) + 1 + len(w) > width:
            lines.append(cur)
            cur = w
        else:
            cur = (cur + " " + w).strip()
    if cur:
        lines.append(cur)
    return lines


def wrap(paragraph, width):
    """Fewest lines that fit the width, then the narrowest width giving that many lines (even lines)."""
    words = paragraph.split()
    if not words:
        return []
    n = len(greedy(words, width))
    for w in range(max(len(x) for x in words), width + 1):
        lines = greedy(words, w)
        if len(lines) <= n:
            return lines
    return greedy(words, width)


WORD_RE = re.compile(r"[^\W_]+(?:['’][^\W_]+)*")


def apply_case(text, case):
    """Sentence case: only the first word capitalized. Title Case capitalizes the first letter of each word and keeps
    the rest as typed (acronyms survive)."""
    if case == "Sentence case":
        return sentence_case(text)
    if case == "UPPERCASE":
        return text.upper()
    if case == "Title Case":
        return re.sub(r"[^\W_]+(?:['’][^\W_]+)*", lambda m: m.group(0)[0].upper() + m.group(0)[1:], text)
    return text


def plain_title(text, cfg=None):
    """One-line title saved on the timeline for SmmPublisher: only the first word capitalized (Sentence case)."""
    return sentence_case(" ".join(text.split()))


def sentence_case(text):
    """First word capitalized; later words lowercased unless they look like names/acronyms (YouTube, iPhone, AI, ЧЗ)
    or are "I"."""
    first = [True]

    def fix(m):
        w = m.group(0)
        if first[0]:
            first[0] = False
            return w[0].upper() + w[1:]
        if w == "I" or (len(w) > 1 and w[1:] != w[1:].lower()):
            return w
        return w[0].lower() + w[1:]

    return WORD_RE.sub(fix, text)


def layout_title(text, cfg):
    text = apply_case(text.strip(), cfg["case"])
    lines = []
    for para in text.splitlines():  # Enter in the form = forced line break
        lines += wrap(para, int(cfg["max_chars"]))
    return "\n".join(lines)


def bring_to_front(win):
    """Background processes can't take focus on Windows without this nudge."""
    win.deiconify()
    win.lift()
    win.attributes("-topmost", True)
    try:
        user32 = ctypes.windll.user32
        user32.keybd_event(0x12, 0, 0, 0)  # Alt down/up unlocks SetForegroundWindow
        user32.keybd_event(0x12, 0, 2, 0)
        user32.SetForegroundWindow(int(win.wm_frame(), 16))
    except Exception:
        pass
    win.focus_force()
    win.after(400, lambda: win.attributes("-topmost", False))


class ColorButton(ttk.Frame):
    def __init__(self, master, color):
        super().__init__(master)
        self.color = color
        self.swatch = tk.Label(self, width=3, bg=color, relief="solid", bd=1)
        self.swatch.pack(side="left")
        ttk.Button(self, text="Pick...", width=7, command=self.pick).pack(side="left", padx=4)

    def set(self, color):
        self.color = color
        self.swatch.configure(bg=color)

    def pick(self):
        c = colorchooser.askcolor(self.color, parent=self)[1]
        if c:
            self.set(c.upper())


NUMERIC = [  # key, label, type
    ("size", "Size", float),
    ("line_spacing", "Line spacing", float),
    ("max_chars", "Max characters per line", int),
    ("box_opacity", "Box opacity (0-1)", float),
    ("box_pad_x", "Box padding X", float),
    ("box_pad_y", "Box padding Y", float),
    ("box_round", "Box corner rounding", float),
    ("outline", "Outline thickness (0 = off)", float),
    ("pos_y", "Vertical position (0 bottom - 1 top)", float),
    ("frames", "Cover length (frames)", int),
]


class CoverWindow(tk.Toplevel):
    def __init__(self, master, req_id, project, timeline):
        super().__init__(master)
        self.ctx = core.context(project, timeline)
        self.req_id, self.cfg, self.answered = req_id, load_config(self.ctx), False
        self.title(f"YoutubeCover - {project} ({self.ctx['lang']})")
        self.minsize(640, 0)
        self.protocol("WM_DELETE_WINDOW", self.cancel)
        pad = {"padx": 8, "pady": 3}

        ttk.Label(self, text=f"Title on the first frame of '{timeline}'  (Enter = new line, Ctrl+Enter = Create)").pack(
            anchor="w", padx=8, pady=(8, 2))
        self.text = tk.Text(self, wrap="word", height=4, font=("Segoe UI", 12), undo=True)
        self.text.pack(fill="x", padx=8, pady=4)
        self.text.bind("<Control-Return>", lambda e: (self.create(), "break")[1])
        self.text.insert("1.0", core.settings(self.ctx).get("Title" + self.ctx["lang"], "") if self.ctx.get("kind") else "")
        self.text.focus_set()

        box = ttk.LabelFrame(self, text="Style")
        box.pack(fill="x", padx=8, pady=6)
        self.vars, r = {}, 0

        def put(label, widget, col):
            ttk.Label(box, text=label).grid(row=r, column=col * 2, sticky="w", **pad)
            widget.grid(row=r, column=col * 2 + 1, sticky="w", **pad)

        self.vars["font"] = tk.StringVar(value=self.cfg["font"])
        put("Font", ttk.Entry(box, textvariable=self.vars["font"], width=18), 0)
        self.vars["font_style"] = tk.StringVar(value=self.cfg["font_style"])
        put("Font style", ttk.Combobox(box, textvariable=self.vars["font_style"], width=12,
                                       values=["Black", "ExtraBold", "Bold", "SemiBold", "Regular"]), 1)
        r += 1
        self.case = tk.StringVar(value=self.cfg["case"])
        put("Letter case", ttk.Combobox(box, textvariable=self.case, values=CASES, state="readonly", width=14), 0)
        self.box_on = tk.BooleanVar(value=bool(self.cfg["box"]))
        put("Box behind each line", ttk.Checkbutton(box, variable=self.box_on), 1)
        r += 1
        self.colors = {}
        for i, (k, label) in enumerate((("text_color", "Text color"), ("box_color", "Box color"),
                                        ("outline_color", "Outline color"))):
            self.colors[k] = ColorButton(box, self.cfg[k])
            put(label, self.colors[k], i % 2)
            if i % 2:
                r += 1
        r += 1
        for i, (k, label, _t) in enumerate(NUMERIC):
            self.vars[k] = tk.StringVar(value=str(self.cfg[k]))
            put(label, ttk.Entry(box, textvariable=self.vars[k], width=8), i % 2)
            if i % 2:
                r += 1

        f = ttk.Frame(self)
        f.pack(fill="x", padx=8)
        self.save_file = tk.BooleanVar(value=False)  # on demand: off every time the window opens
        ttk.Checkbutton(f, text="Also save the cover to a file", variable=self.save_file).pack(side="left")
        ttk.Label(f, text="  " + cover_file(self.ctx), foreground="#777").pack(side="left")

        b = ttk.Frame(self)
        b.pack(fill="x", padx=8, pady=8)
        ttk.Button(b, text="Reset style", command=self.reset).pack(side="left")
        ttk.Button(b, text="Save existing cover to file", command=self.save_existing).pack(side="left", padx=(8, 0))
        ttk.Button(b, text="Create cover", command=self.create).pack(side="right", padx=4)
        ttk.Button(b, text="Cancel", command=self.cancel).pack(side="right")
        bring_to_front(self)
        self.text.focus_force()

    def reset(self):
        for k, _l, _t in NUMERIC:
            self.vars[k].set(str(DEFAULTS[k]))
        self.vars["font"].set(DEFAULTS["font"])
        self.vars["font_style"].set(DEFAULTS["font_style"])
        self.case.set(DEFAULTS["case"])
        self.box_on.set(DEFAULTS["box"])
        for k, w in self.colors.items():
            w.set(DEFAULTS[k])

    def create(self):
        text = self.text.get("1.0", "end").strip()
        if not text:
            messagebox.showerror(TITLE, "Type the title.", parent=self)
            return
        try:
            for k, _l, t in NUMERIC:
                self.cfg[k] = t(self.vars[k].get().replace(",", "."))
        except ValueError as e:
            messagebox.showerror(TITLE, f"Check the numbers: {e}", parent=self)
            return
        self.cfg.update(font=self.vars["font"].get().strip() or DEFAULTS["font"],
                        font_style=self.vars["font_style"].get().strip() or "Regular",
                        case=self.case.get() if self.case.get() in CASES else DEFAULTS["case"],
                        box=bool(self.box_on.get()),
                        **{k: w.color for k, w in self.colors.items()})
        self.cfg["max_chars"] = max(4, self.cfg["max_chars"])
        self.cfg["frames"] = max(1, self.cfg["frames"])
        save_config(self.cfg)
        if self.ctx.get("kind") in ("Source", "Episode"):  # edited title goes back to the episode's localization
            core.save_override(self.ctx, core.item_file(self.ctx["folder"]), ["Title" + self.ctx["lang"]],
                               " ".join(text.split()))
            core.mark_step(self.ctx, "Cover")
            core.set_localization(self.ctx, self.ctx["lang"], coverCreated=True)  # only YoutubeCover writes it
        self.answered = True
        send_answer(self.req_id, self.cfg, layout_title(text, self.cfg), plain_title(text, self.cfg),
                    self.target_file() if self.save_file.get() else "")
        self.destroy()

    def target_file(self):
        path = cover_file(self.ctx)
        try:  # Resolve may refuse to overwrite
            os.remove(path)
        except OSError:
            pass
        return path

    def save_existing(self):
        """No new title: the cover already on the first frame is exported to the file."""
        self.answered = True
        send_file_only(self.req_id, self.target_file())
        self.destroy()

    def cancel(self):
        if not self.answered:
            self.answered = True
            send_answer(self.req_id)
        self.destroy()


def handle(svc, kind, parts):
    # COVER_REQ id project timeline | COVER_SAVED id project timeline path ok|fail
    if kind == "COVER_REQ" and len(parts) >= 4:
        CoverWindow(svc.root, parts[1], parts[2] or "Untitled Project", parts[3] or "Timeline")
    elif kind == "COVER_SAVED" and len(parts) >= 6:
        path = parts[4]
        if parts[5] == "ok" and os.path.isfile(path):
            ctx = core.context(parts[2], parts[3])
            core.mark_step(ctx, None, CoverFile=core.to_rel(path))
            svc.show_message(TITLE, "Cover saved:\n" + path, error=False)
        else:
            svc.show_message(TITLE, "Resolve could not save the cover frame to:\n" + path)
