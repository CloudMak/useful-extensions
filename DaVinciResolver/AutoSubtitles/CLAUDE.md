# Auto Subtitles for DaVinci Resolve (free version)

> **Pipeline:** installed by `../install.ps1` and run by PipelineService (see `../README.md`).
> Files and settings: `Documents\DaVinci\Plugins\AutoSubtitles\` (`BasePluginDefaultSettings.json`), queue:
> `Documents\DaVinci\Queue`, log: `Documents\DaVinci\Logs\service.log`. Per-plugin install steps, tasks and
> paths below are outdated where they differ.

One-click subtitles for the free DaVinci Resolve, styled like Maksim's Kdenlive "Default" style
(Arial 72 bold, white, black box per line, bottom centre on 1080x1920 Shorts).

## Files
- `Auto Subtitles.lua` - Resolve script (Workspace > Scripts). Renders the whole timeline audio to a WAV
  (audio-only render job, Deliver settings restored after), writes `AUTOSUBS_REQ` to Resolve's log via
  `printerr`, waits for the answer, builds one Text+ title per cue on the video track "Subtitles"
  (old titles there are replaced, frames of the "Cover" track are kept free).
- `Auto Subtitles - Style.lua` - opens the style/settings dialog in the helper.
- `subs_service.pyw` - background helper (pythonw, autostarts with Windows via a scheduled task).
  Tails `%APPDATA%\Blackmagic Design\DaVinci Resolve\Support\logs\ResolveDebug.txt`, transcribes with
  faster-whisper, answers with tiny marker WAVs in the queue (names carry percent-encoded cues/style;
  Lua reads them with `MediaStorage:GetFileList` because the free Resolve's Lua has no file I/O).
- `install.ps1` - copies the scripts to Resolve's Scripts folder and the helper to
  `Documents\AutoSubtitlesResolve\`, restarts the helper. **Run it after every change.**

## Runtime data (`Documents\AutoSubtitlesResolve\`)
`config.json`, `service.log`, `queue\`, `audio\`, `models\` (faster-whisper models), `last_render.wav`
(audio of the last run, for checking what the render contained). SRT copies go to
`Videos\Projects\<project>\<timeline>.srt`.

## History / decisions
- Speech in clips between voice-over parts was skipped. Fix: `level_audio` evens out loudness, and
  `transcribe` cuts the whole timeline into <=25 s chunks at the quietest points (`split_chunks`) and
  sends every non-silent chunk to Whisper with `vad_filter=False`, `no_speech_threshold=None`,
  `condition_on_previous_text=False`. Requirement: subtitles must contain ALL speech of the timeline.
- "Audio render failed: could not start" after deleting subtitles and running again. Cause unknown
  (nothing in Resolve's log). Workaround: `render_audio` opens the Deliver page, checks each step and
  retries 4 times; the error now names the failing step. Not yet confirmed fixed.

- Subtitles started late when a long label title sat on the "Cover" track at the timeline start: the
  whole label was treated as cover frames. Now only a Cover-track title of <=2 s at the start is kept
  free (the real cover is 1 frame by default); for a longer one only its first frame is kept free.

## Testing
Load `subs_service.pyw` with exec into a module, convert audio with ffmpeg
(`C:\Users\admin\AppData\Local\Microsoft\WinGet\Packages\Gyan.FFmpeg_...\bin\ffmpeg.exe` is on PATH),
call `transcribe(cfg, model_dir, wav, report, cancel_event)` + `build_cues`, write results to a UTF-8 file
(console output garbles Cyrillic). Voice-over WAVs for tests: `Videos\Projects\5.3 vission is narrowed by extortion\`.

## User preferences
Keep answers short, one solution, no questions back. Tool waits/timeouts max 5 s (except ffmpeg renders).
