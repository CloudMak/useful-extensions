# VideoFiller - stock mode: the picture follows the subtitles with associative photos / videos from a stock
# provider - Pexels (pexels.com) or Pixabay (pixabay.com), chosen in the window, each with its own API key.
#   1. the subtitle cues of the chosen period (sent by the Lua script from the Subtitles track);
#   2. OpenAI turns every cue into a visual association (a short English Pexels search query);
#   3. provider API search (portrait), photos and/or videos (checkboxes in the plugin settings);
#   4. as many results are downloaded as there are pieces; a cue's segment lasts until the next cue starts, so a
#      long silence after a phrase is filled with more content of the same association;
#   5. files go to <episode>\VideoFillersPexels\ (bin VideoFillersPexels in the Media Pool); a photo becomes a
#      9:16 clip with a slow zoom (a new derived file next to the photo - downloaded files are never changed);
#   6. manifest.json remembers what was downloaded (no second download of the same Pexels item) and every fill of
#      a timeline, so VideoLocalizer re-uses the same content on Timeline_<Lang>, fitted to the new lengths,
#      without searching or downloading again.
import glob, json, math, os, random, time, urllib.error, urllib.parse, urllib.request

import pipeline_core as core

FOLDER = "VideoFillersPexels"
API_PHOTOS = "https://api.pexels.com/v1/search"
API_VIDEOS = "https://api.pexels.com/videos/search"
PIXABAY_PHOTOS = "https://pixabay.com/api/"
PIXABAY_VIDEOS = "https://pixabay.com/api/videos/"
PROVIDERS = {"pixabay": "Pixabay", "pexels": "Pexels"}
KEY_PAGES = {"pixabay": "pixabay.com/api/docs", "pexels": "pexels.com/api"}
UA = "DaVinciPipeline-VideoFiller/1.0"
PER_PAGE = 15
ASSOC_PROMPT = (
    "You pick stock footage for a vertical short video. You get the video's title and description and its spoken "
    "phrases in order; understand what each phrase means in the story. For every phrase give one visual association: a "
    "concrete scene that can be found on a stock photo / video site, written as 1-3 plain English words that are "
    "common stock tags - the main subject first, then an action or an object (e.g. 'woman laughing', 'security "
    "guard', 'trash bag'). No names, no abstract words, no text on screen. Answer with JSON only: "
    "{\"queries\": [\"...\", ...]} - the same number and order as the lines.")
DEFAULT_STOP_WORDS = ("church, cross, crucifix, prayer, pray, bible, quran, koran, mosque, temple, priest, nun, monk, "
                      "religion, religious, worship, christ, jesus, god, buddha, icon, spiritual, angel, demon, devil, "
                      "satan, occult")
VISION_PROMPT = (
    "You check stock pictures for one moment of a vertical short video. Given the spoken phrase (and the video's "
    "context), look at the numbered pictures and keep only those that clearly show what the phrase is about or a "
    "fitting visual metaphor of it. Reject pictures that are off-topic, abstract graphics or icons, text-heavy, "
    "or show anything from this list: {stop}. Answer with JSON only: {{\"good\": [numbers, best first]}} - "
    "an empty list when none fits.")
STOP = {"a", "an", "the", "of", "and", "or", "with", "in", "on", "at", "to", "for", "by", "from", "about", "into",
        "is", "are", "her", "his", "their", "its", "together", "while"}


# ---------------------------------------------------------------- files and manifest

def folder(ctx):
    d = core.episode_subdir(ctx, FOLDER) if ctx and ctx.get("folder") else None
    if not d:
        d = os.path.join(core.legacy_project_dir((ctx or {}).get("project") or "Untitled"), FOLDER)
    os.makedirs(d, exist_ok=True)
    return d


def manifest_path(ctx):
    return os.path.join(folder(ctx), "manifest.json")


def load_manifest(ctx):
    m = core.read_json(manifest_path(ctx))
    m.setdefault("Downloads", {})
    m.setdefault("Fills", {})
    return m


def save_manifest(ctx, m):
    core.write_json(manifest_path(ctx), m)


# ---------------------------------------------------------------- Pexels API

RETRY_WAITS = (3, 8, 20)   # seconds between tries after a 429 (rate limit or a temporary Cloudflare check)


def http_json(url, key, provider="pexels", sleep=time.sleep):
    headers = {"User-Agent": UA}
    if provider == "pexels":
        headers["Authorization"] = key
    req = urllib.request.Request(url, headers=headers)
    name = PROVIDERS.get(provider, provider)
    for attempt in range(len(RETRY_WAITS) + 1):
        try:
            with urllib.request.urlopen(req, timeout=60) as r:
                return json.load(r)
        except urllib.error.HTTPError as e:
            body = e.read().decode("utf-8", "replace")
            challenge = "<html" in body[:300].lower() or e.headers.get("cf-mitigated")
            if e.code == 429 and attempt < len(RETRY_WAITS):
                wait = RETRY_WAITS[attempt]
                try:
                    wait = max(wait, min(int(e.headers.get("Retry-After") or 0), 60))
                except ValueError:
                    pass
                sleep(wait)
                continue
            if e.code == 429 and challenge:
                raise RuntimeError(f"{name} is temporarily blocking requests from this computer (its Cloudflare "
                                   f"check answered instead of the API). Try again in a few minutes.")
            hint = {400: " (check the API key)", 401: " (check the API key)", 403: " (check the API key)",
                    429: " (request limit reached - try again in a minute)"}.get(e.code, "")
            text = "" if challenge else ": " + body[:200]
            raise RuntimeError(f"{name} {e.code}{hint}{text}")


