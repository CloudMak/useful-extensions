# Pipeline core - shared library of all DaVinci Resolve pipeline plugins (one PipelineService process).
# Paths (the only place with OS-specific locations), the settings hierarchy, ProjectIndex, Status, Usage,
# Cutlist, the Lua <-> service marker protocol, UI helpers and the OpenAI text helper.
# Docs: Notion "Production Pipeline" (Files and Folders, Settings, Cutlist, Plugins).
import copy, ctypes, datetime, glob, json, os, re, shutil, sys, threading, time, traceback, urllib.error, urllib.request, wave
import xml.etree.ElementTree as ET

IS_WIN = sys.platform.startswith("win")
IS_MAC = sys.platform == "darwin"
HOME = os.path.expanduser("~")
LANGS = ["Ru", "En", "Vn"]
LANG_CODES = {"Ru": "ru", "En": "en", "Vn": "vi"}


# ---------------------------------------------------------------- paths (OS-specific locations live only here)

class Paths:
    DOCS = os.path.join(os.environ.get("USERPROFILE", HOME) if IS_WIN else HOME, "Documents")
    APP = os.path.join(DOCS, "DaVinci")                      # ExecutablePluginFilesFolder (NewLocation)
    SERVICE = os.path.join(APP, "PipelineService")
    PLUGINS = os.path.join(APP, "Plugins")
    QUEUE = os.path.join(APP, "Queue")
    LOGS = os.path.join(APP, "Logs")

    @staticmethod
    def resolve_support():
        if IS_WIN:
            return os.path.join(os.environ.get("APPDATA", ""), "Blackmagic Design", "DaVinci Resolve", "Support")
        return os.path.join(HOME, "Library", "Application Support", "Blackmagic Design", "DaVinci Resolve")

    @classmethod
    def resolve_log(cls):
        return os.path.join(cls.resolve_support(), "logs", "ResolveDebug.txt")

    @classmethod
    def scripts_utility(cls):
        return os.path.join(cls.resolve_support(), "Fusion", "Scripts", "Utility")

    @classmethod
    def plugin_dir(cls, plugin):
        return os.path.join(cls.PLUGINS, plugin)

    @staticmethod
    def default_channels_root():
        return os.path.join(HOME, "Videos", "DaVinciStudio", "ChannelsProjects")


QUEUE = Paths.QUEUE
LOG = os.path.join(Paths.LOGS, "service.log")


def log(text):
    try:
        os.makedirs(Paths.LOGS, exist_ok=True)
        if os.path.exists(LOG) and os.path.getsize(LOG) > 1024 * 1024:
            os.replace(LOG, LOG + ".old")
        with open(LOG, "a", encoding="utf-8") as f:
            f.write(f"{datetime.datetime.now():%Y-%m-%d %H:%M:%S} {text}\n")
    except Exception:
        pass


def log_error(where, exc_info=None):
    log(where + "\n" + ("".join(traceback.format_exception(*exc_info)) if exc_info else traceback.format_exc()))


# ---------------------------------------------------------------- json files

def read_json(path, default=None):
    try:
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return copy.deepcopy(default) if default is not None else {}


def write_json(path, data):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)
    os.replace(tmp, path)


# ---------------------------------------------------------------- settings hierarchy
# BasePluginDefaultSettings -> GeneralSettings -> ChannelSettings -> SourceOrEpisodeSettings.
# A level stores only what it changes; a lower value replaces the upper one whole; "" / [] / None = not set.

BASE_FILE = "BasePluginDefaultSettings.json"

PIPELINE_DEFAULTS = {
    "ChannelsProjectsRoot": "",          # per machine; empty = ~/Videos/DaVinciStudio/ChannelsProjects
    "MainLanguage": "Ru",
    "TemplateProject": "Template",
    "OpenAiApiKey": "",
    "OpenAiModel": "gpt-4.1",
    "TrackNames": {
        "Video": ["TextFillers", "VideoFillers", "Source", "SourceFragments", "ReconstructedFragments", "Labels", "Cover", "Subtitles"],
        "Audio": ["Source", "SourceFragments", "ReconstructedFragments", "SourceFragmentsTranslation", "NarratorVoice", "BgSound"],
    },
    "VoicePerLanguage": {"Ru": "Мака", "En": "", "Vn": "Giọng Nam Doanh Nghiệp (SG)"},
    "LoudnessTarget": -14,
    # Extra requirement appended to every translation prompt into that language (ClipDubber, VideoLocalizer).
    "TranslationNotes": {
        "Vn": "Use the Southern Vietnamese dialect (Saigon speech): Southern vocabulary, pronouns and sentence-final "
              "particles, not the Northern (Hanoi) standard.",
    },
}

