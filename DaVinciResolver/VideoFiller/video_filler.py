# VideoFiller (PipelineService module). Fills the empty picture from the playhead with clips from
# Channels Project Folder\_Shared\Fillers on the VideoFillers track (Notion "Plugins" / "Workflow").
# The Lua script measures the gap: from the playhead to the next clip on a picture track (Source, SourceFragments,
# ReconstructedFragments, VideoFillers); with no picture clip after the playhead - to the end of the audio there.
# This window sets the piece length N (default 5 s) and which part of a filler is used (random / from the start),
# picks the fillers shuffled without repeats (and never the same one twice in a row) and answers with the plan.
import os, random
import tkinter as tk
from tkinter import messagebox, ttk

import pipeline_core as core

PREFIXES = ["VFILL"]
TITLE = "VideoFiller"
PLUGIN = "VideoFiller"
VIDEO_EXT = (".mp4", ".mov", ".mxf", ".mkv", ".avi", ".webm", ".m4v")
SEGMENTS = {"Random part": "random", "From the start": "start"}
DEFAULTS = {"clip_seconds": 5.0, "segment": "random"}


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


class FillerWindow(tk.Toplevel):
    def __init__(self, svc, req_id, project, timeline, fps, start, end, reason):
        super().__init__(svc.root)
        self.req_id, self.answered = req_id, False
        self.ctx = core.context(project, timeline)
        self.cfg = core.plugin_config(PLUGIN, DEFAULTS, self.ctx)
        self.fps, self.start, self.end = fps, start, end
        self.title("VideoFiller - " + project)
        self.protocol("WM_DELETE_WINDOW", self.cancel)
        frm = ttk.Frame(self, padding=12)
        frm.pack(fill="both", expand=True)
        till = "the next picture clip" if reason == "video" else "the end of the audio"
        ttk.Label(frm, text=f"Fill {tc(start, fps)} - {tc(end, fps)}  ({(end - start) / fps:.1f} s, till {till})"
                  ).grid(row=0, column=0, columnspan=2, sticky="w")
        ttk.Label(frm, text="Fillers: " + fillers_dir(), foreground="#666").grid(row=1, column=0, columnspan=2, sticky="w")
        ttk.Label(frm, text="Clip length N (s)").grid(row=2, column=0, sticky="w", pady=(8, 4))
        self.seconds = tk.StringVar(value=str(self.cfg["clip_seconds"]))
        ttk.Spinbox(frm, from_=0.5, to=60, increment=0.5, textvariable=self.seconds, width=6).grid(
            row=2, column=1, sticky="w", pady=(8, 4))
        ttk.Label(frm, text="Part of a filler").grid(row=3, column=0, sticky="w", pady=4)
        self.segment = tk.StringVar(value=next((k for k, v in SEGMENTS.items() if v == self.cfg["segment"]), "Random part"))
        ttk.Combobox(frm, textvariable=self.segment, values=list(SEGMENTS), state="readonly", width=16).grid(
            row=3, column=1, sticky="w", pady=4)
        btns = ttk.Frame(frm)
        btns.grid(row=4, column=0, columnspan=2, sticky="e", pady=(10, 0))
        ttk.Button(btns, text="Cancel", command=self.cancel).pack(side="right", padx=(6, 0))
        ttk.Button(btns, text="Fill", command=self.ok).pack(side="right")
        self.bind("<Return>", lambda e: self.ok())
        self.bind("<Escape>", lambda e: self.cancel())
        core.bring_to_front(self)

    def ok(self):
        try:
            sec = float(self.seconds.get().replace(",", "."))
            if sec <= 0:
                raise ValueError
        except ValueError:
            return messagebox.showerror(TITLE, "Clip length must be a positive number of seconds.", parent=self)
        segment = SEGMENTS.get(self.segment.get(), "random")
        fillers = list_fillers()
        if not fillers:
            return messagebox.showerror(TITLE, "No video files in\n" + fillers_dir(), parent=self)
        core.save_plugin_config(PLUGIN, {"clip_seconds": sec, "segment": segment})
        rows = plan(fillers, self.start, self.end, self.fps, sec, segment)
        self.answered = True
        core.answer(self.req_id, {"k": core.records(rows)})
        self.destroy()

    def cancel(self):
        if not self.answered:
            self.answered = True
            core.answer(self.req_id)
        self.destroy()


def handle(svc, kind, parts):
    # VFILL_REQ id project timeline fps start end reason(video|audio)
    if kind == "VFILL_REQ" and len(parts) >= 8:
        FillerWindow(svc, parts[1], parts[2], parts[3], float(parts[4]), int(parts[5]), int(parts[6]), parts[7])
