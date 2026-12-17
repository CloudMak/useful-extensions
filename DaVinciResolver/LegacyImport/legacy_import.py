# LegacyImport - moves old (pre-pipeline) Resolve projects into the pipeline format.
# 1. From the command line (nothing in Resolve changes, the old project is only read):
#      python legacy_import.py spec    "<old Resolve project>" <Channel> <out.json>   - spec from its Project.db
#      python legacy_import.py spec-kdenlive "<file.kdenlive>" <Channel> <out.json>   - spec from a Kdenlive project
#      python legacy_import.py prepare <spec.json>                                    - folders + job
#    prepare builds the common source _Sources\CS00N_<slug> (a COPY of the source video - the original is never
#    touched; a source copied before from the same file is reused), the episode Channel_<name>\Episodes\CS00N_E00M_<slug>
#    (settings, Status, Usage, Cutlist, transcripts, copies of voiceovers / AI videos) and appends a job to
#    Plugins\LegacyImport\Jobs.json.
# 2. "LegacyImport.lua" (Workspace > Scripts > ProductionPipeline) takes the jobs one by one (LEGI_REQ), creates each
#    episode project from Template.drp and lays the clips at their old timeline positions: fragments on SourceFragments
#    (ClipId marker, FragmentDisclamer label), long source pieces on Source, fillers on VideoFillers, AI videos on
#    ReconstructedFragments, voiceovers on NarratorVoice (text marker), music on BgSound; LEGI_DONE -> ChannelMetadata.
# spec = {"Channel", "OldProject", "SourceSlug", "EpisodeSlug", "SourceVideo", "Fps",
#         "Fragments": [[start_s, end_s, offset_frames]], "SourceClips": [[start_s, end_s, offset_frames]],
#         "Fillers"/"Reconstructed": [[path, offset_frames, frames, in_frames]],
#         "Voiceovers"/"Music": [[path, offset_frames, frames, in_frames]], "Settings": {...}, "Status": {...}}
import glob, json, os, re, shutil, sqlite3, struct, sys, threading

HERE = os.path.dirname(os.path.abspath(__file__))
for _p in (os.path.join(HERE, "..", "..", "PipelineService"), os.path.join(HERE, "..", "Pipeline")):
    if os.path.isfile(os.path.join(_p, "pipeline_core.py")) and os.path.abspath(_p) not in sys.path:
        sys.path.insert(0, os.path.abspath(_p))
import pipeline_core as core  # noqa: E402
import transcripts  # noqa: E402

PREFIXES = ["LEGI"]
TITLE = "LegacyImport"
SESSION = {"done": []}
FILLER_RE = re.compile(r"^\d+-(uhd|hd|sd)_\d+_\d+_\d+fps\.mp4$", re.I)
MUSIC_HINTS = ("pulse", "music", "bgm", "beat", "ambient")
SOURCE_PIECE_SECONDS = 300  # a source clip this long is the source laid out for cutting -> Source track


def jobs_file():
    return os.path.join(core.Paths.plugin_dir("LegacyImport"), "Jobs.json")


def load_jobs():
    data = core.read_json(jobs_file(), {"Jobs": []})
    old = os.path.join(core.Paths.plugin_dir("LegacyImport"), "Job.json")  # single job of the first version
    if os.path.isfile(old):
        job = core.read_json(old)
        if job.get("Project") and not any(j["Project"] == job["Project"] for j in data["Jobs"]):
            data["Jobs"].insert(0, job)
        os.replace(old, old.replace(".json", ".migrated.json"))
        core.write_json(jobs_file(), data)
    return data


def template_drp():
    return os.path.join(core.channels_root(), "_Templates", "Template", "Template.drp")


def resolve_projects_dir():
    return os.path.join(core.Paths.resolve_support(), "Resolve Project Library", "Resolve Projects", "Users", "guest",
                        "Projects")


# ---------------------------------------------------------------- spec from the old Project.db (read-only)

def _dbl(b):
    return struct.unpack("<d", b[:8])[0] if isinstance(b, bytes) and len(b) >= 8 else None