ORIENTATIONS = {"vertical": "Vertical", "horizontal": "Horizontal", "any": "Any"}


def long_side(f):
    return max(f.get("width") or 0, f.get("height") or 0)


def matches(f, orientation):
    """Does a file / rendition have the chosen orientation ('any' = all)."""
    w, h = f.get("width") or 0, f.get("height") or 0
    return orientation == "any" or (h >= w if orientation == "vertical" else w > h)


def best_video_file(files, height, orientation="vertical"):
    """mp4 of the chosen orientation whose long side is closest to the timeline's (not smaller when possible)."""
    mp4 = [f for f in files if (f.get("file_type") or "").endswith("mp4") and f.get("link")]
    pool = [f for f in mp4 if matches(f, orientation)]  # strict: no file of the other orientation
    if not pool:
        return None
    big = [f for f in pool if long_side(f) >= height]
    return min(big, key=long_side) if big else max(pool, key=long_side)


def pixabay_video_file(videos, height):
    """Pixabay renditions (large / medium / small / tiny): the one closest to the timeline height."""
    files = [dict(v, size=k) for k, v in (videos or {}).items() if isinstance(v, dict) and v.get("url")]
    big = [f for f in files if max(f.get("width") or 0, f.get("height") or 0) >= height]
    if big:
        return min(big, key=lambda f: max(f.get("width") or 0, f.get("height") or 0))
    return max(files, key=lambda f: (f.get("width") or 0) * (f.get("height") or 0)) if files else None


def search_pixabay(kind, query, key, height=1920, orientation="vertical", page=1, category=""):
    """Pixabay: photos filtered by orientation (and checked by their size); videos have no orientation filter, so
    more are asked for and only those of the chosen orientation are kept."""
    base = {"key": key, "q": query[:100], "per_page": PER_PAGE if kind == "photo" else 50, "safesearch": "true",
            "page": page}
    if category:
        base["category"] = category
    out = []
    if kind == "photo":
        params = urllib.parse.urlencode(dict(base, image_type="photo",
                                             orientation={"any": "all"}.get(orientation, orientation)))
        for p in http_json(PIXABAY_PHOTOS + "?" + params, key, "pixabay").get("hits", []):
            link = p.get("largeImageURL") or p.get("webformatURL")
            size = {"width": p.get("imageWidth") or 0, "height": p.get("imageHeight") or 0}
            if link and (not size["width"] or matches(size, orientation)):
                out.append({"key": "pixabay_photo_%s" % p["id"], "kind": "photo", "id": p["id"], "link": link,
                            "author": p.get("user", ""), "page": p.get("pageURL", ""), "duration": 0,
                            "tags": p.get("tags", ""), "thumb": p.get("webformatURL") or p.get("previewURL") or ""})
    else:
        params = urllib.parse.urlencode(base)
        hits = []
        for v in http_json(PIXABAY_VIDEOS + "?" + params, key, "pixabay").get("hits", []):
            f = pixabay_video_file(v.get("videos"), height)
            if f and matches(f, orientation):
                hits.append((0, {"key": "pixabay_video_%s" % v["id"], "kind": "video", "id": v["id"],
                                            "link": f["url"], "author": v.get("user", ""), "page": v.get("pageURL", ""),
                                            "duration": float(v.get("duration") or 0), "tags": v.get("tags", ""),
                                            "thumb": pixabay_thumb(v)}))
        out = [h for _, h in sorted(hits, key=lambda x: x[0])]
    return out


def pixabay_thumb(v):
    """A still of a Pixabay video (each rendition has a 'thumbnail'; older answers only a Vimeo picture_id)."""
    for size in ("small", "tiny", "medium", "large"):
        t = ((v.get("videos") or {}).get(size) or {}).get("thumbnail")
        if t:
            return t
    return "https://i.vimeocdn.com/video/%s_640x360.jpg" % v["picture_id"] if v.get("picture_id") else ""


def search(kind, query, key, height=1920, provider="pexels", orientation="vertical", page=1, category=""):
    """[{key, kind, id, link, author, page, duration}] - kind 'photo' or 'video'; orientation vertical / horizontal /
    any; height = the timeline's long side (the rendition closest to it is chosen)."""
    if provider == "pixabay":
        return search_pixabay(kind, query, key, height, orientation, page, category)
    q = {"query": query, "per_page": PER_PAGE, "page": page}
    if orientation != "any":
        q["orientation"] = "portrait" if orientation == "vertical" else "landscape"
    params = urllib.parse.urlencode(q)
    out = []
    if kind == "photo":
        for p in http_json(API_PHOTOS + "?" + params, key).get("photos", []):
            link = (p.get("src") or {}).get("original")
            if link and (not p.get("width") or matches(p, orientation)):
                out.append({"key": "photo_%s" % p["id"], "kind": "photo", "id": p["id"], "link": link,
                            "author": p.get("photographer", ""), "page": p.get("url", ""), "duration": 0,
                            "tags": p.get("alt") or slug_words(p.get("url", "")),
                            "thumb": (p.get("src") or {}).get("medium", "")})
    else:
        for v in http_json(API_VIDEOS + "?" + params, key).get("videos", []):
            f = best_video_file(v.get("video_files") or [], height, orientation)
            if f and (not v.get("width") or matches(v, orientation)):
                out.append({"key": "video_%s" % v["id"], "kind": "video", "id": v["id"], "link": f["link"],
                            "author": (v.get("user") or {}).get("name", ""), "page": v.get("url", ""),
                            "duration": float(v.get("duration") or 0), "tags": slug_words(v.get("url", "")),
                            "thumb": v.get("image", "")})
    return out


