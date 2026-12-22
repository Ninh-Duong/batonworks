param(
    [Parameter(Position = 0)]
    [ValidateSet("install", "status", "start", "stop", "restart", "preflight", "app", "autostart", "update", "pins", "migrate", "uninstall")]
    [string]$Command = "status",
    # start, restart, install: run activity and connected-client tracking for this start,
    # even when the saved mode (desktop app: Settings > Hub > Track AI clients) is fast.
    [switch]$Ui,
    # autostart: switch the Hub's logon task on or off. Without -Target it prints the current state.
    # The desktop status app is installed on its own (batonworks-status-setup-<version>.exe) and manages its own sign-in.
    [ValidateSet("hub")]
    [string]$Target,
    [ValidateSet("on", "off")]
    [string]$State,
    # app: download the desktop app's latest release, check it against its SHA-256, and run its setup.
    [switch]$Install,
    # update: run an unattended check, full update, or retry these validated component IDs.
    [switch]$Check,
    [string]$RetryIds,
    [string]$RunId,
    # pins: accept changed tool definitions for one server or all connected children.
    [string]$ServerId,
    # start, restart, install: a process id that is not stopped before the environment sync. The updater runs from
    # .venv, which the sync clears of other processes, so it passes its own id.
    [int]$KeepPid = 0,
    # uninstall: list what would be removed and remove nothing; -Yes skips the confirmation.
    [switch]$WhatIf,
    [switch]$Yes
)

$ErrorActionPreference = "Stop"
# Streamed process output, the Setup log, failure reasons, and hashing, shared with setup.ps1 and start.ps1.
. (Join-Path $PSScriptRoot "setup-common.ps1")
$taskName = "batonworks"
# Written by the desktop app's installer: where batonworks-status.exe lives.
$statusAppKey = "HKCU:\Software\batonworks-status"
# Written by Inno Setup: the installed version and the uninstaller of the desktop app.
$statusAppUninstallKey = "HKCU:\Software\Microsoft\Windows\CurrentVersion\Uninstall\{10E2C381-6C43-42AD-B74C-5A98EC2AA2E8}_is1"
# The names before the rename to batonworks (spec 011). Move-FromMcpHub moves an installation away from them; nothing
# else in this script uses them.
$oldTaskName = "mcp-hub"
$oldStatusAppTaskName = "mcp-hub-status"
$oldStatusAppKey = "HKCU:\Software\mcp-hub-status"
$oldStatusAppProcess = "mcp-hub-status.exe"
$repoRoot = (Resolve-Path (Join-Path $PSScriptRoot "..")).Path
$startScript = Join-Path $PSScriptRoot "start.ps1"
$venvPython = Join-Path $repoRoot ".venv\Scripts\python.exe"
$launchPath = Join-Path $repoRoot "config\private\launch.json"
$autostartTasks = [ordered]@{ hub = $taskName }
# The Releases page used when this checkout has no GitHub origin (a ZIP download); desktop/constants.UPDATE_REPOSITORY.
$defaultReleaseRepository = "Ninh-Duong/batonworks"
# First install: no progress dialog questions, no restart prompt, and no "launch the app" page (it is skipped when silent).
$silentFirstInstall = "/SILENT /SUPPRESSMSGBOXES /NORESTART"

function Get-HubUrl {
    # The Hub writes its URL (127.0.0.1 and settings.http.port) to the connection file at every start;
    # before the first start there is none, and the default port applies.
    $connectionPath = Get-ConnectionPath
    if (Test-Path -LiteralPath $connectionPath -PathType Leaf) {
        $connection = Get-Content -LiteralPath $connectionPath -Raw | ConvertFrom-Json
        if ([string]$connection.url -match '^http://127\.0\.0\.1:\d{4,5}$') { return [string]$connection.url }
    }
    return "http://127.0.0.1:8765"
}

function Test-HubHealth {
    try {
        $response = Invoke-RestMethod -Uri "$(Get-HubUrl)/health" -Method Get -TimeoutSec 2
        return $response.ok -eq $true
    } catch {
        return $false
    }
}

function Get-ConnectionPath {
    # The same lookup as service_config.connection_file().
    if ($env:BATONWORKS_CONNECTION_FILE) { return $env:BATONWORKS_CONNECTION_FILE }
    if ($env:BATONWORKS_PRIVATE_DIR) { return Join-Path $env:BATONWORKS_PRIVATE_DIR "connection.json" }
    return Join-Path $env:LOCALAPPDATA "batonworks\connection.json"
}

function Get-AdminToken {
    # The local API takes only the admin token, which the Hub makes new at every start and writes only to
    # this user's connection file; the client token in service.json reaches the MCP endpoint alone.
    $connectionPath = Get-ConnectionPath
    if (-not (Test-Path -LiteralPath $connectionPath -PathType Leaf)) {
        throw "The Hub's connection file is missing; start the Hub first."
    }
    $connection = Get-Content -LiteralPath $connectionPath -Raw | ConvertFrom-Json
    if (-not $connection.token) { throw "The Hub's connection file is invalid; restart the Hub." }
    return [string]$connection.token
}

function Sync-HubEnvironment {
    # Absolute path: never a powershell.exe found in the working directory or earlier on PATH.
    $powershell = Join-Path $env:SystemRoot "System32\WindowsPowerShell\v1.0\powershell.exe"
    $arguments = '-NoProfile -NonInteractive -ExecutionPolicy Bypass -File "{0}" -Prepare' -f $startScript
    $result = Invoke-Streamed -FilePath $powershell -Arguments $arguments -WorkingDirectory $repoRoot -Label "Install Python and the Hub libraries"
    if ($result.ExitCode -ne 0) { throw "Could not prepare the locked Hub environment (exit code $($result.ExitCode))." }
}

function Invoke-Preflight {
    param([switch]$Install)

    if (-not (Test-Path -LiteralPath $venvPython -PathType Leaf)) { throw ("The Hub environment is missing. Run: " + (Get-BatonctlCommand "start")) }
    $arguments = "-m batonworks.ops.preflight" + $(if ($Install) { " --install" } else { "" })
    return (Invoke-Streamed -FilePath $venvPython -Arguments $arguments -WorkingDirectory $repoRoot -Label "Prepare the child MCPs").ExitCode
}