def _frames(v):
    return int(str(v).split("|")[0]) if v not in (None, "") else None


_ZSTD = {}


def unzstd(blob):
    """zstd-compressed part of a Resolve DB blob (via the libzstd.dll that ships with Resolve / Git)."""
    import ctypes
    if "lib" not in _ZSTD:
        for dll in (os.path.join(os.environ.get("ProgramFiles", r"C:\Program Files"), "Blackmagic Design", "DaVinci Resolve",
                                 "PGTools", "libzstd.dll"),
                    os.path.join(os.environ.get("ProgramFiles", r"C:\Program Files"), "Git", "mingw64", "bin", "libzstd.dll")):
            try:
                z = ctypes.CDLL(dll)
                z.ZSTD_getFrameContentSize.restype = ctypes.c_ulonglong
                z.ZSTD_getFrameContentSize.argtypes = [ctypes.c_char_p, ctypes.c_size_t]
                z.ZSTD_decompress.restype = ctypes.c_size_t
                z.ZSTD_decompress.argtypes = [ctypes.c_char_p, ctypes.c_size_t, ctypes.c_char_p, ctypes.c_size_t]
                z.ZSTD_isError.restype = ctypes.c_uint
                z.ZSTD_isError.argtypes = [ctypes.c_size_t]
                _ZSTD["lib"] = z
                break
            except OSError:
                continue
        else:
            _ZSTD["lib"] = None
    z = _ZSTD["lib"]
    i = blob.find(b"\x28\xb5\x2f\xfd") if z and isinstance(blob, bytes) else -1
    if i < 0:
        return None
    src = blob[i:]
    size = z.ZSTD_getFrameContentSize(src, len(src))
    size = size if 0 < size < 50_000_000 else 4_000_000
    out = ctypes.create_string_buffer(size)
    n = z.ZSTD_decompress(out, size, src, len(src))
    return None if z.ZSTD_isError(n) else out.raw[:n]


def pb_strings(data):
    """UTF-8 strings of length-delimited protobuf fields 3 (0x1a <varint len> <bytes>) in order."""
    out, i = [], 0
    while i < len(data) - 2:
        if data[i] == 0x1A:
            n, j, shift = 0, i + 1, 0
            while j < len(data) and data[j] & 0x80:
                n |= (data[j] & 0x7F) << shift
                shift += 7
                j += 1
            if j < len(data):
                n |= data[j] << shift
                j += 1
                if 0 < n <= len(data) - j:
                    try:
                        out.append(data[j:j + n].decode("utf-8"))
                        i = j + n
                        continue
                    except UnicodeDecodeError:
                        pass
        i += 1
    return out


def item_notes(db):
    """{timeline item id: marker note text} - the longest marker string of every clip (FishVoiceover's 'text')."""
    notes = {}
    for owner, blob in db.execute("select BlobOwner, FieldsBlob from BtLockableBlob where DbType='Sm2TiItemLockableBlob'"):
        u = unzstd(blob)
        texts = [s for s in pb_strings(u or b"") if len(s) > 15 and re.search(r"[A-Za-zА-Яа-я]{3}", s)]
        if texts:
            notes[owner] = max(texts, key=len)
    return notes


def read_timeline(project):
    """Tracks with clips of the old project's busiest timeline: [(type, name, [clip dict])], fps."""
    db = sqlite3.connect("file:" + os.path.join(resolve_projects_dir(), project, "Project.db") + "?mode=ro", uri=True)
    notes = item_notes(db)
    best = None
    for sid, fr in db.execute("select Sm2Sequence_id, FrameRate from Sm2Sequence"):
        tracks = []
        for tid, ttype, tname in db.execute("select Sm2TiTrack_id, Type, UserDefinedName from Sm2TiTrack "
                                            "where Sequence=? or Sm2Sequence_id=?", (sid, sid)).fetchall():
            clips = [{"name": n, "start": _frames(s), "dur": _frames(d), "in": _frames(i) or 0, "path": p or "",
                      "note": notes.get(iid, "")}
                     for iid, n, s, d, i, p, k in db.execute(
                         'select Sm2TiItem_id, Name, Start, Duration, "In", MediaFilePath, PrettyType from Sm2TiItem '
                         'where Sm2TiTrack_id=?', (tid,)) if k != "Fusion Title" and p]
            tracks.append(("video" if ttype == 0 else "audio", tname or "", clips))
        n = sum(len(t[2]) for t in tracks)
        if not best or n > best[0]:
            best = (n, tracks, _dbl(fr) or 30.0)
    db.close()
    return best[1], best[2]


