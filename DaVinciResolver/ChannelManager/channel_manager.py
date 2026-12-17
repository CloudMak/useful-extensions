# ChannelManager (PipelineService module). Workspace > Scripts > ProductionPipeline > ChannelManager.
# A window with every episode of a channel (from ChannelMetadata.json) and, per language, whether it is localized,
# has a cover and subtitles, is published (and its subtitles uploaded). For the selected episode + language:
#   Create cover / Create subtitles / Localize / Publish - the Lua script opens the episode's Resolve project and the
#     language's timeline and starts YoutubeCover / AutoSubtitles / VideoLocalizer / SmmPublisher there;
#   Edit publication - a window to change title / description / tags / privacy of the published video of that language
#     (SmmPublisher's update_published_metadata, no Resolve needed);
#   Open video - the published video in the browser;
#   Link video - a video published another way becomes this language's publication (SmmPublisher.link_published_video).
# For the selected episode (its row or any of its language rows):
#   Open in Resolve - opens the episode's project and the language's timeline (main timeline for the episode row);
#   Edit title / tags - the episode's title and tags (node "title" / "tags" in ChannelMetadata), shown in the Episode
#     column of its first two language rows;
#   Mark for deletion / Unmark - node "markedForDeletion" (+ "markedForDeletionAt"); marked rows are struck through.
#     Nothing is deleted: the mark is only a note for the user.
import datetime, os, threading, webbrowser
import tkinter as tk
from tkinter import font as tkfont, messagebox, simpledialog, ttk

import pipeline_core as core

PREFIXES = ["CHMGR"]
TITLE = "ChannelManager"
SCRIPTS = {"cover": ("YoutubeCover.lua", "YoutubeCover"), "subtitles": ("AutoSubtitles.lua", "AutoSubtitles"),
           "localize": ("VideoLocalizer.lua", "VideoLocalizer"), "publish": ("SmmPublisher.lua", "SmmPublisher")}
PRIVACY = ["", "public", "unlisted", "private"]
YES, NO = "✓", "–"
FREE = ("open", "rename", "mark", "link")  # buttons that work while an operation runs in Resolve (no Resolve needed)


def smm():
    import importlib
    import sys
    d = core.Paths.plugin_dir("SmmPublisher")
    if d not in sys.path:
        sys.path.insert(0, d)
    return importlib.import_module("smm_publisher")


def main_lang(channel):
    return core.pipeline({"channel": channel}).get("MainLanguage") or "Ru"


def _name(node):
    return (node.get("resolveProject") or node.get("id") or "").lower()


# Sort of the list: label -> (key, reverse). Name = the episode's project name.
SORTS = {
    "Created: newest first": (lambda n: (n.get("created") or "", _name(n)), True),
    "Created: oldest first": (lambda n: (n.get("created") or "", _name(n)), False),
    "Name: A-Z": (_name, False),
    "Name: Z-A": (_name, True),
}
DEFAULT_SORT = "Created: newest first"


def episode_rows(channel, sort=DEFAULT_SORT):
    """[(node, lang, loc)] of every episode of the channel in the chosen order."""
    meta = core.load_meta(channel)
    rows = []
    key, reverse = SORTS.get(sort, SORTS[DEFAULT_SORT])
    for node in sorted(meta.get("episodes") or [], key=key, reverse=reverse):
        for lang in core.LANGS:
            rows.append((node, lang, core.localization(node, lang)))
    return rows


def lang_state(channel, lang, loc):
    yt = (loc.get("publishInfo") or {}).get("youtube") or {}
    localized = lang == main_lang(channel) or loc.get("localized")
    return {
        "localized": "main" if lang == main_lang(channel) else (YES if loc.get("localized") else NO),
        "cover": YES if loc.get("coverCreated") else NO,
        "subtitles": YES if loc.get("subtitlesCreated") else NO,
        "published": (yt.get("PublishedAt", "")[:10] or YES) if yt.get("YouTubeVideoId") else NO,
        "subs_up": YES if yt.get("SubtitlesUploaded") else NO,
        "url": yt.get("YouTubeUrl", ""), "video": yt.get("YouTubeVideoId", ""), "has_timeline": bool(localized),
    }


