# CreateNewSource - plugin-constructor (PipelineService module).
# Window: channel (optional, empty by default), number, slug (+ ImproveSlug).
#   channel chosen -> a channel's source: Channel_<name>\Sources\S001_<slug>\, Resolve project <Channel>_S001_<slug>
#                     in the channel's Sources folder of the Project Manager; numbering of that channel.
#   no channel     -> a common source (owned by no channel): _Sources\CS001_<slug>\, Resolve project CS001_<slug>
#                     in the Sources folder at the root of the Project Manager; numbering CSXXX of its own;
#                     its settings inherit only GeneralSettings.
# OK -> the folder with _Settings\ and the answer for the Lua script, which exports the Template project to
# _Templates\Template\Template.drp, imports it under the new name (Template itself is not overwritten), opens it and
# reports CNSRC_DONE.
import os
import tkinter as tk
from tkinter import messagebox, ttk

import pipeline_core as core

PREFIXES = ["CNSRC"]
TITLE = "CreateNewSource"
NO_CHANNEL = "(none - common source)"


def template_drp():
    return os.path.join(core.channels_root(), "_Templates", "Template", "Template.drp")


def source_names(channel, number, slug):
    """(folder name, Resolve project name, Project Manager folder path) of a new source."""
    folder = "%s%03d_%s" % (core.source_prefix(channel), number, slug)
    pm = f"Channel_{channel}/Sources" if channel else "Sources"
    return folder, core.resolve_project_name(channel, folder), pm


class SourceWindow(tk.Toplevel):
    def __init__(self, svc, req_id, project):
        super().__init__(svc.root)
        self.svc, self.req_id, self.answered = svc, req_id, False
        self.title("CreateNewSource")
        self.protocol("WM_DELETE_WINDOW", self.cancel)
        frm = ttk.Frame(self, padding=12)
        frm.pack(fill="both", expand=True)
        frm.columnconfigure(1, weight=1)
        ttk.Label(frm, text="Channel (optional)").grid(row=0, column=0, sticky="w", pady=4)
        self.channel_var = tk.StringVar(value=NO_CHANNEL)  # empty by default = common source
        cb = ttk.Combobox(frm, textvariable=self.channel_var, values=[NO_CHANNEL] + core.list_channels(),
                          state="readonly", width=34)
        cb.grid(row=0, column=1, sticky="w", pady=4)
        cb.bind("<<ComboboxSelected>>", lambda e: self.channel_changed())
        ttk.Label(frm, text="Number").grid(row=1, column=0, sticky="w", pady=4)
        num_row = ttk.Frame(frm)
        num_row.grid(row=1, column=1, sticky="w")
        self.prefix = ttk.Label(num_row, width=3)
        self.prefix.pack(side="left")
        self.number = tk.StringVar()
        ttk.Spinbox(num_row, from_=1, to=999, textvariable=self.number, width=6, command=self.preview).pack(side="left")
        self.number.trace_add("write", lambda *a: self.preview())
        ttk.Label(frm, text="Slug (any text, RU/EN)").grid(row=2, column=0, sticky="w", pady=4)
        self.slug = tk.StringVar()
        core.slug_row(frm, 2, lambda: {"kind": None}, self.slug, self.preview)
        self.info = ttk.Label(frm, foreground="#666", justify="left")
        self.info.grid(row=3, column=0, columnspan=2, sticky="w", pady=(6, 0))
        btns = ttk.Frame(frm)
        btns.grid(row=4, column=0, columnspan=2, sticky="e", pady=(10, 0))
        ttk.Button(btns, text="Cancel", command=self.cancel).pack(side="right", padx=(6, 0))
        ttk.Button(btns, text="Create source project", command=self.ok).pack(side="right")
        self.bind("<Escape>", lambda e: self.cancel())
        self.channel_changed()
        core.bring_to_front(self)

    @property
    def channel(self):
        v = self.channel_var.get()
        return "" if v == NO_CHANNEL else v

    def channel_changed(self):
        self.prefix.config(text=core.source_prefix(self.channel))
        self.number.set(str(core.next_source_number(self.channel)))
        self.preview()

    def names(self):
        try:
            n = int(self.number.get())
        except ValueError:
            return None
        slug = core.slugify(self.slug.get())
        if not slug:
            return None
        return (n,) + source_names(self.channel, n, slug)

    def preview(self):
        names = self.names()
        if not names:
            return self.info.config(text="Type a slug.", foreground="#666")
        where = os.path.relpath(core.sources_dir(self.channel), core.channels_root()).replace(os.sep, "/")
        kind = f"source of channel {self.channel}" if self.channel else "common source (no channel, any channel's episodes)"
        self.info.config(text=f"{kind}\nFolder: {where}/{names[1]}/\nResolve project: {names[2]}  "
                              f"(Project Manager: {names[3]})", foreground="#666")

    def ok(self):
        names = self.names()
        if not names:
            return messagebox.showerror(TITLE, "Choose a number and type a slug.", parent=self)
        n, folder_name, project, pm_path = names
        channel = self.channel
        prefix = core.source_prefix(channel)
        if any(core.parse_source_name(f)[1] == n for f in core.source_folders(channel)):
            return messagebox.showerror(TITLE, "Source %s%03d already exists." % (prefix, n), parent=self)
        folder = os.path.join(core.sources_dir(channel), folder_name)
        os.makedirs(os.path.join(folder, "_Settings"), exist_ok=True)
        if not os.path.isfile(core.item_file(folder)):
            core.write_json(core.item_file(folder), {})
        os.makedirs(os.path.dirname(template_drp()), exist_ok=True)
        self.answered = True
        core.answer(self.req_id, {"p": project, "d": template_drp(), "f": pm_path,
                                  "t": core.pipeline().get("TemplateProject") or "Template",
                                  "c": channel or " ", "o": core.to_rel(folder)})
        self.destroy()

    def cancel(self):
        if not self.answered:
            self.answered = True
            core.answer(self.req_id)
        self.destroy()


def handle(svc, kind, parts):
    # CNSRC_REQ id project | CNSRC_DONE id resolve_project channel(empty = common) rel_folder | CNSRC_FAIL id text
    if kind == "CNSRC_REQ":
        SourceWindow(svc, parts[1], parts[2] if len(parts) > 2 else "")
    elif kind == "CNSRC_DONE" and len(parts) >= 5:
        core.index_add(parts[2], "Source", parts[3].strip() or None, core.to_abs(parts[4]))
    elif kind == "CNSRC_FAIL":
        svc.show_message(TITLE, " ".join(parts[2:]))