def old_publish(project):
    """(title, video_id, channel title) from the old Videos\\Projects\\<project>\\Timeline*.json files."""
    title, vid, chan = "", "", ""
    folder = os.path.join(core.HOME, "Videos", "Projects", project.replace("  ", " "))
    for name in ("job", "publish", "form"):
        for f in glob.glob(os.path.join(folder, f"*.{name}.json")):
            d = core.read_json(f)
            title = title or d.get("title") or d.get("cover_title") or ""
            vid = vid or d.get("video_id") or ""
            chan = chan or d.get("channel_title") or ""
    return title, vid, chan


def sentence_case(text):
    t = " ".join((text or "").split())
    return t[:1].upper() + t[1:].lower() if t.isupper() else t


def _tc(s, fps):
    """Kdenlive time 'HH:MM:SS.mmm' (or plain frames) -> frames."""
    s = str(s or "0")
    if ":" not in s:
        return int(float(s))
    h, m, sec = s.split(":")
    return int(round((int(h) * 3600 + int(m) * 60 + float(sec)) * fps))


def read_kdenlive(path):
    """Tracks with clips of a Kdenlive project's main sequence: [(type, name, [clip dict])], fps (frames from 0)."""
    import xml.etree.ElementTree as ET
    root = ET.parse(path).getroot()
    base = root.get("root") or os.path.dirname(path)
    prof = root.find("profile")
    fps = float(prof.get("frame_rate_num")) / float(prof.get("frame_rate_den"))

    def props(el):
        return {p.get("name"): (p.text or "") for p in el.findall("property")}

    media, notes = {}, {}
    for el in root:
        if el.tag in ("producer", "chain"):
            pr = props(el)
            try:  # bin clip markers: [{"comment": text, "pos", ...}] - FishVoiceover's voiced text
                comments = [m.get("comment", "") for m in json.loads(pr.get("kdenlive:markers") or "[]")]
                notes[el.get("id")] = max(comments, key=len) if comments else ""
            except ValueError:
                pass
            r, svc = pr.get("resource", ""), pr.get("mlt_service", "")
            if svc in ("color", "kdenlivetitle", "qimage", "pixbuf") and not r.lower().endswith((".png", ".jpg")):
                r = ""
            if r and r != "black" and not os.path.isabs(r):
                r = os.path.normpath(os.path.join(base, r))
            media[el.get("id")] = os.path.normpath(r) if r and r != "black" else ""
    # markers are kept on every copy of a bin clip: the text of a resource = the longest one found for it
    by_path = {}
    for pid, path_ in media.items():
        if path_ and len(notes.get(pid, "")) > len(by_path.get(path_, "")):
            by_path[path_] = notes[pid]
    playlists = {el.get("id"): el for el in root.findall("playlist")}
    tractors = {el.get("id"): el for el in root.findall("tractor")}
    seq = next(t for t in tractors.values() if "kdenlive:sequenceproperties.tracks" in props(t))
    tracks = []
    for tr in seq.findall("track"):
        t = tractors.get(tr.get("producer"))
        if t is None:
            continue
        tp = props(t)
        clips = []
        for sub in t.findall("track"):
            pl = playlists.get(sub.get("producer"))
            pos = 0
            for e in (pl if pl is not None else []):
                if e.tag == "blank":
                    pos += _tc(e.get("length"), fps)
                elif e.tag == "entry":
                    i, o = _tc(e.get("in"), fps), _tc(e.get("out"), fps)
                    if media.get(e.get("producer")):
                        p_ = media[e.get("producer")]
                        clips.append({"name": "", "start": pos, "dur": o - i + 1, "in": i, "path": p_,
                                      "note": by_path.get(p_, "")})
                    pos += o - i + 1
        tracks.append(("audio" if tp.get("kdenlive:audio_track") == "1" else "video", tp.get("kdenlive:track_name", ""), clips))
    return tracks, fps


