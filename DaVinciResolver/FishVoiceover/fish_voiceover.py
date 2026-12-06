# FishVoiceover (PipelineService module). "FishVoiceover.lua" writes FISHVO_REQ into Resolve's log; the service
# shows this window (RawText, Improve with AI, Improved Text, voice, volume, speed, model), calls fish.audio, saves a stereo WAV into the
# episode's Voiceover\<Lang>\ folder and answers with the path and the voiced text; Lua places the clip on the
# NarratorVoice track at the playhead with the text in a clip marker (VideoLocalizer translates it later).
# Defaults (Notion "Plugins"): Voice Maka, Volume 3, Speed 1, Model drama-3; the voice per language comes from
# Pipeline.VoicePerLanguage. The TTS code (synthesize) is reused by VideoLocalizer and ClipDubber.
import array, datetime, io, json, os, threading, urllib.error, urllib.request, wave
import tkinter as tk
from tkinter import messagebox, ttk

import pipeline_core as core

PREFIXES = ["FISHVO"]
TITLE = "FishVoiceover"
PLUGIN = "FishVoiceover"
MODELS = ["drama-3", "s2.1-pro", "s2-pro", "s2.1-pro-free", "s1"]
DEFAULTS = {
    "api_key": "",
    "voices": {"Мака": "ffc82ee807894516b5916f631578628f",
               "Minh": "db821a01fdcb4c1ab91d5f716a24bb9b",       # Vietnamese, male
               "Thu Hà": "f39f37c50b7b43959d01e5ec9747affe",     # Vietnamese, female
               # (SG) = Southern (Saigon) Vietnamese accent
               "Giọng Nam Doanh Nghiệp (SG)": "ae0cc37721c14125bdfe0b339904d292",   # male, middle-aged
               "Giọng Trẻ Sài Gòn (SG)": "685eac82eac648cf958c8ba0b07a1493"},       # young, lively
    "voice": "Мака",
    "volume": 3,
    "speed": 1.0,
    "model": "drama-3",
    "usd_per_million_bytes": 15.0,   # fish.audio price, for Usage.json
    "improve_prompt": """Ты профессиональный редактор сценариев для YouTube-видео. Твоя задача - улучшать мои тексты, превращая их в грамотную, последовательную и интересную речь для закадровой озвучки.
Стиль и требования:

1. Сохраняй исходный смысл, факты, аргументы и критическую позицию автора.
2. Исправляй грамматические, орфографические и стилистические ошибки.
3. Убирай повторы, лишние слова, неудачные конструкции и речевые обороты.
4. Делай текст естественным для восприятия на слух. Он должен звучать как профессиональная документальная озвучка, а не как письменная статья.
5. Улучшай последовательность изложения. Связывай причины, действия и последствия в логичную цепочку.
6. Если это помогает пониманию, немного расширяй текст, раскрывая причинно-следственные связи и ключевые моменты.
7. Подчёркивай важные детали, особенно если речь идёт о психологических манипуляциях, обмане, эксплуатации, противоречиях или деструктивных убеждениях.
8. Используй точные формулировки. Не заменяй конкретные действия абстрактными выражениями.
9. Сохраняй критический тон, но избегай чрезмерной эмоциональности, истеричности и необоснованных обвинений.
10. Не добавляй выдуманных фактов, мотивов или обстоятельств. Если вывод является интерпретацией, формулируй его соответствующим образом.
11. При перечислении нескольких этапов или приёмов используй нумерованные списки, если это улучшает восприятие.
12. Не делай текст чрезмерно длинным. Предпочитай ёмкие, содержательные предложения.

Формат результата:

* Возвращай только готовый отредактированный текст.
* Не объясняй, что именно ты исправил.
* Не добавляй вступлений и заключений от себя.
* Сохраняй оригинальные термины и цитаты, если они важны для контекста.
* Используй обычный дефис с пробелами вместо типографского тире.

Главный критерий: текст должен быть понятным при прослушивании, удерживать внимание зрителя и последовательно доносить авторскую мысль.""",
}
# The first default prompt; a saved copy of it is replaced by the current default.
OLD_PROMPTS = ("Ты редактор закадрового текста для коротких видео. Улучши текст автора: сделай его ясным, "
               "живым и удобным для озвучки, сохрани смысл, язык и примерную длину. Ответь только текстом.",)
GREEN, GREY = "#2e9b3e", "#c8c8c8"


def load_config(ctx=None):
    cfg = core.plugin_config(PLUGIN, DEFAULTS, ctx)
    if cfg.get("improve_prompt", "").strip() in OLD_PROMPTS or not cfg.get("improve_prompt", "").strip():
        cfg["improve_prompt"] = DEFAULTS["improve_prompt"]
    return cfg


