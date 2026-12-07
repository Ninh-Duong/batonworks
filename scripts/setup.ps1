# One unattended setup: run Setup.cmd (double-click) or
#   powershell -NoProfile -ExecutionPolicy Bypass -File scripts\setup.ps1
# It asks nothing and can be run again at any time: every step skips what is already done. It downloads the default
# child MCPs listed in config\hub.example.json, installs the Hub, checks every child in turn (a failing child never
# stops the rest), checks the Hub, and copies a message for the AI client. Account values are never typed, read,
# printed, or stored here: the user fills them in the private config files that `private_config.py init` creates
# (docs/manual-setup.md).
# Everything it prints, and everything the programs it runs print, is also written to logs\setup-<time>.log
# (setup-common.ps1). Exit code: 0, or 1 when a step FAILED.

$ErrorActionPreference = "Stop"
# Streamed process output, the Setup log, and plain failure reasons (shared with batonctl.ps1 and start.ps1).
. (Join-Path $PSScriptRoot "setup-common.ps1")
$repoRoot = (Resolve-Path (Join-Path $PSScriptRoot "..")).Path
$parent = Split-Path $repoRoot -Parent
$batonctl = Join-Path $PSScriptRoot "batonctl.ps1"
$hubPython = Join-Path $repoRoot ".venv\Scripts\python.exe"
$powershell = Join-Path $env:SystemRoot "System32\WindowsPowerShell\v1.0\powershell.exe"
$setupLogDirectory = Join-Path $repoRoot "logs"
$stepCount = 7
# Longest a program may run before it and its children are stopped (setup-common.ps1, Invoke-Streamed).
$limits = @{ Clone = 300; Winget = 900; Migrate = 900; StatusApp = 600; Install = 1500; Check = 600 }
# AI clients that docs/clients/ covers: a command on PATH or a folder in the user profile shows it is installed.
$aiClients = [ordered]@{
    "Claude Code"       = @{ Commands = @("claude"); Folders = @(".claude") }
    "Codex"             = @{ Commands = @("codex"); Folders = @(".codex") }
    "Antigravity"       = @{ Commands = @("antigravity"); Folders = @(".gemini\antigravity", ".gemini\config") }
    "Cursor"            = @{ Commands = @("cursor"); Folders = @(".cursor") }
    "VS Code (Copilot)" = @{ Commands = @("code"); Folders = @("AppData\Roaming\Code\User") }
    "Gemini CLI"        = @{ Commands = @("gemini"); Folders = @(".gemini\settings.json") }
}
$script:SetupRows = @()
$script:FailedChildren = @()
$script:FilesToFill = @()
$script:BatonctlWarnings = 0

function Update-SessionPath {
    # Node.js or Git installed a moment ago by winget is on the machine PATH, not yet in this window's.
    $env:Path = [Environment]::GetEnvironmentVariable("Path", "Machine") + ";" + [Environment]::GetEnvironmentVariable("Path", "User")
}

function Test-Command {
    param([string]$Name)
    return [bool](Get-Command $Name -CommandType Application -ErrorAction SilentlyContinue)
}

function Write-Step {
    param([int]$Number, [string]$Title)
    Set-SetupContext -Step $Number
    Write-Host ""
    Write-SetupLine -Text ("[{0}/{1}] {2}" -f $Number, $stepCount, $Title)
}

function Invoke-Batonctl {
    # batonctl runs as its own process and writes the Setup log itself (BATONWORKS_SETUP_LOG), so its output is only shown here,
    # through the same streaming and heartbeat as every other long step. $script:BatonctlWarnings: how many warnings it printed.
    param([string[]]$Arguments, [int]$TimeoutSeconds = 0)
    $command = ConvertTo-ArgumentString (@("-NoProfile", "-ExecutionPolicy", "Bypass", "-File", $batonctl) + $Arguments)
    $result = Invoke-Streamed -FilePath $powershell -Arguments $command -WorkingDirectory $repoRoot -Label ("batonctl " + ($Arguments -join " ")) -Indent "" -NoLog -TimeoutSeconds $TimeoutSeconds
    $script:BatonctlWarnings = $result.Warnings
    return $result.ExitCode -eq 0
}