# LosslessCut pieces: "<name>-01.52.47.174-01.53.19.329-seg2.mp4" -> key "<name>"; YouTube downloads carry the video id.
CUT_RE = re.compile(r"-\d{2}\.\d{2}\.\d{2}\.\d{3}-\d{2}\.\d{2}\.\d{2}\.\d{3}(-seg\d+)?$")
YT_ID_RE = re.compile(r"(?:\[|_Media_)([A-Za-z0-9_-]{11})(?:\]|_)")


def source_key(path):
    return CUT_RE.sub("", os.path.splitext(os.path.basename(path))[0]).strip()


_ALL_NOTES = {}


def all_notes():
    """{audio file (normalized): marker text} from every old Resolve project and every Kdenlive project in
    Videos\\Projects - the same voiceover is often reused, and only one of its clips may carry the text."""
    if _ALL_NOTES:
        return _ALL_NOTES
    out = {}

    def put(path, note):
        k = os.path.normcase(os.path.normpath(path or ""))
        if note and len(note) > len(out.get(k, "")):
            out[k] = note
    for d in glob.glob(os.path.join(resolve_projects_dir(), "*", "Project.db")):
        try:
            db = sqlite3.connect("file:" + d + "?mode=ro", uri=True)
            notes = item_notes(db)
            for iid, p in db.execute("select Sm2TiItem_id, MediaFilePath from Sm2TiItem"):
                put(p, notes.get(iid, ""))
            db.close()
        except Exception:
            continue
    for f in glob.glob(os.path.join(core.HOME, "Videos", "Projects", "**", "*.kdenlive"), recursive=True):
        try:
            for _, _, clips in read_kdenlive(f)[0]:
                for c in clips:
                    put(c["path"], c.get("note", ""))
        except Exception:
            continue
    _ALL_NOTES.update(out)
    return _ALL_NOTES


def fill_notes(tracks):
    """Voiceover clips without a marker get the text another project kept for the same file."""
    for _, _, clips in tracks:
        for c in clips:
            if not c.get("note") and c["path"].lower().endswith((".mp3", ".wav")):
                c["note"] = all_notes().get(os.path.normcase(os.path.normpath(c["path"])), "")


def build_spec(project, channel):
    """Spec of an old Resolve project (read from its Project.db)."""
    tracks, fps = read_timeline(project)
    fill_notes(tracks)
    title, vid, chan = old_publish(project)
    status = ({"Ru": {"LegacyPublished": {"Channel": chan, "Url": "https://youtu.be/" + vid, "OldProject": project}}}
              if vid else {"Ru": {"LegacyProject": project}})
    return classify(tracks, fps, int(round(3600 * fps)), channel, project, title, status)


def build_spec_kdenlive(path, channel):
    """Spec of a Kdenlive project (.kdenlive)."""
    tracks, fps = read_kdenlive(path)
    fill_notes(tracks)
    name = os.path.splitext(os.path.basename(path))[0]
    return classify(tracks, fps, 0, channel, name, "", {"Ru": {"LegacyProject": "kdenlive: " + path}})


def episode_slug(name):
    """'3-1 - how to devalue men' -> 'how to devalue men part 1'; '5.2 - vision...' -> 'vision...'."""
    m = re.match(r"^\d+[-.](\d+)\s*-\s*(.+)$", name)
    if m and "-" in name.split(" ")[0]:
        return "%s part %s" % (m.group(2).strip(), m.group(1))
    return re.sub(r"^[\d.]+\s*-?\s*", "", name).strip() or name


