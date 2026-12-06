# YouTube Cover for DaVinci Resolve (free edition)

> **Pipeline:** installed by `../install.ps1` and run by PipelineService (see `../README.md`).
> Files and settings: `Documents\DaVinci\Plugins\YoutubeCover\` (`BasePluginDefaultSettings.json`), queue:
> `Documents\DaVinci\Queue`, log: `Documents\DaVinci\Logs\service.log`. Per-plugin install steps, tasks and
> paths below are outdated where they differ.

Puts a title over the **first frame** of the timeline in the YouTube Cover Editor look (Montserrat Black,
white Sentence case text (only the first word capitalized), red box behind each line), so the first frame of the video can be used as the YouTube
cover and no separate thumbnail has to be made.

## Requirements

- Windows, DaVinci Resolve 21 (free or Studio).
- Python 3 from [python.org](https://www.python.org/downloads/windows/) with **tcl/tk** (default installer options).
- The font set in the form installed in Windows (default **Montserrat Black**).

## Installation

```powershell
powershell -ExecutionPolicy Bypass -File .\install.ps1
```

| What | Where |
|---|---|
| Resolve script | `%APPDATA%\Blackmagic Design\DaVinci Resolve\Support\Fusion\Scripts\Utility\YouTube Cover.lua` |
| Background helper | `%USERPROFILE%\Documents\YouTubeCoverResolve\cover_service.pyw` |
| Autostart | Task Scheduler task `YouTube Cover for Resolve` (at sign-in, relaunched every 5 minutes if it stopped) |
| Settings | `%USERPROFILE%\Documents\YouTubeCoverResolve\config.json` |
| Exchange folder | `%USERPROFILE%\Documents\YouTubeCoverResolve\queue` |
| Helper log | `%USERPROFILE%\Documents\YouTubeCoverResolve\service.log` |

To update after code changes, run `install.ps1` again (settings are kept).

### Uninstall

```powershell
Unregister-ScheduledTask -TaskName "YouTube Cover for Resolve" -Confirm:$false
Get-CimInstance Win32_Process -Filter "Name='pythonw.exe'" | ? { $_.CommandLine -like "*cover_service.pyw*" } | % { Stop-Process -Id $_.ProcessId }
Remove-Item "$env:APPDATA\Blackmagic Design\DaVinci Resolve\Support\Fusion\Scripts\Utility\YouTube Cover.lua"
Remove-Item "$env:USERPROFILE\Documents\YouTubeCoverResolve" -Recurse
```

## User guide

1. Open the timeline, choose **Workspace > Scripts > YouTube Cover**.
2. Type the title (**Enter** = forced line break, **Ctrl+Enter** = create; Ctrl+V works on the Russian layout
   too, plus a right-click menu). Long titles are wrapped automatically into even lines.
3. Adjust the style if needed (remembered for next time; **Reset style** = default look):
   font, font style, letter case (Sentence case / Title Case / UPPERCASE / As typed), text / box / outline colors, size, line spacing, max characters per line,
   box opacity, padding X/Y, corner rounding, outline thickness, vertical position, **Cover length (frames)**
   (default 1).
4. **Create cover**: the title is placed at the timeline start on the top video track **Cover**. Running it
   again replaces the cover. The title is also saved on the timeline (red marker "YouTube title") for
   **SmmPublisher**, with only the first word capitalized (names and acronyms like YouTube, AI are kept).

Subtitles made by **Auto Subtitles** are kept off the cover frames: the first subtitle is re-created to start
right after the cover (and Auto Subtitles itself leaves the cover frames free).

After uploading, pick the first frame as the thumbnail in YouTube's frame selector.

## How it works

The free Resolve's Lua sandbox has no file I/O, processes, HTTP or UI, so the form is shown by the helper:
the script writes a `COVER_REQ` line to Resolve's log (`printerr`), the helper tails
`%APPDATA%\Blackmagic Design\DaVinci Resolve\Support\logs\ResolveDebug.txt`, shows the form and answers with
tiny marker WAVs in the queue whose names carry the percent-encoded title and style (read with
`MediaStorage:GetFileList`). The Text+ title is built past the end of the timeline
(`InsertFusionTitleIntoTimeline` is a ripple insert, so a second insert cuts it to length), styled through its
Fusion comp and moved to the timeline start with `Timeline:MoveItems`.
