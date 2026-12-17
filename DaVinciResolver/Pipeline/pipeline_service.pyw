# PipelineService - the one background helper of all DaVinci Resolve pipeline plugins.
# The free Resolve's Lua has no file I/O, processes, HTTP or UI, so every plugin's Lua script writes a
# "<PREFIX>_REQ\t<id>\t..." line into Resolve's log (printerr). This service tails the log once, acks the request,
# and hands the line to the plugin module that owns the prefix (Plugins\<Name>\<module>.py). Plugins answer with
# marker files in the shared queue (pipeline_core.answer). One Tk root serves every plugin window.
import ctypes, glob, importlib.util, os, sys, threading, time, traceback

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import pipeline_core as core  # noqa: E402

import tkinter as tk  # noqa: E402
from tkinter import messagebox  # noqa: E402

# Plugin folder -> module file (without .py). Order does not matter.
PLUGIN_MODULES = {
    "CreateNewChannel": "create_new_channel",
    "CreateNewSource": "create_new_source",
    "CreateNewEpisode": "create_new_episode",
    "YoutubeVideoDownloader": "youtube_video_downloader",
    "FishVoiceover": "fish_voiceover",
    "AiVideoReconstructor": "aivr_plugin",
    "AutoSubtitles": "auto_subtitles",
    "YoutubeCover": "youtube_cover",
    "SmmPublisher": "smm_publisher_plugin",
    "VideoFiller": "video_filler",
    "TextFiller": "text_filler",
    "ProjectMigration": "project_migration",
    "LegacyImport": "legacy_import",
    "ClipDubber": "clip_dubber",
    "VideoLocalizer": "video_localizer",
    "ChannelManager": "channel_manager",
    "CornerBlur": "corner_blur",
}


def load_plugins():
    handlers = {}  # prefix -> module
    for folder, name in PLUGIN_MODULES.items():
        path = os.path.join(core.Paths.PLUGINS, folder, name + ".py")
        if not os.path.isfile(path):
            continue
        try:
            plugin_dir = os.path.dirname(path)
            if plugin_dir not in sys.path:
                sys.path.insert(0, plugin_dir)
            spec = importlib.util.spec_from_file_location(name, path)
            mod = importlib.util.module_from_spec(spec)
            sys.modules[name] = mod
            spec.loader.exec_module(mod)
            for prefix in getattr(mod, "PREFIXES", []):
                handlers[prefix] = mod
        except Exception:
            core.log_error("load plugin " + folder)
    return handlers


def decode_line(raw):
    try:
        return raw.decode("utf-8")
    except UnicodeDecodeError:
        return raw.decode("cp1251", "replace")


class Service:
    def __init__(self):
        os.makedirs(core.QUEUE, exist_ok=True)
        self.root = tk.Tk()
        self.root.withdraw()
        core.install_clipboard_support(self.root)
        core.migrate_all()  # old ChannelSettings / SourceOrEpisodeSettings / Publish / ProjectIndex -> ChannelMetadata
        self.handlers = load_plugins()
        self.tags = tuple(p.encode() + b"_" for p in self.handlers)
        self.seen = set()
        log_path = core.Paths.resolve_log()
        self.pos = os.path.getsize(log_path) if os.path.exists(log_path) else 0
        self.buf = b""
        core.log("plugins: " + ", ".join(sorted(self.handlers)))
        self.root.after(200, self.poll)
        self.root.after(1000, self.cleanup)

    def new_lines(self):
        path = core.Paths.resolve_log()
        if not os.path.exists(path):
            return []
        size = os.path.getsize(path)
        if size < self.pos:  # log rotated on Resolve restart
            self.pos, self.buf = 0, b""
        if size == self.pos:
            return []
        with open(path, "rb") as f:
            f.seek(self.pos)
            data = f.read(size - self.pos)
        self.pos = size
        chunks = (self.buf + data).split(b"\n")
        self.buf = chunks.pop()
        return [decode_line(c).strip("\r") for c in chunks if any(t in c for t in self.tags)]

    def poll(self):
        try:
            for line in self.new_lines():
                parts = line.split("\t")
                head = parts[0].strip()
                # Resolve may prefix log lines; the tag is the last whitespace-separated word of the first field.
                head = head.split()[-1] if head.split() else head
                prefix, _, kind = head.rpartition("_")
                mod = self.handlers.get(prefix)
                if not mod:
                    continue
                parts[0] = head
                if kind in ("MSG", "INFO"):  # <PREFIX>_MSG = error box, <PREFIX>_INFO = information box
                    self.show_message(getattr(mod, "TITLE", prefix), "\n".join(parts[1:]), error=kind == "MSG")
                    continue
                key = head + ":" + (parts[1] if len(parts) > 1 else "")
                if key in self.seen:
                    continue
                self.seen.add(key)
                if kind == "REQ" and len(parts) > 1:
                    core.ack(parts[1])
                try:
                    mod.handle(self, head, parts)
                except Exception:
                    core.log_error("handle " + head)
                    if kind == "REQ" and len(parts) > 1:
                        core.answer(parts[1])
                    self.show_message(getattr(mod, "TITLE", prefix), "Error - see " + core.LOG)
        except Exception:
            core.log_error("poll")
        self.root.after(200, self.poll)

    def cleanup(self):
        try:
            for path in glob.glob(os.path.join(core.QUEUE, "*")):
                if time.time() - os.path.getmtime(path) > 120:
                    os.remove(path)
        except Exception:
            pass
        self.root.after(30000, self.cleanup)

    def show_message(self, title, text, error=True):
        top = tk.Toplevel(self.root)
        top.withdraw()
        core.bring_to_front(top)
        top.withdraw()
        (messagebox.showerror if error else messagebox.showinfo)(title, text, parent=top)
        top.destroy()

    def later(self, fn, *args):
        """Run fn on the Tk thread (for worker threads)."""
        self.root.after(0, lambda: fn(*args))

    def run(self):
        self.root.report_callback_exception = lambda *exc: core.log_error("Tk callback", exc)
        self.root.mainloop()


def single_instance():
    if core.IS_WIN:
        ctypes.windll.kernel32.CreateMutexW(None, False, "DaVinciPipelineService")
        return ctypes.windll.kernel32.GetLastError() != 183  # ERROR_ALREADY_EXISTS
    import fcntl
    global _LOCK
    _LOCK = open(os.path.join(core.Paths.SERVICE, ".lock"), "w")
    try:
        fcntl.flock(_LOCK, fcntl.LOCK_EX | fcntl.LOCK_NB)
        return True
    except OSError:
        return False


if __name__ == "__main__":
    if single_instance():
        core.log(f"started pid {os.getpid()}")
        while True:
            try:
                Service().run()
                break
            except Exception:
                core.log_error("crash, restarting")
                time.sleep(5)