def classify(tracks, fps, t0, channel, project, title, status):
    video_paths = {}
    for kind, _, clips in tracks:
        if kind == "video":
            for c in clips:
                if not FILLER_RE.match(os.path.basename(c["path"])) and "AiVideoReconstructor" not in c["path"]:
                    video_paths[c["path"]] = video_paths.get(c["path"], 0) + 1
    if not video_paths:
        raise RuntimeError(project + ": no source clips on the timeline")
    # source files = the clips of the most used source (all LosslessCut pieces of one video count as one source)
    keys = {}
    for p, n in video_paths.items():
        keys[source_key(p)] = keys.get(source_key(p), 0) + n
    key = max(keys, key=keys.get)
    sources = sorted(p for p in video_paths if source_key(p) == key)
    # the fragment track = the video track with most clips of the source; others with it -> Source / extra fragments
    main = max((i for i, t in enumerate(tracks) if t[0] == "video"),
               key=lambda i: sum(c["path"] in sources for c in tracks[i][2]))
    spec = {"Channel": channel, "OldProject": project, "SourceKey": key, "Sources": sources, "Fps": fps,
            "Fragments": [], "SourceClips": [], "Fillers": [], "Reconstructed": [], "Voiceovers": [], "Music": []}
    seen_audio = set()
    # a source clip off the fragment track is a fragment too, unless it is long (the source laid out for cutting)
    # or lies under a fragment of the main track (it cannot share SourceFragments with it) -> Source track
    main_spans = [(c["start"], c["start"] + c["dur"]) for c in tracks[main][2]
                  if c["path"] in sources and c["dur"] / fps <= SOURCE_PIECE_SECONDS]
    for ti, (kind, tname, clips) in enumerate(tracks):
        for c in clips:
            off, path, base = c["start"] - t0, c["path"], os.path.basename(c["path"])
            if kind == "video":
                if path in sources:
                    rec = [path, c["in"] / fps, (c["in"] + c["dur"]) / fps, off]
                    long_piece = c["dur"] / fps > SOURCE_PIECE_SECONDS
                    under = ti != main and any(s < c["start"] + c["dur"] and c["start"] < e for s, e in main_spans)
                    spec["SourceClips" if long_piece or under else "Fragments"].append(rec)
                elif FILLER_RE.match(base):
                    shared = os.path.join(core.channels_root(), "_Shared", "Fillers", base)
                    spec["Fillers"].append([shared if os.path.isfile(shared) else path, off, c["dur"], c["in"]])
                elif "AiVideoReconstructor" in path:
                    spec["Reconstructed"].append([path, off, c["dur"], c["in"]])
            else:
                if path in video_paths or "AiVideoReconstructor" in path or (path, off) in seen_audio:
                    continue
                seen_audio.add((path, off))
                low = base.lower()
                target = "Music" if any(h in low for h in MUSIC_HINTS) else "Voiceovers"
                spec[target].append([path, off, c["dur"], c["in"]] + ([c["note"]] if c.get("note") else []))
    spec["Fragments"].sort(key=lambda r: r[3])
    spec.update(SourceSlug="kept woman course part 2" if key == "2" else key, EpisodeSlug=episode_slug(project),
                Settings={"TitleRu": sentence_case(title)} if title else {}, Status=status)
    return spec


# ---------------------------------------------------------------- folders + job

def speech_text(path):
    """Recognised text of a voiceover file (it goes into the NarratorVoice clip marker)."""
    probe = core.find_ffmpeg("ffprobe")
    r = core.run_hidden([probe, "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0", path],
                        capture_output=True, text=True)
    wav = transcripts.extract_audio(path, 0, float(r.stdout.strip() or 60))
    try:
        segs, _ = transcripts.whisper("medium").transcribe(transcripts.load_wav(wav), language="ru",
                                                            vad_filter=False, condition_on_previous_text=False)
        return " ".join(s.text.strip() for s in segs).strip()
    finally:
        os.remove(wav)