# ---------------------------------------------------------------- relevance: the stock sites match loosely

def slug_words(url):
    """'https://www.pexels.com/video/woman-laughing-at-a-party-123/' -> 'woman laughing at a party'."""
    part = [p for p in url.rstrip("/").split("/") if p][-1:] or [""]
    return " ".join(w for w in part[0].split("-") if not w.isdigit())


def stem(word):
    w = word.lower().strip(".,;:!?'\"()")
    for suf in ("ing", "es", "s"):
        if len(w) > len(suf) + 2 and w.endswith(suf):
            return w[:-len(suf)]
    return w


def terms(text):
    return [stem(w) for w in str(text or "").replace(",", " ").split() if w.lower() not in STOP and len(w) > 1]


def stop_hit(item, stop_words):
    """The first stop word found in the item's tags / title ('' = none)."""
    tags = set(terms(item.get("tags", "")))
    for w in str(stop_words or "").split(","):
        t = stem(w.strip())
        if t and t in tags:
            return w.strip()
    return ""


def relevance(item, query, style=""):
    """How many words of the association (not of the style hint) are in the item's tags / title.
    Pixabay and Pexels answer a long query with thousands of loose matches sorted by popularity, so the first
    result is often unrelated ('data security' for 'security guard'): results are ranked by this score."""
    tags = set(terms(item.get("tags", "")))
    style_words = set(terms(style))
    words = [w for w in terms(query) if w not in style_words] or terms(query)
    return sum(1 for w in dict.fromkeys(words) if w in tags)


END_MARGIN = 0.15  # s kept free at the end of a video: never ask for frames past the real end of the file


def probe(path):
    """{'width', 'height', 'duration'} of a downloaded file, read by ffprobe (the APIs round durations to whole
    seconds and sometimes list sizes of another rendition)."""
    tool = core.find_ffmpeg("ffprobe")
    if not tool:
        return {}
    r = core.run_hidden([tool, "-v", "error", "-select_streams", "v:0", "-show_entries", "stream=width,height:format=duration",
                         "-of", "json", path], capture_output=True, text=True)
    try:
        d = json.loads(r.stdout or "{}")
        st = (d.get("streams") or [{}])[0]
        return {"width": int(st.get("width") or 0), "height": int(st.get("height") or 0),
                "duration": float((d.get("format") or {}).get("duration") or 0)}
    except (ValueError, TypeError):
        return {}


def download(item, ctx, manifest):
    """Downloaded file of a stock item (once per item: manifest Downloads); item gets the real size and duration."""
    known = manifest["Downloads"].get(item["key"])
    if known:
        path = os.path.join(folder(ctx), known["File"])
        if os.path.isfile(path) and os.path.getsize(path) > 0:
            if "Width" not in known:  # downloaded before sizes were probed
                info = probe(path)
                known.update(Width=info.get("width", 0), Height=info.get("height", 0),
                             Duration=info.get("duration") or known.get("Duration", 0))
            item.update(width=known.get("Width", 0), height=known.get("Height", 0),
                        duration=float(known.get("Duration") or item.get("duration") or 0))
            return path
    ext = ".mp4" if item["kind"] == "video" else (os.path.splitext(urllib.parse.urlparse(item["link"]).path)[1] or ".jpg")
    name = "%s%s" % (item["key"] if item["key"].startswith("pixabay_") else "pexels_" + item["key"], ext.lower())
    path = os.path.join(folder(ctx), name)
    req = urllib.request.Request(item["link"], headers={"User-Agent": UA})
    tmp = path + ".part"
    with urllib.request.urlopen(req, timeout=300) as r, open(tmp, "wb") as f:
        while True:
            chunk = r.read(1 << 20)
            if not chunk:
                break
            f.write(chunk)
    os.replace(tmp, path)
    info = probe(path)
    item.update(width=info.get("width", 0), height=info.get("height", 0),
                duration=info.get("duration") or item.get("duration") or 0)
    manifest["Downloads"][item["key"]] = {"File": name, "Kind": item["kind"], "Author": item["author"],
                                          "Page": item["page"], "Duration": item["duration"], "Query": item.get("query", ""),
                                          "Width": item["width"], "Height": item["height"]}
    return path


MOTIONS = {"zoom_in": "Zoom in", "zoom_out": "Zoom out", "pan": "Slow pan", "none": "None"}
ZOOM = 0.15  # how far zoom in / out goes, and the margin a pan moves over


