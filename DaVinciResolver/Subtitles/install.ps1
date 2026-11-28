# Installs Auto Subtitles into DaVinci Resolve (Workspace > Scripts > Auto Subtitles / Auto Subtitles - Style),
# the faster-whisper Python package, and the background helper that starts at sign-in and is relaunched
# every 5 minutes if it stopped.
$ErrorActionPreference = "Stop"
$src = $PSScriptRoot
# Helper, settings, models and exchange queue live under Documents (Resolve can't list AppData; AppData writes
# from packaged apps may be virtualized and invisible to other processes).
$app = Join-Path $env:USERPROFILE "Documents\AutoSubtitlesResolve"
$scripts = Join-Path $env:APPDATA "Blackmagic Design\DaVinci Resolve\Support\Fusion\Scripts\Utility"
foreach ($d in "queue", "audio", "models") { New-Item -ItemType Directory -Force (Join-Path $app $d) | Out-Null }
New-Item -ItemType Directory -Force $scripts | Out-Null
Copy-Item (Join-Path $src "subs_service.pyw") $app -Force
Copy-Item (Join-Path $src "Auto Subtitles.lua") $scripts -Force
Copy-Item (Join-Path $src "Auto Subtitles - Style.lua") $scripts -Force

$pyw = Get-ChildItem (Join-Path $env:LOCALAPPDATA "Programs\Python\Python3*\pythonw.exe") -ErrorAction SilentlyContinue |
       Sort-Object FullName -Descending | Select-Object -First 1 -ExpandProperty FullName
if (-not $pyw) { $pyw = (Get-Command pythonw -ErrorAction SilentlyContinue).Source }
if (-not $pyw) { throw "pythonw.exe not found - install Python 3 from python.org" }
$py = Join-Path (Split-Path $pyw) "python.exe"
& $py -c "import faster_whisper, numpy" 2>$null
if ($LASTEXITCODE -ne 0) {
    "Installing faster-whisper..."
    & $py -m pip install --disable-pip-version-check faster-whisper numpy
    if ($LASTEXITCODE -ne 0) { throw "pip install faster-whisper failed" }
}

$service = Join-Path $app "subs_service.pyw"
$taskName = "Auto Subtitles for Resolve"
$action = New-ScheduledTaskAction -Execute $pyw -Argument "`"$service`""
$logon = New-ScheduledTaskTrigger -AtLogOn -User "$env:USERDOMAIN\$env:USERNAME"
$repeat = New-ScheduledTaskTrigger -Once -At (Get-Date).Date -RepetitionInterval (New-TimeSpan -Minutes 5) -RepetitionDuration (New-TimeSpan -Days 3650)
$settings = New-ScheduledTaskSettingsSet -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries -ExecutionTimeLimit ([TimeSpan]::Zero) -MultipleInstances IgnoreNew
$principal = New-ScheduledTaskPrincipal -UserId "$env:USERDOMAIN\$env:USERNAME" -LogonType Interactive -RunLevel Limited
Register-ScheduledTask -TaskName $taskName -Action $action -Trigger $logon, $repeat -Settings $settings -Principal $principal -Force | Out-Null

Get-CimInstance Win32_Process -Filter "Name='pythonw.exe'" | Where-Object { $_.CommandLine -like "*subs_service.pyw*" } |
    ForEach-Object { Stop-Process -Id $_.ProcessId -Force }
Start-Sleep -Milliseconds 500
schtasks /run /tn $taskName | Out-Null
"Installed. Helper: $pyw $service (task '$taskName')"
