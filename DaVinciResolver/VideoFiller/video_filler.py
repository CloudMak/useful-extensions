# VideoFiller (PipelineService module). Fills the empty picture from the playhead with clips from
# Channels Project Folder\_Shared\Fillers on the VideoFillers track (Notion "Plugins" / "Workflow").
# The Lua script measures the gap: from the playhead to the next clip on a picture track (Source, SourceFragments,
# ReconstructedFragments, VideoFillers); with no picture clip after the playhead - to the end of the audio there.
# This window sets the piece length N (default 5 s) and which part of a filler is used (random / from the start),
# picks the fillers shuffled without repeats (and never the same one twice in a row) and answers with the plan.
# Mode "Stock by subtitles" (only when the period has subtitles): associative photos / videos from Pixabay or Pexels
# (chosen in the window, a key per provider) picked by the subtitle lines (pexels_filler.py). The period is always the gap found by the Lua script (not editable).
import os, random, threading
import tkinter as tk
from tkinter import messagebox, ttk

import pipeline_core as core
import pexels_filler
import fill_report

PREFIXES = ["VFILL"]
TITLE = "VideoFiller"
PLUGIN = "VideoFiller"
VIDEO_EXT = (".mp4", ".mov", ".mxf", ".mkv", ".avi", ".webm", ".m4v")
SEGMENTS = {"Random part": "random", "From the start": "start"}
DEFAULTS = {"clip_seconds": 5.0, "segment": "random", "mode": "fillers",
            "pexels_photos": True, "pexels_videos": True, "pexels_api_key": "",
            "stock_provider": "pixabay", "pixabay_api_key": "", "stock_orientation": "vertical",
            "photo_motion": "zoom_in", "skip_used_in_channel": True, "style_hint": "", "assoc_context": "",
            "vision_check": True, "fallback_mode": "fillers", "stop_words": pexels_filler.DEFAULT_STOP_WORDS, "pixabay_people_only": False}
FALLBACKS_BY_ID = {"fillers": "Video from _Shared/Fillers",
                   "previous": "Previous phrase's association, then _Shared/Fillers"}
FALLBACK_LABELS = list(FALLBACKS_BY_ID.values())
MODES = {"Shared fillers": "fillers", "Stock by subtitles (associations)": "pexels"}


def fillers_dir():
    return os.path.join(core.channels_root(), "_Shared", "Fillers")


def duration(path):
    probe = core.find_ffmpeg("ffprobe")
    if not probe:
        raise RuntimeError("ffprobe not found (winget install Gyan.FFmpeg)")
    r = core.run_hidden([probe, "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0", path],
                        capture_output=True, text=True)
    try:
        return float(r.stdout.strip())
    except ValueError:
        return 0.0


def list_fillers():
    d = fillers_dir()
    files = sorted(os.path.join(d, f) for f in os.listdir(d) if f.lower().endswith(VIDEO_EXT)) if os.path.isdir(d) else []
    out = []
    for f in files:
        dur = duration(f)
        if dur > 0.2:
            out.append((f, dur))
    return out


def plan(fillers, start, end, fps, piece_sec, segment, rng=random):
    """[(path, source_start_sec, record_frame, frames)] covering [start, end) with pieces of piece_sec.
    Fillers are shuffled and used once each before any repeats; the same file never twice in a row."""
    piece = max(1, int(round(piece_sec * fps)))
    rows, pos, bag, last = [], start, [], None
    while pos < end:
        if not bag:
            bag = fillers[:]
            rng.shuffle(bag)
            if len(bag) > 1 and bag[0][0] == last:
                bag.append(bag.pop(0))
        path, dur = bag.pop(0)
        dur = max(dur - pexels_filler.END_MARGIN, 1.0 / fps)   # never past the real end of the file
        frames = min(piece, end - pos, max(1, int(dur * fps)))
        length = frames / fps
        src = rng.uniform(0, max(dur - length, 0)) if segment == "random" else 0.0
        rows.append((path, "%.4f" % src, pos, frames))
        pos += frames
        last = path
    return rows


