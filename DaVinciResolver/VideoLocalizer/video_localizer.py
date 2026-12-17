# VideoLocalizer (PipelineService module) - plugin-composer of Workflow Translate (Notion "Workflow Translate",
# "Plugins" -> VideoLocalizer). Run on the episode's main timeline (Timeline_Ru); it builds Timeline_<Lang>:
#   - title / description / tags are translated and saved in the episode's localization (ChannelMetadata);
#   - the Cutlist is synced with the SourceFragments track;
#   - every clip of every track is copied left to right, except VideoFillers, Subtitles, Cover (not copied), the
#     old SourceFragmentsTranslation dubs and SourceFragments clips covered by a ReconstructedFragments clip;
#   - NarratorVoice: the text of the clip's marker is translated, voiced with FishVoiceover's code (voice from
#     Pipeline.VoicePerLanguage) and placed instead of the original; the translation goes into the clip's marker;
#     the clips after it move by the length difference (video under the narrator stays empty for the fillers);
#   - TextFillers: the slide's text is translated, the new slide copies the style of the original one;
#   - SourceFragments / ReconstructedFragments: ClipDubber dubs the clip (the reconstruction when one covers the
#     fragment) -> audio on SourceFragmentsTranslation; the original audio of these tracks is placed 15 dB quieter
#     (a new derived file - source media is never changed);
#   - VideoFillers: VideoFiller's code fills every place where SourceFragments, ReconstructedFragments and
#     TextFillers have no clip (old fillers are not copied, new ones are picked);
#   - Labels: one label per fragment over its whole length, a copy of the first label of the main timeline (text not
#     translated);
#   - the cover (Title<Lang>, YoutubeCover style) and subtitles from the translated text (narrator texts + ClipDubber
#     phrases with their times, AutoSubtitles style, no speech recognition);
#   - costs in Usage.json, steps in Status.json of the language.
# The Lua script sends the timeline (LOC_REQ), this module answers with the plan, Lua builds the timeline and
# reports LOC_DONE. An existing Timeline_<Lang> is deleted only after the user confirms it here.
import importlib, json, os, re, sys, threading, wave
import tkinter as tk
from tkinter import messagebox, ttk

import pipeline_core as core
import transcripts

PREFIXES = ["LOC"]
TITLE = "VideoLocalizer"
PLUGIN = "VideoLocalizer"
LANG_NAMES = {"Ru": "Russian", "En": "English", "Vn": "Vietnamese"}
SKIP_VIDEO = {"VideoFillers", "Subtitles", "Cover", "Labels", "TextFillers"}   # Labels / TextFillers are re-made
SKIP_AUDIO = {"SourceFragmentsTranslation"}
FRAGMENT_TRACKS = ("SourceFragments", "ReconstructedFragments")
DEFAULTS = {
    "duck_db": -15,   # original audio of SourceFragments / ReconstructedFragments under the dub
    "voices": {},     # per language: {"NarratorVoice": name, "FragmentVoice": name} - last choice in the window
    "translate_prompt": (
        "You translate texts of a short vertical video for its {dst} version. Translate every text from {src} into "
        "{dst}. Keep the meaning, the tone and the length; spoken texts must stay natural to read aloud. Answer with "
        "JSON only: {{\"texts\": [\"...\", ...]}} - the same number and order of texts as given."),
    "meta_prompt": (
        "You localize YouTube Shorts metadata from {src} into {dst}. Translate the title, the description and the "
        "tags; keep links, names and hashtags' meaning; tags stay a comma separated list. Answer with JSON only: "
        "{{\"title\": \"...\", \"description\": \"...\", \"tags\": \"...\"}}."),
}


def load_config(ctx=None):
    return core.plugin_config(PLUGIN, DEFAULTS, ctx)


def plugin_module(folder, name):
    """Another plugin's module (ClipDubber, FishVoiceover, AutoSubtitles, YoutubeCover) from its plugin folder."""
    d = core.Paths.plugin_dir(folder)
    if os.path.isdir(d) and d not in sys.path:
        sys.path.insert(0, d)
    return importlib.import_module(name)