function Start-Update {
    if (-not (Test-Path -LiteralPath $venvPython -PathType Leaf)) { throw "The Hub environment is missing." }
    $arguments = @("-m", "batonworks.ops.update_runner")
    if ($Check) { $arguments += "--check" }
    if ($RetryIds) { $arguments += @("--retry", $RetryIds) }
    if ($RunId -match '^[A-Fa-f0-9-]{36}$') { $arguments += @("--run-id", $RunId) }
    Start-Process -FilePath $venvPython -ArgumentList $arguments -WorkingDirectory $repoRoot -WindowStyle Hidden
    Write-Output "Update process started."
}

function Stop-StatusApp {
    # The desktop status app keeps Qt libraries in .venv open, so uv sync could not replace them while it runs.
    # It is stateless: stop this checkout's copy (the venv launcher and the interpreter it started).
    $venv = Join-Path $repoRoot ".venv"
    $all = @(Get-CimInstance Win32_Process -Filter "Name='pythonw.exe'")
    $launchers = @($all | Where-Object { $_.CommandLine -and $_.CommandLine.Contains($venv) -and $_.CommandLine.Contains("-m batonworks.desktop") })
    $launcherIds = @($launchers | ForEach-Object ProcessId)
    $ids = $launcherIds + @($all | Where-Object { $launcherIds -contains $_.ParentProcessId } | ForEach-Object ProcessId)
    foreach ($id in $ids) { Stop-Process -Id $id -ErrorAction SilentlyContinue }
    return $launcherIds.Count -gt 0
}

function Restore-StatusApp {
    # Only a copy run from this checkout is stopped for a sync; the installed app never uses .venv.
    if ($script:statusAppWasRunning) { Start-SourceStatusApp }
    $script:statusAppWasRunning = $false
}

function Test-HubEnvironment {
    if (-not (Test-Path -LiteralPath $venvPython -PathType Leaf)) { return $false }
    return (Invoke-Streamed -FilePath $venvPython -Arguments '-c "import batonworks.app.service"' -WorkingDirectory $repoRoot).ExitCode -eq 0
}

function Get-VenvProcessIds {
    # Ids of the processes that hold this checkout's .venv open, except the ones in $Keep and their parents (a venv
    # python.exe is a launcher that runs the real interpreter as its child).
    param([object[]]$Processes, [string]$Venv, [int[]]$Keep)

    $spared = @($Keep) + @($Processes | Where-Object { $Keep -contains $_.ProcessId } | ForEach-Object { $_.ParentProcessId })
    return @($Processes | Where-Object {
        $_.CommandLine -and $_.CommandLine.Contains($Venv) -and ($spared -notcontains $_.ProcessId)
    } | ForEach-Object { $_.ProcessId })
}

function Stop-VenvProcesses {
    # Stop processes that hold files in this checkout's .venv open so uv sync can update them.
    $all = @(Get-CimInstance Win32_Process -ErrorAction SilentlyContinue)
    $ids = Get-VenvProcessIds -Processes $all -Venv (Join-Path $repoRoot ".venv") -Keep @($PID, $KeepPid)
    foreach ($id in $ids) { Stop-Process -Id $id -Force -ErrorAction SilentlyContinue }
}

function Initialize-HubEnvironment {
    $script:statusAppWasRunning = Stop-StatusApp
    Stop-VenvProcesses
    $sync = Invoke-SubStep -Name "Install Python and the Hub libraries" -Usual "1-5 minutes" -Action { Sync-HubEnvironment }
    if ($sync.Status -eq "FAILED") {
        # A running AI-client bridge keeps .venv\Scripts\batonworks-bridge.exe open, so uv cannot replace it. The project
        # is installed editable, so the current environment still runs this code: start it instead of leaving the Hub off.
        if (-not (Test-HubEnvironment)) { throw "The Hub environment could not be prepared; the reason is shown above." }
        Write-SetupLine -Level WARN -Text ("The Hub environment was not updated because its files are in use; starting with the current one. Close the AI clients, then run: " + (Get-BatonctlCommand "restart"))
    }
    $prepare = Invoke-SubStep -Name "Prepare the child MCPs" -Usual "1-10 minutes; Windows may ask for permission" -Action {
        if ((Invoke-Preflight -Install) -ne 0) { "WARN" }
    }
    if ($prepare.Status -eq "WARN") { Write-SetupLine -Level WARN -Text ("Some child MCPs are not ready; the Hub starts without them. Run: " + (Get-BatonctlCommand "preflight")) }
}

function Set-LaunchMode {
    param([switch]$Ui)

    # The service reads and deletes this file at start, so the next start without -Ui uses the saved mode again.
    if ($Ui) {
        New-Item -ItemType Directory -Force -Path (Split-Path $launchPath) | Out-Null
        [IO.File]::WriteAllText($launchPath, '{"extensions": ["activity-ui"]}')
    } elseif (Test-Path -LiteralPath $launchPath -PathType Leaf) {
        Remove-Item -LiteralPath $launchPath -Force
    }
}

function Test-HubActivityUi {
    $headers = @{ Authorization = "Bearer $(Get-AdminToken)" }
    $status = Invoke-RestMethod -Uri "$(Get-HubUrl)/dashboard/api/status" -Method Get -Headers $headers -TimeoutSec 5
    return [bool]$status.extensions.activityUi
}

function Start-HubTask {
    param([switch]$SkipPrepare, [switch]$Ui)

    $task = Get-ScheduledTask -TaskName $taskName -ErrorAction SilentlyContinue
    if (-not $task) {
        throw ("Hub task is not installed. Run: " + (Get-BatonctlCommand "install"))
    }
    if (-not $Ui) { Set-LaunchMode }
    if ($Ui -and (Test-HubHealth) -and -not (Test-HubActivityUi)) {
        Write-SetupLine -Text "The Hub is running in fast mode without the activity UI; restarting it with -Ui."
        Stop-HubTask
    }
    if (-not (Test-HubHealth)) {
        if (-not $SkipPrepare) { Initialize-HubEnvironment }
        Set-LaunchMode -Ui:$Ui
        Write-SetupLine -Text "Starting the Hub (it can take up to 2 minutes) ..."
        Start-ScheduledTask -TaskName $taskName
        Wait-HubHealthy -TimeoutSeconds 120
        if (-not (Test-HubHealth)) { throw ("The Hub did not become healthy; run " + (Get-BatonctlCommand "status") + " for task state.") }
        Write-SetupLine -Text "The Hub is running."
        Restore-StatusApp
    }
}

