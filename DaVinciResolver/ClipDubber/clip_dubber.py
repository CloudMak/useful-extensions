# ClipDubber (PipelineService module). Spec: Notion "Plugins" -> ClipDubber, "Workflow Translate".
# In: a fragment clip + a language. Out: translated speech fitted to the clip's length + translated phrases with time
# marks (for subtitles). Steps:
#   1. transcript of the fragment from Transcripts/<ClipId>.json (made when missing; a ReconstructedFragments clip
#      gets its own transcript Transcripts/<ClipId>_R.json, because the AI video has its own timing);
#   2. phrases are cut from the words (pauses, sentence ends, max length) - whisper often gives one long segment;
#   3. one OpenAI call translates every phrase, each short enough to be spoken in its time;
#   4. every phrase is voiced with FishVoiceover's code (voice from Pipeline.VoicePerLanguage);
#   5. a phrase longer than its time slot is sped up (ffmpeg atempo, up to max_speedup) and placed at its original
#      start (or right after the previous phrase), so the dub follows the speaker;
#   6. all phrases are mixed into one WAV exactly as long as the clip.
# Files: Voiceover/<Lang>/ClipDubber/<ClipId>.wav + <ClipId>.json (phrases) + <ClipId>/ (per-phrase audio).
# dub_clip() is the API for VideoLocalizer; the menu script ClipDubber dubs the selected clips and puts the audio on
# the SourceFragmentsTranslation track under them (to try the dub before the whole Workflow Translate exists).
import importlib, json, os, re, sys, threading, wave
import tkinter as tk
from tkinter import messagebox, ttk

import pipeline_core as core
import transcripts

PREFIXES = ["CLIPDUB"]
TITLE = "ClipDubber"
PLUGIN = "ClipDubber"
TRACK = "SourceFragmentsTranslation"
DUB_TRACKS = ("SourceFragments", "ReconstructedFragments")
LANG_NAMES = {"ru": "Russian", "en": "English", "vi": "Vietnamese"}
SR = 44100
DEFAULTS = {
    "pause_split": 0.45,         # s: a pause this long between words ends a phrase
    "min_phrase_seconds": 1.2,   # a sentence end splits only after this much speech
    "max_phrase_seconds": 7.0,   # longer phrases are split before the word that would exceed it
    "max_speedup": 1.45,         # atempo limit for a phrase that does not fit its slot
    "chars_per_second": {"en": 15, "vi": 14, "ru": 14},   # speakable length hint for the translation
    "translate_prompt": (
        "You translate phrases of a spoken video fragment for a voice-over dub. Translate every phrase from {src} "
        "into {dst}. Keep the meaning, the speaker's register and emotion; it is spoken language, keep it natural "
        "and colloquial when the original is. Each translation must be speakable in about its 'seconds' "
        "(roughly {cps} characters per second): shorten the wording when needed, never add content, never merge or "
        "split phrases. Answer with JSON only: {{\"phrases\": [\"...\", ...]}} - the same number and order of "
        "phrases as given."),
}


def load_config(ctx=None):
    return core.plugin_config(PLUGIN, DEFAULTS, ctx)


def fish():
    """FishVoiceover's TTS code (fish_tts, write_stereo_wav, voice_for, load_config)."""
    d = core.Paths.plugin_dir("FishVoiceover")
    if os.path.isdir(d) and d not in sys.path:
        sys.path.insert(0, d)
    return importlib.import_module("fish_voiceover")


# ---------------------------------------------------------------- phrases

