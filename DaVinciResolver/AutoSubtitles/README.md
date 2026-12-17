# Auto Subtitles for DaVinci Resolve (free edition)

> **Pipeline:** installed by `../install.ps1` and run by PipelineService (see `../README.md`).
> Files and settings: `Documents\DaVinci\Plugins\AutoSubtitles\` (`BasePluginDefaultSettings.json`), queue:
> `Documents\DaVinci\Queue`, log: `Documents\DaVinci\Logs\service.log`. Per-plugin install steps, tasks and
> paths below are outdated where they differ.

One click subtitles for the free DaVinci Resolve, where **Timeline > AI Tools > Create Subtitles from Audio**
is Studio-only. The timeline audio is transcribed locally with [faster-whisper](https://github.com/SYSTRAN/faster-whisper)
and every subtitle becomes a styled **Text+** title on a video track named **Subtitles**.
An `.srt` copy is saved to `<SRT output root>\Projects\<project name>\<timeline name>.srt`.

Default style = the Kdenlive style of the exposé Shorts: Arial Bold, white text, opaque black box behind each
line, bottom centre (1080x1920).

## Requirements

- Windows, DaVinci Resolve 21 (free or Studio).
- Python 3 from [python.org](https://www.python.org/downloads/windows/) with **tcl/tk** (default installer options).
- ~1.5 GB disk for the default `medium` model (downloaded on the first run).

## Installation

```powershell
powershell -ExecutionPolicy Bypass -File .\install.ps1
```

The installer:

| What | Where |
|---|---|
| Resolve scripts | `%APPDATA%\Blackmagic Design\DaVinci Resolve\Support\Fusion\Scripts\Utility\Auto Subtitles.lua`, `Auto Subtitles - Style.lua` |
| Python package | `faster-whisper` (pip, only if missing) |
| Background helper | `%USERPROFILE%\Documents\AutoSubtitlesResolve\subs_service.pyw` |
| Autostart | Task Scheduler task `Auto Subtitles for Resolve` (at sign-in, relaunched every 5 minutes if it stopped) |
| Settings | `%USERPROFILE%\Documents\AutoSubtitlesResolve\config.json` |
| Models | `%USERPROFILE%\Documents\AutoSubtitlesResolve\models\<model>` |
| Exchange folders | `...\AutoSubtitlesResolve\queue`, `...\AutoSubtitlesResolve\audio` |
| Helper log | `...\AutoSubtitlesResolve\service.log` |

To update after code changes, run `install.ps1` again (settings are kept).

### Uninstall

```powershell
Unregister-ScheduledTask -TaskName "Auto Subtitles for Resolve" -Confirm:$false
Get-CimInstance Win32_Process -Filter "Name='pythonw.exe'" | ? { $_.CommandLine -like "*subs_service.pyw*" } | % { Stop-Process -Id $_.ProcessId }
Remove-Item "$env:APPDATA\Blackmagic Design\DaVinci Resolve\Support\Fusion\Scripts\Utility\Auto Subtitles*.lua"
Remove-Item "$env:USERPROFILE\Documents\AutoSubtitlesResolve" -Recurse
```

## User guide

### Create subtitles

**Workspace > Scripts > Auto Subtitles.** A small window shows the progress (model download on the first run,
then transcription); when it closes, the subtitles are on the timeline. Running it again replaces them.

**Place subtitles on** (AutoSubtitlesStyle, Transcription section):
- **Text+ in one Fusion clip** (default) - ONE clip on the **Subtitles** video track from the timeline start (a black
  host video made by the service, `<timeline>.subtitles.mp4` in the episode's Subtitles folder, placed with
  AppendToTimeline: no ripple insert, nothing built after the end). Its Fusion comp ignores the picture: transparent
  Background, then per subtitle a Text+ with the plugin's style merged on top, shown only from its start to its end.
  Exactly the old Text+ look; AutoSubtitlesStyle restyles every Text+ inside the clip.
- **Subtitle track** - Resolve's own subtitle track **SubtitlesVideo**: one SRT import. The look is the track style,
  set by hand (Resolve's scripting API can't reach it), so it differs from Text+. SmmPublisher burns an enabled
  subtitle track into the render.
- **Text+ titles one by one** - one Text+ title per subtitle (the old way; inserting many titles crashed Resolve).

Before placing (and in AutoSubtitlesStyle on **Apply**) the settings are checked and the plugin's values applied
where they differ: the project subtitle limits (max characters per line, max seconds per subtitle), the
SubtitlesVideo track (created, named, switched on, unlocked) and the other mode's track is switched off (not deleted).
Run AutoSubtitlesStyle once in the Template project to set the Template up the same way.

No subtitles are placed while a clip lies on the **TextFillers** track (a text slide is on screen): a subtitle inside
such a clip is dropped, one that overlaps it is cut at the clip's edge, and one cut in two keeps its longer part.

### Change the style

**Workspace > Scripts > Auto Subtitles - Style** opens the settings window:

- **Style**: font, font style, size, text color, background box (color, opacity, padding X/Y, corner rounding),
  outline, vertical position. **Reset style to Kdenlive default** restores the default look.
- **Transcription**: language (`auto` = detect), model (`tiny` ... `large-v3`), max characters per line,
  max lines, max seconds per subtitle, UPPERCASE, **Numbers as words** (off by default: `5` -> `пять`,
  `2,5%` -> `две целых пять десятых процентов`, in the subtitle language; tokens like `3-х`, `COVID-19` stay;
  needs `num2words`, installed by `install.ps1`), SRT output root.

**Apply to subtitles** saves the settings and restyles every title on the **Subtitles** track at once; the next
Auto Subtitles run uses them too. A single title can still be fine-tuned by hand in the Inspector.

## How it works

The free Resolve's Lua sandbox has no file I/O, processes or HTTP, so:

1. `Auto Subtitles.lua` renders the timeline audio with an audio-only render job (16-bit WAV) into
   `...\AutoSubtitlesResolve\audio` and restores the Deliver settings (format, render mode, video export on).
2. It writes an `AUTOSUBS_REQ` line to Resolve's log (`printerr`); the helper tails
   `%APPDATA%\Blackmagic Design\DaVinci Resolve\Support\logs\ResolveDebug.txt`.
3. The helper transcribes with word timestamps, groups words into cues (line length, line count, max duration,
   pauses and sentence ends), balances two-line cues, writes the SRT, and answers with tiny marker WAVs in the
   queue whose names carry the percent-encoded style and cues; Lua reads them with `MediaStorage:GetFileList`.
4. Lua creates the titles past the end of the timeline. `InsertFusionTitleIntoTimeline` is a ripple insert with
   the standard 5 s duration, so each next title is inserted inside the previous one, which cuts it to length;
   leftover pieces are deleted, each title is styled through its Fusion comp (`TextPlus` inputs) and moved
   onto the **Subtitles** track with `Timeline:MoveItems`.

Subtitles longer than the standard title duration (5 s) are shortened to it; keep **Max seconds per subtitle**
below that.

Model files come from Hugging Face (`Systran/faster-whisper-<model>`), downloaded in 16 parallel ranges over
IPv4 (`force_ipv4` in `config.json`): on some networks the IPv6 route to the HF CDN stalls and a single
connection is throttled.