def motion_filter(motion, frames):
    """zoompan expressions per output frame `on` (deterministic, the same for every length)."""
    t = "on/%d" % max(frames - 1, 1)
    z = {"zoom_in": "1+%g*%s" % (ZOOM, t), "zoom_out": "%g-%g*%s" % (1 + ZOOM, ZOOM, t),
         "pan": "%g" % (1 + ZOOM), "none": "1"}.get(motion, "1+%g*%s" % (ZOOM, t))
    x = "(iw-iw/zoom)*%s" % t if motion == "pan" else "iw/2-(iw/zoom/2)"
    return z, x, "ih/2-(ih/zoom/2)"


def photo_clip(photo, seconds, fps, width, height, motion="zoom_in"):
    """A width x height clip of `seconds` from a photo, filling the frame, with the chosen motion: zoom in, zoom out,
    a slow pan left to right, or none (a new file; the photo stays as downloaded)."""
    seconds = math.ceil(seconds * 10) / 10.0
    tag = "" if motion == "zoom_in" else "_" + motion
    # "_r2": clips made by the fixed encoder below; older ones (full-range yuvj420p with B-frames, cut to the exact
    # length) failed in Resolve's render with "Error decoding full resolution media" and are not reused.
    out = "%s_%dx%d_%gs%s_r2.mp4" % (os.path.splitext(photo)[0], width, height, seconds, tag)
    if os.path.isfile(out) and os.path.getsize(out) > 0:
        return out
    ffmpeg = core.find_ffmpeg()
    if not ffmpeg:
        raise RuntimeError("ffmpeg not found (winget install Gyan.FFmpeg)")
    # +0.5 s tail: the timeline uses only `seconds`, so Resolve never asks for a frame past the end of the file
    # (frame-rate rounding on short clips).
    frames = int(math.ceil((seconds + 0.5) * fps)) + 1
    z, x, y = motion_filter(motion, frames)
    # Photos are full-range JPEG (yuvj420p): convert to standard TV-range BT.709 yuv420p - what Resolve decodes safely.
    vf = ("scale=%d:%d:force_original_aspect_ratio=increase,crop=%d:%d,"
          "zoompan=z='%s':x='%s':y='%s':d=%d:s=%dx%d:fps=%g,"
          "scale=out_range=tv:out_color_matrix=bt709,format=yuv420p"
          % (width * 2, height * 2, width * 2, height * 2, z, x, y, frames, width, height, fps))
    tmp = out + ".part.mp4"
    r = core.run_hidden([ffmpeg, "-y", "-v", "error", "-i", photo, "-vf", vf, "-frames:v", str(frames),
                         "-c:v", "libx264", "-preset", "veryfast", "-crf", "18", "-profile:v", "high",
                         "-pix_fmt", "yuv420p", "-color_range", "tv", "-colorspace", "bt709",
                         "-color_primaries", "bt709", "-color_trc", "bt709",
                         "-bf", "0", "-g", str(max(int(fps), 1)), "-movflags", "+faststart", "-an", tmp],
                        capture_output=True, text=True)
    if r.returncode != 0 or not os.path.isfile(tmp):
        raise RuntimeError("ffmpeg (photo clip): " + (r.stderr or "")[-300:])
    os.replace(tmp, out)
    return out


# ---------------------------------------------------------------- associations and the plan

def associations(ctx, texts, style="", context="", title="", description=""):
    """One search query per subtitle line; a style hint ('dark moody', 'warm office'...) keeps one look: the model
    is told about it and it is added to every query that does not contain it yet. The association context (what the
    whole video is about, what to avoid) goes only to the model, never into the search queries."""
    if not texts:
        return []
    prompt = ASSOC_PROMPT
    if context:
        prompt += (" Context of the whole video - pick scenes that fit it and follow its wishes (the queries stay "
                   "short and concrete): %s" % context.strip())
    if style:
        prompt += " Keep one visual style for all scenes: %s." % style
    payload = {"video_title": title or "", "video_description": (description or "")[:600], "phrases": texts}
    raw = core.openai_text(ctx, prompt, json.dumps(payload, ensure_ascii=False), "VideoFiller")
    raw = raw.strip().strip("`")
    raw = raw[raw.find("{"):raw.rfind("}") + 1]
    queries = [str(q).strip() for q in json.loads(raw).get("queries", [])]
    queries = (queries + texts[len(queries):])[:len(texts)]
    if style:
        queries = [q if style.lower() in q.lower() else (q + " " + style).strip() for q in queries]
    return queries


def run_usage(ctx, since):
    """AI spent by VideoFiller since `since` (this run): calls, tokens, pictures checked, USD - from Usage.json."""
    out = {"Calls": 0, "InputTokens": 0, "OutputTokens": 0, "Pictures": 0, "USD": 0.0}
    if not ctx or ctx.get("kind") != "Episode":
        return out
    for c in core.read_json(core.usage_file(ctx["folder"])).get("Calls", []):
        if c.get("Plugin") == "VideoFiller" and c.get("Service") == "OpenAI" and c.get("Date", "") >= since:
            u = c.get("Units") or {}
            out["Calls"] += 1
            out["InputTokens"] += int(u.get("input_tokens") or 0)
            out["OutputTokens"] += int(u.get("output_tokens") or 0)
            out["Pictures"] += int(u.get("vision") or 0)
            out["USD"] = round(out["USD"] + float(c.get("USD") or 0), 6)
    return out