# Content settings that live at the top level of every settings file (Channel / SourceOrEpisode override them).
CONTENT_DEFAULTS = {
    "FragmentDisclamer": "Фрагмент для разбора",
    "TitleRu": "", "DescriptionRu": "", "TagsRu": "",
    "TitleEn": "", "DescriptionEn": "", "TagsEn": "",
    "TitleVn": "", "DescriptionVn": "", "TagsVn": "",
    "PublishSettings": {"Languages": ["Ru"]},
}


def is_set(v):
    return v not in (None, "", [], {})


def deep_merge(upper, lower):
    out = copy.deepcopy(upper)
    for k, v in (lower or {}).items():
        if isinstance(v, dict) and isinstance(out.get(k), dict):
            out[k] = deep_merge(out[k], v)
        elif is_set(v) or isinstance(v, (bool, int, float)):
            out[k] = copy.deepcopy(v)
    return out


def base_settings():
    """Pipeline defaults + every plugin's BasePluginDefaultSettings.json."""
    cfg = dict(copy.deepcopy(CONTENT_DEFAULTS), Pipeline=copy.deepcopy(PIPELINE_DEFAULTS))
    for path in sorted(glob.glob(os.path.join(Paths.PLUGINS, "*", BASE_FILE))):
        cfg = deep_merge(cfg, read_json(path))
    return cfg


def base_file(plugin):
    return os.path.join(Paths.plugin_dir(plugin), BASE_FILE)


def channels_root():
    return base_settings()["Pipeline"].get("ChannelsProjectsRoot") or Paths.default_channels_root()


def general_file():
    return os.path.join(channels_root(), "_Settings", "GeneralSettings.json")


def channel_dir(channel):
    return os.path.join(channels_root(), "Channel_" + channel)


def channel_file(channel):
    return os.path.join(channel_dir(channel), "_Settings", "ChannelSettings.json")


def publish_token_file(channel, lang):
    """YouTube channel + OAuth token of one language (the channel folder is local, not synced)."""
    return os.path.join(channel_dir(channel), "_Settings", "Publish", lang + ".json")


def item_file(folder):
    return os.path.join(folder, "_Settings", "SourceOrEpisodeSettings.json")


def level_files(ctx=None):
    """Settings files from the top (general) to the most specific level of the context."""
    files = [general_file()]
    if ctx and ctx.get("channel"):
        files.append(channel_file(ctx["channel"]))
    if ctx and ctx.get("folder") and ctx.get("kind") in ("Source", "Episode"):
        files.append(item_file(ctx["folder"]))
    return files


def settings(ctx=None):
    cfg = base_settings()
    for f in level_files(ctx):
        cfg = deep_merge(cfg, read_json(f))
    return cfg


def get_path(d, keys, default=None):
    for k in keys:
        if not isinstance(d, dict) or k not in d:
            return default
        d = d[k]
    return d


def save_setting(level_path, keys, value, inherited=None):
    """Writes keys=value into one level file; drops it there when it equals the inherited value."""
    data = read_json(level_path)
    node = data
    for k in keys[:-1]:
        node = node.setdefault(k, {})
    if value == inherited or not (is_set(value) or isinstance(value, (bool, int, float))):
        node.pop(keys[-1], None)
    else:
        node[keys[-1]] = value
    write_json(level_path, data)


def inherited_value(ctx, level_path, keys):
    """Value of keys from every level above level_path."""
    cfg = base_settings()
    for f in level_files(ctx):
        if os.path.normcase(f) == os.path.normcase(level_path):
            break
        cfg = deep_merge(cfg, read_json(f))
    return get_path(cfg, keys)