function Wait-HubHealthy {
    # Polls the Hub's health; a "still waiting" line every HeartbeatSeconds, so the wait is never silent.
    param([int]$TimeoutSeconds = 120, [int]$HeartbeatSeconds = 20)

    $clock = [Diagnostics.Stopwatch]::StartNew()
    $lastLine = [Diagnostics.Stopwatch]::StartNew()
    while ($clock.Elapsed.TotalSeconds -lt $TimeoutSeconds -and -not (Test-HubHealth)) {
        Start-Sleep -Milliseconds 500
        if ($lastLine.Elapsed.TotalSeconds -ge $HeartbeatSeconds) {
            Write-SetupLine -Text ("     ... still waiting for the Hub to answer ({0}). Do not close this window." -f (Format-Duration $clock.Elapsed))
            $lastLine.Restart()
        }
    }
}

function Stop-HubTask {
    $task = Get-ScheduledTask -TaskName $taskName -ErrorAction SilentlyContinue
    if (Test-HubHealth) {
        Write-SetupLine -Text "Stopping the Hub ..."
        $headers = @{ Authorization = "Bearer $(Get-AdminToken)" }
        $response = Invoke-RestMethod -Uri "$(Get-HubUrl)/dashboard/api/service/shutdown" -Method Post -Headers $headers -TimeoutSec 5
        if (-not $response.accepted) { throw "The Hub rejected the graceful shutdown request." }
    } elseif ($task -and [string]$task.State -eq "Running") {
        throw "The Hub task is running but its health endpoint is unavailable; inspect the Hub log before stopping it."
    } else {
        return
    }

    $deadline = (Get-Date).AddSeconds(45)
    while ((Get-Date) -lt $deadline) {
        $task = Get-ScheduledTask -TaskName $taskName -ErrorAction SilentlyContinue
        if ((-not $task -or [string]$task.State -ne "Running") -and -not (Test-HubHealth)) { return }
        Start-Sleep -Milliseconds 250
    }
    throw "The Hub did not shut down gracefully within 45 seconds."
}

function Get-PythonW {
    $basePython = & $venvPython -c "import sys; print(sys._base_executable)"
    if ($LASTEXITCODE -ne 0 -or -not $basePython) { throw "Could not find the prepared Python runtime." }
    $pythonw = Join-Path (Split-Path ([string]$basePython)) "pythonw.exe"
    if (-not (Test-Path -LiteralPath $pythonw -PathType Leaf)) { throw "The prepared Python runtime has no pythonw.exe." }
    return $pythonw
}

function Test-AclSupported {
    # Windows permissions exist on NTFS and ReFS; FAT, exFAT, and network shares have none icacls can set.
    param([string]$Path)
    try { return @("NTFS", "ReFS") -contains [IO.DriveInfo]::new([IO.Path]::GetPathRoot($Path)).DriveFormat } catch { return $false }
}

function Write-NoAclWarning {
    if ($script:noAclWarned) { return }
    $script:noAclWarned = $true
    Write-SetupLine -Level WARN -Text "This drive does not support Windows permissions, so the Hub files were not restricted to your account. Setup continued; move batonworks to an NTFS drive for better protection."
}

function Protect-PrivateConfig {
    param([string]$UserId)

    # Private files hold tokens and API keys; restrict them to this user and SYSTEM.
    $privateRoot = Join-Path $repoRoot "config\private"
    if (-not (Test-AclSupported -Path $privateRoot)) { Write-NoAclWarning; return }
    icacls $privateRoot /inheritance:r /grant:r "${UserId}:(OI)(CI)F" "*S-1-5-18:(OI)(CI)F" | Out-Null
    if ($LASTEXITCODE -ne 0) { throw "Could not restrict access to config\private." }
}

function Test-OthersCanWrite {
    param([string]$Path)

    # Write, append, delete, ACL/owner changes, and the generic write/all bits used by inherit-only entries.
    $writeMask = 0x2 -bor 0x4 -bor 0x10 -bor 0x100 -bor 0x10000 -bor 0x40000 -bor 0x80000 -bor 0x40000000 -bor 0x10000000
    $trusted = @([Security.Principal.WindowsIdentity]::GetCurrent().User.Value, "S-1-5-18", "S-1-5-32-544", "S-1-3-0")
    foreach ($rule in (Get-Acl -LiteralPath $Path).Access) {
        if ([string]$rule.AccessControlType -ne "Allow") { continue }
        try { $sid = $rule.IdentityReference.Translate([Security.Principal.SecurityIdentifier]).Value } catch { continue }
        if ($trusted -contains $sid) { continue }
        if (([int64]$rule.FileSystemRights -band $writeMask) -ne 0) { return $true }
    }
    return $false
}

function Initialize-PrivateConfig {
    # Creates every missing private config file from its template (never overwrites one) before the Hub starts, so the user
    # finds all of them in one place. A failure only warns: the Hub runs without them, and the folder is still created,
    # because Protect-PrivateConfig restricts it.
    $init = Invoke-SubStep -Name "Create the private config files" -Usual "a few seconds" -Action {
        if ((Invoke-PrivateConfigInit -Python $venvPython -RepoRoot $repoRoot).ExitCode -ne 0) { "WARN" }
    }
    if ($init.Status -eq "OK") { return }
    New-Item -ItemType Directory -Force -Path (Join-Path $repoRoot "config\private") | Out-Null
    Write-SetupLine -Level WARN -Text ("Some private config files were not created; the Hub still starts. Run: " +
        (ConvertTo-ArgumentString @($venvPython, (Join-Path $repoRoot "scripts\private_config.py"), "init")))
}