def channel_used(ctx):
    """Stock items already downloaded by the other episodes of the channel (their manifests)."""
    if not ctx or not ctx.get("channel"):
        return set()
    own = os.path.normcase(os.path.abspath(ctx.get("folder") or ""))
    used = set()
    for m in glob.glob(os.path.join(core.channel_dir(ctx["channel"]), "Episodes", "*", FOLDER, "manifest.json")):
        if os.path.normcase(os.path.abspath(os.path.dirname(os.path.dirname(m)))) != own:
            used.update(core.read_json(m).get("Downloads", {}))
    return used


SENTENCE_END = (".", "!", "?", "…", ":", ";")


def phrases(cues, fps, gap_sec=0.6, max_sec=8.0):
    """Subtitle lines joined into phrases (lines cut sentences in the middle): a phrase ends at the end of a sentence,
    at a pause of gap_sec, or when it gets longer than max_sec. [(start, end, text, [line indexes])]."""
    out, cur = [], None
    cues = sorted(cues, key=lambda c: c[0])
    for i, (s, e, t) in enumerate(cues):
        if cur is None:
            cur = [s, e, t.strip(), [i]]
        else:
            cur[1], cur[2] = e, (cur[2] + " " + t.strip()).strip()
            cur[3].append(i)
        nxt = cues[i + 1][0] if i + 1 < len(cues) else None
        if (t.strip().endswith(SENTENCE_END) or nxt is None or (nxt - e) > gap_sec * fps
                or (e - cur[0]) > max_sec * fps):
            out.append(tuple(cur))
            cur = None
    return out


def segments(cues, start, end):
    """[(s, e, cue_index)]: a cue's segment lasts until the next cue starts (silence after a phrase keeps its
    association); the part before the first cue belongs to the first cue."""
    cues = sorted([c for c in cues if c[1] > start and c[0] < end], key=lambda c: c[0])
    out = []
    for i, c in enumerate(cues):
        s = start if i == 0 else max(start, c[0])
        e = end if i == len(cues) - 1 else min(end, cues[i + 1][0])
        if e > s:
            out.append((s, e, i))
    return out, cues


