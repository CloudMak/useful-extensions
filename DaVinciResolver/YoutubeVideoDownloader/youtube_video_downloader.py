# YoutubeVideoDownloader (PipelineService module). Window: YouTube link + quality -> downloads with yt-dlp into the
# Source folder (Channel_<name>\Sources\S001_<slug>\), remembers the link and the author (channel) in
# _Settings\Downloads.json (CreateNewEpisode puts them into the Cutlist and the description), and answers the Lua
# script with the file path; Lua imports it and adds it to the Source track.
# A video that was already downloaded (same YouTube id in any Downloads.json of any channel, file still on disk) is
# not downloaded again: the existing file is reused from where it lies, so its Cutlist origin stays in one place.
# Source files are read-only for the pipeline: never re-encoded, replaced, renamed or deleted (a non-H.264 video
# is only reported); H.264 is chosen at download time instead.
import glob, os, re, threading
import tkinter as tk
from tkinter import messagebox, ttk

import pipeline_core as core

PREFIXES = ["YTDL"]
TITLE = "YoutubeVideoDownloader"
QUALITIES = {"Best": None, "1080p": 1080, "720p": 720, "480p": 480}


def target_dir(ctx):
    if ctx.get("folder") and ctx.get("kind") in ("Source", "Episode"):
        return ctx["folder"]
    return core.legacy_project_dir(ctx.get("project") or "Untitled")


ID_RE = re.compile(r"(?:v=|youtu\.be/|/shorts/|/embed/|/live/|/v/)([A-Za-z0-9_-]{11})")


def video_id(url):
    """YouTube video id from the link; yt-dlp is asked only for unusual links."""
    m = ID_RE.search(url)
    if m:
        return m.group(1)
    try:
        import yt_dlp
        with yt_dlp.YoutubeDL({"quiet": True, "no_warnings": True, "noplaylist": True}) as ydl:
            return ydl.extract_info(url, download=False, process=False).get("id") or ""
    except Exception:
        return ""


def find_downloaded(vid):
    """(path, info) of a finished download of this video in any Downloads.json under ChannelsProjectsRoot."""
    if not vid:
        return None, None
    pattern = os.path.join(core.channels_root(), "**", "_Settings", "Downloads.json")
    for store in glob.glob(pattern, recursive=True):
        folder = os.path.dirname(os.path.dirname(store))
        for name, info in core.read_json(store).items():
            same = info.get("Id") == vid or vid in (info.get("Url") or "")
            path = os.path.join(folder, name)
            if same and os.path.isfile(path) and os.path.getsize(path) > 0:
                return path, info
    return None, None


def video_codec(path):
    probe = core.find_ffmpeg("ffprobe")
    if not probe:
        return ""
    r = core.run_hidden([probe, "-v", "error", "-select_streams", "v:0", "-show_entries", "stream=codec_name",
                         "-of", "csv=p=0", path], capture_output=True, text=True, encoding="utf-8")
    return (r.stdout or "").strip()


def codec_warning(path):
    """Source files are never re-encoded, replaced or deleted (rule of the pipeline): a non-H.264 file is only reported."""
    codec = video_codec(path)
    if codec and codec != "h264":
        return ("The video is %s, not H.264. The free Resolve may fail to render it "
                "(\"Error decoding full resolution media\"). The file was left as it is." % codec.upper())
    return ""


def download(url, height, folder, progress):
    import yt_dlp
    ffmpeg = core.find_ffmpeg()
    # H.264 (avc1) first: Resolve decodes it everywhere; VP9 / AV1 only when the video has no H.264 stream.
    h = "[height<=%d]" % height if height else ""
    fmt = f"bv*[vcodec^=avc1]{h}+ba[ext=m4a]/b[vcodec^=avc1]{h}/bv*{h}+ba/b{h}"

    def hook(d):
        if d.get("status") == "downloading":
            # Sizes can be floats (total_bytes_estimate of fragmented downloads).
            done = int(d.get("downloaded_bytes") or 0)
            total = int(d.get("total_bytes") or d.get("total_bytes_estimate") or 0)
            progress("Downloading %d / %d MB" % (done >> 20, total >> 20) if total else "Downloading...")
        elif d.get("status") == "finished":
            progress("Merging...")

    opts = {"format": fmt, "outtmpl": os.path.join(folder, "%(title).80s [%(id)s].%(ext)s"), "merge_output_format": "mp4",
            "noplaylist": True, "quiet": True, "no_warnings": True, "progress_hooks": [hook], "windowsfilenames": True}
    if ffmpeg:
        opts["ffmpeg_location"] = os.path.dirname(ffmpeg)
    with yt_dlp.YoutubeDL(opts) as ydl:
        info = ydl.extract_info(url, download=True)
    path = (info.get("requested_downloads") or [{}])[0].get("filepath") or ydl.prepare_filename(info)
    if not os.path.isfile(path):
        base = os.path.splitext(path)[0] + ".mp4"
        path = base if os.path.isfile(base) else path
    return path, info


