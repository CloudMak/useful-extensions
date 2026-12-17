# CreateNewChannel - plugin-constructor (PipelineService module).
# Window: channel name, languages, YouTube sign-in per language, channel tags per language, FragmentDisclamer.
# OK -> Channel_<name>\ in Channels Project Folder with ChannelMetadata.json -> channelSettings (only what differs from
# GeneralSettings) and _Settings\Publish\<Lang>.json (YouTube channel + token); the Lua script then creates the
# channel folder in Resolve's Project Manager and reports CNCH_DONE -> ChannelMetadata.json (resolveFolder).
import os, shutil, threading
import tkinter as tk
from tkinter import messagebox, ttk

import pipeline_core as core

PREFIXES = ["CNCH"]
TITLE = "CreateNewChannel"
PENDING = os.path.join(core.Paths.plugin_dir("CreateNewChannel"), "pending")


def smm():
    """SmmPublisher's YouTube OAuth (Auth) - loaded from its plugin folder."""
    import importlib
    import sys
    d = core.Paths.plugin_dir("SmmPublisher")
    if d not in sys.path:
        sys.path.insert(0, d)
    return importlib.import_module("smm_publisher")


class ChannelWindow(tk.Toplevel):
    def __init__(self, svc, req_id):
        super().__init__(svc.root)
        self.svc, self.req_id, self.answered = svc, req_id, False
        self.cfg = core.settings()
        self.signed = {}  # lang -> pending token file
        self.title("CreateNewChannel")
        self.protocol("WM_DELETE_WINDOW", self.cancel)
        frm = ttk.Frame(self, padding=12)
        frm.pack(fill="both", expand=True)
        frm.columnconfigure(1, weight=1)

        ttk.Label(frm, text="Channel name (Latin, no spaces)").grid(row=0, column=0, sticky="w", pady=4)
        self.name = tk.StringVar()
        ttk.Entry(frm, textvariable=self.name, width=40).grid(row=0, column=1, sticky="ew", pady=4)
        ttk.Label(frm, text="Folder: " + core.channels_root(), foreground="#777").grid(row=1, column=1, sticky="w")

        self.lang_on, self.yt_label, self.tags = {}, {}, {}
        box = ttk.LabelFrame(frm, text="Languages: YouTube channel and channel tags (inherited by every episode)", padding=8)
        box.grid(row=2, column=0, columnspan=2, sticky="ew", pady=8)
        box.columnconfigure(3, weight=1)
        for r, lang in enumerate(core.LANGS):
            self.lang_on[lang] = tk.BooleanVar(value=lang == "Ru")
            cb = ttk.Checkbutton(box, text=lang, variable=self.lang_on[lang])
            cb.grid(row=r, column=0, sticky="w")
            if lang == "Ru":
                cb.state(["disabled"])  # at least Russian
            ttk.Button(box, text="Sign in to YouTube...", command=lambda l=lang: self.sign_in(l)).grid(row=r, column=1, padx=6, pady=2)
            self.yt_label[lang] = ttk.Label(box, text="not signed in", foreground="#a00", width=28)
            self.yt_label[lang].grid(row=r, column=2, sticky="w")
            self.tags[lang] = tk.StringVar(value=self.cfg.get("Tags" + lang, ""))
            e = ttk.Entry(box, textvariable=self.tags[lang], width=50)
            e.grid(row=r, column=3, sticky="ew", padx=(6, 0))

        ttk.Label(frm, text="FragmentDisclamer").grid(row=3, column=0, sticky="nw", pady=4)
        self.disclaimer = tk.Text(frm, width=50, height=3, wrap="word", undo=True)
        self.disclaimer.insert("1.0", self.cfg.get("FragmentDisclamer", ""))
        self.disclaimer.grid(row=3, column=1, sticky="ew", pady=4)

        self.status = ttk.Label(frm, foreground="#666")
        self.status.grid(row=4, column=0, columnspan=2, sticky="w")
        btns = ttk.Frame(frm)
        btns.grid(row=5, column=0, columnspan=2, sticky="e", pady=(8, 0))
        ttk.Button(btns, text="Cancel", command=self.cancel).pack(side="right", padx=(6, 0))
        ttk.Button(btns, text="Create channel", command=self.ok).pack(side="right")
        self.bind("<Escape>", lambda e: self.cancel())
        core.bring_to_front(self)

    def sign_in(self, lang):
        self.status.config(text=f"{lang}: sign in in the browser and choose the channel...")
        res = {}

        def work():
            try:
                os.makedirs(PENDING, exist_ok=True)
                store = os.path.join(PENDING, f"{self.req_id}_{lang}.json")
                res["info"] = smm().Auth(store=store).add_channel()
                res["store"] = store
            except Exception as e:
                res["error"] = str(e)

        def wait():
            if not res:
                return self.after(300, wait)
            self.status.config(text="")
            if "error" in res:
                return messagebox.showerror("YouTube sign-in", res["error"], parent=self)
            self.signed[lang] = res["store"]
            self.lang_on[lang].set(True)
            self.yt_label[lang].config(text=res["info"].get("title") or res["info"]["id"], foreground="#060")
            core.bring_to_front(self)

        threading.Thread(target=work, daemon=True).start()
        wait()

    def ok(self):
        name = self.name.get().strip()
        if not core.channel_name_ok(name):
            return messagebox.showerror(TITLE, "Channel name: Latin letters and digits, no spaces, starts with a letter.", parent=self)
        folder = core.channel_dir(name)
        if os.path.exists(folder):
            return messagebox.showerror(TITLE, "This channel already exists:\n" + folder, parent=self)
        if "Ru" not in self.signed and not messagebox.askyesno(
                TITLE, "The Russian YouTube channel is not signed in. Create the channel anyway?\n"
                       "(You can sign in later from SmmPublisher.)", parent=self):
            return
        for sub in ("_Settings", "Sources", "Episodes"):
            os.makedirs(os.path.join(folder, sub), exist_ok=True)
        ctx = {"kind": "Channel", "channel": name}
        level = core.channel_file(name)
        langs = [l for l in core.LANGS if self.lang_on[l].get()]
        core.save_override(ctx, level, ["PublishSettings", "Languages"], langs)
        for lang in core.LANGS:
            core.save_override(ctx, level, ["Tags" + lang], self.tags[lang].get().strip())
        core.save_override(ctx, level, ["FragmentDisclamer"], self.disclaimer.get("1.0", "end-1c").strip())
        for lang, store in self.signed.items():
            dest = core.publish_token_file(name, lang)
            os.makedirs(os.path.dirname(dest), exist_ok=True)
            shutil.move(store, dest)
        self.answered = True
        core.answer(self.req_id, {"n": name, "f": "Channel_" + name})
        self.destroy()

    def cancel(self):
        if not self.answered:
            self.answered = True
            core.answer(self.req_id)
        for store in self.signed.values():
            try:
                os.remove(store)
            except OSError:
                pass
        self.destroy()


def handle(svc, kind, parts):
    # CNCH_REQ id project | CNCH_DONE id channel pm_folder
    if kind == "CNCH_REQ":
        ChannelWindow(svc, parts[1])
    elif kind == "CNCH_DONE" and len(parts) >= 4:
        core.index_add(parts[3], "Channel", parts[2], core.channel_dir(parts[2]))
        svc.show_message(TITLE, f"Channel '{parts[2]}' created:\n{core.channel_dir(parts[2])}\n\n"
                                "Next: open the Template project and run CreateNewSource.", error=False)