def build(ctx, cues, start, end, fps, width, height, piece_sec, kinds, key, segment_mode, progress=lambda t: None,
          rng=random, provider="pexels", orientation="vertical", motion="zoom_in", style="", skip_channel=True, context="",
          title="", description="", stop_words="", people_only=False, vision=False, fallback_mode="fillers"):
    """Rows [(path, src_sec, record_frame, frames)] for [start, end) and the fill record for the manifest."""
    if not key:
        raise RuntimeError("Set the %s API key (%s) in the VideoFiller window."
                           % (PROVIDERS.get(provider, provider), KEY_PAGES.get(provider, "")))
    if not kinds:
        raise RuntimeError("Tick photos and/or videos.")
    import datetime
    run_started = datetime.datetime.now().isoformat(timespec="seconds")   # this run's AI calls: Usage.json from here
    lines = sorted([c for c in cues if c[1] > start and c[0] < end], key=lambda c: c[0])
    groups = phrases(lines, fps)   # associations per phrase, not per subtitle line
    segs, cues = segments([(g[0], g[1], g[2]) for g in groups], start, end)
    if not segs:
        raise RuntimeError("No subtitles in the chosen period.")
    progress("Associations for %d phrase(s)..." % len(cues))
    queries = associations(ctx, [c[2] for c in cues], style, context, title, description)
    category = "people" if people_only and provider == "pixabay" else ""
    manifest = load_manifest(ctx)
    piece = max(1, int(round(piece_sec * fps)))
    results, used, rows, pieces, pages, retried, stopped = {}, set(), [], [], {}, set(), []
    checked = {}   # vision: item key -> its rank among the approved (0 = best), or -1 = rejected
    phrase_of = {}  # query -> the phrase it was made from (for the vision check)
    vision_stats = {"calls": 0, "approved": 0, "rejected": 0}
    elsewhere = channel_used(ctx) if skip_channel else set()   # variety across the channel's episodes
    name = PROVIDERS.get(provider, provider)

    def fetch(q, k, text=None):
        """One more page for (q, k); `text` = the words actually searched (a shorter query for a retry)."""
        pages[(q, k)] = pages.get((q, k), 0) + 1
        text = text or q
        progress("%s: %s (%s)..." % (name, text, k))
        found = search(k, text, key, max(width, height), provider, orientation, pages[(q, k)], category)
        have = {x["key"] for x in results.get((q, k), [])}
        for r in found:
            hit = stop_hit(r, stop_words)
            if hit:   # e.g. a band named 'Rotting Christ' on a concert video: never used
                stopped.append((q, r["key"], hit))
                continue
            if r["key"] not in have:
                r["score"] = relevance(r, q, style)
                r["searched"] = text
                results.setdefault((q, k), []).append(r)
        results.setdefault((q, k), [])
        # nothing matches the association: once, search with its core words only (no style hint)
        if not any(r["score"] for r in results[(q, k)]) and (q, k) not in retried:
            retried.add((q, k))
            core_words = [w for w in q.split() if stem(w) not in set(terms(style)) and w.lower() not in STOP][:2]
            short = " ".join(core_words)
            if short and short != text:
                pages[(q, k)] -= 1
                return fetch(q, k, short)
        results[(q, k)].sort(key=lambda r: -r["score"])   # stable: the site's order among equal scores
        return bool(found)
    rejected = set(manifest.setdefault("Rejected", []))   # downloads whose real orientation was wrong

    def candidates(q, k):
        """Not used in this fill, not rejected, not used by the channel's other episodes; more pages first,
        then (as a last resort) items of other episodes / of this fill again.
        With the AI check on, only pictures the AI approved are returned - never a rejected one."""
        if (q, k) not in results:
            fetch(q, k)
        # with matching results only matching ones are used; an unrelated popular clip never wins
        matched = lambda: any(x.get("score") for x in results[(q, k)])
        ok = lambda r, strict: (r["key"] not in rejected and (not strict or r["key"] not in elsewhere)
                                and (r.get("score") or not matched()))
        fresh_list = lambda: [r for r in results[(q, k)] if r["key"] not in used and ok(r, True)]
        fresh = fresh_list()
        while not fresh and pages[(q, k)] < 3 and fetch(q, k):
            fresh = fresh_list()
        if not vision:
            return (fresh or [r for r in results[(q, k)] if r["key"] not in used and ok(r, False)]
                    or [r for r in results[(q, k)] if ok(r, False)])
        # AI check: approved pictures only; unchecked candidates are checked 6 at a time, then more pages
        for _ in range(12):
            pool = fresh or [r for r in results[(q, k)] if r["key"] not in used and ok(r, False)]
            good = vision_approved(q, pool)
            if good:
                return good
            if any(r["key"] not in checked and r.get("thumb") for r in pool):
                continue   # the next batch of unchecked candidates
            if not (pages[(q, k)] < 3 and fetch(q, k)):
                break
            fresh = fresh_list()
        # nothing new approved: repeat a picture the AI approved for this association before
        again = [r for r in results[(q, k)] if isinstance(checked.get(r["key"]), int) and checked[r["key"]] >= 0
                 and r["key"] not in rejected]
        if again:
            return [dict(r, repeated=True) for r in sorted(again, key=lambda r: checked[r["key"]])]
        return []   # -> previous phrase's association or a shared filler (never a rejected picture)

    def vision_approved(q, cands):
        """Checks the next (up to 6) unchecked candidates' stills; returns the approved ones of `cands`, best first.
        When the AI check itself fails (no key, network), the candidates count as approved by the tag ranking."""
        todo = [r for r in cands if r["key"] not in checked and r.get("thumb")][:6]
        if todo:
            progress("AI checks %d picture(s) for '%s'..." % (len(todo), q))
            try:
                good = vision_check(ctx, phrase_of.get(q, ""), q, context, stop_words, todo, folder(ctx))
                vision_stats["calls"] += 1
                for i, r in enumerate(todo):
                    checked[r["key"]] = good.index(i) if i in good else -1
                vision_stats["approved"] += len(good)
                vision_stats["rejected"] += len(todo) - len(good)
            except Exception as err:
                core.log("vision check: %s" % err)
                for r in todo:
                    checked[r["key"]] = None   # not checked: the tag ranking decides for these
        good = [r for r in cands if isinstance(checked.get(r["key"]), int) and checked[r["key"]] >= 0]
        good.sort(key=lambda r: checked[r["key"]])
        return good + [r for r in cands if r["key"] in checked and checked[r["key"]] is None]

    def pick(q, kind):
        """(item, path): a downloaded item whose real picture has the chosen orientation."""
        for k in [kind] + [x for x in kinds if x != kind]:
            for _ in range(8):
                cands = candidates(q, k)
                if not cands:
                    break
                item = dict(cands[0], query=q)
                rank = checked.get(item["key"], "n/a")
                item["vision"] = ("" if not vision else
                                  ("approved #%d" % (rank + 1)) + (" (repeated)" if item.get("repeated") else "")
                                  if isinstance(rank, int) and rank >= 0 else "not checked (AI check failed)")
                used.add(item["key"])
                progress("Downloading %s %s..." % (item["kind"], item["id"]))
                path = download(item, ctx, manifest)
                if not item.get("width") or matches(item, orientation):
                    return item, path
                rejected.add(item["key"])   # the API said vertical, the file is not: never again
        raise RuntimeError("%s found nothing %s for '%s'." % (name, "" if orientation == "any" else orientation, q))

    shared = []   # _Shared/Fillers, loaded only when a line finds no stock at all

    def shared_item():
        """Last resort: a shared filler clip (the fill never stops because one association found nothing)."""
        if not shared:
            d = os.path.join(core.channels_root(), "_Shared", "Fillers")
            for f in sorted(os.listdir(d)) if os.path.isdir(d) else []:
                if f.lower().endswith((".mp4", ".mov", ".mxf", ".mkv", ".avi", ".webm", ".m4v")):
                    info = probe(os.path.join(d, f))
                    if info.get("duration", 0) > 0.5 and (orientation == "any" or matches(info, orientation)):
                        shared.append((os.path.join(d, f), info["duration"]))
            if not shared:
                return None, None
            rng.shuffle(shared)
        path, dur = shared[len(rows) % len(shared)]
        return {"key": "filler:" + os.path.basename(path), "kind": "video", "id": os.path.basename(path),
                "duration": dur, "tags": "", "page": "", "author": "", "score": 0, "searched": ""}, path

    n, last_ok = 0, None   # last_ok = the previous line's association that found something
    for i, c in enumerate(cues):
        phrase_of.setdefault(queries[i], c[2])
    for s, e, ci in segs:
        q = queries[ci]
        pos = s
        while pos < e:
            kind = kinds[n % len(kinds)]
            n += 1
            fallback = ""
            try:
                item, path = pick(q, kind)
                last_ok = q
            except RuntimeError as err:
                item = None
                # after 3 tries (3 pages of results, each checked) nothing fits: by default the 4th is a shared
                # filler; option "previous": the previous phrase's association continues first
                if fallback_mode == "previous" and last_ok and last_ok != q:
                    try:
                        item, path = pick(last_ok, kind)
                        fallback = "nothing found for '%s' - the previous line's association '%s' continues" % (q, last_ok)
                    except RuntimeError:
                        item = None
                if item is None:
                    item, path = shared_item()
                    if item is None:
                        raise RuntimeError("%s Nothing to use instead: no video in _Shared/Fillers." % err)
                    fallback = "nothing found for '%s' - a shared filler from _Shared/Fillers is used" % q
                progress(fallback)
            manifest["Rejected"] = sorted(rejected)
            frames = min(piece, e - pos)
            if item["kind"] == "video":
                dur = max((item["duration"] or frames / fps) - END_MARGIN, 1.0 / fps)  # real length, a margin left
                frames = max(1, min(frames, int(dur * fps)))
                src = rng.uniform(0, max(dur - frames / fps, 0)) if segment_mode == "random" else 0.0
                clip = path
            else:
                progress("Making a clip from photo %s..." % item["id"])
                clip, src = photo_clip(path, frames / fps, fps, width, height, motion), 0.0
            rows.append((clip, "%.4f" % src, pos, frames))
            pieces.append({"File": os.path.relpath(clip, folder(ctx)).replace(os.sep, "/"), "Source": item["key"],
                           "Kind": item["kind"], "Query": q, "Src": round(src, 4), "Frames": frames,
                           "Motion": motion if item["kind"] == "photo" else "", "Line": ci, "Start": pos,
                           "Searched": item.get("searched", q), "Score": item.get("score", 0),
                           "Tags": item.get("tags", ""), "Page": item.get("page", ""), "Author": item.get("author", ""),
                           "Fallback": fallback, "Vision": item.get("vision", "")})
            pos += frames
    save_manifest(ctx, manifest)
    return rows, {"Start": start, "End": end, "Fps": fps, "Pieces": pieces, "Queries": queries, "Provider": provider,
                  "Orientation": orientation, "Style": style, "Context": context,
                  "Lines": [{"Start": c[0], "End": c[1], "Text": c[2], "Query": queries[i]} for i, c in enumerate(cues)],
                  "Phrases": True, "Vision": bool(vision), "VisionStats": vision_stats, "StopWords": stop_words,
                  "Stopped": [{"Query": q, "Item": k, "Word": w} for q, k, w in stopped][:50],
                  "PeopleOnly": bool(people_only), "EpisodeTitle": title, "FallbackMode": fallback_mode, "Usage": run_usage(ctx, run_started)}


