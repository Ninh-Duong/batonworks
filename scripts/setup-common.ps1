# Shared by setup.ps1, batonctl.ps1, and start.ps1 (dot-sourced; it defines functions only and changes nothing when loaded).
# Windows PowerShell 5.1 reads a BOM-less script as ANSI, so this file is ASCII only.
#
# - Write-SetupLine / Start-SetupLog: one timestamped line on the console and in logs\setup-<time>.log. The log's
#   path travels in the BATONWORKS_SETUP_LOG variable, so batonctl.ps1 (started by Setup) writes to the same file. The log
#   context is [<step>/<sub-step>]; the step number travels in BATONWORKS_SETUP_STEP.
# - Invoke-Streamed: runs a hidden process and shows its stdout and stderr line by line, with a heartbeat when it is quiet.
# - Resolve-SetupFailure: turns a failure into a plain "Why" and "Next". Nothing here reads configuration values.
# - Get-BatonctlCommand: the one way a command for the user is printed: it runs as typed from a fresh PowerShell window.

$script:SetupContext = "-/-"
$script:SetupLastTail = @()
$script:SetupMaxLines = 500
$script:SetupTailSize = 10
$script:DownloadRetryDelaySeconds = 2
$script:DownloadTimeoutSeconds = 120

function Get-Sha256Hex {
    # .NET hashing: the cmdlet-based hash is missing from some powershell.exe builds that batonctl starts (CI runner).
    param([Parameter(Mandatory)][string]$Path)
    $sha = [Security.Cryptography.SHA256]::Create()
    try {
        return ([BitConverter]::ToString($sha.ComputeHash([IO.File]::ReadAllBytes($Path))) -replace '-', '').ToLowerInvariant()
    } finally {
        $sha.Dispose()
    }
}

function Enable-Tls12 {
    # Windows PowerShell 5.1 can default to TLS 1.0/1.1, which GitHub and astral.sh refuse.
    [Net.ServicePointManager]::SecurityProtocol = [Net.ServicePointManager]::SecurityProtocol -bor [Net.SecurityProtocolType]::Tls12
}

function Test-RateLimited {
    # GitHub answers 403 with X-RateLimit-Remaining: 0 when this network used its 60 anonymous requests an hour.
    param($ErrorRecord)
    $response = $ErrorRecord.Exception.Response
    if (-not $response) { return $false }
    try { return ([int]$response.StatusCode -eq 403) -and ("$($response.Headers['X-RateLimit-Remaining'])" -eq "0") } catch { return $false }
}

function Invoke-Download {
    # One download for every site: TLS 1.2, no progress bar (it slows Windows PowerShell 5.1 several times over), and
    # up to $Attempts tries with a growing pause. A rate limit is not retried: waiting a few seconds cannot help.
    param(
        [Parameter(Mandatory)][string]$Uri,
        [Parameter(Mandatory)][string]$OutFile,
        [int]$Attempts = 3,
        [int]$RetryDelaySeconds = $script:DownloadRetryDelaySeconds
    )
    Enable-Tls12
    $ProgressPreference = "SilentlyContinue"
    for ($attempt = 1; $attempt -le $Attempts; $attempt++) {
        # -TimeoutSec: Windows PowerShell 5.1 waits for ever by default, so a stalled connection froze Setup.
        try { Invoke-WebRequest -Uri $Uri -OutFile $OutFile -UseBasicParsing -TimeoutSec $script:DownloadTimeoutSeconds; return } catch {
            if (Test-RateLimited $_) { throw "GitHub rate limit reached (403) while downloading $Uri." }
            if ($attempt -eq $Attempts) { throw "Could not download $Uri after $Attempts attempts: $($_.Exception.Message)" }
            Start-Sleep -Seconds ($RetryDelaySeconds * $attempt)
        }
    }
}

function Test-UvAtLeast {
    # An older uv may not read uv.lock, so one on PATH is used only when it is at least the pinned version.
    param([string]$UvPath, [version]$Minimum)
    try { $text = (& $UvPath --version 2>$null) -join " " } catch { return $false }
    if ($text -notmatch 'uv (\d+\.\d+\.\d+)') { return $false }
    return [version]$Matches[1] -ge $Minimum
}