def save_override(ctx, level_path, keys, value):
    save_setting(level_path, keys, value, inherited_value(ctx, level_path, keys))


def plugin_config(plugin, defaults, ctx=None):
    """Flat config of one plugin: its defaults + its section on every level."""
    return deep_merge(defaults, settings(ctx).get(plugin, {}))


def save_plugin_config(plugin, cfg):
    """Remembered plugin values (last voice, style, keys) go to the plugin's BasePluginDefaultSettings.json."""
    path = base_file(plugin)
    data = read_json(path)
    data[plugin] = cfg
    write_json(path, data)


def pipeline(ctx=None):
    return settings(ctx)["Pipeline"]


def track_names(ctx=None):
    return pipeline(ctx)["TrackNames"]


# ---------------------------------------------------------------- relative paths (portable between machines)

def to_rel(path):
    """Path under ChannelsProjectsRoot -> 'Channel_x/...' with '/'; any other path stays absolute."""
    if not path:
        return ""
    root = os.path.normcase(os.path.abspath(channels_root()))
    p = os.path.abspath(path)
    if os.path.normcase(p).startswith(root + os.sep):
        return os.path.relpath(p, channels_root()).replace(os.sep, "/")
    return p


def to_abs(rel):
    if not rel:
        return ""
    if os.path.isabs(rel) or re.match(r"^[A-Za-z]:[\\/]", rel):
        return rel
    return os.path.join(channels_root(), *rel.split("/"))


# ---------------------------------------------------------------- names

def safe_name(s, limit=80):
    s = re.sub(r'[<>:"/\\|?*\x00-\x1f]+', " ", str(s or "")).strip().rstrip(".")
    return re.sub(r"\s+", " ", s)[:limit].strip() or "untitled"


TRANSLIT = dict(zip("абвгдеёжзийклмнопрстуфхцчшщъыьэюя",
                    ["a", "b", "v", "g", "d", "e", "e", "zh", "z", "i", "y", "k", "l", "m", "n", "o", "p", "r", "s", "t",
                     "u", "f", "h", "ts", "ch", "sh", "sch", "", "y", "", "e", "yu", "ya"]))


def slugify(text, limit=40):
    s = "".join(TRANSLIT.get(c, c) for c in str(text or "").lower())
    s = re.sub(r"[^a-z0-9]+", "_", s).strip("_")
    return s[:limit].strip("_")


def channel_name_ok(name):
    return bool(re.fullmatch(r"[A-Za-z][A-Za-z0-9]*", name or ""))


def list_channels():
    root = channels_root()
    if not os.path.isdir(root):
        return []
    return sorted(n[8:] for n in os.listdir(root) if n.startswith("Channel_") and os.path.isdir(os.path.join(root, n)))


# Sources: a channel's own (Channel_<name>\Sources\S001_<slug>, numbering per channel) or common, owned by no channel
# (_Sources\CS001_<slug>, numbering of their own). Episodes keep the source's number: S001_E001_<slug> / CS001_E001_<slug>.
SOURCE_RE = re.compile(r"^(C?S)(\d{3})_(.*)$")
EPISODE_RE = re.compile(r"^(C?S)(\d{3})_E(\d{3})_(.*)$")
COMMON_SOURCES = "_Sources"


def common_sources_dir():
    return os.path.join(channels_root(), COMMON_SOURCES)


def source_prefix(channel=None):
    return "S" if channel else "CS"


def sources_dir(channel=None):
    """Channel_<name>\\Sources for a channel's sources, _Sources for common ones (channel None / "")."""
    return os.path.join(channel_dir(channel), "Sources") if channel else common_sources_dir()


def parse_source_name(name):
    """'CS001_slug' -> ('CS', 1, 'slug'); None when it is not a source folder name."""
    m = SOURCE_RE.match(name or "")
    return (m.group(1), int(m.group(2)), m.group(3)) if m else None


def source_folders(channel=None):
    d, prefix = sources_dir(channel), source_prefix(channel)
    if not os.path.isdir(d):
        return []
    return sorted(n for n in os.listdir(d) if (parse_source_name(n) or ("",))[0] == prefix)