class EditPublication(tk.Toplevel):
    """Title / description / tags / privacy of the published video of one language."""

    def __init__(self, master, ctx, lang, on_done):
        super().__init__(master)
        self.ctx, self.lang, self.on_done = ctx, lang, on_done
        loc = core.get_localization(ctx, lang)
        cfg = core.settings(ctx)
        yt = (loc.get("publishInfo") or {}).get("youtube") or {}
        self.title("Edit publication - %s (%s)" % (os.path.basename(ctx["folder"]), lang))
        self.transient(master)
        frm = ttk.Frame(self, padding=12)
        frm.pack(fill="both", expand=True)
        frm.columnconfigure(1, weight=1)
        frm.rowconfigure(2, weight=1)
        ttk.Label(frm, text=yt.get("YouTubeUrl", ""), foreground="#06c", cursor="hand2").grid(row=0, column=1, sticky="w")
        ttk.Label(frm, text="Title").grid(row=1, column=0, sticky="w", pady=4)
        self.title_var = tk.StringVar(value=cfg.get("Title" + lang, "") or (yt.get("PublicationHistory") or [{}])[0].get("Title", ""))
        ttk.Entry(frm, textvariable=self.title_var, width=80).grid(row=1, column=1, sticky="ew", pady=4)
        ttk.Label(frm, text="Description").grid(row=2, column=0, sticky="nw", pady=4)
        self.desc = tk.Text(frm, width=80, height=14, wrap="word", undo=True)
        self.desc.insert("1.0", cfg.get("Description" + lang, "") or (yt.get("PublicationHistory") or [{}])[0].get("Description", ""))
        self.desc.grid(row=2, column=1, sticky="nsew", pady=4)
        ttk.Label(frm, text="Tags").grid(row=3, column=0, sticky="w", pady=4)
        self.tags = tk.StringVar(value=cfg.get("Tags" + lang, ""))
        ttk.Entry(frm, textvariable=self.tags).grid(row=3, column=1, sticky="ew", pady=4)
        ttk.Label(frm, text="Privacy").grid(row=4, column=0, sticky="w", pady=4)
        self.privacy = tk.StringVar(value="")
        ttk.Combobox(frm, textvariable=self.privacy, values=PRIVACY, state="readonly", width=12).grid(row=4, column=1, sticky="w")
        ttk.Label(frm, text="(empty = keep as it is on YouTube)", foreground="#777").grid(row=5, column=1, sticky="w")
        self.status = ttk.Label(frm, foreground="#666")
        self.status.grid(row=6, column=0, columnspan=2, sticky="w")
        btns = ttk.Frame(frm)
        btns.grid(row=7, column=0, columnspan=2, sticky="e", pady=(8, 0))
        ttk.Button(btns, text="Cancel", command=self.destroy).pack(side="right", padx=(6, 0))
        self.save_btn = ttk.Button(btns, text="Save to YouTube", command=self.save)
        self.save_btn.pack(side="right")
        core.bring_to_front(self)

    def save(self):
        self.save_btn.state(["disabled"])
        self.status.config(text="YouTube: updating the video...")
        res = {}
        args = (self.ctx, self.lang, self.title_var.get(), self.desc.get("1.0", "end-1c"), self.tags.get(),
                self.privacy.get() or None)

        def work():
            try:
                res["url"] = smm().update_published_metadata(*args)
            except Exception as e:
                core.log_error("edit publication")
                res["error"] = str(e)

        def wait():
            if not res:
                return self.after(300, wait)
            if "error" in res:
                self.save_btn.state(["!disabled"])
                self.status.config(text="")
                return messagebox.showerror(TITLE, res["error"][:800], parent=self)
            messagebox.showinfo(TITLE, "Publication updated:\n" + res["url"], parent=self)
            self.on_done()
            self.destroy()

        threading.Thread(target=work, daemon=True).start()
        wait()