function Format-Duration {
    param([TimeSpan]$Span)
    if ($Span.TotalSeconds -lt 60) { return "{0}s" -f [int][math]::Floor($Span.TotalSeconds) }
    return "{0}m {1}s" -f [int][math]::Floor($Span.TotalMinutes), $Span.Seconds
}

function Get-BatonctlCommand {
    # Runnable as typed, from any folder: the default execution policy blocks a bare .\scripts\batonctl.ps1.
    param([string]$Arguments)
    return 'powershell -ExecutionPolicy Bypass -File "{0}" {1}' -f (Join-Path $PSScriptRoot "batonctl.ps1"), $Arguments
}

function ConvertTo-ArgumentString {
    # One command-line string for a process: an argument with a space or a quote is quoted.
    param([string[]]$Arguments)
    return (@($Arguments | ForEach-Object {
        if ($_ -eq "" -or $_ -match '[\s"]') { '"' + ($_ -replace '"', '\"') + '"' } else { $_ }
    }) -join " ")
}

function Set-SetupContext {
    # The log context is "<step>/<sub-step>": the step number is kept in BATONWORKS_SETUP_STEP so batonctl, which Setup starts
    # as a separate process, writes the same step.
    param([string]$Step = "", [string]$SubStep = "")
    if ($Step) { $env:BATONWORKS_SETUP_STEP = $Step }
    $stepText = if ($env:BATONWORKS_SETUP_STEP) { $env:BATONWORKS_SETUP_STEP } else { "-" }
    $script:SetupContext = "{0}/{1}" -f $stepText, $(if ($SubStep) { $SubStep } else { "-" })
}

function Write-SetupLine {
    # Level: INFO, OUT, ERR (a process's output), WARN, FAIL. The log line is "<time> <LEVEL> [<context>] <text>".
    # NoLog: only show it (the line was already logged by the process that printed it).
    param(
        [Parameter(Mandatory)][AllowEmptyString()][string]$Text,
        [ValidateSet("INFO", "OUT", "ERR", "WARN", "FAIL")][string]$Level = "INFO",
        [string]$Context = "",
        [string]$Indent = "",
        [string]$Color = "",
        [switch]$NoLog
    )
    $log = $env:BATONWORKS_SETUP_LOG
    if ($log -and -not $NoLog) {
        if (-not $Context) { $Context = $script:SetupContext }
        $line = "{0} {1} [{2}] {3}" -f (Get-Date -Format "yyyy-MM-ddTHH:mm:ss"), $Level, $Context, $Text
        # A log that cannot be written never stops Setup.
        try { [IO.File]::AppendAllText($log, $line + [Environment]::NewLine, [Text.UTF8Encoding]::new($false)) } catch { $null = $_ }
    }
    switch ($Level) {
        "WARN" { Write-Warning $Text }
        "FAIL" { Write-Host ($Indent + $Text) -ForegroundColor Red }
        default { if ($Color) { Write-Host ($Indent + $Text) -ForegroundColor $Color } else { Write-Host ($Indent + $Text) } }
    }
}

function Start-SetupLog {
    # Creates logs\setup-<time>.log, keeps the 5 newest setup logs, and names the new one in BATONWORKS_SETUP_LOG.
    param([string]$LogDirectory = (Join-Path (Split-Path -Parent $PSScriptRoot) "logs"))

    New-Item -ItemType Directory -Force -Path $LogDirectory | Out-Null
    $old = @(Get-ChildItem -LiteralPath $LogDirectory -Filter "setup-*.log" -File | Sort-Object Name -Descending | Select-Object -Skip 4)
    foreach ($file in $old) { Remove-Item -LiteralPath $file.FullName -Force -ErrorAction SilentlyContinue }
    $path = Join-Path $LogDirectory ("setup-{0}.log" -f (Get-Date -Format "yyyyMMdd-HHmmss"))
    [IO.File]::AppendAllText($path, "")
    $env:BATONWORKS_SETUP_LOG = $path
    return $path
}

