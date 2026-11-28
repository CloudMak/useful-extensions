# SmmPublisher for DaVinci Resolve - background helper.
# The free Resolve runs only Lua scripts from the menu, and its Lua has no file I/O, processes, HTTP or UI.
# "SmmPublisher.lua" writes PUBLISH_REQ into Resolve's log (printerr); this helper tails the log, shows the publish
# form (smm_publisher.py form) and answers with marker WAVs in the queue whose names carry the percent-encoded
# render folder and file name. Lua renders, then logs PUBLISH_DONE <video> (or PUBLISH_FAIL <error>); the helper
# grabs the first frame as the thumbnail and starts the uploader (smm_publisher.py upload, progress window).
import ctypes, datetime, glob, json, os, re, shutil, subprocess, sys, threading, time, traceback, wave

HERE = os.path.dirname(os.path.abspath(__file__))
PUBLISHER = os.path.join(HERE, "smm_publisher.py")
HOME = os.environ.get("USERPROFILE", os.path.expanduser("~"))
# Under Documents: Resolve's MediaStorage can't list AppData.
APP_DIR = os.path.join(HOME, "Documents", "SmmPublisher")
QUEUE = os.path.join(APP_DIR, "queue")
PENDING = os.path.join(APP_DIR, "pending")
LOG = os.path.join(APP_DIR, "service.log")
DATA_DIR = APP_DIR  # config.json, client_secret.json, channels\, projects\
RESOLVE_LOG = os.path.join(os.environ.get("APPDATA", ""), "Blackmagic Design", "DaVinci Resolve", "Support", "logs", "ResolveDebug.txt")
CHUNK = 150
MAX_THUMB_BYTES = 2 * 1024 * 1024
NO_WINDOW = 0x08000000
DETACHED = 0x00000008 | 0x00000200  # DETACHED_PROCESS | NEW_PROCESS_GROUP


def log(text):
    try:
        os.makedirs(APP_DIR, exist_ok=True)
        if os.path.exists(LOG) and os.path.getsize(LOG) > 512 * 1024:
            os.replace(LOG, LOG + ".old")
        with open(LOG, "a", encoding="utf-8") as f:
            f.write(f"{datetime.datetime.now():%Y-%m-%d %H:%M:%S} {text}\n")
    except Exception:
        pass


def message(text):
    threading.Thread(target=lambda: ctypes.windll.user32.MessageBoxW(0, text, "SmmPublisher", 0x40 | 0x40000),
                     daemon=True).start()


def safe_name(name):
    return re.sub(r'[\\/:*?"<>|]+', "_", name).strip(" .") or "video"