class DownloadWindow(tk.Toplevel):
    def __init__(self, svc, req_id, project, timeline):
        super().__init__(svc.root)
        self.svc, self.req_id, self.answered = svc, req_id, False
        self.ctx = core.context(project, timeline)
        self.folder = target_dir(self.ctx)
        self.title("YoutubeVideoDownloader")
        self.protocol("WM_DELETE_WINDOW", self.cancel)
        frm = ttk.Frame(self, padding=12)
        frm.pack(fill="both", expand=True)
        frm.columnconfigure(1, weight=1)
        ttk.Label(frm, text="YouTube link").grid(row=0, column=0, sticky="w", pady=4)
        self.url = tk.StringVar()
        e = ttk.Entry(frm, textvariable=self.url, width=60)
        e.grid(row=0, column=1, sticky="ew", pady=4)
        ttk.Label(frm, text="Quality").grid(row=1, column=0, sticky="w", pady=4)
        self.quality = tk.StringVar(value="1080p")
        ttk.Combobox(frm, textvariable=self.quality, values=list(QUALITIES), state="readonly", width=10).grid(
            row=1, column=1, sticky="w", pady=4)
        is_source = self.ctx.get("kind") == "Source"
        note = "" if is_source else ("\nThis project is not a Source project: CreateNewEpisode can't use it. "
                                     "Create one with CreateNewSource (from the Template project) first.")
        ttk.Label(frm, text="Saves to " + self.folder + note, foreground="#666" if is_source else "#a00",
                  justify="left").grid(row=2, column=0, columnspan=2, sticky="w")
        self.status = ttk.Label(frm, foreground="#666")
        self.status.grid(row=3, column=0, columnspan=2, sticky="w", pady=(6, 0))
        btns = ttk.Frame(frm)
        btns.grid(row=4, column=0, columnspan=2, sticky="e", pady=(8, 0))
        ttk.Button(btns, text="Cancel", command=self.cancel).pack(side="right", padx=(6, 0))
        self.go = ttk.Button(btns, text="OK", command=self.ok)
        self.go.pack(side="right")
        self.bind("<Return>", lambda ev: self.ok())
        self.bind("<Escape>", lambda ev: self.cancel())
        core.bring_to_front(self)
        e.focus_set()

    def ok(self):
        url = self.url.get().strip()
        if not url.startswith("http"):
            return messagebox.showerror(TITLE, "Paste a YouTube link.", parent=self)
        try:
            import yt_dlp  # noqa: F401
        except ImportError:
            return messagebox.showerror(TITLE, "yt-dlp is not installed: run install.ps1 again "
                                               "(or: python -m pip install yt-dlp).", parent=self)
        self.go.state(["disabled"])
        os.makedirs(self.folder, exist_ok=True)
        height = QUALITIES.get(self.quality.get())
        res = {}

        def work():
            try:
                self.svc.later(self.status.config, {"text": "Checking earlier downloads..."})
                path, info = find_downloaded(video_id(url))
                if path:
                    res["path"], res["reused"] = path, info
                    return
                res["path"], res["info"] = download(url, height, self.folder,
                                                    lambda t: self.svc.later(self.status.config, {"text": t}))
            except Exception as e:
                core.log_error("download " + url)
                res["error"] = str(e)

        def wait():
            if not res:
                return self.after(300, wait)
            if "error" in res:
                self.go.state(["!disabled"])
                self.status.config(text="")
                return messagebox.showerror(TITLE, res["error"][:800], parent=self)
            if "reused" in res:  # already downloaded: no second copy, the existing file goes on the timeline
                core.log("YTDL reuse " + res["path"])
                warn = codec_warning(res["path"])
                messagebox.showinfo(TITLE, "This video was downloaded before - the existing file is used:\n"
                                    + res["path"] + ("\n\n" + warn if warn else ""), parent=self)
                self.answered = True
                core.answer(self.req_id, {"p": res["path"]})
                return self.destroy()
            info, path = res["info"], res["path"]
            store = core.downloads_file(os.path.dirname(path))
            data = core.read_json(store)
            data[os.path.basename(path)] = {"Url": info.get("webpage_url") or url, "Author": info.get("channel") or
                                            info.get("uploader") or "", "Title": info.get("title") or "",
                                            "Id": info.get("id") or "", "Quality": self.quality.get()}
            core.write_json(store, data)
            warn = codec_warning(path)
            if warn:
                messagebox.showwarning(TITLE, warn, parent=self)
            self.answered = True
            core.answer(self.req_id, {"p": path})
            self.destroy()

        threading.Thread(target=work, daemon=True).start()
        wait()

    def cancel(self):
        if not self.answered:
            self.answered = True
            core.answer(self.req_id)
        self.destroy()


def handle(svc, kind, parts):
    # YTDL_REQ id project timeline
    if kind == "YTDL_REQ":
        DownloadWindow(svc, parts[1], parts[2] if len(parts) > 2 else "", parts[3] if len(parts) > 3 else "")

