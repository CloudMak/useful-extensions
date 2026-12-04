# AiVideoReconstructor - core steps. Every step reads/writes JSON files in a run folder, so each one
# can be run (and re-run) on its own from the command line or from the helper window:
#   clips.json  -> 1 extract  -> subtitles.json (+ .srt)
#   subtitles   -> 2 scenario -> scenario.json   (OpenAI; mode keep | rewrite)
#   scenario    -> 3 generate -> actor.png / background.png (OpenAI image) + heygen_jobs.json (HeyGen POST /v3/videos)
#   jobs        -> 4 download -> videos\scene_NN.mp4 + videos.json
#   videos.json -> 5 place    -> done by the Resolve script (plan: `python ai_reconstructor.py place --run DIR`)
import argparse, datetime, hashlib, json, os, re, shutil, subprocess, sys, time, urllib.error, urllib.parse, urllib.request, wave

_HERE = os.path.dirname(os.path.abspath(__file__))
for _p in (os.path.join(_HERE, "..", "..", "PipelineService"), os.path.join(_HERE, "..", "Pipeline")):
    if os.path.isfile(os.path.join(_p, "pipeline_core.py")) and os.path.abspath(_p) not in sys.path:
        sys.path.insert(0, os.path.abspath(_p))
import pipeline_core as pcore  # noqa: E402

PLUGIN = "AiVideoReconstructor"
APP_DIR = pcore.Paths.plugin_dir(PLUGIN)   # Documents\DaVinci\Plugins\AiVideoReconstructor
CONFIG = pcore.base_file(PLUGIN)          # BasePluginDefaultSettings.json ({"AiVideoReconstructor": {...}})
ACTOR_CACHE = os.path.join(APP_DIR, "actor_cache.json")
STS_VOICES = os.path.join(APP_DIR, "sts_voices.json")  # avatar voice id -> instant voice cloned from it (speech to speech)
OAUTH_FILE = os.path.join(APP_DIR, "heygen_oauth.json")  # web-plan sign-in: client id + access/refresh tokens
UA = "AiVideoReconstructor/1.0 (DaVinci Resolve plugin)"  # HeyGen's firewall rejects Python's default User-Agent  # actor images, HeyGen assets and photo avatars reused across runs
MODELS = os.path.join(APP_DIR, "models")
SUBS_MODELS = os.path.join(pcore.Paths.plugin_dir("AutoSubtitles"), "models")  # reuse AutoSubtitles' models
HEYGEN = "https://api.heygen.com"
STEPS = ["1 Extract subtitles", "2 Create scenario (OpenAI)", "3 Generate actor + videos (HeyGen)", "4 Download videos", "5 Place on timeline"]
STEP_INPUT = {1: "clips.json", 2: "subtitles.json", 3: "scenario.json", 4: "heygen_jobs.json", 5: "videos.json"}
FORMATS = ["Online webinar", "Offline conference", "Studio interview", "Podcast studio", "Vlog / street"]
ORIENTATIONS = ["Auto (avatar)", "Auto (timeline)", "Vertical 9:16", "Horizontal 16:9"]
HEYGEN_ACCESS = {"Web plan (sign in, plan credits)": "oauth", "API key (USD wallet)": "api_key"}
ENGINES = {"Avatar III": "avatar_iii", "Avatar IV": "avatar_iv"}  # gestures/mimics (motion_prompt) need Avatar IV; III is cheaper
AI_ACTOR = "AI actor (from prompt)"
DEFAULTS = {
    "openai_api_key": "",
    "openai_model": "gpt-4.1",
    "image_model": "gpt-image-2",
    "format": "Online webinar",
    "orientation": "Auto (avatar)",
    "engine": "Avatar IV",
    "actor_prompt": "",
    "scene_prompt": "",
    "heygen_api_key": "",
    "heygen_access": "api_key",      # "oauth": signed in to the web plan (billed in plan credits) | "api_key": USD API wallet
    "avatars": {},            # name -> HeyGen look id (avatar_id)
    "avatar": AI_ACTOR,
    "voices": {"Avatar default": ""},  # name -> HeyGen voice id ("" = the avatar's default voice)
    "voice": "Avatar default",
    "resolution": "1080p",
    "mode": "keep",
    "rewrite_instructions": "",
    "min_scene_seconds": 6,
    "max_scene_seconds": 20,
    "whisper_model": "medium",
    "verbatim": False,              # verbatim subtitles: fillers, stutters, pauses, intonation, stress
    "verbatim_model": "large-v3",
    "verbatim_pause": 0.6,          # s: pause that ends a cue and gets "…"
    "verbatim_stutter_gap": 0.4,    # s: same word repeated faster than this -> "я-я-я"
    "verbatim_rise": 1.12,          # tail F0 / phrase F0 >= this -> " ↗"
    "verbatim_fall": 0.88,          # tail F0 / phrase F0 <= this -> " ↘"
    "verbatim_rise_mark": "↗",      # marks written into the subtitles (Arial has no ↗/↘ - use ↑/↓ if Resolve hides them)
    "verbatim_fall_mark": "↘",
    "verbatim_stress_db": 6.0,      # word louder than the phrase average by this -> CAPS
    "verbatim_max_chars": 42,
    "verbatim_max_seconds": 5.0,
    "verbatim_accent_st": 2.5,       # word F0 peak above the other words by this many semitones -> CAPS
    "verbatim_fast_sps": 6.5,        # syllables per second -> "быстро" / "медленно"
    "verbatim_slow_sps": 3.5,
    "verbatim_monotone_st": 3.0,     # pitch range of a line (p10..p90, semitones) -> "монотонно" / "живо"
    "verbatim_lively_st": 8.0,
    "verbatim_stretch": 1.8,         # word duration per letter vs the speaker's median -> "ну-у"
    "verbatim_fade_db": 6.0,         # last word quieter than the rest by this -> "затихает"
    "verbatim_breathy_hnr": 7.0,     # harmonics-to-noise below this (dB) -> "шёпот"
    "verbatim_tense_jitter": 0.02,   # jitter / shimmer above these -> "напряжённо"
    "verbatim_tense_shimmer": 0.12,
    "verbatim_events": True,         # laughter, sighs, coughs, gasps, whispering (AudioSet AST model)
    "verbatim_events_model": "MIT/ast-finetuned-audioset-10-10-0.4593",
    "verbatim_event_threshold": 0.3,
    "verbatim_emotion": True,        # emotion of every line (speech emotion model)
    "verbatim_emotion_model": "auto",  # auto: Russian DUSHA HuBERT for ru, superb/hubert-large-superb-er otherwise
    "verbatim_tags_in_srt": True,    # second subtitle line: [быстро · живо · радость]
    "verbatim_follow_tempo": True,   # HeyGen voice speed from the speaker's tempo
    "verbatim_reference_sps": 5.5,   # tempo that means voice speed 1.0
    "voice_speed": "",               # fixed HeyGen voice speed 0.5-1.5; empty = from the speaker's tempo (needs a chosen voice)
    "keep_pauses": False,            # False: the AI video is one piece of speech, no <break> pauses
    "reuse_actor": True,
    "emotional_voice": True,         # speech made by HeyGen Voice with audio tags ([excited], [laughs]...), the avatar lip-syncs it
    "voice_model": "heygen-voice-1", # HeyGen Voice TTS model (heygen-voice-1 | heygen-voice-1-turbo | heygen-voice-1-turbo-free)
    "scene_background": False,       # HeyGen avatar: replace its own background with an image drawn from the Scene prompt             # same actor/scene prompts, format and frame -> same actor image and HeyGen avatar
    "language": "ru",
    "device": "cpu",
    "output_root": os.path.join(os.path.expanduser("~"), "Videos"),
}


class Cancelled(Exception):
    pass


def load_config(ctx=None):
    cfg = pcore.plugin_config(PLUGIN, DEFAULTS, ctx)
    if not cfg["openai_api_key"]:
        cfg["openai_api_key"] = pcore.pipeline(ctx).get("OpenAiApiKey", "")
    if not cfg["openai_api_key"]:
        cfg["openai_api_key"] = os.environ.get("OPENAI_API_KEY", "")
    return cfg


def save_config(cfg):
    pcore.save_plugin_config(PLUGIN, cfg)


def safe_name(s, limit=80):
    s = re.sub(r'[<>:"/\\|?*\x00-\x1f]+', " ", str(s)).strip().rstrip(".")
    return re.sub(r"\s+", " ", s)[:limit].strip() or "untitled"


def runs_root(cfg, project):
    """Episode's AiReconstruction folder for pipeline projects, else the old Videos/Projects/<project> place."""
    ctx = pcore.context(project)
    if ctx.get("folder"):
        return os.path.join(ctx["folder"], "AiReconstruction")
    return os.path.join(cfg["output_root"], "Projects", safe_name(project, 120), "AiVideoReconstructor")


def new_run_dir(cfg, project, timeline):
    stamp = datetime.datetime.now().strftime("%Y%m%d_%H%M%S")
    path = os.path.join(runs_root(cfg, project), f"{safe_name(timeline, 40)}_{stamp}")
    os.makedirs(path, exist_ok=True)
    return path


def list_runs(cfg, project):
    root = runs_root(cfg, project)
    if not os.path.isdir(root):
        return []
    runs = [os.path.join(root, d) for d in os.listdir(root) if os.path.isfile(os.path.join(root, d, "clips.json"))]
    return sorted(runs, key=os.path.getmtime, reverse=True)


def last_done_step(run):
    """Highest step whose output exists (0 = only clips.json)."""
    done = 0
    for n in (1, 2, 3, 4):
        if os.path.isfile(os.path.join(run, STEP_INPUT[n + 1])):
            done = n
    return done


def read_json(run, name):
    path = os.path.join(run, name)
    if not os.path.isfile(path):
        raise RuntimeError(f"{name} not found in {run} - run the previous step first.")
    with open(path, encoding="utf-8") as f:
        return json.load(f)


def write_json(run, name, data):
    tmp = os.path.join(run, name + ".tmp")
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)
    os.replace(tmp, os.path.join(run, name))
    return os.path.join(run, name)


def no_window():
    return {"creationflags": 0x08000000} if os.name == "nt" else {}


def tool(name):
    exe = shutil.which(name)
    if not exe:
        raise RuntimeError(f"{name} not found on PATH (install FFmpeg: winget install Gyan.FFmpeg).")
    return exe


def check_cancel(cancel):
    if cancel is not None and cancel.is_set():
        raise Cancelled()


# ---------- run creation ----------

def write_clips(run, project, timeline, fps, width, height, track, clips):
    """clips: [{path, source_in (s), duration (s), record_start, record_end (timeline frames or None)}]."""
    return write_json(run, "clips.json", {
        "project": project, "timeline": timeline, "fps": fps, "width": width, "height": height,
        "track": track, "clips": clips,
    })


def probe_duration(path):
    out = subprocess.run([tool("ffprobe"), "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0", path],
                         capture_output=True, text=True, **no_window())
    try:
        return float(out.stdout.strip())
    except ValueError:
        raise RuntimeError(f"ffprobe could not read {path}: {out.stderr.strip()[:300]}")


def new_run_from_files(cfg, files, project="Test", fps=25.0, width=1080, height=1920):
    """Test run without Resolve: the files play one after another from their start.
    record_start is None, so step 5 places the result at the playhead."""
    run = new_run_dir(cfg, project, "files")
    clips, pos = [], 0.0
    for p in files:
        d = probe_duration(p)
        clips.append({"path": os.path.abspath(p), "source_in": 0.0, "duration": d, "offset": pos,
                      "record_start": None, "record_end": None})
        pos += d
    write_clips(run, project, "files", fps, width, height, 0, clips)
    return run


def clip_offsets(info):
    """Seconds from the start of the first clip, for every clip."""
    clips, fps = info["clips"], float(info["fps"])
    if clips and clips[0].get("record_start") is not None:
        first = clips[0]["record_start"]
        return [(c["record_start"] - first) / fps for c in clips]
    return [c.get("offset", 0.0) for c in clips]


# ---------- step 1: subtitles with time marks ----------

def whisper_model(cfg, log, name=None):
    from faster_whisper import WhisperModel
    name = name or cfg["whisper_model"]
    src = name
    for base in (SUBS_MODELS, MODELS):
        p = os.path.join(base, name)
        if os.path.isfile(os.path.join(p, "model.bin")):
            src = p
            break
    log(f"Loading speech model {name}...")
    device = cfg.get("device", "cpu")
    return WhisperModel(src, device=device, compute_type="int8" if device == "cpu" else "float16", download_root=MODELS)


def extract_audio(src, start, duration, out):
    os.makedirs(os.path.dirname(out), exist_ok=True)
    r = subprocess.run([tool("ffmpeg"), "-y", "-v", "error", "-ss", f"{start:.3f}", "-t", f"{duration:.3f}", "-i", src,
                        "-vn", "-ac", "1", "-ar", "16000", "-c:a", "pcm_s16le", out], capture_output=True, text=True, **no_window())
    if r.returncode != 0 or not os.path.isfile(out):
        raise RuntimeError(f"ffmpeg could not extract audio from {src}: {r.stderr.strip()[:300]}")


def load_wav16(path):
    import numpy as np
    with wave.open(path) as w:
        return np.frombuffer(w.readframes(w.getnframes()), np.int16).astype(np.float32) / 32768


def srt_time(t):
    ms = int(round(t * 1000))
    return f"{ms // 3600000:02d}:{ms // 60000 % 60:02d}:{ms // 1000 % 60:02d},{ms % 1000:03d}"