function Get-SetupLogTail {
    # The last lines of the active log, without their time, level, and context.
    param([int]$Count = $script:SetupTailSize)

    $log = $env:BATONWORKS_SETUP_LOG
    if (-not $log -or -not (Test-Path -LiteralPath $log -PathType Leaf)) { return @() }
    return @(Get-Content -LiteralPath $log -Tail $Count | ForEach-Object { $_ -replace '^\S+ \S+ \[[^\]]*\] ', '' })
}

function New-StreamState {
    param([IO.StreamReader]$Reader, [string]$Level, [bool]$NoLog, [string]$Indent)
    return [pscustomobject]@{ Reader = $Reader; Level = $Level; NoLog = $NoLog; Indent = $Indent; Task = $Reader.ReadLineAsync() }
}

function Receive-StreamLine {
    # Takes the next finished line of one stream, shows and logs it, and starts the next read. $true when it got a line.
    # A line with no letter or digit (a spinner, a rule) is dropped.
    param($State, [Collections.Generic.Queue[string]]$Tail, [Collections.Generic.List[string]]$All, [string]$Context)

    if (-not $State.Task -or -not $State.Task.IsCompleted) { return $false }
    try { $line = $State.Task.Result } catch { $line = $null }
    if ($null -eq $line) { $State.Task = $null; return $false }
    $State.Task = $State.Reader.ReadLineAsync()
    if ($line -notmatch '[A-Za-z0-9]') { return $true }
    Write-SetupLine -Text $line -Level $State.Level -Context $Context -Indent $State.Indent -NoLog:$State.NoLog
    $Tail.Enqueue($line)
    if ($Tail.Count -gt $script:SetupTailSize) { [void]$Tail.Dequeue() }
    if ($All.Count -lt $script:SetupMaxLines) { $All.Add($line) }
    return $true
}

function Start-HiddenProcess {
    # No console at all: Windows Terminal as default terminal ignores -WindowStyle Hidden. Stdin is closed at once, so a
    # tool that asks a question gets the end of the input instead of waiting for a key nobody can press. With
    # -RedirectOutput:$false the process is only started (a long-running program with no output to read).
    param([string]$FilePath, [string]$Arguments, [string]$WorkingDirectory, [hashtable]$Environment = @{}, [bool]$RedirectOutput = $true)

    $startInfo = [Diagnostics.ProcessStartInfo]::new($FilePath, $Arguments)
    $startInfo.UseShellExecute = $false
    $startInfo.CreateNoWindow = $true
    $startInfo.RedirectStandardInput = $RedirectOutput
    $startInfo.RedirectStandardOutput = $RedirectOutput
    $startInfo.RedirectStandardError = $RedirectOutput
    if ($WorkingDirectory) { $startInfo.WorkingDirectory = $WorkingDirectory }
    foreach ($name in $Environment.Keys) { $startInfo.EnvironmentVariables[[string]$name] = [string]$Environment[$name] }
    $process = [Diagnostics.Process]::Start($startInfo)
    if ($RedirectOutput) { $process.StandardInput.Close() }
    return $process
}

function Stop-ProcessTree {
    # The process and everything it started: a program that waits on a hidden window (winget asking for permission) has
    # children, and stopping only the parent would leave them running.
    param([int]$ProcessId)
    & (Join-Path $env:SystemRoot "System32\taskkill.exe") /PID $ProcessId /T /F 2>&1 | Out-Null
}

function Get-WaitingOn {
    # " (running: a.exe, b.exe)" for the programs the process started, so a quiet step says what it waits for.
    param([int]$ProcessId)
    try {
        $names = @(Get-CimInstance -ClassName Win32_Process -Filter ("ParentProcessId={0}" -f $ProcessId) -ErrorAction Stop |
            Select-Object -ExpandProperty Name -First 3)
    } catch { return "" }
    if (-not $names.Count) { return "" }
    return " (running: " + ($names -join ", ") + ")"
}