def build_phrases(tr, cfg):
    """[{start, end, text}] (seconds from the clip start) from the transcript's words."""
    words = [w for w in tr.get("Words") or [] if w.get("word")]
    if not words:
        return [{"start": s["start"], "end": s["end"], "text": s["text"]} for s in tr.get("Segments") or [] if s.get("text")]
    out, cur = [], []

    def flush():
        if cur:
            out.append({"start": cur[0]["start"], "end": cur[-1]["end"], "text": " ".join(w["word"] for w in cur).strip()})
            cur.clear()

    for w in words:
        if cur and (w["start"] - cur[-1]["end"] >= cfg["pause_split"]
                    or w["end"] - cur[0]["start"] > cfg["max_phrase_seconds"]):
            flush()
        cur.append(w)
        if re.search(r"[.!?…]$", w["word"]) and cur[-1]["end"] - cur[0]["start"] >= cfg["min_phrase_seconds"]:
            flush()
    flush()
    return out


# ---------------------------------------------------------------- translation

def parse_json(text):
    m = re.search(r"\{.*\}", text, re.S)
    return json.loads(m.group(0) if m else text)


def translate_phrases(ctx, phrases, src, dst, cfg):
    cps = (cfg.get("chars_per_second") or {}).get(dst, 14)
    system = cfg["translate_prompt"].format(src=LANG_NAMES.get(src, src), dst=LANG_NAMES.get(dst, dst), cps=cps)
    system += core.translation_note(ctx, dst)
    items = [{"n": i + 1, "seconds": round(p["end"] - p["start"], 1), "text": p["text"]} for i, p in enumerate(phrases)]
    user = json.dumps({"context": " ".join(p["text"] for p in phrases), "phrases": items}, ensure_ascii=False)
    for attempt in range(2):
        out = parse_json(core.openai_text(ctx, system, user, PLUGIN)).get("phrases") or []
        out = [o.get("text", "") if isinstance(o, dict) else str(o) for o in out]
        if len(out) == len(phrases):
            return [o.strip() for o in out]
        user += "\n\nYou returned %d phrases instead of %d. Return exactly %d." % (len(out), len(phrases), len(phrases))
    raise RuntimeError("OpenAI returned %d translated phrases for %d." % (len(out), len(phrases)))


# ---------------------------------------------------------------- audio

def read_wav(path):
    import numpy as np
    with wave.open(path) as w:
        ch, sr, raw = w.getnchannels(), w.getframerate(), w.readframes(w.getnframes())
    a = np.frombuffer(raw, np.int16).reshape(-1, ch).astype(np.int32)
    if ch == 1:
        a = np.repeat(a, 2, axis=1)
    return a[:, :2], sr


def duration(path):
    with wave.open(path) as w:
        return w.getnframes() / float(w.getframerate())


def speed_up(src, dst, tempo):
    """atempo (pitch kept) + 44.1 kHz stereo 16-bit."""
    ffmpeg = core.find_ffmpeg()
    if not ffmpeg:
        raise RuntimeError("ffmpeg not found (winget install Gyan.FFmpeg)")
    r = core.run_hidden([ffmpeg, "-y", "-v", "error", "-i", src, "-filter:a", "atempo=%.4f" % tempo, "-ar", str(SR),
                         "-ac", "2", "-c:a", "pcm_s16le", dst], capture_output=True, text=True)
    if r.returncode != 0:
        raise RuntimeError("ffmpeg atempo: " + (r.stderr or "")[-300:])


def mix(placed, seconds, out_path):
    """placed = [(path, at_seconds)] -> one stereo WAV of exactly `seconds`."""
    import numpy as np
    total = int(round(seconds * SR))
    buf = np.zeros((total, 2), np.int32)
    for path, at in placed:
        a, sr = read_wav(path)
        if sr != SR:
            raise RuntimeError("unexpected sample rate %d in %s" % (sr, path))
        i = int(round(at * SR))
        n = max(0, min(len(a), total - i))
        buf[i:i + n] += a[:n]
    with wave.open(out_path, "wb") as w:
        w.setnchannels(2)
        w.setsampwidth(2)
        w.setframerate(SR)
        w.writeframes(np.clip(buf, -32768, 32767).astype(np.int16).tobytes())


# ---------------------------------------------------------------- API (VideoLocalizer)