function Protect-HubCheckout {
    param([string]$UserId)

    # The logon task runs code from this checkout as this user; another account able to edit it could run code as us.
    if (-not (Test-AclSupported -Path $repoRoot)) { Write-NoAclWarning; return }
    if (Test-OthersCanWrite -Path $repoRoot) {
        icacls $repoRoot /inheritance:r /grant:r "${UserId}:(OI)(CI)F" "*S-1-5-18:(OI)(CI)F" "*S-1-5-32-544:(OI)(CI)F" | Out-Null
        if ($LASTEXITCODE -ne 0 -or (Test-OthersCanWrite -Path $repoRoot)) {
            $acl = Get-Acl -LiteralPath $repoRoot
            $trusted = @([Security.Principal.WindowsIdentity]::GetCurrent().User.Value, "S-1-5-18", "S-1-5-32-544", "S-1-3-0")
            $untrustedRules = @($acl.Access | Where-Object {
                if ([string]$_.AccessControlType -ne "Allow") { return $false }
                try {
                    $sid = $_.IdentityReference.Translate([Security.Principal.SecurityIdentifier]).Value
                    return -not ($trusted -contains $sid)
                } catch { return $true }
            })
            foreach ($rule in $untrustedRules) { [void]$acl.RemoveAccessRule($rule) }
            Set-Acl -LiteralPath $repoRoot -AclObject $acl
            if ((Test-OthersCanWrite -Path $repoRoot)) { throw "Could not restrict write access to the Hub checkout." }
        }
        Write-SetupLine -Text "Restricted the Hub checkout to this user, SYSTEM, and Administrators."
    }
    $parent = Split-Path -Parent $repoRoot
    if ($parent -and (Test-OthersCanWrite -Path $parent)) {
        $command = 'icacls <folder> /inheritance:r /grant:r "' + $UserId + ':(OI)(CI)F" *S-1-5-18:(OI)(CI)F *S-1-5-32-544:(OI)(CI)F'
        Write-SetupLine -Level WARN -Text ("Other accounts can write to '" + $parent + "', which holds the child MCP repositories the Hub runs as you. " +
            "Restrict it, or each child repository, the same way: " + $command)
    }
}

function Test-Autostart {
    param([string]$Name)

    $task = Get-ScheduledTask -TaskName $Name -ErrorAction SilentlyContinue
    if (-not $task) { return $false }
    return @($task.Triggers | Where-Object { $_.Enabled }).Count -gt 0
}

function Set-Autostart {
    param([string]$Name, [bool]$Enabled)

    # Only the logon trigger is switched; the task stays enabled, so batonctl start and the app's Start button still run it.
    $task = Get-ScheduledTask -TaskName $Name -ErrorAction SilentlyContinue
    if (-not $task) { throw ("The $Name task is not installed. Run: " + (Get-BatonctlCommand "install")) }
    foreach ($trigger in $task.Triggers) { $trigger.Enabled = $Enabled }
    Set-ScheduledTask -InputObject $task | Out-Null
}

function Write-Autostart {
    $state = [ordered]@{}
    foreach ($target in $autostartTasks.Keys) { $state[$target] = Test-Autostart -Name $autostartTasks[$target] }
    Write-Output ([pscustomobject]$state | ConvertTo-Json -Compress)
}

function New-LogonTrigger {
    param([string]$Name, [string]$UserId)

    # Registering again (batonctl install) keeps an autostart the user turned off.
    $wasOff = (Get-ScheduledTask -TaskName $Name -ErrorAction SilentlyContinue) -and -not (Test-Autostart -Name $Name)
    $trigger = New-ScheduledTaskTrigger -AtLogOn -User $UserId
    $trigger.Enabled = -not $wasOff
    return $trigger
}

function Register-HubTask {
    Write-SetupLine -Text "Registering the Hub's sign-in task ..."
    $serviceLauncher = Join-Path $PSScriptRoot "service_launcher.pyw"
    $action = New-ScheduledTaskAction -Execute (Get-PythonW) -Argument ('"{0}"' -f $serviceLauncher) -WorkingDirectory $repoRoot
    $userId = [Security.Principal.WindowsIdentity]::GetCurrent().Name
    Protect-HubCheckout -UserId $userId
    Protect-PrivateConfig -UserId $userId
    $trigger = New-LogonTrigger -Name $taskName -UserId $userId
    $principal = New-ScheduledTaskPrincipal -UserId $userId -LogonType Interactive -RunLevel Limited
    # A crashed service is restarted up to 3 times, one minute apart.
    $settings = New-ScheduledTaskSettingsSet -MultipleInstances IgnoreNew -ExecutionTimeLimit ([TimeSpan]::Zero) -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries -RestartCount 3 -RestartInterval (New-TimeSpan -Minutes 1)
    Register-ScheduledTask -TaskName $taskName -Action $action -Trigger $trigger -Principal $principal -Settings $settings -Force | Out-Null
    Write-SetupLine -Text "Registered the Hub's sign-in task."
}

function Stop-OldHub {
    # The old service stops the way the new one does: through its own shutdown request (its own connection file and
    # task name), never by ending the task. Nothing runs when the old Hub left no connection file.
    $connection = Join-Path $env:LOCALAPPDATA "mcp-hub\connection.json"
    if (-not (Test-Path -LiteralPath $connection -PathType Leaf)) { return }
    $previous = $env:BATONWORKS_CONNECTION_FILE
    $env:BATONWORKS_CONNECTION_FILE = $connection
    $taskName = $oldTaskName
    try { Stop-HubTask } finally { $env:BATONWORKS_CONNECTION_FILE = $previous }
}

function Stop-OldStatusApp {
    $installPath = (Get-ItemProperty -Path $oldStatusAppKey -Name InstallPath -ErrorAction SilentlyContinue).InstallPath
    if ($installPath) {
        Stop-InstalledStatusApp -Executable (Join-Path $installPath $oldStatusAppProcess) -ProcessName $oldStatusAppProcess | Out-Null
    }
}

function Move-HubTask {
    # Registers the new sign-in task (keeping an autostart the user turned off), then removes the old tasks.
    if (Get-ScheduledTask -TaskName $oldTaskName -ErrorAction SilentlyContinue) {
        $autostart = Test-Autostart -Name $oldTaskName
        Register-HubTask
        if (-not $autostart) { Set-Autostart -Name $taskName -Enabled $false }
        Unregister-ScheduledTask -TaskName $oldTaskName -Confirm:$false
        Write-SetupLine -Text "Moved the Hub's sign-in task to its new name."
    }
    if (Get-ScheduledTask -TaskName $oldStatusAppTaskName -ErrorAction SilentlyContinue) {
        Unregister-ScheduledTask -TaskName $oldStatusAppTaskName -Confirm:$false
    }
}

function Get-RenameHint {
    # The GitHub rename step, as lines to print, when origin still has the old name; nothing otherwise. It changes the
    # remote repository, so the user does it.
    if (-not (Get-Command git -ErrorAction SilentlyContinue)) { return @() }
    $origin = [string](& git -C $repoRoot remote get-url origin 2>$null)
    if ($LASTEXITCODE -ne 0 -or $origin -notmatch '/mcp-hub(\.git)?$') { return @() }
    return @(
        "The GitHub repository still has the old name. In GitHub: Settings > General > Repository name = batonworks, and update the About description.",
        ("Then run: git remote set-url origin " + ($origin -replace '/mcp-hub(\.git)?$', '/batonworks$1'))
    )
}

