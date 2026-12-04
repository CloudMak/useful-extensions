# TextFiller (PipelineService module). Takes a text and puts it as a slide on a dark background over the whole length
# of the selected audio, as Text+ on the TextFillers track (vertical 9:16 frame).
# The Lua script measures the selected audio clips (first start .. last end); when all of them are on NarratorVoice
# it also sends the text of their "text" markers (FishVoiceover) - the button "Text from NarratorVoice" puts it into
# the window, and is disabled for any other clip. This window: the text, a style preset, font / colors, sliders for
# size / spacing / opacity / rounding / position / line length, a 9:16 preview. The last style is remembered in
# BasePluginDefaultSettings.json. Answer: the wrapped text ("t") and the style ("s") for the Lua script.
import tkinter as tk
from tkinter import colorchooser, messagebox, ttk

import pipeline_core as core

PREFIXES = ["TXTF"]
TITLE = "TextFiller"
PLUGIN = "TextFiller"

# box_level: 0 = one box behind the whole text (with a large padding = the whole frame), 1 = a box per line.
# Soft bright text on a deep saturated background (contrast 7:1 - 11:1), the background over the whole frame.
def _preset(bg, fg):
    return {"bg_color": bg, "text_color": fg, "bg_opacity": 1.0, "box_level": 0, "full_frame": True, "box_round": 0.0}


PRESETS = {
    "Deep teal + peach": _preset("#083F4A", "#FFCBA4"),
    "Indigo + lavender": _preset("#2A1B6E", "#D7C6FF"),
    "Plum + mint": _preset("#4B1248", "#B5F2D6"),
    "Forest + butter": _preset("#16472D", "#FFE7A0"),
    "Navy + coral": _preset("#102E5E", "#FFB3A0"),
}
DEFAULTS = {
    "preset": "Deep teal + peach",
    "font": "Montserrat", "font_style": "Bold", "size": 0.075, "line_spacing": 1.1,
    "text_color": "#FFCBA4", "bg_color": "#083F4A", "bg_opacity": 1.0, "box_level": 0, "full_frame": True,
    "box_round": 0.0, "box_pad_x": 0.03, "box_pad_y": 0.02, "pos_y": 0.5, "max_chars": 18,
}
# Sliders: key, label, from, to, step (max_chars is whole numbers).
NUMERIC = [("size", "Size", 0.03, 0.15, 0.005), ("line_spacing", "Line spacing", 0.8, 2.0, 0.05),
           ("bg_opacity", "Background opacity", 0.0, 1.0, 0.05), ("box_round", "Corner rounding", 0.0, 0.3, 0.01),
           ("pos_y", "Vertical position (bottom - top)", 0.1, 0.9, 0.01),
           ("max_chars", "Max characters per line", 8, 40, 1)]
STYLE_KEYS = ["font", "font_style", "size", "line_spacing", "text_color", "bg_color", "bg_opacity", "box_level",
              "full_frame", "box_round", "box_pad_x", "box_pad_y", "pos_y"]


def wrap(text, width):
    """Greedy wrap of every paragraph to `width` characters; the user's own line breaks stay."""
    out = []
    for para in text.split("\n"):
        line = ""
        for word in para.split():
            if line and len(line) + 1 + len(word) > width:
                out.append(line)
                line = word
            else:
                line = (line + " " + word).strip()
        out.append(line)
    while out and not out[-1]:
        out.pop()
    return "\n".join(out)


def style_string(cfg):
    parts = []
    for k in STYLE_KEYS:
        v = cfg[k]
        if isinstance(v, bool):
            v = "1" if v else "0"
        elif isinstance(v, str) and v.startswith("#"):
            v = v[1:]
        parts.append(f"{k}={v}")
    return ";".join(parts)