function Invoke-Tool {
    # git or winget through Invoke-Streamed: its output is shown and logged, and a quiet one gets a heartbeat. Returns its exit code.
    param([Parameter(Mandatory)][string]$Name, [string[]]$Arguments = @(), [string]$Label = "", [int]$TimeoutSeconds = 0)
    $command = Get-Command $Name -CommandType Application -ErrorAction SilentlyContinue | Select-Object -First 1
    if (-not $command) { throw "$Name could not be started." }
    if (-not $Label) { $Label = $Name }
    return (Invoke-Streamed -FilePath $command.Source -Arguments (ConvertTo-ArgumentString $Arguments) -WorkingDirectory $repoRoot -Label $Label -TimeoutSeconds $TimeoutSeconds).ExitCode
}

function Get-DefaultChildren {
    # id -> repository address, the one list of default children (config\hub.example.json).
    $servers = (Get-Content -LiteralPath (Join-Path $repoRoot "config\hub.example.json") -Raw | ConvertFrom-Json).servers
    $children = [ordered]@{}
    foreach ($entry in $servers.PSObject.Properties) { $children[$entry.Name] = [string]$entry.Value.repository }
    return $children
}

function Assert-Winget {
    # Missing on some Windows 10, LTSC, Server, and Sandbox images.
    if (Test-Command winget) { return }
    throw "Windows Package Manager (winget) is not installed. It is needed to install Git."
}

function Assert-Git {
    if (Test-Command git) { return }
    Assert-Winget
    Write-SetupLine -Text "Installing Git (needed to download the child MCPs) ..."
    [void](Invoke-Tool winget @("install", "--id", "Git.Git", "-e", "--silent", "--accept-package-agreements", "--accept-source-agreements") -Label "Install Git with winget" -TimeoutSeconds $limits.Winget)
    Update-SessionPath
    if (-not (Test-Command git)) { throw "Git could not be installed. Install it from https://git-scm.com and run Setup again." }
}

function Get-ChildRepositories {
    # Clones each default child that is not already next to this repository. Returns the ones that could not be cloned.
    $children = Get-DefaultChildren
    # An empty folder (a clone that was cancelled) counts as missing: git clones into it, and a child with no files would
    # only fail later with a message that does not say the download was the problem.
    $missing = @($children.Keys | Where-Object {
        $folder = Join-Path $parent $_
        -not ((Test-Path -LiteralPath $folder -PathType Container) -and @(Get-ChildItem -LiteralPath $folder -Force | Select-Object -First 1).Count)
    })
    if (-not $missing.Count) { Write-SetupLine -Text "All default child MCPs are already next to batonworks."; return @() }
    Assert-Git
    $failed = @()
    $failedTail = @()
    foreach ($name in $missing) {
        Write-SetupLine -Text "Downloading $name ..."
        if ((Invoke-Tool git @("-C", $parent, "clone", "--quiet", $children[$name]) -Label "Download $name" -TimeoutSeconds $limits.Clone) -ne 0) {
            if (-not $failed.Count) { $failedTail = @($script:SetupLastTail) }
            $failed += $name
            Write-SetupLine -Level WARN -Text "Could not download $name; run Setup again later."
        }
    }
    # The reason shown for a failed step is the first failed download's, not the output of a later, good one.
    if ($failed.Count) { $script:SetupLastTail = $failedTail }
    return $failed
}

function Install-StatusApp {
    $script:BatonctlWarnings = 0
    if (-not (Invoke-Batonctl @("app", "-Install") -TimeoutSeconds $limits.StatusApp)) {
        Write-SetupLine -Level WARN -Text "The Status app could not be installed or refreshed. Setup will continue; try the repository's Releases page later."
        return "WARN"
    }
    if ($script:BatonctlWarnings -gt 0) { return "WARN" }
}

function Show-Check {
    # Children one after another, then the Hub (scripts/smoke.py). Returns its exit code: 1 only when something FAILED.
    $arguments = ConvertTo-ArgumentString @((Join-Path $repoRoot "scripts\smoke.py"))
    # Unbuffered, or Python holds its lines back until it exits and the step looks frozen.
    $check = Invoke-Streamed -FilePath $hubPython -Arguments $arguments -WorkingDirectory $repoRoot -Label "Check every child MCP and the Hub" -Environment @{ PYTHONUNBUFFERED = "1" } -TimeoutSeconds $limits.Check
    $script:CheckLines = @($check.Lines)
    return $check.ExitCode
}

