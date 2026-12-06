# AiVideoReconstructor for DaVinci Resolve (free version)

> **Pipeline:** installed by `../install.ps1` and run by PipelineService (see `../README.md`).
> Files and settings: `Documents\DaVinci\Plugins\AiVideoReconstructor\` (`BasePluginDefaultSettings.json`), queue:
> `Documents\DaVinci\Queue`, log: `Documents\DaVinci\Logs\service.log`. Per-plugin install steps, tasks and
> paths below are outdated where they differ.

Selected timeline clips → faster-whisper subtitles (time marks from the first clip's start) → OpenAI scenario
(keep / rewrite words) → HeyGen `POST /v3/videos` with `engine: {type: "avatar_iii"}` per scene →
download into the run folder → Lua places video on the track below the clips, audio on a free track.

## Files
- `AiVideoReconstructor.lua` - Resolve script (Workspace > Scripts). Reads selection with
  `Timeline:GetSelectedClips()` (Resolve 21.0.4+, fallback `GetCurrentVideoItem`), checks clips are contiguous
  on one track, sends `AIVR_REQ` via `printerr`, waits for queue markers, imports and places the videos.
  Track below: `AddTrack("video", {index = track})`; if that index option is ignored, falls back to the top track.
- `aivr_service.pyw` - background helper (scheduled task, pythonw). Tails ResolveDebug.txt, opens the window
  (mode, avatar, voice, run, start-from step, "only this step"), runs the steps in a thread, answers with markers
  `res_<id>_aNNNN_<chunk>.wav` (percent-encoded `base\x1etrack\x1fframe\x1emax\x1epath\x1etext...`).
- `ai_reconstructor.py` - all steps (incl. verbatim subtitles) + CLI (`new/extract/scenario/generate/download/place/status/avatars/voices`).
  Each step only reads/writes JSON in the run folder, so any step can be re-run alone.
- `install.ps1` - copies to `Documents\AiVideoReconstructorResolve\` and Resolve's Scripts\Utility,
  restarts the helper. **Run it after every change.**

## Decisions
- HeyGen access `heygen_access`: "api_key" (x-api-key, USD wallet) | "oauth" (Bearer, web-plan credits; REST v3 accepts it -
  verified: /v3/users/me shows subscription credits). OAuth: discovery at mcp.heygen.com/.well-known/oauth-authorization-server,
  issuer api2.heygen.com, dynamic registration (returns shared "HeyGen MCP Default" client, grants code+refresh only - no device
  flow), PKCE S256, redirect http://127.0.0.1:53682/callback, resource=https://mcp.heygen.com/mcp/v1, token 10 days, refreshed
  5 min before expiry. Cloudflare blocks Python's default UA (error 1010) -> UA header on every HeyGen call. All HeyGen calls go
  through heygen_auth(cfg).
- Frame "Auto (avatar)" (default): look preferred_orientation / image size -> 16:9 or 9:16; AI actor -> timeline.
- voice_speed: fixed 0.5-1.5 or empty = tempo; voice_settings only sent with an explicit voice_id.
- `scene_background` (default off): only then a HeyGen avatar gets background.png from the Scene prompt + remove_background.
- actor_cache.json (APP_DIR): images[actor_key(prompts, format, frame)] -> actor.png path; assets[image sha] -> HeyGen
  asset; looks[asset] -> photo avatar (checked with GET look before reuse); last{actor.png, look} = last used.
  New actor / new photo avatar only after confirm(question) -> yes (window: askyesno from the worker via JobWindow.confirm;
  CLI: input or --yes); No keeps the last one. CONFIRMED set skips the 2nd question in the run that just drew the actor.
- ONE HeyGen video per run (`whole_take`: scene texts joined, <break>s stripped unless `keep_pauses`, gestures in order
  in one motion_prompt, most common expressiveness, voice_settings.speed from subtitles.json rate_median ÷
  verbatim_reference_sps). Job key "all" -> videos\video.mp4 -> one placement item; old per-scene runs still place.
  Dry run draws no image.
- Delivery analysis (verbatim): measure_cue (tempo syl/s, pitch range p10..p90 st, stretched words, fading end,
  HNR/jitter/shimmer), stressed() = loud or F0 peak (not last word), top 2; detect_events (AST, sigmoid, 1 s windows,
  EVENT_GROUPS); classify_emotion (DUSHA HuBERT for ru — no preprocessor_config, falls back to hubert-large-ls960-ft
  extractor; LABEL_n -> DUSHA_LABELS); tags -> 2nd SRT line and `\t[tags]` in the OpenAI lines.
- Verbatim subtitles (`cfg.verbatim`, `step_extract_verbatim`): large-v3, suppress_tokens=[], VERBATIM_PROMPTS, words ->
  merge_stutters -> split_cues -> Prosody (parselmouth to_pitch/to_intensity) -> intonation (last 0.3 s F0 / line F0) and
  stressed (word dB vs other words) -> segments with `text` (marked) and `spoken` (for TTS; text_with_pauses joins them).
  SRT to Projects\<project>\<timeline> verbatim.srt; answer header field 3 = SRT path -> Lua place_srt (ImportMedia +
  AppendToTimeline, retry trackIndex=1, else manual message). Scenario prompt gets VERBATIM_RULES + per-scene "intonation".
  Not yet verified in real Resolve: AppendToTimeline for an SRT media pool item; real large-v3 output with fillers.
- Production brief (format, frame, actor/scene prompts, engine) feeds step 2; OpenAI returns `actor`, `scene` and per-scene
  setting/emotion/gestures/expressiveness; `motion_prompt` = gestures + emotion. HeyGen: motion_prompt/expressiveness are
  Avatar IV only (Avatar III ignores), "AI actor" = OpenAI image (`image_model`, default gpt-image-2) uploaded via
  `POST /v3/assets` and animated with `type: "image"` + avatar_iv. A 400 about motion_prompt → resend without it.
- AI actor + Avatar III: actor.png -> asset -> `POST /v3/avatars {type: photo}` -> poll `GET /v3/avatars/looks/{id}` -> look id
  cached in heygen_jobs.json `assets.actor_look`. Window has Save (collect() -> config.json).
- Usage (`usage.json`): openai_post records `usage` tokens per model (USAGE_RUN set by steps 2/3); HeyGen money =
  wallet `GET /v3/users/me` balance at step 3 start vs after steps 3/4; counters for videos, seconds, photo avatars.
- Pauses: keep mode = word gaps from step 1 (`words` in subtitles.json) → `<break time="Xs"/>`; `clean_breaks` normalizes.
- OpenAI key: set in Settings and saved in config.json (OPENAI_API_KEY env is a fallback); install.ps1 has no OpenAI param.
- Scenario JSON from OpenAI groups subtitle ids (`from`/`to`); keep mode rebuilds text from the original
  segments, so words can't change. `normalize_scenes` repairs gaps/overlaps. First scene starts at 0.
- HeyGen Idempotency-Key + a signature per scene: re-running step 3 doesn't pay twice for unchanged scenes.
- Aspect ratio from the timeline (9:16 if height > width).

## Not yet verified on the machine
GetSelectedClips return shape in Lua, GetSourceStartTime units, AddTrack index option, HeyGen Avatar III
with the user's avatar. Test step by step (README "Test each step separately").

## User preferences
Keep answers short, one solution, no questions back. Tool waits/timeouts max 5 s (except ffmpeg renders).
