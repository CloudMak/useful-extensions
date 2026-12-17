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
- Whisper still stopped early inside a chunk where another voice started (clip speech 0-10 s, then the
  narrator 10-19 s was dropped). Fix: `speech_gaps` finds word-less spans >= 1 s of a chunk that still have
  >= 0.5 s of loud 0.1 s frames, and each is transcribed again on its own; its words are merged in.
- 2026-12-08 Resolve crashed (dump in logs\LogArchive, nothing in the logs) ~28 inserts into placing 62 subtitles:
  `InsertFusionTitleIntoTimeline` back to back while the viewer redraws each new title. Mitigation (not proven):
  wait 0.2 s after every insert, 1 s every 10, 0.5 s after the cutting insert; playhead back to the user's
  position before styling/moving, 0.3 s pause every 10 moves.
- "Could not insert a Text+ title (subtitle 1)": Resolve keeps the playhead at the timeline end at most, so a
  stage at end + 10 s put the first title at the end (left behind on V1). Titles are now staged from
  `GetEndFrame()` itself (same fix in every script that builds Text+ past the end); a stray title after the
  original end is deleted on failure.
- Second crash 11:37 with the pauses in place, again after ~26 inserts -> the cause is the chain length, not
  the speed: every insert inside the previous title leaves a leftover piece (copy of the Fusion comp). Now
  titles are built in batches of `BATCH` (8): build, cut, delete leftovers, style + move to Subtitles, next.
- 2026-12-09: Resolve stopped the playhead on the LAST FRAME (end - 1), not the end -> the insert cut the user's
  last clips. Now `add_spacer` lays a silent 3 min WAV (`spacer.wav`, made by the service) 1 s after the end on
  audio track 1, titles are built 2 s after the old end inside its span, every insert first checks the playhead
  is exactly where wanted (else nothing is inserted), and `remove_build_area` deletes everything after the old
  end + the spacer clip. Other scripts that build Text+ at the end only insert when the playhead is exactly there.
- Still crashed (15:58, ~37 inserts) -> placement modes (`placement`): "fusion" (default) = ONE black host clip
  (`make_host`, ffmpeg) appended at the timeline start on Subtitles, its Fusion comp = transparent Background +
  per cue Text+ (same `style_tool`) through a Merge whose Blend is keyed 0/1 at the cue's frames
  (AddModifier "BezierSpline"; comp frames = COMPN_GlobalStart + offset from the clip start); "track" = SRT on
  Resolve's subtitle track SubtitlesVideo (look = track style, API can't set it; AppendToTimeline ignores
  recordFrame for subtitles -> MoveItems to the first cue); "textplus" = old per-title inserts.
  Checked in Resolve's console (2026-12-09): (1) the Edit page plays the RAW clip (black) unless the comp's MediaIn
  feeds the output -> MediaIn joins through a Merge with Blend 0; with that the frame is transparent + text.
  (2) AddModifier("Blend","BezierSpline") leaves its own key (value 1 at the current time, frame 0) -> every
  subtitle faded in from frame 0 and they piled up; SetKeyFrames(keys, true) does NOT replace keys (returns
  nothing), so every foreign key is overwritten with SetInput (0 outside the cue, 1 inside).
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
