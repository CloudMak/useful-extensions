# DaVinci Resolve production pipeline (free Resolve)

Plugins for the Shorts pipeline described in Notion **Production Pipeline** (Workflow, Files and Folders, Settings,
Cutlist, Plugins, Template structure). All of them run through one background service.

| Menu (Workspace › Scripts › ProductionPipeline) | Folder | What it does |
|---|---|---|
| CreateNewChannel | `CreateNewChannel/` | `Channel_<name>` folder, ChannelSettings, YouTube sign-in per language, Project Manager folder |
| CreateNewSource | `CreateNewSource/` | `Sources/S001_<slug>` + Resolve project from Template (`.drp` import, Template untouched) |
| YoutubeVideoDownloader | `YoutubeVideoDownloader/` | yt-dlp into the Source folder, link + author saved, clip on the `Source` track |
| CreateNewEpisode | `CreateNewEpisode/` | episode folder, Cutlist.xml, transcripts, Resolve project, clips on `SourceFragments`, labels on `Labels` |
| FishVoiceover | `FishVoiceover/` | fish.audio voiceover (drama-3, voice per language, Improve with AI) on `NarratorVoice` |
| VideoFiller | `VideoFiller/` | from the playhead to the next picture clip (or to the end of the audio): N-second pieces of `_Shared/Fillers` on `VideoFillers`; Pexels mode: associative photos / videos by the subtitles (OpenAI + pexels.com), files in `<episode>/VideoFillersPexels`, re-used by VideoLocalizer |
| TextFiller | `TextFiller/` | text over the whole length of the selected audio, Text+ on a dark background (presets, sliders, 9:16 preview, text from a NarratorVoice marker) on `TextFillers` |
| AiVideoReconstructor | `AiVideoReconstructor/` | HeyGen reconstruction on the `ReconstructedFragments` tracks, Cutlist + Usage |
| AutoSubtitles, AutoSubtitlesStyle | `AutoSubtitles/` | faster-whisper subtitles on `Subtitles` |
| YoutubeCover | `YoutubeCover/` | cover title from SourceOrEpisodeSettings (saved back when edited) on `Cover` |
| SmmPublisher | `SmmPublisher/` | texts + channel of the timeline's language, render, -14 LUFS, YouTube upload, Status.json |
| ClipDubber | `ClipDubber/` | translated dub of a fragment fitted to its length (phrases from transcript words, OpenAI, Fish, atempo) on `SourceFragmentsTranslation`; `dub_clip()` for VideoLocalizer |
| ChannelManager | `ChannelManager/` | list of the channel's episodes with the state of every language (localized, cover, subtitles, published, subtitles uploaded); opens an episode + language and starts YoutubeCover / AutoSubtitles / VideoLocalizer / SmmPublisher; edits the metadata of a published video; links a video published another way to an episode + language; opens an episode in Resolve, edits its title / tags (node `title` / `tags`), marks it for deletion (`markedForDeletion` in the episode node, struck-through row) |
| VideoLocalizer | `VideoLocalizer/` | Workflow Translate: `Timeline_<Lang>` from the main timeline - translated meta, narrator voice-over (later clips shift), ClipDubber dubs, original speech -15 dB, labels, translated text slides, cover, subtitles from the translated text |

## Install (Windows)

```powershell
powershell -ExecutionPolicy Bypass -File .\install.ps1 [-OpenAiKey sk-...] [-FishKey ...] [-HeyGenKey ...]
```

Run it again after every change. It copies `Pipeline\` to `Documents\DaVinci\PipelineService\`, every plugin's
`*.py` to `Documents\DaVinci\Plugins\<Plugin>\`, the `*.lua` menu scripts to Resolve's `Fusion\Scripts\Utility\ProductionPipeline` (submenu),
carries over the settings of the old per-plugin installs once (`Documents\FishVoiceoverResolve`, ...), replaces their
five scheduled tasks with one (`DaVinci Pipeline for Resolve`) and installs `yt-dlp` / `faster-whisper` if missing.
Log: `Documents\DaVinci\Logs\service.log`.

## How it works

The free Resolve's Lua has no file I/O, processes, HTTP or UI. Each menu script writes
`<PREFIX>_REQ\t<id>\t...` into Resolve's log (`printerr`); `pipeline_service.pyw` tails
`ResolveDebug.txt`, acks, and hands the line to the plugin module owning the prefix (`CNCH`, `CNSRC`, `CNEP`, `YTDL`,
`FISHVO`, `AIVR`, `AUTOSUBS`, `COVER`, `PUBLISH`). The answer comes back as tiny WAV files in
`Documents\DaVinci\Queue` whose names carry percent-encoded data (`res_<id>_<k><NNNN>_<chunk>.wav`, then
`res_<id>_end`), read by Lua with `MediaStorage:GetFileList`. Scripts report results with `<PREFIX>_DONE` lines.

`Pipeline/pipeline_core.py` is the shared library: OS paths (the only place with them), the settings hierarchy
`BasePluginDefaultSettings → GeneralSettings → ChannelSettings → SourceOrEpisodeSettings` (a level stores only what
it changes, empty = inherited), `ChannelMetadata.json` per channel (channel settings, sources, episodes, their texts per language and YouTube publications; replaces ChannelSettings / SourceOrEpisodeSettings / Publish / ProjectIndex), `Status.json`, `Usage.json`,
`Cutlist.xml`, the marker protocol and UI helpers. `Pipeline/transcripts.py` makes `Transcripts/<ClipId>.json` and
syncs the Cutlist with `SourceFragments`.

Paths stored in data (Cutlist, ProjectIndex) are relative to `ChannelsProjectsRoot` (set per machine in
`Plugins\Pipeline\BasePluginDefaultSettings.json`), so the data can move to another machine (Mac later).