# ---------------------------------------------------------------- the timeline sent by Lua

def parse_items(text):
    """'kind,track_index,enc_track,start,end,enc_path,src_in,clip_fps,enabled,enc_text,enc_marker;...'"""
    out = []
    for rec in (text or "").split(";"):
        f = rec.split(",")
        if len(f) < 11:
            continue
        out.append({"kind": f[0], "index": int(f[1]), "track": core.decode(f[2]), "start": int(float(f[3])),
                    "end": int(float(f[4])), "path": core.decode(f[5]), "in": float(f[6]), "fps": float(f[7] or 0),
                    "enabled": f[8] == "1", "text": core.decode(f[9]), "marker": core.decode(f[10])})
    out.sort(key=lambda x: (x["start"], x["kind"], x["index"]))
    return out


def overlap(a, b):
    return min(a["end"], b["end"]) - max(a["start"], b["start"])


def dub_units(fragments, recons):
    """What gets dubbed: every ReconstructedFragments clip (with or without SourceFragments under it), and every
    SourceFragments clip that no reconstruction covers. Sorted by start."""
    units = list(recons) + [f for f in fragments if not any(overlap(r, f) > 0 for r in recons)]
    return sorted(units, key=lambda x: x["start"])


PICTURE_TRACKS = ("SourceFragments", "ReconstructedFragments", "TextFillers")


def gaps(spans, start, end):
    """Parts of [start, end) not covered by any (s, e) span."""
    out, pos = [], start
    for s, e in sorted(spans):
        if s > pos:
            out.append((pos, min(s, end)))
        pos = max(pos, e)
        if pos >= end:
            break
    if pos < end:
        out.append((pos, end))
    return [(s, e) for s, e in out if e > s]


def shared_fillers():
    """[(path, seconds)] of _Shared/Fillers, longest first (fallback for VideoFillers pieces Resolve refuses)."""
    try:
        vf = plugin_module("VideoFiller", "video_filler")
        return sorted(((os.path.normpath(p), "%.3f" % d) for p, d in vf.list_fillers()), key=lambda x: -float(x[1]))
    except Exception:
        core.log_error("shared fillers")
        return []


def video_fillers(ctx, media, titles, t0, fps, warnings, main_timeline=""):
    """VideoFiller's code fills the new timeline from its start to its last clip wherever the picture tracks
    (SourceFragments, ReconstructedFragments, TextFillers) are empty; VideoFiller's own settings (piece length N,
    part of a filler) are used. Holes that got Pexels content on the main timeline get the same downloaded content
    again, fitted to the new length (no new search or download); the rest gets shared fillers.
    Returns media rows for the VideoFillers track (picture only)."""
    vf = plugin_module("VideoFiller", "video_filler")
    px = plugin_module("VideoFiller", "pexels_filler")
    spans, end = [], t0
    for m in media:
        s = int(m[5])
        e = s + int(round((float(m[4]) - float(m[3])) * fps))
        end = max(end, e)
        if m[0] == "1" and m[1] in PICTURE_TRACKS:
            spans.append((s, e))
    for t in titles:
        end = max(end, int(t[2]))
        if t[0] in PICTURE_TRACKS:
            spans.append((int(t[1]), int(t[2])))
    holes = gaps(spans, t0, end)
    if not holes:
        return []
    rows = []
    try:
        prow, covered = px.localized_rows(ctx, main_timeline, holes, fps)
    except Exception as e:
        core.log_error("pexels re-use")
        warnings.append("Pexels content of %s was not re-used (%s)." % (main_timeline, e))
        prow, covered = [], []
    # Only pieces whose file really exists count as covered; whatever they leave empty gets shared fillers.
    covered = []
    for path, src, at, frames in prow:
        path = os.path.normpath(path)
        if not os.path.isfile(path):
            warnings.append("Pexels piece is missing (%s) - a shared filler is used there." % os.path.basename(path))
            continue
        rows.append(("1", "VideoFillers", path, src, "%.4f" % (float(src) + frames / fps), at, "", "", ""))
        covered.append((int(at), int(at) + int(frames)))
    holes = [part for s, e in holes for part in gaps(covered, s, e)]
    if not holes:
        return rows
    fillers = vf.list_fillers()
    if not fillers:
        warnings.append("No video files in %s - the empty places got no fillers." % vf.fillers_dir())
        return rows
    cfg = core.plugin_config(vf.PLUGIN, vf.DEFAULTS, ctx)
    dur = dict(fillers)
    for s, e in holes:
        for path, src, at, frames in vf.plan(fillers, s, e, fps, float(cfg["clip_seconds"]), cfg["segment"]):
            # keep a few frames off the file's end: a range touching the very end is refused by Resolve
            src = "%.4f" % max(0.0, min(float(src), dur.get(path, 0) - frames / fps - 3.0 / fps))
            rows.append(("1", "VideoFillers", os.path.normpath(path), src, "%.4f" % (float(src) + frames / fps), at,
                         "", "", ""))
    return sorted(rows, key=lambda r: int(r[5]))  # in time order: the Lua script lays them back to back


