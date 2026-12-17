# AutoSubtitles (PipelineService module).
# The free Resolve's Lua sandbox has no file I/O, processes or HTTP. So "AutoSubtitles.lua" renders the
# timeline audio to a WAV and writes an AUTOSUBS_REQ line into Resolve's log (printerr); PipelineService hands it
# here: the WAV is transcribed with faster-whisper, split into subtitle cues and answered with tiny marker WAVs in
# the queue whose names carry the percent-encoded cues and style (read via MediaStorage:GetFileList). The Lua script
# then builds styled Text+ titles on the "Subtitles" track. The SRT copy goes to the episode Subtitles folder.
import ctypes, datetime, glob, json, math, os, re, shutil, socket, threading, time, traceback, urllib.request, wave
import queue as queue_mod
import tkinter as tk
from tkinter import ttk, messagebox, colorchooser

# Everything lives under Documents: Resolve's MediaStorage can't list AppData, and AppData writes made
# from packaged (MSIX) apps can be virtualized and invisible to other processes.
import pipeline_core as core

PREFIXES = ["AUTOSUBS"]
TITLE = "AutoSubtitles"
PLUGIN = "AutoSubtitles"
APP_DIR = core.Paths.plugin_dir(PLUGIN)
QUEUE = core.QUEUE
AUDIO = os.path.join(APP_DIR, "audio")   # Lua renders the timeline audio here
MODELS = os.path.join(APP_DIR, "models")
LOG = core.LOG
MODEL_NAMES = ["tiny", "base", "small", "medium", "large-v3"]
LANGUAGES = ["ru", "en", "uk", "de", "fr", "es", "it", "pt", "pl", "tr", "auto"]
CHUNK = 150  # marker name payload; keeps full paths well under MAX_PATH

# Kdenlive "Default" style used for the exposé Shorts: Arial 72 bold, white, opaque black box per line,
# bottom-centre with a 450 px margin on 1080x1920.
DEFAULT_STYLE = {
    "font": "Arial",
    "font_style": "Bold",
    "size": 0.082,
    "text_color": "#FFFFFF",
    "box": True,
    "box_color": "#000000",
    "box_opacity": 1.0,
    "box_pad_x": 0.012,
    "box_pad_y": 0.006,
    "box_round": 0.0,
    "outline": 0.0,
    "outline_color": "#000000",
    "pos_y": 0.25,
}
DEFAULTS = {
    "language": "ru",
    "model": "medium",
    "device": "cpu",
    "force_ipv4": True,  # IPv6 routes to the Hugging Face CDN stall on some networks
    "output_root": os.path.join(os.path.expanduser("~"), "Videos"),
    "max_chars": 26,
    "max_lines": 2,
    "max_duration": 4.5,
    "uppercase": False,
    "numbers_as_words": False,  # "5" -> "пять" / "five" in the subtitles (language of the subtitles)
    # "fusion": ONE clip on the "Subtitles" video track whose Fusion comp holds a Text+ per subtitle (the exact
    #           Text+ look, one timeline edit - placing many Text+ titles one by one crashed Resolve);
    # "track": Resolve's own subtitle track (SRT import; its look is the track style, not reachable by scripts);
    # "textplus": one Text+ title per subtitle on the "Subtitles" video track (the old way).
    "placement": "fusion",
    "subtitle_track": "SubtitlesVideo",  # name of the subtitle track (Template structure)
    "style": dict(DEFAULT_STYLE),
}


PLACEMENTS_UI = {"fusion": "Text+ in one Fusion clip (Subtitles track)",
                 "track": "Subtitle track (Resolve subtitles)",
                 "textplus": "Text+ titles one by one (Subtitles track)"}


class Cancelled(Exception):
    pass


def load_config(ctx=None):
    return core.plugin_config(PLUGIN, DEFAULTS, ctx)


def save_config(cfg):
    core.save_plugin_config(PLUGIN, cfg)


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


def safe_name(s, limit=80):
    s = re.sub(r'[<>:"/\\|?*\x00-\x1f]+', " ", s).strip().rstrip(".")
    return re.sub(r"\s+", " ", s)[:limit].strip() or "untitled"


# ---------- queue markers (answers to the Lua script) ----------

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


def style_string(style):
    out = []
    for k, v in style.items():
        if isinstance(v, bool):
            v = "1" if v else "0"
        elif isinstance(v, str) and v.startswith("#"):
            v = v[1:]
        out.append(f"{k}={v}")
    return ";".join(out)