def tc(frame, fps):
    s = int(frame // fps)
    return "%02d:%02d:%02d:%02d" % (s // 3600, s // 60 % 60, s % 60, int(frame % fps))


def parse_cues(text):
    """'start,end,enc_text;...' (timeline frames) from the Lua script -> [(s, e, text)]."""
    out = []
    for rec in (text or "").split(";"):
        f = rec.split(",")
        if len(f) >= 3 and f[0].strip():
            t = core.decode(f[2]).strip()
            if t:
                out.append((int(float(f[0])), int(float(f[1])), t))
    return sorted(out)


class FillerWindow(tk.Toplevel):
    def __init__(self, svc, req_id, project, timeline, fps, start, end, reason, hole=None, cues=(), size=(1080, 1920)):
        super().__init__(svc.root)
        self.svc, self.req_id, self.answered = svc, req_id, False
        self.ctx = core.context(project, timeline)
        self.cfg = core.plugin_config(PLUGIN, DEFAULTS, self.ctx)
        self.fps, self.start, self.end, self.hole, self.cues, self.size = fps, start, end, hole, list(cues), size
        self.title("VideoFiller - " + project)
        self.protocol("WM_DELETE_WINDOW", self.cancel)
        frm = ttk.Frame(self, padding=12)
        frm.pack(fill="both", expand=True)
        frm.columnconfigure(1, weight=1)
        till = "the next picture clip" if reason == "video" else "the end of the audio"
        ttk.Label(frm, text=f"Fill {tc(start, fps)} - {tc(end, fps)}  ({(end - start) / fps:.1f} s, till {till})"
                  ).grid(row=0, column=0, columnspan=2, sticky="w")

        ttk.Label(frm, text="Mode").grid(row=2, column=0, sticky="nw", pady=4)
        modes = ttk.Frame(frm)
        modes.grid(row=2, column=1, sticky="w", pady=4)
        self.mode = tk.StringVar(value=self.cfg["mode"] if self.cues else "fillers")
        ttk.Radiobutton(modes, text="Shared fillers  (" + fillers_dir() + ")", variable=self.mode, value="fillers",
                        command=self.sync).pack(anchor="w")
        self.pexels_rb = ttk.Radiobutton(modes, text="Stock photos / videos by subtitles (associations)", variable=self.mode,
                                         value="pexels", command=self.sync)
        self.pexels_rb.pack(anchor="w")
        self.sub_info = ttk.Label(modes, foreground="#666")
        self.sub_info.pack(anchor="w")

        ttk.Label(frm, text="Clip length N (s)").grid(row=3, column=0, sticky="w", pady=4)
        self.seconds = tk.StringVar(value=str(self.cfg["clip_seconds"]))
        ttk.Spinbox(frm, from_=0.5, to=60, increment=0.5, textvariable=self.seconds, width=6).grid(
            row=3, column=1, sticky="w", pady=4)
        ttk.Label(frm, text="Part of a video").grid(row=4, column=0, sticky="w", pady=4)
        self.segment = tk.StringVar(value=next((k for k, v in SEGMENTS.items() if v == self.cfg["segment"]), "Random part"))
        ttk.Combobox(frm, textvariable=self.segment, values=list(SEGMENTS), state="readonly", width=16).grid(
            row=4, column=1, sticky="w", pady=4)

        self.px = ttk.LabelFrame(frm, text="Stock photos / videos", padding=8)
        self.px.grid(row=5, column=0, columnspan=2, sticky="ew", pady=(6, 0))
        self.px.columnconfigure(1, weight=1)
        self.photos = tk.BooleanVar(value=bool(self.cfg["pexels_photos"]))
        self.videos = tk.BooleanVar(value=bool(self.cfg["pexels_videos"]))
        ttk.Checkbutton(self.px, text="Photos", variable=self.photos).grid(row=0, column=0, sticky="w")
        ttk.Checkbutton(self.px, text="Videos", variable=self.videos).grid(row=0, column=1, sticky="w")
        ttk.Label(self.px, text="Source").grid(row=1, column=0, sticky="w", pady=(6, 0))
        names = pexels_filler.PROVIDERS
        self.provider = tk.StringVar(value=names.get(self.cfg["stock_provider"], "Pixabay"))
        cb = ttk.Combobox(self.px, textvariable=self.provider, values=list(names.values()), state="readonly", width=12)
        cb.grid(row=1, column=1, sticky="w", pady=(6, 0))
        cb.bind("<<ComboboxSelected>>", lambda e: self.provider_changed())
        self.keys = {p: self.cfg.get(p + "_api_key", "") for p in names}
        ttk.Label(self.px, text="Orientation").grid(row=0, column=2, sticky="e", padx=(12, 4))
        self.orientation = tk.StringVar(value=pexels_filler.ORIENTATIONS.get(self.cfg["stock_orientation"], "Vertical"))
        ttk.Combobox(self.px, textvariable=self.orientation, values=list(pexels_filler.ORIENTATIONS.values()),
                     state="readonly", width=11).grid(row=0, column=3, sticky="w")
        self.key_label = ttk.Label(self.px, text="API key")
        self.key_label.grid(row=2, column=0, sticky="w", pady=(6, 0))
        self.key = tk.StringVar(value=self.keys.get(self.provider_id(), ""))
        ttk.Entry(self.px, textvariable=self.key, show="•", width=50).grid(row=2, column=1, columnspan=3, sticky="ew", pady=(6, 0))
        self.key_hint = ttk.Label(self.px, foreground="#666")
        self.key_hint.grid(row=3, column=1, sticky="w")
        ttk.Label(self.px, text="Photo motion").grid(row=4, column=0, sticky="w", pady=(6, 0))
        self.motion = tk.StringVar(value=pexels_filler.MOTIONS.get(self.cfg["photo_motion"], "Zoom in"))
        ttk.Combobox(self.px, textvariable=self.motion, values=list(pexels_filler.MOTIONS.values()), state="readonly",
                     width=12).grid(row=4, column=1, sticky="w", pady=(6, 0))
        ttk.Label(self.px, text="Style hint").grid(row=5, column=0, sticky="w", pady=(6, 0))
        self.style = tk.StringVar(value=self.cfg["style_hint"])
        ttk.Entry(self.px, textvariable=self.style, width=50).grid(row=5, column=1, columnspan=3, sticky="ew", pady=(6, 0))
        ttk.Label(self.px, text="added to every search, e.g. dark moody, warm office, cinematic",
                  foreground="#666").grid(row=6, column=1, columnspan=3, sticky="w")
        ttk.Label(self.px, text="Association\ncontext").grid(row=7, column=0, sticky="nw", pady=(6, 0))
        self.context = tk.Text(self.px, width=50, height=3, wrap="word", undo=True)
        self.context.insert("1.0", self.cfg["assoc_context"])
        self.context.grid(row=7, column=1, columnspan=3, sticky="ew", pady=(6, 0))
        ttk.Label(self.px, text="only for the AI that picks the scenes (not added to the search), e.g. "
                                "'manipulation at women's self-development trainings; secular scenes only'",
                  foreground="#666", wraplength=420, justify="left").grid(row=8, column=1, columnspan=3, sticky="w")
        ttk.Label(self.px, text="Exclude tags").grid(row=11, column=0, sticky="nw", pady=(6, 0))
        self.stop = tk.Text(self.px, width=50, height=2, wrap="word", undo=True)
        self.stop.insert("1.0", self.cfg["stop_words"])
        self.stop.grid(row=11, column=1, columnspan=3, sticky="ew", pady=(6, 0))
        ttk.Label(self.px, text="comma separated; a photo / video whose tags have one of them is never used",
                  foreground="#666").grid(row=12, column=1, columnspan=3, sticky="w")
        self.vision = tk.BooleanVar(value=bool(self.cfg["vision_check"]))
        ttk.Checkbutton(self.px, text="AI checks the pictures (looks at the candidates' stills, ~1 cent per phrase)",
                        variable=self.vision).grid(row=13, column=0, columnspan=4, sticky="w", pady=(6, 0))
        ttk.Label(self.px, text="When nothing fits").grid(row=15, column=0, sticky="w", pady=(6, 0))
        self.fallback = tk.StringVar(value=FALLBACKS_BY_ID.get(self.cfg["fallback_mode"], FALLBACK_LABELS[0]))
        ttk.Combobox(self.px, textvariable=self.fallback, values=FALLBACK_LABELS, state="readonly", width=52).grid(
            row=15, column=1, columnspan=3, sticky="w", pady=(6, 0))
        ttk.Label(self.px, text="after 3 tries (3 pages of results) found nothing that fits the phrase",
                  foreground="#666").grid(row=16, column=1, columnspan=3, sticky="w")
        self.people = tk.BooleanVar(value=bool(self.cfg["pixabay_people_only"]))
        ttk.Checkbutton(self.px, text="Pixabay: only the People category", variable=self.people).grid(
            row=14, column=0, columnspan=4, sticky="w")
        self.skip = tk.BooleanVar(value=bool(self.cfg["skip_used_in_channel"]))
        ttk.Checkbutton(self.px, text="Skip stock already used in other episodes of the channel",
                        variable=self.skip).grid(row=9, column=0, columnspan=4, sticky="w", pady=(6, 0))
        ttk.Label(self.px, text="Files: " + os.path.join(pexels_filler.folder(self.ctx)), foreground="#666").grid(
            row=10, column=0, columnspan=4, sticky="w", pady=(4, 0))
        self.provider_changed(save=False)

        self.status = ttk.Label(frm, foreground="#666")
        self.status.grid(row=6, column=0, columnspan=2, sticky="w", pady=(6, 0))
        btns = ttk.Frame(frm)
        btns.grid(row=7, column=0, columnspan=2, sticky="e", pady=(10, 0))
        ttk.Button(btns, text="Cancel", command=self.cancel).pack(side="right", padx=(6, 0))
        self.go = ttk.Button(btns, text="Fill", command=self.ok)
        self.go.pack(side="right")
        ttk.Button(btns, text="Report", command=self.report).pack(side="right", padx=(0, 12))
        self.bind("<Return>", lambda e: self.ok())
        self.bind("<Escape>", lambda e: self.cancel())
        self.sync()
        core.bring_to_front(self)

    def fallback_id(self):
        return next((k for k, v in FALLBACKS_BY_ID.items() if v == self.fallback.get()), "fillers")

    def stop_text(self):
        return " ".join(self.stop.get("1.0", "end-1c").split())

    def episode_text(self, field):
        """Title / Description of the episode in the timeline's language (they tell the AI what the video is about)."""
        try:
            return core.settings(self.ctx).get(field + self.ctx.get("lang", "Ru"), "") or ""
        except Exception:
            return ""

    def context_text(self):
        return self.context.get("1.0", "end-1c").strip()

    def motion_id(self):
        return next((k for k, v in pexels_filler.MOTIONS.items() if v == self.motion.get()), "zoom_in")

    def orientation_id(self):
        return next((k for k, v in pexels_filler.ORIENTATIONS.items() if v == self.orientation.get()), "vertical")

    def provider_id(self):
        return next((k for k, v in pexels_filler.PROVIDERS.items() if v == self.provider.get()), "pixabay")

    def provider_changed(self, save=True):
        """Each provider keeps its own key: the field shows the key of the chosen one."""
        if save and getattr(self, "_shown", None):
            self.keys[self._shown] = self.key.get().strip()
        self._shown = self.provider_id()
        self.key.set(self.keys.get(self._shown, ""))
        self.key_label.config(text=pexels_filler.PROVIDERS[self._shown] + " API key")
        self.key_hint.config(text="free key: " + pexels_filler.KEY_PAGES[self._shown])

    def period(self):
        """The period = the gap found by the Lua script (from the playhead; not editable)."""
        return self.start, self.end

    def period_cues(self):
        p = self.period()
        return [c for c in self.cues if p and c[1] > p[0] and c[0] < p[1]] if p else []

    def sync(self):
        n = len(self.period_cues())
        self.pexels_rb.state(["!disabled"] if n else ["disabled"])
        if not n and self.mode.get() == "pexels":
            self.mode.set("fillers")
        self.sub_info.config(text="%d subtitle line(s) here" % n if n else
                             "no subtitles in this place - stock mode is off (run AutoSubtitles first)")
        state = "!disabled" if self.mode.get() == "pexels" else "disabled"
        for w in self.px.winfo_children():
            try:
                if isinstance(w, tk.Text):  # plain Tk widget: no ttk state()
                    w.configure(state="normal" if state == "!disabled" else "disabled")
                else:
                    w.state([state])
            except (tk.TclError, AttributeError):
                pass

    def ok(self):
        try:
            sec = float(self.seconds.get().replace(",", "."))
            if sec <= 0:
                raise ValueError
        except ValueError:
            return messagebox.showerror(TITLE, "Clip length must be a positive number of seconds.", parent=self)
        p = self.period()
        segment, mode = SEGMENTS.get(self.segment.get(), "random"), self.mode.get()
        kinds = [k for k, on in (("video", self.videos.get()), ("photo", self.photos.get())) if on]
        provider = self.provider_id()
        self.keys[provider] = self.key.get().strip()
        core.save_plugin_config(PLUGIN, {"clip_seconds": sec, "segment": segment, "mode": mode,
                                         "pexels_photos": self.photos.get(), "pexels_videos": self.videos.get(),
                                         "stock_provider": provider, "pexels_api_key": self.keys.get("pexels", ""),
                                         "pixabay_api_key": self.keys.get("pixabay", ""),
                                         "stock_orientation": self.orientation_id(), "photo_motion": self.motion_id(),
                                         "skip_used_in_channel": self.skip.get(), "style_hint": self.style.get().strip(),
                                         "assoc_context": self.context_text(), "vision_check": self.vision.get(),
                                         "stop_words": self.stop_text(), "pixabay_people_only": self.people.get(),
                                         "fallback_mode": self.fallback_id()})
        if mode == "fillers":
            fillers = list_fillers()
            if not fillers:
                return messagebox.showerror(TITLE, "No video files in\n" + fillers_dir(), parent=self)
            self.finish(plan(fillers, p[0], p[1], self.fps, sec, segment))
            return
        if not kinds:
            return messagebox.showerror(TITLE, "Tick photos and/or videos.", parent=self)
        if not self.key.get().strip():
            return messagebox.showerror(TITLE, "Paste the %s API key (free: %s)." % (
                pexels_filler.PROVIDERS[provider], pexels_filler.KEY_PAGES[provider]), parent=self)
        self.go.state(["disabled"])
        res = {}
        cues = self.period_cues()

        def work():
            try:
                rows, fill = pexels_filler.build(self.ctx, cues, p[0], p[1], self.fps, self.size[0], self.size[1], sec,
                                                 kinds, self.key.get().strip(), segment,
                                                 lambda t: self.svc.later(self.status.config, {"text": t}),
                                                 provider=provider, orientation=self.orientation_id(),
                                                 motion=self.motion_id(), style=self.style.get().strip(),
                                                 skip_channel=self.skip.get(), context=self.context_text(),
                                                 title=self.episode_text("Title"),
                                                 description=self.episode_text("Description"),
                                                 stop_words=self.stop_text(), people_only=self.people.get(),
                                                 vision=self.vision.get(), fallback_mode=self.fallback_id())
                if self.hole and self.ctx.get("timeline"):
                    pexels_filler.record_fill(self.ctx, self.ctx["timeline"], fill, *self.hole)
                res["rows"] = rows
            except Exception as e:
                core.log_error("stock fill")
                res["error"] = str(e)

        def wait():
            if not res:
                return self.after(300, wait)
            if "error" in res:
                self.go.state(["!disabled"])
                self.status.config(text="")
                return messagebox.showerror(TITLE, res["error"][:800], parent=self)
            self.finish([r + (pexels_filler.FOLDER,) for r in res["rows"]])

        threading.Thread(target=work, daemon=True).start()
        wait()

    def report(self):
        """HTML report of how the stock content of this timeline was picked (subtitle line -> association -> clips)."""
        timeline = self.ctx.get("timeline") or ""
        self.status.config(text="Making the report...")
        res = {}

        def work():
            try:
                res["path"] = fill_report.make_report(self.ctx, timeline)
            except Exception as e:
                core.log_error("fill report")
                res["error"] = str(e)

        def wait():
            if not res:
                return self.after(300, wait)
            self.status.config(text="")
            if "error" in res:
                return messagebox.showerror(TITLE, res["error"][:800], parent=self)
            if not res["path"]:
                return messagebox.showinfo(TITLE, "No stock photos / videos were placed on %s yet." % timeline, parent=self)
            self.status.config(text="Report: " + res["path"])
            fill_report.open_file(res["path"])

        threading.Thread(target=work, daemon=True).start()
        wait()

    def finish(self, rows):
        self.answered = True
        core.answer(self.req_id, {"k": core.records(rows)})
        self.destroy()

    def cancel(self):
        if not self.answered:
            self.answered = True
            core.answer(self.req_id)
        self.destroy()


def handle(svc, kind, parts):
    # VFILL_REQ id project timeline fps start end reason(video|audio) [hole hole_start hole_end width height cues]
    if kind == "VFILL_REQ" and len(parts) >= 8:
        hole, size, cues = None, (1080, 1920), []
        if len(parts) >= 14:
            if int(parts[8]) >= 0:
                hole = (int(parts[8]), int(parts[9]), int(parts[10]))
            size = (int(float(parts[11])), int(float(parts[12])))
            cues = parse_cues(parts[13])
        FillerWindow(svc, parts[1], parts[2], parts[3], float(parts[4]), int(parts[5]), int(parts[6]), parts[7],
                     hole, cues, size)