def wrap_text(text, width):
    """Greedy wrap to `width` characters per line (as TextFiller does); the text's own line breaks stay."""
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
    return "\n".join(l for l in out if l)


# ---------------------------------------------------------------- time map: narrator clips change their length

class TimeMap:
    """Old timeline frame -> new frame. Every narrator interval [s, e) becomes [s', s' + new_len); between them the
    timeline only shifts, so fragments keep their length and everything after a longer narration moves right."""

    def __init__(self, spans):
        self.spans = sorted(spans)  # (start, end, new_len)

    def __call__(self, t):
        shift = 0
        for s, e, n in self.spans:
            if t <= s:
                return t + shift
            if t < e:
                return s + shift + int(round((t - s) * n / float(e - s)))
            shift += n - (e - s)
        return t + shift


# ---------------------------------------------------------------- translation

def parse_json(text):
    m = re.search(r"\{.*\}", text, re.S)
    return json.loads(m.group(0) if m else text)


def translate_texts(ctx, texts, src, dst, cfg):
    if not texts:
        return []
    system = cfg["translate_prompt"].format(src=LANG_NAMES.get(src, src), dst=LANG_NAMES.get(dst, dst)) + core.translation_note(ctx, dst)
    user = json.dumps({"texts": texts}, ensure_ascii=False)
    for _ in range(2):
        out = parse_json(core.openai_text(ctx, system, user, PLUGIN)).get("texts") or []
        if len(out) == len(texts):
            return [str(t).strip() for t in out]
        user += "\n\nReturn exactly %d texts." % len(texts)
    raise RuntimeError("OpenAI returned %d translations for %d texts." % (len(out), len(texts)))


def translate_meta(ctx, settings, src, dst, cfg):
    meta = {k: settings.get(k + src, "") for k in ("Title", "Description", "Tags")}
    if not any(meta.values()):
        return {}
    system = cfg["meta_prompt"].format(src=LANG_NAMES.get(src, src), dst=LANG_NAMES.get(dst, dst)) + core.translation_note(ctx, dst)
    out = parse_json(core.openai_text(ctx, system, json.dumps(
        {"title": meta["Title"], "description": meta["Description"], "tags": meta["Tags"]}, ensure_ascii=False), PLUGIN))
    return {"Title": out.get("title", ""), "Description": out.get("description", ""), "Tags": out.get("tags", "")}


# ---------------------------------------------------------------- audio

def wav_seconds(path):
    with wave.open(path) as w:
        return w.getnframes() / float(w.getframerate())


