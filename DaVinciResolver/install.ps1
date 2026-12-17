# Installs the DaVinci Resolve production pipeline (Windows):
#   PipelineService (one background helper for all plugins) -> Documents\DaVinci\PipelineService
#   plugin modules + BasePluginDefaultSettings.json          -> Documents\DaVinci\Plugins\<PluginName>
#   menu scripts (Workspace > Scripts > ProductionPipeline)  -> %APPDATA%\...\Fusion\Scripts\Utility\ProductionPipeline
# Settings of the old per-plugin installs (Documents\FishVoiceoverResolve, ...) are carried over once,
# their five scheduled tasks are replaced by one: "DaVinci Pipeline for Resolve".
# Run again after every change (settings are kept). Mac: install.sh (not written yet - see Notion "Plugins").
param([string]$OpenAiKey = "", [string]$FishKey = "", [string]$HeyGenKey = "")
$ErrorActionPreference = "Stop"
$src = $PSScriptRoot
$docs = Join-Path $env:USERPROFILE "Documents"
$app = Join-Path $docs "DaVinci"
$serviceDir = Join-Path $app "PipelineService"
$plugins = Join-Path $app "Plugins"
$utility = Join-Path $env:APPDATA "Blackmagic Design\DaVinci Resolve\Support\Fusion\Scripts\Utility"
$scripts = Join-Path $utility "ProductionPipeline"   # submenu Workspace > Scripts > ProductionPipeline
New-Item -ItemType Directory -Force $serviceDir, $plugins, (Join-Path $app "Queue"), (Join-Path $app "Logs"), $scripts | Out-Null
$utf8 = New-Object Text.UTF8Encoding $false

# ---------------------------------------------------------------- stop the old helpers and the service
$oldTasks = "Fish Voiceover for Resolve", "Auto Subtitles for Resolve", "YouTube Cover for Resolve",
            "AiVideoReconstructor for Resolve", "SmmPublisher for Resolve", "YouTube Publish for Resolve"