def episode_folders(channel):
    d = os.path.join(channel_dir(channel), "Episodes")
    return sorted(n for n in os.listdir(d) if EPISODE_RE.match(n)) if os.path.isdir(d) else []


def next_source_number(channel=None):
    nums = [parse_source_name(n)[1] for n in source_folders(channel)]
    return max(nums, default=0) + 1


def next_episode_number(channel, source_number, prefix="S"):
    nums = [int(m.group(3)) for m in map(EPISODE_RE.match, episode_folders(channel))
            if m.group(1) == prefix and int(m.group(2)) == source_number]
    return max(nums, default=0) + 1


def resolve_project_name(channel, folder_name):
    """Episode / channel source: <Channel>_<folder>; a common source (no channel): just <folder> (CS001_<slug>)."""
    return f"{channel}_{folder_name}" if channel else folder_name


# ---------------------------------------------------------------- ProjectIndex: Resolve project -> folder

def index_file():
    return os.path.join(channels_root(), "_Settings", "ProjectIndex.json")


def index_add(resolve_project, kind, channel, folder):
    data = read_json(index_file())
    data[resolve_project] = {"Kind": kind, "Channel": channel or None, "Folder": to_rel(folder),
                             "Created": datetime.datetime.now().isoformat(timespec="seconds")}
    write_json(index_file(), data)


def context(resolve_project, timeline=""):
    """What the current Resolve project is: {kind, channel, folder, lang, project, timeline}; kind None = not ours."""
    entry = read_json(index_file()).get(resolve_project or "")
    ctx = {"project": resolve_project, "timeline": timeline, "kind": None, "channel": None, "folder": None}
    if entry:
        ctx.update(kind=entry.get("Kind"), channel=entry.get("Channel"), folder=to_abs(entry.get("Folder", "")))
    ctx["lang"] = timeline_language(timeline, ctx)
    return ctx


def translation_note(ctx, lang):
    """Requirement for translations into lang ("Vn" or "vi") from Pipeline.TranslationNotes, "" if none."""
    key = next((k for k, v in LANG_CODES.items() if lang in (k, v)), lang)
    try:
        note = (pipeline(ctx).get("TranslationNotes") or {}).get(key) or ""
    except Exception:
        note = ""
    return (" Requirement for %s: %s" % (key, note)) if note else ""


def timeline_language(timeline, ctx=None):
    m = re.search(r"_(ru|en|vn)$", timeline or "", re.I)
    if m:
        return m.group(1).capitalize()
    try:
        return pipeline(ctx).get("MainLanguage") or "Ru"
    except Exception:
        return "Ru"


def episode_subdir(ctx, name):
    """Folder inside the episode (or source) for a plugin's files; None when the project is not in the pipeline."""
    if not ctx or not ctx.get("folder"):
        return None
    path = os.path.join(ctx["folder"], name)
    os.makedirs(path, exist_ok=True)
    return path


def legacy_project_dir(project):
    """Old location for projects outside the pipeline."""
    return os.path.join(HOME, "Videos", "Projects", safe_name(project, 120))


# ---------------------------------------------------------------- Status.json / Usage.json (episode)

STATUS_STEPS = ["Fragments", "NarratorVoice", "Reconstruction", "Subtitles", "Cover", "Localized", "Rendered", "Published"]


def status_file(folder):
    return os.path.join(folder, "_Settings", "Status.json")


def usage_file(folder):
    return os.path.join(folder, "_Settings", "Usage.json")


_FILE_LOCK = threading.Lock()


def new_status():
    return {lang: {"Timeline": "", "Steps": {s: {"Done": False, "Date": ""} for s in STATUS_STEPS}} for lang in LANGS}


def mark_step(ctx, step, done=True, lang=None, **fields):
    if not ctx or ctx.get("kind") != "Episode":
        return
    with _FILE_LOCK:
        path = status_file(ctx["folder"])
        data = deep_merge(new_status(), read_json(path))
        entry = data.setdefault(lang or ctx.get("lang") or "Ru", {})
        if ctx.get("timeline"):
            entry["Timeline"] = ctx["timeline"]
        if step:
            entry.setdefault("Steps", {})[step] = {"Done": done, "Date": datetime.datetime.now().isoformat(timespec="seconds")}
        entry.update(fields)
        write_json(path, data)