def ducked(ctx, lang, item, fps, db):
    """The item's audio range as a new WAV `db` quieter (derived file; the source stays untouched)."""
    folder = core.episode_subdir(ctx, os.path.join("Voiceover", lang, "Ducked"))
    dur = (item["end"] - item["start"]) / fps
    name = "%s_%07.2f_%06.2f.wav" % (core.slugify(os.path.splitext(os.path.basename(item["path"]))[0], 40), item["in"], dur)
    out = os.path.join(folder, name)
    if os.path.isfile(out) and os.path.getsize(out) > 0:
        return out
    ffmpeg = core.find_ffmpeg()
    if not ffmpeg:
        raise RuntimeError("ffmpeg not found (winget install Gyan.FFmpeg)")
    r = core.run_hidden([ffmpeg, "-y", "-v", "error", "-ss", "%.4f" % item["in"], "-t", "%.4f" % dur, "-i", item["path"],
                         "-vn", "-af", "volume=%sdB" % db, "-ar", "48000", "-ac", "2", "-c:a", "pcm_s16le", out],
                        capture_output=True, text=True)
    if r.returncode != 0 or not os.path.isfile(out):
        raise RuntimeError("ffmpeg (ducking %s): %s" % (os.path.basename(item["path"]), (r.stderr or "")[-300:]))
    return out


# ---------------------------------------------------------------- subtitles from the translated text

def timed_words(text, start, end):
    """Words of `text` spread over [start, end) by their length (no speech recognition)."""
    words = text.split()
    if not words or end <= start:
        return []
    total = sum(len(w) + 1 for w in words)
    out, t = [], start
    for w in words:
        d = (end - start) * (len(w) + 1) / total
        out.append((w, t, t + d))
        t += d
    return out


# ---------------------------------------------------------------- the plan