def save_config(cfg):
    core.save_plugin_config(PLUGIN, {k: cfg[k] for k in DEFAULTS if k in cfg})


def output_dir(ctx, lang):
    sub = core.episode_subdir(ctx, os.path.join("Voiceover", lang))
    return sub or core.legacy_project_dir(ctx.get("project") or "Untitled")


def fish_tts(cfg, voice_id, text, volume, speed, model):
    body = {"text": text, "format": "wav", "sample_rate": 44100, "normalize": True, "latency": "normal",
            "prosody": {"speed": max(0.5, min(2.0, speed)), "volume": volume}}
    if voice_id:
        body["reference_id"] = voice_id
    req = urllib.request.Request("https://api.fish.audio/v1/tts", data=json.dumps(body).encode("utf-8"), method="POST",
                                 headers={"Authorization": "Bearer " + cfg["api_key"], "Content-Type": "application/json",
                                          "model": model})
    try:
        with urllib.request.urlopen(req, timeout=300) as r:
            return r.read()
    except urllib.error.HTTPError as e:
        detail = e.read().decode("utf-8", "replace")[:300]
        hint = {401: " (check API key in Settings)", 402: " (no API credit for this model)"}.get(e.code, "")
        raise RuntimeError(f"fish.audio {e.code}{hint}: {detail}")


def write_stereo_wav(data, path):
    """Save fish.audio WAV as 16-bit stereo so it drops onto any stereo track; returns seconds."""
    with wave.open(io.BytesIO(data)) as src:
        ch, sw, sr = src.getnchannels(), src.getsampwidth(), src.getframerate()
        frames = src.readframes(src.getnframes())
    if ch == 1 and sw == 2:
        mono = array.array("h", frames)
        stereo = array.array("h", bytes(len(frames) * 2))
        stereo[0::2] = mono
        stereo[1::2] = mono
        frames, ch = stereo.tobytes(), 2
    with wave.open(path, "wb") as dst:
        dst.setnchannels(ch)
        dst.setsampwidth(sw)
        dst.setframerate(sr)
        dst.writeframes(frames)
    return len(frames) / (ch * sw * sr)


def voice_for(cfg, ctx, lang):
    """Voice name for the language (Pipeline.VoicePerLanguage), else the last used one."""
    per_lang = core.pipeline(ctx).get("VoicePerLanguage") or {}
    name = per_lang.get(lang) or cfg["voice"]
    return name if name in cfg["voices"] else next(iter(cfg["voices"]))


def synthesize(ctx, text, lang, voice=None, volume=None, speed=None, model=None, cfg=None, stem=None):
    """TTS of text into the episode's Voiceover\\<lang>\\ (also used by VideoLocalizer / ClipDubber); returns path."""
    cfg = cfg or load_config(ctx)
    voice = voice or voice_for(cfg, ctx, lang)
    volume = cfg["volume"] if volume is None else volume
    speed = cfg["speed"] if speed is None else speed
    model = model or cfg["model"]
    data = fish_tts(cfg, cfg["voices"].get(voice, ""), text, volume, speed, model)
    folder = output_dir(ctx, lang)
    os.makedirs(folder, exist_ok=True)
    stamp = datetime.datetime.now().strftime("%Y%m%d_%H%M%S")
    path = os.path.join(folder, f"{stamp}_{core.safe_name(voice, 20)}_{core.safe_name(stem or text, 30)}.wav")
    seconds = write_stereo_wav(data, path)
    size = len(text.encode("utf-8"))
    core.add_usage(ctx, PLUGIN, "Fish", model, {"bytes": size, "seconds": round(seconds, 2)},
                   round(size * float(cfg.get("usd_per_million_bytes") or 0) / 1e6, 5), lang)
    return path