def track_answer(cfg, srt=None, host=None):
    """Placement payloads: m = mode (fusion | track | textplus), n = subtitle track name, l = 'max_chars;max_seconds'
    (the subtitle settings the Lua script checks and applies), f = SRT for the subtitle track, h = host video
    of the Fusion clip ("fusion" mode)."""
    # Resolve takes whole seconds only for the caption duration limit ('4.5' is refused): rounded up, so no
    # subtitle of the plugin goes over Resolve's limit.
    out = {"m": cfg.get("placement") or "fusion", "n": cfg.get("subtitle_track") or "SubtitlesVideo",
           "l": f"{int(cfg['max_chars'])};{math.ceil(float(cfg['max_duration']))}"}
    if srt:
        out["f"] = srt
    if host:
        out["h"] = host
    return out


def parse_frame(text):
    """'width;height;fps' sent by the Lua script -> (1080, 1920, 25.0)."""
    try:
        w, h, fps = (text or "").split(";")
        return int(float(w)), int(float(h)), float(fps)
    except ValueError:
        return 1080, 1920, 25.0


def make_host(path, seconds, frame):
    """Black video the Fusion clip of the "fusion" mode sits on (its comp ignores the picture and draws the
    subtitles over transparency): timeline size and frame rate, as long as the subtitles."""
    w, h, fps = frame
    ffmpeg = core.find_ffmpeg()
    if not ffmpeg:
        raise RuntimeError("ffmpeg not found (winget install Gyan.FFmpeg)")
    r = core.run_hidden([ffmpeg, "-y", "-v", "error", "-f", "lavfi", "-i",
                         f"color=c=black:s={w}x{h}:r={fps:g}:d={seconds:.3f}", "-c:v", "libx264", "-preset",
                         "ultrafast", "-crf", "51", "-pix_fmt", "yuv420p", "-an", path], capture_output=True, text=True)
    if r.returncode != 0 or not os.path.isfile(path):
        raise RuntimeError("ffmpeg could not make the subtitle clip: " + (r.stderr or "")[-300:])
    return path


def parse_blocked(text):
    """'cover_end|s-e,s-e' (seconds from the timeline start, sent by the Lua script) -> (cover_end, [(s, e)])."""
    head, _, spans = (text or "").partition("|")
    try:
        cover = float(head or 0)
    except ValueError:
        cover = 0.0
    out = []
    for sp in spans.split(","):
        a, _, b = sp.partition("-")
        try:
            out.append((float(a), float(b)))
        except ValueError:
            pass
    return cover, out


def filter_cues(cues, blocked):
    """Same rule as the Text+ placement: nothing on the cover frames; a cue cut by a TextFillers clip keeps its
    longest free part; a cue inside one is dropped."""
    cover, spans = blocked
    out = []
    for s, e, t in cues:
        pieces = [(max(s, cover), e)]
        for bs, be in spans:
            nxt = []
            for ps, pe in pieces:
                if be <= ps or bs >= pe:
                    nxt.append((ps, pe))
                else:
                    if bs > ps:
                        nxt.append((ps, bs))
                    if be < pe:
                        nxt.append((be, pe))
            pieces = nxt
        best = max(pieces, key=lambda p: p[1] - p[0], default=None)
        if best and best[1] - best[0] >= 0.05:
            out.append((best[0], best[1], t))
    return out


def send_answer(req_id, style=None, cues=None, extra=None):
    """res_<id>_sNNNN_<chunk>.wav = style, res_<id>_cNNNN_<chunk>.wav = cues
    (start_ms RS end_ms RS text, cues separated by US), extra = {letter: text}, then res_<id>_end / _cancel."""
    payloads = []
    if style is not None:
        payloads.append(("s", style_string(style)))
    if cues is not None:
        payloads.append(("c", "\x1f".join(f"{int(s * 1000)}\x1e{int(e * 1000)}\x1e{t}" for s, e, t in cues)))
    for k, v in (extra or {}).items():
        payloads.append((k, v))
    for kind, value in payloads:
        enc = encode(value)
        for n in range(0, len(enc), CHUNK):
            write_marker(f"res_{req_id}_{kind}{n // CHUNK:04d}_{enc[n:n + CHUNK]}.wav")
    write_marker(f"res_{req_id}_{'end' if payloads else 'cancel'}.wav")


# ---------- model download ----------

_orig_getaddrinfo = socket.getaddrinfo


def force_ipv4(enabled):
    def gai(host, port, family=0, type=0, proto=0, flags=0):
        try:
            res = _orig_getaddrinfo(host, port, socket.AF_INET, type, proto, flags)
            if res:
                return res
        except socket.gaierror:
            pass
        return _orig_getaddrinfo(host, port, family, type, proto, flags)
    socket.getaddrinfo = gai if enabled else _orig_getaddrinfo


def http_get(url, headers=None, timeout=60):
    h = {"User-Agent": "AutoSubtitlesResolve/1.0"}
    h.update(headers or {})
    return urllib.request.urlopen(urllib.request.Request(url, headers=h), timeout=timeout)