def load_config():
    try:
        with open(os.path.join(DATA_DIR, "config.json"), encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return {}


def pythonw():
    exe = os.path.join(os.path.dirname(sys.executable), "pythonw.exe")
    return exe if os.path.isfile(exe) else sys.executable


def find_ffmpeg(config):
    found = glob.glob(os.path.join(os.environ.get("LOCALAPPDATA", ""), "Microsoft", "WinGet", "Packages",
                                   "Gyan.FFmpeg*", "*", "bin", "ffmpeg.exe"))
    for p in (config.get("ffmpeg"), shutil.which("ffmpeg"), r"C:\ffmpeg\bin\ffmpeg.exe", *found):
        if p and os.path.isfile(p):
            return p
    return None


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


def answer(req_id, values=None):
    if values:
        for kind, value in values.items():
            enc = encode(value)
            for n in range(0, len(enc), CHUNK):
                write_marker(f"res_{req_id}_{kind}{n // CHUNK:04d}_{enc[n:n + CHUNK]}.wav")
        write_marker(f"res_{req_id}_end.wav")
    else:
        write_marker(f"res_{req_id}_cancel.wav")


def handle_request(req_id, project, timeline, cover_title):
    try:
        cfg = load_config()
        base = safe_name(timeline)
        work = os.path.join(cfg.get("output_dir") or os.path.join(HOME, "Videos", "Projects"), safe_name(project))
        os.makedirs(work, exist_ok=True)
        form_in = os.path.join(work, base + ".form.json")
        form_out = os.path.join(work, base + ".publish.json")
        with open(form_in, "w", encoding="utf-8") as f:
            json.dump({"project": project, "timeline": timeline, "cover_title": cover_title}, f, ensure_ascii=False)
        if os.path.exists(form_out):
            os.remove(form_out)
        r = subprocess.run([pythonw(), PUBLISHER, "form", form_in, form_out],
                           capture_output=True, text=True, creationflags=NO_WINDOW)
        if r.returncode != 0:
            log("form error\n" + (r.stderr or r.stdout))
            message("SmmPublisher form error:\n" + (r.stderr or r.stdout)[-1500:])
        if r.returncode != 0 or not os.path.isfile(form_out):
            return answer(req_id)
        target = os.path.join(work, base + ".mp4")
        if os.path.exists(target):
            os.remove(target)
        os.makedirs(PENDING, exist_ok=True)
        with open(os.path.join(PENDING, req_id + ".json"), "w", encoding="utf-8") as f:
            json.dump({"form_out": form_out, "job": os.path.join(work, base + ".job.json")}, f, ensure_ascii=False)
        answer(req_id, {"d": work, "b": base})
    except Exception:
        log("request " + traceback.format_exc())
        answer(req_id)
        message("Publish error - see " + LOG)


def extract_thumbnail(video, ffmpeg):
    """First frame of the rendered video as JPEG under YouTube's 2 MB limit."""
    if not ffmpeg:
        return None
    thumb = os.path.splitext(video)[0] + "_cover.jpg"
    for q in (2, 5, 9):
        subprocess.run([ffmpeg, "-y", "-v", "error", "-i", video, "-frames:v", "1",
                        "-vf", "scale=1280:-2", "-q:v", str(q), thumb], creationflags=NO_WINDOW)
        if os.path.isfile(thumb) and os.path.getsize(thumb) <= MAX_THUMB_BYTES:
            return thumb
    return None


def has_video_stream(video, ffmpeg):
    probe = os.path.join(os.path.dirname(ffmpeg), "ffprobe.exe")
    if not os.path.isfile(probe):
        return True  # can't check
    r = subprocess.run([probe, "-v", "error", "-select_streams", "v", "-show_entries", "stream=codec_type",
                        "-of", "csv=p=0", video], capture_output=True, text=True, creationflags=NO_WINDOW)
    return "video" in r.stdout


def handle_done(req_id, video):
    try:
        pending = os.path.join(PENDING, req_id + ".json")
        with open(pending, encoding="utf-8") as f:
            p = json.load(f)
        os.remove(pending)
        with open(p["form_out"], encoding="utf-8") as f:
            job = json.load(f)
        ffmpeg = find_ffmpeg(load_config())
        if ffmpeg and not has_video_stream(video, ffmpeg):
            log("no video stream in " + video)
            message("The render has no picture (audio only), nothing was uploaded.\n\n"
                    "Check Deliver > Video > Export Video in Resolve and run SmmPublisher again.\n" + video)
            return
        job["video"] = video
        job["thumbnail"] = extract_thumbnail(video, ffmpeg)
        if not job["thumbnail"]:
            log("no thumbnail (ffmpeg not found?) for " + video)
        with open(p["job"], "w", encoding="utf-8") as f:
            json.dump(job, f, ensure_ascii=False, indent=2)
        subprocess.Popen([pythonw(), PUBLISHER, "upload", p["job"]], creationflags=DETACHED, close_fds=True)
    except Exception:
        log("done " + traceback.format_exc())
        message("Publish error - see " + LOG)


def decode_line(raw):
    try:
        return raw.decode("utf-8")
    except UnicodeDecodeError:
        return raw.decode("cp1251", "replace")


class Service:
    def __init__(self):
        os.makedirs(QUEUE, exist_ok=True)
        self.seen = set()
        self.pos = os.path.getsize(RESOLVE_LOG) if os.path.exists(RESOLVE_LOG) else 0
        self.buf = b""
        self.last_cleanup = 0

    def new_lines(self):
        if not os.path.exists(RESOLVE_LOG):
            return []
        size = os.path.getsize(RESOLVE_LOG)
        if size < self.pos:  # log rotated on Resolve restart
            self.pos, self.buf = 0, b""
        if size == self.pos:
            return []
        with open(RESOLVE_LOG, "rb") as f:
            f.seek(self.pos)
            data = f.read(size - self.pos)
        self.pos = size
        chunks = (self.buf + data).split(b"\n")
        self.buf = chunks.pop()
        return [decode_line(c).strip("\r") for c in chunks if b"PUBLISH_" in c]

    def step(self):
        for line in self.new_lines():
            parts = line.split("\t")
            kind = parts[0]
            if kind == "PUBLISH_REQ" and len(parts) >= 4 and parts[1] not in self.seen:
                self.seen.add(parts[1])
                write_marker(f"ack_{parts[1]}.wav")
                args = (parts[1], parts[2] or "Untitled Project", parts[3] or "Timeline", parts[4] if len(parts) > 4 else "")
                threading.Thread(target=handle_request, args=args, daemon=True).start()
            elif kind == "PUBLISH_DONE" and len(parts) >= 3 and ("d" + parts[1]) not in self.seen:
                self.seen.add("d" + parts[1])
                threading.Thread(target=handle_done, args=(parts[1], parts[2]), daemon=True).start()
            elif kind == "PUBLISH_FAIL" and len(parts) >= 2 and ("d" + parts[1]) not in self.seen:
                self.seen.add("d" + parts[1])
                log("render failed: " + " ".join(parts[2:]))
                message("Render failed:\n" + " ".join(parts[2:]))
            elif kind == "PUBLISH_MSG" and len(parts) >= 2:
                message("\n".join(parts[1:]))
        if time.time() - self.last_cleanup > 30:
            self.last_cleanup = time.time()
            for path in glob.glob(os.path.join(QUEUE, "*")):
                try:
                    if time.time() - os.path.getmtime(path) > 120:
                        os.remove(path)
                except OSError:
                    pass

    def run(self):
        while True:
            try:
                self.step()
            except Exception:
                log("poll " + traceback.format_exc())
            time.sleep(0.3)


def single_instance():
    ctypes.windll.kernel32.CreateMutexW(None, False, "SmmPublisherService")
    return ctypes.windll.kernel32.GetLastError() != 183  # ERROR_ALREADY_EXISTS


if __name__ == "__main__":
    if single_instance():
        log(f"started pid {os.getpid()}")
        Service().run()