def build_plan(ctx, lang, items, fps, t0, voice, progress, cfg):
    """Everything Timeline_<lang> needs. Returns (answer values, warnings, summary)."""
    main = core.pipeline(ctx).get("MainLanguage") or "Ru"
    src_code = core.LANG_CODES.get(main, "ru")
    ctxl = dict(ctx, lang=lang, timeline="Timeline_" + lang)
    warnings = []
    fv = plugin_module("FishVoiceover", "fish_voiceover")
    dubber = plugin_module("ClipDubber", "clip_dubber")
    subs = plugin_module("AutoSubtitles", "auto_subtitles")
    cover = plugin_module("YoutubeCover", "youtube_cover")
    fcfg = fv.load_config(ctxl)
    if not fcfg.get("api_key"):
        raise RuntimeError("fish.audio API key is not set (FishVoiceover > Settings).")
    # voice = (NarratorVoice, FragmentVoice) or one name for both; empty -> Pipeline.VoicePerLanguage
    narrator_voice, fragment_voice = voice if isinstance(voice, (tuple, list)) else (voice, voice)
    narrator_voice = narrator_voice or fv.voice_for(fcfg, ctxl, lang)
    fragment_voice = fragment_voice or fv.voice_for(fcfg, ctxl, lang)

    video = [x for x in items if x["kind"] == "V"]
    audio = [x for x in items if x["kind"] == "A"]
    fragments = [x for x in video if x["track"] == "SourceFragments" and x["path"]]
    recons = [x for x in video if x["track"] == "ReconstructedFragments" and x["path"]]
    narr = [x for x in audio if x["track"] == "NarratorVoice" and x["enabled"]]
    fillers = [x for x in video if x["track"] == "TextFillers"]
    labels = [x for x in video if x["track"] == "Labels"]

    # 1. Cutlist <- SourceFragments
    if fragments:
        transcripts.sync_cutlist(ctx, [(f["path"], f["in"], f["in"] + (f["end"] - f["start"]) / fps) for f in fragments])

    # 2. title / description / tags
    progress("Translating title, description and tags...")
    settings = core.settings(ctx)
    meta = translate_meta(ctxl, settings, main, lang, cfg)
    level = core.item_file(ctx["folder"])
    for k, v in meta.items():
        core.save_override(ctx, level, [k + lang], v.strip())

    # 3. narrator + text filler texts in one call
    narr_texts = [x["marker"].strip() for x in narr]
    for x in narr:
        if not x["marker"].strip():
            warnings.append("NarratorVoice clip at frame %d has no text marker - its original audio is kept." % x["start"])
    filler_texts = [x["text"].strip() for x in fillers]
    todo = [t for t in narr_texts + filler_texts if t]
    progress("Translating %d text(s)..." % len(todo))
    done = iter(translate_texts(ctxl, todo, main, lang, cfg))
    narr_tr = [next(done) if t else "" for t in narr_texts]
    filler_tr = [next(done) if t else "" for t in filler_texts]

    # 4. narrator voice-over
    narr_out = []   # (item, path or None, translated text, new length in frames)
    for i, (x, text) in enumerate(zip(narr, narr_tr)):
        if not text:
            narr_out.append((x, None, "", x["end"] - x["start"]))
            continue
        progress("Voicing narrator text %d/%d..." % (i + 1, len(narr)))
        path = fv.synthesize(ctxl, text, lang, voice=narrator_voice, cfg=fcfg, stem="narrator_%02d" % (i + 1))
        narr_out.append((x, path, text, max(1, int(round(wav_seconds(path) * fps)))))

    # 5. time map (a narrator clip under a fragment keeps its place and only gets the new audio)
    spans = []
    for x, path, _, n in narr_out:
        if path and not any(overlap(x, f) > 0 for f in fragments + recons):
            spans.append((x["start"], x["end"], n))
        elif path and n > x["end"] - x["start"]:
            warnings.append("Narrator clip at frame %d overlaps a fragment: its translation runs %.1f s longer."
                            % (x["start"], (n - (x["end"] - x["start"])) / fps))
    tmap = TimeMap(spans)

    media, titles, words = [], [], []

    def under_reconstruction(x):
        """A SourceFragments clip (picture or sound) covered by a reconstruction is not copied: the reconstruction
        replaces it in the localized timeline."""
        return x["track"] == "SourceFragments" and any(overlap(r, x) > 0 for r in recons)

    # 6. clips copied as they are (picture of every track except the skipped ones, background audio...)
    for x in video:
        if x["track"] in SKIP_VIDEO or not x["path"] or under_reconstruction(x):
            continue
        media.append(("1", x["track"], x["path"], "%.4f" % x["in"], "%.4f" % (x["in"] + (x["end"] - x["start"]) / fps),
                      tmap(x["start"]), "", "", ""))
    for x in audio:
        if (x["track"] in SKIP_AUDIO or x["track"] == "NarratorVoice" or not x["path"] or not x["enabled"]
                or under_reconstruction(x)):
            continue
        if x["track"] in FRAGMENT_TRACKS:   # original speech, quieter under the dub
            path = ducked(ctxl, lang, x, fps, cfg["duck_db"])
            media.append(("2", x["track"], path, "0", "%.4f" % ((x["end"] - x["start"]) / fps), tmap(x["start"]), "", "", ""))
        else:
            media.append(("2", x["track"], x["path"], "%.4f" % x["in"], "%.4f" % (x["in"] + (x["end"] - x["start"]) / fps),
                          tmap(x["start"]), "", "", ""))

    # 7. narrator: translated audio (or the original when there was no text)
    for x, path, text, n in narr_out:
        s = tmap(x["start"])
        if path:
            media.append(("2", "NarratorVoice", path, "0", "%.4f" % (n / fps), s, "text", text[:2000], "Blue"))
            words += timed_words(text, (s) / fps, (s + n) / fps)
        else:
            media.append(("2", "NarratorVoice", x["path"], "%.4f" % x["in"], "%.4f" % (x["in"] + (x["end"] - x["start"]) / fps),
                          s, "", "", ""))

    # 8. fragments: dub + label
    first_label = labels[0] if labels else None
    units = dub_units(fragments, recons)
    if units and not first_label:
        warnings.append("The main timeline has no label on Labels - the fragments get no label.")
    for src in units:
        seconds = (src["end"] - src["start"]) / fps
        clip = {"path": src["path"], "in": src["in"], "out": src["in"] + seconds, "track": src["track"]}
        key, tr = dubber.transcript_for(ctxl, clip, progress)
        info = dubber.dub_clip(ctxl, lang, key, tr, seconds, fragment_voice, progress)
        warnings += ["%s: %s" % (key, w) for w in info["Warnings"]]
        s = tmap(src["start"])
        media.append(("2", "SourceFragmentsTranslation", info["AudioPath"], "0", "%.4f" % seconds, s, "translation",
                      " / ".join(p["text"] for p in info["Phrases"])[:2000], "Cyan"))
        for p in info["Phrases"]:
            words += timed_words(p["text"], s / fps + p["start"], s / fps + p["end"])
        if first_label:
            titles.append(("Labels", tmap(src["start"]), tmap(src["end"]), "Labels", first_label["start"], ""))

    # 9. text fillers: translated slide with the original's style, wrapped like the original (TextFiller breaks the
    #    lines itself: the longest original line is the width)
    for x, text in zip(fillers, filler_tr):
        width = max([len(l) for l in x["text"].splitlines()] + [8])
        titles.append(("TextFillers", tmap(x["start"]), max(tmap(x["end"]), tmap(x["start"]) + 1), "TextFillers",
                       x["start"], wrap_text(text, width) if text else x["text"]))

    # 9b. VideoFillers: wherever SourceFragments, ReconstructedFragments and TextFillers have no clip
    filler_rows = video_fillers(ctxl, media, titles, t0, fps, warnings, ctx.get("timeline") or "")
    media += filler_rows

    # 10. subtitles (seconds of the timeline, from its start frame t0 = the first frame the plan uses)
    scfg = subs.load_config(ctxl)
    words.sort(key=lambda w: w[1])
    cues = subs.build_cues(words, scfg)
    folder = core.episode_subdir(ctxl, "Subtitles")
    if folder and cues:
        subs.write_srt([(s - t0 / fps, e - t0 / fps, t) for s, e, t in cues], os.path.join(folder, "Timeline_%s.srt" % lang))

    # 11. cover from Title<lang>
    ccfg = cover.load_config(ctxl)
    title = core.settings(ctxl).get("Title" + lang, "")
    cover_style = ""
    if title:
        parts = []
        for k in cover.STYLE_KEYS:
            v = ccfg[k]
            v = ("1" if v else "0") if isinstance(v, bool) else (v[1:] if isinstance(v, str) and v.startswith("#") else v)
            parts.append("%s=%s" % (k, v))
        cover_style = ";".join(parts)
    else:
        warnings.append("Title%s is empty - no cover." % lang)

    values = {
        "n": "Timeline_" + lang,
        # Resolve can't import a path with "..\" in it (Pexels re-use keeps such relative parts): normalize all.
        "m": core.records([r[:2] + (os.path.normpath(r[2]),) + tuple(r[3:]) for r in media]),
        # Shared fillers the Lua script uses when a VideoFillers piece can't be placed (the place must not stay empty).
        "f": core.records(shared_fillers()),
        "l": core.records(titles),
        "c": core.records([(int(round(s * fps)), int(round(e * fps)), t) for s, e, t in cues]),
        "s": subs.style_string(scfg["style"]),
        "v": cover.layout_title(title, ccfg) if title else "",
        "w": cover_style,
    }
    summary = {"narrator": len([n for n in narr_out if n[1]]), "fragments": len(units), "fillers": len(fillers),
               "cues": len(cues), "videofillers": len(filler_rows), "meta": bool(meta)}
    return values, warnings, summary