def common_source_for(files, key, slug):
    """_Sources folder for one source video (all its LosslessCut pieces): found by key / origin, or made new.
    Every file is COPIED in (the originals stay where they are, unchanged); a YouTube id in a file name goes into
    Downloads.json, so the Cutlist gets the link. Returns (folder, {original: copy}, number)."""
    folder = None
    for name in core.source_folders(None):
        d = os.path.join(core.common_sources_dir(), name)
        o = core.read_json(os.path.join(d, "_Settings", "Origin.json"))
        if o.get("Key") == key or o.get("CopiedFrom") in files or set(o.get("Files", {}).values()) & set(files):
            folder, num = d, core.parse_source_name(name)[1]
            break
    if not folder:
        num = core.next_source_number(None)
        folder = os.path.join(core.common_sources_dir(), "CS%03d_%s" % (num, core.slugify(slug)))
        os.makedirs(os.path.join(folder, "_Settings"), exist_ok=True)
        core.update_meta(None, lambda m: core.ensure_node(m, folder, "Source"))
    origin_path = os.path.join(folder, "_Settings", "Origin.json")
    origin = core.read_json(origin_path)
    origin.setdefault("Key", key)
    origin.setdefault("Files", {})
    if origin.get("CopiedFrom"):
        origin["Files"].setdefault(os.path.basename(origin["CopiedFrom"]), origin["CopiedFrom"])
    downloads = core.read_json(core.downloads_file(folder))
    copies = {}
    for f in files:
        copy = os.path.join(folder, os.path.basename(f))
        if not os.path.isfile(copy):
            shutil.copy2(f, copy)
        copies[f] = copy
        origin["Files"][os.path.basename(f)] = f
        m = YT_ID_RE.search(os.path.basename(f))
        if m and os.path.basename(f) not in downloads:
            downloads[os.path.basename(f)] = {"Url": "https://www.youtube.com/watch?v=" + m.group(1), "Id": m.group(1)}
    core.write_json(origin_path, origin)
    if downloads:
        core.write_json(core.downloads_file(folder), downloads)
    return folder, copies, num


def copy_into(path, folder):
    os.makedirs(folder, exist_ok=True)
    dest = os.path.join(folder, os.path.basename(path))
    if not os.path.isfile(dest):
        shutil.copy2(path, dest)
    return dest


