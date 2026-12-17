# VideoFiller - "Report" button: how the stock content of a timeline was picked.
# One HTML page per timeline in <episode>\VideoFillersPexels\report_<timeline>.html: for every stock fill the settings
# (source, orientation, style hint, association context), then every subtitle line -> its association (the search
# query) -> the photos / videos placed for it: a frame of each, the words actually searched, the item's tags, how many
# association words were found in them (0 = picked without a tag match), author and link.
# Fills made before the report existed have no subtitle lines stored: they are read from Subtitles\<timeline>.srt
# (the timeline is assumed to start at 01:00:00:00) and marked as approximate.
import html, os, re, sys

import pipeline_core as core
import pexels_filler as px


def tc(frame, fps):
    fps = fps or 25
    s = int(frame // fps)
    return "%02d:%02d:%02d:%02d" % (s // 3600, s // 60 % 60, s % 60, int(round(frame - s * fps)))


def srt_lines(ctx, timeline, fps, start, end):
    """Subtitle lines of [start, end) from the timeline's SRT (times relative to a 01:00:00:00 start)."""
    path = os.path.join(ctx.get("folder") or "", "Subtitles", core.safe_name(timeline) + ".srt")
    if not os.path.isfile(path):
        return []
    text = open(path, encoding="utf-8-sig").read()
    out, base = [], 3600 * fps
    for block in re.split(r"\n\s*\n", text.strip()):
        rows = block.strip().splitlines()
        m = re.match(r"(\d+):(\d+):(\d+)[,.](\d+)\s*-->\s*(\d+):(\d+):(\d+)[,.](\d+)", rows[1] if len(rows) > 1 else "")
        if not m:
            continue
        g = [int(x) for x in m.groups()]
        s = base + (g[0] * 3600 + g[1] * 60 + g[2] + g[3] / 1000) * fps
        e = base + (g[4] * 3600 + g[5] * 60 + g[6] + g[7] / 1000) * fps
        if e > start and s < end:
            out.append({"Start": int(s), "End": int(e), "Text": " ".join(rows[2:])})
    return out


def thumb(ctx, piece, fps):
    """A small frame of a placed piece (thumbs\\<file>.jpg next to the report); '' when ffmpeg can't make it."""
    base = px.folder(ctx)
    src = os.path.join(base, *piece["File"].split("/"))
    out = os.path.join(base, "thumbs", os.path.splitext(os.path.basename(src))[0] + ".jpg")
    if os.path.isfile(out):
        return "thumbs/" + os.path.basename(out)
    ffmpeg = core.find_ffmpeg()
    if not ffmpeg or not os.path.isfile(src):
        return ""
    os.makedirs(os.path.dirname(out), exist_ok=True)
    at = float(piece.get("Src") or 0) + min(0.5, piece.get("Frames", 0) / (2 * (fps or 25)))
    core.run_hidden([ffmpeg, "-y", "-v", "error", "-ss", "%.3f" % at, "-i", src, "-frames:v", "1",
                     "-vf", "scale=160:-2", out], capture_output=True)
    return "thumbs/" + os.path.basename(out) if os.path.isfile(out) else ""


CSS = """
body{font-family:Segoe UI,Arial,sans-serif;margin:24px;color:#222;background:#fafafa}
h1{font-size:20px}h2{font-size:16px;margin-top:32px}
.meta{color:#555;font-size:13px;margin:4px 0 12px}
table{border-collapse:collapse;width:100%;background:#fff}
td,th{border:1px solid #ddd;padding:6px 8px;vertical-align:top;font-size:13px;text-align:left}
th{background:#f0f0f0}
.line{width:26%}.q{width:14%;font-weight:600}
.piece{display:inline-block;width:180px;margin:0 8px 8px 0;vertical-align:top}
.piece img{width:160px;border-radius:4px;display:block;margin-bottom:4px}
.small{color:#666;font-size:12px;word-break:break-word}
.bad{color:#b00020;font-weight:600}.good{color:#0a7a2f;font-weight:600}
.note{background:#fff7d6;padding:8px 12px;border-radius:4px;font-size:13px}
"""


def make_report(ctx, timeline):
    """Writes the report of `timeline` and returns its path; None when the timeline has no stock fill."""
    m = px.load_manifest(ctx)
    fills = m["Fills"].get(timeline) or []
    if not fills:
        return None
    e = html.escape
    out = ["<!doctype html><html><head><meta charset='utf-8'><title>VideoFiller report - %s</title><style>%s</style>"
           "</head><body>" % (e(timeline), CSS),
           "<h1>VideoFiller: how the stock content of %s was picked</h1>" % e(timeline),
           "<div class='meta'>%s</div>" % e(ctx.get("project") or ""),
           "<div class='note'>Each subtitle line gets one association (an English search query) from the AI; the "
           "stock site is searched with it, results are ranked by how many association words are in their tags. "
           "<b>Match 0</b> = nothing better was found, the piece may not fit the line.</div>"]
    for n, f in enumerate(fills, 1):
        fps = f.get("Fps") or 25
        lines, approx = f.get("Lines"), False
        if not lines:
            lines, approx = srt_lines(ctx, timeline, fps, f["Start"], f["End"]), True
            for i, ln in enumerate(lines):
                ln["Query"] = (f.get("Queries") or [""] * len(lines))[i] if i < len(f.get("Queries") or []) else ""
        out.append("<h2>Fill %d: %s - %s (%.1f s)</h2>" % (n, tc(f["Start"], fps), tc(f["End"], fps),
                                                           (f["End"] - f["Start"]) / fps))
        meta = [("Source", px.PROVIDERS.get(f.get("Provider"), f.get("Provider") or "Pexels")),
                ("Orientation", f.get("Orientation") or "vertical"), ("Style hint", f.get("Style") or "-"),
                ("Association context", f.get("Context") or "-"),
                ("Associations", "per phrase" if f.get("Phrases") else "per subtitle line"),
                ("AI checks pictures", ("yes (%(calls)d checks, %(approved)d approved, %(rejected)d rejected)"
                                        % f.get("VisionStats", {"calls": 0, "approved": 0, "rejected": 0}))
                 if f.get("Vision") else "no"),
                ("AI spent on this fill", ("%(Calls)d call(s), %(InputTokens)d input + %(OutputTokens)d output tokens, "
                                           "%(Pictures)d picture(s) checked, $%(USD).4f" % f["Usage"]) if f.get("Usage")
                 else "not recorded (made before costs were counted)"),
                ("When nothing fits", {"previous": "previous phrase's association, then _Shared/Fillers"}.get(
                    f.get("FallbackMode"), "video from _Shared/Fillers")),
                ("Excluded tags", f.get("StopWords") or "-"),
                ("Dropped by excluded tags", "; ".join("%s: %s" % (x["Item"], x["Word"]) for x in f.get("Stopped", [])[:10]) or "-")]
        out.append("<div class='meta'>%s</div>" % " &nbsp;•&nbsp; ".join("<b>%s:</b> %s" % (k, e(str(v))) for k, v in meta))
        if approx:
            out.append("<div class='note'>Made before the report existed: subtitle lines are taken from the SRT and "
                       "matched to the associations by their order (approximate).</div>")
        out.append("<table><tr><th>Time</th><th class='line'>Phrase (subtitles)</th><th class='q'>Association</th>"
                   "<th>Placed photos / videos</th></tr>")
        pieces = f.get("Pieces", [])
        for i, ln in enumerate(lines or [{"Start": f["Start"], "End": f["End"], "Text": "(no subtitles found)",
                                          "Query": ""}]):
            own = [p for p in pieces if p.get("Line") == i] if any("Line" in p for p in pieces) else \
                [p for p in pieces if p.get("Query") == ln.get("Query")]
            cells = []
            for p in own:
                info = m["Downloads"].get(p.get("Source"), {})
                score = p.get("Score")
                mark = "" if score is None else ("<span class='%s'>Match %d</span> " % ("good" if score else "bad", score))
                if p.get("Fallback"):
                    mark = "<span class='bad'>Fallback</span> "
                if p.get("Vision"):
                    mark += "<span class='%s'>AI: %s</span> " % ("good" if p["Vision"].startswith("approved") else "bad",
                                                                 e(p["Vision"]))
                img = thumb(ctx, p, fps)
                page = p.get("Page") or info.get("Page") or ""
                cells.append(
                    "<div class='piece'>%s%s%s, %.1f s<br><span class='small'>%ssearched: %s<br>tags: %s<br>%s%s</span></div>"
                    % ("<img src='%s'>" % e(img) if img else "", mark, e(p.get("Kind", "")), p.get("Frames", 0) / fps,
                       ("<b>%s</b><br>" % e(p["Fallback"])) if p.get("Fallback") else "",
                       e(p.get("Searched") or p.get("Query", "")), e((p.get("Tags") or "?")[:160]),
                       e(p.get("Author") or info.get("Author") or ""),
                       (" — <a href='%s'>page</a>" % e(page)) if page else ""))
            out.append("<tr><td>%s</td><td>%s</td><td>%s</td><td>%s</td></tr>"
                       % (tc(ln["Start"], fps), e(ln.get("Text", "")), e(ln.get("Query", "")),
                          "".join(cells) or "<span class='small'>(no piece: covered by the previous line)</span>"))
        out.append("</table>")
    total = [f["Usage"] for f in fills if f.get("Usage")]
    if total:
        out.append("<h2>AI spent on %s (all fills listed above)</h2><div class='meta'>%d call(s), %d input + %d output "
                   "tokens, %d picture(s) checked, <b>$%.4f</b>. Every call is also in the episode's _Settings/Usage.json."
                   "</div>" % (e(timeline), sum(u["Calls"] for u in total), sum(u["InputTokens"] for u in total),
                               sum(u["OutputTokens"] for u in total), sum(u["Pictures"] for u in total),
                               sum(u["USD"] for u in total)))
    out.append("</body></html>")
    path = os.path.join(px.folder(ctx), "report_%s.html" % core.safe_name(timeline))
    with open(path, "w", encoding="utf-8") as fh:
        fh.write("\n".join(out))
    return path


def open_file(path):
    if core.IS_WIN:
        os.startfile(path)  # noqa
    else:
        import subprocess
        subprocess.Popen(["open" if sys.platform == "darwin" else "xdg-open", path])