def download(url, dest, report, cancel, parts=16):
    """Parallel ranged download: one connection to the HF CDN is often throttled to <1 MB/s."""
    with http_get(url, {"Range": "bytes=0-0"}) as r:
        cr = r.headers.get("Content-Range") if r.status == 206 else None
        total = int(cr.split("/")[1]) if cr else int(r.headers.get("Content-Length") or 0)
    tmp = dest + ".part"
    name = os.path.basename(dest)
    if not cr or total < 16 * 1024 * 1024:
        with http_get(url) as r, open(tmp, "wb") as f:
            shutil.copyfileobj(r, f)
        os.replace(tmp, dest)
        return
    with open(tmp, "wb") as f:
        f.truncate(total)
    done, errors, lock = [0], [], threading.Lock()
    size = -(-total // parts)

    def worker(a, b):
        pos, tries = a, 0
        while pos <= b and not cancel.is_set():
            try:
                with http_get(url, {"Range": f"bytes={pos}-{b}"}, timeout=30) as r, open(tmp, "r+b") as f:
                    if r.status != 206:
                        raise RuntimeError(f"server ignored the byte range (HTTP {r.status})")
                    f.seek(pos)
                    while not cancel.is_set():
                        chunk = r.read(1 << 20)
                        if not chunk:
                            break
                        chunk = chunk[: b - pos + 1]
                        f.write(chunk)
                        pos += len(chunk)
                        with lock:
                            done[0] += len(chunk)
            except Exception as e:
                tries += 1
                if tries > 8:
                    errors.append(e)
                    return
                time.sleep(2)

    threads = [threading.Thread(target=worker, args=(i * size, min(total - 1, (i + 1) * size - 1)), daemon=True)
               for i in range(parts)]
    for t in threads:
        t.start()
    while any(t.is_alive() for t in threads):
        report(done[0] / total, f"Downloading model {name}: {done[0] >> 20} / {total >> 20} MB")
        time.sleep(0.5)
    if cancel.is_set():
        raise Cancelled()
    if errors or done[0] < total:
        raise RuntimeError(f"Download of {name} failed: {errors[0] if errors else 'incomplete'}")
    os.replace(tmp, dest)


def ensure_model(cfg, report, cancel):
    name = cfg["model"]
    path = os.path.join(MODELS, name)
    if os.path.isfile(os.path.join(path, "model.bin")) and os.path.isfile(os.path.join(path, "config.json")):
        return path
    force_ipv4(cfg.get("force_ipv4", True))
    repo = f"Systran/faster-whisper-{name}"
    report(None, f"Looking up model {repo}...")
    with http_get(f"https://huggingface.co/api/models/{repo}", timeout=30) as r:
        files = [s["rfilename"] for s in json.load(r).get("siblings", [])]
    files = [f for f in files if not f.startswith(".") and f.lower() != "readme.md"]
    tmp_dir = path + ".download"
    os.makedirs(tmp_dir, exist_ok=True)
    for f in files:
        dest = os.path.join(tmp_dir, f)
        if not os.path.exists(dest):
            download(f"https://huggingface.co/{repo}/resolve/main/{f}", dest, report, cancel)
    if os.path.exists(path):
        shutil.rmtree(path, ignore_errors=True)
    os.replace(tmp_dir, path)
    return path


# ---------- transcription and cue building ----------

def load_audio(path):
    """16 kHz mono float32 from a PCM WAV (Resolve renders 16/24-bit), without ffmpeg/PyAV."""
    import numpy as np
    with wave.open(path) as w:
        ch, sw, sr, n = w.getnchannels(), w.getsampwidth(), w.getframerate(), w.getnframes()
        raw = w.readframes(n)
    if sw == 3:
        b = np.frombuffer(raw, np.uint8).reshape(-1, 3).astype(np.int32)
        a = b[:, 0] | (b[:, 1] << 8) | (b[:, 2] << 16)
        a = (np.where(a >= 1 << 23, a - (1 << 24), a) / float(1 << 23)).astype(np.float32)
    elif sw == 2:
        a = np.frombuffer(raw, np.int16).astype(np.float32) / 32768
    elif sw == 4:
        a = np.frombuffer(raw, np.int32).astype(np.float32) / 2147483648
    else:
        a = (np.frombuffer(raw, np.uint8).astype(np.float32) - 128) / 128
    a = a[: len(a) // ch * ch].reshape(-1, ch).mean(axis=1)
    if sr == 16000:
        return a
    t = np.arange(0, len(a) / sr, 1 / 16000)
    return np.interp(t, np.arange(len(a)) / sr, a).astype(np.float32)


def level_audio(a, sr=16000, target=0.1, max_gain=30.0, floor=0.002):
    """Brings quiet parts (clip audio next to a loud voice-over) up to the same loudness.
    Whisper normalises each 30 s window to its loudest part and the VAD has a fixed threshold,
    so quiet speech beside loud speech was dropped. Silence (below `floor`) is not boosted."""
    import numpy as np
    win = int(sr * 0.4)
    n = -(-len(a) // win)
    pad = np.zeros(n * win, np.float32)
    pad[: len(a)] = a
    rms = np.sqrt((pad.reshape(n, win) ** 2).mean(axis=1))
    k = 5  # ~2 s smoothing so the gain doesn't pump inside words
    rms = np.convolve(np.pad(rms, k, mode="edge"), np.ones(2 * k + 1) / (2 * k + 1), mode="same")[k:-k]
    gain = np.where(rms > floor, np.minimum(target / np.maximum(rms, 1e-9), max_gain), 1.0)
    gain = np.interp(np.arange(len(a)), np.arange(n) * win + win / 2, gain).astype(np.float32)
    return np.clip(a * gain, -1.0, 1.0)


def fmt_time(sec):
    return f"{int(sec // 60)}:{int(sec % 60):02d}"


def transcribe(cfg, model_dir, wav, report, cancel):
    report(None, "Loading the speech model...")
    import numpy as np
    from faster_whisper import WhisperModel
    device = cfg.get("device", "cpu")
    model = WhisperModel(model_dir, device=device, compute_type="int8" if device == "cpu" else "float16")
    audio = level_audio(load_audio(wav))
    duration = max(len(audio) / 16000, 0.1)
    lang = cfg.get("language") or "auto"
    report(0, "Transcribing...")
    # The whole timeline is cut into <=25 s pieces at its quietest points and EVERY piece that isn't
    # silent goes to Whisper on its own - no VAD and no "no speech" skipping, so clip audio between
    # voice-over parts can't be dropped. Only segments Whisper itself is sure are not speech are removed.
    chunks = split_chunks(audio)

    def run(a, b):
        """Words of audio[a:b] (samples) with timeline times."""
        off, out = a / 16000, []
        segments, _info = model.transcribe(audio[a:b], language=None if lang == "auto" else lang,
                                           word_timestamps=True, beam_size=5, vad_filter=False,
                                           no_speech_threshold=None, condition_on_previous_text=False)
        cfg.setdefault("detected_language", getattr(_info, "language", None))  # for "numbers as words" with auto
        for seg in segments:
            if seg.no_speech_prob > 0.9 and seg.avg_logprob < -1.2:
                continue
            for w in seg.words or []:
                t = w.word.strip()
                if t:
                    out.append((t, off + float(w.start), off + float(w.end)))
        return out

    words = []
    for i, (a, b) in enumerate(chunks):
        if cancel.is_set():
            raise Cancelled()
        report(a / len(audio), f"Transcribing... {fmt_time(a / 16000)} / {fmt_time(duration)}")
        if float(np.sqrt((audio[a:b] ** 2).mean())) < 0.003:
            continue  # silence
        got = run(a, b)
        # Whisper sometimes stops early inside a piece (e.g. where another voice starts) and drops the rest.
        # Every gap of the piece without words that still sounds like speech is recognised again on its own.
        for gs, ge in speech_gaps(audio, a, b, got):
            if cancel.is_set():
                raise Cancelled()
            got += [w for w in run(gs, ge) if w[1] >= gs / 16000 - 0.05 and w[2] <= ge / 16000 + 0.05]
        words += sorted(got, key=lambda w: w[1])
    report(1.0, "Transcribing... done")
    return words


def speech_gaps(audio, a, b, words, sr=16000, min_gap=1.0, min_speech=0.5, level=0.02):
    """[(start, end)] sample ranges inside audio[a:b] that have no recognised words, last at least min_gap s and
    hold at least min_speech s of 0.1 s frames louder than `level` (the audio is levelled to ~0.1 RMS)."""
    import numpy as np
    covered = sorted((int(s * sr), int(e * sr)) for _, s, e in words)
    gaps, pos = [], a
    for s, e in covered + [(b, b)]:
        if s - pos >= min_gap * sr:
            gaps.append((pos, min(s, b)))
        pos = max(pos, e)
    hop, out = sr // 10, []
    for gs, ge in gaps:
        piece = audio[gs:ge]
        n = len(piece) // hop
        if n == 0:
            continue
        rms = np.sqrt((piece[: n * hop].reshape(n, hop) ** 2).mean(axis=1))
        if (rms > level).sum() * 0.1 >= min_speech:
            out.append((max(a, gs - hop), min(b, ge + hop)))  # 0.1 s margin so no word is cut
    return out


def split_chunks(audio, sr=16000, max_len=25.0, min_len=12.0):
    """[(start, end)] sample ranges covering the whole audio, cut at the quietest 0.1 s frame."""
    import numpy as np
    hop = sr // 10
    n = len(audio) // hop
    rms = np.sqrt((audio[: n * hop].reshape(n, hop) ** 2).mean(axis=1)) if n else np.zeros(0)
    out, start = [], 0
    while start < len(audio):
        if len(audio) - start <= (max_len + 3) * sr:
            out.append((start, len(audio)))
            break
        lo, hi = (start + int(min_len * sr)) // hop, (start + int(max_len * sr)) // hop
        cut = (lo + int(np.argmin(rms[lo:hi]))) * hop + hop // 2
        out.append((start, cut))
        start = cut
    return out


def wrap(text, width):
    """Greedy wrap; two-line results are rebalanced so the lines have similar length."""
    words = text.split()
    lines, cur = [], ""
    for w in words:
        if cur and len(cur) + 1 + len(w) > width:
            lines.append(cur)
            cur = w
        else:
            cur = (cur + " " + w).strip()
    if cur:
        lines.append(cur)
    if len(lines) == 2:
        best = None
        for k in range(1, len(words)):
            a, b = " ".join(words[:k]), " ".join(words[k:])
            if len(a) <= width and len(b) <= width:
                m = max(len(a), len(b))
                if best is None or m < best[0]:
                    best = (m, [a, b])
        if best:
            lines = best[1]
    return lines


NUM_RE = re.compile(r"^(\W*?)(\d+(?:[.,]\d+)?)(%?)(\W*)$")
PERCENT = {"ru": "процентов", "en": "percent", "vi": "phần trăm"}


def number_words(text, lang):
    """'5,' -> 'пять,'; '2,5%' -> 'две целых пять десятых процентов'. Other tokens ('3-х', 'COVID-19') stay."""
    m = NUM_RE.match(text)
    if not m:
        return text
    lead, num, pct, tail = m.groups()
    from num2words import num2words
    value = float(num.replace(",", ".")) if ("," in num or "." in num) else int(num)
    words = num2words(value, lang=lang)
    if pct:
        words += " " + PERCENT.get(lang, "percent")
    return lead + words + tail


def spell_numbers(words, cfg):
    """Numbers as words in the language of the subtitles (setting "Numbers as words")."""
    lang = cfg.get("language")
    if not lang or lang == "auto":
        lang = cfg.get("detected_language") or "ru"
    try:
        import num2words  # noqa: F401
    except ImportError:
        log_error("numbers as words: num2words is not installed (run install.ps1)")
        return words
    out = []
    for t, s, e in words:
        try:
            out.append((number_words(t, lang), s, e))
        except Exception:  # unsupported language or number: keep the digits
            out.append((t, s, e))
    return out


def build_cues(words, cfg):
    if cfg.get("numbers_as_words"):
        words = spell_numbers(words, cfg)
    width, max_lines = int(cfg["max_chars"]), int(cfg["max_lines"])
    max_dur = float(cfg["max_duration"])
    groups, cur = [], []
    for t, s, e in words:
        if cur:
            text = " ".join(x[0] for x in cur) + " " + t
            if len(wrap(text, width)) > max_lines or e - cur[0][1] > max_dur or s - cur[-1][2] > 0.8:
                groups.append(cur)
                cur = []
        cur.append((t, s, e))
        length = len(" ".join(x[0] for x in cur))
        if (t[-1] in ".!?…" and length >= width * 0.5) or (t[-1] in ",;:" and length >= width):
            groups.append(cur)
            cur = []
    if cur:
        groups.append(cur)
    cues = []
    for i, g in enumerate(groups):
        s, e = g[0][1], g[-1][2]
        nxt = groups[i + 1][0][1] if i + 1 < len(groups) else None
        if nxt is not None and nxt - e < 0.5:
            e = nxt  # no flicker between close cues
        e = max(e, s + 0.7)
        if nxt is not None:
            e = min(e, nxt)
        text = " ".join(x[0] for x in g)
        if cfg.get("uppercase"):
            text = text.upper()
        cues.append((s, e, "\n".join(wrap(text, width))))
    return cues


def srt_time(t):
    ms = int(round(t * 1000))
    return f"{ms // 3600000:02d}:{ms // 60000 % 60:02d}:{ms // 1000 % 60:02d},{ms % 1000:03d}"


def write_srt(cues, path):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        for i, (s, e, t) in enumerate(cues, 1):
            f.write(f"{i}\n{srt_time(s)} --> {srt_time(e)}\n{t}\n\n")


# ---------- UI ----------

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

    def pick(self):
        c = colorchooser.askcolor(self.color, parent=self)[1]
        if c:
            self.color = c.upper()
            self.swatch.configure(bg=self.color)


class SettingsDialog(tk.Toplevel):
    """Subtitle style + transcription settings. on_done(cfg) is called after Save/Apply, or None on cancel."""

    def __init__(self, master, cfg, apply_label, on_done, title):
        super().__init__(master)
        self.cfg, self.on_done, self.finished = cfg, on_done, False
        self.title(title)
        self.resizable(False, False)
        self.protocol("WM_DELETE_WINDOW", self.cancel)
        st = cfg["style"]
        pad = {"padx": 8, "pady": 3}
        self.vars = {}

        look = ttk.LabelFrame(self, text="Style")
        look.grid(row=0, column=0, sticky="nsew", padx=8, pady=6)
        r = 0

        def row(parent, label, widget):
            nonlocal r
            ttk.Label(parent, text=label).grid(row=r, column=0, sticky="w", **pad)
            widget.grid(row=r, column=1, sticky="w", **pad)
            r += 1
            return widget

        def entry(parent, label, key, value, width=10):
            v = tk.StringVar(value=str(value))
            self.vars[key] = v
            return row(parent, label, ttk.Entry(parent, textvariable=v, width=width))

        entry(look, "Font", "font", st["font"], 22)
        v = tk.StringVar(value=st["font_style"])
        self.vars["font_style"] = v
        row(look, "Font style", ttk.Combobox(look, textvariable=v, width=19,
                                              values=["Regular", "Bold", "Italic", "Bold Italic", "Semibold", "Black"]))
        entry(look, "Size (0.082 = Kdenlive 72)", "size", st["size"])
        self.text_color = row(look, "Text color", ColorButton(look, st["text_color"]))
        self.box = tk.BooleanVar(value=bool(st["box"]))
        row(look, "Background box", ttk.Checkbutton(look, variable=self.box))
        self.box_color = row(look, "Box color", ColorButton(look, st["box_color"]))
        entry(look, "Box opacity (0-1)", "box_opacity", st["box_opacity"])
        entry(look, "Box padding X", "box_pad_x", st["box_pad_x"])
        entry(look, "Box padding Y", "box_pad_y", st["box_pad_y"])
        entry(look, "Box corner rounding", "box_round", st["box_round"])
        entry(look, "Outline thickness (0 = off)", "outline", st["outline"])
        self.outline_color = row(look, "Outline color", ColorButton(look, st["outline_color"]))
        entry(look, "Vertical position (0 bottom - 1 top)", "pos_y", st["pos_y"])

        r = 0
        tr = ttk.LabelFrame(self, text="Transcription")
        tr.grid(row=0, column=1, sticky="nsew", padx=8, pady=6)
        v = tk.StringVar(value=cfg["language"])
        self.vars["language"] = v
        row(tr, "Language", ttk.Combobox(tr, textvariable=v, values=LANGUAGES, width=10))
        v = tk.StringVar(value=cfg["model"])
        self.vars["model"] = v
        row(tr, "Model", ttk.Combobox(tr, textvariable=v, values=MODEL_NAMES, state="readonly", width=10))
        entry(tr, "Max characters per line", "max_chars", cfg["max_chars"])
        entry(tr, "Max lines", "max_lines", cfg["max_lines"])
        entry(tr, "Max seconds per subtitle", "max_duration", cfg["max_duration"])
        self.upper = tk.BooleanVar(value=bool(cfg["uppercase"]))
        row(tr, "UPPERCASE", ttk.Checkbutton(tr, variable=self.upper))
        self.num_words = tk.BooleanVar(value=bool(cfg.get("numbers_as_words")))
        row(tr, "Numbers as words (5 -> пять)", ttk.Checkbutton(tr, variable=self.num_words))
        self.placement = tk.StringVar(value=PLACEMENTS_UI.get(cfg.get("placement") or "track", PLACEMENTS_UI["track"]))
        row(tr, "Place subtitles on", ttk.Combobox(tr, textvariable=self.placement, values=list(PLACEMENTS_UI.values()),
                                                   state="readonly", width=34))
        entry(tr, "Subtitle track name", "subtitle_track", cfg.get("subtitle_track") or "SubtitlesVideo")
        entry(tr, "SRT output root", "output_root", cfg["output_root"], 28)
        ttk.Label(tr, text="SRT goes to <root>\\Projects\\<project>\\", foreground="#777").grid(
            row=r, column=0, columnspan=2, sticky="w", padx=8)

        b = ttk.Frame(self)
        b.grid(row=1, column=0, columnspan=2, sticky="ew", padx=8, pady=8)
        ttk.Button(b, text="Reset style to Kdenlive default", command=self.reset).pack(side="left")
        ttk.Button(b, text=apply_label, command=self.save).pack(side="right", padx=4)
        ttk.Button(b, text="Cancel", command=self.cancel).pack(side="right")
        core.bring_to_front(self)

    def reset(self):
        for k in ("font", "font_style", "size", "box_opacity", "box_pad_x", "box_pad_y", "box_round", "outline", "pos_y"):
            self.vars[k].set(str(DEFAULT_STYLE[k]))
        self.box.set(DEFAULT_STYLE["box"])
        for w, k in ((self.text_color, "text_color"), (self.box_color, "box_color"), (self.outline_color, "outline_color")):
            w.color = DEFAULT_STYLE[k]
            w.swatch.configure(bg=w.color)

    def save(self):
        try:
            st = {
                "font": self.vars["font"].get().strip() or "Arial",
                "font_style": self.vars["font_style"].get().strip() or "Regular",
                "size": float(self.vars["size"].get()),
                "text_color": self.text_color.color,
                "box": bool(self.box.get()),
                "box_color": self.box_color.color,
                "box_opacity": min(1.0, max(0.0, float(self.vars["box_opacity"].get()))),
                "box_pad_x": float(self.vars["box_pad_x"].get()),
                "box_pad_y": float(self.vars["box_pad_y"].get()),
                "box_round": float(self.vars["box_round"].get()),
                "outline": float(self.vars["outline"].get()),
                "outline_color": self.outline_color.color,
                "pos_y": float(self.vars["pos_y"].get()),
            }
            self.cfg.update(
                language=self.vars["language"].get().strip() or "auto",
                model=self.vars["model"].get(),
                max_chars=max(8, int(self.vars["max_chars"].get())),
                max_lines=max(1, int(self.vars["max_lines"].get())),
                max_duration=max(1.0, float(self.vars["max_duration"].get())),
                uppercase=bool(self.upper.get()),
                numbers_as_words=bool(self.num_words.get()),
                placement=next((k for k, v in PLACEMENTS_UI.items() if v == self.placement.get()), "track"),
                subtitle_track=self.vars["subtitle_track"].get().strip() or "SubtitlesVideo",
                output_root=self.vars["output_root"].get().strip() or DEFAULTS["output_root"],
                style=st,
            )
        except ValueError as e:
            messagebox.showerror("AutoSubtitles", f"Check the numbers: {e}", parent=self)
            return
        save_config(self.cfg)
        self.finished = True
        self.destroy()
        self.on_done(self.cfg)

    def cancel(self):
        if not self.finished:
            self.finished = True
            self.destroy()
            self.on_done(None)


class JobWindow(tk.Toplevel):
    """Progress window for one 'Auto Subtitles' run: model download, transcription, answer."""

    def __init__(self, master, req_id, project, timeline, wav, blocked="", frame=""):
        super().__init__(master)
        self.req_id, self.project, self.timeline, self.wav = req_id, project, timeline, wav
        self.blocked = parse_blocked(blocked)
        self.frame = parse_frame(frame)
        self.track_srt = self.host = None
        self.ctx = core.context(project, timeline)
        self.cfg = load_config(self.ctx)
        if self.ctx.get("kind"):  # pipeline project: recognise the timeline's language
            self.cfg["language"] = core.LANG_CODES.get(self.ctx["lang"], self.cfg["language"])
        self.cancel_ev, self.events, self.answered = threading.Event(), queue_mod.Queue(), False
        self.title(f"AutoSubtitles - {project}")
        self.resizable(False, False)
        self.protocol("WM_DELETE_WINDOW", self.cancel)
        self.status = ttk.Label(self, text="Starting...", width=60)
        self.status.pack(padx=12, pady=(12, 4), anchor="w")
        self.bar = ttk.Progressbar(self, length=420, mode="indeterminate")
        self.bar.pack(padx=12, pady=4)
        self.bar.start(15)
        b = ttk.Frame(self)
        b.pack(fill="x", padx=12, pady=(4, 12))
        ttk.Button(b, text="Cancel", command=self.cancel).pack(side="right")
        core.bring_to_front(self)
        threading.Thread(target=self.work, daemon=True).start()
        self.after(100, self.pump)

    def report(self, fraction, text):
        self.events.put(("progress", fraction, text))

    def work(self):
        try:
            model_dir = ensure_model(self.cfg, self.report, self.cancel_ev)
            words = transcribe(self.cfg, model_dir, self.wav, self.report, self.cancel_ev)
            cues = build_cues(words, self.cfg)
            if cues:
                folder = core.episode_subdir(self.ctx, "Subtitles") or core.legacy_project_dir(self.project)
                srt = os.path.join(folder, safe_name(self.timeline) + ".srt")
                try:
                    write_srt(cues, srt)
                    self.srt = srt
                except OSError:
                    log_error("write srt")
                placement = self.cfg.get("placement") or "fusion"
                if placement in ("track", "fusion"):
                    # Without the cover frames and the TextFillers clips (Text+ one by one does this in Lua).
                    kept = filter_cues(cues, self.blocked)
                    if kept and placement == "track":
                        self.track_srt = os.path.join(folder, safe_name(self.timeline) + ".track.srt")
                        write_srt(kept, self.track_srt)
                    if kept and placement == "fusion":
                        self.report(None, "Making the subtitle clip...")
                        self.host = make_host(os.path.join(folder, safe_name(self.timeline) + ".subtitles.mp4"),
                                              kept[-1][1] + 0.5, self.frame)
                    cues = kept
            self.events.put(("done", cues))
        except Cancelled:
            self.events.put(("cancelled",))
        except Exception as e:
            log_error("job")
            self.events.put(("error", str(e) or e.__class__.__name__))

    def pump(self):
        try:
            while True:
                ev = self.events.get_nowait()
                if ev[0] == "progress":
                    _, fraction, text = ev
                    self.status.configure(text=text)
                    if fraction is None:
                        if str(self.bar["mode"]) != "indeterminate":
                            self.bar.configure(mode="indeterminate")
                            self.bar.start(15)
                    else:
                        if str(self.bar["mode"]) != "determinate":
                            self.bar.stop()
                            self.bar.configure(mode="determinate", maximum=1000)
                        self.bar["value"] = int(fraction * 1000)
                elif ev[0] == "done":
                    cues = ev[1]
                    if cues:
                        core.mark_step(self.ctx, "Subtitles")
                        if getattr(self, "srt", None) and self.ctx.get("kind") == "Episode":  # only AutoSubtitles
                            core.set_localization(self.ctx, self.ctx["lang"], subtitlesCreated=True,
                                                  subtitlesFile="Subtitles/" + os.path.basename(self.srt))
                        self.finish(lambda: send_answer(self.req_id, self.cfg["style"], cues,
                                                        track_answer(self.cfg, self.track_srt, self.host)))
                    else:
                        self.finish(lambda: send_answer(self.req_id))
                        messagebox.showinfo("AutoSubtitles", "No speech was found in the timeline audio.")
                    return
                elif ev[0] == "cancelled":
                    self.finish(lambda: send_answer(self.req_id))
                    return
                elif ev[0] == "error":
                    self.finish(lambda: send_answer(self.req_id))
                    messagebox.showerror("AutoSubtitles", ev[1])
                    return
        except queue_mod.Empty:
            pass
        self.after(150, self.pump)

    def finish(self, answer):
        if not self.answered:
            self.answered = True
            answer()
        try:  # the last render is kept for checking what the timeline audio contained
            os.replace(self.wav, os.path.join(APP_DIR, "last_render.wav"))
        except OSError:
            pass
        self.destroy()

    def cancel(self):
        self.status.configure(text="Cancelling...")
        self.cancel_ev.set()


# ---------- PipelineService entry ----------

SPACER = os.path.join(APP_DIR, "spacer.wav")  # the Lua script reads this path (APP .. SEP .. "spacer.wav")


def ensure_spacer(seconds=180):
    """Silent WAV the Lua script lays after the timeline end while it builds titles: Resolve keeps the playhead
    inside the timeline, so without it the build area past the end can't be reached."""
    if os.path.isfile(SPACER) and os.path.getsize(SPACER) > 1000:
        return
    tmp = SPACER + ".tmp"
    with wave.open(tmp, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(8000)
        w.writeframes(b"\x00\x00" * 8000 * seconds)
    os.replace(tmp, SPACER)


def handle(svc, kind, parts):
    # AUTOSUBS_REQ id mode(subs|style) project timeline wav
    if kind != "AUTOSUBS_REQ" or len(parts) < 6:
        return
    for d in (AUDIO, MODELS):
        os.makedirs(d, exist_ok=True)
    ensure_spacer()
    for path in glob.glob(os.path.join(AUDIO, "*")):  # old renders
        try:
            if time.time() - os.path.getmtime(path) > 6 * 3600:
                os.remove(path)
        except OSError:
            pass
    req_id, mode, project, timeline, wav = parts[1:6]
    blocked = parts[6] if len(parts) > 6 else ""
    frame = parts[7] if len(parts) > 7 else ""
    project = project or "Untitled Project"
    if mode == "subs":
        JobWindow(svc.root, req_id, project, timeline or "Timeline", wav, blocked, frame)
    else:
        SettingsDialog(svc.root, load_config(core.context(project, timeline)), "Apply to subtitles",
                       lambda cfg, r=req_id: send_answer(r, cfg["style"], None, track_answer(cfg)) if cfg
                       else send_answer(r),
                       f"Subtitle Style - {project}")