def dub_clip(ctx, lang, key, tr, clip_seconds, voice=None, progress=lambda text: None):
    """Dubs one fragment: tr = transcript (Transcripts/<key>.json), clip_seconds = length of the clip on the
    timeline. Returns {"ClipId", "Lang", "Audio", "Duration", "Phrases": [...], "Warnings": [...]}; phrase times
    are seconds from the clip start."""
    cfg = load_config(ctx)
    fv = fish()
    fcfg = fv.load_config(ctx)
    if not fcfg.get("api_key"):
        raise RuntimeError("fish.audio API key is not set (FishVoiceover > Settings).")
    voice = voice or fv.voice_for(fcfg, ctx, lang)
    src, dst = tr.get("Language") or "ru", core.LANG_CODES.get(lang, lang.lower())
    phrases = [p for p in build_phrases(tr, cfg) if p["start"] < clip_seconds]
    if not phrases:
        raise RuntimeError("The transcript of %s has no speech." % key)
    progress("%s: translating %d phrase(s) into %s..." % (key, len(phrases), lang))
    texts = translate_phrases(ctx, phrases, src, dst, cfg)
    folder = core.episode_subdir(ctx, os.path.join("Voiceover", lang, "ClipDubber", key))
    root = os.path.dirname(folder)
    placed, result, warnings, cursor = [], [], [], 0.0
    for i, (p, text) in enumerate(zip(phrases, texts)):
        if not text:
            continue
        progress("%s: voicing phrase %d/%d..." % (key, i + 1, len(phrases)))
        raw = os.path.join(folder, "p%02d_raw.wav" % (i + 1))
        data = fv.fish_tts(fcfg, fcfg["voices"].get(voice, ""), text, fcfg["volume"], fcfg["speed"], fcfg["model"])
        fv.write_stereo_wav(data, raw)
        size = len(text.encode("utf-8"))
        core.add_usage(ctx, PLUGIN, "Fish", fcfg["model"], {"bytes": size, "seconds": round(duration(raw), 2)},
                       round(size * float(fcfg.get("usd_per_million_bytes") or 0) / 1e6, 5), lang)
        at = max(p["start"], cursor)
        slot_end = phrases[i + 1]["start"] if i + 1 < len(phrases) else clip_seconds
        dur = duration(raw)
        tempo = 1.0
        if dur > max(slot_end - at, 0.1) * 1.02:
            tempo = min(dur / max(slot_end - at, 0.1), float(cfg["max_speedup"]))
        final = os.path.join(folder, "p%02d.wav" % (i + 1))
        speed_up(raw, final, tempo)  # also normalizes the format; tempo 1.0 = copy
        dur = duration(final)
        if at + dur > slot_end + 0.05:
            warnings.append("phrase %d is %.1f s longer than its place even at x%.2f speed" % (i + 1, at + dur - slot_end, tempo))
        cursor = at + dur
        placed.append((final, at))
        result.append({"start": round(at, 3), "end": round(min(at + dur, clip_seconds), 3), "source": p["text"],
                       "sourceStart": p["start"], "sourceEnd": p["end"], "text": text, "tempo": round(tempo, 3),
                       "audio": os.path.basename(final)})
    if cursor > clip_seconds + 0.05:
        warnings.append("the dub runs %.1f s past the clip end and was cut" % (cursor - clip_seconds))
    progress("%s: mixing..." % key)
    out = os.path.join(root, key + ".wav")
    mix(placed, clip_seconds, out)
    info = {"ClipId": key, "Lang": lang, "Voice": voice, "SourceLanguage": src, "Audio": core.to_rel(out),
            "Duration": round(clip_seconds, 3), "Phrases": result, "Warnings": warnings}
    core.write_json(os.path.join(root, key + ".json"), info)
    info["AudioPath"] = out
    return info


# ---------------------------------------------------------------- clips of the menu script