class SettingsDialog(tk.Toplevel):
    def __init__(self, master, cfg):
        super().__init__(master)
        self.cfg, self.saved = cfg, False
        self.title("FishVoiceover - Settings")
        self.transient(master)
        self.resizable(False, False)
        pad = {"padx": 8, "pady": 4}
        ttk.Label(self, text="fish.audio API key").grid(row=0, column=0, sticky="w", **pad)
        self.key = ttk.Entry(self, width=60, show="•")
        self.key.insert(0, cfg["api_key"])
        self.key.grid(row=0, column=1, **pad)
        ttk.Label(self, text="Voices\n(Name = model ID,\none per line)").grid(row=1, column=0, sticky="nw", **pad)
        self.voices = tk.Text(self, width=60, height=6)
        self.voices.insert("1.0", "\n".join(f"{n} = {i}" for n, i in cfg["voices"].items()))
        self.voices.grid(row=1, column=1, **pad)
        ttk.Label(self, text="Voice per language: Pipeline.VoicePerLanguage in the settings files",
                  foreground="#777").grid(row=2, column=1, sticky="w", padx=8)
        ttk.Label(self, text="Improve with AI\nprompt (OpenAI)").grid(row=3, column=0, sticky="nw", **pad)
        pf = ttk.Frame(self)
        pf.grid(row=3, column=1, sticky="nsew", **pad)
        self.prompt = tk.Text(pf, width=90, height=18, wrap="word", undo=True, font=("Segoe UI", 10))
        sb = ttk.Scrollbar(pf, command=self.prompt.yview)
        self.prompt.configure(yscrollcommand=sb.set)
        self.prompt.pack(side="left", fill="both", expand=True)
        sb.pack(side="right", fill="y")
        self.prompt.insert("1.0", cfg["improve_prompt"])
        ttk.Button(self, text="Default prompt", command=self.default_prompt).grid(row=4, column=1, sticky="w", **pad)
        b = ttk.Frame(self)
        b.grid(row=5, column=1, sticky="e", **pad)
        ttk.Button(b, text="Save", command=self.save).pack(side="right", padx=4)
        ttk.Button(b, text="Cancel", command=self.destroy).pack(side="right")
        self.grab_set()

    def save(self):
        voices = {}
        for line in self.voices.get("1.0", "end").splitlines():
            if "=" in line:
                n, i = line.split("=", 1)
                if n.strip() and i.strip():
                    voices[n.strip()] = i.strip()
        if not voices:
            return messagebox.showerror(TITLE, "Add at least one voice: Name = model ID", parent=self)
        prompt = self.prompt.get("1.0", "end-1c").strip()
        if not prompt:
            return messagebox.showerror(TITLE, "The Improve with AI prompt is empty.", parent=self)
        self.cfg.update(api_key=self.key.get().strip(), voices=voices, improve_prompt=prompt)
        save_config(self.cfg)
        self.saved = True
        self.destroy()

    def default_prompt(self):
        self.prompt.delete("1.0", "end")
        self.prompt.insert("1.0", DEFAULTS["improve_prompt"])