function Get-UnreachableChildren {
    # Children that are connected and list their tools, but whose own service did not answer the check (smoke.py: "<id> FAIL
    # <n> tools, <tool> ... failed"). Returns $null when anything else failed: a child or the Hub that does not work.
    param([string[]]$Lines)
    $failed = @($Lines | Where-Object { $_ -match '^\s*\S+\s+FAIL\s' })
    if (-not $failed.Count) { return $null }
    $notWorking = @($failed | Where-Object { $_ -notmatch '^\s*\S+\s+FAIL\s+\d+ tools, \S+ .*\bfailed\b' -or $_ -match 'not connected|no exposed tools|not found|not exposed' })
    if ($notWorking.Count) { return $null }
    return @($failed | ForEach-Object { ($_ -split '\s+' | Where-Object { $_ })[0] })
}

function Resolve-CheckStatus {
    # OK, WARN or FAILED for step 5. Setup installed the Hub; a child whose own service did not answer (a wrong or expired
    # account, a VPN that is off) is a warning with its own advice, not a failed install.
    param([int]$ExitCode, [string[]]$Lines)
    if ($ExitCode -eq 0) { return "OK" }
    $unreachable = Get-UnreachableChildren -Lines $Lines
    if ($null -eq $unreachable) { return "FAILED" }
    Write-SetupLine -Level WARN -Text ("The Hub and the children are installed and running, but the service behind these did not answer: {0}." -f ($unreachable -join ", "))
    Write-SetupLine -Level WARN -Text "That is an account or network problem, not a failed install: check the address and credentials in config\private\mcps\<child>.json and that a VPN is on if it needs one; then run: $(Get-BatonctlCommand 'restart')"
    return "WARN"
}

function Find-AiClients {
    $found = @()
    foreach ($name in $aiClients.Keys) {
        $client = $aiClients[$name]
        $hasCommand = @($client.Commands | Where-Object { Test-Command $_ }).Count -gt 0
        $hasFolder = @($client.Folders | Where-Object { Test-Path -LiteralPath (Join-Path $env:USERPROFILE $_) }).Count -gt 0
        if ($hasCommand -or $hasFolder) { $found += $name }
    }
    return $found
}

function Show-AccountNextSteps {
    # The files `private_config.py init` listed: the one place each child's accounts are filled in, by the user only.
    param([string[]]$Files = @())
    if ($Files.Count) {
        Write-SetupLine -Text "Fill in these files yourself (never through Setup or an AI chat); each holds the settings of one child:"
        for ($i = 0; $i -lt $Files.Count; $i++) { Write-SetupLine -Text ("  {0}. {1}" -f ($i + 1), $Files[$i]) }
    } else {
        Write-SetupLine -Text "No config file to fill in could be listed. Run Setup again once the Hub is installed."
    }
    $smoke = '& "{0}" "{1}"' -f $hubPython, (Join-Path $repoRoot "scripts\smoke.py")
    Write-SetupLine -Text ("Then run: {0}, and {1} to check (docs/manual-setup.md)." -f (Get-BatonctlCommand "restart"), $smoke)
}

