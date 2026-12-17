# CreateNewEpisode - plugin-constructor (PipelineService module). Called in a Source project with the cut clips
# selected. Window: episode name (S001_E001_<slug>, ImproveSlug), Title/Description/Tags per language (inherited,
# edit or confirm), FragmentDisclamer (from the channel; edited here = saved for this episode only, used by every
# label of the episode).
# Channel of the episode: a channel's source (S###) gives its own channel, nothing to choose; a common source (CS###,
# no channel) asks for the channel (required). The episode goes to that channel's Episodes folder and Project Manager
# folder and inherits its settings (tags, FragmentDisclamer, publishing); the name keeps the source number
# (S001_E### / CS001_E###), E### is the next free one for this source in that channel.
# OK -> Channel\Episodes\S001_E001_<slug>\ with _Settings (Status.json, Usage.json), its node in ChannelMetadata.json,
# Cutlist.xml (ClipId, source file, start/end, YouTube link + author) and the answer for the Lua script, which makes
# the Resolve project from Template.drp, lays the clips on SourceFragments from the Cutlist (ClipId in a clip marker)
# and puts a FragmentDisclamer label on Labels over every clip, then reports CNEP_DONE. After that the transcripts
# (Transcripts\<ClipId>.json) are made in the background.
# Optimize for YouTube (each language tab): OpenAI turns the typed idea / title into 5 YouTube Shorts titles in that
# language (main idea first, 40-60 characters, hook without clickbait lies); the chosen one replaces the title.
import os, threading
import tkinter as tk
from tkinter import messagebox, ttk

import pipeline_core as core
import transcripts

PREFIXES = ["CNEP"]
TITLE = "CreateNewEpisode"


def template_drp():
    return os.path.join(core.channels_root(), "_Templates", "Template", "Template.drp")


def parse_clips(text):
    """'enc_path,in_sec,out_sec;...' from the Lua script -> [(path, start, end)]."""
    out = []
    for rec in (text or "").split(";"):
        f = rec.split(",")
        if len(f) >= 3:
            try:
                out.append((core.decode(f[0]), float(f[1]), float(f[2])))
            except ValueError:
                pass
    return out


def label_style(cfg):
    st = cfg["Pipeline"].get("LabelStyle") or {}
    base = {"font": "Arial", "font_style": "Bold", "size": "0.045", "pos_y": "0.88", "text_color": "FFFFFF",
            "box": "1", "box_color": "000000", "box_opacity": "0.6", "box_pad_x": "0.012", "box_pad_y": "0.008"}
    base.update({k: str(v) for k, v in st.items()})
    return ";".join(f"{k}={v}" for k, v in base.items())