function Move-FromMcpHub {
    # The machine side of the move from mcp-hub (specs/011-batonworks-restructure/contracts/migration.md): stop the old task and status app, move the data
    # folders and the AI client settings (ops/migrate.py), then register the task under its new name and remove the old
    # ones. Setup's install step starts the Hub and the status app afterwards. Safe to run again.
    Stop-OldHub
    Stop-OldStatusApp
    if (-not (Test-HubEnvironment)) {
        # A folder that was renamed leaves a .venv whose editable install still points at the old path.
        $script:statusAppWasRunning = Stop-StatusApp
        Stop-VenvProcesses
        $sync = Invoke-SubStep -Name "Install Python and the Hub libraries" -Usual "1-5 minutes" -Action { Sync-HubEnvironment }
        if ($sync.Status -eq "FAILED") { throw "The Hub environment could not be prepared; the reason is shown above." }
        Restore-StatusApp
    }
    $arguments = '-m batonworks.ops.migrate "{0}"' -f $repoRoot
    $result = Invoke-Streamed -FilePath $venvPython -Arguments $arguments -WorkingDirectory $repoRoot -Label "Move from mcp-hub"
    if ($result.ExitCode -ne 0) { throw "Moving from mcp-hub failed (exit code $($result.ExitCode)); the reason is shown above." }
    foreach ($line in $result.Lines) {
        if ($line -match '^\s+manual\s') { Write-SetupLine -Level WARN -Text ("Change this by hand: " + $line.Trim()) }
    }
    Move-HubTask
    foreach ($line in Get-RenameHint) { Write-SetupLine -Text $line }
}

function Get-InstalledStatusApp {
    $installPath = (Get-ItemProperty -Path $statusAppKey -Name InstallPath -ErrorAction SilentlyContinue).InstallPath
    if (-not $installPath) { return $null }
    $exe = Join-Path $installPath "batonworks-status.exe"
    if (Test-Path -LiteralPath $exe -PathType Leaf) { return $exe }
    return $null
}

function Get-UvPath {
    $local = Join-Path $repoRoot ".tools\uv.exe"
    if (Test-Path -LiteralPath $local -PathType Leaf) { return $local }
    $found = Get-Command uv -CommandType Application -ErrorAction SilentlyContinue | Select-Object -First 1
    if ($found) { return $found.Source }
    throw "uv is not installed. Run Setup first."
}

function Start-SourceStatusApp {
    # The Qt libraries are in the desktop dependency group, not in the Hub environment: uv run adds them (--inexact keeps
    # what is there) and starts pythonw, which has no console. The app reaches the Hub only through its connection file.
    # uv.exe is a console program, and Windows Terminal ignores -WindowStyle Hidden for one: it starts with CreateNoWindow
    # (nothing is waited for). The pythonw it starts is the venv launcher Stop-StatusApp looks for.
    $arguments = "run --locked --inexact --no-default-groups --group desktop pythonw -m batonworks.desktop"
    [void](Start-HiddenProcess -FilePath (Get-UvPath) -Arguments $arguments -WorkingDirectory $repoRoot -RedirectOutput $false)
}

function Get-StatusAppVersion {
    # Inno Setup registers this per-user version; the windowed app has no stdout.
    $version = [string](Get-ItemProperty -Path $statusAppUninstallKey -Name DisplayVersion -ErrorAction SilentlyContinue).DisplayVersion
    if ($version -notmatch '^\d+\.\d+\.\d+$') {
        throw "The installed app has no valid installer version metadata."
    }
    return [version]$version
}

function Get-StatusAppAutostart {
    $runKey = "HKCU:\Software\Microsoft\Windows\CurrentVersion\Run"
    $name = "batonworks-status"
    $entry = (Get-ItemProperty -Path $runKey -Name $name -ErrorAction SilentlyContinue).$name
    return [pscustomobject]@{ Present = $null -ne $entry; Value = [string]$entry }
}

function Restore-StatusAppAutostart {
    param([pscustomobject]$State)

    $runKey = "HKCU:\Software\Microsoft\Windows\CurrentVersion\Run"
    if ($State.Present) {
        Set-ItemProperty -Path $runKey -Name "batonworks-status" -Value $State.Value | Out-Null
    } else {
        Remove-ItemProperty -Path $runKey -Name "batonworks-status" -ErrorAction SilentlyContinue | Out-Null
    }
}

function Stop-InstalledStatusApp {
    param([string]$Executable, [string]$ProcessName = "batonworks-status.exe")

    $processes = @(Get-CimInstance -ClassName Win32_Process -Filter "Name='$ProcessName'" |
        Where-Object { $_.ExecutablePath -eq $Executable })
    $closed = $false
    foreach ($process in $processes) {
        $app = Get-Process -Id $process.ProcessId -ErrorAction SilentlyContinue
        if (-not $app) { continue }
        if (-not $app.CloseMainWindow() -or -not $app.WaitForExit(30000)) {
            # A hidden window or the mini-bar has no main window to close. The app keeps no state, so stop the process.
            Stop-Process -Id $process.ProcessId -Force -ErrorAction SilentlyContinue
            if (-not $app.WaitForExit(10000)) { throw "Close the Status app and run Setup again." }
        }
        $closed = $true
    }
    return $closed
}

function Invoke-StatusAppInstaller {
    # Waits for the installer, with its output and a heartbeat shown. Silent, so its "launch the app" page never opens:
    # a wait on the running app stalled Setup.
    param([string]$Installer, [string]$Switches)

    $log = Join-Path $repoRoot "logs\status-app-installer.log"
    New-Item -ItemType Directory -Force -Path (Split-Path $log) | Out-Null
    Write-SetupLine -Text "Running the Status app installer (silent, usually under a minute) ..."
    $result = Invoke-Streamed -FilePath $Installer -Arguments ('{0} /LOG="{1}"' -f $Switches, $log) -Label "Status app installer"
    if ($result.ExitCode -ne 0) { throw "The Status app installer failed (exit code $($result.ExitCode)). Its log: $log" }
    Write-SetupLine -Text "The Status app installer finished."
}