def tc(frame, fps):
    s = int(frame // fps)
    return "%02d:%02d:%02d:%02d" % (s // 3600, s // 60 % 60, s % 60, int(frame % fps))


class ColorButton(ttk.Frame):
    def __init__(self, master, color, on_change):
        super().__init__(master)
        self.color, self.on_change = color, on_change
        self.swatch = tk.Label(self, width=3, bg=color, relief="solid", bd=1)
        self.swatch.pack(side="left")
        ttk.Button(self, text="Pick...", width=7, command=self.pick).pack(side="left", padx=4)

    def pick(self):
        c = colorchooser.askcolor(self.color, parent=self)[1]
        if c:
            self.set(c.upper())
            self.on_change()

    def set(self, c):
        self.color = c
        self.swatch.configure(bg=c)


class TextFillerWindow(tk.Toplevel):
    PW, PH = 180, 320  # 9:16 preview

    def __init__(self, svc, req_id, project, timeline, fps, start, end, narrator, marker_text):
        super().__init__(svc.root)
        self.req_id, self.answered = req_id, False
        self.ctx = core.context(project, timeline)
        self.cfg = core.plugin_config(PLUGIN, DEFAULTS, self.ctx)
        self.title("TextFiller - " + project)
        self.protocol("WM_DELETE_WINDOW", self.cancel)
        frm = ttk.Frame(self, padding=12)
        frm.pack(fill="both", expand=True)
        frm.columnconfigure(0, weight=1)
        ttk.Label(frm, text=f"Text frame {tc(start, fps)} - {tc(end, fps)}  ({(end - start) / fps:.1f} s, "
                            f"length of the selected audio)  •  track TextFillers").grid(row=0, column=0, columnspan=2, sticky="w")

        left = ttk.Frame(frm)
        left.grid(row=1, column=0, sticky="nsew", pady=(8, 0))
        left.columnconfigure(0, weight=1)
        self.text = tk.Text(left, wrap="word", height=6, width=56, font=("Segoe UI", 11), undo=True)
        self.text.grid(row=0, column=0, sticky="nsew")
        self.text.bind("<<Modified>>", self.text_changed)
        self.marker_text = marker_text
        row = ttk.Frame(left)
        row.grid(row=2, column=0, sticky="w", pady=(4, 0))
        self.from_voice = ttk.Button(row, text="Text from NarratorVoice", command=self.take_marker_text)
        self.from_voice.pack(side="left")
        if not (narrator and marker_text.strip()):
            self.from_voice.state(["disabled"])
        hint = ("the selected NarratorVoice clip's marker" if narrator and marker_text.strip() else
                "NarratorVoice clip has no text marker" if narrator else "select a NarratorVoice clip to use its text")
        ttk.Label(row, text=hint, foreground="#666").pack(side="left", padx=6)
        left.grid_rowconfigure(1, weight=0)

        box = ttk.LabelFrame(left, text="Style", padding=6)
        box.grid(row=1, column=0, sticky="ew", pady=(8, 0))
        r = 0
        ttk.Label(box, text="Preset").grid(row=r, column=0, sticky="w", pady=2)
        self.preset = tk.StringVar(value=self.cfg["preset"] if self.cfg["preset"] in PRESETS else DEFAULTS["preset"])
        cb = ttk.Combobox(box, textvariable=self.preset, values=list(PRESETS), state="readonly", width=24)
        cb.grid(row=r, column=1, sticky="w", pady=2)
        cb.bind("<<ComboboxSelected>>", lambda e: self.apply_preset())
        r += 1
        self.vars = {}
        for k, label in (("font", "Font"), ("font_style", "Font style")):
            ttk.Label(box, text=label).grid(row=r, column=0, sticky="w", pady=2)
            self.vars[k] = tk.StringVar(value=self.cfg[k])
            w = ttk.Entry(box, textvariable=self.vars[k], width=26) if k == "font" else ttk.Combobox(
                box, textvariable=self.vars[k], values=["Black", "ExtraBold", "Bold", "SemiBold", "Regular"], width=24)
            w.grid(row=r, column=1, sticky="w", pady=2)
            r += 1
        self.colors = {}
        for k, label in (("text_color", "Text color"), ("bg_color", "Background color")):
            ttk.Label(box, text=label).grid(row=r, column=0, sticky="w", pady=2)
            self.colors[k] = ColorButton(box, self.cfg[k], self.redraw)
            self.colors[k].grid(row=r, column=1, sticky="w", pady=2)
            r += 1
        self.full = tk.BooleanVar(value=bool(self.cfg["full_frame"]))
        ttk.Checkbutton(box, text="Background over the whole frame", variable=self.full, command=self.redraw).grid(
            row=r, column=1, sticky="w", pady=2)
        r += 1
        for k, label, lo, hi, step in NUMERIC:
            ttk.Label(box, text=label).grid(row=r, column=0, sticky="sw", pady=(2, 6))
            whole = isinstance(step, int)
            self.vars[k] = (tk.IntVar if whole else tk.DoubleVar)(value=self.cfg[k])
            tk.Scale(box, variable=self.vars[k], from_=lo, to=hi, resolution=step, orient="horizontal", length=260,
                     showvalue=True, highlightthickness=0, digits=0 if whole else 3).grid(row=r, column=1, sticky="w")
            r += 1
        for v in self.vars.values():
            v.trace_add("write", lambda *a: self.redraw())

        right = ttk.Frame(frm)
        right.grid(row=1, column=1, sticky="n", padx=(12, 0), pady=(8, 0))
        ttk.Label(right, text="Preview 9:16").pack(anchor="w")
        self.canvas = tk.Canvas(right, width=self.PW, height=self.PH, highlightthickness=1, highlightbackground="#999")
        self.canvas.pack()

        btns = ttk.Frame(frm)
        btns.grid(row=2, column=0, columnspan=2, sticky="e", pady=(10, 0))
        ttk.Button(btns, text="Cancel", command=self.cancel).pack(side="right", padx=(6, 0))
        ttk.Button(btns, text="Create text frame  (Ctrl+Enter)", command=self.ok).pack(side="right")
        self.bind("<Control-Return>", lambda e: (self.ok(), "break")[1])
        self.bind("<Escape>", lambda e: self.cancel())
        if self.cfg.get("preset") not in PRESETS:  # style saved with an old preset name
            self.apply_preset()
        self.redraw()
        core.bring_to_front(self)
        self.text.focus_set()

    def take_marker_text(self):
        self.text.delete("1.0", "end")
        self.text.insert("1.0", self.marker_text.strip())
        self.redraw()

    def text_changed(self, _e=None):
        self.text.edit_modified(False)
        self.redraw()

    def apply_preset(self):
        p = PRESETS.get(self.preset.get(), {})
        for k in ("text_color", "bg_color"):
            if k in p:
                self.colors[k].set(p[k])
        for k in ("bg_opacity", "box_round"):
            if k in p:
                self.vars[k].set(p[k])
        self.full.set(p.get("full_frame", True))
        self.cfg["box_level"] = p.get("box_level", 0)
        self.redraw()

    def collect(self):
        """Window values -> cfg; raises ValueError on a bad number."""
        cfg = dict(self.cfg)
        for k, _label, _lo, _hi, step in NUMERIC:
            v = self.vars[k].get()
            cfg[k] = int(v) if isinstance(step, int) else round(float(v), 4)
        cfg.update(font=self.vars["font"].get().strip() or DEFAULTS["font"],
                   font_style=self.vars["font_style"].get().strip() or "Bold",
                   full_frame=bool(self.full.get()), preset=self.preset.get(),
                   box_level=PRESETS.get(self.preset.get(), {}).get("box_level", cfg.get("box_level", 0)),
                   **{k: w.color for k, w in self.colors.items()})
        cfg["max_chars"] = max(4, cfg["max_chars"])
        cfg["bg_opacity"] = min(1.0, max(0.0, cfg["bg_opacity"]))
        return cfg

    def redraw(self):
        try:
            cfg = self.collect()
        except (ValueError, KeyError, AttributeError, tk.TclError):
            return
        c, W, H = self.canvas, self.PW, self.PH
        c.delete("all")
        c.create_rectangle(0, 0, W, H, fill="#6b7a8f", outline="")  # stands for the video underneath
        c.create_text(W / 2, 12, text="video", fill="#d0d6de", font=("Segoe UI", 7))
        text = wrap(self.text.get("1.0", "end").strip(), cfg["max_chars"]) or "Text"
        # Font size in pixels (negative = px in Tk), roughly the Text+ size on a 1080-wide frame scaled to the preview.
        size = -max(5, int(cfg["size"] * W * 0.7))
        y = H * (1 - cfg["pos_y"])
        fid = c.create_text(W / 2, y, text=text, fill=cfg["text_color"], justify="center",
                            font=(cfg["font"], size, "bold" if cfg["font_style"] != "Regular" else "normal"))
        bg = self.blend(cfg["bg_color"], "#6b7a8f", cfg["bg_opacity"])
        if cfg["full_frame"]:
            c.create_rectangle(0, 0, W, H, fill=bg, outline="")
        else:
            x0, y0, x1, y1 = c.bbox(fid)
            px, py = cfg["box_pad_x"] * W, cfg["box_pad_y"] * W
            c.create_rectangle(x0 - px, y0 - py, x1 + px, y1 + py, fill=bg, outline="")
        c.tag_raise(fid)

    @staticmethod
    def blend(fg, bg, a):
        f = [int(fg[i:i + 2], 16) for i in (1, 3, 5)]
        b = [int(bg[i:i + 2], 16) for i in (1, 3, 5)]
        return "#%02x%02x%02x" % tuple(int(fv * a + bv * (1 - a)) for fv, bv in zip(f, b))

    def ok(self):
        text = self.text.get("1.0", "end").strip()
        if not text:
            return messagebox.showerror(TITLE, "Type the text.", parent=self)
        try:
            cfg = self.collect()
        except (ValueError, tk.TclError) as e:
            return messagebox.showerror(TITLE, f"Check the numbers: {e}", parent=self)
        core.save_plugin_config(PLUGIN, {k: cfg[k] for k in DEFAULTS})
        self.answered = True
        core.answer(self.req_id, {"t": wrap(text, cfg["max_chars"]), "s": style_string(cfg)})
        self.destroy()

    def cancel(self):
        if not self.answered:
            self.answered = True
            core.answer(self.req_id)
        self.destroy()


def handle(svc, kind, parts):
    # TXTF_REQ id project timeline fps start end narrator(1|0) marker_text(percent-encoded)
    if kind == "TXTF_REQ" and len(parts) >= 7:
        TextFillerWindow(svc, parts[1], parts[2], parts[3], float(parts[4]), int(parts[5]), int(parts[6]),
                         len(parts) > 7 and parts[7] == "1", core.decode(parts[8]) if len(parts) > 8 else "")