def transcript_for(ctx, clip, progress):
    """(key, transcript) of a selected clip: SourceFragments -> its Cutlist clip; ReconstructedFragments -> a
    transcript of the AI video itself, keyed by the Cutlist clip it reconstructs (<ClipId>_R) when known."""
    folder = ctx["folder"]
    if clip["track"] == "SourceFragments":
        key = transcripts.sync_cutlist(ctx, [(clip["path"], clip["in"], clip["out"])])[0]
        cut = next(c for c in core.load_cutlist(folder) if c["ClipId"] == key)
        rel = cut.get("Transcript")
        if rel and os.path.isfile(os.path.join(folder, *rel.split("/"))):
            return key, core.read_json(os.path.join(folder, *rel.split("/")))
        progress("%s: transcribing..." % key)
        return key, transcripts.transcribe_clip(ctx, folder, cut)
    name = os.path.basename(clip["path"])
    owner = next((c["ClipId"] for c in core.load_cutlist(folder)
                  if c.get("Reconstruction") and os.path.basename(c["Reconstruction"]) == name), None)
    key = (owner + "_R") if owner else "R_" + core.slugify(os.path.splitext(name)[0], 24)
    # The same AI video can lie on the timeline several times as different cuts: the key carries the range, so
    # every cut gets its own transcript and dub (they used to overwrite each other).
    key += "_%.2f-%.2f" % (clip["in"], clip["out"])
    path = os.path.join(folder, "Transcripts", key + ".json")
    tr = core.read_json(path)
    if tr and abs(float(tr.get("Start", -1)) - clip["in"]) < 0.05 and abs(float(tr.get("End", -1)) - clip["out"]) < 0.05:
        return key, tr
    progress("%s: transcribing the reconstruction..." % key)
    return key, transcripts.transcribe_range(ctx, clip["path"], clip["in"], clip["out"], key)[0]


def parse_clips(text):
    """'enc_path,in,out,record_start,record_end,enc_track;...' from the Lua script."""
    out = []
    for rec in (text or "").split(";"):
        f = rec.split(",")
        if len(f) >= 6:
            out.append({"path": core.decode(f[0]), "in": float(f[1]), "out": float(f[2]), "rs": int(float(f[3])),
                        "re": int(float(f[4])), "track": core.decode(f[5])})
    return out


