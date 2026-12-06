"""SmmPublisher - launcher for DaVinci Resolve Studio (runs Python scripts; the free Resolve uses SmmPublisher.lua).

Runs inside Resolve (Workspace > Scripts > SmmPublisher):
1. reads the cover title (marker saved by the Cover plugin, or the Text+ on the first frame),
2. shows the publish form (title, description, tags, playlist, privacy, ...),
3. renders the current timeline to MP4,
4. grabs the first frame as the YouTube thumbnail,
5. starts the background uploader (progress window) and returns control to Resolve.
"""
import json
import os
import re
import shutil
import subprocess
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
PUBLISHER = os.path.join(HERE, "smm_publisher.py")
DATA_DIR = os.path.join(os.environ.get("USERPROFILE") or os.path.expanduser("~"), "Documents", "DaVinci", "Plugins", "SmmPublisher")
COVER_MARKER = "yt-cover-title"
MAX_THUMB_BYTES = 2 * 1024 * 1024
NO_WINDOW = 0x08000000 if os.name == "nt" else 0
DETACHED = (0x00000008 | 0x00000200) if os.name == "nt" else 0  # DETACHED_PROCESS | NEW_PROCESS_GROUP


def get_resolve():
    g = globals()
    if g.get("resolve"):
        return g["resolve"]
    if g.get("app"):
        return g["app"].GetResolve()
    import DaVinciResolveScript as dvr  # external scripting fallback
    return dvr.scriptapp("Resolve")


def safe_name(name):
    return re.sub(r'[\\/:*?"<>|]+', "_", name).strip(" .") or "video"


def load_config():
    path = os.path.join(DATA_DIR, "config.json")
    if os.path.isfile(path):
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    return {}


def find_pythonw():
    for base in (sys.exec_prefix, getattr(sys, "base_exec_prefix", ""), os.path.dirname(sys.executable)):
        for exe in ("pythonw.exe", "python.exe", "python3"):
            p = os.path.join(base, exe)
            if base and os.path.isfile(p):
                return p
    for exe in ("pythonw", "python", "python3"):
        p = shutil.which(exe)
        if p:
            return p
    raise RuntimeError("Python not found. Install Python 3 from python.org (with tcl/tk).")


def find_ffmpeg(config):
    for p in (config.get("ffmpeg"), shutil.which("ffmpeg"), r"C:\ffmpeg\bin\ffmpeg.exe"):
        if p and os.path.isfile(p):
            return p
    return None


def read_cover_title(timeline):
    """Title saved by the Cover plugin (marker), else text of a Text+ on the first frame."""
    try:
        markers = timeline.GetMarkers() or {}
        for frame in sorted(markers):
            m = markers[frame]
            if m.get("customData") == COVER_MARKER and (m.get("note") or "").strip():
                return m["note"].strip()
    except Exception:
        pass

    start = timeline.GetStartFrame()
    for track in range(timeline.GetTrackCount("video"), 0, -1):  # top track first
        for item in timeline.GetItemListInTrack("video", track) or []:
            if item.GetStart() > start or item.GetEnd() <= start:
                continue
            try:
                for i in range(1, (item.GetFusionCompCount() or 0) + 1):
                    comp = item.GetFusionCompByIndex(i)
                    for tool in (comp.GetToolList(False, "TextPlus") or {}).values():
                        text = tool.GetInput("StyledText")
                        if text and str(text).strip():
                            return " ".join(str(text).split())
            except Exception:
                continue
    return ""


