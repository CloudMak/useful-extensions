# Transcripts of Cutlist fragments (Transcripts\<ClipId>.json in the episode folder: text + time marks) and the
# Cutlist sync with the SourceFragments track. Used by CreateNewEpisode, AiVideoReconstructor (and later
# ClipAnalyser, VideoLocalizer). Speech is recognised locally with faster-whisper (models of AutoSubtitles).
import os, tempfile, threading

import pipeline_core as core

_MODEL = {"name": None, "model": None}
_LOCK = threading.Lock()


def models_dir():
    return os.path.join(core.Paths.plugin_dir("AutoSubtitles"), "models")


def whisper(name):
    from faster_whisper import WhisperModel
    with _LOCK:
        if _MODEL["name"] != name:
            local = os.path.join(models_dir(), name)
            _MODEL["model"] = WhisperModel(local if os.path.isdir(local) else name, device="cpu", compute_type="int8",
                                           download_root=models_dir())
            _MODEL["name"] = name
        return _MODEL["model"]


def extract_audio(path, start, end):
    ffmpeg = core.find_ffmpeg()
    if not ffmpeg:
        raise RuntimeError("ffmpeg not found (winget install Gyan.FFmpeg)")
    fd, wav = tempfile.mkstemp(suffix=".wav")
    os.close(fd)
    r = core.run_hidden([ffmpeg, "-y", "-v", "error", "-ss", "%.3f" % start, "-t", "%.3f" % max(end - start, 0.1),
                         "-i", path, "-vn", "-ac", "1", "-ar", "16000", "-c:a", "pcm_s16le", wav], capture_output=True, text=True)
    if r.returncode != 0:
        raise RuntimeError("ffmpeg: " + (r.stderr or "")[-300:])
    return wav


def load_wav(path):
    """16 kHz mono 16-bit WAV (made by extract_audio) -> float32 numpy array."""
    import wave
    import numpy as np
    with wave.open(path) as w:
        raw = w.readframes(w.getnframes())
    return np.frombuffer(raw, np.int16).astype(np.float32) / 32768


def transcribe_range(ctx, path, start, end, key):
    """Transcript of path[start, end] (seconds) -> Transcripts/<key>.json (time marks from `start`); returns
    (data, relative path). Used for Cutlist clips and for clips that are not in the Cutlist (reconstructions)."""
    cfg = core.settings(ctx)
    lang = core.LANG_CODES.get(cfg["Pipeline"].get("MainLanguage") or "Ru", "ru")
    model_name = cfg.get("AutoSubtitles", {}).get("model") or "medium"
    wav = extract_audio(path, start, end)
    try:
        # A numpy array, not the path: faster-whisper's own decoder (PyAV) breaks with some av versions.
        segments, _ = whisper(model_name).transcribe(load_wav(wav), language=lang, word_timestamps=True,
                                                     vad_filter=False, condition_on_previous_text=False)
        segs, words = [], []
        for s in segments:
            segs.append({"start": round(s.start, 3), "end": round(s.end, 3), "text": s.text.strip()})
            for w in s.words or []:
                words.append({"start": round(w.start, 3), "end": round(w.end, 3), "word": w.word.strip()})
    finally:
        try:
            os.remove(wav)
        except OSError:
            pass
    data = {"ClipId": key, "Language": lang, "Text": " ".join(s["text"] for s in segs).strip(),
            "Segments": segs, "Words": words, "Source": core.to_rel(path), "Start": start, "End": end}
    rel = "Transcripts/%s.json" % key
    core.write_json(os.path.join(ctx["folder"], *rel.split("/")), data)
    return data, rel


def transcribe_clip(ctx, folder, clip):
    """Writes Transcripts/<ClipId>.json and the Cutlist's Transcript field; returns the transcript."""
    data, rel = transcribe_range(dict(ctx, folder=folder), core.to_abs(clip["SourceFile"]), float(clip["Start"]),
                                 float(clip["End"]), clip["ClipId"])
    core.update_clip(folder, clip["ClipId"], Transcript=rel)
    return data


def make_missing(ctx, on_error=None):
    """Transcripts of every Cutlist clip that has none yet."""
    folder = ctx.get("folder")
    if not folder:
        return
    failed = []
    for clip in core.load_cutlist(folder):
        if clip.get("Transcript") and os.path.isfile(os.path.join(folder, *clip["Transcript"].split("/"))):
            continue
        try:
            transcribe_clip(ctx, folder, clip)
        except Exception as e:
            core.log_error("transcript " + clip["ClipId"])
            failed.append(f"{clip['ClipId']}: {e}")
    if failed and on_error:
        on_error("Transcripts not made:\n" + "\n".join(failed[:10]))


def sync_cutlist(ctx, items, tolerance=0.05):
    """items = [(path, start_sec, end_sec)] of the SourceFragments clips -> their ClipIds.
    Clips missing from the Cutlist (e.g. cut later from another video) are added; the caller makes transcripts."""
    folder = ctx.get("folder")
    if not folder or ctx.get("kind") != "Episode":
        return []
    clips = core.load_cutlist(folder)
    ids, added = [], False
    for path, start, end in items:
        rel = core.to_rel(path)
        hit = next((c for c in clips if os.path.normcase(core.to_abs(c["SourceFile"])) == os.path.normcase(path)
                    and abs(float(c["Start"] or 0) - start) <= tolerance and abs(float(c["End"] or 0) - end) <= tolerance),
                   None)
        if not hit:
            url, author = core.youtube_origin(path)
            hit = {"ClipId": core.next_clip_id(clips), "SourceFile": rel, "Start": "%.3f" % start, "End": "%.3f" % end,
                   "YoutubeUrl": url, "YoutubeAuthor": author}
            clips.append(hit)
            added = True
        ids.append(hit["ClipId"])
    if added:
        core.save_cutlist(folder, clips)
    return ids