def read_status(ctx, lang=None):
    if not ctx or ctx.get("kind") != "Episode":
        return {}
    data = deep_merge(new_status(), read_json(status_file(ctx["folder"])))
    return data.get(lang or ctx.get("lang") or "Ru", {})


# ---------------------------------------------------------------- Publish.json (episode folder): where it went on YouTube
# { "<Lang>": { YouTubeVideoId, YouTubeUrl, YouTubeChannelId, YouTubeChannelTitle, PublishedAt, ThumbnailSet,
#               ThumbnailError, MetadataUpdatedAt, Publications: [ {VideoId, Url, ChannelId, ChannelTitle,
#               PublishedAt, Title, DeletedAt?}, ... ] } }

PUBLISH_FIELDS = ["YouTubeVideoId", "YouTubeUrl", "YouTubeChannelId", "YouTubeChannelTitle", "PublishedAt",
                  "ThumbnailSet", "ThumbnailError", "MetadataUpdatedAt", "Publications"]


def publish_file(folder):
    return os.path.join(folder, "Publish.json")


def read_publish(ctx, lang=None):
    """Publication of one language; episodes published before Publish.json existed are read from Status.json."""
    if not ctx or ctx.get("kind") != "Episode":
        return {}
    lang = lang or ctx.get("lang") or "Ru"
    entry = read_json(publish_file(ctx["folder"])).get(lang)
    if entry:
        return entry
    old = read_json(status_file(ctx["folder"])).get(lang) or {}
    return {k: old[k] for k in PUBLISH_FIELDS if is_set(old.get(k)) or isinstance(old.get(k), bool)}


def update_publish(ctx, lang=None, **fields):
    if not ctx or ctx.get("kind") != "Episode":
        return
    lang = lang or ctx.get("lang") or "Ru"
    with _FILE_LOCK:
        path = publish_file(ctx["folder"])
        data = read_json(path)
        if lang not in data:  # first write: carry over what an older version kept in Status.json
            data[lang] = read_publish(ctx, lang)
        data[lang].update(fields)
        write_json(path, data)


def add_usage(ctx, plugin, service, model="", units=None, usd=None, lang=None):
    """One paid call: date, plugin, service (OpenAI / HeyGen / Fish), model, units, USD."""
    if not ctx or ctx.get("kind") != "Episode":
        return
    with _FILE_LOCK:
        path = usage_file(ctx["folder"])
        data = read_json(path, {"Calls": [], "Total": {}})
        call = {"Date": datetime.datetime.now().isoformat(timespec="seconds"), "Plugin": plugin, "Service": service,
                "Model": model, "Units": units or {}, "USD": usd, "Lang": lang or ctx.get("lang")}
        data.setdefault("Calls", []).append(call)
        total = {"USD": 0.0, "ByLang": {}, "ByService": {}}
        for c in data["Calls"]:
            v = float(c.get("USD") or 0)
            total["USD"] += v
            total["ByLang"][c.get("Lang") or "?"] = total["ByLang"].get(c.get("Lang") or "?", 0) + v
            total["ByService"][c["Service"]] = total["ByService"].get(c["Service"], 0) + v
        data["Total"] = total
        write_json(path, data)


# ---------------------------------------------------------------- Cutlist.xml (episode, independent of other projects)

CUT_FIELDS = ["ExportedFile", "SourceFile", "Start", "End", "Reconstruction", "Transcript", "YoutubeUrl", "YoutubeAuthor",
              "Title", "Idea", "Phrase", "Tags", "SpeechTypes"]


def cutlist_file(folder):
    return os.path.join(folder, "Cutlist.xml")


def load_cutlist(folder):
    path = cutlist_file(folder)
    if not os.path.isfile(path):
        return []
    clips = []
    for el in ET.parse(path).getroot().findall("Clip"):
        c = {"ClipId": el.get("Id", "")}
        for f in CUT_FIELDS:
            c[f] = (el.findtext(f) or "").strip()
        clips.append(c)
    return clips