class EpisodeDialog(tk.Toplevel):
    """Title and tags of an episode (node "title" / "tags")."""

    def __init__(self, master, channel, node, on_done):
        super().__init__(master)
        self.channel, self.node, self.on_done = channel, node, on_done
        self.title("Episode - " + node["id"])
        self.transient(master)
        frm = ttk.Frame(self, padding=12)
        frm.pack(fill="both", expand=True)
        frm.columnconfigure(1, weight=1)
        ttk.Label(frm, text="Title").grid(row=0, column=0, sticky="w", pady=4)
        self.title_var = tk.StringVar(value=episode_title(channel, node))
        ttk.Entry(frm, textvariable=self.title_var, width=80).grid(row=0, column=1, sticky="ew", pady=4)
        ttk.Label(frm, text="Tags").grid(row=1, column=0, sticky="w", pady=4)
        self.tags_var = tk.StringVar(value=node.get("tags", ""))
        ttk.Entry(frm, textvariable=self.tags_var).grid(row=1, column=1, sticky="ew", pady=4)
        ttk.Label(frm, text="comma separated", foreground="#777").grid(row=2, column=1, sticky="w")
        btns = ttk.Frame(frm)
        btns.grid(row=3, column=0, columnspan=2, sticky="e", pady=(8, 0))
        ttk.Button(btns, text="Cancel", command=self.destroy).pack(side="right", padx=(6, 0))
        ttk.Button(btns, text="Save", command=self.save).pack(side="right")
        core.bring_to_front(self)

    def save(self):
        title = self.title_var.get().strip()
        tags = ", ".join(t.strip() for t in self.tags_var.get().split(",") if t.strip())
        try:
            core.update_episode(self.channel, self.node["id"], title=title, tags=tags)
        except Exception as e:
            core.log_error("ChannelManager episode")
            return messagebox.showerror(TITLE, str(e)[:800], parent=self)
        self.destroy()
        self.on_done("%s: title / tags saved" % self.node["id"])


def episode_title(channel, node):
    return node.get("title") or core.localization(node, main_lang(channel)).get("title") or ""


