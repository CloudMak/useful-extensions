# SmmPublisher — DaVinci Resolve → YouTube + Instagram Reels

> **Pipeline:** installed by `../install.ps1` and run by PipelineService (see `../README.md`).
> Files and settings: `Documents\DaVinci\Plugins\SmmPublisher\` (`BasePluginDefaultSettings.json`), queue:
> `Documents\DaVinci\Queue`, log: `Documents\DaVinci\Logs\service.log`. Per-plugin install steps, tasks and
> paths below are outdated where they differ.

Workspace › Scripts › **SmmPublisher**: form (title prefilled from the cover) → renders the current timeline to MP4 → uploads to the chosen YouTube channel with all metadata → sets the first frame as the YouTube cover → adds to the playlist. Can also post the same video as an Instagram Reel. **Publish to** in the form turns YouTube and Instagram on or off.

## Install

Run `install.ps1` (right-click › Run with PowerShell) after every change, then restart Resolve. Needs Python 3 from python.org and ffmpeg (for the cover frame).

The free Resolve lists only Lua scripts and its Lua has no file I/O or processes, so `SmmPublisher.lua` (Scripts\Utility) talks to the background helper `smm_publisher_service.pyw` (copied with `smm_publisher.py` to `Documents\SmmPublisher\`, autostarts via the scheduled task "SmmPublisher for Resolve") through Resolve's log and marker files in `queue\`. Helper errors: `Documents\SmmPublisher\service.log`. `smm_publisher_studio.py` is a launcher for Resolve Studio builds that run Python scripts.

## Google setup (once)

1. https://console.cloud.google.com → new project → **APIs & Services › Library** → enable **YouTube Data API v3**.
2. **Google Auth Platform**: External; under **Audience › Test users** add your Google account and the address of every channel's brand account (`...@pages.plusgoogle.com`, shown in that brand account's **Personal info**). In Testing mode the sign-in expires every 7 days.
3. **Clients › Create client › Desktop app** → **Download JSON** → in the SmmPublisher form click **Google OAuth file › Choose file...** and pick it (copied to `Documents\SmmPublisher\client_secret.json`).
4. Submit the free **YouTube API Services audit** form (https://support.google.com/youtube/contact/yt_api_form). Until it's approved, YouTube locks API uploads from new projects to **Private**.

## Instagram setup (once)

Needs an Instagram **professional** account (Business or Creator; switch in the Instagram app › Settings › Account type). No Facebook Page needed.

1. https://developers.facebook.com/apps › **Create app** › use case **Manage messaging & content on Instagram** (type Business).
2. **Instagram › API setup with Instagram login** › **Generate access tokens** › **Add account**, sign in to the Instagram account and allow **instagram_business_basic** and **instagram_business_content_publish**.
3. Click **Generate token** next to the account and copy it.
4. In the SmmPublisher form click **Instagram account › Add account...** and paste the token. Saved in `Documents\SmmPublisher\instagram\`; refreshed automatically every 7 days (the token lives 60 days, so publish at least once in 60 days or add it again).

While the Meta app is in Development mode it can post only to accounts that have a role in the app (the account you added in step 2 gets the Instagram Tester role automatically).

Caption = title + description + tags as hashtags (max 2200 characters, 30 hashtags). Reels: MP4, 3 s to 15 min, vertical 9:16 recommended. Instagram can't schedule through the API: with **Schedule** set, the progress window waits and posts at that time, so keep it open. **Retry** only reposts to the platform that failed.

## Channels

Pick the channel in the form's **Channel** list. **Add channel...** opens Google sign-in: choose the account, then the channel (brand account). Each channel keeps its own sign-in in `Documents\SmmPublisher\channels\`; the chosen channel is remembered per Resolve project.

## Cover title

The YouTube Cover plugin saves the cover title as a timeline marker with custom data `yt-cover-title`; SmmPublisher uses it as the video title. Without the marker it reads the Text+ on the first frame, then falls back to the timeline name.

## Notes

- Ctrl+V/C/X/A/Z work on any keyboard layout; right-click a field for Cut / Copy / Paste.
- Description, tags, playlist, category, privacy, language, channel, Instagram account and Publish to are remembered per Resolve project.
- Renders go to `Videos\Projects\<project>\`. Optional `Documents\SmmPublisher\config.json`: `{"ffmpeg": "C:\\ffmpeg\\bin\\ffmpeg.exe", "output_dir": "D:\\Renders"}`.
- Custom covers need a verified channel (youtube.com/verify).
- Upload errors are logged next to the render as `<timeline>.job.log`; **Retry** in the progress window restarts the upload.
