# Installs SmmPublisher into DaVinci Resolve (Workspace > Scripts > SmmPublisher) and its background helper
# that starts at sign-in and is relaunched every 5 minutes if it stopped.
$ErrorActionPreference = "Stop"
$src = $PSScriptRoot
$app = Join-Path $env:USERPROFILE "Documents\SmmPublisher"
$root = Join-Path $env:APPDATA "Blackmagic Design\DaVinci Resolve\Support\Fusion\Scripts"
$scripts = Join-Path $root "Utility"
New-Item -ItemType Directory -Force (Join-Path $app "queue"), $scripts | Out-Null

# Old "Publish" install: stop its helper, remove its task and menu entries, carry its data over.
Get-CimInstance Win32_Process -Filter "Name='pythonw.exe'" |
    Where-Object { $_.CommandLine -like "*publish_service.pyw*" -or $_.CommandLine -like "*smm_publisher_service.pyw*" } |
    ForEach-Object { Stop-Process -Id $_.ProcessId -Force }
cmd /c 'schtasks /delete /tn "YouTube Publish for Resolve" /f >nul 2>&1'  # Unregister-ScheduledTask fails on this machine
Remove-Item (Join-Path $root "Utility\Publish.lua"), (Join-Path $root "Utility\Publish.py"), (Join-Path $root "Edit\Publish.py") -ErrorAction SilentlyContinue
$old = Join-Path $env:USERPROFILE "Documents\YouTubePublishResolve"
foreach ($item in "client_secret.json", "config.json", "channels", "projects") {
    $from = Join-Path $old $item
    if ((Test-Path $from) -and -not (Test-Path (Join-Path $app $item))) { Copy-Item $from $app -Recurse }
}

Copy-Item (Join-Path $src "smm_publisher_service.pyw"), (Join-Path $src "smm_publisher.py") $app -Force
Copy-Item (Join-Path $src "SmmPublisher.lua") $scripts -Force

$pyw = Get-ChildItem (Join-Path $env:LOCALAPPDATA "Programs\Python\Python3*\pythonw.exe") -ErrorAction SilentlyContinue |
       Sort-Object FullName -Descending | Select-Object -First 1 -ExpandProperty FullName
if (-not $pyw) { $pyw = (Get-Command pythonw -ErrorAction SilentlyContinue).Source }
if (-not $pyw) { throw "pythonw.exe not found - install Python 3 from python.org" }

$service = Join-Path $app "smm_publisher_service.pyw"
$taskName = "SmmPublisher for Resolve"
$action = New-ScheduledTaskAction -Execute $pyw -Argument "`"$service`""
$logon = New-ScheduledTaskTrigger -AtLogOn -User "$env:USERDOMAIN\$env:USERNAME"
$repeat = New-ScheduledTaskTrigger -Once -At (Get-Date).Date -RepetitionInterval (New-TimeSpan -Minutes 5) -RepetitionDuration (New-TimeSpan -Days 3650)
$settings = New-ScheduledTaskSettingsSet -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries -ExecutionTimeLimit ([TimeSpan]::Zero) -MultipleInstances IgnoreNew
$principal = New-ScheduledTaskPrincipal -UserId "$env:USERDOMAIN\$env:USERNAME" -LogonType Interactive -RunLevel Limited
Register-ScheduledTask -TaskName $taskName -Action $action -Trigger $logon, $repeat -Settings $settings -Principal $principal -Force | Out-Null
Start-Sleep -Milliseconds 500
schtasks /run /tn $taskName | Out-Null

if (-not (Test-Path (Join-Path $app "client_secret.json"))) { Write-Warning "Choose the Google OAuth file in the SmmPublisher form (Google OAuth file > Choose file...)" }
"Installed. Helper: $pyw $service (task '$taskName'). Restart Resolve, then Workspace > Scripts > SmmPublisher."
