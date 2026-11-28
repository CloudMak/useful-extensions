# Installs YouTube Cover into DaVinci Resolve (Workspace > Scripts > YouTube Cover) and the background helper
# that starts at sign-in and is relaunched every 5 minutes if it stopped.
$ErrorActionPreference = "Stop"
$src = $PSScriptRoot
# Helper, settings and exchange queue live under Documents (Resolve can't list AppData; AppData writes
# from packaged apps may be virtualized and invisible to other processes).
$app = Join-Path $env:USERPROFILE "Documents\YouTubeCoverResolve"
$scripts = Join-Path $env:APPDATA "Blackmagic Design\DaVinci Resolve\Support\Fusion\Scripts\Utility"
New-Item -ItemType Directory -Force (Join-Path $app "queue") | Out-Null
New-Item -ItemType Directory -Force $scripts | Out-Null
Copy-Item (Join-Path $src "cover_service.pyw") $app -Force
Copy-Item (Join-Path $src "YouTube Cover.lua") $scripts -Force

$pyw = Get-ChildItem (Join-Path $env:LOCALAPPDATA "Programs\Python\Python3*\pythonw.exe") -ErrorAction SilentlyContinue |
       Sort-Object FullName -Descending | Select-Object -First 1 -ExpandProperty FullName
if (-not $pyw) { $pyw = (Get-Command pythonw -ErrorAction SilentlyContinue).Source }
if (-not $pyw) { throw "pythonw.exe not found - install Python 3 from python.org" }

$service = Join-Path $app "cover_service.pyw"
$taskName = "YouTube Cover for Resolve"
$action = New-ScheduledTaskAction -Execute $pyw -Argument "`"$service`""
$logon = New-ScheduledTaskTrigger -AtLogOn -User "$env:USERDOMAIN\$env:USERNAME"
$repeat = New-ScheduledTaskTrigger -Once -At (Get-Date).Date -RepetitionInterval (New-TimeSpan -Minutes 5) -RepetitionDuration (New-TimeSpan -Days 3650)
$settings = New-ScheduledTaskSettingsSet -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries -ExecutionTimeLimit ([TimeSpan]::Zero) -MultipleInstances IgnoreNew
$principal = New-ScheduledTaskPrincipal -UserId "$env:USERDOMAIN\$env:USERNAME" -LogonType Interactive -RunLevel Limited
Register-ScheduledTask -TaskName $taskName -Action $action -Trigger $logon, $repeat -Settings $settings -Principal $principal -Force | Out-Null

Get-CimInstance Win32_Process -Filter "Name='pythonw.exe'" | Where-Object { $_.CommandLine -like "*cover_service.pyw*" } |
    ForEach-Object { Stop-Process -Id $_.ProcessId -Force }
Start-Sleep -Milliseconds 500
schtasks /run /tn $taskName | Out-Null
"Installed. Helper: $pyw $service (task '$taskName')"