def save_cutlist(folder, clips):
    root = ET.Element("Cutlist", version="1")
    for c in clips:
        el = ET.SubElement(root, "Clip", Id=c["ClipId"])
        for f in CUT_FIELDS:
            ET.SubElement(el, f).text = str(c.get(f, "") or "")
    ET.indent(root)
    tmp = cutlist_file(folder) + ".tmp"
    ET.ElementTree(root).write(tmp, encoding="utf-8", xml_declaration=True)
    os.replace(tmp, cutlist_file(folder))


def next_clip_id(clips):
    nums = [int(c["ClipId"][1:]) for c in clips if re.fullmatch(r"C\d+", c.get("ClipId", ""))]
    return "C%03d" % (max(nums, default=0) + 1)


def update_clip(folder, clip_id, **fields):
    clips = load_cutlist(folder)
    for c in clips:
        if c["ClipId"] == clip_id:
            c.update({k: v for k, v in fields.items() if k in CUT_FIELDS})
    save_cutlist(folder, clips)


def downloads_file(source_folder):
    return os.path.join(source_folder, "_Settings", "Downloads.json")


def youtube_origin(path):
    """(url, author) of a file downloaded by YoutubeVideoDownloader, looked up next to the file."""
    if not path:
        return "", ""
    info = read_json(downloads_file(os.path.dirname(path))).get(os.path.basename(path), {})
    return info.get("Url", ""), info.get("Author", "")


# ---------------------------------------------------------------- Lua <-> service marker protocol
# Lua -> service: a "<PREFIX>_REQ\t<id>\t..." line in ResolveDebug.txt (printerr).
# service -> Lua: tiny WAV files in the queue whose names carry the data (MediaStorage:GetFileList),
#   res_<id>_<k><NNNN>_<percent-encoded chunk>.wav per value, then res_<id>_end.wav (or _cancel).

CHUNK = 150
SAFE = set(b"ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789 ._()-")


def encode(s):
    """GetFileList returns non-ASCII names as '?', so payloads travel percent-encoded."""
    return "".join(chr(b) if b in SAFE else "%%%02X" % b for b in str(s).encode("utf-8"))


def decode(s):
    return re.sub(r"%([0-9A-Fa-f]{2})", lambda m: chr(int(m.group(1), 16)), s).encode("latin-1").decode("utf-8", "replace")