class EpisodeWindow(tk.Toplevel):
    def __init__(self, svc, req_id, project, timeline, clips):
        super().__init__(svc.root)
        self.svc, self.req_id, self.answered, self.clips = svc, req_id, False, clips
        self.src = core.context(project, timeline)
        self.title("CreateNewEpisode - " + project)
        self.protocol("WM_DELETE_WINDOW", self.cancel)
        frm = ttk.Frame(self, padding=12)
        frm.pack(fill="both", expand=True)
        frm.columnconfigure(1, weight=1)
        if self.src.get("kind") != "Source":
            what = ("an episode" if self.src.get("kind") == "Episode" else
                    "not a project of the pipeline (it is in no ChannelMetadata.json)")
            ttk.Label(frm, text=f"The open project '{project}' is {what}.\n"
                                "An episode is made from a Source project: open the Template project, run CreateNewSource "
                                "(it creates and opens the Source project),\nput the video on the Source track "
                                "(YoutubeVideoDownloader or from a folder), cut the fragments onto SourceFragments, "
                                "select them and run CreateNewEpisode.",
                      foreground="#a00", justify="left").grid(row=0, column=0, columnspan=2, sticky="w")
            ttk.Button(frm, text="Close", command=self.cancel).grid(row=1, column=1, sticky="e", pady=8)
            core.bring_to_front(self)
            return
        self.src_channel = self.src["channel"]  # None for a common source
        self.src_name = os.path.basename(self.src["folder"])
        self.src_prefix, self.src_num, src_slug = core.parse_source_name(self.src_name) or ("S", 0, self.src_name)
        self.origins = []
        for path, _, _ in clips:
            url, author = core.youtube_origin(path)
            if url and (url, author) not in self.origins:
                self.origins.append((url, author))

        owner = f"channel {self.src_channel}" if self.src_channel else "common source"
        ttk.Label(frm, text=f"Source {self.src_name} ({owner})  •  {len(clips)} clip(s)").grid(
            row=0, column=0, columnspan=2, sticky="w")
        ttk.Label(frm, text="Channel").grid(row=1, column=0, sticky="w", pady=4)
        self.target = tk.StringVar(value=self.src_channel or "")
        if self.src_channel:  # a channel's source: the episode belongs to that channel
            ttk.Label(frm, text=self.src_channel + "  (from the source)").grid(row=1, column=1, sticky="w", pady=4)
        else:  # a common source has no channel: choose one (required)
            cb = ttk.Combobox(frm, textvariable=self.target, values=core.list_channels(), state="readonly", width=30)
            cb.grid(row=1, column=1, sticky="w", pady=4)
            cb.bind("<<ComboboxSelected>>", lambda e: self.channel_changed())
        ttk.Label(frm, text="Episode slug").grid(row=2, column=0, sticky="w", pady=4)
        self.slug = tk.StringVar(value=src_slug)
        core.slug_row(frm, 2, lambda: self.src, self.slug, self.preview)
        self.info = ttk.Label(frm, foreground="#666")
        self.info.grid(row=3, column=1, sticky="w")

        nb = ttk.Notebook(frm)
        nb.grid(row=4, column=0, columnspan=2, sticky="nsew", pady=8)
        frm.rowconfigure(4, weight=1)
        self.fields = {}
        for lang in core.LANGS:
            tab = ttk.Frame(nb, padding=8)
            tab.columnconfigure(1, weight=1)
            nb.add(tab, text=lang)
            title, tags = tk.StringVar(), tk.StringVar()
            ttk.Label(tab, text="Title").grid(row=0, column=0, sticky="w", pady=2)
            ttk.Entry(tab, textvariable=title, width=70).grid(row=0, column=1, sticky="ew", pady=2)
            yt_btn = ttk.Button(tab, text="Optimize for YouTube")
            yt_btn.grid(row=0, column=2, padx=(6, 0), pady=2)
            yt_btn.config(command=lambda l=lang, b=yt_btn: self.optimize_title(l, b))
            ttk.Label(tab, text="Description").grid(row=1, column=0, sticky="nw", pady=2)
            desc = tk.Text(tab, width=70, height=7, wrap="word", undo=True)
            desc.grid(row=1, column=1, columnspan=2, sticky="nsew", pady=2)
            ttk.Label(tab, text="Tags").grid(row=2, column=0, sticky="w", pady=2)
            ttk.Entry(tab, textvariable=tags, width=70).grid(row=2, column=1, columnspan=2, sticky="ew", pady=2)
            self.fields[lang] = (title, desc, tags)

        ttk.Label(frm, text="FragmentDisclamer\n(this episode)").grid(row=5, column=0, sticky="nw", pady=4)
        self.disclaimer = tk.Text(frm, width=60, height=3, wrap="word", undo=True)
        self.disclaimer.grid(row=5, column=1, sticky="ew", pady=4)
        btns = ttk.Frame(frm)
        btns.grid(row=6, column=0, columnspan=2, sticky="e", pady=(8, 0))
        ttk.Button(btns, text="Cancel", command=self.cancel).pack(side="right", padx=(6, 0))
        ttk.Button(btns, text="Create episode", command=self.ok).pack(side="right")
        self.bind("<Escape>", lambda e: self.cancel())
        self.channel_changed()
        core.bring_to_front(self)

    def title_context(self, lang):
        """What OpenAI gets besides the idea: description, titles of the original videos, other languages' titles."""
        lines = []
        desc = self.fields[lang][1].get("1.0", "end-1c").strip()
        if desc:
            lines.append("Description: " + desc[:1500])
        originals = []
        for path, _, _ in self.clips:
            info = core.read_json(core.downloads_file(os.path.dirname(path))).get(os.path.basename(path), {})
            if info.get("Title") and info["Title"] not in originals:
                originals.append(info["Title"])
        if originals:
            lines.append("Titles of the original videos the fragments are cut from: " + " | ".join(originals))
        others = [f"{l}: {t.get()}" for l, (t, _, _) in self.fields.items() if l != lang and t.get().strip()]
        if others:
            lines.append("Titles in other languages: " + " | ".join(others))
        lines.append("Episode slug: " + self.slug.get())
        return "\n".join(lines)

    def optimize_title(self, lang, button):
        """Optimize for YouTube: 5 variants of the title in this language, the chosen one goes into the field."""
        title_var = self.fields[lang][0]
        idea = title_var.get().strip() or self.slug.get().strip()
        if not idea:
            return messagebox.showwarning(TITLE, "Type the main idea of the video in the Title first.", parent=self)
        button.state(["disabled"])
        res = {}
        ctx = {"kind": "Source", "channel": self.channel, "folder": self.src["folder"]}
        context_text = self.title_context(lang)

        def work():
            try:
                res["titles"] = core.youtube_titles(ctx, lang, idea, context_text)
            except Exception as e:
                res["error"] = str(e)

        def wait():
            if not res:
                return self.after(300, wait)
            button.state(["!disabled"])
            if "error" in res or not res.get("titles"):
                return messagebox.showerror(TITLE, res.get("error") or "OpenAI returned no titles.", parent=self)
            chosen = core.choose_from(self, f"YouTube title ({lang})", res["titles"])
            if chosen:
                title_var.set(chosen)

        threading.Thread(target=work, daemon=True).start()
        wait()

    def channel_changed(self):
        """Channel known/picked: number, inherited texts and FragmentDisclamer come from that channel."""
        self.channel = self.src_channel or self.target.get() or None
        self.ep_num = core.next_episode_number(self.channel, self.src_num, self.src_prefix) if self.channel else None
        # general -> target channel -> this Source's own settings
        self.cfg = core.settings({"kind": "Source", "channel": self.channel, "folder": self.src["folder"]})
        for lang, (title, desc, tags) in self.fields.items():
            title.set(self.cfg.get("Title" + lang, ""))
            tags.set(self.cfg.get("Tags" + lang, ""))
            text = self.cfg.get("Description" + lang, "")
            if self.origins and lang == "Ru" and "youtu" not in text:
                text = (text + "\n\n" if text else "") + "\n".join(
                    "Источник: " + url + (f" ({author})" if author else "") for url, author in self.origins)
            desc.delete("1.0", "end")
            desc.insert("1.0", text)
        self.disclaimer.delete("1.0", "end")
        self.disclaimer.insert("1.0", self.cfg.get("FragmentDisclamer", ""))
        self.preview()

    def names(self):
        slug = core.slugify(self.slug.get())
        if not slug or not self.channel:
            return None
        folder = "%s%03d_E%03d_%s" % (self.src_prefix, self.src_num, self.ep_num, slug)
        return folder, core.resolve_project_name(self.channel, folder)

    def preview(self):
        n = self.names()
        self.info.config(text=f"Folder: Channel_{self.channel}/Episodes/{n[0]}/   Resolve project: {n[1]}" if n else
                         ("Choose the channel." if not self.channel else "Type a slug."))

    def ok(self):
        if not self.channel:
            return messagebox.showerror(TITLE, "A common source has no channel - choose the channel of the episode.",
                                        parent=self)
        n = self.names()
        if not n:
            return messagebox.showerror(TITLE, "Type the episode slug.", parent=self)
        if not self.clips:
            return messagebox.showerror(TITLE, "Select the cut clips on the timeline first.", parent=self)
        folder_name, project = n
        folder = os.path.join(core.channel_dir(self.channel), "Episodes", folder_name)
        if os.path.exists(folder):
            return messagebox.showerror(TITLE, "This episode folder already exists:\n" + folder, parent=self)
        for sub in ("_Settings", "Transcripts", "Fragments", "AiReconstruction", "Voiceover", "Subtitles", "Renders"):
            os.makedirs(os.path.join(folder, sub), exist_ok=True)
        ctx = {"kind": "Episode", "channel": self.channel, "folder": folder, "lang": "Ru"}
        level = core.item_file(folder)
        core.update_meta(core.channel_of(folder),
                         lambda m: core.ensure_node(m, folder, "Episode"))
        for lang, (title, desc, tags) in self.fields.items():
            core.save_override(ctx, level, ["Title" + lang], title.get().strip())
            core.save_override(ctx, level, ["Description" + lang], desc.get("1.0", "end-1c").strip())
            core.save_override(ctx, level, ["Tags" + lang], tags.get().strip())
        disclaimer = self.disclaimer.get("1.0", "end-1c").strip()
        core.save_override(ctx, level, ["FragmentDisclamer"], disclaimer)
        core.write_json(core.status_file(folder), core.new_status())
        core.write_json(core.usage_file(folder), {"Calls": [], "Total": {}})
        clips, rows = [], []
        for path, start, end in self.clips:
            url, author = core.youtube_origin(path)
            cid = core.next_clip_id(clips)
            clips.append({"ClipId": cid, "SourceFile": core.to_rel(path), "Start": "%.3f" % start, "End": "%.3f" % end,
                          "YoutubeUrl": url, "YoutubeAuthor": author})
            rows.append((cid, path, "%.4f" % start, "%.4f" % end))
        core.save_cutlist(folder, clips)
        self.answered = True
        core.answer(self.req_id, {
            "p": project, "d": template_drp(), "f": f"Channel_{self.channel}/Episodes",
            "t": core.pipeline(ctx).get("TemplateProject") or "Template",
            "c": self.channel, "o": core.to_rel(folder), "k": core.records(rows),
            "l": disclaimer, "s": label_style(core.settings(ctx)),
            "v": "SourceFragments",
            "b": "Labels",
        })
        self.destroy()

    def cancel(self):
        if not self.answered:
            self.answered = True
            core.answer(self.req_id)
        self.destroy()


def handle(svc, kind, parts):
    # CNEP_REQ id project timeline fps clips | CNEP_DONE id resolve_project channel rel_folder | CNEP_FAIL id text
    if kind == "CNEP_REQ":
        EpisodeWindow(svc, parts[1], parts[2] if len(parts) > 2 else "", parts[3] if len(parts) > 3 else "",
                      parse_clips(parts[5] if len(parts) > 5 else ""))
    elif kind == "CNEP_DONE" and len(parts) >= 5:
        folder = core.to_abs(parts[4])
        core.index_add(parts[2], "Episode", parts[3], folder)
        ctx = core.context(parts[2])
        core.mark_step(ctx, "Fragments", lang=core.pipeline(ctx).get("MainLanguage") or "Ru")
        threading.Thread(target=transcripts.make_missing, args=(ctx, lambda m: svc.later(svc.show_message, TITLE, m)),
                         daemon=True).start()
    elif kind == "CNEP_FAIL":
        svc.show_message(TITLE, " ".join(parts[2:]))