def record_fill(ctx, timeline, fill, hole, hole_start, hole_end):
    """Remembers a fill of `timeline` (its place inside the picture hole) for VideoLocalizer."""
    m = load_manifest(ctx)
    span = max(hole_end - hole_start, 1)
    fill = dict(fill, Hole=hole, RelStart=(fill["Start"] - hole_start) / span, RelEnd=(fill["End"] - hole_start) / span)
    fills = [f for f in m["Fills"].get(timeline, []) if f["End"] <= fill["Start"] or f["Start"] >= fill["End"]]
    m["Fills"][timeline] = sorted(fills + [fill], key=lambda f: f["Start"])
    save_manifest(ctx, m)


# ---------------------------------------------------------------- VideoLocalizer: the same content, new lengths

def localized_rows(ctx, timeline, holes, fps, width=1080, height=1920):
    """Rows for the holes of a localized timeline from the Pexels fills of `timeline` (no search, no download):
    the k-th picture hole gets the fills made in the k-th hole of the main timeline, scaled to the new length.
    Returns (rows, covered) - covered = [(s, e)] parts done here; the caller fills the rest with shared fillers."""
    m = load_manifest(ctx)
    fills = m["Fills"].get(timeline, [])
    rows, covered = [], []
    base = folder(ctx)
    for k, (hs, he) in enumerate(holes):
        for f in [x for x in fills if x.get("Hole") == k]:
            s = hs + int(round(f["RelStart"] * (he - hs)))
            e = hs + int(round(f["RelEnd"] * (he - hs)))
            total = sum(p["Frames"] for p in f["Pieces"]) or 1
            if e <= s or not f["Pieces"]:
                continue
            pos = s
            for i, p in enumerate(f["Pieces"]):
                want = (e - pos) if i == len(f["Pieces"]) - 1 else int(round(p["Frames"] * (e - s) / total))
                want = max(0, min(want, e - pos))
                path = os.path.join(base, *p["File"].split("/"))
                if p["Kind"] == "photo":  # a new clip of the new length from the same photo
                    photo = os.path.join(base, m["Downloads"].get(p["Source"], {}).get("File", ""))
                    if want and os.path.isfile(photo):
                        rows.append((photo_clip(photo, want / fps, fps, width, height, p.get("Motion") or "zoom_in"),
                                     "0.0000", pos, want))
                    pos += want
                    continue
                dur = float(m["Downloads"].get(p["Source"], {}).get("Duration") or 0) or (p["Frames"] / fps)
                dur = max(dur - END_MARGIN, 1.0 / fps)   # never past the real end of the file
                left = want
                while left > 0:  # longer than the video: the same video again
                    src = p["Src"] if left == want else 0.0
                    frames = max(1, min(left, int((dur - src) * fps)))
                    rows.append((path, "%.4f" % src, pos, frames))
                    pos += frames
                    left -= frames
            covered.append((s, e))
    return rows, covered