function Invoke-Streamed {
    # Shows stdout and stderr as they arrive (console and log), a "still working" line after HeartbeatSeconds without
    # output, and returns the exit code, the last lines, every line (up to 500), and how many were PowerShell warnings
    # (a nested batonctl prints its WARN lines that way). Both streams are read with ReadLineAsync, because a
    # DataReceived handler written in PowerShell has no runspace on the thread that calls it and drops lines.
    # NoLog: the child already writes the Setup log itself (batonctl), so its lines are only shown.
    # TimeoutSeconds: after this long the process and its children are stopped, TimedOut is true and the exit code is
    # 124; 0 waits for ever. After a minute of silence the "still working" line names the programs the process started.
    param(
        [Parameter(Mandatory)][string]$FilePath,
        [string]$Arguments = "",
        [string]$Label = "",
        [string]$Context = "",
        [string]$WorkingDirectory = "",
        [int]$HeartbeatSeconds = 20,
        [hashtable]$Environment = @{},
        [string]$Indent = "     ",
        [int]$TimeoutSeconds = 0,
        [switch]$NoLog
    )
    if (-not $Label) { $Label = Split-Path -Leaf $FilePath }
    $process = Start-HiddenProcess -FilePath $FilePath -Arguments $Arguments -WorkingDirectory $WorkingDirectory -Environment $Environment
    $streams = @((New-StreamState $process.StandardOutput "OUT" $NoLog.IsPresent $Indent), (New-StreamState $process.StandardError "ERR" $NoLog.IsPresent $Indent))
    $tail = [Collections.Generic.Queue[string]]::new()
    $all = [Collections.Generic.List[string]]::new()
    $clock = [Diagnostics.Stopwatch]::StartNew()
    $quiet = [Diagnostics.Stopwatch]::StartNew()
    $drain = [Diagnostics.Stopwatch]::new()
    $silent = [Diagnostics.Stopwatch]::StartNew()  # since the last line of output; $quiet also restarts at each "still working"
    $timedOut = $false
    while (@($streams | Where-Object { $_.Task }).Count -gt 0) {
        $tasks = [Threading.Tasks.Task[]]@($streams | Where-Object { $_.Task } | ForEach-Object { $_.Task })
        [void][Threading.Tasks.Task]::WaitAny($tasks, 1000)
        $received = $false
        foreach ($state in $streams) { if (Receive-StreamLine -State $state -Tail $tail -All $all -Context $Context) { $received = $true } }
        if ($received) { $quiet.Restart(); $silent.Restart(); $drain.Reset() } elseif ($process.HasExited -and -not $drain.IsRunning) { $drain.Start() }
        # A process that left a helper behind can keep its pipes open after it exited: stop waiting for them after 2 s.
        if ($drain.Elapsed.TotalSeconds -ge 2) { break }
        if ($TimeoutSeconds -gt 0 -and -not $timedOut -and $clock.Elapsed.TotalSeconds -ge $TimeoutSeconds) {
            $timedOut = $true
            $message = "Timed out after {0}: {1}" -f (Format-Duration $clock.Elapsed), $Label
            Write-SetupLine -Text ("     " + $message) -Level WARN -Context $Context
            $tail.Enqueue($message)
            Stop-ProcessTree -ProcessId $process.Id
        }
        if ($quiet.Elapsed.TotalSeconds -ge $HeartbeatSeconds) {
            $waiting = if ($silent.Elapsed.TotalSeconds -ge 60) { Get-WaitingOn -ProcessId $process.Id } else { "" }
            Write-SetupLine -Text ("     ... still working: {0} ({1}){2}. Do not close this window." -f $Label, (Format-Duration $clock.Elapsed), $waiting) -Context $Context
            $quiet.Restart()
        }
    }
    $process.WaitForExit()
    $script:SetupLastTail = @($tail.ToArray())
    return [pscustomobject]@{
        ExitCode = $(if ($timedOut) { 124 } else { $process.ExitCode })
        TimedOut = $timedOut
        Tail     = $script:SetupLastTail
        Lines    = @($all.ToArray())
        Warnings = @($all | Where-Object { $_ -match '^WARNING: ' }).Count
    }
}

