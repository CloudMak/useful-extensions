# SmmPublisher (PipelineService module).
# The free Resolve runs only Lua scripts from the menu, and its Lua has no file I/O, processes, HTTP or UI.
# "SmmPublisher.lua" writes PUBLISH_REQ into Resolve's log (printerr); this module shows the publish form
# (smm_publisher.py form, own process) and answers with marker WAVs in the queue carrying the render folder and file
# name. Lua renders (9:16 timeline), then logs PUBLISH_DONE <video> (or PUBLISH_FAIL <error>); the module normalizes
# the loudness to Pipeline.LoudnessTarget (-14 LUFS), grabs the first frame as the thumbnail and starts the uploader
# (smm_publisher.py upload, progress window), which writes YouTubeVideoId / link / channel / date into the episode's
# localization in ChannelMetadata.json (and the Published step into Status.json).
# In a pipeline episode: title, description, tags come from the episode's localization in ChannelMetadata.json for
# the language of the active timeline; the YouTube channel from Channel_<name>\_Settings\Publish\<Lang>.json.
# Before the render: the free Resolve can't render VP9 / AV1 sources ("Error decoding full resolution media"), so the
# episode's Cutlist fragments whose source is not H.264 are exported into NEW files Fragments\<ClipId>.mp4 (H.264);
# the answer lists them and Lua swaps the video of those clips on SourceFragments before rendering.
# Source files are never changed.
import json, os, re, subprocess, sys, threading, traceback

import pipeline_core as core

PREFIXES = ["PUBLISH"]
TITLE = "SmmPublisher"
PLUGIN = "SmmPublisher"
HERE = os.path.dirname(os.path.abspath(__file__))
PUBLISHER = os.path.join(HERE, "smm_publisher.py")
APP_DIR = core.Paths.plugin_dir(PLUGIN)
PENDING = os.path.join(APP_DIR, "pending")
MAX_THUMB_BYTES = 2 * 1024 * 1024
DETACHED = (0x00000008 | 0x00000200) if core.IS_WIN else 0  # DETACHED_PROCESS | NEW_PROCESS_GROUP
SVC = {"svc": None}


def message(text, error=True):
    svc = SVC["svc"]
    if svc:
        svc.later(svc.show_message, TITLE, text, error)


def safe_name(name):
    return re.sub(r'[\\/:*?"<>|]+', "_", name).strip(" .") or "video"


def load_config():
    return core.read_json(os.path.join(APP_DIR, "config.json"))


def pythonw():
    exe = os.path.join(os.path.dirname(sys.executable), "pythonw.exe" if core.IS_WIN else "python3")
    return exe if os.path.isfile(exe) else sys.executable


REF_WORDS = {"Ru": ("Источник", "курс", "файл"), "En": ("Source", "course", "file"), "Vn": ("Nguồn", "khóa học", "tệp")}