class DubWindow(tk.Toplevel):
    def __init__(self, svc, req_id, project, timeline, fps, clips):
        super().__init__(svc.root)
        self.svc, self.req_id, self.answered, self.fps = svc, req_id, False, fps
        self.ctx = core.context(project, timeline)
        self.clips = [c for c in clips if c["track"] in DUB_TRACKS]
        self.title("ClipDubber - " + project)
        self.protocol("WM_DELETE_WINDOW", self.cancel)
        frm = ttk.Frame(self, padding=12)
        frm.pack(fill="both", expand=True)
        frm.columnconfigure(1, weight=1)
        problem = None
        if self.ctx.get("kind") != "Episode":
            problem = "Open an episode project (made by CreateNewEpisode)."
        elif not self.clips:
            problem = "Select clips on SourceFragments or ReconstructedFragments."
        if problem:
            ttk.Label(frm, text=problem, foreground="#a00").grid(row=0, column=0, columnspan=2, sticky="w")
            ttk.Button(frm, text="Close", command=self.cancel).grid(row=1, column=1, sticky="e", pady=8)
            core.bring_to_front(self)
            return
        lines = ["%s  %s  %.1f s" % (c["track"], os.path.basename(c["path"])[:40], (c["re"] - c["rs"]) / fps) for c in self.clips]
        ttk.Label(frm, text="Clips:\n" + "\n".join(lines), justify="left").grid(row=0, column=0, columnspan=2, sticky="w")
        main = core.pipeline(self.ctx).get("MainLanguage") or "Ru"
        ttk.Label(frm, text="Language").grid(row=1, column=0, sticky="w", pady=(8, 4))
        self.lang = tk.StringVar(value=next(l for l in core.LANGS if l != main))
        cb = ttk.Combobox(frm, textvariable=self.lang, values=[l for l in core.LANGS if l != main], state="readonly", width=8)
        cb.grid(row=1, column=1, sticky="w", pady=(8, 4))
        cb.bind("<<ComboboxSelected>>", lambda e: self.lang_changed())
        self.fcfg = fish().load_config(self.ctx)
        ttk.Label(frm, text="Voice").grid(row=2, column=0, sticky="w", pady=4)
        self.voice = tk.StringVar()
        ttk.Combobox(frm, textvariable=self.voice, values=list(self.fcfg["voices"]), state="readonly", width=20).grid(
            row=2, column=1, sticky="w", pady=4)
        ttk.Label(frm, text="Audio goes to the %s track under each clip (old dub there is replaced)." % TRACK,
                  foreground="#666").grid(row=3, column=0, columnspan=2, sticky="w")
        self.log = tk.Text(frm, width=72, height=10, state="disabled", wrap="word")
        self.log.grid(row=4, column=0, columnspan=2, sticky="nsew", pady=6)
        frm.rowconfigure(4, weight=1)
        btns = ttk.Frame(frm)
        btns.grid(row=5, column=0, columnspan=2, sticky="e")
        ttk.Button(btns, text="Cancel", command=self.cancel).pack(side="right", padx=(6, 0))
        self.go = ttk.Button(btns, text="Dub", command=self.start)
        self.go.pack(side="right")
        self.bind("<Escape>", lambda e: self.cancel())
        self.lang_changed()
        core.bring_to_front(self)

    def lang_changed(self):
        self.voice.set(fish().voice_for(self.fcfg, self.ctx, self.lang.get()))

    def say(self, text):
        def put():
            self.log.config(state="normal")
            self.log.insert("end", text + "\n")
            self.log.see("end")
            self.log.config(state="disabled")
        self.svc.later(put)

    def start(self):
        self.go.state(["disabled"])
        lang, voice = self.lang.get(), self.voice.get()
        ctx = dict(self.ctx, lang=lang)
        res = {}

        def work():
            rows, warn = [], []
            try:
                for c in self.clips:
                    key, tr = transcript_for(ctx, c, self.say)
                    info = dub_clip(ctx, lang, key, tr, (c["re"] - c["rs"]) / self.fps, voice, self.say)
                    rows.append((c["rs"], c["re"], info["AudioPath"], " / ".join(p["text"] for p in info["Phrases"])[:1500]))
                    warn += ["%s: %s" % (key, w) for w in info["Warnings"]]
                    self.say("%s: done (%d phrases)" % (key, len(info["Phrases"])))
                res["rows"], res["warn"] = rows, warn
            except Exception as e:
                core.log_error("clip dubber")
                res["error"] = str(e)

        def wait():
            if not res:
                return self.after(300, wait)
            if "error" in res:
                self.go.state(["!disabled"])
                return messagebox.showerror(TITLE, res["error"][:800], parent=self)
            self.answered = True
            core.answer(self.req_id, {"k": core.records(res["rows"]), "t": TRACK})
            if res["warn"]:
                messagebox.showwarning(TITLE, "Dubbed with warnings:\n" + "\n".join(res["warn"][:12]), parent=self)
            self.destroy()

        threading.Thread(target=work, daemon=True).start()
        wait()

    def cancel(self):
        if not self.answered:
            self.answered = True
            core.answer(self.req_id)
        self.destroy()


def handle(svc, kind, parts):
    # CLIPDUB_REQ id project timeline fps clips
    if kind == "CLIPDUB_REQ" and len(parts) >= 6:
        DubWindow(svc, parts[1], parts[2], parts[3], float(parts[4] or 25), parse_clips(parts[5]))