# Known failures, checked in this order. Each class has a plain reason and one next step; see
# specs/010-setup-reliability-hardening/data-model.md.
$script:FailurePatterns = [ordered]@{
    timed_out    = 'Timed out after'
    no_winget   = 'winget.*(is not installed|not recognized|not found|cannot be found)|Windows Package Manager'
    rate_limit   = 'rate limit|\(403\)|403 \(Forbidden\)'
    files_locked = 'os error 32|being used by another process|failed to remove file|Access is denied.*\.venv'
    acl_failed   = 'Could not restrict (write )?access'
    no_acl       = 'icacls'
    not_admin    = 'automatic install failed|elevat|requires administrator|Access is denied|cancelled by the user'
    network      = 'secure channel|No such host|timed out|unable to connect|error sending request|dns error|connection (was )?(closed|refused|reset)|remote name could not be resolved|could not resolve host|failed to connect to'
    child_check  = '(?m)^\s*\S+\s+FAIL\s'
}

function Get-FailureClass {
    param([string]$Text)
    foreach ($class in $script:FailurePatterns.Keys) { if ($Text -match $script:FailurePatterns[$class]) { return $class } }
    return "unknown"
}

function Resolve-SetupFailure {
    # Returns Class, Why, and Next. An unknown failure shows the last output lines and the log path instead.
    param([string[]]$Tail = @(), [string]$Message = "", [string]$Class = "")

    $lines = @($Tail | Select-Object -Last $script:SetupTailSize)
    if (-not $Class) { $Class = Get-FailureClass -Text ((@($Message) + $lines) -join "`n") }
    $runtime = if (("$Message " + ($lines -join " ")) -match 'winget\s+([\w.]+)\)') { $Matches[1] } else { "the required program" }
    $reasons = @{
        network      = @("No internet connection, or a proxy blocks it.", "Check the connection, then run Setup again.")
        rate_limit   = @("GitHub limits downloads from this network for an hour.", "Wait one hour, or download the installer from the Releases page.")
        no_winget    = @("Windows Package Manager (winget) is not installed.", "Install 'App Installer' from the Microsoft Store, or Git from git-scm.com, then run Setup again.")
        not_admin    = @("Windows did not allow installing $runtime.", "Ask an administrator to install $runtime, then run Setup again.")
        files_locked = @("AI clients or the status app are using Hub files.", "Close the AI clients and the status app, then run Setup again.")
        acl_failed   = @("Windows would not let Setup restrict the Hub files to your account.", "Make sure you own the batonworks folder and can change its permissions (Properties > Security), then run Setup again.")
        no_acl       = @("This drive does not support Windows permissions.", "Setup continued; move batonworks to an NTFS drive for better protection.")
        timed_out    = @("A program did not finish in time and was stopped.", "Check the network, and look for a Windows permission window hidden behind other windows (winget asks for one), then run Setup again.")
        child_check  = @("A child MCP or the Hub did not pass its check (the FAIL line above).", "Fix what that line names (the child's account in config\private, or its network; for the Hub, logs\batonworks.jsonl), then run Setup again.")
    }
    if ($reasons.ContainsKey($Class)) { return [pscustomobject]@{ Class = $Class; Why = $reasons[$Class][0]; Next = $reasons[$Class][1] } }
    $shown = if ($lines.Count) { $lines } else { @($Message) }
    $log = if ($env:BATONWORKS_SETUP_LOG) { $env:BATONWORKS_SETUP_LOG } else { "(no log file for this run)" }
    return [pscustomobject]@{
        Class = "unknown"
        Why   = "The step stopped with an error. Last lines:`n" + ($shown -join "`n")
        Next  = "See the full log: $log"
    }
}

function Write-SetupFailure {
    param($Failure)
    $why = @($Failure.Why -split "`n")
    Write-SetupLine -Text ("     Why: " + $why[0]) -Level FAIL
    foreach ($line in ($why | Select-Object -Skip 1)) { Write-SetupLine -Text ("          " + $line) -Level FAIL }
    Write-SetupLine -Text ("     Next: " + $Failure.Next) -Level FAIL
}

