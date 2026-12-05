param(
    [switch]$Bridge,
    [switch]$Prepare,
    [string]$ClientName
)

$ErrorActionPreference = "Stop"
# Download with retries, hashing, and the uv version check (this file only defines functions).
. (Join-Path $PSScriptRoot "setup-common.ps1")

$repoRoot = (Resolve-Path (Join-Path $PSScriptRoot "..")).Path
$pythonVersion = (Get-Content -LiteralPath (Join-Path $repoRoot ".python-version") -Raw).Trim()
if ($pythonVersion -notmatch '^\d+\.\d+$') {
    [Console]::Error.WriteLine("Invalid .python-version; expected MAJOR.MINOR.")
    exit 2
}

$versionParts = $pythonVersion.Split(".")
$versionCheck = "import sys; raise SystemExit(sys.version_info[:2] != ($($versionParts[0]), $($versionParts[1])))"
# The uv version installed when none is found, and the SHA-256 of its installer script; update both together.
$uvVersion = "0.12.3"
$uvInstallerSha256 = "7b84813e3fad9586da122e362d4dcba1e2e611664244d004bcfc32b2fdf10430"
$uvDirectory = Join-Path $repoRoot ".tools"
$localUv = Join-Path $uvDirectory "uv.exe"
$uvPath = $null

if (Test-Path -LiteralPath $localUv -PathType Leaf) {
    $uvPath = $localUv
} else {
    $uvCommand = Get-Command uv -CommandType Application -ErrorAction SilentlyContinue | Select-Object -First 1
    if ($uvCommand -and (Test-UvAtLeast -UvPath $uvCommand.Source -Minimum ([version]$uvVersion))) {
        $uvPath = $uvCommand.Source
    } elseif ($uvCommand) {
        [Console]::Error.WriteLine("[batonworks] The uv on PATH is older than $uvVersion; using the pinned copy in the repository-local .tools directory.")
    }
}

function Test-PythonVersion {
    param([string]$Version, [string]$UvPath, [string]$CheckCode)

    if ($UvPath) {
        & $UvPath python find $Version *> $null
        if ($LASTEXITCODE -eq 0) {
            return $true
        }
    }

    $launcher = Get-Command py -CommandType Application -ErrorAction SilentlyContinue | Select-Object -First 1
    if ($launcher) {
        & $launcher.Source "-$Version" -c $CheckCode *> $null
        if ($LASTEXITCODE -eq 0) {
            return $true
        }
    }

    foreach ($name in @("python$Version", "python3", "python")) {
        $candidate = Get-Command $name -CommandType Application -ErrorAction SilentlyContinue | Select-Object -First 1
        if ($candidate) {
            & $candidate.Source -c $CheckCode *> $null
            if ($LASTEXITCODE -eq 0) {
                return $true
            }
        }
    }

    return $false
}

try {
    if (-not $uvPath) {
        New-Item -ItemType Directory -Force -Path $uvDirectory | Out-Null
        $env:UV_INSTALL_DIR = $uvDirectory
        $env:UV_NO_MODIFY_PATH = "1"
        $installerPath = Join-Path $uvDirectory "uv-installer.ps1"
        try {
            [Console]::Error.WriteLine("[batonworks] Installing uv $uvVersion into the repository-local .tools directory.")
            Invoke-Download -Uri "https://astral.sh/uv/$uvVersion/install.ps1" -OutFile $installerPath
            $installerHash = Get-Sha256Hex -Path $installerPath
            if ($installerHash -ne $uvInstallerSha256) {
                throw "The downloaded uv $uvVersion installer does not match its pinned SHA-256; it was not run."
            }
            $installer = [IO.File]::ReadAllText($installerPath)
            $output = Invoke-Expression $installer 2>&1
            foreach ($line in $output) { [Console]::Error.WriteLine([string]$line) }
        } finally {
            Remove-Item -LiteralPath $installerPath -Force -ErrorAction SilentlyContinue
            Remove-Item Env:UV_INSTALL_DIR -ErrorAction SilentlyContinue
            Remove-Item Env:UV_NO_MODIFY_PATH -ErrorAction SilentlyContinue
        }
        if (-not (Test-Path -LiteralPath $localUv -PathType Leaf)) {
            throw "The uv installer did not create .tools/uv.exe."
        }
        $uvPath = $localUv
    }

    if (-not (Test-PythonVersion -Version $pythonVersion -UvPath $uvPath -CheckCode $versionCheck)) {
        [Console]::Error.WriteLine("[batonworks] Installing Python $pythonVersion through uv.")
        $output = & $uvPath python install $pythonVersion 2>&1
        $installExitCode = $LASTEXITCODE
        foreach ($line in $output) { [Console]::Error.WriteLine([string]$line) }
        if ($installExitCode -ne 0) {
            throw "Could not install Python $pythonVersion."
        }
    }
} catch {
    [Console]::Error.WriteLine("Bootstrap failed: {0}" -f $_.Exception.Message)
    exit 1
}

Set-Location -LiteralPath $repoRoot
if ($Prepare) {
    # No default groups: an end user's environment has neither the QC tools nor Qt (the status app has its own copy).
    # --inexact: packages that are already installed but not locked for this sync (a developer's ruff, coverage, or Qt) stay;
    # an exact sync would remove them on every batonctl install, start, and restart.
    & $uvPath sync --locked --no-default-groups --inexact --python $pythonVersion
    if ($LASTEXITCODE -eq 0) {
        # The service launcher compares this with uv.lock to see whether the environment is current.
        $lockFile = Join-Path $repoRoot "uv.lock"
        if (Test-Path -LiteralPath $lockFile -PathType Leaf) {
            $lockHash = Get-Sha256Hex -Path $lockFile
            [IO.File]::WriteAllText((Join-Path $repoRoot ".venv\.batonworks-lock.sha256"), $lockHash, [Text.Encoding]::ASCII)
        }
    }
    exit $LASTEXITCODE
}
$previousClientName = [Environment]::GetEnvironmentVariable("BATONWORKS_CLIENT_NAME", "Process")
if ($ClientName -and -not $Bridge) {
    [Console]::Error.WriteLine("-ClientName can only be used with -Bridge.")
    exit 2
}
$entrypoint = if ($Bridge) { "batonworks-bridge" } else { "batonworks" }
if ($Bridge) {
    $clientLabel = if ($ClientName) { $ClientName } else { "unknown" }
    [Environment]::SetEnvironmentVariable("BATONWORKS_CLIENT_NAME", $clientLabel, "Process")
}
try {
    & $uvPath run --locked --no-default-groups --python $pythonVersion $entrypoint
    $entrypointExitCode = $LASTEXITCODE
} finally {
    if ($Bridge) {
        [Environment]::SetEnvironmentVariable("BATONWORKS_CLIENT_NAME", $previousClientName, "Process")
    }
}
exit $entrypointExitCode
