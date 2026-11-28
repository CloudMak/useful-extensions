# Installs Fish Voiceover into DaVinci Resolve (Workspace > Scripts > Fish Voiceover)
# and the background helper that starts at sign-in and is relaunched every 5 minutes if it stopped.
param([string]$ApiKey = "")
$ErrorActionPreference = "Stop"
$src = $PSScriptRoot
# Helper, settings and exchange queue live under Documents (Resolve can't list AppData; AppData writes
# from packaged apps may be virtualized and invisible to other processes).
$app = Join-Path $env:USERPROFILE "Documents\FishVoiceoverResolve"
$old = Join-Path $env:APPDATA "FishVoiceoverResolve"
$scripts = Join-Path $env:APPDATA "Blackmagic Design\DaVinci Resolve\Support\Fusion\Scripts"
New-Item -ItemType Directory -Force (Join-Path $app "queue") | Out-Null
Copy-Item (Join-Path $src "fish_service.pyw") $app -Force
$util = Join-Path $scripts "Utility"
New-Item -ItemType Directory -Force $util | Out-Null
Copy-Item (Join-Path $src "Fish Voiceover.lua") $util -Force

$pyw = Get-ChildItem (Join-Path $env:LOCALAPPDATA "Programs\Python\Python3*\pythonw.exe") -ErrorAction SilentlyContinue |
       Sort-Object FullName -Descending | Select-Object -First 1 -ExpandProperty FullName
if (-not $pyw) { $pyw = (Get-Command pythonw -ErrorAction SilentlyContinue).Source }
if (-not $pyw) { throw "pythonw.exe not found - install Python 3 from python.org" }

$cfgPath = Join-Path $app "config.json"
$oldCfg = Join-Path $old "config.json"
if (-not (Test-Path $cfgPath) -and (Test-Path $oldCfg)) { Copy-Item $oldCfg $cfgPath }  # migrate from the old location
$cfg = if (Test-Path $cfgPath) { Get-Content $cfgPath -Raw -Encoding UTF8 | ConvertFrom-Json } else { [pscustomobject]@{} }
if ($ApiKey) { $cfg | Add-Member -Force api_key $ApiKey }
[IO.File]::WriteAllText($cfgPath, ($cfg | ConvertTo-Json -Depth 5), (New-Object Text.UTF8Encoding $false))

$service = Join-Path $app "fish_service.pyw"
$taskName = "Fish Voiceover for Resolve"
$action = New-ScheduledTaskAction -Execute $pyw -Argument "`"$service`""
$logon = New-ScheduledTaskTrigger -AtLogOn -User "$env:USERDOMAIN\$env:USERNAME"
$repeat = New-ScheduledTaskTrigger -Once -At (Get-Date).Date -RepetitionInterval (New-TimeSpan -Minutes 5) -RepetitionDuration (New-TimeSpan -Days 3650)
$settings = New-ScheduledTaskSettingsSet -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries -ExecutionTimeLimit ([TimeSpan]::Zero) -MultipleInstances IgnoreNew
$principal = New-ScheduledTaskPrincipal -UserId "$env:USERDOMAIN\$env:USERNAME" -LogonType Interactive -RunLevel Limited
Register-ScheduledTask -TaskName $taskName -Action $action -Trigger $logon, $repeat -Settings $settings -Principal $principal -Force | Out-Null

# The scheduled task replaces the old Startup shortcut.
Remove-Item (Join-Path ([Environment]::GetFolderPath("Startup")) "Fish Voiceover for Resolve.lnk") -Force -ErrorAction SilentlyContinue

Get-CimInstance Win32_Process -Filter "Name='pythonw.exe'" | Where-Object { $_.CommandLine -like "*fish_service.pyw*" } |
    ForEach-Object { Stop-Process -Id $_.ProcessId -Force }
Start-Sleep -Milliseconds 500
schtasks /run /tn $taskName | Out-Null
"Installed. Helper: $pyw $service (task '$taskName')"