def render(resolve, project, out_dir, base):
    prev_page = resolve.GetCurrentPage()
    resolve.OpenPage("deliver")
    target = os.path.join(out_dir, base + ".mp4")
    if os.path.exists(target):
        os.remove(target)

    if not project.SetCurrentRenderFormatAndCodec("mp4", "H264"):
        raise RuntimeError("Can't set MP4 / H.264 render format.")
    project.SetCurrentRenderMode(1)  # single clip
    project.SetRenderSettings({
        "SelectAllFrames": True,
        "TargetDir": out_dir,
        "CustomName": base,
        "ExportVideo": True,
        "ExportAudio": True,
    })
    job = project.AddRenderJob()
    if not job:
        raise RuntimeError("Can't add render job.")

    out = target
    try:
        if not project.StartRendering(job):
            raise RuntimeError("Can't start rendering.")
        time.sleep(1)
        last = -1
        while project.IsRenderingInProgress():
            pct = (project.GetRenderJobStatus(job) or {}).get("CompletionPercentage", 0)
            if pct != last:
                print("SmmPublisher: rendering %s%%" % pct)
                last = pct
            time.sleep(1)
        status = project.GetRenderJobStatus(job) or {}
        if status.get("JobStatus") != "Complete":
            raise RuntimeError("Render failed: %s" % status)
        for j in project.GetRenderJobList() or []:
            if j.get("JobId") == job and j.get("OutputFilename"):
                out = os.path.join(j["TargetDir"], j["OutputFilename"])
    finally:
        project.DeleteRenderJob(job)
        if prev_page:
            resolve.OpenPage(prev_page)

    if not os.path.isfile(out):
        raise RuntimeError("Rendered file not found: " + out)
    return out


def extract_thumbnail(video, ffmpeg, project, timeline):
    """First frame of the rendered video as JPEG under YouTube's 2 MB limit."""
    thumb = os.path.splitext(video)[0] + "_cover.jpg"
    if ffmpeg:
        for q in (2, 5, 9):
            subprocess.run([ffmpeg, "-y", "-v", "error", "-i", video, "-frames:v", "1",
                            "-vf", "scale=1280:-2", "-q:v", str(q), thumb], creationflags=NO_WINDOW)
            if os.path.isfile(thumb) and os.path.getsize(thumb) <= MAX_THUMB_BYTES:
                return thumb
        return None
    try:  # no ffmpeg: export the first timeline frame from Resolve
        timeline.SetCurrentTimecode(timeline.GetStartTimecode())
        if project.ExportCurrentFrameAsStill(thumb) and os.path.getsize(thumb) <= MAX_THUMB_BYTES:
            return thumb
    except Exception:
        pass
    return None


def main():
    resolve = get_resolve()
    project = resolve.GetProjectManager().GetCurrentProject()
    timeline = project.GetCurrentTimeline() if project else None
    if not timeline:
        print("SmmPublisher: open a timeline first.")
        return

    config = load_config()
    project_name = project.GetName()
    base = safe_name(timeline.GetName())
    work = os.path.join(config.get("output_dir") or os.path.join(HERE, "Projects"), safe_name(project_name))
    os.makedirs(work, exist_ok=True)
    form_in = os.path.join(work, base + ".form.json")
    form_out = os.path.join(work, base + ".publish.json")
    job_path = os.path.join(work, base + ".job.json")

    with open(form_in, "w", encoding="utf-8") as f:
        json.dump({"project": project_name, "timeline": timeline.GetName(),
                   "cover_title": read_cover_title(timeline)}, f, ensure_ascii=False)
    if os.path.exists(form_out):
        os.remove(form_out)

    py = find_pythonw()
    r = subprocess.run([py, PUBLISHER, "form", form_in, form_out],
                       capture_output=True, text=True, creationflags=NO_WINDOW)
    if r.returncode != 0:
        print("SmmPublisher: form error\n" + (r.stderr or r.stdout))
        return
    if not os.path.isfile(form_out):
        print("SmmPublisher: cancelled.")
        return
    with open(form_out, encoding="utf-8") as f:
        job = json.load(f)

    print("SmmPublisher: rendering '%s'..." % timeline.GetName())
    job["video"] = render(resolve, project, work, base)
    job["thumbnail"] = extract_thumbnail(job["video"], find_ffmpeg(config), project, timeline)
    with open(job_path, "w", encoding="utf-8") as f:
        json.dump(job, f, ensure_ascii=False, indent=2)

    subprocess.Popen([py, PUBLISHER, "upload", job_path], creationflags=DETACHED, close_fds=True)
    print("SmmPublisher: upload started - see the progress window.")


main()
