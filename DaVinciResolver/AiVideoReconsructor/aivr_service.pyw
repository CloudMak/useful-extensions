# AiVideoReconstructor for DaVinci Resolve - background helper (pythonw, autostarts with Windows).
# The free Resolve's Lua has no file I/O, processes or HTTP, so "AiVideoReconstructor.lua" writes an
# AIVR_REQ line (selected clips) into Resolve's log; this helper tails the log, opens the window, runs the
# steps from ai_reconstructor.py and answers with tiny marker WAVs in the queue whose names carry the
# placement plan (read by Lua with MediaStorage:GetFileList).
import ctypes, datetime, glob, os, sys, threading, time, traceback, wave
import tkinter as tk
from tkinter import ttk, messagebox

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import ai_reconstructor as core  # noqa: E402

APP_DIR = core.APP_DIR
QUEUE = os.path.join(APP_DIR, "queue")
LOG = os.path.join(APP_DIR, "service.log")
RESOLVE_LOG = os.path.join(os.environ.get("APPDATA", ""), "Blackmagic Design", "DaVinci Resolve", "Support", "logs", "ResolveDebug.txt")
CHUNK = 150
SAFE = set(b"ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789 ._()-")
NEW_RUN = "New run (from the selected clips)"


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


def encode(s):
    return "".join(chr(b) if b in SAFE else "%%%02X" % b for b in s.encode("utf-8"))


def decode(s):
    import urllib.parse
    return urllib.parse.unquote(s)