# ---------------------------------------------------------------- window

class LocalizerWindow(tk.Toplevel):
    def __init__(self, svc, req_id, project, timeline, fps, t0, items, timelines):
        super().__init__(svc.root)
        self.svc, self.req_id, self.answered, self.fps, self.t0, self.items = svc, req_id, False, fps, t0, items
        self.ctx = core.context(project, timeline)
        self.timelines = timelines
        self.title("VideoLocalizer - " + project)
        self.protocol("WM_DELETE_WINDOW", self.cancel)
        frm = ttk.Frame(self, padding=12)
        frm.pack(fill="both", expand=True)
        frm.columnconfigure(1, weight=1)
        main = core.pipeline(self.ctx).get("MainLanguage") or "Ru"
        problem = None
        if self.ctx.get("kind") != "Episode":
            problem = "Open an episode project (made by CreateNewEpisode)."
        elif self.ctx["lang"] != main:
            problem = "Run it on the main timeline (%s), not on %s." % ("Timeline_" + main, timeline)
        if problem:
            ttk.Label(frm, text=problem, foreground="#a00").grid(row=0, column=0, columnspan=2, sticky="w")
            ttk.Button(frm, text="Close", command=self.cancel).grid(row=1, column=1, sticky="e", pady=8)
            core.bring_to_front(self)
            return
        langs = [l for l in core.settings(self.ctx).get("PublishSettings", {}).get("Languages", []) if l != main]
        langs = langs or [l for l in core.LANGS if l != main]
        ttk.Label(frm, text="Timeline '%s'  •  %d clips" % (timeline, len(items))).grid(row=0, column=0, columnspan=2, sticky="w")
        ttk.Label(frm, text="Language").grid(row=1, column=0, sticky="w", pady=(8, 4))
        self.lang = tk.StringVar(value=langs[0])
        cb = ttk.Combobox(frm, textvariable=self.lang, values=langs, state="readonly", width=8)
        cb.grid(row=1, column=1, sticky="w", pady=(8, 4))
        cb.bind("<<ComboboxSelected>>", lambda e: self.lang_changed())
        self.fv = plugin_module("FishVoiceover", "fish_voiceover")
        self.fcfg = self.fv.load_config(self.ctx)
        # Two voices: NarratorVoice clips and the fragments' dub (ReconstructedFragments / SourceFragments).
        voices = ttk.Frame(frm)
        voices.grid(row=2, column=0, columnspan=2, sticky="w", pady=4)
        self.narrator_voice, self.fragment_voice = tk.StringVar(), tk.StringVar()
        for col, (label, var) in enumerate((("NarratorVoice", self.narrator_voice), ("FragmentVoice", self.fragment_voice))):
            ttk.Label(voices, text=label).grid(row=0, column=col * 2, sticky="w", padx=(0 if col == 0 else 16, 4))
            ttk.Combobox(voices, textvariable=var, values=list(self.fcfg["voices"]), state="readonly", width=18).grid(
                row=0, column=col * 2 + 1, sticky="w")
        self.note = ttk.Label(frm, foreground="#666")
        self.note.grid(row=3, column=0, columnspan=2, sticky="w")
        self.log = tk.Text(frm, width=80, height=14, state="disabled", wrap="word")
        self.log.grid(row=4, column=0, columnspan=2, sticky="nsew", pady=6)
        frm.rowconfigure(4, weight=1)
        btns = ttk.Frame(frm)
        btns.grid(row=5, column=0, columnspan=2, sticky="e")
        self.close_btn = ttk.Button(btns, text="Cancel", command=self.cancel)
        self.close_btn.pack(side="right", padx=(6, 0))
        self.go = ttk.Button(btns, text="Translate", command=self.start)
        self.go.pack(side="right")
        self.bind("<Escape>", lambda e: self.cancel())
        self.lang_changed()
        core.bring_to_front(self)

    def target(self):
        return "Timeline_" + self.lang.get()

    def lang_changed(self):
        lang = self.lang.get()
        default = self.fv.voice_for(self.fcfg, self.ctx, lang)
        saved = (load_config(self.ctx).get("voices") or {}).get(lang, {})
        for key, var in (("NarratorVoice", self.narrator_voice), ("FragmentVoice", self.fragment_voice)):
            name = saved.get(key)
            var.set(name if name in self.fcfg["voices"] else default)
        exists = self.target() in self.timelines
        self.note.config(text=("%s exists - it will be deleted and made again." if exists else "Creates %s.") % self.target())

    def say(self, text):
        def put():
            self.log.config(state="normal")
            self.log.insert("end", text + "\n")
            self.log.see("end")
            self.log.config(state="disabled")
        self.svc.later(put)

    def start(self):
        lang = self.lang.get()
        voice = (self.narrator_voice.get(), self.fragment_voice.get())
        delete = self.target() in self.timelines
        if delete and not messagebox.askyesno(TITLE, "%s already exists.\n\nDelete it and translate again?" % self.target(),
                                              parent=self):
            return
        self.go.state(["disabled"])
        self.close_btn.state(["disabled"])
        cfg = load_config(self.ctx)
        remembered = dict(cfg.get("voices") or {})   # the chosen voices are remembered per language
        remembered[lang] = {"NarratorVoice": voice[0], "FragmentVoice": voice[1]}
        core.save_plugin_config(PLUGIN, dict(core.read_json(core.base_file(PLUGIN)).get(PLUGIN, {}), voices=remembered))
        res = {}

        def work():
            try:
                res["plan"] = build_plan(self.ctx, lang, self.items, self.fps, self.t0, voice, self.say, cfg)
            except Exception as e:
                core.log_error("video localizer")
                res["error"] = str(e)

        def wait():
            if not res:
                return self.after(300, wait)
            self.close_btn.state(["!disabled"])
            if "error" in res:
                self.go.state(["!disabled"])
                return messagebox.showerror(TITLE, res["error"][:800], parent=self)
            values, warnings, summary = res["plan"]
            values["x"] = "1" if delete else "0"
            values["g"] = lang
            core.write_json(os.path.join(core.episode_subdir(self.ctx, os.path.join("Voiceover", lang)), "VideoLocalizer.json"),
                            {"Summary": summary, "Warnings": warnings})
            self.answered = True
            core.answer(self.req_id, values)
            self.say("Plan sent to Resolve: %(narrator)d narrator text(s), %(fragments)d fragment(s), "
                     "%(fillers)d text slide(s), %(cues)d subtitle(s)." % summary)
            if warnings:
                messagebox.showwarning(TITLE, "Translated with warnings:\n" + "\n".join(warnings[:15]), parent=self)
            self.destroy()

        threading.Thread(target=work, daemon=True).start()
        wait()

    def cancel(self):
        if not self.answered:
            self.answered = True
            core.answer(self.req_id)
        self.destroy()