class ManagerWindow(tk.Toplevel):
    def __init__(self, svc, req_id, project):
        super().__init__(svc.root)
        # req_id = id the Lua script waits on now; busy = an operation runs in Resolve (it reports CHMGR_DONE)
        self.svc, self.req_id, self.answered, self.busy, self.closed = svc, req_id, False, None, False
        SESSIONS[req_id] = self
        cur = core.context(project)
        channels = core.list_channels()
        self.title("ChannelManager")
        self.geometry("1100x620")
        self.protocol("WM_DELETE_WINDOW", self.cancel)
        top = ttk.Frame(self, padding=(10, 8))
        top.pack(fill="x")
        ttk.Label(top, text="Channel").pack(side="left")
        self.channel = tk.StringVar(value=cur["channel"] if cur.get("channel") in channels else (channels[0] if channels else ""))
        cb = ttk.Combobox(top, textvariable=self.channel, values=channels, state="readonly", width=30)
        cb.pack(side="left", padx=6)
        cb.bind("<<ComboboxSelected>>", lambda e: self.refresh())
        ttk.Button(top, text="Refresh", command=self.refresh).pack(side="left")
        ttk.Label(top, text="Sort").pack(side="left", padx=(12, 0))
        saved = core.plugin_config("ChannelManager", {}).get("sort", DEFAULT_SORT)
        self.sort = tk.StringVar(value=saved if saved in SORTS else DEFAULT_SORT)
        sb = ttk.Combobox(top, textvariable=self.sort, values=list(SORTS), state="readonly", width=22)
        sb.pack(side="left", padx=6)
        sb.bind("<<ComboboxSelected>>", lambda e: self.set_sort(self.sort.get()))
        self.summary = ttk.Label(top, foreground="#666")
        self.summary.pack(side="left", padx=12)

        cols = ("created", "lang", "localized", "cover", "subtitles", "published", "subs_up", "url")
        box = ttk.Frame(self)
        box.pack(fill="both", expand=True, padx=10)
        box.rowconfigure(0, weight=1)
        box.columnconfigure(0, weight=1)
        self.tree = ttk.Treeview(box, columns=cols, selectmode="browse")
        ysb = ttk.Scrollbar(box, orient="vertical", command=self.tree.yview)
        xsb = ttk.Scrollbar(box, orient="horizontal", command=self.tree.xview)
        self.tree.configure(yscrollcommand=ysb.set, xscrollcommand=xsb.set)
        self.tree.grid(row=0, column=0, sticky="nsew")
        ysb.grid(row=0, column=1, sticky="ns")
        xsb.grid(row=1, column=0, sticky="ew")
        for col, text, w in (("#0", "Episode", 320), ("created", "Created", 115), ("lang", "Lang", 45),
                             ("localized", "Localized", 70), ("cover", "Cover", 55), ("subtitles", "Subtitles", 65),
                             ("published", "Published", 85), ("subs_up", "Subs uploaded", 90), ("url", "Video", 220)):
            self.tree.heading(col, text=text)
            self.tree.column(col, width=w, minwidth=40, stretch=col in ("#0", "url"),
                             anchor="w" if col in ("#0", "url", "created") else "center")
        # click on a header = sort by it (again = the other direction)
        self.tree.heading("#0", command=lambda: self.toggle_sort("Name: A-Z", "Name: Z-A"))
        self.tree.heading("created", command=lambda: self.toggle_sort("Created: newest first", "Created: oldest first"))
        self.tree.bind("<MouseWheel>", lambda e: self.tree.yview_scroll(int(-e.delta / 120), "units"))
        self.tree.bind("<<TreeviewSelect>>", lambda e: self.update_buttons())
        self.tree.bind("<Double-1>", lambda e: self.open_video())
        strike = tkfont.nametofont("TkDefaultFont").copy()
        strike.configure(overstrike=1)
        self._strike_font = strike  # keep a reference: the tag loses its font when the object is collected
        self.tree.tag_configure("deleted", font=strike, foreground="#999")

        bar = ttk.Frame(self, padding=10)
        bar.pack(fill="x")
        bar2 = ttk.Frame(self, padding=(10, 0, 10, 4))
        bar2.pack(fill="x")
        self.buttons = {}
        for frame, key, text in ((bar2, "resolve", "Open in Resolve"), (bar2, "rename", "Edit title / tags"),
                                 (bar2, "mark", "Mark for deletion"),
                                 (bar, "cover", "Create cover"), (bar, "subtitles", "Create subtitles"),
                                 (bar, "localize", "Localize"), (bar, "publish", "Publish"),
                                 (bar, "edit", "Edit publication"), (bar, "link", "Link video..."),
                                 (bar, "open", "Open video")):
            b = ttk.Button(frame, text=text, command=lambda k=key: self.action(k))
            b.pack(side="left", padx=(0, 6))
            self.buttons[key] = b
        ttk.Button(bar, text="Close", command=self.cancel).pack(side="right")
        self.status = ttk.Label(self, foreground="#a60", padding=(10, 0, 10, 2))
        self.status.pack(fill="x")
        self.hint = ttk.Label(self, foreground="#777", padding=(10, 0, 10, 8),
                              text="Create cover / subtitles, Localize and Publish open the episode in Resolve and start "
                                   "that plugin on the language's timeline. The window stays open; new operations are "
                                   "locked until the running one has started in Resolve.")
        self.hint.pack(fill="x")
        self.rows = {}  # language row -> (node, lang, state)
        self.episodes = {}  # episode row -> node
        self._meta_mtime = None
        self.set_sort(self.sort.get())  # header arrows + first fill
        self.after(WATCH_MS, self.watch)
        core.bring_to_front(self)

    def meta_mtime(self):
        try:
            return os.path.getmtime(core.meta_file(self.channel.get())) if self.channel.get() else None
        except OSError:
            return None

    def watch(self):
        """Plugins started from here (YoutubeCover, AutoSubtitles, VideoLocalizer, SmmPublisher) write their result to
        ChannelMetadata.json when they finish - which is after Resolve has started them. The list follows the file:
        any change is shown at once."""
        if not self.winfo_exists():
            return
        try:
            if self._meta_mtime is not None and self.meta_mtime() != self._meta_mtime:
                self.refresh()
        except Exception:
            core.log_error("ChannelManager watch")
        self.after(WATCH_MS, self.watch)

    # ---------------------------------------------------------------- list

    def refresh(self):
        keep = self.selected_episode()
        keep = (keep[0].get("id"), keep[1]) if keep else None
        yview = self.tree.yview()
        self._meta_mtime = self.meta_mtime()
        self.tree.delete(*self.tree.get_children())
        self.rows.clear()
        self.episodes.clear()
        channel = self.channel.get()
        if not channel:
            self.summary.config(text="No channels yet - run CreateNewChannel first.")
            return self.update_buttons()
        published = {l: 0 for l in core.LANGS}
        episodes = marked = 0
        parents = {}
        for node, lang, loc in episode_rows(channel, self.sort.get()):
            st = lang_state(channel, lang, loc)
            tags = ("deleted",) if node.get("markedForDeletion") else ()
            if node["id"] not in parents:
                episodes += 1
                marked += bool(tags)
                created = (node.get("created") or "").replace("T", " ")[:16]
                parents[node["id"]] = self.tree.insert("", "end", text=node["id"], open=True,
                                                       values=(created,), tags=tags)
                self.episodes[parents[node["id"]]] = node
            # Episode column of the language rows: 1st = title, 2nd = tags
            info = [episode_title(channel, node), node.get("tags", "")]
            n = len(self.tree.get_children(parents[node["id"]]))
            text = ("    " + info[n]) if n < len(info) and info[n] else ""
            iid = self.tree.insert(parents[node["id"]], "end", text=text, tags=tags, values=(
                "", lang, st["localized"], st["cover"], st["subtitles"], st["published"], st["subs_up"], st["url"]))
            self.rows[iid] = (node, lang, st)
            if st["video"]:
                published[lang] += 1
        self.summary.config(text="%d episode(s)%s; published: %s" % (
            episodes, ", %d marked for deletion" % marked if marked else "",
            ", ".join("%s %d" % (l, n) for l, n in published.items())))
        # the same row stays selected and the list keeps its scroll position
        found = [iid for iid, (node, lang, _) in self.rows.items() if keep and (node.get("id"), lang) == keep]
        found += [iid for iid, node in self.episodes.items() if keep and keep[1] is None and node.get("id") == keep[0]]
        if found:
            self.tree.selection_set(found[0])
        if yview and yview[0] > 0:
            self.tree.yview_moveto(yview[0])
        self.update_buttons()

    def set_sort(self, sort):
        """Re-sorts the list; the choice is remembered (ChannelManager's BasePluginDefaultSettings.json)."""
        self.sort.set(sort)
        try:
            core.save_plugin_config("ChannelManager", dict(core.plugin_config("ChannelManager", {}), sort=sort))
        except Exception:
            pass
        arrow = {"Name: A-Z": ("Episode ▲", "Created"), "Name: Z-A": ("Episode ▼", "Created"),
                 "Created: oldest first": ("Episode", "Created ▲"), "Created: newest first": ("Episode", "Created ▼")}
        name_h, created_h = arrow.get(sort, ("Episode", "Created"))
        self.tree.heading("#0", text=name_h)
        self.tree.heading("created", text=created_h)
        self.refresh()

    def toggle_sort(self, first, second):
        self.set_sort(second if self.sort.get() == first else first)

    def selected(self):
        """(node, lang, state) of the selected language row, else None."""
        sel = self.tree.selection()
        return self.rows.get(sel[0]) if sel else None

    def selected_episode(self):
        """(node, lang or None) of the selected row: a language row or the episode row itself."""
        sel = self.tree.selection()
        if not sel:
            return None
        if sel[0] in self.rows:
            return self.rows[sel[0]][:2]
        return (self.episodes[sel[0]], None) if sel[0] in self.episodes else None

    def update_buttons(self):
        row = self.selected()
        ep = self.selected_episode()
        self.buttons["mark"].config(text="Unmark deletion" if ep and ep[0].get("markedForDeletion") else "Mark for deletion")
        for key, b in self.buttons.items():
            ok = False
            if key in ("resolve", "rename", "mark"):
                ok = bool(ep) and (key != "resolve" or bool(ep[0].get("resolveProject")))
                if key == "resolve" and self.busy:
                    ok = False
            elif row:
                node, lang, st = row
                main = lang == main_lang(self.channel.get())
                ok = {"cover": st["has_timeline"], "subtitles": st["has_timeline"], "localize": not main,
                      "publish": st["has_timeline"], "edit": bool(st["video"]), "open": bool(st["url"]),
                      "link": True}[key]
                ok = ok and bool(node.get("resolveProject")) if key in SCRIPTS else ok
            if self.busy and key not in FREE:  # an operation runs in Resolve: no new ones there
                ok = False
            b.state(["!disabled"] if ok else ["disabled"])

    # ---------------------------------------------------------------- actions

    def action(self, key):
        if key in ("resolve", "rename", "mark"):
            return self.episode_action(key)
        row = self.selected()
        if not row or (self.busy and key not in FREE):
            return
        node, lang, st = row
        channel = self.channel.get()
        if key == "open":
            return webbrowser.open(st["url"])
        if key == "link":
            return self.link_video(node, lang, st)
        if key == "edit":
            return EditPublication(self, core.episode_context(channel, node, lang), lang, self.refresh)
        script, name = SCRIPTS[key]
        main = main_lang(channel)
        timeline = "Timeline_" + (main if key == "localize" else lang)
        if key == "localize" and not messagebox.askyesno(
                TITLE, "Open %s and start VideoLocalizer on %s?\nChoose %s in its window." % (node["id"], timeline, lang),
                parent=self):
            return
        core.answer(self.req_id, {
            "a": key, "p": node["resolveProject"], "t": timeline, "n": name,
            "f": "Channel_%s/Episodes" % channel,
            "x": os.path.join(core.Paths.scripts_utility(), "ProductionPipeline", script),
        })
        # the window stays open; operations are locked until the Lua script reports CHMGR_DONE
        self.busy = "%s: %s on %s / %s" % (node["id"], name, node["resolveProject"], timeline)
        self.status.config(text="Running - " + self.busy + " ...")
        self.update_buttons()

    def episode_action(self, key):
        ep = self.selected_episode()
        if not ep:
            return
        node, lang = ep
        channel = self.channel.get()
        try:
            if key == "rename":
                return EpisodeDialog(self, channel, node, self.saved)
            elif key == "mark":
                if node.get("markedForDeletion"):
                    core.update_episode(channel, node["id"], markedForDeletion=None, markedForDeletionAt=None)
                    self.status.config(text="%s: deletion mark removed" % node["id"], foreground="#060")
                else:
                    now = datetime.datetime.now().isoformat(timespec="seconds")
                    core.update_episode(channel, node["id"], markedForDeletion=True, markedForDeletionAt=now)
                    self.status.config(text="%s: marked for deletion" % node["id"], foreground="#060")
            elif key == "resolve":
                if self.busy or not node.get("resolveProject"):
                    return
                st = lang_state(channel, lang, core.localization(node, lang)) if lang else None
                timeline = "Timeline_" + (lang if st and st["has_timeline"] else main_lang(channel))
                core.answer(self.req_id, {"a": "resolve", "p": node["resolveProject"], "t": timeline, "n": "",
                                          "f": "Channel_%s/Episodes" % channel, "x": ""})
                self.busy = "%s: opening %s / %s" % (node["id"], node["resolveProject"], timeline)
                self.status.config(text=self.busy + " ...", foreground="#a60")
                return self.update_buttons()
        except Exception as e:
            core.log_error("ChannelManager " + key)
            return messagebox.showerror(TITLE, str(e)[:800], parent=self)
        self.refresh()

    def saved(self, text):
        self.status.config(text=text, foreground="#060")
        self.refresh()

    def link_video(self, node, lang, st):
        """Links a video published another way to this episode + language (or removes the link: empty input)."""
        url = simpledialog.askstring(
            TITLE, "YouTube link of the published %s video of %s\n(empty = remove the link):" % (lang, node["id"]),
            initialvalue=st["url"], parent=self)
        if url is None or url.strip() == st["url"]:
            return
        if not url.strip() and not messagebox.askyesno(
                TITLE, "Remove the link %s from %s / %s?" % (st["url"], node["id"], lang), parent=self):
            return
        try:
            link = smm().link_published_video(core.episode_context(self.channel.get(), node, lang), lang, url)
        except Exception as e:
            core.log_error("ChannelManager link")
            return messagebox.showerror(TITLE, str(e)[:800], parent=self)
        self.saved("%s / %s: %s" % (node["id"], lang, ("linked " + link) if link else "link removed"))

    def operation_done(self, next_id, message):
        """CHMGR_DONE: the operation has run in Resolve; the Lua script now waits for the next one under next_id."""
        SESSIONS.pop(self.req_id, None)
        self.req_id = next_id
        SESSIONS[next_id] = self
        done, self.busy = self.busy, None
        self.status.config(text=("Done - " + (done or "")) if not message else message, foreground="#060" if not message else "#a00")
        self.refresh()  # the plugin may already have updated ChannelMetadata
        if message:
            messagebox.showwarning(TITLE, message, parent=self)

    def open_video(self):
        row = self.selected()
        if row and row[2]["url"]:
            webbrowser.open(row[2]["url"])

    def cancel(self):
        """Close: the Lua script waiting for the next operation stops; during an operation it stops on CHMGR_DONE."""
        self.closed = True
        if not self.busy:
            core.answer(self.req_id)
        self.destroy()


SESSIONS = {}  # id the Lua script waits on -> its window
WATCH_MS = 1000  # how often the window checks ChannelMetadata.json for changes


def handle(svc, kind, parts):
    # CHMGR_REQ id project | CHMGR_DONE id next_id message | CHMGR_FAIL id text
    if kind == "CHMGR_REQ":
        ManagerWindow(svc, parts[1], parts[2] if len(parts) > 2 else "")
    elif kind == "CHMGR_DONE" and len(parts) >= 3:
        next_id, message = parts[2], "\t".join(parts[3:]).strip()
        core.ack(next_id)
        win = SESSIONS.pop(parts[1], None)
        if win is None or win.closed or not win.winfo_exists():
            core.answer(next_id)  # the window was closed meanwhile: the Lua script stops
            if message:
                svc.show_message(TITLE, message)
            return
        win.operation_done(next_id, message)
    elif kind == "CHMGR_FAIL":
        svc.show_message(TITLE, " ".join(parts[2:]))