def step_extract(run, cfg, log=print, cancel=None):
    # Speech to speech re-voices the original audio: no subtitles, no transcription, no delivery analysis
    # (also when Verbatim is ticked - it only feeds the scenario of the keep / rewrite modes).
    if cfg.get("mode") == "sts":
        info = read_json(run, "clips.json")
        total = round(sum(float(c["duration"]) for c in info["clips"]), 3)
        path = write_json(run, "subtitles.json", {"duration": total, "segments": [], "sts": True})
        log(f"Step 1 done: speech to speech - no transcription needed ({total:.1f} s of speech) -> {path}")
        return path
    if cfg.get("verbatim"):
        return step_extract_verbatim(run, cfg, log, cancel)
    info = read_json(run, "clips.json")
    if not info["clips"]:
        raise RuntimeError("clips.json has no clips.")
    model = whisper_model(cfg, log)
    lang = cfg.get("language") or "auto"
    segments = []
    for i, (c, off) in enumerate(zip(info["clips"], clip_offsets(info)), 1):
        check_cancel(cancel)
        log(f"Clip {i}/{len(info['clips'])}: {os.path.basename(c['path'])} - extracting audio...")
        wav = os.path.join(run, "audio", f"clip_{i:02d}.wav")
        extract_audio(c["path"], float(c["source_in"]), float(c["duration"]), wav)
        log(f"Clip {i}/{len(info['clips'])}: transcribing...")
        segs, _ = model.transcribe(load_wav16(wav), language=None if lang == "auto" else lang, word_timestamps=True,
                                   beam_size=5, vad_filter=False, condition_on_previous_text=False)
        for s in segs:
            check_cancel(cancel)
            words = [w for w in (s.words or []) if w.word.strip()]
            text = "".join(w.word for w in words).strip() or s.text.strip()
            if not text:
                continue
            a = float(words[0].start if words else s.start)
            b = min(float(words[-1].end if words else s.end), float(c["duration"]))
            segments.append({"id": len(segments) + 1, "clip": i, "start": round(off + a, 3), "end": round(off + max(a, b), 3), "text": text,
                             "words": [[w.word, round(off + float(w.start), 3), round(off + float(w.end), 3)] for w in words]})
    if not segments:
        raise RuntimeError("No speech found in the selected clips.")
    with open(os.path.join(run, "subtitles.srt"), "w", encoding="utf-8") as f:
        for s in segments:
            f.write(f"{s['id']}\n{srt_time(s['start'])} --> {srt_time(s['end'])}\n{s['text']}\n\n")
    total = sum(c["duration"] for c in info["clips"])
    path = write_json(run, "subtitles.json", {"duration": round(total, 3), "segments": segments})
    log(f"Step 1 done: {len(segments)} subtitles -> {path}")
    return path


# ---------- step 1, verbatim mode: fillers, stutters, pauses, intonation, stress ----------
# Notation in the subtitle text (and in what OpenAI gets for the scenario):
#   "я-я-я"  stutter (same word repeated with a gap < verbatim_stutter_gap)
#   "…"      pause >= verbatim_pause after the cue
#   " ↗"/" ↘"  rising / falling end of phrase (F0 of the tail vs the whole phrase)
#   CAPS     stressed word (>= verbatim_stress_db louder than the phrase average)

VERBATIM_PROMPTS = {
    "ru": "Ээ… ну, это, как бы… мм, я-я думаю, что, эм, ну да. Хм… а-а, вот.",
    "en": "Umm, let me think like, hmm... Okay, I-I mean, uh, here's what I'm, like, thinking.",
}
SENTENCE_END = re.compile(r"[.!?…]+[\"»”)]*$")


def need_module(name, pip_name):
    try:
        return __import__(name)
    except ImportError:
        raise RuntimeError(f"Verbatim subtitles need the Python module '{name}'. Install it: "
                           f"python -m pip install {pip_name}  (or run install.ps1 again).")


def verbatim_language(cfg, model, audio, log):
    lang = cfg.get("language") or "auto"
    if lang != "auto":
        return lang
    try:
        code, prob, _ = model.detect_language(audio[: 30 * 16000])
        log(f"Detected language: {code} ({prob:.0%})")
        return code
    except Exception:
        return "ru"


def word_core(w):
    """Word without surrounding punctuation, lowercased (for stutter matching)."""
    return re.sub(r"^[^\w]+|[^\w]+$", "", w.strip()).lower()


def merge_stutters(words, max_gap):
    """[(text, s, e, clip, local_s, local_e)] -> same list with "я я я" glued into "я-я-я"."""
    out = []
    for w in words:
        prev = out[-1] if out else None
        core = word_core(w[0])
        if prev and core and core == prev["core"] and w[3] == prev["clip"] and w[1] - prev["e"] < max_gap:
            prev["parts"].append(re.sub(r"[^\w-]+$", "", w[0].strip()) or core)
            prev["tail"] = re.sub(r"^.*?([^\w]*)$", r"\1", w[0].strip())
            prev["e"], prev["le"] = w[2], w[5]
            continue
        word = w[0].strip()
        out.append({"core": core, "parts": [re.sub(r"[^\w-]+$", "", word) or word], "tail": word[len(re.sub(r"[^\w-]+$", "", word)):],
                    "s": w[1], "e": w[2], "clip": w[3], "ls": w[4], "le": w[5]})
    for t in out:
        first = t["parts"][0]
        rest = [p.lower() if p[:1].isupper() and first[:1].isupper() else p for p in t["parts"][1:]]
        t["text"] = "-".join([first] + rest) + t["tail"]
    return out


def split_cues(tokens, cfg):
    """[(cue, reason)]: a cue ends at a pause >= verbatim_pause, a sentence end, a clip change ("phrase end")
    or at max chars / seconds ("length" - the phrase goes on in the next cue, so no intonation mark there)."""
    cues, cur = [], []
    for t in tokens:
        if cur:
            prev = cur[-1]
            text_len = len(" ".join(x["text"] for x in cur + [t]))
            if t["s"] - prev["e"] >= cfg["verbatim_pause"] or t["clip"] != prev["clip"]:
                cues.append((cur, "end"))
                cur = []
            elif text_len > cfg["verbatim_max_chars"] or t["e"] - cur[0]["s"] > cfg["verbatim_max_seconds"]:
                cues.append((cur, "length"))
                cur = []
        cur.append(t)
        if SENTENCE_END.search(t["text"]):
            cues.append((cur, "end"))
            cur = []
    if cur:
        cues.append((cur, "end"))
    return cues


VOWELS = "аеёиоуыэюяaeiouy"
EVENT_GROUPS = {"laugh": ["Laughter", "Giggle", "Snicker", "Belly laugh", "Chuckle, chortle"], "sigh": ["Sigh"],
                "cough": ["Cough", "Throat clearing"], "gasp": ["Gasp"], "whisper": ["Whispering"]}
WORDS = {
    "ru": {"fast": "быстро", "slow": "медленно", "monotone": "монотонно", "lively": "живо", "whisper": "шёпот",
           "tense": "напряжённо", "fade": "затихает", "laugh": "[смех]", "sigh": "[вздох]", "cough": "[кашель]", "gasp": "[ах]",
           "angry": "злость", "positive": "радость", "happy": "радость", "sad": "грусть", "other": "особая эмоция"},
    "en": {"fast": "fast", "slow": "slow", "monotone": "monotone", "lively": "lively", "whisper": "whisper",
           "tense": "tense", "fade": "fading", "laugh": "[laughs]", "sigh": "[sighs]", "cough": "[coughs]", "gasp": "[gasps]",
           "angry": "anger", "positive": "joy", "happy": "joy", "sad": "sadness", "other": "other emotion"},
}
EMOTION_MODELS = {"ru": "xbgoose/hubert-large-speech-emotion-recognition-russian-dusha-finetuned", "": "superb/hubert-large-superb-er"}
DUSHA_LABELS = {0: "neutral", 1: "angry", 2: "positive", 3: "sad", 4: "other"}
EMOTION_ALIASES = {"neu": "neutral", "hap": "happy", "ang": "angry", "sad": "sad"}
_MODELS = {}


def syllables(core):
    return sum(ch in VOWELS for ch in core.lower())


def stretch_word(text):
    """"ну" -> "ну-у", "так" -> "та-ак": doubles the last vowel."""
    pos = [i for i, ch in enumerate(text) if ch.lower() in VOWELS]
    if not pos:
        return text
    i = pos[-1]
    return text[:i + 1] + "-" + text[i].lower() + text[i + 1:]


class Prosody:
    """F0, intensity and voice quality of one clip's audio (praat-parselmouth)."""

    def __init__(self, audio):
        import numpy as np
        pm = need_module("parselmouth", "praat-parselmouth")
        self.pm = pm
        self.snd = pm.Sound(np.asarray(audio, dtype=np.float64), sampling_frequency=16000)
        pitch = self.snd.to_pitch(time_step=0.01, pitch_floor=75, pitch_ceiling=600)
        self.f0_t, self.f0 = pitch.xs(), pitch.selected_array["frequency"]
        inten = self.snd.to_intensity(minimum_pitch=75, time_step=0.01)
        self.db_t, self.db = inten.xs(), inten.values[0]

    def f0_values(self, a, b):
        m = (self.f0_t >= a) & (self.f0_t <= b) & (self.f0 > 0)
        return self.f0[m]

    def f0_median(self, a, b):
        import numpy as np
        v = self.f0_values(a, b)
        return float(np.median(v)) if len(v) >= 3 else None

    def loudness(self, a, b):
        """Energy-average intensity in dB."""
        import numpy as np
        m = (self.db_t >= a) & (self.db_t <= b)
        if not m.any():
            i = int(np.argmin(abs(self.db_t - (a + b) / 2)))
            return float(self.db[i])
        return float(10 * np.log10(np.mean(10 ** (self.db[m] / 10))))

    def voice_quality(self, a, b):
        """(HNR dB, jitter, shimmer) of a stretch of speech; None where Praat can't measure."""
        import math
        import numpy as np
        if b - a < 0.3:
            return None, None, None
        call = self.pm.praat.call
        try:
            part = self.snd.extract_part(from_time=a, to_time=b, preserve_times=False)
            h = part.to_harmonicity_cc(time_step=0.01, minimum_pitch=75)
            vals = h.values[h.values > -199]
            hnr = float(np.mean(vals)) if len(vals) else None
            pp = call(part, "To PointProcess (periodic, cc)", 75, 600)
            jit = call(pp, "Get jitter (local)", 0, 0, 0.0001, 0.02, 1.3)
            shim = call([part, pp], "Get shimmer (local)", 0, 0, 0.0001, 0.02, 1.3, 1.6)
            fix = lambda x: None if x is None or (isinstance(x, float) and math.isnan(x)) else float(x)
            return fix(hnr), fix(jit), fix(shim)
        except Exception:
            return None, None, None


def intonation(cue, pros, cfg):
    a, b = cue[0]["ls"], cue[-1]["le"]
    tail = max(cue[-1]["ls"], b - 0.3)  # the last 0.3 s of the phrase, inside its last word
    whole, end = pros.f0_median(a, b), pros.f0_median(tail, b)
    if not whole or not end:
        return ""
    r = end / whole
    return "rise" if r >= cfg["verbatim_rise"] else "fall" if r <= cfg["verbatim_fall"] else ""