def mmss(sec):
    sec = int(float(sec or 0))
    return "%d:%02d:%02d" % (sec // 3600, sec // 60 % 60, sec % 60) if sec >= 3600 else "%d:%02d" % (sec // 60, sec % 60)


def course_name(src, lang):
    """Name of the course a non-YouTube source file belongs to: CourseName / Title<Lang> of its source folder,
    else the folder name (S001_some_course -> 'some course')."""
    folder = os.path.dirname(src)
    cfg = core.read_level(core.item_file(folder))
    name = cfg.get("CourseName") or cfg.get("Title" + lang) or cfg.get("TitleRu")
    if not name:
        name = re.sub(r"^C?S\d{3}_", "", os.path.basename(folder)).replace("_", " ")
    return name.strip()


def source_references(ctx, lang):
    """Timestamped source reference of every Cutlist fragment, in the timeline's language:
    YouTube source -> 'Источник: <author> — https://youtu.be/<id>?t=<start> (m:ss–m:ss)';
    other files -> 'Источник: курс «<course>», файл «<file>», m:ss–m:ss'."""
    if ctx.get("kind") != "Episode":
        return []
    word, course_w, file_w = REF_WORDS.get(lang, REF_WORDS["En"])
    refs = []
    for c in core.load_cutlist(ctx["folder"]):
        span = "%s–%s" % (mmss(c.get("Start")), mmss(c.get("End")))
        m = re.search(r"(?:v=|youtu\.be/|/shorts/|/embed/|/live/)([A-Za-z0-9_-]{11})", c.get("YoutubeUrl") or "")
        if m:
            who = (c.get("YoutubeAuthor") or "").strip()
            line = "%s: %s%shttps://youtu.be/%s?t=%d (%s)" % (word, who, " — " if who else "", m.group(1),
                                                           int(float(c.get("Start") or 0)), span)
        else:
            src = core.to_abs(c.get("SourceFile") or "")
            if not src:
                continue
            line = "%s: %s «%s», %s «%s», %s" % (word, course_w, course_name(src, lang), file_w,
                                                os.path.splitext(os.path.basename(src))[0], span)
        if line not in refs:
            refs.append(line)
    return refs


def stock_credits(ctx, lang):
    """'Фото/видео: Pixabay — a, b; Pexels — c' for the stock photos / videos VideoFiller put on this timeline."""
    try:
        import importlib
        d = core.Paths.plugin_dir("VideoFiller")
        if os.path.isdir(d) and d not in sys.path:
            sys.path.insert(0, d)
        return importlib.import_module("pexels_filler").credits(ctx, ctx.get("timeline") or "", lang)
    except Exception:
        core.log_error("stock credits")
        return ""


def subtitles_path(ctx, lang):
    rel = core.get_localization(ctx, lang).get("subtitlesFile") or ""
    path = os.path.join(ctx["folder"], *rel.split("/")) if rel and ctx.get("folder") else ""
    return path if path and os.path.isfile(path) else ""


def pipeline_state(ctx, cover_title):
    """Form prefill for an episode: texts of the timeline's language, its YouTube channel, publish status."""
    if ctx.get("kind") not in ("Source", "Episode") or not ctx.get("channel"):  # a common source has no channel
        return {}
    cfg, lang = core.settings(ctx), ctx["lang"]
    st = core.read_publish(ctx, lang)  # ChannelMetadata.json -> localizations.<lang>.publishInfo.youtube
    return {"pipeline": {
        "lang": lang, "language": core.LANG_CODES.get(lang, ""),
        "title": cfg.get("Title" + lang) or cover_title, "description": cfg.get("Description" + lang, ""),
        "tags": cfg.get("Tags" + lang, ""), "channel_store": core.publish_token_file(ctx["channel"], lang),
        "published_url": st.get("YouTubeUrl", ""), "project": ctx["project"], "timeline": ctx["timeline"],
        # cover of the published video: thumbnail_set False -> the form offers "set the cover only"
        "published_video_id": st.get("YouTubeVideoId", ""), "thumbnail_set": st.get("ThumbnailSet", False),
        "published_channel_id": st.get("YouTubeChannelId", ""), "published_channel_title": st.get("YouTubeChannelTitle", ""),
        "published_at": st.get("PublishedAt", ""),
        "cover_file": os.path.join(core.episode_subdir(ctx, "Renders") or "", safe_name(ctx["timeline"]) + "_cover.jpg"),
        # cover saved by YoutubeCover ('Save existing cover to file') -> 'Set cover only' in the form
        "saved_cover_file": os.path.join(core.episode_subdir(ctx, "Covers") or "",
                                         core.safe_name(ctx["timeline"] or "Timeline") + "_cover.png"),
        "languages": cfg.get("PublishSettings", {}).get("Languages", []),
        "source_refs": source_references(ctx, lang),  # the form adds them to the description when ticked
        # SRT of this language (AutoSubtitles: subtitlesFile) -> 'Upload subtitles' in the form
        "subtitles_file": subtitles_path(ctx, lang), "subtitles_uploaded": bool(st.get("SubtitlesUploaded")),
        "stock_credits": stock_credits(ctx, lang),      # authors of the stock photos / videos (VideoFiller)
    }}


def video_codec(path):
    probe = core.find_ffmpeg("ffprobe")
    if not probe or not os.path.isfile(path):
        return ""
    r = core.run_hidden([probe, "-v", "error", "-select_streams", "v:0", "-show_entries", "stream=codec_name",
                         "-of", "csv=p=0", path], capture_output=True, text=True, encoding="utf-8")
    return (r.stdout or "").strip()


def export_fragment(folder, clip):
    """Cutlist clip -> new file Fragments/<ClipId>.mp4 in H.264 (NVENC, else libx264); the source is only read."""
    src = core.to_abs(clip["SourceFile"])
    start, end = float(clip["Start"]), float(clip["End"])
    rel = "Fragments/%s.mp4" % clip["ClipId"]
    out = os.path.join(folder, *rel.split("/"))
    os.makedirs(os.path.dirname(out), exist_ok=True)
    tmp = out + ".part.mp4"
    ffmpeg, err = core.find_ffmpeg(), ""
    if not ffmpeg:
        raise RuntimeError("ffmpeg not found (winget install Gyan.FFmpeg)")
    for venc in (["-c:v", "h264_nvenc", "-preset", "p5", "-rc", "vbr", "-cq", "18", "-b:v", "0"],
                 ["-c:v", "libx264", "-preset", "fast", "-crf", "17"]):
        r = core.run_hidden([ffmpeg, "-y", "-v", "error", "-ss", "%.3f" % start, "-i", src, "-t", "%.3f" % (end - start),
                             "-map", "0:v:0", "-map", "0:a?", *venc, "-pix_fmt", "yuv420p", "-c:a", "aac", "-b:a", "256k",
                             "-movflags", "+faststart", tmp], capture_output=True, text=True, encoding="utf-8",
                            errors="replace")
        err = (r.stderr or "")[-300:]
        if r.returncode == 0 and os.path.isfile(tmp) and os.path.getsize(tmp) > 0:
            os.replace(tmp, out)  # the plugin's own new file, never the source
            core.update_clip(folder, clip["ClipId"], ExportedFile=rel)
            core.log("SmmPublisher exported %s -> %s" % (clip["ClipId"], out))
            return out
    raise RuntimeError("%s: ffmpeg failed: %s" % (clip["ClipId"], err))


def renderable_fragments(ctx):
    """Cutlist clips whose source is not H.264 -> [(ClipId, exported H.264 file, start, end, source)], exporting the
    missing ones. These clips are swapped on SourceFragments by the Lua script before the render."""
    if ctx.get("kind") != "Episode":
        return []
    folder, rows, codecs = ctx["folder"], [], {}
    for clip in core.load_cutlist(folder):
        src = core.to_abs(clip["SourceFile"])
        if src not in codecs:
            codecs[src] = video_codec(src)
        if codecs[src] in ("", "h264"):
            continue
        out = os.path.join(folder, *clip["ExportedFile"].split("/")) if clip.get("ExportedFile") else ""
        if not (out and os.path.isfile(out) and os.path.getsize(out) > 0):
            out = export_fragment(folder, clip)
        rows.append((clip["ClipId"], out, clip["Start"], clip["End"], src))
    return rows


PHOTO_CLIP_RE = re.compile(r"^(.*)_(\d+)x(\d+)_([\d.]+)s(?:_(zoom_out|pan|none))?\.mp4$", re.I)


def fixed_photo_clips(paths):
    """Old VideoFiller photo clips on the timeline (full-range yuvj420p with B-frames, cut to the exact length - the
    free Resolve fails to render them) -> [(old, new)]: a fixed copy is made from the same photo with VideoFiller's
    current encoder (new file <...>_r2.mp4; the old clip and the photo are not changed)."""
    if not paths:
        return []
    import importlib
    d = core.Paths.plugin_dir("VideoFiller")
    if d not in sys.path:
        sys.path.insert(0, d)
    pf = importlib.import_module("pexels_filler")
    probe = core.find_ffmpeg("ffprobe")
    rows = []
    for old in paths:
        m = PHOTO_CLIP_RE.match(os.path.basename(old))
        if not m or not os.path.isfile(old):
            continue
        stem, w, h, secs, motion = m.group(1), int(m.group(2)), int(m.group(3)), float(m.group(4)), m.group(5)
        photo = next((os.path.join(os.path.dirname(old), stem + ext) for ext in (".jpg", ".jpeg", ".png", ".webp")
                      if os.path.isfile(os.path.join(os.path.dirname(old), stem + ext))), None)
        if not photo:
            core.log("SmmPublisher: no photo for " + old)
            continue
        fps = 25.0
        if probe:
            r = core.run_hidden([probe, "-v", "error", "-select_streams", "v:0", "-show_entries", "stream=r_frame_rate",
                                 "-of", "csv=p=0", old], capture_output=True, text=True)
            try:
                a, _, b = (r.stdout or "").strip().partition("/")
                fps = float(a) / float(b or 1)
            except (ValueError, ZeroDivisionError):
                pass
        new = pf.photo_clip(photo, secs, fps, w, h, motion or "zoom_in")
        rows.append((old, new))
        core.log("SmmPublisher fixed photo clip %s -> %s" % (old, new))
    return rows


def handle_request(req_id, project, timeline, cover_title, has_cover=None, photo_clips=None):
    """has_cover: True / False from the Lua script (clip on the Cover track at the first frame), None = unknown.
    photo_clips: old VideoFiller photo clips on the timeline (fixed copies are made and swapped before the render)."""
    try:
        ctx = core.context(project, timeline)
        base = safe_name(timeline)
        work = core.episode_subdir(ctx, "Renders") or os.path.join(
            load_config().get("output_dir") or os.path.join(core.HOME, "Videos", "Projects"), safe_name(project))
        os.makedirs(work, exist_ok=True)
        form_in = os.path.join(work, base + ".form.json")
        form_out = os.path.join(work, base + ".publish.json")
        state = {"project": project, "timeline": timeline, "cover_title": cover_title, "has_cover": has_cover}
        state.update(pipeline_state(ctx, cover_title))
        with open(form_in, "w", encoding="utf-8") as f:
            json.dump(state, f, ensure_ascii=False)
        if os.path.exists(form_out):
            os.remove(form_out)
        r = subprocess.run([pythonw(), PUBLISHER, "form", form_in, form_out],
                           capture_output=True, text=True, creationflags=core.NO_WINDOW)
        if r.returncode != 0:
            core.log("form error\n" + (r.stderr or r.stdout))
            message("SmmPublisher form error:\n" + (r.stderr or r.stdout)[-1500:])
        if r.returncode != 0 or not os.path.isfile(form_out):
            return core.answer(req_id)
        target = os.path.join(work, base + ".mp4")
        if os.path.exists(target):
            os.remove(target)
        os.makedirs(PENDING, exist_ok=True)
        core.write_json(os.path.join(PENDING, req_id + ".json"),
                        {"form_out": form_out, "job": os.path.join(work, base + ".job.json"),
                         "project": project, "timeline": timeline})
        try:
            fragments = renderable_fragments(ctx)
        except Exception as e:
            core.log("export fragments " + traceback.format_exc())
            message("Fragments with a non-H.264 source could not be exported, the render may fail:\n%s" % e)
            fragments = []
        try:
            fixed = fixed_photo_clips(photo_clips or [])
        except Exception as e:
            core.log("fix photo clips " + traceback.format_exc())
            message("Old photo clips could not be fixed, the render may fail:\n%s" % e)
            fixed = []
        values = {"d": work, "b": base}
        if fragments:
            values["k"] = core.records(fragments)
        if fixed:
            values["f"] = core.records(fixed)
        core.answer(req_id, values)
    except Exception:
        core.log("request " + traceback.format_exc())
        core.answer(req_id)
        message("Publish error - see " + core.LOG)


def extract_thumbnail(video, ffmpeg):
    """First frame of the rendered video as JPEG under YouTube's 2 MB limit."""
    if not ffmpeg:
        return None
    thumb = os.path.splitext(video)[0] + "_cover.jpg"
    for q in (2, 5, 9):
        core.run_hidden([ffmpeg, "-y", "-v", "error", "-i", video, "-frames:v", "1", "-vf", "scale=1280:-2",
                         "-q:v", str(q), thumb])
        if os.path.isfile(thumb) and os.path.getsize(thumb) <= MAX_THUMB_BYTES:
            return thumb
    return None


def has_video_stream(video, ffmpeg):
    probe = core.find_ffmpeg("ffprobe")
    if not probe:
        return True  # can't check
    r = core.run_hidden([probe, "-v", "error", "-select_streams", "v", "-show_entries", "stream=codec_type",
                         "-of", "csv=p=0", video], capture_output=True, text=True)
    return "video" in r.stdout


def normalize_loudness(video, ffmpeg, target):
    """Two-pass EBU R128 loudnorm of the audio to `target` LUFS (true peak -1 dB); the picture is copied."""
    r = core.run_hidden([ffmpeg, "-hide_banner", "-i", video, "-vn", "-af",
                         f"loudnorm=I={target}:TP=-1.0:LRA=11:print_format=json", "-f", "null", "-"],
                        capture_output=True, text=True)
    m = re.search(r"\{[^{}]*\"input_i\"[^{}]*\}", r.stderr or "")
    if not m:
        raise RuntimeError("loudnorm analysis failed: " + (r.stderr or "")[-300:])
    st = json.loads(m.group(0))
    out = os.path.splitext(video)[0] + "_norm.mp4"
    af = (f"loudnorm=I={target}:TP=-1.0:LRA=11:measured_I={st['input_i']}:measured_TP={st['input_tp']}:"
          f"measured_LRA={st['input_lra']}:measured_thresh={st['input_thresh']}:offset={st['target_offset']}:linear=true")
    # Only picture + sound: Resolve's render also carries a timecode data stream the mp4 muxer can't rewrite.
    r = core.run_hidden([ffmpeg, "-y", "-v", "error", "-i", video, "-map", "0:v:0", "-map", "0:a:0", "-c:v", "copy",
                         "-af", af, "-c:a", "aac", "-b:a", "320k", "-ar", "48000", "-movflags", "+faststart", out],
                        capture_output=True, text=True, encoding="utf-8", errors="replace")
    if r.returncode != 0 or not os.path.isfile(out) or os.path.getsize(out) == 0:
        if os.path.isfile(out):
            os.remove(out)  # the plugin's own half-written file
        raise RuntimeError("loudnorm failed: " + (r.stderr or "")[-300:])
    os.replace(out, video)
    return float(st["input_i"])


def handle_done(req_id, video):
    try:
        pending = os.path.join(PENDING, req_id + ".json")
        p = core.read_json(pending)
        os.remove(pending)
        job = core.read_json(p["form_out"])
        ctx = core.context(p.get("project", ""), p.get("timeline", ""))
        ffmpeg = core.find_ffmpeg()
        if ffmpeg and not has_video_stream(video, ffmpeg):
            core.log("no video stream in " + video)
            return message("The render has no picture (audio only), nothing was uploaded.\n\n"
                           "Check Deliver > Video > Export Video in Resolve and run SmmPublisher again.\n" + video)
        if ffmpeg:
            target = float(core.pipeline(ctx).get("LoudnessTarget") or -14)
            try:
                job["loudness_before"] = normalize_loudness(video, ffmpeg, target)
                job["loudness_target"] = target
            except Exception as e:
                core.log("loudnorm " + str(e))
                message(f"Loudness was not normalized to {target:g} LUFS ({e}). The video is uploaded as rendered.")
        core.mark_step(ctx, "Rendered")
        job["video"] = video
        job["thumbnail"] = extract_thumbnail(video, ffmpeg)
        if not job["thumbnail"]:
            core.log("no thumbnail (ffmpeg not found?) for " + video)
        core.write_json(p["job"], job)
        subprocess.Popen([pythonw(), PUBLISHER, "upload", p["job"]], creationflags=DETACHED, close_fds=True)
    except Exception:
        core.log("done " + traceback.format_exc())
        message("Publish error - see " + core.LOG)


def handle(svc, kind, parts):
    # PUBLISH_REQ id project timeline cover_title has_cover(1|0) old_photo_clips(enc;enc) | PUBLISH_DONE id video |
    # PUBLISH_FAIL id error
    SVC["svc"] = svc
    if kind == "PUBLISH_REQ" and len(parts) >= 4:
        clips = [core.decode(p) for p in (parts[6].strip() if len(parts) > 6 else "").split(";") if p]
        args = (parts[1], parts[2] or "Untitled Project", parts[3] or "Timeline", parts[4] if len(parts) > 4 else "",
                parts[5].strip() != "0" if len(parts) > 5 else None, clips)
        threading.Thread(target=handle_request, args=args, daemon=True).start()
    elif kind == "PUBLISH_DONE" and len(parts) >= 3:
        threading.Thread(target=handle_done, args=(parts[1], parts[2]), daemon=True).start()
    elif kind == "PUBLISH_FAIL" and len(parts) >= 2:
        core.log("render failed: " + " ".join(parts[2:]))
        message("Render failed:\n" + " ".join(parts[2:]))