function Copy-ClientPrompt {
    param([string[]]$Clients)
    # The AI client connects itself: docs/connecting-a-client.md, prompt A, with this clone's path filled in.
    $path = $repoRoot.Replace("\", "/")
    $prompt = @"
Read $path/docs/connecting-a-client.md and follow every step to connect yourself to batonworks,
using the file for this client in $path/docs/clients/: register one MCP server named batonworks,
use the shared Windows Hub over authenticated HTTP when this client supports the documented local header helper,
or use its stdio bridge; replace any old entries for its child MCPs, install the always-on rule and the /batonworks command.
Ask me before writing global config or removing entries, and report what you changed at the end.
"@
    try { Set-Clipboard -Value $prompt; $copied = $true } catch { $copied = $false }
    if ($Clients.Count) { Write-SetupLine -Text ("AI clients found on this PC: {0}." -f ($Clients -join ", ")) }
    else { Write-SetupLine -Text "No AI client was found on this PC. Install one (Claude Code, Codex, Antigravity, Cursor, VS Code, Gemini CLI), then paste the message below." }
    Write-SetupLine -Text "Open each AI client you want to use and paste this message into it:"
    if ($copied) { Write-SetupLine -Text "(It is already copied: just paste it with Ctrl+V.)" -Color Green } else { Write-SetupLine -Text $prompt }
    Write-SetupLine -Text "The AI client sets itself up and tells you when to restart it. Then try: /batonworks mcp-jira-sync check connection"
}

function Get-WorstStatus {
    param([object[]]$Results)
    $statuses = @($Results | ForEach-Object { $_.Status })
    if ($statuses -contains "FAILED") { return "FAILED" }
    if ($statuses -contains "WARN") { return "WARN" }
    return "OK"
}

function Add-SetupRow {
    param([int]$Number, [string]$Title, [string]$Status, [string]$Duration)
    $script:SetupRows += [pscustomobject]@{ Number = $Number; Title = $Title; Status = $Status; Duration = $Duration }
}

function Invoke-SetupStep {
    # Prints the step header, runs its action, and records the worst status of the sub-steps it returned.
    param([int]$Number, [string]$Title, [string]$Short, [scriptblock]$Action)
    Write-Step $Number $Title
    $clock = [Diagnostics.Stopwatch]::StartNew()
    try {
        $results = @(& $Action | Where-Object { $_ -and $_.PSObject.Properties["Status"] })
    } catch {
        # A step that threw (a script error, not a failed program) still gets its row, its Why and Next, and the summary.
        $failure = Resolve-SetupFailure -Message $_.Exception.Message -Tail $script:SetupLastTail
        Write-SetupLine -Text ("  -> {0} ..... FAILED ({1})" -f $Short, (Format-Duration $clock.Elapsed)) -Level FAIL
        Write-SetupFailure -Failure $failure
        $results = @([pscustomobject]@{ Status = "FAILED" })
    }
    Add-SetupRow -Number $Number -Title $Short -Status (Get-WorstStatus $results) -Duration (Format-Duration $clock.Elapsed)
}

function Skip-SetupStep {
    param([int]$Number, [string]$Title, [string]$Short, [string]$Why)
    Write-Step $Number $Title
    Write-SetupLine -Text ("  -> Skipped: " + $Why) -Level WARN
    Add-SetupRow -Number $Number -Title $Short -Status "SKIPPED" -Duration "-"
}

function Format-SummaryRow {
    param([string]$Name, [string]$Status, [string]$Time)
    return "{0,-44}{1,-9}{2}" -f $Name, $Status, $Time
}

function Get-SetupTodo {
    # The numbered "What to do now" list: what failed first, then what only the user can do.
    param([object[]]$Rows, [string[]]$FailedChildren, [string[]]$Files = @())
    $todo = @()
    foreach ($row in @($Rows | Where-Object { $_.Status -eq "FAILED" })) {
        if ($row.Number -eq 2 -and $FailedChildren.Count) { $todo += ("Run Setup again later to download: {0}." -f ($FailedChildren -join ", ")) }
        else { $todo += ("Fix the problem shown for step {0} ({1}), then run Setup again." -f $row.Number, $row.Title) }
    }
    if (@($Rows | Where-Object { $_.Number -eq 5 -and $_.Status -eq "WARN" }).Count) {
        $todo += "Check the account or the network of the children named in step 5 (a wrong token, a VPN that is off), then run the check again."
    }
    foreach ($file in $Files) { $todo += ("Fill {0} (yourself, never through Setup or an AI chat)." -f $file) }
    if (-not $Files.Count) { $todo += "Run Setup again once the Hub is installed: it creates and lists the config files you fill in." }
    $todo += ("Restart the Hub: {0}" -f (Get-BatonctlCommand "restart"))
    $todo += "Open each AI client you want to use and paste the message copied in step 6 (Ctrl+V)."
    return $todo
}

function Write-SetupSummary {
    param([object[]]$Rows, [string[]]$Todo, [string]$Log)
    Write-Host ""
    Write-SetupLine -Text (Format-SummaryRow "Summary" "Status" "Time")
    foreach ($row in $Rows) {
        Write-SetupLine -Text (Format-SummaryRow ("[{0}/{1}] {2}" -f $row.Number, $stepCount, $row.Title) $row.Status $row.Duration)
    }
    Write-Host ""
    Write-SetupLine -Text "What to do now:"
    for ($i = 0; $i -lt $Todo.Count; $i++) { Write-SetupLine -Text ("  {0}. {1}" -f ($i + 1), $Todo[$i]) }
    Write-SetupLine -Text ("Full log: " + $Log)
}

function Initialize-PrivateConfigFiles {
    # `batonctl install` already created the files before it started the Hub; this lists them (it never overwrites one).
    $init = Invoke-PrivateConfigInit -Python $hubPython -RepoRoot $repoRoot
    $script:FilesToFill = @($init.Files)
    if ($init.ExitCode -eq 2) {
        Write-SetupLine -Level WARN -Text "There is no Hub environment yet, so the config files were not created. Run Setup again once the Hub is installed."
        return "WARN"
    }
    if ($init.ExitCode -ne 0) { return "FAILED" }
}

function Invoke-SetupSteps {
    Invoke-SetupStep 1 "Move from mcp-hub (only when an old installation is found)" "Move from mcp-hub" {
        # batonctl migrate stops the old task and status app, moves the data and the AI client settings, and moves the
        # sign-in task. Its warnings (an item to change by hand) make this one WARN.
        Invoke-SubStep -Name "Move an old installation to batonworks" -Usual "under a minute; longer when Python is installed first" -Action {
            $script:BatonctlWarnings = 0
            if (-not (Invoke-Batonctl @("migrate") -TimeoutSeconds $limits.Migrate)) { "FAILED" } elseif ($script:BatonctlWarnings -gt 0) { "WARN" }
        }
    }
    Invoke-SetupStep 2 "Download the default child MCPs that are missing" "Download child MCPs" {
        Invoke-SubStep -Name "Download the missing child MCPs" -Usual "1-3 minutes" -Action {
            $script:FailedChildren = @(Get-ChildRepositories)
            if ($script:FailedChildren.Count) { "FAILED" }
        }
    }
    Invoke-SetupStep 3 "Install or refresh the status app" "Install the status app" {
        Invoke-SubStep -Name "Install or refresh the status app" -Usual "under a minute" -Action { Install-StatusApp }
    }
    Invoke-SetupStep 4 "Install and start the Hub (it installs Python, Node.js, and what each child needs; Windows may ask for permission)" "Install and start the Hub" {
        # batonctl prints its own sub-steps (and its own Why and Next); its warnings make this one WARN.
        Invoke-SubStep -Name "Install and start the Hub" -Usual "3-10 minutes" -Action {
            $script:BatonctlWarnings = 0
            if (-not (Invoke-Batonctl @("install") -TimeoutSeconds $limits.Install)) { "FAILED" } elseif ($script:BatonctlWarnings -gt 0) { "WARN" }
        }
    }
    $hub = $script:SetupRows | Where-Object { $_.Number -eq 4 }
    if ($hub.Status -eq "FAILED") {
        Skip-SetupStep 5 "Check every child MCP, then the Hub" "Check the children and the Hub" "the Hub was not installed (step 4)."
        Skip-SetupStep 6 "Connect your AI clients" "Connect your AI clients" "the Hub was not installed (step 4)."
    } else {
        Invoke-SetupStep 5 "Check every child MCP, then the Hub (a missing account is only a warning)" "Check the children and the Hub" {
            Invoke-SubStep -Name "Check every child MCP and the Hub" -Usual "1-3 minutes" -Action {
                $script:CheckLines = @()
                $exit = Show-Check
                $status = Resolve-CheckStatus -ExitCode $exit -Lines $script:CheckLines
                if ($status -ne "OK") { $status }
            }
        }
        Invoke-SetupStep 6 "Connect your AI clients" "Connect your AI clients" { Copy-ClientPrompt -Clients @(Find-AiClients) }
    }
    Invoke-SetupStep 7 "Your accounts" "Your accounts" {
        Invoke-SubStep -Name "Create the private config files and list what to fill" -Usual "a few seconds" -Action { Initialize-PrivateConfigFiles }
        Show-AccountNextSteps -Files $script:FilesToFill
    }
}

function Get-PcProblems {
    # Findings about this PC that make a failure likely, in plain words: Level WARN, or FAIL when Setup cannot work at all.
    $problems = @()
    try { $free = [IO.DriveInfo]::new([IO.Path]::GetPathRoot($repoRoot)).AvailableFreeSpace / 1GB } catch { $free = $null }
    if ($null -ne $free -and $free -lt 1) {
        $problems += [pscustomobject]@{ Level = "FAIL"; Text = ("Only {0:N1} GB is free on the drive of this folder, and Setup needs about 3 GB. Free some space, then run Setup again." -f $free) }
    } elseif ($null -ne $free -and $free -lt 3) {
        $problems += [pscustomobject]@{ Level = "WARN"; Text = ("Only {0:N1} GB is free on the drive of this folder; Setup needs about 3 GB and may run out." -f $free) }
    }
    if ($repoRoot -match '[^\x00-\x7F]') {
        $problems += [pscustomobject]@{ Level = "WARN"; Text = "The folder path has characters outside plain English letters, and some Node.js tools fail on such paths. If a step fails, move batonworks to a short plain path, directly under a drive." }
    }
    if ($repoRoot.Length -gt 80) {
        $problems += [pscustomobject]@{ Level = "WARN"; Text = ("The folder path is long ({0} characters); Node.js packages nest deeply and Windows stops at 260. If a step fails, move batonworks to a shorter path." -f $repoRoot.Length) }
    }
    if ($repoRoot -match '\\OneDrive') {
        $problems += [pscustomobject]@{ Level = "WARN"; Text = "This folder is inside OneDrive, which can lock files while Setup installs them. If a step reports a file in use, move batonworks outside OneDrive." }
    }
    return $problems
}

function Test-GitHubReachable {
    try {
        Enable-Tls12
        $ProgressPreference = "SilentlyContinue"
        [void](Invoke-WebRequest -Uri "https://github.com" -Method Head -UseBasicParsing -TimeoutSec 8)
        return $true
    } catch { return $false }
}

function Invoke-PcCheck {
    # Prints what could go wrong on this PC before any work starts. Returns $false only when Setup cannot work.
    $problems = @(Get-PcProblems)
    if (-not (Test-GitHubReachable)) {
        $problems += [pscustomobject]@{ Level = "WARN"; Text = "github.com did not answer within 8 seconds, so the downloads (child repositories, uv, the status app) fail until the connection or proxy works." }
    }
    foreach ($problem in $problems) { Write-SetupLine -Level $problem.Level -Text $problem.Text }
    return -not @($problems | Where-Object { $_.Level -eq "FAIL" }).Count
}

function Write-ZipWarning {
    # A ZIP download has no .git: the Hub works, but its update path (git pull, the Releases check) needs a clone.
    if (Test-Path -LiteralPath (Join-Path $repoRoot ".git")) { return }
    Write-SetupLine -Level WARN -Text "This copy of batonworks has no .git folder (a ZIP download). It works, but Hub updates need a Git clone of the repository; clone it with Git to get updates."
}

function Invoke-Setup {
    $log = Start-SetupLog -LogDirectory $setupLogDirectory
    Write-SetupLine -Text ("batonworks setup. It asks nothing; run it again any time. Log: {0}" -f $log) -Color Green
    $script:SetupRows = @()
    $script:FailedChildren = @()
    $script:FilesToFill = @()
    Write-ZipWarning
    if (-not (Invoke-PcCheck)) { Write-SetupLine -Level FAIL -Text "Setup stopped before it changed anything. Fix the problem above, then run Setup again."; return 1 }
    Invoke-SetupSteps
    Write-SetupSummary -Rows $script:SetupRows -Todo (Get-SetupTodo -Rows $script:SetupRows -FailedChildren $script:FailedChildren -Files $script:FilesToFill) -Log $log
    if (@($script:SetupRows | Where-Object { $_.Status -eq "FAILED" }).Count) {
        Write-SetupLine -Text "Done, with problems: see FAILED above." -Color Yellow
        return 1
    }
    Write-SetupLine -Text "Done. The Hub starts by itself at every sign-in." -Color Green
    return 0
}

# Dot-sourcing (`. .\scripts\setup.ps1`, as the tests do) loads the steps without running them.
if ($MyInvocation.InvocationName -ne ".") { $script:setupExit = Invoke-Setup | Select-Object -Last 1; exit $script:setupExit }