def prepare(spec):
    channel, fps = spec["Channel"], float(spec["Fps"])
    if "SourceVideo" in spec:  # first spec format: one file, rows without a path
        spec = dict(spec, Sources=[spec["SourceVideo"]], SourceKey=source_key(spec["SourceVideo"]),
                    Fragments=[[spec["SourceVideo"]] + list(r) for r in spec["Fragments"]],
                    SourceClips=[[spec["SourceVideo"]] + list(r) for r in spec.get("SourceClips", [])])
    _, copies, num = common_source_for(spec["Sources"], spec["SourceKey"], spec["SourceSlug"])
    ep_name = "CS%03d_E%03d_%s" % (num, core.next_episode_number(channel, num, "CS"), core.slugify(spec["EpisodeSlug"]))
    folder = os.path.join(core.channel_dir(channel), "Episodes", ep_name)
    if os.path.exists(folder):
        raise RuntimeError("Episode folder exists: " + folder)
    for sub in ("_Settings", "Transcripts", "Fragments", "AiReconstruction", "Voiceover", "Subtitles", "Renders"):
        os.makedirs(os.path.join(folder, sub), exist_ok=True)
    ctx = {"kind": "Episode", "channel": channel, "folder": folder, "lang": "Ru"}
    level = core.item_file(folder)
    core.write_json(level, {})
    for key, value in spec.get("Settings", {}).items():
        core.save_override(ctx, level, [key], value)
    core.write_json(core.status_file(folder), core.deep_merge(core.new_status(), spec.get("Status", {})))
    core.write_json(core.usage_file(folder), {"Calls": [], "Total": {}})
    clips, frag_rows = [], []
    for path, start, end, offset in spec["Fragments"]:
        video = copies[path]
        url, author = core.youtube_origin(video)
        cid = core.next_clip_id(clips)
        clips.append({"ClipId": cid, "SourceFile": core.to_rel(video), "Start": "%.3f" % start, "End": "%.3f" % end,
                      "YoutubeUrl": url, "YoutubeAuthor": author})
        frag_rows.append((cid, video, "%.4f" % start, "%.4f" % end, "%.4f" % (offset / fps)))
    core.save_cutlist(folder, clips)
    src_rows = [(copies[p], "%.4f" % s, "%.4f" % e, "%.4f" % (off / fps)) for p, s, e, off in spec.get("SourceClips", [])]

    def media_rows(key, sub=None, text=False):
        rows = []
        for path, off, frames, inn, *note in spec.get(key, []):
            p = copy_into(path, os.path.join(folder, sub)) if sub else core.to_abs(path)
            row = [p, "%.4f" % (off / fps), "%.4f" % (frames / fps), "%.4f" % (inn / fps)]
            if text:  # the old clip marker text (what was voiced); speech recognition only when there is none
                row.append(note[0] if note and note[0] else speech_text(p))
            rows.append(row)
        return rows

    voice_rows = media_rows("Voiceovers", os.path.join("Voiceover", "Ru"), text=True)
    recon_rows = media_rows("Reconstructed", "AiReconstruction")
    filler_rows, music_rows = media_rows("Fillers"), media_rows("Music")
    transcripts.make_missing(ctx, print)
    project = core.resolve_project_name(channel, ep_name)
    cfg = core.settings(ctx)
    style = ""
    try:
        import importlib.util
        sp = importlib.util.spec_from_file_location("cne_style", os.path.join(HERE, "..", "CreateNewEpisode",
                                                                              "create_new_episode.py"))
        m = importlib.util.module_from_spec(sp)
        sp.loader.exec_module(m)
        style = m.label_style(cfg)
    except Exception:
        pass
    job = {"Project": project, "Channel": channel, "Folder": core.to_rel(folder), "PmFolder": f"Channel_{channel}/Episodes",
           "Template": core.pipeline(ctx).get("TemplateProject") or "Template", "Drp": template_drp(),
           "Disclaimer": cfg.get("FragmentDisclamer", ""), "LabelStyle": style, "OldProject": spec.get("OldProject", ""),
           "Fragments": frag_rows, "SourceClips": src_rows, "Fillers": filler_rows, "Reconstructed": recon_rows,
           "Voiceovers": voice_rows, "Music": music_rows}
    data = load_jobs()
    data["Jobs"] = [j for j in data["Jobs"] if j["Project"] != project] + [job]
    core.write_json(jobs_file(), data)
    return job


def queue_marker_fixes(channel):
    """For every episode of the channel made by LegacyImport: a 'Markers' job with the old projects' original clip
    marker texts of its voiceovers (offset seconds, text) - LegacyImport.lua re-writes the NarratorVoice markers."""
    index = core.project_index()
    data, added = load_jobs(), []
    for project, e in index.items():
        if e.get("Kind") != "Episode" or e.get("Channel") != channel:
            continue
        ru = core.read_json(core.status_file(core.to_abs(e["Folder"]))).get("Ru", {})
        old = (ru.get("LegacyPublished") or {}).get("OldProject") or ru.get("LegacyProject") or ""
        if not old:
            continue
        spec = (build_spec_kdenlive(old[len("kdenlive: "):], channel) if old.startswith("kdenlive: ")
                else build_spec(old, channel))
        marks = [("%.4f" % (r[1] / float(spec["Fps"])), r[4]) for r in spec["Voiceovers"] if len(r) > 4 and r[4]]
        if not marks:
            continue
        data["Jobs"] = [j for j in data["Jobs"] if not (j.get("Type") == "Markers" and j["Project"] == project)]
        data["Jobs"].append({"Type": "Markers", "Project": project, "PmFolder": f"Channel_{channel}/Episodes",
                             "Markers": marks})
        added.append("%s: %d of %d voiceovers" % (project, len(marks), len(spec["Voiceovers"])))
    core.write_json(jobs_file(), data)
    return added