foreach ($t in $oldTasks) { cmd /c "schtasks /delete /tn `"$t`" /f >nul 2>&1" }
Get-CimInstance Win32_Process -Filter "Name='pythonw.exe'" |
    Where-Object { $_.CommandLine -match "fish_service|subs_service|cover_service|aivr_service|smm_publisher_service|publish_service|pipeline_service" } |
    ForEach-Object { Stop-Process -Id $_.ProcessId -Force }

# ---------------------------------------------------------------- files
Copy-Item (Join-Path $src "Pipeline\*") $serviceDir -Force -Exclude "__pycache__"
$pluginNames = "CreateNewChannel", "CreateNewSource", "CreateNewEpisode", "YoutubeVideoDownloader", "FishVoiceover",
               "AiVideoReconstructor", "AutoSubtitles", "YoutubeCover", "SmmPublisher", "VideoFiller", "TextFiller", "ProjectMigration", "LegacyImport", "ClipDubber",
               "VideoLocalizer", "ChannelManager", "CornerBlur"
foreach ($p in $pluginNames) {
    $dest = Join-Path $plugins $p
    New-Item -ItemType Directory -Force $dest | Out-Null
    Get-ChildItem (Join-Path $src $p) -File -Filter *.py | Copy-Item -Destination $dest -Force
    Get-ChildItem (Join-Path $src $p) -File -Filter *.lua | Copy-Item -Destination $scripts -Force
}
# Old menu entries directly in Utility (old names and the copies made before the ProductionPipeline submenu).
$oldLua = "Fish Voiceover.lua", "Auto Subtitles.lua", "Auto Subtitles - Style.lua", "YouTube Cover.lua",
          "CreateNewChannel.lua", "CreateNewSource.lua", "CreateNewEpisode.lua", "YoutubeVideoDownloader.lua",
          "FishVoiceover.lua", "AiVideoReconstructor.lua", "AutoSubtitles.lua", "AutoSubtitlesStyle.lua",
          "YoutubeCover.lua", "SmmPublisher.lua", "VideoFiller.lua"
foreach ($old in $oldLua) { Remove-Item (Join-Path $utility $old) -ErrorAction SilentlyContinue }

# ---------------------------------------------------------------- settings: carry over the old configs once
function Read-Json($path) {
    if (Test-Path $path) { return Get-Content $path -Raw -Encoding UTF8 | ConvertFrom-Json }
    return $null
}
function Write-Json($path, $obj) {
    [IO.File]::WriteAllText($path, ($obj | ConvertTo-Json -Depth 12), $utf8)
}
function Set-Base($plugin, $section, $values) {
    # BasePluginDefaultSettings.json = { "<section>": { ... } }; only keys that are not there yet are added.
    $path = Join-Path (Join-Path $plugins $plugin) "BasePluginDefaultSettings.json"
    $data = Read-Json $path
    if (-not $data) { $data = [pscustomobject]@{} }
    if (-not $data.PSObject.Properties[$section]) { $data | Add-Member -Force $section ([pscustomobject]@{}) }
    if ($values) {
        foreach ($prop in $values.PSObject.Properties) {
            if (-not $data.$section.PSObject.Properties[$prop.Name]) { $data.$section | Add-Member -Force $prop.Name $prop.Value }
        }
    }
    Write-Json $path $data
}
function Move-Old($from, $to) {
    if ((Test-Path $from) -and -not (Test-Path $to)) { Move-Item $from $to }
}

$oldFish = Read-Json (Join-Path $docs "FishVoiceoverResolve\config.json")
if ($oldFish) { $oldFish.PSObject.Properties.Remove("output_root"); $oldFish | Add-Member -Force model "drama-3" }
Set-Base "FishVoiceover" "FishVoiceover" $oldFish

$oldSubs = Read-Json (Join-Path $docs "AutoSubtitlesResolve\config.json")
Set-Base "AutoSubtitles" "AutoSubtitles" $oldSubs
Move-Old (Join-Path $docs "AutoSubtitlesResolve\models") (Join-Path $plugins "AutoSubtitles\models")

$oldCover = Read-Json (Join-Path $docs "YouTubeCoverResolve\config.json")
Set-Base "YoutubeCover" "YoutubeCover" $oldCover

$oldAivrDir = Join-Path $docs "AiVideoReconstructorResolve"
$oldAivr = Read-Json (Join-Path $oldAivrDir "config.json")
Set-Base "AiVideoReconstructor" "AiVideoReconstructor" $oldAivr
foreach ($f in "actor_cache.json", "sts_voices.json", "heygen_oauth.json", "models") {
    $from = Join-Path $oldAivrDir $f
    $to = Join-Path $plugins "AiVideoReconstructor\$f"
    if ((Test-Path $from) -and -not (Test-Path $to)) { Copy-Item $from $to -Recurse }
}

$oldSmm = Join-Path $docs "SmmPublisher"
foreach ($f in "client_secret.json", "config.json", "channels", "instagram", "instagram_app.json", "projects") {
    $from = Join-Path $oldSmm $f
    $to = Join-Path $plugins "SmmPublisher\$f"
    if ((Test-Path $from) -and -not (Test-Path $to)) { Copy-Item $from $to -Recurse }
}
Set-Base "SmmPublisher" "SmmPublisher" $null

# Pipeline-wide defaults (per machine): ChannelsProjectsRoot, OpenAI key, track names live in pipeline_core.
$pipe = [pscustomobject]@{ ChannelsProjectsRoot = (Join-Path $env:USERPROFILE "Videos\DaVinciStudio\ChannelsProjects") }
if ($OpenAiKey) { $pipe | Add-Member -Force OpenAiApiKey $OpenAiKey }
elseif ($oldAivr -and $oldAivr.openai_api_key) { $pipe | Add-Member -Force OpenAiApiKey $oldAivr.openai_api_key }
New-Item -ItemType Directory -Force (Join-Path $plugins "Pipeline") | Out-Null
Set-Base "Pipeline" "Pipeline" $pipe
if ($FishKey) { Set-Base "FishVoiceover" "FishVoiceover" ([pscustomobject]@{ api_key = $FishKey }) }
if ($HeyGenKey) { Set-Base "AiVideoReconstructor" "AiVideoReconstructor" ([pscustomobject]@{ heygen_api_key = $HeyGenKey }) }

# Channels Project Folder skeleton.
$root = (Read-Json (Join-Path $plugins "Pipeline\BasePluginDefaultSettings.json")).Pipeline.ChannelsProjectsRoot
foreach ($d in "_Templates\Template", "_Settings", "_Shared\Fillers", "_Shared\Music") {
    New-Item -ItemType Directory -Force (Join-Path $root $d) | Out-Null
}

# ---------------------------------------------------------------- Python modules
$pyw = Get-ChildItem (Join-Path $env:LOCALAPPDATA "Programs\Python\Python3*\pythonw.exe") -ErrorAction SilentlyContinue |
       Sort-Object FullName -Descending | Select-Object -First 1 -ExpandProperty FullName
if (-not $pyw) { $pyw = (Get-Command pythonw -ErrorAction SilentlyContinue).Source }
if (-not $pyw) { throw "pythonw.exe not found - install Python 3 from python.org" }
$py = Join-Path (Split-Path $pyw) "python.exe"
$ErrorActionPreference = "Continue"  # a native command's stderr is fatal under "Stop" in Windows PowerShell
& $py -c "import faster_whisper, numpy, parselmouth" *> $null
if ($LASTEXITCODE -ne 0) {
    "Installing Python modules: faster-whisper numpy praat-parselmouth..."
    & $py -m pip install --quiet --disable-pip-version-check faster-whisper numpy praat-parselmouth *> $null
}
& $py -c "import yt_dlp" *> $null
if ($LASTEXITCODE -ne 0) {
    "Installing yt-dlp (YoutubeVideoDownloader)..."
    & $py -m pip install --quiet --disable-pip-version-check yt-dlp *> $null
}
& $py -c "import num2words" *> $null
if ($LASTEXITCODE -ne 0) {
    "Installing num2words (AutoSubtitles: numbers as words)..."
    & $py -m pip install --quiet --disable-pip-version-check num2words *> $null
}
$ErrorActionPreference = "Stop"
if (-not (Get-Command ffmpeg -ErrorAction SilentlyContinue)) { Write-Warning "ffmpeg is not on PATH: winget install Gyan.FFmpeg" }

# ---------------------------------------------------------------- one scheduled task
$service = Join-Path $serviceDir "pipeline_service.pyw"
$taskName = "DaVinci Pipeline for Resolve"
$action = New-ScheduledTaskAction -Execute $pyw -Argument "`"$service`""
$logon = New-ScheduledTaskTrigger -AtLogOn -User "$env:USERDOMAIN\$env:USERNAME"
$repeat = New-ScheduledTaskTrigger -Once -At (Get-Date).Date -RepetitionInterval (New-TimeSpan -Minutes 5) -RepetitionDuration (New-TimeSpan -Days 3650)
$settings = New-ScheduledTaskSettingsSet -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries -ExecutionTimeLimit ([TimeSpan]::Zero) -MultipleInstances IgnoreNew
$principal = New-ScheduledTaskPrincipal -UserId "$env:USERDOMAIN\$env:USERNAME" -LogonType Interactive -RunLevel Limited
Register-ScheduledTask -TaskName $taskName -Action $action -Trigger $logon, $repeat -Settings $settings -Principal $principal -Force | Out-Null
Start-Sleep -Milliseconds 500
schtasks /run /tn $taskName | Out-Null
"Installed. Service: $pyw $service (task '$taskName'). Log: $(Join-Path $app 'Logs\service.log')"
"Workspace > Scripts > ProductionPipeline: CreateNewChannel, CreateNewSource, CreateNewEpisode, YoutubeVideoDownloader, FishVoiceover, VideoFiller, TextFiller, AiVideoReconstructor, AutoSubtitles, AutoSubtitlesStyle, YoutubeCover, SmmPublisher, ClipDubber, VideoLocalizer, ChannelManager"
