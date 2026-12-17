# DaVinci Resolve pipeline plugins

Spec: Notion "Production Pipeline" (Workflow, Workflow Translate, Files and Folders, Settings, Cutlist, Plugins,
Template structure). README.md has the overview.

## Layout
- `Pipeline/` - `pipeline_service.pyw` (the one background service; `PLUGIN_MODULES` maps plugin folder -> module),
  `pipeline_core.py` (paths, settings hierarchy, ProjectIndex, Status, Usage, Cutlist, marker protocol, Tk helpers,
  OpenAI text helper), `transcripts.py` (faster-whisper transcripts of Cutlist clips, Cutlist sync).
- `<Plugin>/` - `<Plugin>.lua` (menu script, self-contained: the sandboxed Lua can't load shared files) and
  `<module>.py` with `PREFIXES`, `TITLE`, `handle(svc, kind, parts)`.
- `install.ps1` - the only installer (menu scripts -> `Fusion\Scripts\Utility\ProductionPipeline`, a submenu of
  Workspace > Scripts). Run after every change.

## Rules
- Channel / source / episode data lives in `Channel_<name>/ChannelMetadata.json` (`_Sources/ChannelMetadata.json` for
  common sources): read via `core.settings` / `core.read_publish` / `core.get_localization`, write via `core.save_override`,
  `core.update_publish`, `core.set_localization`, `core.update_meta` (lock file + atomic). No ChannelSettings.json,
  SourceOrEpisodeSettings.json, Publish.json or ProjectIndex.json any more (migrated to *.bak by `core.migrate_all`).
  localized / coverCreated / subtitlesCreated / publishInfo.youtube: only VideoLocalizer / YoutubeCover / AutoSubtitles /
  SmmPublisher write them.
- Track names only from `TrackNames` (PascalCase, Template structure page); plugins don't invent tracks.
- No OS paths outside `pipeline_core.Paths`; data paths via `core.to_rel` / `core.to_abs`.
- Plugin defaults: `core.plugin_config(PLUGIN, DEFAULTS, ctx)` / `core.save_plugin_config`; content settings
  (Title<Lang>, Tags<Lang>, FragmentDisclamer, PublishSettings) top level, written with `core.save_override`.
- Language of the active timeline: `Timeline_En` -> En, else `Pipeline.MainLanguage` (Ru).
- Answers to Lua: `core.answer(req_id, {letter: text})`; Lua reads them with `payload(res, letter)` (4-digit chunks).
- Paid calls -> `core.add_usage`, finished steps -> `core.mark_step` (episodes only).
- Source media (videos in Sources/, files on the timelines, anything the user downloaded or added) is read-only:
  never re-encode, replace, rename, move or delete it - neither in plugin code nor by hand while working. Report a
  problem (e.g. a VP9 file the free Resolve can't render) and let the user decide; prevent it upstream instead
  (YoutubeVideoDownloader picks H.264 at download time).

## Testing without Resolve
Point `core.Paths.PLUGINS` to a temp folder with `Plugins/Pipeline/BasePluginDefaultSettings.json`
(`ChannelsProjectsRoot` = temp), create the windows with a fake service (`root`, `later`, `show_message`), set the
fields, call `ok()`, decode the queue markers. Lua syntax: `fuscript.exe -l lua` with `loadfile`.
faster-whisper gets numpy audio (its PyAV decoder breaks with the installed av).

## Not yet verified in real Resolve
ExportProject/ImportProject(path, name) round trip, LoadProject from a script, AppendToTimeline with
startFrame/endFrame from a source in seconds, Text+ labels longer than the standard title length (made of pieces).
VideoLocalizer: Timeline:DuplicateTimeline + emptying it, MediaPool:DeleteTimelines, copying a Text+ by its inputs
(GetInputList / SetInput), TimelineItem:GetClipEnabled for muted audio clips.

## User preferences
Keep answers short, one solution. Tool waits/timeouts max 5 s (except ffmpeg renders).
