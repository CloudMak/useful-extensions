# AiVideoReconstructor for DaVinci Resolve (free version)

> **Pipeline:** installed by `../install.ps1` and run by PipelineService (see `../README.md`).
> Files and settings: `Documents\DaVinci\Plugins\AiVideoReconstructor\` (`BasePluginDefaultSettings.json`), queue:
> `Documents\DaVinci\Queue`, log: `Documents\DaVinci\Logs\service.log`. Per-plugin install steps, tasks and
> paths below are outdated where they differ.

Reconstructs real video with an AI avatar video: subtitles from the selected clips → OpenAI scenario
(scenes, actor, setting, mimics, gestures, real pauses) → AI actor image → HeyGen videos → saved to the
project folder → placed on the video track below the clips.

## HeyGen access (Settings → HeyGen access)
- **Web plan (sign in, plan credits)** — click **Sign in to HeyGen**, then **Allow** in the browser. Videos are billed in your
  web plan's credits (Creator: 600/month; Avatar III ≈ 3 credits/min). Needs an active web plan. The sign-in lasts 10 days and
  renews itself; **Sign out** revokes it. Tokens: `Documents\AiVideoReconstructorResolve\heygen_oauth.json`.
- **API key (USD wallet)** — the HeyGen API key; billed per second from the prepaid wallet at platform.heygen.com.
Settings shows the account and its balance for the selected mode. Command line: `python $a login`, `python $a account`.

## Install
```powershell
cd C:\Users\admin\source\repos\useful-extensions\DaVinciResolver\AiVideoReconsructor
.\install.ps1 -HeyGenKey <heygen key>
```
Needs Python 3 (python.org), FFmpeg on PATH (`winget install Gyan.FFmpeg`) and the Python modules
`faster-whisper`, `numpy`, `praat-parselmouth` — `install.ps1` installs them; by hand:
`python -m pip install faster-whisper numpy praat-parselmouth`. If one is missing, the plugin window shows which.
Run `install.ps1` again after every change.

## Use
1. Select the clips on the timeline (one after another on one video track, no gaps; Resolve 21.0.4+ —
   older versions use only the clip under the playhead).
2. **Workspace > Scripts > AiVideoReconstructor**.
3. In the window: **Keep original words** or **Rewrite words** (+ optional instructions), **Settings** →
   **OpenAI API key** (saved in `config.json`, set once).
4. **HeyGen video: actor and scene** (saved as defaults):
   - **Format** (Online webinar, Offline conference, … or type your own), **Frame**: **Auto (avatar)** = the shape of your
     HeyGen avatar's picture (Polina: landscape → 16:9; the AI actor follows the timeline), **Auto (timeline)**, Vertical 9:16, Horizontal 16:9;
   - **Speech to speech** (window → Scenario): the original voice track of the selected clips is re-spoken by HeyGen Voice (`POST /v3/models/audio/sts`) in the avatar's voice — same words, timing, pauses and emotion — and the Avatar III video lip-syncs it. No transcription (unless Verbatim is on) and no OpenAI call; the avatar's voice is cloned once into an instant voice (`sts_voices.json`); ≈ $0.12/min of speech;
   - **Emotional voice** (Settings, on by default): the scenario adds HeyGen Voice audio tags ([excited], [laughs], [whispers]...) from the delivery analysis; HeyGen Voice (`voice_model`, default heygen-voice-1) speaks the tagged text in the avatar's voice and the Avatar III video lip-syncs that audio (`audio_asset_id`). Needs a new scenario (start from step 2); falls back to the plain script on any error;
   - **Voice speed** (Settings): 0.5–1.5, or empty = follow the speaker's tempo; with **Avatar default** the plugin sends the avatar's own default voice so the speed applies;
   - **Actor prompt** and **Scene prompt** — empty = OpenAI invents them to fit the speech and the format;
   - **Avatar**: **AI actor (from prompt)** = OpenAI draws the actor in the scene (`actor.png`); or one of
     your HeyGen avatars, which keeps its own background (tick **Settings → Your HeyGen avatar: replace its background
     with the Scene prompt** to draw `background.png` instead);
   - **Engine**: **Avatar III** (cheaper) — talks without gestures/mimics; with the AI actor, `actor.png` first
     becomes a HeyGen photo avatar (made once per image, reused). **Avatar IV** — plays the scenario's gestures and mimics;
   - **Voice** (**Load from HeyGen** fills avatars and voices; the AI actor needs a voice).
   - **Save** stores all window settings; **Start** saves too.
   - The plugin remembers the last used AI actor and its HeyGen photo avatar (`Documents\AiVideoReconstructorResolve\actor_cache.json`)
     and keeps using them. A new actor is made only after a **Yes** in a confirmation window (it costs an OpenAI image +
     ~$1.32 for the HeyGen avatar): when there is no saved actor yet, when the actor/scene prompts, format or frame changed
     (**No** keeps the last actor), or when the avatar was deleted in HeyGen. Command line: answer in the console or add `--yes`.
     **Settings → Reuse the AI actor across runs** off = always draw a new one.

Pauses: in "keep" mode the speaker's real pauses (gaps between words ≥ 0.35 s) become
`<break time="Xs"/>`; in "rewrite" mode OpenAI places them.

Time marks count from the start of the first selected clip. Step 3 makes ONE HeyGen video for the whole
scenario — one continuous take with no pauses (the pauses stay in the subtitles and guide the scenario); tick
**Keep pauses in the AI video** in **Settings** to keep them as `<break>`s. The scenes' gestures go in order into one
motion prompt (Avatar IV). Step 5 places that one video at the first clip. Video goes to the track right below
the clips (a new track "AI Video" is inserted there if it is missing or taken), audio to a free audio
track, linked; the scenario text is a marker on each clip.

## Verbatim subtitles
Tick **Verbatim subtitles** (main window or **Settings**, kept by **Save**). Step 1 then transcribes word for word with
faster-whisper `large-v3` (fillers kept: `suppress_tokens=[]`, a filler-style `initial_prompt` for ru/en) and marks the delivery:

| Mark | Meaning | Rule (thresholds in **Settings**) |
|---|---|---|
| `ээ`, `мм`, `ну`, `uh`, `um` | fillers | kept as said |
| `я-я-я` | stutter | same word again within 0.4 s |
| `…` at the end of a line | pause | ≥ 0.6 s before the next line |
| ` ↗` / ` ↘` | rising / falling end of a phrase (not at a line cut by length) | F0 of the last 0.3 s ÷ F0 of the line ≥ 1.12 / ≤ 0.88; the marks themselves are in **Settings** — if Resolve doesn't show ↗/↘ (no such glyphs in Arial), use ↑/↓ |
| `CAPS` | stressed word | ≥ 6 dB louder than the line's other words (3+ letters, lines of 3+ words) |

| `ну-у`, `та-ак` | stretched word | word lasts ≥ 1.8× the speaker's usual length per letter |
| `[смех]` `[вздох]` `[кашель]` `[ах]` | sounds | AudioSet AST model, 1 s windows, threshold 0.3 |

Second subtitle line (**Delivery tags as a 2nd subtitle line**), measured per line:
`быстро`/`медленно` (syllables per second ≥ 6.5 / ≤ 3.5), `монотонно`/`живо` (pitch range ≤ 3 / ≥ 8 semitones),
`шёпот` (harmonics-to-noise < 7 dB, or the sounds model hears whispering), `напряжённо` (jitter > 0.02 or shimmer > 0.12),
`затихает` (last word ≥ 6 dB quieter), and the emotion (`радость`, `злость`, `грусть`… — Russian DUSHA HuBERT model for ru,
superb HuBERT otherwise; shown when ≥ 50 % sure). CAPS also marks a word whose pitch peaks ≥ 2.5 semitones above the
others (not the last word — that's the ↗/↘); at most 2 CAPS per line. All thresholds and both models are in **Settings**.
The sounds and emotion models need `torch` (CPU) + `transformers` (`install.ps1` installs them, ~300 MB) and download
~0.4 GB and ~1.3 GB on first use; turn them off in **Settings** to skip.

Lines split at a pause, a sentence end, 42 characters or 5 s. The SRT goes to
`<Videos>\Projects\<project>\<timeline> verbatim.srt` (and `subtitles.srt` in the run) and onto the timeline's
subtitle track at the first clip; if Resolve refuses, a message asks you to drag the SRT in by hand.
Step 2 gets the marked text and turns pauses, ↗/↘, CAPS and stutters into breaks, intonation, mimics and gestures;
in "keep" mode the avatar says the fillers and stutters, with `?` for ↗. Tempo sets the HeyGen voice speed
(`voice_settings.speed` = speaker's median syllables/s ÷ 5.5, kept within 0.8–1.25); the measured pitch range sets expressiveness.
**Test verbatim subtitles** runs only this: selected clips (or the picked run) → SRT on the timeline.
Command line: `python $a extract --run $run --verbatim`.

## What a run cost
After every step the window log shows **Spent so far**, and picking a run shows its totals
(`python $a usage --run $run` on the command line). Saved in the run's `usage.json`:
- OpenAI: calls and input/output tokens per model (scenario, actor/background image) from the API responses;
- HeyGen: videos submitted, seconds downloaded, photo avatars, and money spent = wallet balance before the
  run's first HeyGen call minus the balance after its latest one (top-ups or other HeyGen use during the run distort it).
Step 1 (Whisper) runs locally and costs nothing.

## Files of a run
`<Videos>\Projects\<project>\AiVideoReconstructor\<timeline>_<date>\`

| Step | Reads | Writes |
|---|---|---|
| 1 Extract subtitles | `clips.json` | `subtitles.json`, `subtitles.srt`, `audio\clip_NN.wav` |
| 2 Create scenario | `subtitles.json` | `scenario.json`: `actor`, `scene`, per scene `text` (with pauses), `setting`, `emotion`, `gestures`, `expressiveness`, `motion_prompt` — edit by hand if needed |
| 3 Generate actor + videos | `scenario.json` | `actor.png` or `background.png` (+ `.prompt.txt`; replace with your own image to use it), `heygen_jobs.json` (unchanged scenes are not re-submitted) |
| 4 Download video | `heygen_jobs.json` | `videos\video.mp4`, `videos.json` |
| 5 Place on timeline | `videos.json` | timeline (done by the Resolve script) |

## Test each step separately

**In Resolve:** run the script, pick the run in **Run**, choose **Start from**, tick
**Only this step (test it alone)**, **Start**. The window stays open with the log; **Open folder** shows
the step's output. Step 5 alone re-places the downloaded videos without any API calls.

**Without Resolve** (PowerShell; `$a` is the installed module):
```powershell
$a = "$env:USERPROFILE\Documents\AiVideoReconstructorResolve\ai_reconstructor.py"
$run = python $a new C:\path\clip1.mp4 C:\path\clip2.mp4 --project Test   # makes clips.json, prints the run folder
python $a extract  --run $run                       # 1
python $a scenario --run $run --mode keep           # 2  (or --mode rewrite --instructions "...")
python $a avatars; python $a voices                 # ids for Settings
python $a images   --run $run [--force]             # 3a only the actor/background image
python $a generate --run $run --dry-run             # 3  writes heygen_requests.json, sends nothing
python $a generate --run $run --scenes 1            # 3  only scene 1 = cheap HeyGen test
python $a download --run $run                       # 4
python $a place    --run $run                       # 5  prints what the Resolve script will place
python $a status   --run $run
python $a usage    --run $run                       # tokens and money spent
```
A run made with `new` has no timeline position, so step 5 in Resolve places it at the playhead.

## Runtime data
`Documents\AiVideoReconstructorResolve\`: `config.json` (OpenAI and HeyGen keys, avatars, voices, models), `service.log`, `queue\`.
Whisper models from Auto Subtitles (`Documents\AutoSubtitlesResolve\models`) are reused.