def handle(svc, kind, parts):
    # LOC_REQ id project timeline fps t0 items timelines | LOC_DONE id project timeline lang report
    if kind == "LOC_REQ" and len(parts) >= 7:
        timelines = [core.decode(t) for t in (parts[7] if len(parts) > 7 else "").split(";") if t]
        LocalizerWindow(svc, parts[1], parts[2], parts[3], float(parts[4] or 25), int(float(parts[5] or 0)),
                        parse_items(parts[6]), timelines)
    elif kind == "LOC_DONE" and len(parts) >= 5:
        lang = parts[4]
        ctx = dict(core.context(parts[2], "Timeline_" + lang), lang=lang)
        for step in ("NarratorVoice", "Subtitles", "Cover", "Localized"):
            core.mark_step(ctx, step, lang=lang)
        # localized is written only by VideoLocalizer; it also made the cover and the subtitles of Timeline_<lang>,
        # so it sets coverCreated / subtitlesCreated too (besides YoutubeCover / AutoSubtitles).
        fields = {"localized": True, "coverCreated": True}
        srt = "Subtitles/Timeline_%s.srt" % lang
        if ctx.get("folder") and os.path.isfile(os.path.join(ctx["folder"], *srt.split("/"))):
            fields.update(subtitlesCreated=True, subtitlesFile=srt)
        core.set_localization(ctx, lang, **fields)
        if len(parts) > 5 and parts[5]:
            svc.show_message(TITLE, "Timeline_%s is ready.\n%s" % (lang, parts[5]), error=False)