class VoiceoverWindow(tk.Toplevel):
    def __init__(self, master, req_id, project, timeline, timecode):
        super().__init__(master)
        self.req_id, self.answered = req_id, False
        self.ctx = core.context(project, timeline)
        self.lang = self.ctx["lang"]
        self.cfg = load_config(self.ctx)
        self.title(f"FishVoiceover - {project} ({self.lang})")
        self.minsize(720, 560)
        self.protocol("WM_DELETE_WINDOW", self.cancel)
        pad = {"padx": 8, "pady": 4}

        top = ttk.Frame(self)
        top.pack(fill="x", **pad)
        ttk.Label(top, text=f"Insert at {timecode}  •  track NarratorVoice").pack(side="left")
        ttk.Button(top, text="Settings", command=self.open_settings).pack(side="right")

        # RawText -> Improve with AI -> Improved Text; the field that will be voiced has a green frame.
        ttk.Label(self, text="RawText").pack(anchor="w", padx=8)
        self.raw = self.text_box()
        self.improve_btn = ttk.Button(self, text="Improve with AI", command=self.improve)
        self.improve_btn.pack(anchor="w", padx=8, pady=2)
        ttk.Label(self, text="Improved Text").pack(anchor="w", padx=8)
        self.improved = self.text_box()
        for box in (self.raw, self.improved):
            box.bind("<<Modified>>", self.on_modified)
        self.mark_source()

        row = ttk.Frame(self)
        row.pack(fill="x", **pad)
        ttk.Label(row, text="Voice").pack(side="left")
        self.voice = ttk.Combobox(row, state="readonly", width=16)
        self.voice.pack(side="left", padx=(4, 12))
        ttk.Label(row, text="Volume (dB)").pack(side="left")
        self.volume = ttk.Spinbox(row, from_=-20, to=20, increment=1, width=5)
        self.volume.set(self.cfg["volume"])
        self.volume.pack(side="left", padx=(4, 12))
        ttk.Label(row, text="Speed").pack(side="left")
        self.speed = ttk.Spinbox(row, from_=0.5, to=2.0, increment=0.05, width=5)
        self.speed.set(self.cfg["speed"])
        self.speed.pack(side="left", padx=(4, 12))
        ttk.Label(row, text="Model").pack(side="left")
        self.model = ttk.Combobox(row, values=MODELS, state="readonly", width=13)
        self.model.set(self.cfg["model"] if self.cfg["model"] in MODELS else MODELS[0])
        self.model.pack(side="left", padx=4)
        self.refresh_voices()

        bottom = ttk.Frame(self)
        bottom.pack(fill="x", **pad)
        self.status = ttk.Label(bottom, text=f"Saves to {output_dir(self.ctx, self.lang)}", foreground="#666")
        self.status.pack(side="left", fill="x", expand=True)
        self.go = ttk.Button(bottom, text="Generate & Insert  (Ctrl+Enter)", command=self.generate)
        self.go.pack(side="right")
        ttk.Button(bottom, text="Cancel", command=self.cancel).pack(side="right", padx=6)
        self.bind("<Control-Return>", lambda e: (self.generate(), "break"))
        self.bind("<Escape>", lambda e: self.cancel())
        core.bring_to_front(self)
        self.raw.focus_set()
        if not self.cfg["api_key"]:
            self.after(300, self.open_settings)

    def text_box(self):
        box = tk.Text(self, wrap="word", height=8, font=("Segoe UI", 11), undo=True, highlightthickness=2,
                      highlightbackground=GREY, highlightcolor=GREY, relief="flat", borderwidth=4)
        box.pack(fill="both", expand=True, padx=8, pady=(0, 4))
        return box

    @staticmethod
    def content(box):
        return box.get("1.0", "end").strip()

    def voiced_box(self):
        """Improved Text when it is filled, else RawText."""
        return self.improved if self.content(self.improved) else self.raw

    def mark_source(self):
        voiced = self.voiced_box()
        for box in (self.raw, self.improved):
            color = GREEN if box is voiced else GREY
            box.configure(highlightbackground=color, highlightcolor=color)

    def on_modified(self, event):
        event.widget.edit_modified(False)
        self.mark_source()

    def answer(self, path=None, text=""):
        if not self.answered:
            self.answered = True
            core.answer(self.req_id, {"p": path, "t": text[:2000] or " "} if path else None)

    def cancel(self):
        self.answer()
        self.destroy()

    def refresh_voices(self):
        self.voice["values"] = list(self.cfg["voices"])
        self.voice.set(voice_for(self.cfg, self.ctx, self.lang))

    def open_settings(self):
        d = SettingsDialog(self, self.cfg)
        self.wait_window(d)
        if d.saved:
            self.refresh_voices()

    def improve(self):
        text = self.content(self.raw)
        if not text:
            return messagebox.showwarning(TITLE, "Type the RawText first.", parent=self)
        self.improve_btn.state(["disabled"])
        self.status.config(text="Improving with AI...")
        res = {}

        def work():
            try:
                res["text"] = core.openai_text(self.ctx, self.cfg["improve_prompt"], text, PLUGIN)
            except Exception as e:
                res["error"] = str(e)

        def wait():
            if not res:
                return self.after(300, wait)
            self.improve_btn.state(["!disabled"])
            self.status.config(text="")
            if "error" in res:
                return messagebox.showerror(TITLE, res["error"], parent=self)
            self.improved.delete("1.0", "end")
            self.improved.insert("1.0", res["text"])
            self.mark_source()

        threading.Thread(target=work, daemon=True).start()
        wait()

    def generate(self):
        text = self.content(self.voiced_box())  # Improved Text, or RawText when it is empty
        if not text:
            return messagebox.showwarning(TITLE, "Enter the text to voice.", parent=self)
        if not self.cfg["api_key"]:
            return self.open_settings()
        try:
            volume, speed = float(self.volume.get()), float(self.speed.get())
        except ValueError:
            return messagebox.showwarning(TITLE, "Volume and Speed must be numbers.", parent=self)
        voice, model = self.voice.get(), self.model.get()
        self.cfg.update(voice=voice, volume=volume, speed=speed, model=model)
        save_config(self.cfg)
        self.go.state(["disabled"])
        self.status.config(text="Generating...")
        threading.Thread(target=self.worker, args=(text, voice, volume, speed, model), daemon=True).start()

    def worker(self, text, voice, volume, speed, model):
        try:
            path = synthesize(self.ctx, text, self.lang, voice, volume, speed, model, self.cfg)
            core.mark_step(self.ctx, "NarratorVoice")
            self.after(0, lambda: (self.answer(path, text), self.destroy()))
        except Exception as e:
            msg = str(e)
            self.after(0, lambda: self.fail(msg))

    def fail(self, msg):
        self.go.state(["!disabled"])
        self.status.config(text="Error")
        messagebox.showerror(TITLE, msg, parent=self)


def handle(svc, kind, parts):
    # FISHVO_REQ id project timecode timeline
    if kind == "FISHVO_REQ" and len(parts) >= 4:
        VoiceoverWindow(svc.root, parts[1], parts[2] or "Untitled Project", parts[4] if len(parts) > 4 else "", parts[3])