def stressed(cue, pros, cfg):
    """Words that stand out: >= stress_db louder, or with an F0 peak >= accent_st above the other words
    (words of 3+ letters, phrases of 3+ words). Returns {index: "loud" | "pitch" | "loud+pitch"}."""
    import math
    if len(cue) < 3:
        return {}
    db = [pros.loudness(t["ls"], t["le"]) for t in cue]
    med = [pros.f0_median(t["ls"], t["le"]) for t in cue]
    peak = [(max(v) if len(v := pros.f0_values(t["ls"], t["le"])) >= 3 else None) for t in cue]
    found = []
    for i, t in enumerate(cue):
        if sum(ch.isalpha() for ch in t["core"]) <= 2:
            continue
        others = [d for j, d in enumerate(db) if j != i]
        why, score = [], 0.0
        excess = db[i] - sum(others) / len(others)
        if excess >= cfg["verbatim_stress_db"]:
            why.append("loud")
            score = max(score, excess / cfg["verbatim_stress_db"])
        other_f0 = sorted(m for j, m in enumerate(med) if j != i and m)
        if peak[i] and other_f0 and i < len(cue) - 1:  # the last word's pitch is the end intonation (↗/↘), not stress
            st = 12 * math.log2(peak[i] / other_f0[len(other_f0) // 2])
            if st >= cfg["verbatim_accent_st"]:
                why.append("pitch")
                score = max(score, st / cfg["verbatim_accent_st"])
        if why:
            found.append((score, i, "+".join(why)))
    return {i: why for _, i, why in sorted(found, reverse=True)[:2]}  # the two words that stand out most


def measure_cue(cue, pros, cfg, letter_dur):
    """Tempo, pitch range, stretched words, fading end and voice quality of one cue."""
    import math
    import numpy as np
    speech = sum(max(t["le"] - t["ls"], 0.01) for t in cue)
    syl = sum(syllables(t["core"]) for t in cue)
    v = pros.f0_values(cue[0]["ls"], cue[-1]["le"])
    rng = float(12 * math.log2(np.percentile(v, 90) / np.percentile(v, 10))) if len(v) >= 10 else None
    stretched = set()
    for i, t in enumerate(cue):
        letters = sum(ch.isalpha() for ch in t["core"])
        dur = t["le"] - t["ls"]
        if letters and "-" not in t["text"] and dur >= 0.3 and dur / letters >= cfg["verbatim_stretch"] * letter_dur:
            stretched.add(i)
    fade = None
    if len(cue) >= 3:
        db = [pros.loudness(t["ls"], t["le"]) for t in cue]
        fade = db[-1] - sum(db[:-1]) / (len(db) - 1)
    hnr, jit, shim = pros.voice_quality(cue[0]["ls"], cue[-1]["le"])
    return {"rate_sps": round(syl / speech, 2) if syl else None, "pitch_range_st": round(rng, 1) if rng is not None else None,
            "stretched_idx": stretched, "fade_db": round(fade, 1) if fade is not None else None,
            "hnr_db": round(hnr, 1) if hnr is not None else None, "jitter": round(jit, 4) if jit is not None else None,
            "shimmer": round(shim, 4) if shim is not None else None}


def hf_model(name, log):
    """Hugging Face audio classifier (torch + transformers), loaded once."""
    if name not in _MODELS:
        need_module("torch", "torch --index-url https://download.pytorch.org/whl/cpu")
        tr = need_module("transformers", "transformers")
        log(f"Loading {name} (first time: download)...")
        try:
            fe = tr.AutoFeatureExtractor.from_pretrained(name)
        except Exception:
            fe = tr.Wav2Vec2FeatureExtractor.from_pretrained("facebook/hubert-large-ls960-ft")
        model = tr.AutoModelForAudioClassification.from_pretrained(name)
        model.eval()
        _MODELS[name] = (fe, model)
    return _MODELS[name]


def detect_events(audio, cfg, log):
    """[(start, end, kind)] of laughter, sighs, coughs, gasps, whispering in a clip (AudioSet AST, 1 s windows)."""
    import numpy as np
    import torch
    fe, model = hf_model(cfg["verbatim_events_model"], log)
    labels = {v: k for k, v in model.config.id2label.items()}
    groups = {g: [labels[n] for n in names if n in labels] for g, names in EVENT_GROUPS.items()}
    win, hop, sr = 16000, 8000, 16000
    starts = list(range(0, max(len(audio) - win, 0) + 1, hop)) or [0]
    hits = []
    for b in range(0, len(starts), 8):
        chunk = [np.pad(audio[s:s + win], (0, max(0, win - len(audio[s:s + win])))) for s in starts[b:b + 8]]
        with torch.no_grad():
            probs = torch.sigmoid(model(**fe(chunk, sampling_rate=sr, return_tensors="pt")).logits).numpy()
        for s, p in zip(starts[b:b + 8], probs):
            for g, idx in groups.items():
                if idx and float(max(p[i] for i in idx)) >= cfg["verbatim_event_threshold"]:
                    hits.append((s / sr, (s + win) / sr, g))
    events = []
    for a, e, g in sorted(hits, key=lambda h: (h[2], h[0])):
        if events and events[-1][2] == g and a <= events[-1][1]:
            events[-1] = (events[-1][0], max(events[-1][1], e), g)
        else:
            events.append((a, e, g))
    return sorted(events)


def classify_emotion(audio, cfg, lang, log):
    """(label, score) of a stretch of speech, label in neutral / angry / positive / happy / sad / other."""
    import torch
    name = cfg["verbatim_emotion_model"]
    if name in ("", "auto"):
        name = EMOTION_MODELS.get(lang, EMOTION_MODELS[""])
    fe, model = hf_model(name, log)
    with torch.no_grad():
        p = torch.softmax(model(**fe(audio, sampling_rate=16000, return_tensors="pt")).logits, dim=-1)[0]
    i = int(p.argmax())
    label = str(model.config.id2label.get(i, i)).lower()
    if label.startswith("label_") and "dusha" in name:
        label = DUSHA_LABELS.get(i, label)
    return EMOTION_ALIASES.get(label, label), float(p[i])


def cue_tags(m, cfg, words):
    tags = []
    if m["rate_sps"] is not None:
        if m["rate_sps"] >= cfg["verbatim_fast_sps"]:
            tags.append(words["fast"])
        elif m["rate_sps"] <= cfg["verbatim_slow_sps"]:
            tags.append(words["slow"])
    if m["pitch_range_st"] is not None:
        if m["pitch_range_st"] <= cfg["verbatim_monotone_st"]:
            tags.append(words["monotone"])
        elif m["pitch_range_st"] >= cfg["verbatim_lively_st"]:
            tags.append(words["lively"])
    if (m["hnr_db"] is not None and m["hnr_db"] < cfg["verbatim_breathy_hnr"]) or m.get("whisper"):
        tags.append(words["whisper"])
    if (m["jitter"] or 0) > cfg["verbatim_tense_jitter"] or (m["shimmer"] or 0) > cfg["verbatim_tense_shimmer"]:
        tags.append(words["tense"])
    if m["fade_db"] is not None and m["fade_db"] <= -cfg["verbatim_fade_db"]:
        tags.append(words["fade"])
    if m.get("emotion") and m["emotion"] != "neutral" and (m.get("emotion_score") or 0) >= 0.5:
        tags.append(words.get(m["emotion"], m["emotion"]))
    return tags


def build_verbatim_cue(cue, pros, cfg, pause_after, phrase_end=True, m=None, events=(), words=None):
    """m = measure_cue(...) (+ emotion, whisper); events = [(word index after which, time, kind)] (-1 = before the cue)."""
    words = words or WORDS["ru"]
    m = m or {"stretched_idx": set()}
    tone = intonation(cue, pros, cfg) if phrase_end else ""
    loud = stressed(cue, pros, cfg)
    toks = []
    for i, t in enumerate(cue):
        w = stretch_word(t["text"]) if i in m.get("stretched_idx", ()) else t["text"]
        toks.append(w.upper() if i in loud else w)
    for after in sorted({e[0] for e in events}, reverse=True):
        for _, kind in sorted(((t, k) for a, t, k in events if a == after), reverse=True):
            toks.insert(after + 1, words[kind])
    marked = " ".join(toks)
    spoken = " ".join(t["text"] for t in cue)
    if pause_after:
        marked = re.sub(r"[.,;:…]+$", "", marked) + "…"
    if tone:
        marked += " " + (cfg.get("verbatim_rise_mark") or "↗" if tone == "rise" else cfg.get("verbatim_fall_mark") or "↘")
        base = re.sub(r"[.,;:…]+$", "", spoken)
        if tone == "rise" and not base.endswith(("?", "!")):
            spoken = base + "?"
        elif tone == "fall" and not base.endswith(("?", "!", ".")):
            spoken = base + "."
    tags = cue_tags({**{"rate_sps": None, "pitch_range_st": None, "hnr_db": None, "jitter": None, "shimmer": None, "fade_db": None}, **m}, cfg, words)
    out = {"text": marked, "spoken": spoken, "intonation": tone, "pause_after": pause_after, "tags": tags,
           "stressed": [cue[i]["text"] for i in sorted(loud)], "stress_kind": [loud[i] for i in sorted(loud)],
           "stretched": [cue[i]["text"] for i in sorted(m.get("stretched_idx", ()))],
           "events": [words[k] for _, _, k in sorted(events, key=lambda e: e[1])]}
    for k in ("rate_sps", "pitch_range_st", "fade_db", "hnr_db", "jitter", "shimmer", "emotion", "emotion_score"):
        out[k] = m.get(k)
    return out


def place_events(cues, events_by_clip):
    """{cue index: [(word index after which, time, kind)]} for laughter / sighs / coughs / gasps (inside a line: after the
    word before it; between lines: at the end of the nearer line or the start of the next); whisper -> cue indexes."""
    placed, whisper = {}, set()
    for clip, events in events_by_clip.items():
        idx = [n for n, (cue, _) in enumerate(cues) if cue[0]["clip"] == clip]
        if not idx:
            continue
        for a, b, kind in events:
            c = (a + b) / 2
            if kind == "whisper":
                whisper.update(n for n in idx if cues[n][0][0]["ls"] < b and cues[n][0][-1]["le"] > a)
                continue
            inside = [n for n in idx if cues[n][0][0]["ls"] <= c <= cues[n][0][-1]["le"]]
            if inside:
                cue = cues[inside[0]][0]
                spot = (inside[0], max([i for i, t in enumerate(cue) if t["le"] <= c] or [-1]))
            else:
                prev = [n for n in idx if cues[n][0][-1]["le"] < c]
                nxt = [n for n in idx if cues[n][0][0]["ls"] > c]
                if prev and (not nxt or c - cues[prev[-1]][0][-1]["le"] <= cues[nxt[0]][0][0]["ls"] - c):
                    spot = (prev[-1], len(cues[prev[-1]][0]) - 1)
                else:
                    spot = (nxt[0], -1)
            placed.setdefault(spot[0], []).append((spot[1], round(c, 2), kind))
    return placed, whisper


def step_extract_verbatim(run, cfg, log=print, cancel=None):
    import numpy as np
    info = read_json(run, "clips.json")
    if not info["clips"]:
        raise RuntimeError("clips.json has no clips.")
    need_module("faster_whisper", "faster-whisper")
    need_module("numpy", "numpy")
    need_module("parselmouth", "praat-parselmouth")
    if cfg.get("verbatim_events") or cfg.get("verbatim_emotion"):
        need_module("torch", "torch --index-url https://download.pytorch.org/whl/cpu")
        need_module("transformers", "transformers")
    model = whisper_model(cfg, log, cfg["verbatim_model"])
    segments, lang = [], None
    clips = list(zip(info["clips"], clip_offsets(info)))
    words, audio_by_clip = [], {}
    for i, (c, off) in enumerate(clips, 1):
        check_cancel(cancel)
        log(f"Clip {i}/{len(clips)}: {os.path.basename(c['path'])} - extracting audio...")
        wav = os.path.join(run, "audio", f"clip_{i:02d}.wav")
        extract_audio(c["path"], float(c["source_in"]), float(c["duration"]), wav)
        audio = load_wav16(wav)
        audio_by_clip[i] = audio
        lang = lang or verbatim_language(cfg, model, audio, log)
        log(f"Clip {i}/{len(clips)}: verbatim transcription ({cfg['verbatim_model']}, {lang})...")
        segs, _ = model.transcribe(audio, language=lang, word_timestamps=True, beam_size=5, vad_filter=False,
                                   condition_on_previous_text=False, suppress_tokens=[],
                                   initial_prompt=VERBATIM_PROMPTS.get(lang, VERBATIM_PROMPTS["en"]))
        dur = float(c["duration"])
        for s in segs:
            check_cancel(cancel)
            for w in s.words or []:
                if w.word.strip():
                    ls, le = float(w.start), min(float(w.end), dur)
                    words.append((w.word, round(off + ls, 3), round(off + max(ls, le), 3), i, ls, max(ls, le)))
    if not words:
        raise RuntimeError("No speech found in the selected clips.")
    vocab = WORDS.get(lang, WORDS["en"])
    log("Measuring pauses, intonation, stress, tempo, pitch range, voice quality...")
    pros = {i: Prosody(a) for i, a in audio_by_clip.items()}
    tokens = merge_stutters(words, cfg["verbatim_stutter_gap"])
    per_letter = [(t["le"] - t["ls"]) / n for t in tokens if (n := sum(ch.isalpha() for ch in t["core"])) and "-" not in t["text"]]
    letter_dur = float(np.median(per_letter)) if per_letter else 0.08
    cues = split_cues(tokens, cfg)
    events_by_clip = {}
    if cfg.get("verbatim_events"):
        for i, a in audio_by_clip.items():
            check_cancel(cancel)
            log(f"Clip {i}: listening for laughter, sighs, coughs, whispering...")
            events_by_clip[i] = detect_events(a, cfg, log)
    placed, whisper = place_events(cues, events_by_clip)
    for n, (cue, reason) in enumerate(cues):
        check_cancel(cancel)
        nxt = cues[n + 1][0][0]["s"] if n + 1 < len(cues) else None
        pause_after = nxt is not None and nxt - cue[-1]["e"] >= cfg["verbatim_pause"]
        p = pros[cue[0]["clip"]]
        m = measure_cue(cue, p, cfg, letter_dur)
        m["whisper"] = n in whisper
        if cfg.get("verbatim_emotion"):
            a, b = cue[0]["ls"], cue[-1]["le"]
            if b - a < 1.0:  # too short to judge alone: take 1 s around it
                mid = (a + b) / 2
                a, b = max(0.0, mid - 0.5), mid + 0.5
            if n == 0 or n % 4 == 0:
                log(f"Recognizing emotions... {n + 1}/{len(cues)}")
            m["emotion"], m["emotion_score"] = classify_emotion(audio_by_clip[cue[0]["clip"]][int(a * 16000):int(b * 16000)], cfg, lang, log)
            m["emotion_score"] = round(m["emotion_score"], 2)
        seg = build_verbatim_cue(cue, p, cfg, pause_after, reason == "end", m, placed.get(n, []), vocab)
        seg.update(id=n + 1, clip=cue[0]["clip"], start=cue[0]["s"], end=cue[-1]["e"],
                   words=[[" " + t["text"], t["s"], t["e"]] for t in cue])
        segments.append({k: seg[k] for k in ("id", "clip", "start", "end", "text", "spoken", "tags", "intonation", "pause_after",
                                             "stressed", "stress_kind", "stretched", "events", "rate_sps", "pitch_range_st",
                                             "fade_db", "hnr_db", "jitter", "shimmer", "emotion", "emotion_score", "words")})
    srt = os.path.join(run, "subtitles.srt")
    with open(srt, "w", encoding="utf-8") as f:
        for s in segments:
            body = s["text"] + (f"\n[{' · '.join(s['tags'])}]" if cfg.get("verbatim_tags_in_srt", True) and s["tags"] else "")
            f.write(f"{s['id']}\n{srt_time(s['start'])} --> {srt_time(s['end'])}\n{body}\n\n")
    project_srt = os.path.join(os.path.dirname(runs_root(cfg, info.get("project", "Untitled"))),
                               f"{safe_name(info.get('timeline', 'Timeline'), 60)} verbatim.srt")
    os.makedirs(os.path.dirname(project_srt), exist_ok=True)
    shutil.copyfile(srt, project_srt)
    total = sum(c["duration"] for c in info["clips"])
    rates = [s["rate_sps"] for s in segments if s["rate_sps"]]
    ranges = [s["pitch_range_st"] for s in segments if s["pitch_range_st"] is not None]
    path = write_json(run, "subtitles.json", {"duration": round(total, 3), "verbatim": True, "language": lang, "srt": project_srt,
                                               "rate_median": round(float(np.median(rates)), 2) if rates else None,
                                               "pitch_range_median": round(float(np.median(ranges)), 1) if ranges else None,
                                               "events": {str(k): v for k, v in events_by_clip.items()}, "segments": segments})
    log(f"Step 1 done (verbatim): {len(segments)} subtitles -> {project_srt}")
    return path


def srt_plan(run):
    """Answer for Resolve that only puts the verbatim SRT on the subtitle track."""
    info = read_json(run, "clips.json")
    return {"base_record_frame": info["clips"][0].get("record_start"), "track": info.get("track") or 0,
            "fps": float(info["fps"]), "items": [], "srt": subtitle_srt(run)}


def subtitle_srt(run):
    """The verbatim SRT to put on the timeline, if step 1 made one."""
    try:
        subs = read_json(run, "subtitles.json")
    except RuntimeError:
        return None
    p = subs.get("srt")
    return p if subs.get("verbatim") and p and os.path.isfile(p) else None


# ---------- usage: tokens and money spent per run (usage.json) ----------

USAGE_RUN = {"run": None}  # the run whose usage OpenAI/HeyGen calls are counted to


def load_usage(run):
    try:
        with open(os.path.join(run, "usage.json"), encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return {"openai_chat": {}, "openai_image": {}, "heygen": {}}


def add_usage(run, section, key=None, **vals):
    if not run or not os.path.isdir(run):
        return
    u = load_usage(run)
    d = u.setdefault(section, {})
    if key:
        d = d.setdefault(key, {})
    for k, v in vals.items():
        if k.startswith("set_"):
            d[k[4:]] = v
        elif v is not None:
            d[k] = round(d.get(k, 0) + v, 3)
    write_json(run, "usage.json", u)


def record_openai(path, body, resp):
    u = resp.get("usage") or {}
    run, model = USAGE_RUN["run"], body.get("model", "?")
    if path == "/chat/completions":
        add_usage(run, "openai_chat", model, calls=1, input_tokens=u.get("prompt_tokens", u.get("input_tokens", 0)),
                  output_tokens=u.get("completion_tokens", u.get("output_tokens", 0)))
    elif path == "/images/generations":
        add_usage(run, "openai_image", model, images=len(resp.get("data") or []), input_tokens=u.get("input_tokens", 0),
                  output_tokens=u.get("output_tokens", 0))


def heygen_balance(cfg, run):
    """Wallet balance before the first and after the latest HeyGen call of the run -> real money spent."""
    try:
        me = heygen(cfg, "GET", "/v3/users/me").get("data", {})
    except Exception:
        return
    bal = (me.get("wallet") or {}).get("remaining_balance")
    cred = ((((me.get("subscription") or {}).get("credits") or {}).get("premium_credits")) or {}).get("remaining")
    h = load_usage(run).get("heygen", {})
    vals = {"set_billing_type": me.get("billing_type")}
    if bal is not None:
        vals["set_balance_last"] = bal
        if "balance_start" not in h:
            vals["set_balance_start"] = bal
    if cred is not None:
        vals["set_credits_last"] = cred
        if "credits_start" not in h:
            vals["set_credits_start"] = cred
    add_usage(run, "heygen", **vals)


def usage_report(run):
    u = load_usage(run)
    lines = []
    for model, d in u.get("openai_chat", {}).items():
        lines.append(f"OpenAI {model}: {d.get('calls', 0):g} call(s), {d.get('input_tokens', 0):,.0f} input + {d.get('output_tokens', 0):,.0f} output tokens")
    for model, d in u.get("openai_image", {}).items():
        lines.append(f"OpenAI {model}: {d.get('images', 0):g} image(s), {d.get('input_tokens', 0):,.0f} input + {d.get('output_tokens', 0):,.0f} output tokens")
    h = u.get("heygen", {})
    if h:
        parts = [f"{h.get('videos_submitted', 0):g} video(s) submitted", f"{h.get('video_seconds', 0):g} s downloaded"]
        if h.get("sts_calls"):
            parts.append(f"speech to speech {h.get('sts_seconds', 0):g} s")
        if h.get("tts_calls"):
            parts.append(f"{h['tts_calls']:g} emotional voice track(s), {h.get('tts_seconds', 0):g} s")
        if h.get("photo_avatars"):
            parts.append(f"{h['photo_avatars']:g} photo avatar(s)")
        ca, cb = h.get("credits_start"), h.get("credits_last")
        if ca is not None and cb is not None:
            parts.append(f"plan credits {ca:g} -> {cb:g} (spent {ca - cb:g})")
        a, b = h.get("balance_start"), h.get("balance_last")
        if a is not None and b is not None:
            parts.append(f"wallet ${a:.2f} -> ${b:.2f} (spent ${a - b:.2f})")
        elif h.get("billing_type") and ca is None:
            parts.append(f"billing: {h['billing_type']} (no balance to compare)")
        lines.append("HeyGen: " + ", ".join(parts))
    return lines or ["Nothing spent yet (step 1 runs locally for free)."]


# ---------- step 2: scenario (OpenAI) ----------

def openai_post(cfg, path, body, timeout=300):
    if not cfg.get("openai_api_key"):
        raise RuntimeError("OpenAI API key is empty (Settings).")
    req = urllib.request.Request("https://api.openai.com/v1" + path, data=json.dumps(body).encode("utf-8"),
                                 headers={"Authorization": "Bearer " + cfg["openai_api_key"], "Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            resp = json.load(r)
    except urllib.error.HTTPError as e:
        raise RuntimeError(f"OpenAI {e.code}: {e.read().decode('utf-8', 'replace')[:400]}")
    record_openai(path, body, resp)
    return resp


def openai_json(cfg, system, user):
    r = openai_post(cfg, "/chat/completions", {"model": cfg["openai_model"], "response_format": {"type": "json_object"},
                                               "messages": [{"role": "system", "content": system}, {"role": "user", "content": user}]})
    return json.loads(r["choices"][0]["message"]["content"])


def brief(cfg, info=None):
    """The production brief: what the AI video should look like."""
    return {"format": cfg["format"], "orientation": orientation_name(cfg, info), "engine": cfg["engine"],
            "actor": cfg["actor_prompt"].strip(), "scene": cfg["scene_prompt"].strip()}


_LOOK_SHAPE = {}


def avatar_aspect(cfg):
    """9:16 / 16:9 from the chosen HeyGen avatar's own picture (preferred_orientation or image size); None if unknown."""
    look = cfg["avatars"].get(cfg.get("avatar"), "")
    if not look or cfg.get("avatar") == AI_ACTOR:
        return None
    if look not in _LOOK_SHAPE:
        try:
            d = heygen(cfg, "GET", f"/v3/avatars/looks/{look}").get("data", {})
            o = str(d.get("preferred_orientation") or "").lower()
            w, h = d.get("image_width") or 0, d.get("image_height") or 0
            _LOOK_SHAPE[look] = ("16:9" if o == "landscape" else "9:16" if o == "portrait" else
                                 "16:9" if w > h else "9:16" if h > w else None)
        except Exception:
            _LOOK_SHAPE[look] = None
    return _LOOK_SHAPE[look]


def aspect_ratio(cfg, info):
    o = cfg.get("orientation", ORIENTATIONS[0])
    if o.startswith("Vertical"):
        return "9:16"
    if o.startswith("Horizontal"):
        return "16:9"
    if o == "Auto (avatar)":
        shape = avatar_aspect(cfg)
        if shape:
            return shape
    return "9:16" if int((info or {}).get("height") or 0) > int((info or {}).get("width") or 0) else "16:9"


def orientation_name(cfg, info):
    return "vertical 9:16" if aspect_ratio(cfg, info) == "9:16" else "horizontal 16:9"


VERBATIM_RULES = (
    "The transcript is VERBATIM, with the speaker's delivery marked: filler sounds and words (ээ, мм, эм, ну, как бы, uh, um, "
    "hmm) = hesitation; \"я-я-я\" = stutter; \"…\" at the end of a line = a pause of 0.6 s or more; \" ↗\" = the phrase ends "
    "with rising intonation (question, expectation, teasing); \" ↘\" = falling intonation (certainty, finality); a word in "
    "CAPS = stressed, said louder. You MUST turn every mark into the HeyGen Avatar III performance: pauses -> <break> tags "
    "in the text and a held look or nod in \"setting\"; ↗/↘ -> the intonation the text must be read with (end the "
    "sentence with ? for ↗, with a firm full stop for ↘) and the matching facial expression in \"emotion\"; CAPS -> an "
    "eyebrow raise, head nod or beat gesture on that exact word in \"gestures\"; stutters and fillers -> a hesitating look "
    "(eyes away, small smile, breath) in \"emotion\". Add \"intonation\" to every scene: how the voice rises and falls.\n"
    "More marks: a drawn-out word like \"ну-у\" / \"та-ак\" = the speaker stretches it (teasing, thinking, intrigue) -> slow "
    "drawl and a knowing look; [смех] / [вздох] / [кашель] / [ах] (or [laughs], [sighs]...) = sounds the speaker made -> a "
    "laugh, smile, sigh or gasp in \"emotion\" and \"setting\" at that moment. A line may end with delivery tags in "
    "brackets measured from the voice: быстро/медленно (tempo), монотонно/живо (pitch range), шёпот, напряжённо, "
    "затихает (fading end), and the recognized emotion (радость, злость, грусть...). Use them: tempo -> pace of the "
    "scene, монотонно/живо -> expressiveness low/high, шёпот/напряжённо/затихает and the emotion -> \"emotion\" and "
    "\"setting\". Never put marks, tags or brackets into the spoken text.\n"
)


VOICE_TAG_RULES = (
    "For every scene also write \"voice_text\": the scene's spoken text exactly as it will be said (the paraphrased "
    "\"text\" in rewrite mode; the original words in keep mode - no CAPS, arrows or [delivery] notes, punctuation instead) "
    "with HeyGen voice audio tags inserted where the delivery calls for them, so the synthetic voice sounds as emotional "
    "as the speaker. A tag is lowercase English in square brackets, no closing tag, and holds until the next tag, e.g.: "
    "emotion [excited] [amused] [annoyed] [confident] [sarcastic] [playful] [surprised] [serious] [warm] [flirtatious] "
    "[mischievous] [enthusiastic] [with a knowing smile] [as if sharing a secret] [in disbelief]; intensity [slightly ...] "
    "[extremely ...]; delivery [whispers] [quietly] [loudly] [hesitates] [stammers] [quickly] [slowly] [trailing off] "
    "[laughing while speaking] [speaking through a smile] [building to a shout] [lowering their voice]; events [laughs] "
    "[chuckles] [giggles] [sighs] [gasps] [exhales] [hmm] [clears throat]. Base the tags on the measured delivery notes "
    "of the lines and on the emotion; put an event tag where the laugh or sigh happens; 1-4 tags per scene, not before "
    "every phrase. Do not change, add or drop any spoken word in voice_text.\n")


def scenario_prompt(cfg, mode, instructions, b, verbatim=False):
    gestures = ENGINES.get(b["engine"]) == "avatar_iv" or cfg["avatar"] == AI_ACTOR
    rules = (
        "You are a director. You turn the transcript of a real talking-head video into a shooting scenario for an AI "
        "avatar video that reconstructs it scene by scene. Input lines: id<TAB>start-end seconds<TAB>text.\n"
        f"Production: format = {b['format']}; frame = {b['orientation']}.\n"
        f"Actor (author's prompt, may be empty): {b['actor'] or '-'}\n"
        f"Scene / background (author's prompt, may be empty): {b['scene'] or '-'}\n"
        "First write \"actor\": one detailed, consistent description of the speaker for an image generator (gender, "
        "age, appearance, hair, clothing, manner) based on the author's prompt, or invented to fit the speech and "
        "the format when it is empty. Write \"scene\": one description of the location, background, light and "
        "camera framing that fits the format and the frame (online webinar = webcam at a desk in a home office or "
        "studio; offline conference = speaker on stage with a microphone, audience and screen behind; adapt other "
        "formats the same way). Keep both identical for the whole video. English.\n"
        "Then group consecutive segments into scenes:\n"
        "- every segment belongs to exactly one scene; scenes are in order and together cover all segments;\n"
        "- a scene ends at the end of a sentence or thought;\n"
        f"- a scene lasts {cfg['min_scene_seconds']}-{cfg['max_scene_seconds']} seconds where possible.\n"
        "For every scene add, in English: \"setting\" - camera and action in this scene (framing, where the actor "
        "looks, what changes); \"emotion\" - facial expression and mimics that match the words; "
    )
    rules += ("\"gestures\" - concrete hand and body movements, timed to the key words; "
              "\"expressiveness\" - low, medium or high.\n" if gestures else
              "\"gestures\" - hand and body movements (for the record; this engine can't animate them); "
              "\"expressiveness\" - low, medium or high.\n")
    fields = '"setting": "...", "emotion": "...", "gestures": "...", "expressiveness": "medium"'
    if verbatim:
        rules += VERBATIM_RULES
        fields += ', "intonation": "..."'
    if cfg.get("emotional_voice"):
        rules += VOICE_TAG_RULES
        fields += ', "voice_text": "..."'
    if mode == "rewrite":
        rules += (
            "Paraphrase the speech for every scene into a new spoken \"text\": same language as the transcript, same "
            "meaning and order of ideas, about the same number of words as the original scene so it fits its duration. "
            "Really reword it: say every sentence in other words - different vocabulary (synonyms), different sentence "
            "structure and word order; never reuse 3 or more consecutive words of the original (names, numbers and fixed "
            "terms excepted). A listener must hear clearly new wording carrying the same ideas. "
            "Change the wording, NOT the manner: keep the speaker's register and style - casual stays casual, slang stays "
            "slang - and keep the speech alive: fillers, hesitations, stutters, repeats and self-corrections stay, placed "
            "where they fit the new wording. Do not clean up, polish or shorten the speech unless the author's extra "
            "instructions ask for it. "
            + ("Mark natural pauses with <break time=\"0.6s\"/> (0.3-2s, spaces around the tag). " if cfg.get("keep_pauses")
               else "The video is ONE continuous take: no pauses and no <break> tags. ") + "No stage directions, emojis or markdown in the text.\n"
        )
        if verbatim:
            rules += ("Keep the speaker's fillers, stutters and stressed words in the paraphrase too (reworded where natural). "
                      "No CAPS and no arrows in the text - express them with punctuation.\n")
        if instructions.strip():
            rules += "Extra instructions from the author (they override the paraphrasing rules above): " + instructions.strip() + "\n"
        rules += 'Return JSON: {"actor": "...", "scene": "...", "scenes": [{"from": first_id, "to": last_id, "text": "...", ' + fields + "}]}"
    else:
        rules += ('Do not change or return any spoken words. Return JSON: {"actor": "...", "scene": "...", '
                  '"scenes": [{"from": first_id, "to": last_id, ' + fields + "}]}")
    return rules


BREAK_RE = re.compile(r'\s*<\s*break\s+time\s*=\s*["\']?\s*([\d.]+)\s*(ms|s)?\s*["\']?\s*/?\s*>\s*', re.I)
PAUSE_RE = re.compile(r"\s*\[\s*(?:pause|пауза)\s*([\d.]*)\s*(?:s|с|sec)?\s*\]\s*", re.I)


def break_tag(sec):
    sec = max(0.2, min(3.0, round(sec, 1)))
    return f' <break time="{sec:g}s"/> '


def clean_breaks(text):
    """HeyGen wants <break time="Xs"/> with spaces around it; [pause 0.5] is accepted too."""
    text = BREAK_RE.sub(lambda m: break_tag(float(m.group(1)) / (1000 if (m.group(2) or "s").lower() == "ms" else 1)), text)
    text = PAUSE_RE.sub(lambda m: break_tag(float(m.group(1) or 0.6)), text)
    return re.sub(r"\s+", " ", text).strip()


def strip_breaks(text):
    """One continuous take: no <break> pauses."""
    return re.sub(r"\s+", " ", BREAK_RE.sub(" ", text)).strip()


def text_with_pauses(segs, min_gap=0.35):
    """Original words with the speaker's real pauses (gaps between words / segments) as break tags.
    Verbatim segments carry "spoken" (fillers and stutters kept, intonation as ? / .): joined with their real pauses."""
    if segs and all("spoken" in s for s in segs):
        parts = []
        for i, s in enumerate(segs):
            if i and s["start"] - segs[i - 1]["end"] >= min_gap:
                parts.append(break_tag(s["start"] - segs[i - 1]["end"]))
            parts.append(s["spoken"])
        return clean_breaks(" ".join(parts))
    words = []
    for s in segs:
        if s.get("words"):
            words += [tuple(w) for w in s["words"]]
        else:
            words.append((s["text"], s["start"], s["end"]))
    out = []
    for i, (w, a, b) in enumerate(words):
        if i and a - words[i - 1][2] >= min_gap:
            out.append(break_tag(a - words[i - 1][2]))
        out.append(w if w[:1].isspace() or not out else " " + w)
    return clean_breaks("".join(out))


def motion_prompt(scene):
    parts = [scene.get("gestures", "").strip().rstrip("."), ("Facial expression: " + scene["emotion"].strip().rstrip(".")) if scene.get("emotion") else ""]
    return ". ".join(p for p in parts if p)[:600]


TAG_RE = re.compile(r"\[[a-z][a-z ,'\-.]{1,60}\]")


def words_of(text):
    return re.findall(r"\w+", TAG_RE.sub(" ", strip_breaks(text)).lower().replace("\u0451", "\u0435"))


def voice_text(tagged, text):
    """The model's text with audio tags, if its words are exactly the scene's words; otherwise the scene text with the
    model's first tag in front (the spoken words never change because of tags)."""
    tagged = re.sub(r"\s+", " ", tagged).strip()
    if tagged and TAG_RE.search(tagged) and words_of(tagged) == words_of(text):
        return strip_breaks(tagged)
    tags = TAG_RE.findall(tagged)
    return (tags[0] + " " + text) if tags else text


def normalize_scenes(raw, segments, mode, cfg=None):
    """Makes the model's grouping valid (ordered, contiguous, covering every segment) and fills times/text."""
    ids = [s["id"] for s in segments]
    by_id = {s["id"]: s for s in segments}
    first, last = ids[0], ids[-1]
    items = []
    for sc in raw if isinstance(raw, list) else []:
        try:
            items.append((int(sc["from"]), int(sc["to"]), sc))
        except (KeyError, TypeError, ValueError):
            continue
    items.sort(key=lambda x: x[0])
    groups, p = [], first
    for f, t, sc in items:
        if p > last:
            break
        t = min(max(t, p), last)
        if t < f and f > p:
            continue
        groups.append([p, t, sc])
        p = t + 1
    if not groups:
        groups = [[first, last, {}]]
    elif p <= last:
        groups[-1][1] = last
    scenes = []
    for n, (f, t, sc) in enumerate(groups, 1):
        segs = [by_id[i] for i in ids if f <= i <= t]
        original = " ".join(s["text"] for s in segs)
        new = str(sc.get("text") or "").strip()
        text = clean_breaks(new) if mode == "rewrite" and new else text_with_pauses(segs)
        if cfg is not None and not cfg.get("keep_pauses"):
            text = strip_breaks(text)
        expr = str(sc.get("expressiveness") or "medium").lower()
        ranges = [x["pitch_range_st"] for x in segs if x.get("pitch_range_st") is not None]
        if cfg is not None and ranges:  # measured pitch range beats the model's guess
            r = sum(ranges) / len(ranges)
            expr = "low" if r <= cfg["verbatim_monotone_st"] else "high" if r >= cfg["verbatim_lively_st"] else "medium"
        scene = {"n": n, "from": f, "to": t, "start": segs[0]["start"], "end": segs[-1]["end"], "original": original, "text": text,
                 "setting": str(sc.get("setting") or ""), "emotion": str(sc.get("emotion") or ""),
                 "gestures": str(sc.get("gestures") or ""), "expressiveness": expr if expr in ("low", "medium", "high") else "medium",
                 "intonation": str(sc.get("intonation") or "")}
        rates = [(x["rate_sps"], x["end"] - x["start"]) for x in segs if x.get("rate_sps")]
        if rates:
            scene["rate_sps"] = round(sum(r * d for r, d in rates) / max(sum(d for _, d in rates), 0.01), 2)
        if ranges:
            scene["pitch_range_st"] = round(sum(ranges) / len(ranges), 1)
        if cfg is not None and cfg.get("emotional_voice"):
            scene["voice_text"] = voice_text(str(sc.get("voice_text") or ""), text)
        scene["motion_prompt"] = motion_prompt(scene)
        scenes.append(scene)
    scenes[0]["start"] = 0.0  # the AI video starts together with the first original clip
    return scenes


def sts_scenario(run, cfg, info, subs, log):
    """Speech to speech: the original voice track is re-voiced, so there is nothing to write - no OpenAI call."""
    b = brief(cfg, info)
    dur = float(subs.get("duration") or sum(float(c["duration"]) for c in info["clips"]))
    actor = b["actor"] or f"A friendly, confident presenter in their 30s, natural look, speaking to camera ({b['format']})."
    scene = {"n": 1, "from": 1, "to": 1, "start": 0.0, "end": round(dur, 3), "original": "", "text": "",
             "setting": "", "emotion": "", "gestures": "", "expressiveness": "medium", "intonation": ""}
    scene["motion_prompt"] = motion_prompt(scene)
    data = {"mode": "sts", "instructions": "", "duration": round(dur, 3), "brief": b, "actor": actor, "scene": b["scene"], "scenes": [scene]}
    path = write_json(run, "scenario.json", data)
    log(f"Step 2 done: speech to speech - the original voice track ({dur:.1f} s) will be re-voiced, no OpenAI needed -> {path}")
    return path


def step_scenario(run, cfg, mode=None, instructions=None, log=print, cancel=None):
    USAGE_RUN["run"] = run
    mode = mode or cfg["mode"]
    instructions = cfg["rewrite_instructions"] if instructions is None else instructions
    info, subs = read_json(run, "clips.json"), read_json(run, "subtitles.json")
    if mode == "sts":
        return sts_scenario(run, cfg, info, subs, log)
    segs = subs["segments"]
    b = brief(cfg, info)
    lines = "\n".join(f"{s['id']}\t{s['start']:.2f}-{s['end']:.2f}\t{s['text']}" + (f"\t[{', '.join(s['tags'])}]" if s.get("tags") else "")
                      for s in segs)
    log(f"Asking OpenAI ({cfg['openai_model']}) for a scenario: mode {mode}, {b['format']}, {b['orientation']}...")
    check_cancel(cancel)
    verbatim = bool(subs.get("verbatim"))
    res = openai_json(cfg, scenario_prompt(cfg, mode, instructions, b, verbatim), lines)
    scenes = normalize_scenes(res.get("scenes"), segs, mode, cfg)
    data = {"mode": mode, "instructions": instructions, "duration": subs.get("duration"), "brief": b,
            "actor": str(res.get("actor") or b["actor"]), "scene": str(res.get("scene") or b["scene"]), "scenes": scenes}
    path = write_json(run, "scenario.json", data)
    log(f"Step 2 done: {len(scenes)} scenes -> {path}")
    log("Edit actor / scene / text / gestures in scenario.json before step 3 if needed.")
    return path


# ---------- HeyGen access: API key (USD wallet) or web-plan sign-in (OAuth, plan credits) ----------

OAUTH = {"issuer": "https://api2.heygen.com", "authorize": "https://api2.heygen.com/v1/oauth/authorize",
         "token": "https://api2.heygen.com/v1/oauth/token", "register": "https://api2.heygen.com/v1/oauth/register",
         "revoke": "https://api2.heygen.com/v1/oauth/revoke", "resource": "https://mcp.heygen.com/mcp/v1",
         "redirect": "http://127.0.0.1:53682/callback", "port": 53682}


def oauth_mode(cfg):
    return cfg.get("heygen_access") == "oauth"


def oauth_post(url, fields=None, js=None):
    data = json.dumps(js).encode("utf-8") if js is not None else urllib.parse.urlencode(fields).encode("utf-8")
    req = urllib.request.Request(url, data=data, method="POST", headers={
        "User-Agent": UA, "Accept": "application/json",
        "Content-Type": "application/json" if js is not None else "application/x-www-form-urlencoded"})
    try:
        with urllib.request.urlopen(req, timeout=60) as r:
            return json.load(r)
    except urllib.error.HTTPError as e:
        raise RuntimeError(f"HeyGen sign-in {e.code}: {e.read().decode('utf-8', 'replace')[:300]}")


def load_oauth():
    try:
        with open(OAUTH_FILE, encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return {}


def save_oauth(tok):
    os.makedirs(APP_DIR, exist_ok=True)
    tmp = OAUTH_FILE + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(tok, f)
    os.replace(tmp, OAUTH_FILE)


def store_tokens(client_id, resp):
    tok = {"client_id": client_id, "access_token": resp["access_token"],
           "refresh_token": resp.get("refresh_token") or load_oauth().get("refresh_token"),
           "expires_at": time.time() + float(resp.get("expires_in") or 3600)}
    save_oauth(tok)
    return tok


def oauth_login(log=print, open_url=None, timeout=300, cancel=None):
    """Browser sign-in to the HeyGen web plan: dynamic client registration + authorization code with PKCE,
    answer caught on 127.0.0.1:53682. Returns the account (GET /v3/users/me)."""
    import base64, secrets, webbrowser
    from http.server import BaseHTTPRequestHandler, HTTPServer
    client_id = load_oauth().get("client_id")
    if not client_id:
        client_id = oauth_post(OAUTH["register"], js={
            "client_name": "AiVideoReconstructor", "redirect_uris": [OAUTH["redirect"]], "response_types": ["code"],
            "grant_types": ["authorization_code", "refresh_token"], "token_endpoint_auth_method": "none"})["client_id"]
    verifier = secrets.token_urlsafe(64)
    challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).rstrip(b"=").decode()
    state = secrets.token_urlsafe(16)
    url = OAUTH["authorize"] + "?" + urllib.parse.urlencode({
        "response_type": "code", "client_id": client_id, "redirect_uri": OAUTH["redirect"], "scope": "openid profile email",
        "state": state, "code_challenge": challenge, "code_challenge_method": "S256", "resource": OAUTH["resource"]})
    got = {}

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            q = urllib.parse.parse_qs(urllib.parse.urlparse(self.path).query)
            if "code" in q or "error" in q:
                got.update({k: v[0] for k, v in q.items()})
            ok = "code" in got and got.get("state") == state
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.end_headers()
            self.wfile.write(("<h2>AiVideoReconstructor: " + ("signed in to HeyGen. You can close this tab." if ok else
                              "sign-in failed - try again from the plugin.") + "</h2>").encode("utf-8"))

        def log_message(self, *a):
            pass

    try:
        srv = HTTPServer(("127.0.0.1", OAUTH["port"]), Handler)
    except OSError:
        raise RuntimeError("Port 53682 is busy - close the other sign-in window and try again.")
    srv.timeout = 0.5
    log("Opening HeyGen in your browser - click Allow there...")
    (open_url or webbrowser.open)(url)
    started = time.time()
    try:
        while not got and time.time() - started < timeout:
            check_cancel(cancel)
            srv.handle_request()
    finally:
        srv.server_close()
    if not got:
        raise RuntimeError("HeyGen sign-in timed out - nothing came back from the browser.")
    if got.get("state") != state or "code" not in got:
        raise RuntimeError(f"HeyGen sign-in refused: {got.get('error_description') or got.get('error') or 'bad state'}")
    store_tokens(client_id, oauth_post(OAUTH["token"], {
        "grant_type": "authorization_code", "code": got["code"], "redirect_uri": OAUTH["redirect"],
        "client_id": client_id, "code_verifier": verifier, "resource": OAUTH["resource"]}))
    return heygen_account({"heygen_access": "oauth"})


def oauth_token():
    """A valid access token, refreshed when it is about to expire."""
    tok = load_oauth()
    if not tok.get("access_token"):
        raise RuntimeError("Not signed in to HeyGen - Settings > Sign in to HeyGen (or switch HeyGen access to API key).")
    if tok.get("expires_at", 0) - time.time() < 300:
        if not tok.get("refresh_token"):
            raise RuntimeError("HeyGen sign-in expired - Settings > Sign in to HeyGen.")
        try:
            tok = store_tokens(tok["client_id"], oauth_post(OAUTH["token"], {
                "grant_type": "refresh_token", "refresh_token": tok["refresh_token"], "client_id": tok["client_id"],
                "resource": OAUTH["resource"]}))
        except RuntimeError as e:
            raise RuntimeError(f"HeyGen sign-in expired ({e}) - Settings > Sign in to HeyGen.")
    return tok["access_token"]


def oauth_logout():
    tok = load_oauth()
    if tok.get("refresh_token"):
        try:
            oauth_post(OAUTH["revoke"], {"token": tok["refresh_token"], "client_id": tok["client_id"]})
        except Exception:
            pass
    save_oauth({"client_id": tok.get("client_id")} if tok.get("client_id") else {})


def heygen_auth(cfg):
    """Headers that authenticate a HeyGen API call in the chosen access mode."""
    if oauth_mode(cfg):
        return {"Authorization": "Bearer " + oauth_token(), "User-Agent": UA}
    if not cfg.get("heygen_api_key"):
        raise RuntimeError("HeyGen API key is empty (Settings) - or switch HeyGen access to Web plan and sign in.")
    return {"x-api-key": cfg["heygen_api_key"], "User-Agent": UA}


def heygen_ready(cfg):
    return bool(load_oauth().get("access_token")) if oauth_mode(cfg) else bool(cfg.get("heygen_api_key"))


def heygen_account(cfg):
    """{name, email, mode, balance text} of the account the plugin uses."""
    me = heygen(cfg, "GET", "/v3/users/me").get("data", {})
    sub = me.get("subscription") or {}
    credits = ((sub.get("credits") or {}).get("premium_credits") or {}).get("remaining")
    wallet = (me.get("wallet") or {}).get("remaining_balance")
    if credits is not None:
        money = f"{credits:g} plan credits ({sub.get('plan', 'plan')})"
    elif wallet is not None:
        money = f"${wallet:.2f} API wallet"
    else:
        money = me.get("billing_type") or "?"
    return {"name": f"{me.get('first_name', '')} {me.get('last_name', '')}".strip(), "email": me.get("email", ""),
            "billing_type": me.get("billing_type"), "credits": credits, "wallet": wallet, "money": money}


# ---------- step 3: actor & scene images, HeyGen ----------

def heygen(cfg, method, path, body=None, query=None, timeout=120):
    url = HEYGEN + path + ("?" + urllib.parse.urlencode(query) if query else "")
    headers = dict(heygen_auth(cfg), Accept="application/json")
    data = None
    if body is not None:
        data = json.dumps(body).encode("utf-8")
        headers["Content-Type"] = "application/json"
    req = urllib.request.Request(url, data=data, headers=headers, method=method)
    for attempt in range(5):
        try:
            with urllib.request.urlopen(req, timeout=timeout) as r:
                return json.load(r)
        except urllib.error.HTTPError as e:
            detail = e.read().decode("utf-8", "replace")[:400]
            if e.code in (429, 409) and attempt < 4:
                time.sleep(min(float(e.headers.get("Retry-After") or 5), 60))
                continue
            hint = {401: " (sign in to HeyGen again in Settings)" if oauth_mode(cfg) else " (check HeyGen API key in Settings)"}.get(e.code, "")
            raise RuntimeError(f"HeyGen {e.code}{hint}: {detail}")


class HeyGenError(RuntimeError):
    def __init__(self, code, detail):
        super().__init__(f"HeyGen {code}: {detail}")
        self.code, self.detail = code, detail


def heygen_post_video(cfg, body, key):
    req = urllib.request.Request(HEYGEN + "/v3/videos", data=json.dumps(body).encode("utf-8"), method="POST",
                                 headers=dict(heygen_auth(cfg), **{"Content-Type": "application/json",
                                          "Accept": "application/json", "Idempotency-Key": key}))
    try:
        with urllib.request.urlopen(req, timeout=120) as r:
            return json.load(r)["data"]
    except urllib.error.HTTPError as e:
        hint = ("" if e.code != 402 else " (out of plan credits)" if oauth_mode(cfg)
                else " (add funds: platform.heygen.com > Billing)")
        raise HeyGenError(e.code, e.read().decode("utf-8", "replace")[:400] + hint)


def heygen_upload(cfg, path):
    """POST /v3/assets (multipart, field "file") -> asset_id."""
    boundary = "aivr" + hashlib.sha1(path.encode("utf-8")).hexdigest()[:16]
    with open(path, "rb") as f:
        content = f.read()
    mime = {".png": "image/png", ".wav": "audio/wav", ".mp3": "audio/mpeg"}.get(os.path.splitext(path)[1].lower(), "image/jpeg")
    body = (f"--{boundary}\r\nContent-Disposition: form-data; name=\"file\"; filename=\"{os.path.basename(path)}\"\r\n"
            f"Content-Type: {mime}\r\n\r\n").encode("utf-8") + content + f"\r\n--{boundary}--\r\n".encode("utf-8")
    req = urllib.request.Request(HEYGEN + "/v3/assets", data=body, method="POST",
                                 headers=dict(heygen_auth(cfg), **{"Accept": "application/json",
                                          "Content-Type": f"multipart/form-data; boundary={boundary}"}))
    try:
        with urllib.request.urlopen(req, timeout=300) as r:
            return json.load(r)["data"]["asset_id"]
    except urllib.error.HTTPError as e:
        raise RuntimeError(f"HeyGen upload {e.code}: {e.read().decode('utf-8', 'replace')[:400]}")


def generate_image(cfg, prompt, aspect, dest):
    size = "1024x1536" if aspect == "9:16" else "1536x1024"
    r = openai_post(cfg, "/images/generations", {"model": cfg["image_model"], "prompt": prompt, "size": size, "n": 1}, timeout=600)
    item = r["data"][0]
    if item.get("b64_json"):
        import base64
        data = base64.b64decode(item["b64_json"])
    else:
        with urllib.request.urlopen(item["url"], timeout=120) as resp:
            data = resp.read()
    with open(dest, "wb") as f:
        f.write(data)
    return dest


def actor_image_prompt(sc, aspect):
    return (f"Photorealistic {'vertical' if aspect == '9:16' else 'horizontal'} video frame, format: {sc['brief']['format']}. "
            f"Speaker: {sc['actor']}. Setting: {sc['scene']}. One person, facing the camera, face clearly visible and sharp, "
            "mouth closed, calm neutral expression, head and upper body in frame with room for hand gestures, natural "
            "light, realistic skin, no text, no captions, no logos, no watermark.")


def background_prompt(sc, aspect):
    return (f"Photorealistic {'vertical' if aspect == '9:16' else 'horizontal'} background plate, format: {sc['brief']['format']}. Scene: "
            f"{sc['scene']}. Empty, no people, slightly soft focus, room in the center for a speaker, no text, no logos.")


def file_sha(path):
    with open(path, "rb") as f:
        return hashlib.sha1(f.read()).hexdigest()


def load_actor_cache():
    try:
        with open(ACTOR_CACHE, encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return {"images": {}, "assets": {}, "looks": {}}


def save_actor_cache(cache):
    os.makedirs(APP_DIR, exist_ok=True)
    tmp = ACTOR_CACHE + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(cache, f, ensure_ascii=False, indent=2)
    os.replace(tmp, ACTOR_CACHE)


def actor_key(cfg, info, name):
    """What the actor / background depends on: the author's prompts, format, frame - not OpenAI's rewording of them."""
    raw = [name, cfg["actor_prompt"].strip(), cfg["scene_prompt"].strip(), cfg["format"], aspect_ratio(cfg, info)]
    return hashlib.sha1(json.dumps(raw, ensure_ascii=False).encode("utf-8")).hexdigest()


CONFIRMED = set()  # runs whose new AI actor the user just approved (the photo avatar is then made without asking again)
NEW_ACTOR_COST = "картинка OpenAI + новый аватар HeyGen (~$1.32)"


def step_images(run, cfg, log=print, cancel=None, force=False, confirm=None):
    """actor.png (AI actor mode) or background.png (HeyGen avatar + scene prompt). Replace the file by hand to use your own.
    AI actor: the last used actor is kept; a new one is drawn only for new prompts and only after confirm(question) says yes."""
    USAGE_RUN["run"] = run
    info, sc = read_json(run, "clips.json"), read_json(run, "scenario.json")
    aspect = aspect_ratio(cfg, info)
    if cfg["avatar"] == AI_ACTOR:
        name, prompt = "actor.png", actor_image_prompt(sc, aspect)
    elif sc.get("scene") and cfg.get("scene_background"):
        name, prompt = "background.png", background_prompt(sc, aspect)
    else:
        return None  # your HeyGen avatar keeps its own background
    path = os.path.join(run, name)
    if force or not os.path.isfile(path):
        cache, key = load_actor_cache(), actor_key(cfg, info, name)
        same = cache["images"].get(key)
        last = cache.get("last", {}).get(name)
        last = last if last and os.path.isfile(last) else None
        reuse = cfg.get("reuse_actor", True) and not force
        ask = confirm or (lambda q: True)
        if reuse and same and os.path.isfile(same):
            use, why = same, "same prompts"
        elif name != "actor.png" or force or not reuse:
            use, why = None, ""
        elif last:
            q = (f"Промпты актрисы, сцены, формат или кадр изменились с прошлого раза.\n\nСгенерировать НОВУЮ актрису?\n"
                 f"Это {NEW_ACTOR_COST}.\n\nНет — оставить прошлую актрису ({os.path.basename(os.path.dirname(last))}).")
            use, why = (None, "") if ask(q) else (last, "last used actor, new one declined")
        else:
            if not ask(f"Сохранённой актрисы ещё нет.\n\nСгенерировать AI-актрису по промптам?\nЭто {NEW_ACTOR_COST}."):
                raise RuntimeError("New AI actor declined. Choose one of your HeyGen avatars in Avatar, or allow a new actor.")
            use, why = None, ""
        if use:
            shutil.copyfile(use, path)
            log(f"Reusing {name} from {os.path.basename(os.path.dirname(use))} ({why}) - no new image")
            cache["images"][key] = use
        else:
            check_cancel(cancel)
            log(f"Generating {name} ({cfg['image_model']})...")
            generate_image(cfg, prompt, aspect, path)
            with open(os.path.join(run, name + ".prompt.txt"), "w", encoding="utf-8") as f:
                f.write(prompt)
            cache["images"][key] = path
            if name == "actor.png":
                CONFIRMED.add(run)
            use = path
        cache.setdefault("last", {})[name] = use
        save_actor_cache(cache)
    log(f"Image: {path}")
    return path


def avatar_and_voice(cfg):
    voice_id = cfg["voices"].get(cfg["voice"], "" if cfg["voice"] == "Avatar default" else cfg["voice"])
    if cfg["avatar"] == AI_ACTOR:
        if not voice_id:
            raise RuntimeError("The AI actor has no voice of its own - choose a voice (Load from HeyGen).")
        return None, voice_id
    avatar_id = cfg["avatars"].get(cfg["avatar"], cfg["avatar"])
    if not avatar_id:
        raise RuntimeError("Choose a HeyGen avatar (Settings > Avatars, or Load from HeyGen) or AI actor (from prompt).")
    return avatar_id, voice_id


def whole_take(sc, cfg, subs=None, only=None):
    """All scenes as ONE video: one script (no pauses unless keep_pauses), gestures in order, the most common
    expressiveness, and the voice speed from the speaker's tempo."""
    scenes = [x for x in sc["scenes"] if not only or x["n"] in only]
    text = " ".join(x["text"] for x in scenes)
    if not cfg.get("keep_pauses"):
        text = strip_breaks(text)
    gestures = [x["gestures"].strip().rstrip(".") for x in scenes if x.get("gestures", "").strip()]
    emotions = [x["emotion"].strip().rstrip(".") for x in scenes if x.get("emotion", "").strip()]
    mp = ("Gestures in order: " + "; ".join(f"{i}) {g}" for i, g in enumerate(gestures, 1)) + ". ") if gestures else ""
    if emotions:
        mp += "Facial expression: " + " -> ".join(emotions)
    exprs = [x.get("expressiveness", "medium") for x in scenes]
    expr = max(("low", "medium", "high"), key=lambda e: (exprs.count(e), e != "low"))
    take = {"n": 0, "text": text, "motion_prompt": mp.strip()[:600], "expressiveness": expr}
    if cfg.get("emotional_voice"):
        take["voice_text"] = strip_breaks(" ".join(x.get("voice_text") or x["text"] for x in scenes))
    rate = (subs or {}).get("rate_median")
    fixed = str(cfg.get("voice_speed") or "").strip().replace(",", ".")
    if fixed:
        take["voice_speed"] = round(min(1.5, max(0.5, float(fixed))), 2)
    elif cfg.get("verbatim_follow_tempo", True) and rate:
        take["voice_speed"] = round(min(1.25, max(0.8, rate / float(cfg.get("verbatim_reference_sps") or 5.5))), 2)
    return take


def video_body(cfg, info, sc, scene, assets):
    avatar_id, voice_id = avatar_and_voice(cfg)
    aspect = aspect_ratio(cfg, info)
    title = (f"{info.get('project', '')} - scene {scene['n']}" if scene.get("n") else str(info.get("project", "")))[:100]
    if avatar_id is None and ENGINES.get(cfg["engine"]) == "avatar_iii":
        # AI actor on Avatar III (cheaper): the generated image became a HeyGen photo avatar look
        body = {"type": "avatar", "avatar_id": assets["actor_look"], "engine": {"type": "avatar_iii"}}
        resolution = "1080p" if cfg["resolution"] == "4k" else cfg["resolution"]
    elif avatar_id is None:  # AI actor on Avatar IV: animates the generated image with gestures and mimics
        body = {"type": "image", "image": {"type": "asset_id", "asset_id": assets["actor"]}, "engine": {"type": "avatar_iv"},
                "expressiveness": scene.get("expressiveness", "medium")}
        resolution = "1080p" if cfg["resolution"] == "4k" else cfg["resolution"]
    else:
        engine = ENGINES.get(cfg["engine"], "avatar_iii")
        body = {"type": "avatar", "avatar_id": avatar_id, "engine": {"type": engine}}
        resolution = cfg["resolution"]
        if assets.get("background") and cfg.get("scene_background"):
            body.update(background={"type": "image", "asset_id": assets["background"]}, remove_background=True)
    if body["engine"]["type"] == "avatar_iv" and scene.get("motion_prompt"):
        body["motion_prompt"] = scene["motion_prompt"]
    body.update(script=scene["text"], resolution=resolution, aspect_ratio=aspect, title=title)
    if not voice_id and scene.get("voice_speed") and scene["voice_speed"] != 1:
        # speed needs an explicit voice: use the avatar's own default voice
        voice_id = look_default_voice(cfg, body.get("avatar_id"))
    if voice_id:
        body["voice_id"] = voice_id
        if scene.get("voice_speed") and scene["voice_speed"] != 1:  # voice_settings work only with script + voice_id
            body["voice_settings"] = {"speed": scene["voice_speed"]}
    return body


_DEFAULT_VOICE = {}


def look_default_voice(cfg, look_id):
    """The avatar look's own voice (HeyGen applies voice_settings.speed only with an explicit voice_id)."""
    if not look_id:
        return ""
    if look_id not in _DEFAULT_VOICE:
        try:
            _DEFAULT_VOICE[look_id] = heygen(cfg, "GET", f"/v3/avatars/looks/{look_id}").get("data", {}).get("default_voice_id") or ""
        except Exception:
            _DEFAULT_VOICE[look_id] = ""
    return _DEFAULT_VOICE[look_id]


def look_ready(cfg, look_id):
    """A saved photo avatar still exists and is trained."""
    try:
        return heygen(cfg, "GET", f"/v3/avatars/looks/{look_id}").get("data", {}).get("status", "completed") == "completed"
    except Exception:
        return False


def ensure_assets(run, cfg, jobs, log, cancel, confirm=None):
    """Uploads actor.png / background.png and (AI actor on Avatar III) makes the photo avatar - each image only once
    across all runs: actor_cache.json maps image sha -> HeyGen asset and asset -> photo avatar."""
    assets, cache = {}, load_actor_cache()
    reuse = cfg.get("reuse_actor", True)
    for kind, name in (("actor", "actor.png"), ("background", "background.png")):
        path = os.path.join(run, name)
        if (kind == "actor") != (cfg["avatar"] == AI_ACTOR) or not os.path.isfile(path):
            continue
        if kind == "background" and not cfg.get("scene_background"):
            continue
        sha = file_sha(path)
        old = jobs.get("assets", {}).get(kind)
        if not old or old.get("sha") != sha:
            if reuse and sha in cache["assets"]:
                asset_id = cache["assets"][sha]
                log(f"{name}: already uploaded to HeyGen, reusing it.")
            else:
                check_cancel(cancel)
                log(f"Uploading {name} to HeyGen...")
                asset_id = heygen_upload(cfg, path)
                cache["assets"][sha] = asset_id
                save_actor_cache(cache)
            jobs.setdefault("assets", {})[kind] = {"sha": sha, "asset_id": asset_id}
        assets[kind] = jobs["assets"][kind]["asset_id"]
    if cfg["avatar"] == AI_ACTOR and "actor" not in assets:
        raise RuntimeError("actor.png is missing - it is made at the start of step 3.")
    if cfg["avatar"] == AI_ACTOR and ENGINES.get(cfg["engine"]) == "avatar_iii":
        look = jobs.get("assets", {}).get("actor_look")
        if not look or look.get("asset_id") != assets["actor"]:
            saved = cache["looks"].get(assets["actor"])
            last_look = cache.get("last", {}).get("look")
            if reuse and saved and look_ready(cfg, saved):
                log(f"Reusing the HeyGen photo avatar made earlier ({saved}) - no new avatar, no charge.")
                look = {"asset_id": assets["actor"], "look_id": saved}
            else:
                approved = run in CONFIRMED or (confirm or (lambda q: True))(
                    "Для этой актрисы нет готового аватара HeyGen (или он удалён в HeyGen).\n\n"
                    "Создать новый photo avatar (~$1.32)?" + ("\n\nНет — взять последний использованный аватар." if last_look else ""))
                if approved:
                    look = {"asset_id": assets["actor"], "look_id": create_photo_look(cfg, assets["actor"], os.path.basename(run), log, cancel)}
                    add_usage(run, "heygen", photo_avatars=1)
                    cache["looks"][assets["actor"]] = look["look_id"]
                elif last_look and look_ready(cfg, last_look):
                    log(f"New avatar declined - using the last one ({last_look}).")
                    look = {"asset_id": assets["actor"], "look_id": last_look}
                else:
                    raise RuntimeError("New HeyGen avatar declined and there is no earlier one to use.")
            cache.setdefault("last", {})["look"] = look["look_id"]
            save_actor_cache(cache)
            jobs["assets"]["actor_look"] = look
        assets["actor_look"] = look["look_id"]
    return assets


def create_photo_look(cfg, asset_id, name, log, cancel, poll=5.0, limit=1800):
    """actor.png -> HeyGen photo avatar (POST /v3/avatars type photo), waits until the look is trained."""
    log("Creating a HeyGen photo avatar from actor.png (for Avatar III)...")
    r = heygen(cfg, "POST", "/v3/avatars", {"type": "photo", "name": ("AIVR " + name)[:60], "file": {"type": "asset_id", "asset_id": asset_id}})
    data = r.get("data", r)
    look_id = (data.get("avatar_item") or {}).get("id")
    if not look_id:
        raise RuntimeError(f"HeyGen did not return a photo avatar look: {json.dumps(r)[:300]}")
    started = time.time()
    while True:
        look = heygen(cfg, "GET", f"/v3/avatars/looks/{look_id}").get("data", {})
        status = look.get("status", "completed")
        if status == "failed":
            err = look.get("error") or {}
            raise RuntimeError(f"HeyGen photo avatar failed: {err.get('code')} {err.get('message')}")
        if status != "processing":
            log(f"Photo avatar ready ({look_id}).")
            return look_id
        if time.time() - started > limit:
            raise RuntimeError("HeyGen photo avatar is still processing after 30 minutes - run step 3 again later.")
        for _ in range(int(poll * 10)):
            check_cancel(cancel)
            time.sleep(0.1)


def original_voice_track(run, info, log):
    """The selected clips' audio, one after another, as one 44.1 kHz mono WAV (better source for the voice changer than
    the 16 kHz transcription audio)."""
    dest = os.path.join(run, "audio", "original_voice.wav")
    if os.path.isfile(dest):
        return dest
    os.makedirs(os.path.dirname(dest), exist_ok=True)
    parts = []
    for i, c in enumerate(info["clips"], 1):
        part = os.path.join(run, "audio", f"sts_part_{i:02d}.wav")
        r = subprocess.run([tool("ffmpeg"), "-y", "-v", "error", "-ss", f"{float(c['source_in']):.3f}", "-t", f"{float(c['duration']):.3f}",
                            "-i", c["path"], "-vn", "-ac", "1", "-ar", "44100", "-c:a", "pcm_s16le", part],
                           capture_output=True, text=True, **no_window())
        if r.returncode != 0 or not os.path.isfile(part):
            raise RuntimeError(f"ffmpeg could not extract audio from {c['path']}: {r.stderr.strip()[:300]}")
        parts.append(part)
    if len(parts) == 1:
        os.replace(parts[0], dest)
    else:
        lst = os.path.join(run, "audio", "sts_parts.txt")
        with open(lst, "w", encoding="utf-8") as f:
            f.writelines(f"file '{p.replace(chr(92), '/')}'\n" for p in parts)
        r = subprocess.run([tool("ffmpeg"), "-y", "-v", "error", "-f", "concat", "-safe", "0", "-i", lst, "-c", "copy", dest],
                           capture_output=True, text=True, **no_window())
        if r.returncode != 0:
            raise RuntimeError(f"ffmpeg could not join the clips' audio: {r.stderr.strip()[:300]}")
    log(f"Original voice track: {dest}")
    return dest


def wav_seconds(path):
    with wave.open(path) as w:
        return w.getnframes() / float(w.getframerate())


def split_wav(path, limit=290.0):
    """Pieces of at most `limit` seconds (the voice changer takes up to 300 s per request)."""
    total = wav_seconds(path)
    if total <= limit:
        return [path]
    out, start, i = [], 0.0, 1
    while start < total - 0.05:
        piece = path[:-4] + f"_{i:02d}.wav"
        subprocess.run([tool("ffmpeg"), "-y", "-v", "error", "-ss", f"{start:.3f}", "-t", f"{limit:.3f}", "-i", path, "-c", "copy", piece],
                       capture_output=True, text=True, **no_window())
        out.append(piece)
        start, i = start + limit, i + 1
    return out


def instant_voice(cfg, source_voice, lang, log, cancel):
    """The voice changer speaks only with an instant voice of this workspace: the avatar's voice is used as is when it is
    one, otherwise it is cloned once (from a sample read in that voice) and remembered in sts_voices.json."""
    def active(vid):
        try:
            d = heygen(cfg, "GET", f"/v3/models/audio/voices/{vid}").get("data", {})
            return str(d.get("status", "")).upper() == "ACTIVE" and str(d.get("type", d.get("mode", "instant"))).lower() in ("instant", "")
        except Exception:
            return False
    try:
        with open(STS_VOICES, encoding="utf-8") as f:
            known = json.load(f)
    except Exception:
        known = {}
    if known.get(source_voice) and active(known[source_voice]):
        return known[source_voice]
    try:  # an instant voice this workspace owns can be used as is
        owned = {v.get("voice_id") for v in heygen(cfg, "GET", "/v3/models/audio/voices", query={"type": "private", "limit": 100}).get("data") or []}
    except Exception:
        owned = set()
    if source_voice in owned and active(source_voice):
        return source_voice
    sample_text = {
        "ru": ("Привет! Сегодня я расскажу вам одну историю. Знаете, иногда всё складывается совсем не так, как мы ждём. "
               "Ну вот, слушайте внимательно, потому что это действительно важно. Я сама долго в это не верила, а потом поняла: "
               "всё зависит только от нас. Так что давайте разберёмся вместе, спокойно и по порядку."),
    }.get(lang, "Hi! Today I want to tell you a story. You know, sometimes things turn out differently than we expect. "
                "So listen closely, because this really matters. I didn't believe it for a long time, and then I understood: "
                "it all depends on us. So let's figure it out together, calmly and step by step.")
    log("Speech to speech: cloning the avatar's voice into an instant voice (once)...")
    req = {"model": cfg.get("voice_model") or "heygen-voice-1", "voice_id": source_voice, "text": sample_text}
    if lang:
        req["language"] = lang
    data = heygen(cfg, "POST", "/v3/models/audio/tts", req).get("data", {})
    sample = os.path.join(APP_DIR, f"voice_sample_{source_voice[:12]}.wav")
    download_file(data["audio_url"], sample, cancel)
    asset = heygen_upload(cfg, sample)
    body = {"mode": "instant", "name": f"AIVR {source_voice[:20]}", "audio": [{"type": "asset_id", "asset_id": asset}]}
    if lang:
        body["language"] = lang
    vid = heygen(cfg, "POST", "/v3/models/audio/voices", body).get("data", {}).get("voice_id")
    if not vid:
        raise RuntimeError("HeyGen returned no voice_id for the instant voice")
    for _ in range(60):
        check_cancel(cancel)
        if active(vid):
            break
        time.sleep(3)
    else:
        raise RuntimeError(f"the instant voice {vid} did not become ACTIVE")
    known[source_voice] = vid
    with open(STS_VOICES, "w", encoding="utf-8") as f:
        json.dump(known, f, indent=2)
    log(f"  instant voice {vid} ready")
    return vid


def sts_audio(run, cfg, info, jobs, body, log, cancel):
    """Speech to speech: the original voice track re-spoken by HeyGen Voice in the avatar's voice - same words, timing,
    pauses and emotion; the video lip-syncs it (audio_asset_id)."""
    source = body.get("voice_id") or look_default_voice(cfg, body.get("avatar_id"))
    if not source:
        raise RuntimeError("Speech to speech: no voice - choose a Voice for this avatar (Load from HeyGen).")
    lang = cfg.get("language") if cfg.get("language") not in (None, "", "auto") else None
    track = original_voice_track(run, info, log)
    voice = instant_voice(cfg, source, lang, log, cancel)
    with open(track, "rb") as f:
        key = hashlib.sha1(f.read() + voice.encode("utf-8")).hexdigest()
    old = jobs.setdefault("assets", {}).get("sts")
    if old and old.get("key") == key and old.get("asset_id"):
        log("Speech to speech: reusing the converted voice made before")
        asset = old["asset_id"]
    else:
        pieces, outs = split_wav(track), []
        for i, piece in enumerate(pieces, 1):
            check_cancel(cancel)
            log(f"Speech to speech: re-voicing the original speech{f' ({i}/{len(pieces)})' if len(pieces) > 1 else ''} "
                f"({wav_seconds(piece):.1f} s, up to 2-3 min)...")
            src_asset = heygen_upload(cfg, piece)
            data = heygen(cfg, "POST", "/v3/models/audio/sts", {"voice_id": voice, "audio": {"type": "asset_id", "asset_id": src_asset},
                                                                   "remove_background_noise": True}, timeout=200).get("data", {})
            out = os.path.join(run, f"sts_{key[:8]}_{i:02d}.wav")
            download_file(data["audio_url"], out, cancel)
            add_usage(run, "heygen", sts_seconds=float(data.get("duration") or wav_seconds(out)), sts_calls=1)
            outs.append(out)
        dest = os.path.join(run, f"sts_{key[:8]}.wav")
        if len(outs) == 1:
            os.replace(outs[0], dest)
        else:
            lst = os.path.join(run, "sts_parts.txt")
            with open(lst, "w", encoding="utf-8") as f:
                f.writelines(f"file '{p.replace(chr(92), '/')}'\n" for p in outs)
            subprocess.run([tool("ffmpeg"), "-y", "-v", "error", "-f", "concat", "-safe", "0", "-i", lst, "-c", "copy", dest],
                           capture_output=True, text=True, **no_window())
        asset = heygen_upload(cfg, dest)
        jobs["assets"]["sts"] = {"key": key, "asset_id": asset, "file": dest, "voice": voice}
        log(f"  re-voiced speech {wav_seconds(dest):.1f} s -> {dest}")
    for k in ("script", "voice_id", "voice_settings"):
        body.pop(k, None)
    body["audio_asset_id"] = asset


def emotional_audio(run, cfg, jobs, body, take, subs, log, cancel):
    """HeyGen Voice TTS of the tagged text ([excited], [laughs]...) in the avatar's voice -> uploaded audio asset;
    the video then lip-syncs that audio (audio_asset_id) instead of reading the plain script."""
    voice = body.get("voice_id") or look_default_voice(cfg, body.get("avatar_id"))
    if not voice:
        raise RuntimeError("no voice to speak with")
    req = {"model": cfg.get("voice_model") or "heygen-voice-1", "voice_id": voice, "text": take["voice_text"]}
    lang = (subs or {}).get("language") or cfg.get("language")
    if lang and lang != "auto":
        req["language"] = str(lang).split("-")[0].lower()
    speed = (body.get("voice_settings") or {}).get("speed")
    key = hashlib.sha1(json.dumps([req, speed], sort_keys=True, ensure_ascii=False).encode("utf-8")).hexdigest()
    old = jobs.setdefault("assets", {}).get("voice")
    if old and old.get("key") == key and old.get("asset_id"):
        log("Emotional voice: reusing the audio made before")
        asset = old["asset_id"]
    else:
        log(f"Emotional voice: HeyGen Voice ({req['model']}) with tags: {take['voice_text'][:160]}")
        check_cancel(cancel)
        try:
            r = heygen(cfg, "POST", "/v3/models/audio/tts", dict(req, speed=speed) if speed else req)
        except RuntimeError as e:
            if not speed:
                raise
            log(f"  speed not accepted for this voice ({str(e)[:120]}) - normal speed")
            r = heygen(cfg, "POST", "/v3/models/audio/tts", req)
        data = r.get("data", r)
        dest = os.path.join(run, f"voice_{key[:8]}.wav")
        download_file(data["audio_url"], dest, cancel)
        add_usage(run, "heygen", tts_seconds=float(data.get("duration") or 0), tts_calls=1)
        check_cancel(cancel)
        asset = heygen_upload(cfg, dest)
        jobs["assets"]["voice"] = {"key": key, "asset_id": asset, "file": dest, "duration": data.get("duration")}
        log(f"  audio {float(data.get('duration') or 0):.1f} s -> {dest}")
    for k in ("script", "voice_id", "voice_settings"):
        body.pop(k, None)
    body["audio_asset_id"] = asset


def step_generate(run, cfg, only=None, log=print, cancel=None, dry_run=False, confirm=None):
    if not dry_run:
        heygen_auth(cfg)  # clear error now if there is no key / no sign-in
    info, sc = read_json(run, "clips.json"), read_json(run, "scenario.json")
    avatar_and_voice(cfg)
    USAGE_RUN["run"] = run
    if not dry_run:
        heygen_balance(cfg, run)
        step_images(run, cfg, log, cancel, confirm=confirm)  # a dry run sends nothing, so it draws no image either
    jobs_path = os.path.join(run, "heygen_jobs.json")
    jobs = read_json(run, "heygen_jobs.json") if os.path.isfile(jobs_path) else {"scenes": {}}
    assets = {"actor": "ACTOR_ASSET", "actor_look": "ACTOR_PHOTO_LOOK", "background": "BACKGROUND_ASSET"} if dry_run else ensure_assets(run, cfg, jobs, log, cancel, confirm)
    subs_path = os.path.join(run, "subtitles.json")
    take = whole_take(sc, cfg, read_json(run, "subtitles.json") if os.path.isfile(subs_path) else None, only)
    if dry_run:
        if cfg["avatar"] != AI_ACTOR and not os.path.isfile(os.path.join(run, "background.png")):
            assets.pop("background")
        body = video_body(cfg, info, sc, take, assets)
        path = write_json(run, "heygen_requests.json", [body])
        log(f"Dry run: 1 HeyGen request (whole video) written to {path} (nothing sent)")
        return path
    check_cancel(cancel)
    body = video_body(cfg, info, sc, take, assets)
    if sc.get("mode") == "sts":
        sts_audio(run, cfg, info, jobs, body, log, cancel)  # no fallback: there is no script to read
    elif cfg.get("emotional_voice") and TAG_RE.search(take.get("voice_text", "")):
        try:
            emotional_audio(run, cfg, jobs, body, take, read_json(run, "subtitles.json") if os.path.isfile(subs_path) else {}, log, cancel)
        except Cancelled:
            raise
        except Exception as e:
            log(f"Emotional voice failed ({str(e)[:200]}) - the avatar speaks the plain script instead.")
    sig = hashlib.sha1(json.dumps(body, sort_keys=True).encode("utf-8")).hexdigest()
    old = jobs["scenes"].get("all")
    if old and old.get("sig") == sig:
        log(f"Whole video: already submitted ({old['video_id']})")
    else:
        extra = f", voice speed {take['voice_speed']}" if "voice_settings" in body else ""
        log(f"Submitting ONE video for {len(sc['scenes'])} scene(s) to HeyGen ({body['engine']['type']}, {body['type']}{extra})...")
        key = "aivr-" + hashlib.sha1((run + sig).encode("utf-8")).hexdigest()[:40]
        try:
            data = heygen_post_video(cfg, body, key)
        except HeyGenError as e:
            if e.code == 400 and any(k in e.detail for k in ("motion_prompt", "expressiveness", "voice_settings")):
                log("This avatar doesn't take gestures/expressiveness/voice settings - sending without them.")
                for k in ("motion_prompt", "expressiveness", "voice_settings"):
                    body.pop(k, None)
                data = heygen_post_video(cfg, body, key + "-plain")
            else:
                raise
        add_usage(run, "heygen", videos_submitted=1)
        jobs["scenes"]["all"] = {"video_id": data["video_id"], "sig": sig, "text": take["text"]}
    path = write_json(run, "heygen_jobs.json", jobs)
    heygen_balance(cfg, run)
    log(f"Step 3 done: one HeyGen video -> {path}")
    return path


def download_file(url, dest, cancel=None):
    tmp = dest + f".{os.getpid()}.part"
    with urllib.request.urlopen(url, timeout=120) as r, open(tmp, "wb") as f:
        while True:
            check_cancel(cancel)
            chunk = r.read(1 << 20)
            if not chunk:
                break
            f.write(chunk)
    os.replace(tmp, dest)


def step_download(run, cfg, log=print, cancel=None, poll=5.0, limit=3 * 3600):
    jobs = read_json(run, "heygen_jobs.json")
    folder = os.path.join(run, "videos")
    os.makedirs(folder, exist_ok=True)
    started = time.time()
    pending = ["all"] if "all" in jobs["scenes"] else sorted(jobs["scenes"], key=int)  # older runs: one video per scene
    while pending:
        for n in list(pending):
            check_cancel(cancel)
            job = jobs["scenes"][n]
            # a new name for every HeyGen video: an older file may be open in Resolve (on the timeline) and can't be overwritten
            tag = str(job["video_id"])[:8]
            dest = os.path.join(folder, f"video_{tag}.mp4" if n == "all" else f"scene_{int(n):02d}_{tag}.mp4")
            if job.get("file") == dest and os.path.isfile(dest) and job.get("downloaded_sig") == job["sig"]:
                pending.remove(n)
                continue
            v = heygen(cfg, "GET", f"/v3/videos/{job['video_id']}")["data"]
            if v["status"] == "failed":
                raise RuntimeError(f"HeyGen failed ({n}): {v.get('failure_code')} {v.get('failure_message')}")
            if v["status"] == "completed" and v.get("video_url"):
                log(f"{'Video' if n == 'all' else 'Scene ' + n}: downloading ({v.get('duration') or '?'} s)...")
                download_file(v["video_url"], dest, cancel)
                job.update(file=dest, duration=v.get("duration"), downloaded_sig=job["sig"])
                add_usage(run, "heygen", video_seconds=float(v.get("duration") or 0))
                write_json(run, "heygen_jobs.json", jobs)
                pending.remove(n)
        if pending:
            if time.time() - started > limit:
                raise RuntimeError("HeyGen is still rendering after 3 hours - run step 4 again later.")
            log("Waiting for HeyGen: rendering...")
            for _ in range(int(poll * 10)):
                check_cancel(cancel)
                time.sleep(0.1)
    heygen_balance(cfg, run)  # HeyGen may charge when rendering finishes
    path = write_json(run, "videos.json", placement(run, jobs))
    log(f"Step 4 done: videos saved to {folder}")
    return path


def placement(run, jobs=None):
    """Where every scene video goes: frame offset from the first original clip and the frames it may fill."""
    info, sc = read_json(run, "clips.json"), read_json(run, "scenario.json")
    jobs = jobs or read_json(run, "heygen_jobs.json")
    fps = float(info["fps"])
    base = info["clips"][0].get("record_start")
    whole = jobs["scenes"].get("all")
    if whole and whole.get("file"):  # one video, placed whole at the first clip
        return {"base_record_frame": base, "track": info.get("track") or 0, "fps": fps,
                "items": [{"n": 0, "path": whole["file"], "offset": 0, "max_frames": 0, "text": whole["text"]}]}
    items = []
    for scene in sc["scenes"]:
        job = jobs["scenes"].get(str(scene["n"]))
        if job and job.get("file"):
            items.append({"n": scene["n"], "path": job["file"], "offset": int(round(scene["start"] * fps)), "text": scene["text"]})
    for a, b in zip(items, items[1:]):
        a["max_frames"] = b["offset"] - a["offset"]
    if items:
        items[-1]["max_frames"] = 0  # 0 = no limit
    return {"base_record_frame": base, "track": info.get("track") or 0, "fps": fps, "items": items}


def run_steps(run, cfg, first, last, log=print, cancel=None, mode=None, instructions=None, confirm=None):
    for n in range(first, min(last, 4) + 1):
        check_cancel(cancel)
        verbatim = n == 1 and cfg.get("verbatim") and cfg.get("mode") != "sts"
        log(f"--- {STEPS[n - 1]}{' (verbatim)' if verbatim else ''} ---")
        if n == 1:
            step_extract(run, cfg, log, cancel)
        elif n == 2:
            step_scenario(run, cfg, mode, instructions, log, cancel)
        elif n == 3:
            step_generate(run, cfg, None, log, cancel, confirm=confirm)
        elif n == 4:
            step_download(run, cfg, log, cancel)
        if n >= 2:
            for line in usage_report(run):
                log("Spent so far: " + line)
    if last >= 5:
        return read_json(run, "videos.json")
    return None


# ---------- HeyGen lists ----------

def list_avatar_looks(cfg, ownership="private"):
    out, token = {}, None
    while True:
        q = {"limit": 50, "ownership": ownership}
        if token:
            q["token"] = token
        r = heygen(cfg, "GET", "/v3/avatars/looks", query=q)
        for look in r.get("data") or []:
            out[f"{look['name']} ({look['id'][:6]})"] = look["id"]
        token = r.get("next_token")
        if not r.get("has_more") or not token or len(out) > 500:
            return out


def list_voices(cfg, kind="private"):
    out = list_voices(cfg, "public") if kind == "private" else {}
    token = None
    while True:
        q = {"limit": 100 if kind == "private" else 50, "type": kind}
        if kind == "public" and cfg.get("language") not in (None, "", "auto"):
            q["language"] = cfg["language"]
        if token:
            q["token"] = token
        r = heygen(cfg, "GET", "/v3/models/audio/voices", query=q)
        for v in r.get("data") or []:
            if v.get("status", "ACTIVE") == "ACTIVE":
                tag = "my" if kind == "private" else (v.get("gender") or "public")
                out[f"{v['name']} ({v.get('language') or '?'}, {tag})"] = v["voice_id"]
        token = r.get("next_token")
        if kind == "public" or not r.get("has_more") or not token or len(out) > 500:
            return out


# ---------- command line: test every step separately ----------

def main(argv=None):
    for s in (sys.stdout, sys.stderr):
        try:
            s.reconfigure(encoding="utf-8")
        except Exception:
            pass
    ap = argparse.ArgumentParser(description="AiVideoReconstructor steps (config: %s)" % CONFIG)
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("new", help="create a test run from video files (no Resolve needed)")
    p.add_argument("files", nargs="+")
    p.add_argument("--project", default="Test")
    p.add_argument("--fps", type=float, default=25.0)
    p.add_argument("--landscape", action="store_true", help="16:9 instead of 9:16")
    for name, hlp in (("extract", "step 1: subtitles"), ("scenario", "step 2: OpenAI scenario"), ("generate", "step 3: HeyGen jobs"),
                      ("images", "step 3a: only actor.png / background.png (OpenAI image, no HeyGen)"),
                      ("download", "step 4: wait and download"), ("place", "step 5 plan: what the Resolve script will place"),
                      ("status", "which steps are done"), ("usage", "tokens and money spent by the run")):
        p = sub.add_parser(name, help=hlp)
        p.add_argument("--run", required=True, help="run folder")
        if name == "extract":
            p.add_argument("--verbatim", action="store_true", help="verbatim subtitles (fillers, stutters, pauses, ↗/↘, CAPS)")
        if name == "images":
            p.add_argument("--force", action="store_true", help="make a new image even if one exists")
            p.add_argument("--yes", action="store_true", help="approve a new AI actor without asking")
        if name == "scenario":
            p.add_argument("--mode", choices=["keep", "rewrite", "sts"])
            p.add_argument("--instructions")
        if name == "generate":
            p.add_argument("--scenes", help="only these scene numbers, e.g. 1 or 1,3 (cheap HeyGen test)")
            p.add_argument("--dry-run", action="store_true", help="write heygen_requests.json, send nothing")
            p.add_argument("--yes", action="store_true", help="approve a new AI actor / HeyGen avatar without asking")
    sub.add_parser("login", help="sign in to the HeyGen web plan (videos billed in plan credits)")
    sub.add_parser("account", help="which HeyGen account / balance the plugin uses")
    sub.add_parser("avatars", help="list your HeyGen avatar looks")
    sub.add_parser("voices", help="list your HeyGen voices")
    a = ap.parse_args(argv)
    cfg = load_config()
    confirm = (lambda q: True) if getattr(a, "yes", False) else (
        lambda q: input(q.replace("\n\n", "\n") + "\n[y/N] ").strip().lower() in ("y", "yes", "д", "да"))
    if a.cmd == "new":
        h, w = (1080, 1920) if a.landscape else (1920, 1080)
        print(new_run_from_files(cfg, a.files, a.project, a.fps, w, h))
    elif a.cmd == "extract":
        if a.verbatim:
            cfg["verbatim"] = True
        step_extract(a.run, cfg)
    elif a.cmd == "scenario":
        step_scenario(a.run, cfg, a.mode, a.instructions)
    elif a.cmd == "generate":
        step_generate(a.run, cfg, {int(x) for x in a.scenes.split(",")} if a.scenes else None, dry_run=a.dry_run, confirm=confirm)
    elif a.cmd == "images":
        step_images(a.run, cfg, force=a.force, confirm=confirm)
    elif a.cmd == "download":
        step_download(a.run, cfg)
    elif a.cmd == "place":
        print(json.dumps(placement(a.run), ensure_ascii=False, indent=2))
    elif a.cmd == "usage":
        print("\n".join(usage_report(a.run)))
    elif a.cmd == "status":
        done = last_done_step(a.run)
        for n, title in enumerate(STEPS[:4], 1):
            print(("done   " if n <= done else "pending"), title)
    elif a.cmd == "login":
        acc = oauth_login()
        cfg["heygen_access"] = "oauth"
        save_config(cfg)
        print(f"Signed in: {acc['name']} {acc['email']} - {acc['money']}")
    elif a.cmd == "account":
        acc = heygen_account(cfg)
        print(f"{'Web plan (OAuth)' if oauth_mode(cfg) else 'API key'}: {acc['name']} {acc['email']} - {acc['money']}")
    elif a.cmd == "avatars":
        for k, v in list_avatar_looks(cfg).items():
            print(f"{k} = {v}")
    elif a.cmd == "voices":
        for k, v in list_voices(cfg).items():
            print(f"{k} = {v}")


if __name__ == "__main__":
    main()