# ---------------------------------------------------------------- credits (SmmPublisher adds them to the description)

CREDIT_WORDS = {"Ru": "Фото/видео", "En": "Photos/videos", "Vn": "Ảnh/video"}


def credits(ctx, timeline, lang="Ru"):
    """'Фото/видео: Pixabay — a, b; Pexels — c' for the stock content of `timeline` (a localized timeline re-uses the
    main timeline's content, so with no fill of its own every fill of the episode counts). '' when none."""
    if not ctx or not ctx.get("folder") or not os.path.isfile(manifest_path(ctx)):
        return ""
    m = load_manifest(ctx)
    fills = m["Fills"].get(timeline) or [f for fl in m["Fills"].values() for f in fl]
    authors = {}
    for f in fills:
        for p in f.get("Pieces", []):
            info = m["Downloads"].get(p.get("Source"), {})
            who = (info.get("Author") or "").strip()
            site = "Pixabay" if str(p.get("Source", "")).startswith("pixabay_") else "Pexels"
            if who and who not in authors.setdefault(site, []):
                authors[site].append(who)
    parts = ["%s — %s" % (site, ", ".join(names)) for site, names in sorted(authors.items()) if names]
    return ("%s: %s" % (CREDIT_WORDS.get(lang, CREDIT_WORDS["En"]), "; ".join(parts))) if parts else ""


# ---------------------------------------------------------------- vision: the AI looks at the candidates' stills

def fetch_thumb(item, base):
    """Local copy of a candidate's still (vision_thumbs/<key>.jpg) - sent inline, the AI service can't load stock URLs."""
    d = os.path.join(base, "vision_thumbs")
    os.makedirs(d, exist_ok=True)
    path = os.path.join(d, item["key"] + ".jpg")
    if not (os.path.isfile(path) and os.path.getsize(path) > 0):
        req = urllib.request.Request(item["thumb"], headers={"User-Agent": UA})
        with urllib.request.urlopen(req, timeout=60) as r, open(path, "wb") as f:
            f.write(r.read())
    return path


def vision_check(ctx, phrase, query, context, stop_words, items, base):
    """Indexes of the items whose still fits the phrase, best first (OpenAI vision, low detail stills)."""
    import base64
    key = core.openai_key(ctx)
    if not key:
        raise RuntimeError("OpenAI API key is not set")
    model = core.pipeline(ctx).get("OpenAiModel") or "gpt-4.1"
    content = [{"type": "text", "text": json.dumps({"phrase": phrase, "search_query": query, "video_context": context or "",
                                                    "pictures": len(items)}, ensure_ascii=False)}]
    for i, it in enumerate(items):
        with open(fetch_thumb(it, base), "rb") as f:
            data = base64.b64encode(f.read()).decode()
        content.append({"type": "text", "text": "Picture %d:" % i})
        content.append({"type": "image_url", "image_url": {"url": "data:image/jpeg;base64," + data, "detail": "low"}})
    body = {"model": model, "temperature": 0, "messages": [
        {"role": "system", "content": VISION_PROMPT.format(stop=stop_words or "nothing")},
        {"role": "user", "content": content}]}
    req = urllib.request.Request("https://api.openai.com/v1/chat/completions", data=json.dumps(body).encode("utf-8"),
                                 headers={"Authorization": "Bearer " + key, "Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=120) as r:
            resp = json.load(r)
    except urllib.error.HTTPError as e:
        raise RuntimeError("OpenAI %s: %s" % (e.code, e.read().decode("utf-8", "replace")[:200]))
    u = resp.get("usage") or {}
    core.add_usage(ctx, "VideoFiller", "OpenAI", model, {"input_tokens": u.get("prompt_tokens", 0),
                                                         "output_tokens": u.get("completion_tokens", 0), "vision": len(items)})
    raw = resp["choices"][0]["message"]["content"].strip().strip("`")
    raw = raw[raw.find("{"):raw.rfind("}") + 1]
    good = []
    for n in json.loads(raw).get("good", []):
        try:
            n = int(n)
        except (TypeError, ValueError):
            continue
        if 0 <= n < len(items) and n not in good:
            good.append(n)
    return good