def write_marker(name):
    """Tiny silent WAV in the queue: only its name matters (GetFileList lists media files only)."""
    os.makedirs(QUEUE, exist_ok=True)
    tmp = os.path.join(QUEUE, f"tmp_{os.getpid()}_{time.time_ns()}")
    with wave.open(tmp, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(8000)
        w.writeframes(b"\x00\x00" * 80)
    os.replace(tmp, os.path.join(QUEUE, name))


def send_answer(req_id, plan=None):
    """res_<id>_aNNNN_<chunk>.wav carries: base\x1etrack\x1esrt\x1fframe\x1emax\x1epath\x1etext\x1f..., then res_<id>_end.
    srt = verbatim subtitles to put on the subtitle track (may be empty); items = videos to place (may be none)."""
    if plan and (plan["items"] or plan.get("srt")):
        base = plan["base_record_frame"]
        recs = [f"{-1 if base is None else int(base)}\x1e{int(plan['track'])}\x1e{plan.get('srt') or ''}"]
        for it in plan["items"]:
            recs.append(f"{it['offset']}\x1e{it['max_frames']}\x1e{it['path']}\x1e{it['text'][:300]}")
        enc = encode("\x1f".join(recs))
        for n in range(0, len(enc), CHUNK):
            write_marker(f"res_{req_id}_a{n // CHUNK:04d}_{enc[n:n + CHUNK]}.wav")
        write_marker(f"res_{req_id}_end.wav")
    else:
        write_marker(f"res_{req_id}_cancel.wav")


def bring_to_front(win):
    win.deiconify()
    win.lift()
    win.attributes("-topmost", True)
    try:
        user32 = ctypes.windll.user32
        user32.keybd_event(0x12, 0, 0, 0)
        user32.keybd_event(0x12, 0, 2, 0)
        user32.SetForegroundWindow(int(win.wm_frame(), 16))
    except Exception:
        pass
    win.focus_force()
    win.after(400, lambda: win.attributes("-topmost", False))


def parse_pairs(text):
    out = {}
    for line in text.splitlines():
        if "=" in line:
            k, v = line.rsplit("=", 1)
            if k.strip():
                out[k.strip()] = v.strip()
    return out


class SettingsDialog(tk.Toplevel):
    FIELDS = [("openai_api_key", "OpenAI API key", True), ("openai_model", "OpenAI model", False), ("image_model", "OpenAI image model (AI actor)", False),
              ("heygen_api_key", "HeyGen API key", True), ("resolution", "HeyGen resolution (720p/1080p/4k)", False),
              ("whisper_model", "Whisper model (tiny..large-v3)", False), ("language", "Speech language (ru, en, auto)", False),
              ("voice_speed", "Voice speed 0.5-1.5 (empty = from tempo)", False),
              ("voice_model", "Emotional voice model (heygen-voice-1...)", False),
              ("min_scene_seconds", "Scene min seconds", False), ("max_scene_seconds", "Scene max seconds", False),
              ("output_root", "Output root (<root>\\Projects\\<project>)", False)]
    # right column: verbatim subtitles and delivery analysis
    VERBATIM = [("verbatim_model", "Whisper model", str), ("verbatim_pause", "Pause \u2026 (s)", float),
                ("verbatim_stutter_gap", "Stutter gap (s)", float), ("verbatim_rise", "RISE: F0 ratio \u2265", float),
                ("verbatim_fall", "FALL: F0 ratio \u2264", float), ("verbatim_rise_mark", "Rise mark (\u2197 or \u2191)", str),
                ("verbatim_fall_mark", "Fall mark (\u2198 or \u2193)", str), ("verbatim_stress_db", "STRESS_DB: louder by (dB)", float),
                ("verbatim_accent_st", "Stress: F0 peak above (semitones)", float), ("verbatim_fast_sps", "Fast: syllables/s \u2265", float),
                ("verbatim_slow_sps", "Slow: syllables/s \u2264", float), ("verbatim_monotone_st", "Monotone: pitch range \u2264 (st)", float),
                ("verbatim_lively_st", "Lively: pitch range \u2265 (st)", float), ("verbatim_stretch", "Stretched word: \u00d7 usual length", float),
                ("verbatim_fade_db", "Fading end: quieter by (dB)", float), ("verbatim_breathy_hnr", "Whisper: HNR below (dB)", float),
                ("verbatim_tense_jitter", "Tense: jitter above", float), ("verbatim_tense_shimmer", "Tense: shimmer above", float),
                ("verbatim_event_threshold", "Laugh/sigh detection threshold", float), ("verbatim_events_model", "Sounds model", str),
                ("verbatim_emotion_model", "Emotion model (auto = by language)", str), ("verbatim_reference_sps", "Tempo for voice speed 1.0 (syl/s)", float),
                ("verbatim_max_chars", "Max chars per line", int), ("verbatim_max_seconds", "Max seconds per line", float)]
    FLAGS = [("verbatim", "Verbatim subtitles (fillers, stutters, pauses, \u2197/\u2198, STRESS)"),
             ("verbatim_events", "Detect laughter, sighs, coughs, whispering"),
             ("verbatim_emotion", "Recognize the emotion of every line"),
             ("verbatim_tags_in_srt", "Delivery tags as a 2nd subtitle line [\u0431\u044b\u0441\u0442\u0440\u043e \u00b7 \u0436\u0438\u0432\u043e]"),
             ("verbatim_follow_tempo", "HeyGen voice speed from the speaker's tempo"),
             ("keep_pauses", "Keep pauses in the AI video (off = one continuous take)"),
             ("emotional_voice", "Emotional voice: HeyGen Voice with audio tags ([excited], [laughs], [whispers]...)")]

    def __init__(self, master, cfg):
        super().__init__(master)
        self.cfg, self.saved, self.entries, self.flags = cfg, False, {}, {}
        self.title("AiVideoReconstructor - Settings")
        self.transient(master)
        self.resizable(False, False)
        pad = {"padx": 8, "pady": 2}
        left = ttk.Frame(self)
        left.grid(row=0, column=0, sticky="n", padx=(4, 12), pady=4)
        right = ttk.LabelFrame(self, text="Verbatim subtitles and delivery analysis")
        right.grid(row=0, column=1, sticky="n", padx=(0, 4), pady=4)
        r = 0
        for key, label, secret in self.FIELDS:
            ttk.Label(left, text=label).grid(row=r, column=0, sticky="w", **pad)
            e = ttk.Entry(left, width=52, show="\u2022" if secret else "")
            e.insert(0, str(cfg[key]))
            e.grid(row=r, column=1, **pad)
            self.entries[key] = e
            r += 1
        ttk.Label(left, text="HeyGen access").grid(row=r, column=0, sticky="w", **pad)
        acc = ttk.Frame(left)
        acc.grid(row=r, column=1, sticky="w", **pad)
        self.access = ttk.Combobox(acc, state="readonly", width=30, values=list(core.HEYGEN_ACCESS))
        mode = cfg.get("heygen_access", "api_key")
        self.access.set(next(k for k, v in core.HEYGEN_ACCESS.items() if v == mode))
        self.access.pack(side="left")
        self.access.bind("<<ComboboxSelected>>", lambda e: self.show_account())
        ttk.Button(acc, text="Sign in to HeyGen", command=self.sign_in).pack(side="left", padx=(8, 0))
        ttk.Button(acc, text="Sign out", command=self.sign_out).pack(side="left", padx=(4, 0))
        r += 1
        self.account = ttk.Label(left, text="", foreground="#666", wraplength=420)
        self.account.grid(row=r, column=1, sticky="w", padx=8)
        r += 1
        self.reuse = tk.BooleanVar(value=bool(cfg.get("reuse_actor", True)))
        ttk.Checkbutton(left, text="Reuse the AI actor across runs (same prompts, format, frame)",
                        variable=self.reuse).grid(row=r, column=1, sticky="w", **pad)
        r += 1
        self.scene_bg = tk.BooleanVar(value=bool(cfg.get("scene_background", False)))
        ttk.Checkbutton(left, text="Your HeyGen avatar: replace its background with the Scene prompt (OpenAI image)",
                        variable=self.scene_bg).grid(row=r, column=1, sticky="w", **pad)
        r += 1
        self.lists = {}
        for key, label in (("avatars", "Avatars\n(Name = look id)"), ("voices", "Voices\n(Name = voice id,\nempty = avatar's)")):
            ttk.Label(left, text=label).grid(row=r, column=0, sticky="nw", **pad)
            t = tk.Text(left, width=52, height=6)
            t.insert("1.0", "\n".join(f"{n} = {i}" for n, i in cfg[key].items()))
            t.grid(row=r, column=1, **pad)
            self.lists[key] = t
            r += 1
        r = 0
        for key, label in self.FLAGS:
            v = tk.BooleanVar(value=bool(cfg[key]))
            ttk.Checkbutton(right, text=label, variable=v).grid(row=r, column=0, columnspan=2, sticky="w", **pad)
            self.flags[key] = v
            r += 1
        for key, label, _ in self.VERBATIM:
            ttk.Label(right, text=label).grid(row=r, column=0, sticky="w", **pad)
            e = ttk.Entry(right, width=30)
            e.insert(0, str(cfg[key]))
            e.grid(row=r, column=1, **pad)
            self.entries[key] = e
            r += 1
        b = ttk.Frame(self)
        b.grid(row=1, column=0, columnspan=2, sticky="e", padx=8, pady=6)
        ttk.Button(b, text="Save", command=self.save).pack(side="right", padx=4)
        ttk.Button(b, text="Cancel", command=self.destroy).pack(side="right")
        self.grab_set()
        self.show_account()

    def access_mode(self):
        return core.HEYGEN_ACCESS[self.access.get()]

    def show_account(self):
        """Who / what the plugin bills in the selected mode (checked in the background)."""
        mode = self.access_mode()
        test = dict(self.cfg, heygen_access=mode, heygen_api_key=self.entries["heygen_api_key"].get().strip())
        if not core.heygen_ready(test):
            self.account.config(text="Not signed in - click Sign in to HeyGen." if mode == "oauth" else "Enter the HeyGen API key.")
            return
        self.account.config(text="Checking...")

        def work():
            try:
                a = core.heygen_account(test)
                text = f"{a['name']} {a['email']} - {a['money']}"
            except Exception as e:
                text = f"Problem: {e}"[:200]
            self.after(0, lambda: self.winfo_exists() and self.account.config(text=text))
        threading.Thread(target=work, daemon=True).start()

    def sign_in(self):
        self.access.set(next(k for k, v in core.HEYGEN_ACCESS.items() if v == "oauth"))
        self.account.config(text="Opening HeyGen in your browser - click Allow there (waiting up to 5 min)...")

        def work():
            try:
                a = core.oauth_login(log=lambda m: None)
                text = f"Signed in: {a['name']} {a['email']} - {a['money']}"
            except Exception as e:
                text = f"Sign-in failed: {e}"[:200]
            self.after(0, lambda: self.winfo_exists() and self.account.config(text=text))
        threading.Thread(target=work, daemon=True).start()

    def sign_out(self):
        core.oauth_logout()
        self.show_account()

    def save(self):
        vals = {k: e.get().strip() for k, e in self.entries.items()}
        try:
            vals["min_scene_seconds"] = float(vals["min_scene_seconds"])
            vals["max_scene_seconds"] = float(vals["max_scene_seconds"])
            if vals["voice_speed"]:
                sp = float(vals["voice_speed"].replace(",", "."))
                if not 0.5 <= sp <= 1.5:
                    raise ValueError
                vals["voice_speed"] = str(sp)
        except ValueError:
            return messagebox.showerror("AiVideoReconstructor", "Scene seconds must be numbers; voice speed 0.5-1.5 or empty.", parent=self)
        for key, label, kind in self.VERBATIM:
            try:
                vals[key] = kind(vals[key])
            except ValueError:
                return messagebox.showerror("AiVideoReconstructor", f"{label}: must be a number.", parent=self)
        vals.update({k: v.get() for k, v in self.flags.items()})
        vals["reuse_actor"] = self.reuse.get()
        vals["heygen_access"] = self.access_mode()
        vals["scene_background"] = self.scene_bg.get()
        vals["avatars"] = parse_pairs(self.lists["avatars"].get("1.0", "end"))
        vals["voices"] = parse_pairs(self.lists["voices"].get("1.0", "end")) or {"Avatar default": ""}
        self.cfg.update(vals)
        core.save_config(self.cfg)
        self.saved = True
        self.destroy()


class JobWindow(tk.Toplevel):
    def __init__(self, master, req):
        super().__init__(master)
        self.req, self.cfg, self.answered = req, core.load_config(), False
        self.cancel_event, self.worker_thread = threading.Event(), None
        self.title(f"AiVideoReconstructor - {req['project']}")
        self.minsize(760, 680)
        self.protocol("WM_DELETE_WINDOW", self.close)
        pad = {"padx": 8, "pady": 4}

        top = ttk.Frame(self)
        top.pack(fill="x", **pad)
        n = len(req["clips"])
        sel = f"{n} selected clip(s), {sum(c['duration'] for c in req['clips']):.1f} s" if n else (req["clips_error"] or "no clips selected")
        ttk.Label(top, text=f"Timeline '{req['timeline']}'  •  {sel}").pack(side="left")
        ttk.Button(top, text="Settings", command=self.open_settings).pack(side="right")

        f = ttk.LabelFrame(self, text="Scenario")
        f.pack(fill="x", **pad)
        self.mode = tk.StringVar(value=self.cfg["mode"])
        ttk.Radiobutton(f, text="Keep original words", variable=self.mode, value="keep", command=self.sync).grid(row=0, column=0, sticky="w", padx=8)
        ttk.Radiobutton(f, text="Rewrite words", variable=self.mode, value="rewrite", command=self.sync).grid(row=0, column=1, sticky="w", padx=8)
        ttk.Radiobutton(f, text="Speech to speech (original voice -> avatar's voice)", variable=self.mode, value="sts",
                        command=self.sync).grid(row=0, column=2, sticky="w", padx=8)
        ttk.Label(f, text="Rewrite instructions").grid(row=1, column=0, sticky="w", padx=8, pady=4)
        self.instr = ttk.Entry(f, width=70)
        self.instr.insert(0, self.cfg["rewrite_instructions"])
        self.instr.grid(row=1, column=1, columnspan=3, sticky="we", padx=8, pady=4)

        f = ttk.LabelFrame(self, text="HeyGen video: actor and scene")
        f.pack(fill="x", **pad)
        f.columnconfigure(1, weight=1)
        row = ttk.Frame(f)
        row.grid(row=0, column=0, columnspan=2, sticky="we", padx=8, pady=3)
        ttk.Label(row, text="Format").pack(side="left")
        self.fmt = ttk.Combobox(row, values=core.FORMATS, width=20)
        self.fmt.set(self.cfg["format"])
        self.fmt.pack(side="left", padx=(4, 12))
        ttk.Label(row, text="Frame").pack(side="left")
        self.orient = ttk.Combobox(row, values=core.ORIENTATIONS, state="readonly", width=16)
        self.orient.set(self.cfg["orientation"] if self.cfg["orientation"] in core.ORIENTATIONS else core.ORIENTATIONS[0])
        self.orient.pack(side="left", padx=(4, 12))
        ttk.Label(row, text="Engine").pack(side="left")
        self.engine = ttk.Combobox(row, values=list(core.ENGINES), state="readonly", width=10)
        self.engine.set(self.cfg["engine"] if self.cfg["engine"] in core.ENGINES else "Avatar IV")
        self.engine.pack(side="left", padx=4)
        self.engine.bind("<<ComboboxSelected>>", lambda e: self.sync())
        ttk.Label(f, text="Actor prompt").grid(row=1, column=0, sticky="nw", padx=8, pady=3)
        self.actor = tk.Text(f, height=2, wrap="word", font=("Segoe UI", 9))
        self.actor.insert("1.0", self.cfg["actor_prompt"])
        self.actor.grid(row=1, column=1, sticky="we", padx=8, pady=3)
        ttk.Label(f, text="Scene prompt").grid(row=2, column=0, sticky="nw", padx=8, pady=3)
        self.scene = tk.Text(f, height=2, wrap="word", font=("Segoe UI", 9))
        self.scene.insert("1.0", self.cfg["scene_prompt"])
        self.scene.grid(row=2, column=1, sticky="we", padx=8, pady=3)
        row = ttk.Frame(f)
        row.grid(row=3, column=0, columnspan=2, sticky="we", padx=8, pady=3)
        ttk.Label(row, text="Avatar").pack(side="left")
        self.avatar = ttk.Combobox(row, state="readonly", width=30)
        self.avatar.pack(side="left", padx=(4, 12))
        self.avatar.bind("<<ComboboxSelected>>", lambda e: self.sync())
        ttk.Label(row, text="Voice").pack(side="left")
        self.voice = ttk.Combobox(row, state="readonly", width=30)
        self.voice.pack(side="left", padx=4)
        ttk.Button(row, text="Load from HeyGen", command=self.load_heygen).pack(side="right")
        self.hint = ttk.Label(f, text="", foreground="#777")
        self.hint.grid(row=4, column=0, columnspan=2, sticky="w", padx=8)

        f = ttk.LabelFrame(self, text="Steps")
        f.pack(fill="x", **pad)
        ttk.Label(f, text="Run").grid(row=0, column=0, sticky="w", padx=8)
        self.runs = core.list_runs(self.cfg, req["project"])
        self.run = ttk.Combobox(f, state="readonly", width=70, values=[NEW_RUN] + [os.path.basename(r) for r in self.runs])
        self.run.current(0)
        self.run.grid(row=0, column=1, columnspan=2, sticky="we", padx=8, pady=3)
        self.run.bind("<<ComboboxSelected>>", lambda e: self.pick_run())
        ttk.Button(f, text="Open folder", command=self.open_folder).grid(row=0, column=3, padx=8)
        ttk.Label(f, text="Start from").grid(row=1, column=0, sticky="w", padx=8)
        self.step = ttk.Combobox(f, state="readonly", width=30, values=core.STEPS)
        self.step.current(0)
        self.step.grid(row=1, column=1, sticky="w", padx=8, pady=3)
        self.step.bind("<<ComboboxSelected>>", lambda e: self.sync())
        self.only = tk.BooleanVar(value=False)
        ttk.Checkbutton(f, text="Only this step (test it alone)", variable=self.only).grid(row=1, column=2, sticky="w", padx=8)
        self.verbatim = tk.BooleanVar(value=bool(self.cfg["verbatim"]))
        ttk.Checkbutton(f, text="Verbatim subtitles (fillers, stutters, pauses, \u2197/\u2198, STRESS)",
                        variable=self.verbatim).grid(row=2, column=1, columnspan=2, sticky="w", padx=8, pady=3)
        self.test_vb = ttk.Button(f, text="Test verbatim subtitles", command=self.test_verbatim)
        self.test_vb.grid(row=2, column=3, padx=8)

        self.out = tk.Text(self, height=12, wrap="word", font=("Consolas", 9), state="disabled")
        self.out.pack(fill="both", expand=True, **pad)

        bottom = ttk.Frame(self)
        bottom.pack(fill="x", **pad)
        self.status = ttk.Label(bottom, text="", foreground="#666")
        self.status.pack(side="left", fill="x", expand=True)
        self.go = ttk.Button(bottom, text="Start", command=self.start)
        self.go.pack(side="right")
        ttk.Button(bottom, text="Save", command=self.save).pack(side="right", padx=(6, 0))
        self.stop = ttk.Button(bottom, text="Close", command=self.close)
        self.stop.pack(side="right", padx=6)
        self.refresh_lists()
        self.sync()
        bring_to_front(self)
        if not (self.cfg["openai_api_key"] and core.heygen_ready(self.cfg)):
            self.after(300, self.open_settings)

    # ----- ui helpers -----
    def say(self, text):
        def put():
            self.out.configure(state="normal")
            self.out.insert("end", f"{datetime.datetime.now():%H:%M:%S}  {text}\n")
            self.out.see("end")
            self.out.configure(state="disabled")
            self.status.config(text=text[:110])
        self.after(0, put)

    def sync(self):
        self.instr.state(["!disabled"] if self.mode.get() == "rewrite" else ["disabled"])
        iii = self.engine.get() == "Avatar III"
        billing = "  |  Billing: " + ("web plan credits" if core.oauth_mode(self.cfg) else "API wallet (USD)")
        if self.avatar.get() == core.AI_ACTOR:
            self.hint.config(text=("AI actor + Avatar III (cheaper): actor image -> HeyGen photo avatar, talks without gestures/mimics."
                             if iii else "AI actor + Avatar IV: actor image animated with the scenario's gestures and mimics.") + billing)
        else:
            self.hint.config(text=("Avatar III: no gestures/mimics (HeyGen ignores them). Avatar IV: gestures and mimics from the scenario."
                             if self.engine.get() == "Avatar III" else "Avatar IV: gestures and mimics from the scenario. Your avatar keeps its own background.") + billing)

    def refresh_lists(self):
        for box, key, cur in ((self.avatar, "avatars", "avatar"), (self.voice, "voices", "voice")):
            names = ([core.AI_ACTOR] if key == "avatars" else []) + list(self.cfg[key])
            box["values"] = names
            if names:
                box.set(self.cfg[cur] if self.cfg[cur] in names else names[0])

    def selected_run(self):
        i = self.run.current()
        return None if i <= 0 else self.runs[i - 1]

    def pick_run(self):
        run = self.selected_run()
        if run:
            nxt = min(core.last_done_step(run) + 1, 5)
            self.step.current(nxt - 1)
            self.say(f"Run {os.path.basename(run)}: steps 1-{nxt - 1} done" if nxt > 1 else f"Run {os.path.basename(run)}: nothing done yet")
            for line in core.usage_report(run):
                self.say("Spent: " + line)
        else:
            self.step.current(0)

    def open_folder(self):
        run = self.selected_run() or core.runs_root(self.cfg, self.req["project"])
        os.makedirs(run, exist_ok=True)
        os.startfile(run)

    def open_settings(self):
        d = SettingsDialog(self, self.cfg)
        self.wait_window(d)
        if d.saved:
            self.refresh_lists()
            self.sync()
            self.verbatim.set(bool(self.cfg["verbatim"]))

    def load_heygen(self):
        if not core.heygen_ready(self.cfg):
            return self.open_settings()
        self.say("Loading avatars and voices from HeyGen...")

        def work():
            try:
                looks, voices = core.list_avatar_looks(self.cfg), core.list_voices(self.cfg)
                def done():
                    self.cfg["avatars"].update(looks)
                    self.cfg["voices"] = {"Avatar default": "", **self.cfg["voices"], **voices}
                    core.save_config(self.cfg)
                    self.refresh_lists()
                    self.say(f"Loaded {len(looks)} avatar looks and {len(voices)} voices.")
                self.after(0, done)
            except Exception as e:
                msg = str(e)
                self.after(0, lambda: messagebox.showerror("AiVideoReconstructor", msg, parent=self))
        threading.Thread(target=work, daemon=True).start()

    def collect(self):
        """Window fields -> config.json."""
        self.cfg.update(mode=self.mode.get(), rewrite_instructions=self.instr.get().strip(), avatar=self.avatar.get(), voice=self.voice.get(),
                        format=self.fmt.get().strip() or core.FORMATS[0], orientation=self.orient.get(), engine=self.engine.get(),
                        actor_prompt=self.actor.get("1.0", "end").strip(), scene_prompt=self.scene.get("1.0", "end").strip(),
                        verbatim=self.verbatim.get())
        core.save_config(self.cfg)

    def save(self):
        self.collect()
        self.say("Settings saved.")

    # ----- run -----
    def start(self):
        first = self.step.current() + 1
        last = first if self.only.get() else 5
        run = self.selected_run()
        if not run and first > 1:
            return messagebox.showwarning("AiVideoReconstructor", "Pick an existing run to start from this step.", parent=self)
        if not run and not self.req["clips"]:
            return messagebox.showwarning("AiVideoReconstructor", self.req["clips_error"] or "Select the video clips on the timeline first.", parent=self)
        if (first <= 2 <= last or (first <= 3 <= last and self.avatar.get() == core.AI_ACTOR)) and not self.cfg["openai_api_key"]:
            messagebox.showwarning("AiVideoReconstructor", "Enter the OpenAI API key in Settings (scenario and AI actor image).", parent=self)
            return self.open_settings()
        if first <= 3 <= last and self.avatar.get() == core.AI_ACTOR and self.voice.get() in ("", "Avatar default"):
            return messagebox.showwarning("AiVideoReconstructor", "The AI actor needs a voice - Load from HeyGen and pick one.", parent=self)
        self.collect()
        run = run or self.new_run()
        self.busy(run)
        self.worker_thread = threading.Thread(target=self.worker, args=(run, first, last), daemon=True)
        self.worker_thread.start()

    def new_run(self):
        r = self.req
        run = core.new_run_dir(self.cfg, r["project"], r["timeline"])
        core.write_clips(run, r["project"], r["timeline"], r["fps"], r["width"], r["height"], r["track"], r["clips"])
        self.runs.insert(0, run)
        self.run["values"] = [NEW_RUN] + [os.path.basename(x) for x in self.runs]
        self.run.current(1)
        return run

    def busy(self, run):
        self.go.state(["disabled"])
        self.test_vb.state(["disabled"])
        self.stop.config(text="Cancel")
        self.cancel_event.clear()
        self.say(f"Run folder: {run}")

    def test_verbatim(self):
        """Step 1 alone in verbatim mode: selected clips (or the picked run) -> SRT on the timeline's subtitle track."""
        run = self.selected_run()
        if not run and not self.req["clips"]:
            return messagebox.showwarning("AiVideoReconstructor", self.req["clips_error"] or "Select the video clips on the timeline first.", parent=self)
        self.collect()
        run = run or self.new_run()
        self.busy(run)
        self.worker_thread = threading.Thread(target=self.verbatim_worker, args=(run,), daemon=True)
        self.worker_thread.start()

    def verbatim_worker(self, run):
        try:
            self.say("--- 1 Extract subtitles (verbatim) ---")
            core.step_extract_verbatim(run, dict(self.cfg, verbatim=True), self.say, self.cancel_event)
            plan = core.srt_plan(run)
            self.say("Putting the SRT on the subtitle track...")
            self.after(0, lambda: (self.answer(plan), self.destroy()))
        except core.Cancelled:
            self.say("Cancelled.")
            self.after(0, self.idle)
        except Exception as e:
            log_error("verbatim")
            msg = str(e)
            self.say("Error: " + msg)
            self.after(0, lambda: (self.idle(), messagebox.showerror("AiVideoReconstructor", msg, parent=self)))

    def worker(self, run, first, last):
        try:
            plan = core.run_steps(run, self.cfg, first, last, self.say, self.cancel_event, self.cfg["mode"], self.cfg["rewrite_instructions"],
                                  confirm=self.confirm)
            if plan is not None:
                if not plan["items"]:
                    raise RuntimeError("videos.json has no downloaded videos.")
                if first == 1 and self.cfg.get("verbatim"):
                    plan["srt"] = core.subtitle_srt(run)  # verbatim subtitles made in this job go on the subtitle track too
                self.after(0, lambda: self.finish(run, plan))
            else:
                self.say("Done. Pick the next step or close the window.")
                self.after(0, self.idle)
        except core.Cancelled:
            self.say("Cancelled.")
            self.after(0, self.idle)
        except Exception as e:
            log_error("job")
            msg = str(e)
            self.say("Error: " + msg)
            self.after(0, lambda: (self.idle(), messagebox.showerror("AiVideoReconstructor", msg, parent=self)))

    def confirm(self, question):
        """Yes/No asked on the Tk thread while the worker waits (Cancel still works)."""
        done, answer = threading.Event(), {}

        def ask():
            bring_to_front(self)
            answer["yes"] = messagebox.askyesno("AiVideoReconstructor", question, parent=self)
            done.set()
        self.after(0, ask)
        while not done.wait(0.2):
            if self.cancel_event.is_set():
                raise core.Cancelled()
        self.say("New AI actor: " + ("approved" if answer["yes"] else "declined - keeping the last one"))
        return answer["yes"]

    def idle(self):
        self.go.state(["!disabled"])
        self.test_vb.state(["!disabled"])
        self.stop.config(text="Close")
        run = self.selected_run()
        if run:
            self.step.current(min(core.last_done_step(run) + 1, 5) - 1)

    def finish(self, run, plan):
        """Hand the result to Resolve and keep the window open with the outcome (it used to vanish here)."""
        self.answer(plan)
        self.say(f"Done: sent {len(plan['items'])} video(s) to Resolve - it places them under the original clip now.")
        for line in core.usage_report(run):
            self.say("Spent: " + line)
        self.say("Resolve already has this job's result: close the window and run the script again for a new one.")
        self.go.state(["disabled"])
        self.test_vb.state(["disabled"])
        self.stop.config(text="Close")
        bring_to_front(self)

    def answer(self, plan=None):
        if not self.answered:
            self.answered = True
            send_answer(self.req["id"], plan)

    def close(self):
        if self.worker_thread and self.worker_thread.is_alive():
            self.cancel_event.set()
            return
        self.answer()
        self.destroy()


EDIT_KEYS = {86: "<<Paste>>", 67: "<<Copy>>", 88: "<<Cut>>", 65: "<<SelectAll>>", 90: "<<Undo>>"}


def install_clipboard_support(root):
    """Ctrl+V/C/X/A on the Russian layout + right-click menu (Tk binds Latin keysyms only)."""
    def on_ctrl_key(event):
        if event.keysym.lower() in ("v", "c", "x", "a", "z"):
            return None
        action = EDIT_KEYS.get(event.keycode)
        if action and isinstance(event.widget, (tk.Text, tk.Entry, ttk.Entry)):
            event.widget.event_generate(action)
            return "break"
        return None

    def on_right_click(event):
        w = event.widget
        if not isinstance(w, (tk.Text, tk.Entry, ttk.Entry)):
            return
        w.focus_set()
        menu = tk.Menu(w, tearoff=0)
        for label, action in (("Cut", "<<Cut>>"), ("Copy", "<<Copy>>"), ("Paste", "<<Paste>>"), ("Select All", "<<SelectAll>>")):
            menu.add_command(label=label, command=lambda a=action: w.event_generate(a))
        menu.tk_popup(event.x_root, event.y_root)

    root.bind_all("<Control-KeyPress>", on_ctrl_key)
    root.bind_all("<Button-3>", on_right_click)


def parse_request(parts):
    """AIVR_REQ id project timeline fps width height track clips clips_error;
    clips = path%enc,source_in,duration,record_start,record_end;..."""
    clips = []
    for rec in filter(None, parts[8].split(";")):
        p, a, d, s, e = rec.split(",")
        clips.append({"path": decode(p), "source_in": float(a), "duration": float(d), "record_start": int(float(s)), "record_end": int(float(e))})
    return {"id": parts[1], "project": parts[2] or "Untitled Project", "timeline": parts[3] or "Timeline",
            "fps": float(parts[4]), "width": int(float(parts[5])), "height": int(float(parts[6])), "track": int(float(parts[7])),
            "clips": clips, "clips_error": decode(parts[9]) if len(parts) > 9 else ""}


_CORE_MTIME = [os.path.getmtime(core.__file__)]


def reload_core():
    """Pick up an updated ai_reconstructor.py for the next window without restarting the helper."""
    global core
    try:
        m = os.path.getmtime(core.__file__)
        if m != _CORE_MTIME[0]:
            import importlib
            core = importlib.reload(core)
            _CORE_MTIME[0] = m
    except Exception:
        log_error("reload ai_reconstructor")


def decode_line(raw):
    try:
        return raw.decode("utf-8")
    except UnicodeDecodeError:
        return raw.decode("cp1251", "replace")


class Service:
    def __init__(self):
        os.makedirs(QUEUE, exist_ok=True)
        self.root = tk.Tk()
        self.root.withdraw()
        install_clipboard_support(self.root)
        self.seen = set()
        self.pos = os.path.getsize(RESOLVE_LOG) if os.path.exists(RESOLVE_LOG) else 0
        self.buf = b""
        self.root.after(200, self.poll)
        self.root.after(1000, self.cleanup)

    def poll(self):
        try:
            for line in self.new_log_lines():
                parts = line.split("\t")
                if parts[0] == "AIVR_REQ" and len(parts) >= 9 and parts[1] not in self.seen:
                    self.seen.add(parts[1])
                    write_marker(f"ack_{parts[1]}.wav")
                    reload_core()
                    JobWindow(self.root, parse_request(parts))
                elif parts[0] == "AIVR_MSG" and len(parts) >= 2:
                    self.show_message("\n".join(parts[1:]))
        except Exception:
            log_error("poll")
        self.root.after(200, self.poll)

    def new_log_lines(self):
        if not os.path.exists(RESOLVE_LOG):
            return []
        size = os.path.getsize(RESOLVE_LOG)
        if size < self.pos:
            self.pos, self.buf = 0, b""
        if size == self.pos:
            return []
        with open(RESOLVE_LOG, "rb") as f:
            f.seek(self.pos)
            data = f.read(size - self.pos)
        self.pos = size
        chunks = (self.buf + data).split(b"\n")
        self.buf = chunks.pop()
        out = []
        for c in chunks:
            if b"AIVR_" in c:
                line = decode_line(c).strip("\r")
                out.append(line[line.find("AIVR_"):])  # Resolve may prefix log lines
        return out

    def cleanup(self):
        try:
            for path in glob.glob(os.path.join(QUEUE, "*")):
                if time.time() - os.path.getmtime(path) > 120:
                    os.remove(path)
        except Exception:
            pass
        self.root.after(30000, self.cleanup)

    def show_message(self, text):
        top = tk.Toplevel(self.root)
        top.withdraw()
        bring_to_front(top)
        top.withdraw()
        messagebox.showerror("AiVideoReconstructor", text, parent=top)
        top.destroy()

    def run(self):
        self.root.report_callback_exception = lambda *exc: log_error("Tk callback", exc)
        self.root.mainloop()


def single_instance():
    ctypes.windll.kernel32.CreateMutexW(None, False, "AiVideoReconstructorResolveService")
    return ctypes.windll.kernel32.GetLastError() != 183


if __name__ == "__main__":
    if single_instance():
        try:
            with open(LOG, "a", encoding="utf-8") as f:
                f.write(f"{datetime.datetime.now():%Y-%m-%d %H:%M:%S} started pid {os.getpid()}\n")
        except OSError:
            pass
        while True:
            try:
                Service().run()
                break
            except Exception:
                log_error("crash, restarting")
                time.sleep(5)
