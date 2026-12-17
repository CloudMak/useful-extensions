# CornerBlur (PipelineService module). Blurs one or more corners of the picture of the selected SourceFragments clips - e.g. a
# watermark or a logo of the source video - with a Fusion effect on each clip (Blur masked by a RectangleMask).
# The source file is never touched and no clip is removed or re-inserted: only the clip's Fusion comp changes,
# and "Remove blur" takes exactly these nodes out again.
# Window: corners, size and margins in % of the clip's own picture (not of the 9:16 frame), blur strength, soft edge, corner rounding. The values are
# remembered (BasePluginDefaultSettings) and can also be kept for the current Source/Episode (SourceOrEpisodeSettings),
# so every clip of one source video gets the same blur.
#
# Grade templates (the default way): a blur made by hand on the Color page (node with a window + Blur) is saved
# as a named DRX grade ("Save from Color page clip": the clip that is current on the Color page) into
# Plugins\CornerBlur\templates\<name>.drx - one per corner (BottomRight, TopRight, ...) since the window position is
# part of the grade - and applied to the selected clips with "APPLY BLUR" (NodeGraph:ApplyGradeFromDRX).
# Applying replaces the clips' Color page grade - only of the selected clips.
import datetime, glob, os, re, shutil
import tkinter as tk
from tkinter import messagebox, ttk

import pipeline_core as core

PREFIXES = ["CBLUR"]
TITLE = "CornerBlur"
PLUGIN = "CornerBlur"
CORNERS = ["TopLeft", "TopRight", "BottomLeft", "BottomRight"]
DEFAULTS = {
    "corners": ["BottomRight"],
    "width": 25.0,        # % of the clip picture width
    "height": 10.0,       # % of the clip picture height
    "margin_x": 2.0,      # % of the picture width from the side
    "margin_y": 2.0,      # % of the picture height from the top/bottom
    "blur": 40.0,         # Fusion Blur size
    "soft_edge": 1.0,     # % - soft border of the blurred area
    "round": 0.0,         # % - corner rounding of the area
    "template": "BottomRight",  # last used grade template
}
NUMBERS = [("width", "Width, % of picture", 1, 100), ("height", "Height, % of picture", 1, 100),
           ("margin_x", "Margin from side, %", 0, 50), ("margin_y", "Margin from top/bottom, %", 0, 50),
           ("blur", "Blur strength", 1, 200), ("soft_edge", "Soft edge, %", 0, 20), ("round", "Corner rounding, %", 0, 50)]


def load_config(ctx=None):
    return core.plugin_config(PLUGIN, DEFAULTS, ctx)


def templates_dir():
    return os.path.join(core.Paths.plugin_dir(PLUGIN), "templates")


def clean_name(name):
    return re.sub(r"[^A-Za-z0-9_\- ]", "", name or "").strip()[:40]


def template_file(name):
    return os.path.join(templates_dir(), name + ".drx")


def template_names():
    """Saved grade templates (one per corner or corner set). The old single Default.drx becomes BottomRight."""
    d = templates_dir()
    os.makedirs(d, exist_ok=True)
    if os.path.isfile(os.path.join(d, "Default.drx")) and not os.path.isfile(os.path.join(d, "BottomRight.drx")):
        for f in glob.glob(os.path.join(d, "Default.*")):
            os.replace(f, os.path.join(d, "BottomRight" + os.path.splitext(f)[1]))
    return sorted(os.path.splitext(os.path.basename(f))[0] for f in glob.glob(os.path.join(d, "*.drx")))


def template_info(name):
    return core.read_json(os.path.join(templates_dir(), name + ".json"))


def store_template(folder, project, timeline):
    """Newest .drx exported by the Lua script into incoming_<id>__<name> -> templates\\<name>.drx (+ still, info json)."""
    name = clean_name(os.path.basename(folder).partition("__")[2]) or "Default"
    drx = sorted(glob.glob(os.path.join(folder, "*.drx")), key=os.path.getmtime)
    if not drx:
        return None
    shutil.copyfile(drx[-1], template_file(name))
    for img in glob.glob(os.path.splitext(drx[-1])[0] + ".*"):
        if not img.endswith(".drx"):
            shutil.copyfile(img, os.path.join(templates_dir(), name + os.path.splitext(img)[1]))
    core.write_json(os.path.join(templates_dir(), name + ".json"), {
        "Project": project, "Timeline": timeline, "Saved": datetime.datetime.now().isoformat(timespec="seconds")})
    shutil.rmtree(folder, ignore_errors=True)
    return name