function Update-InstalledStatusApp {
    param([string]$Installer, [string]$Executable)

    $autostart = Get-StatusAppAutostart
    $wasRunning = Stop-InstalledStatusApp -Executable $Executable
    try {
        Invoke-StatusAppInstaller -Installer $Installer -Switches "/VERYSILENT /SUPPRESSMSGBOXES /NORESTART /CLOSEAPPLICATIONS"
    } finally {
        try { Restore-StatusAppAutostart -State $autostart }
        catch { Write-SetupLine -Level WARN -Text "Could not restore the Status app sign-in setting; check it in app Settings." }
        if ($wasRunning -and (Test-Path -LiteralPath $Executable -PathType Leaf)) {
            try { Start-Process -FilePath $Executable }
            catch { Write-SetupLine -Level WARN -Text "The Status app was updated but could not be reopened; start it from the Start Menu." }
        }
    }
}

function Open-StatusApp {
    # The app keeps a single instance, so opening it again while it runs opens nothing new.
    $exe = Get-InstalledStatusApp
    if ($exe) { Start-Process -FilePath $exe } else { Start-SourceStatusApp }
}

function Get-ReleasesUrl {
    # The Releases page of this checkout's GitHub repository (its git origin), else the project's own: a ZIP download
    # has no .git, and an origin elsewhere is not where the app's releases are.
    $default = "https://github.com/$defaultReleaseRepository/releases"
    $git = Get-Command git -CommandType Application -ErrorAction SilentlyContinue | Select-Object -First 1
    if (-not $git) { return $default }
    $remote = [string](& $git.Source -C $repoRoot remote get-url origin 2>$null)
    if ($LASTEXITCODE -ne 0) { return $default }
    if ($remote -match 'github\.com[:/]([\w.-]+)/([\w.-]+?)(?:\.git)?/?$') {
        return "https://github.com/$($Matches[1])/$($Matches[2])/releases"
    }
    return $default
}

function Write-StatusAppHint {
    if (Get-InstalledStatusApp) { return }
    $command = Get-BatonctlCommand "app -Install"
    Write-SetupLine -Text "Desktop status app: not installed. Download batonworks-status-setup-<version>.exe from $(Get-ReleasesUrl)/latest, or run: $command"
}

function Get-LatestInstaller {
    param([string]$Releases)

    $api = $Releases -replace '^https://github\.com/', 'https://api.github.com/repos/'
    Enable-Tls12
    try {
        $release = Invoke-RestMethod -Uri "$api/latest" -Headers @{ Accept = "application/vnd.github+json" } -TimeoutSec 30
    } catch {
        if (Test-RateLimited $_) { throw "GitHub rate limit reached (403): it limits downloads from this network for an hour. Try again later or download from $Releases" }
        throw "Could not read the latest release (a private repository needs a manual download): $Releases"
    }
    if ($release.draft -or $release.prerelease) { throw "The latest release is not stable: $Releases" }
    # The name is checked before it becomes a file name.
    $setup = @($release.assets | Where-Object { $_.name -match '^batonworks-status-setup-\d+\.\d+\.\d+\.exe$' })[0]
    $sum = if ($setup) { @($release.assets | Where-Object { $_.name -eq "$($setup.name).sha256" })[0] } else { $null }
    if (-not $setup -or -not $sum) { throw "The latest release has no installer with its SHA-256: $Releases" }
    return $setup, $sum
}

function Find-LocalInstaller {
    $dist = Join-Path $repoRoot "dist"
    if (Test-Path -LiteralPath $dist -PathType Container) {
        $local = @(Get-ChildItem -LiteralPath $dist -Filter "batonworks-status-setup-*.exe" -File -ErrorAction SilentlyContinue | Sort-Object LastWriteTime -Descending)
        if ($local.Count -gt 0) { return $local[0].FullName }
    }
    return $null
}

function Install-ReleasedStatusApp {
    param([string]$Releases, [string]$InstalledExe)
    $setup, $sum = Get-LatestInstaller -Releases $Releases
    if ($InstalledExe) {
        $installed = Get-StatusAppVersion
        $available = [version]($setup.name -replace '^batonworks-status-setup-|\.exe$', '')
        if ($installed -ge $available) {
            Write-SetupLine -Text "The installed Status app is current or newer than the latest stable release."
            return
        }
    }
    $folder = Join-Path $env:TEMP "batonworks-status-setup"
    New-Item -ItemType Directory -Force -Path $folder | Out-Null
    $path = Join-Path $folder $setup.name
    Write-SetupLine -Text "Downloading $($setup.name) from the latest release (it can take a minute) ..."
    Invoke-Download -Uri $setup.browser_download_url -OutFile $path
    Invoke-Download -Uri $sum.browser_download_url -OutFile "$path.sha256"
    Write-SetupLine -Text "Downloaded $($setup.name)."
    $expected = ((Get-Content -LiteralPath "$path.sha256" -Raw).Trim() -split '\s+')[0].ToLowerInvariant()
    $actual = Get-Sha256Hex -Path $path
    if ($actual -ne $expected) {
        Remove-Item -LiteralPath $path -Force
        throw "The downloaded installer does not match its SHA-256; it was deleted and not run."
    }
    Write-SetupLine -Text "Running $($setup.name), checked against its SHA-256."
    if ($InstalledExe) {
        Update-InstalledStatusApp -Installer $path -Executable $InstalledExe
    } else {
        Invoke-StatusAppInstaller -Installer $path -Switches $silentFirstInstall
    }
}

function Install-StatusApp {
    # Refresh an existing executable from the stable Release only; first install keeps its fallback policy.
    $installedExe = Get-InstalledStatusApp
    try {
        Install-ReleasedStatusApp -Releases (Get-ReleasesUrl) -InstalledExe $installedExe
        return
    } catch {
        Write-SetupLine -Level WARN -Text "Could not install desktop app from GitHub release: $($_.Exception.Message)."
    }
    if ($installedExe) {
        Write-SetupLine -Level WARN -Text "The installed Status app was kept. Setup can continue; try the release update again later."
        return
    }
    $localInstaller = Find-LocalInstaller
    if ($localInstaller) {
        Write-SetupLine -Level WARN -Text "Running the build in dist/, which may be older than the release: $localInstaller"
        Invoke-StatusAppInstaller -Installer $localInstaller -Switches $silentFirstInstall
        return
    }
    Write-SetupLine -Level WARN -Text "Falling back to running the app from source."
    Start-SourceStatusApp
}