function Get-SubStepFailure {
    # The plain Why and Next for a failed sub-step, from its exception message and the tail its last process printed (or the
    # end of the log). $null when the output already ends with a Next line: a nested batonctl explained its own failure.
    param([string]$Message = "")

    $tail = @($script:SetupLastTail)
    if (-not $tail.Count) { $tail = @(Get-SetupLogTail) }
    if (-not $Message -and @($tail | Where-Object { $_ -match '^\s*Next: ' }).Count) { return $null }
    return Resolve-SetupFailure -Message $Message -Tail $tail
}

function Write-TerminalFailure {
    # The last line of a script that stops: the message, and its Why and Next when the failure is a known one.
    param([string]$Message)

    Write-SetupLine -Text $Message -Level FAIL
    $failure = Resolve-SetupFailure -Message $Message
    if ($failure.Class -ne "unknown") { Write-SetupFailure -Failure $failure; return }
    if ($env:BATONWORKS_SETUP_LOG) { Write-SetupLine -Text ("     Next: See the full log: " + $env:BATONWORKS_SETUP_LOG) -Level FAIL }
}

function Invoke-SubStep {
    # Runs one named piece of work and prints "-> name ..... OK|WARN|FAILED (time)". An exception becomes FAILED with a
    # plain Why and Next, never a stack trace. The action may also return "WARN" or "FAILED" as its last output; a
    # FAILED one gets its Why and Next from the output of the last process it ran.
    param(
        [Parameter(Mandatory)][string]$Name,
        [Parameter(Mandatory)][scriptblock]$Action,
        [string]$Usual = ""
    )
    $hint = if ($Usual) { " (usually $Usual)" } else { "" }
    $outerContext = $script:SetupContext
    Set-SetupContext -SubStep $Name
    Write-SetupLine -Text ("  -> {0}{1}" -f $Name, $hint)
    $clock = [Diagnostics.Stopwatch]::StartNew()
    $script:SetupLastTail = @()
    $status = "OK"
    $failure = $null
    try {
        $last = @(& $Action) | Select-Object -Last 1
        if ($last -is [string] -and @("WARN", "FAILED") -contains $last) { $status = $last }
        if ($status -eq "FAILED") { $failure = Get-SubStepFailure }
    } catch {
        $status = "FAILED"
        $failure = Get-SubStepFailure -Message $_.Exception.Message
    }
    $level = switch ($status) { "FAILED" { "FAIL" } "WARN" { "WARN" } default { "INFO" } }
    $duration = Format-Duration $clock.Elapsed
    Write-SetupLine -Text ("  -> {0} ..... {1} ({2})" -f $Name, $status, $duration) -Level $level
    if ($failure) { Write-SetupFailure -Failure $failure }
    $script:SetupContext = $outerContext
    return [pscustomobject]@{ Name = $Name; Status = $status; Duration = $duration; Failure = $failure }
}

function Get-FilesToFill {
    # The numbered lines after "Files to fill:" in the output of `private_config.py init`, with Windows path separators.
    param([string[]]$Lines)

    $files = @()
    $listed = $false
    foreach ($line in $Lines) {
        if ($line -match '^\s*Files to fill:') { $listed = $true; continue }
        if ($listed -and $line -match '^\s*\d+\.\s+(.+?)( \(.*\))?$') { $files += (($Matches[1] -replace '/', '\') + $Matches[2]) }
    }
    return $files
}

function Invoke-PrivateConfigInit {
    # Creates every missing private configuration file from its template (never overwrites one) with the Hub's Python,
    # and returns the exit code and the files the user has to fill. ExitCode 2: there is no Hub environment yet.
    param([Parameter(Mandatory)][string]$Python, [Parameter(Mandatory)][string]$RepoRoot)

    if (-not (Test-Path -LiteralPath $Python -PathType Leaf)) { return [pscustomobject]@{ ExitCode = 2; Files = @() } }
    $tool = Join-Path $RepoRoot "scripts\private_config.py"
    $arguments = ConvertTo-ArgumentString @($tool, "init")
    $result = Invoke-Streamed -FilePath $Python -Arguments $arguments -WorkingDirectory $RepoRoot -Label "Create the private config files" -TimeoutSeconds 120
    return [pscustomobject]@{ ExitCode = $result.ExitCode; Files = @(Get-FilesToFill -Lines $result.Lines) }
}