def style_string(cfg):
    """Settings for the Lua script, fractions of the clip picture."""
    return ";".join([
        "corners=" + ",".join(c for c in cfg["corners"] if c in CORNERS),
        "w=%.5f" % (cfg["width"] / 100), "h=%.5f" % (cfg["height"] / 100),
        "mx=%.5f" % (cfg["margin_x"] / 100), "my=%.5f" % (cfg["margin_y"] / 100),
        "blur=%.3f" % cfg["blur"], "soft=%.5f" % (cfg["soft_edge"] / 100), "round=%.5f" % (cfg["round"] / 100),
    ])


class BlurWindow(tk.Toplevel):
    def __init__(self, svc, req_id, project, timeline, count):
        super().__init__(svc.root)
        self.svc, self.req_id, self.answered = svc, req_id, False
        self.ctx = core.context(project, timeline)
        self.cfg = load_config(self.ctx)
        self.title("CornerBlur - " + project)
        self.protocol("WM_DELETE_WINDOW", self.cancel)
        frm = ttk.Frame(self, padding=12)
        frm.pack(fill="both", expand=True)
        self.project, self.timeline = project, timeline
        ttk.Label(frm, text=f"{count} clip(s) on SourceFragments" if count else "No SourceFragments clips selected - select them first.",
                  foreground="#666" if count else "#a00").grid(row=0, column=0, columnspan=4, sticky="w")

        tpl = ttk.LabelFrame(frm, text="Grade templates (Color page blur) - one per corner", padding=8)
        tpl.grid(row=1, column=0, columnspan=4, sticky="ew", pady=(8, 0))
        names = template_names()
        ttk.Label(tpl, text="Template:").grid(row=0, column=0, sticky="w")
        self.tpl = tk.StringVar(value=self.cfg.get("template") if self.cfg.get("template") in names else (names[0] if names else ""))
        pick = ttk.Combobox(tpl, textvariable=self.tpl, values=names, state="readonly", width=24)
        pick.grid(row=0, column=1, sticky="w", padx=(6, 0))
        self.info = ttk.Label(tpl, foreground="#666")
        self.info.grid(row=1, column=0, columnspan=3, sticky="w")
        pick.bind("<<ComboboxSelected>>", lambda e: self.show_info())
        self.show_info()
        apply_btn = ttk.Button(tpl, text="APPLY BLUR (template)  -  Enter", command=lambda: self.send_template("tapply"))
        apply_btn.grid(row=2, column=0, columnspan=2, sticky="w", pady=(6, 0))
        if not names or not count:
            apply_btn.state(["disabled"])
        else:
            self.bind("<Return>", lambda e: self.send_template("tapply"))
            apply_btn.focus_set()
        ttk.Separator(tpl).grid(row=3, column=0, columnspan=3, sticky="ew", pady=8)
        ttk.Label(tpl, text="Save as:").grid(row=4, column=0, sticky="w")
        self.save_name = tk.StringVar(value="TopRight" if "TopRight" not in names else next((c for c in CORNERS if c not in names), "TopRight"))
        ttk.Combobox(tpl, textvariable=self.save_name, values=CORNERS + ["TopAndBottomRight"], width=24).grid(
            row=4, column=1, sticky="w", padx=(6, 0))
        ttk.Button(tpl, text="Save from Color page clip", command=lambda: self.send_template("tsave")).grid(
            row=4, column=2, sticky="w", padx=(8, 0))
        ttk.Label(tpl, text="Apply replaces the Color page grade of the selected clips. Save takes the clip that is "
                            "current on the Color page (make the blur window there first). For two corners on one clip "
                            "save one template with both windows.", foreground="#777", wraplength=460).grid(
            row=5, column=0, columnspan=3, sticky="w", pady=(4, 0))

        box = ttk.LabelFrame(frm, text="Manual alternative: Fusion blur by corners (not the template)", padding=8)
        box.grid(row=9, column=0, columnspan=4, sticky="ew", pady=8)
        self.corner = {}
        for i, (c, label) in enumerate(zip(CORNERS, ["Top left", "Top right", "Bottom left", "Bottom right"])):
            self.corner[c] = tk.BooleanVar(value=c in self.cfg["corners"])
            ttk.Checkbutton(box, text=label, variable=self.corner[c]).grid(row=i // 2, column=i % 2, sticky="w", padx=6)

        self.vars = {}
        for i, (key, label, lo, hi) in enumerate(NUMBERS):
            r, c = 10 + i // 2, (i % 2) * 2
            ttk.Label(frm, text=label).grid(row=r, column=c, sticky="w", pady=3, padx=(0, 6))
            self.vars[key] = tk.StringVar(value="%g" % self.cfg[key])
            ttk.Spinbox(frm, from_=lo, to=hi, increment=0.5 if hi <= 50 else 1, textvariable=self.vars[key],
                        width=7).grid(row=r, column=c + 1, sticky="w", padx=(0, 16))

        self.keep = tk.BooleanVar(value=False)
        if self.ctx.get("kind") in ("Source", "Episode"):
            ttk.Checkbutton(frm, text=f"Keep these values for this {self.ctx['kind'].lower()}",
                            variable=self.keep).grid(row=15, column=0, columnspan=4, sticky="w", pady=(6, 0))
        btns = ttk.Frame(frm)
        btns.grid(row=16, column=0, columnspan=4, sticky="e", pady=(10, 0))
        ttk.Button(btns, text="Cancel", command=self.cancel).pack(side="right", padx=(6, 0))
        ttk.Button(btns, text="Remove Fusion blur", command=lambda: self.send("remove")).pack(side="right", padx=(6, 0))
        ttk.Button(btns, text="Apply Fusion corners", command=lambda: self.send("apply")).pack(side="right")
        self.bind("<Escape>", lambda e: self.cancel())
        core.bring_to_front(self)

    def collect(self):
        cfg = {"corners": [c for c in CORNERS if self.corner[c].get()]}
        for key, label, lo, hi in NUMBERS:
            v = float(self.vars[key].get().replace(",", "."))
            if not lo <= v <= hi:
                raise ValueError(f"{label}: {lo}..{hi}")
            cfg[key] = v
        if not cfg["corners"]:
            raise ValueError("Choose at least one corner.")
        return cfg

    def send(self, mode):
        try:
            cfg = self.collect()
        except ValueError as e:
            return messagebox.showerror(TITLE, str(e), parent=self)
        core.save_plugin_config(PLUGIN, dict(self.cfg, **cfg))
        if self.keep.get():
            level = core.item_file(self.ctx["folder"])
            for k, v in cfg.items():
                core.save_override(self.ctx, level, [PLUGIN, k], v)
        self.answered = True
        core.answer(self.req_id, {"m": mode, "s": style_string(cfg)})
        self.destroy()

    def show_info(self):
        name = self.tpl.get()
        info = template_info(name) if name else {}
        self.info.configure(text=(f"from '{info.get('Project', '?')}', saved {info.get('Saved', '?')[:16]}" if name
                                  else "No template yet - make the blur on the Color page and save it below."))

    def send_template(self, mode):
        values = {"m": mode}
        if mode == "tsave":  # the Lua script exports the DRX here; CBLUR_SAVED moves it to templates\<name>.drx
            name = clean_name(self.save_name.get())
            if not name:
                return messagebox.showerror(TITLE, "Enter a template name (e.g. TopRight).", parent=self)
            folder = os.path.join(templates_dir(), "incoming_" + self.req_id + "__" + name)
            os.makedirs(folder, exist_ok=True)
            values["f"] = folder
            core.save_plugin_config(PLUGIN, dict(self.cfg, template=name))
        else:
            name = self.tpl.get()
            if not name or not os.path.isfile(template_file(name)):
                return messagebox.showerror(TITLE, "Choose a template.", parent=self)
            values["d"] = template_file(name)
            core.save_plugin_config(PLUGIN, dict(self.cfg, template=name))
        self.answered = True
        core.answer(self.req_id, values)
        self.destroy()

    def cancel(self):
        if not self.answered:
            self.answered = True
            core.answer(self.req_id)
        self.destroy()


def handle(svc, kind, parts):
    # CBLUR_REQ id project timeline count | CBLUR_DONE id mode changed failed | CBLUR_SAVED id folder ok project timeline
    if kind == "CBLUR_REQ":
        count = int(parts[4]) if len(parts) > 4 and parts[4].isdigit() else 0
        BlurWindow(svc, parts[1], parts[2] if len(parts) > 2 else "", parts[3] if len(parts) > 3 else "", count)
    elif kind == "CBLUR_DONE" and len(parts) >= 5:
        core.log(f"CornerBlur {parts[2]}: {parts[3]} clip(s) changed, {parts[4]} failed")
    elif kind == "CBLUR_SAVED" and len(parts) >= 4:
        name = parts[3] == "1" and store_template(parts[2], parts[4] if len(parts) > 4 else "", parts[5] if len(parts) > 5 else "")
        core.log("CornerBlur template " + ("saved: " + template_file(name) if name else "not saved from " + parts[2]))
        svc.show_message(TITLE, (f"Blur template '{name}' saved:\n" + template_file(name)) if name else
                         "The template was not saved: Resolve did not export the grade (DRX). Open the clip on the "
                         "Color page and try again.", error=not name)