# ---------------------------------------------------------------- PipelineService

def handle(svc, kind, parts):
    # LEGI_REQ id | LEGI_DONE id resolve_project summary | LEGI_FAIL id resolve_project text
    if kind == "LEGI_REQ":
        jobs = load_jobs()["Jobs"]
        if not jobs:
            core.answer(parts[1])
            done, SESSION["done"] = SESSION["done"], []
            return svc.show_message(TITLE, ("Imported:\n" + "\n".join(done)) if done else
                                    "No pending import (" + jobs_file() + ").", error=False)
        j = jobs[0]
        if j.get("Type") == "Markers":  # re-write the NarratorVoice text markers of a project made before
            return core.answer(parts[1], {"y": "markers", "p": j["Project"], "f": j["PmFolder"],
                                          "n": core.records(j["Markers"]) or " ", "c": str(len(jobs))})
        core.answer(parts[1], {
            "p": j["Project"], "d": j["Drp"], "f": j["PmFolder"], "t": j["Template"], "l": j["Disclaimer"] or " ",
            "s": j["LabelStyle"] or " ", "k": core.records(j["Fragments"]) or " ",
            "r": core.records(j.get("SourceClips", [])) or " ", "x": core.records(j["Fillers"]) or " ",
            "a": core.records(j.get("Reconstructed", [])) or " ", "n": core.records(j["Voiceovers"]) or " ",
            "m": core.records(j.get("Music", [])) or " ", "c": str(len(jobs)),
        })
    elif kind in ("LEGI_DONE", "LEGI_FAIL") and len(parts) >= 3:
        data = load_jobs()
        job = next((j for j in data["Jobs"] if j["Project"] == parts[2]), None)
        data["Jobs"] = [j for j in data["Jobs"] if j["Project"] != parts[2]]
        core.write_json(jobs_file(), data)  # a failed job is dropped too, so the queue never loops on it
        line = "%s: %s" % (parts[2], " ".join(parts[3:]))
        core.log("legacy import " + ("done " if kind == "LEGI_DONE" else "FAILED ") + line)
        SESSION["done"].append(("" if kind == "LEGI_DONE" else "FAILED ") + line)
        if kind == "LEGI_DONE" and job and job.get("Type") != "Markers":
            folder = core.to_abs(job["Folder"])
            core.index_add(parts[2], "Episode", job["Channel"], folder)
            ctx = core.context(parts[2])
            core.mark_step(ctx, "Fragments", lang="Ru")
            if job["Voiceovers"]:
                core.mark_step(ctx, "NarratorVoice", lang="Ru")
            if job.get("Reconstructed"):
                core.mark_step(ctx, "Reconstruction", lang="Ru")
            threading.Thread(target=transcripts.make_missing, args=(ctx,), daemon=True).start()


if __name__ == "__main__":
    if len(sys.argv) >= 5 and sys.argv[1] == "spec-kdenlive":
        core.write_json(sys.argv[4], build_spec_kdenlive(sys.argv[2], sys.argv[3]))
        print(sys.argv[4])
    elif len(sys.argv) >= 5 and sys.argv[1] == "spec":
        core.write_json(sys.argv[4], build_spec(sys.argv[2], sys.argv[3]))
        print(open(sys.argv[4], encoding="utf-8").read())
    elif len(sys.argv) >= 3 and sys.argv[1] == "fix-markers":
        print("\n".join(queue_marker_fixes(sys.argv[2])))
    elif len(sys.argv) >= 3 and sys.argv[1] == "prepare":
        with open(sys.argv[2], encoding="utf-8") as f:
            job = prepare(json.load(f))
        print(job["Project"], "-", len(job["Fragments"]), "fragments,", len(job["Voiceovers"]), "voiceovers")
    else:
        print(__doc__ if __doc__ else "usage: legacy_import.py spec <project> <channel> <out.json> | prepare <spec.json>")