function Write-ConnectedClients {
    $headers = @{ Authorization = "Bearer $(Get-AdminToken)" }
    $status = Invoke-RestMethod -Uri "$(Get-HubUrl)/dashboard/api/status" -Method Get -Headers $headers -TimeoutSec 5
    if (-not $status.extensions.activityUi) {
        Write-Output "Mode: fast (activity UI off; turn on Track AI clients in the desktop app, or start with -Ui)"
        return
    }
    Write-Output "Mode: activity UI on"
    $clients = @($status.clients)
    $live = @($clients | Where-Object live | ForEach-Object { if ($_.connections -gt 1) { "$($_.client) x$($_.connections)" } else { $_.client } })
    $recent = @($clients | Where-Object { -not $_.live } | ForEach-Object client)
    Write-Output ("Clients: {0}{1}" -f $live.Count, $(if ($live.Count) { " ($($live -join ', '))" } else { "" }))
    if ($recent.Count) { Write-Output ("Recently active (30 min): {0}" -f ($recent -join ", ")) }
}

function Write-HubStatus {
    $task = Get-ScheduledTask -TaskName $taskName -ErrorAction SilentlyContinue
    $taskState = if ($task) { [string]$task.State } else { "NotInstalled" }
    $health = Test-HubHealth
    Write-Output ("Task: {0}; HTTP health: {1}" -f $taskState, $(if ($health) { "healthy" } else { "unavailable" }))
    if ($health) { Write-ConnectedClients }
}

function Invoke-AcceptPins {
    $headers = @{ Authorization = "Bearer $(Get-AdminToken)" }
    $body = if ($ServerId) { @{ server_id = $ServerId } | ConvertTo-Json -Compress } else { "{}" }
    $res = Invoke-RestMethod -Uri "$(Get-HubUrl)/dashboard/api/security/pins/accept" -Method Post -Headers $headers -ContentType "application/json" -Body $body -TimeoutSec 10
    Write-Output ($res | ConvertTo-Json -Depth 4 -Compress)
}

# --- uninstall: removes what Setup installed, never what the user filled in ---------------------------------------------

