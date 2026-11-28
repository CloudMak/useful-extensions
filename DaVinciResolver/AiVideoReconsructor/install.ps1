# Installs AiVideoReconstructor into DaVinci Resolve (Workspace > Scripts > AiVideoReconstructor)
# and the background helper that starts at sign-in and is relaunched every 5 minutes if it stopped.
#   .\install.ps1 [-HeyGenKey ...]   (the OpenAI key is set in the plugin's Settings, never at install)
param([string]$HeyGenKey = "")
$ErrorActionPreference = "Stop"
$src = $PSScriptRoot
$app = Join-Path $env:USERPROFILE "Documents\AiVideoReconstructorResolve"
$scripts = Join-Path $env:APPDATA "Blackmagic Design\DaVinci Resolve\Support\Fusion\Scripts\Utility"
New-Item -ItemType Directory -Force (Join-Path $app "queue"), $scripts | Out-Null
Copy-Item (Join-Path $src "aivr_service.pyw"), (Join-Path $src "ai_reconstructor.py") $app -Force
Copy-Item (Join-Path $src "AiVideoReconstructor.lua") $scripts -Force

$pyw = Get-ChildItem (Join-Path $env:LOCALAPPDATA "Programs\Python\Python3*\pythonw.exe") -ErrorAction SilentlyContinue |
       Sort-Object FullName -Descending | Select-Object -First 1 -ExpandProperty FullName
if (-not $pyw) { $pyw = (Get-Command pythonw -ErrorAction SilentlyContinue).Source }
if (-not $pyw) { throw "pythonw.exe not found - install Python 3 from python.org" }
$py = Join-Path (Split-Path $pyw) "python.exe"
# faster-whisper (transcription), numpy, praat-parselmouth (pitch/loudness for verbatim subtitles)
# (Windows PowerShell turns a native command's stderr into a fatal error under "Stop", so check with "Continue")
$ErrorActionPreference = "Continue"
& $py -c "import faster_whisper, numpy, parselmouth" *> $null
if ($LASTEXITCODE -ne 0) {
    "Installing Python modules: faster-whisper numpy praat-parselmouth..."
    & $py -m pip install --quiet --disable-pip-version-check faster-whisper numpy praat-parselmouth *> $null
    & $py -c "import faster_whisper, numpy, parselmouth" *> $null
    if ($LASTEXITCODE -ne 0) { Write-Warning "Python modules are missing - run: `"$py`" -m pip install faster-whisper numpy praat-parselmouth" }
}
# torch (CPU build) + transformers: laughter/sigh detection and emotion recognition in verbatim subtitles
& $py -c "import torch, transformers" *> $null
if ($LASTEXITCODE -ne 0) {
    "Installing torch (CPU) and transformers - about 300 MB, takes a few minutes..."
    & $py -m pip install --quiet --disable-pip-version-check torch --index-url https://download.pytorch.org/whl/cpu *> $null
    & $py -m pip install --quiet --disable-pip-version-check transformers *> $null
    & $py -c "import torch, transformers" *> $null
    if ($LASTEXITCODE -ne 0) { Write-Warning "torch/transformers are missing - laughter and emotion detection won't work. Run: `"$py`" -m pip install torch --index-url https://download.pytorch.org/whl/cpu; `"$py`" -m pip install transformers" }
}
$ErrorActionPreference = "Stop"
if (-not (Get-Command ffmpeg -ErrorAction SilentlyContinue)) { Write-Warning "ffmpeg is not on PATH: winget install Gyan.FFmpeg" }

$cfgPath = Join-Path $app "config.json"
$cfg = if (Test-Path $cfgPath) { Get-Content $cfgPath -Raw -Encoding UTF8 | ConvertFrom-Json } else { [pscustomobject]@{} }
if ($HeyGenKey) { $cfg | Add-Member -Force heygen_api_key $HeyGenKey }
[IO.File]::WriteAllText($cfgPath, ($cfg | ConvertTo-Json -Depth 5), (New-Object Text.UTF8Encoding $false))

$service = Join-Path $app "aivr_service.pyw"
$taskName = "AiVideoReconstructor for Resolve"
$action = New-ScheduledTaskAction -Execute $pyw -Argument "`"$service`""
$logon = New-ScheduledTaskTrigger -AtLogOn -User "$env:USERDOMAIN\$env:USERNAME"
$repeat = New-ScheduledTaskTrigger -Once -At (Get-Date).Date -RepetitionInterval (New-TimeSpan -Minutes 5) -RepetitionDuration (New-TimeSpan -Days 3650)
$settings = New-ScheduledTaskSettingsSet -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries -ExecutionTimeLimit ([TimeSpan]::Zero) -MultipleInstances IgnoreNew
$principal = New-ScheduledTaskPrincipal -UserId "$env:USERDOMAIN\$env:USERNAME" -LogonType Interactive -RunLevel Limited
Register-ScheduledTask -TaskName $taskName -Action $action -Trigger $logon, $repeat -Settings $settings -Principal $principal -Force | Out-Null

Get-CimInstance Win32_Process -Filter "Name='pythonw.exe'" | Where-Object { $_.CommandLine -like "*aivr_service.pyw*" } |
    ForEach-Object { Stop-Process -Id $_.ProcessId -Force }
Start-Sleep -Milliseconds 500
schtasks /run /tn $taskName | Out-Null
"Installed. Helper: $pyw $service (task '$taskName')"