def write_marker(name):
    os.makedirs(QUEUE, exist_ok=True)
    tmp = os.path.join(QUEUE, "tmp_" + str(os.getpid()) + "_" + str(time.time_ns()))
    with wave.open(tmp, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(8000)
        w.writeframes(b"\x00\x00" * 80)
    os.replace(tmp, os.path.join(QUEUE, name))


def answer(req_id, values=None):
    """values = {single letter: text}; None/{} = cancel."""
    if values:
        for kind, value in values.items():
            enc = encode(value)
            for n in range(0, max(len(enc), 1), CHUNK):
                write_marker(f"res_{req_id}_{kind}{n // CHUNK:04d}_{enc[n:n + CHUNK]}.wav")
        write_marker(f"res_{req_id}_end.wav")
    else:
        write_marker(f"res_{req_id}_cancel.wav")


def ack(req_id):
    write_marker(f"ack_{req_id}.wav")


# Record separators inside one payload value (same as the Lua side).
RS, FS = "\x1f", "\x1e"


def records(rows):
    return RS.join(FS.join(str(x) for x in row) for row in rows)


def parse_records(text):
    return [r.split(FS) for r in (text or "").split(RS) if r != ""]


# ---------------------------------------------------------------- UI helpers (tkinter)

def bring_to_front(win):
    """Background processes can't take focus on Windows without this nudge."""
    win.deiconify()
    win.lift()
    win.attributes("-topmost", True)
    if IS_WIN:
        try:
            user32 = ctypes.windll.user32
            hwnd = int(win.wm_frame(), 16)
            user32.keybd_event(0x12, 0, 0, 0)
            user32.keybd_event(0x12, 0, 2, 0)
            user32.SetForegroundWindow(hwnd)
        except Exception:
            pass
    win.focus_force()
    win.after(400, lambda: win.attributes("-topmost", False))


EDIT_KEYS = {86: "<<Paste>>", 67: "<<Copy>>", 88: "<<Cut>>", 65: "<<SelectAll>>", 90: "<<Undo>>"}


def install_clipboard_support(root):
    """Ctrl+V/C/X/A/Z on any keyboard layout (Tk binds Latin keysyms only) + right-click menu."""
    import tkinter as tk
    from tkinter import ttk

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
        for label, action in (("Cut", "<<Cut>>"), ("Copy", "<<Copy>>"), ("Paste", "<<Paste>>"), (None, None),
                              ("Select All", "<<SelectAll>>")):
            if label:
                menu.add_command(label=label, command=lambda a=action: w.event_generate(a))
            else:
                menu.add_separator()
        menu.tk_popup(event.x_root, event.y_root)

    root.bind_all("<Control-KeyPress>", on_ctrl_key)
    root.bind_all("<Button-3>", on_right_click)
    for cls in ("Text", "Entry", "TEntry"):
        root.bind_class(cls, "<Control-a>", lambda e: (e.widget.event_generate("<<SelectAll>>"), "break")[1])


def slug_row(parent, row, ctx_fn, var, on_change=None):
    """'Slug' entry + ImproveSlug button (OpenAI: translate to English and shorten) on one grid row."""
    import tkinter as tk
    from tkinter import messagebox, ttk
    frame = ttk.Frame(parent)
    frame.grid(row=row, column=1, sticky="ew", pady=4)
    frame.columnconfigure(0, weight=1)
    ttk.Entry(frame, textvariable=var, width=50).grid(row=0, column=0, sticky="ew")
    btn = ttk.Button(frame, text="ImproveSlug")
    btn.grid(row=0, column=1, padx=(6, 0))

    def improve():
        text = var.get().strip()
        if not text:
            return
        btn.state(["disabled"])
        res = {}

        def work():
            try:
                res["slug"] = improve_slug(ctx_fn(), text)
            except Exception as e:
                res["error"] = str(e)

        def wait():
            if not res:
                return frame.after(300, wait)
            btn.state(["!disabled"])
            if "error" in res:
                messagebox.showerror("ImproveSlug", res["error"], parent=frame)
            else:
                var.set(res["slug"])

        threading.Thread(target=work, daemon=True).start()
        wait()

    btn.config(command=improve)
    if on_change:
        var.trace_add("write", lambda *a: on_change())
    return frame


# ---------------------------------------------------------------- OpenAI text helper (ImproveSlug, Improve with AI)

def openai_key(ctx=None):
    key = pipeline(ctx).get("OpenAiApiKey") or ""
    if not key:  # AiVideoReconstructor keeps its own key
        key = settings(ctx).get("AiVideoReconstructor", {}).get("openai_api_key", "")
    return key or os.environ.get("OPENAI_API_KEY", "")


def openai_text(ctx, system, user, plugin="Pipeline"):
    key = openai_key(ctx)
    if not key:
        raise RuntimeError("OpenAI API key is not set (Pipeline.OpenAiApiKey in BasePluginDefaultSettings.json).")
    model = pipeline(ctx).get("OpenAiModel") or "gpt-4.1"
    body = {"model": model, "messages": [{"role": "system", "content": system}, {"role": "user", "content": user}],
            "temperature": 0.4}
    req = urllib.request.Request("https://api.openai.com/v1/chat/completions", data=json.dumps(body).encode("utf-8"),
                                 headers={"Authorization": "Bearer " + key, "Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=120) as r:
            resp = json.load(r)
    except urllib.error.HTTPError as e:
        raise RuntimeError(f"OpenAI {e.code}: {e.read().decode('utf-8', 'replace')[:300]}")
    u = resp.get("usage") or {}
    add_usage(ctx, plugin, "OpenAI", model, {"input_tokens": u.get("prompt_tokens", 0),
                                             "output_tokens": u.get("completion_tokens", 0)})
    return resp["choices"][0]["message"]["content"].strip()


def improve_slug(ctx, text):
    out = openai_text(ctx, "You name video projects. Translate the user's text to English if needed and turn it into a "
                           "short, clear slug of 2-5 English words in lower case joined by underscores. "
                           "Answer with the slug only.", text, "ImproveSlug")
    return slugify(out) or slugify(text)


LANG_NAMES = {"Ru": "Russian", "En": "English", "Vn": "Vietnamese"}

YOUTUBE_TITLE_PROMPT = (
    "You write titles for YouTube Shorts (vertical videos under 60 s). From the author's idea and the context, write "
    "5 different title variants in {language} that state the main idea of the video as strongly as possible for "
    "YouTube.\nRules:\n"
    "- the main idea / the key word goes first; the viewer understands the topic from the first 3-4 words;\n"
    "- 40-60 characters, never more than 70; one sentence, no quotes around it;\n"
    "- concrete and emotional: a hook, a question or a contrast that makes people want the answer, but true to the "
    "content - no lies and no promises the video does not keep;\n"
    "- words people search for on this topic, natural spoken {language}, no transliteration;\n"
    "- no hashtags, no emoji, no ALL CAPS words, no '#shorts';\n"
    "- sentence case.\n"
    "Answer with JSON only: {{\"titles\": [\"...\", \"...\", \"...\", \"...\", \"...\"]}}, the best variant first.")


def youtube_titles(ctx, lang, idea, context_text=""):
    """5 YouTube-optimized title variants (best first) for the language Ru / En / Vn."""
    language = LANG_NAMES.get(lang, "Russian")
    user = "Author's idea / current title:\n" + (idea or "-") + ("\n\nContext:\n" + context_text if context_text else "")
    out = openai_text(ctx, YOUTUBE_TITLE_PROMPT.format(language=language), user, "YoutubeTitle")
    m = re.search(r"\{.*\}", out, re.S)
    try:
        titles = json.loads(m.group(0))["titles"] if m else []
    except (ValueError, KeyError, TypeError):
        titles = []
    if not titles:  # plain lines as a fallback
        titles = [l.strip(" -•\"'0123456789.") for l in out.splitlines() if l.strip()]
    return [t.strip().strip('"«»') for t in titles if t and t.strip()][:5]


def choose_from(parent, title, options):
    """Modal list of options; returns the chosen text or None. Double-click or OK picks."""
    import tkinter as tk
    from tkinter import ttk
    top = tk.Toplevel(parent)
    top.title(title)
    top.transient(parent)
    result = {}
    lb = tk.Listbox(top, width=80, height=max(3, len(options)), font=("Segoe UI", 11), activestyle="dotbox")
    for o in options:
        lb.insert("end", "%s   (%d)" % (o, len(o)))
    lb.selection_set(0)
    lb.pack(fill="both", expand=True, padx=8, pady=8)

    def pick(*_):
        sel = lb.curselection()
        if sel:
            result["v"] = options[sel[0]]
        top.destroy()

    b = ttk.Frame(top)
    b.pack(fill="x", padx=8, pady=(0, 8))
    ttk.Button(b, text="Cancel", command=top.destroy).pack(side="right", padx=(6, 0))
    ttk.Button(b, text="Use this title", command=pick).pack(side="right")
    lb.bind("<Double-Button-1>", pick)
    lb.bind("<Return>", pick)
    top.bind("<Escape>", lambda e: top.destroy())
    bring_to_front(top)
    lb.focus_set()
    top.grab_set()
    parent.wait_window(top)
    return result.get("v")


# ---------------------------------------------------------------- tools

def find_ffmpeg(name="ffmpeg"):
    exe = name + (".exe" if IS_WIN else "")
    found = glob.glob(os.path.join(os.environ.get("LOCALAPPDATA", ""), "Microsoft", "WinGet", "Packages",
                                   "Gyan.FFmpeg*", "*", "bin", exe)) if IS_WIN else []
    for p in (shutil.which(name), r"C:\ffmpeg\bin\\" + exe if IS_WIN else "/opt/homebrew/bin/" + name,
              "/usr/local/bin/" + name, *found):
        if p and os.path.isfile(p):
            return p
    return None


NO_WINDOW = 0x08000000 if IS_WIN else 0


def run_hidden(args, **kw):
    import subprocess
    return subprocess.run(args, creationflags=NO_WINDOW, **kw)