function Test-InsideRepo {
    # True only for a path below this repository (never the repository itself).
    param([string]$Path)
    # Both sides through GetFullPath: Windows PowerShell expands an 8.3 short name (RUNNER~1) there, so a root
    # given in short form would otherwise never match.
    $prefix = [IO.Path]::GetFullPath($repoRoot).TrimEnd("\") + "\"
    return [IO.Path]::GetFullPath($Path).StartsWith($prefix, [StringComparison]::OrdinalIgnoreCase)
}

function Assert-UninstallRoot {
    $pyproject = Join-Path $repoRoot "pyproject.toml"
    $isRepo = (Test-Path -LiteralPath $pyproject -PathType Leaf) -and ((Get-Content -LiteralPath $pyproject -Raw) -match '(?m)^name\s*=\s*"batonworks"')
    if (-not $isRepo -or $repoRoot.Length -le 3 -or $repoRoot -eq $env:USERPROFILE) {
        throw "This does not look like the batonworks repository, so nothing was removed."
    }
}

function Get-UninstallTargets {
    # Folders inside the repository that Setup creates. Not listed: config\private, the child repositories, the data under
    # %LOCALAPPDATA% and %APPDATA%, vendor\ (the BitNet runtime and model, installed from the app on request) and the
    # build\ and dist\ folders of a build.
    $targets = @(".venv", ".tools", ".uv-cache", "logs") | ForEach-Object { Join-Path $repoRoot $_ }
    return @($targets | Where-Object { (Test-Path -LiteralPath $_) -and (Test-InsideRepo $_) })
}

function Write-UninstallPlan {
    param([string[]]$Targets)
    Write-SetupLine -Text "Uninstall removes the Hub's sign-in task, the Status app with its sign-in entry, and these folders of the repository:"
    foreach ($target in $Targets) { Write-SetupLine -Text ("  " + $target.Substring($repoRoot.Length + 1)) }
    if (-not $Targets.Count) { Write-SetupLine -Text "  (none: they are already gone)" }
    Write-SetupLine -Text "It keeps config\private, the child repositories, the data under %LOCALAPPDATA% and %APPDATA%, the AI clients' settings, vendor\ (BitNet), and the Python, Node.js and Git that winget installed."
}

function Confirm-Uninstall {
    if ($Yes) { return }
    if ((Read-Host "Type YES to remove these") -cne "YES") { throw "Cancelled: nothing was removed." }
}

function Stop-HubForUninstall {
    try { Stop-HubTask }
    catch {
        # The processes are stopped below (Stop-RepoProcesses): the Hub is never stopped by killing its task.
        Write-SetupLine -Level WARN -Text ("The Hub did not stop gracefully ({0}); its processes are stopped next." -f $_.Exception.Message)
    }
}

function Remove-HubTask {
    if (-not (Get-ScheduledTask -TaskName $taskName -ErrorAction SilentlyContinue)) { return }
    Unregister-ScheduledTask -TaskName $taskName -Confirm:$false
    Write-SetupLine -Text "Removed the scheduled task $taskName."
}

function Wait-StatusAppRemoved {
    # Inno Setup's uninstaller hands over to a copy of itself and returns at once: wait for the app to be gone.
    $deadline = (Get-Date).AddSeconds(60)
    while ((Get-Date) -lt $deadline) {
        if (-not (Get-InstalledStatusApp) -and -not (Test-Path -Path $statusAppUninstallKey)) { return $true }
        Start-Sleep -Milliseconds 500
    }
    return $false
}

function Uninstall-StatusApp {
    $executable = Get-InstalledStatusApp
    $registered = [string](Get-ItemProperty -Path $statusAppUninstallKey -Name UninstallString -ErrorAction SilentlyContinue).UninstallString
    if (-not $executable -and -not $registered) { Write-SetupLine -Text "The Status app is not installed."; return }
    if ($executable) { [void](Stop-InstalledStatusApp -Executable $executable) }
    $uninstaller = if ($registered -match '^"([^"]+)"') { $Matches[1] } else { $registered.Trim() }
    if ($uninstaller -and (Test-Path -LiteralPath $uninstaller -PathType Leaf)) {
        $result = Invoke-Streamed -FilePath $uninstaller -Arguments "/VERYSILENT /SUPPRESSMSGBOXES /NORESTART" -Label "Status app uninstaller"
        if ($result.ExitCode -ne 0) { Write-SetupLine -Level WARN -Text "The Status app uninstaller exited with code $($result.ExitCode); remove it in Windows Settings > Apps." }
        elseif (-not (Wait-StatusAppRemoved)) { Write-SetupLine -Level WARN -Text "The Status app is still listed after a minute; remove it in Windows Settings > Apps." }
        else { Write-SetupLine -Text "Removed the Status app." }
    }
    Remove-ItemProperty -Path "HKCU:\Software\Microsoft\Windows\CurrentVersion\Run" -Name "batonworks-status" -ErrorAction SilentlyContinue
}

function Stop-RepoProcesses {
    # Python and uv processes that run from this repository (the Hub, the children that borrow its .venv) lock its files.
    $prefix = $repoRoot.TrimEnd("\") + "\"
    $names = @("python.exe", "pythonw.exe", "uv.exe")
    $running = @(Get-CimInstance -ClassName Win32_Process | Where-Object {
        $names -contains $_.Name -and $_.ProcessId -ne $PID -and (
            ($_.ExecutablePath -and $_.ExecutablePath.StartsWith($prefix, [StringComparison]::OrdinalIgnoreCase)) -or
            ($_.CommandLine -and $_.CommandLine.IndexOf($repoRoot, [StringComparison]::OrdinalIgnoreCase) -ge 0)) })
    foreach ($process in $running) {
        Write-SetupLine -Text ("Stopping {0} (process {1})." -f $process.Name, $process.ProcessId)
        Stop-Process -Id $process.ProcessId -Force -ErrorAction SilentlyContinue
    }
    if ($running.Count) { Start-Sleep -Seconds 1 }
}

function Remove-ReparsePoints {
    # A junction or symlink is removed as the link it is: Remove-Item -Recurse in Windows PowerShell 5.1 would follow it
    # and delete what it points to.
    param([string]$Path)
    $root = Get-Item -LiteralPath $Path -Force
    $links = @($root) + @(Get-ChildItem -LiteralPath $Path -Recurse -Force -Attributes ReparsePoint -ErrorAction SilentlyContinue)
    foreach ($link in @($links | Where-Object { $_.Attributes -band [IO.FileAttributes]::ReparsePoint })) {
        if ($link.PSIsContainer) { & cmd.exe /c rmdir ('"{0}"' -f $link.FullName) 2>$null | Out-Null }
        else { Remove-Item -LiteralPath $link.FullName -Force -ErrorAction SilentlyContinue }
    }
}

function Remove-RepoFolder {
    param([string]$Path)
    if (-not (Test-InsideRepo $Path)) { throw "Refusing to remove a path outside the repository: $Path" }
    if (-not (Test-Path -LiteralPath $Path)) { return }
    $name = $Path.Substring($repoRoot.Length + 1)
    Remove-ReparsePoints -Path $Path
    for ($attempt = 1; (Test-Path -LiteralPath $Path) -and $attempt -le 3; $attempt++) {
        try { Remove-Item -LiteralPath $Path -Recurse -Force -ErrorAction Stop }
        catch { & cmd.exe /c rd /s /q ('"{0}"' -f $Path) 2>$null | Out-Null; Start-Sleep -Seconds 2 }
    }
    if (Test-Path -LiteralPath $Path) { Write-SetupLine -Level WARN -Text "Could not remove $name completely (a file is in use); close what uses it and run uninstall again." }
    else { Write-SetupLine -Text "Removed $name." }
}

function Invoke-Uninstall {
    Assert-UninstallRoot
    $targets = Get-UninstallTargets
    Write-UninstallPlan -Targets $targets
    if ($WhatIf) { Write-SetupLine -Text "-WhatIf: nothing was removed."; return }
    Confirm-Uninstall
    Stop-HubForUninstall
    Remove-HubTask
    Uninstall-StatusApp
    Stop-RepoProcesses
    foreach ($target in $targets) { Remove-RepoFolder -Path $target }
    Write-SetupLine -Text ("Uninstalled. To install again, run Setup.cmd.")
}

# Dot-sourcing (. .\scripts\batonctl.ps1, as the tests do) loads the functions and runs no command.
if ($MyInvocation.InvocationName -eq ".") { return }

# A failure ends with one plain line, never a PowerShell stack trace. The switch below is not indented, so the
# command bodies keep their place in the file.
try {
switch ($Command) {
    "install" {
        if (-not $env:BATONWORKS_SETUP_LOG) { Write-Output ("Log: " + (Start-SetupLog)) }
        # Stop first: a running service locks .venv\Scripts\batonworks-service.exe, which uv sync may need to replace.
        if (Test-HubHealth) { Stop-HubTask }
        Initialize-HubEnvironment
        Initialize-PrivateConfig
        Register-HubTask
        Start-HubTask -SkipPrepare -Ui:$Ui
        Open-StatusApp
        Write-SetupLine -Text "Installed and started the per-user batonworks task."
        Write-StatusAppHint
    }
    "status" {
        Write-HubStatus
        if (-not (Test-HubHealth)) { exit 1 }
    }
    "preflight" { exit (Invoke-Preflight) }
    "update" { Start-Update }
    "start" {
        Start-HubTask -Ui:$Ui
        Write-HubStatus
    }
    "stop" {
        Stop-HubTask
        Write-SetupLine -Text "Stopped the batonworks scheduled task."
    }
    "restart" {
        Stop-HubTask
        Start-HubTask -Ui:$Ui
        Write-SetupLine -Text "Restarted the batonworks scheduled task."
    }
    "app" {
        if ($Install) { Install-StatusApp } else { Open-StatusApp; Write-StatusAppHint }
    }
    "autostart" {
        if ($Target) {
            if (-not $State) { throw ("Choose the new state: " + (Get-BatonctlCommand "autostart -Target $Target -State on|off")) }
            Set-Autostart -Name $autostartTasks[$Target] -Enabled ($State -eq "on")
        }
        Write-Autostart
    }
    "pins" { Invoke-AcceptPins }
    "migrate" {
        if (-not $env:BATONWORKS_SETUP_LOG) { Write-Output ("Log: " + (Start-SetupLog)) }
        Move-FromMcpHub
    }
    "uninstall" { Invoke-Uninstall }
}
} catch {
    Write-TerminalFailure -Message $_.Exception.Message
    exit 1
}
