from __future__ import annotations

import importlib.machinery
import importlib.util
import hashlib
import re
import os
import shutil
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from batonworks.core.config import HUB_ROOT


def load_launcher():
    path = HUB_ROOT / "scripts" / "service_launcher.pyw"
    loader = importlib.machinery.SourceFileLoader("service_launcher", str(path))
    spec = importlib.util.spec_from_loader("service_launcher", loader)
    launcher = importlib.util.module_from_spec(spec)
    loader.exec_module(launcher)
    return launcher


class BootstrapScriptsTest(unittest.TestCase):
    def test_platform_launchers_bootstrap_without_prompt_and_keep_locked_entrypoint(self) -> None:
        windows = (HUB_ROOT / "scripts" / "start.ps1").read_text(encoding="utf-8")
        unix = (HUB_ROOT / "scripts" / "start.sh").read_text(encoding="utf-8")

        self.assertNotIn("Read-Host", windows)
        self.assertNotIn("[[ ! -t 0 ]]", unix)
        self.assertLess(windows.index("Bootstrap failed:"), windows.index("run --locked"))
        self.assertLess(unix.index("Bootstrap failed:"), unix.index('run --locked'))
        self.assertIn("[Console]::Error.WriteLine", windows)
        self.assertIn("$output = Invoke-Expression $installer 2>&1", windows)
        self.assertIn("if ($installExitCode -ne 0)", windows)
        self.assertIn('"$uv_installer" >&2', unix)
        self.assertIn('"$uv_bin" python install "$python_version" >&2', unix)
        self.assertIn('if ! sh "$uv_installer" >&2; then', unix)
        self.assertNotIn('$Service', windows)  # the service starts from its task, never through start.ps1
        self.assertIn('[switch]$Bridge', windows)
        self.assertIn('[string]$ClientName', windows)
        self.assertIn('BATONWORKS_CLIENT_NAME', windows)
        self.assertIn('-ClientName can only be used with -Bridge', windows)
        self.assertIn('"batonworks-bridge"', windows)
        self.assertIn("[switch]$Prepare", windows)
        self.assertIn("sync --locked", windows)
        for script in (windows, unix):
            with self.subTest(script=script[:30]):
                self.assertIn("UV_INSTALL_DIR", script)
                self.assertIn("UV_NO_MODIFY_PATH", script)
                self.assertIn("python install", script)
                self.assertIn("run --locked", script)

    def test_uv_installer_is_pinned_and_verified_before_it_runs(self) -> None:
        windows = (HUB_ROOT / "scripts" / "start.ps1").read_text(encoding="utf-8")
        unix = (HUB_ROOT / "scripts" / "start.sh").read_text(encoding="utf-8")
        version = re.search(r'\$uvVersion = "(\d+\.\d+\.\d+)"', windows).group(1)
        self.assertIn(f'uv_version="{version}"', unix, "both launchers install the same uv version")
        for script, hash_line in ((windows, r'\$uvInstallerSha256 = "([0-9a-f]{64})"'),
                                  (unix, r'uv_installer_sha256="([0-9a-f]{64})"')):
            with self.subTest(script=script[:30]):
                self.assertRegex(script, hash_line)
                self.assertNotIn("https://astral.sh/uv/install.", script)
        self.assertIn('"https://astral.sh/uv/$uvVersion/install.ps1"', windows)
        self.assertIn('"https://astral.sh/uv/$uv_version/install.sh"', unix)
        self.assertLess(windows.index("-ne $uvInstallerSha256"), windows.index("Invoke-Expression $installer"))
        self.assertLess(unix.index('!= "$uv_installer_sha256"'), unix.index('sh "$uv_installer"'))
        self.assertNotIn("| sh", unix)

    def test_shared_service_control_uses_per_user_task_and_local_health(self) -> None:
        script = (HUB_ROOT / "scripts" / "batonctl.ps1").read_text(encoding="utf-8")
        launcher = (HUB_ROOT / "scripts" / "service_launcher.pyw").read_text(encoding="utf-8")
        self.assertIn('"install", "status", "start", "stop", "restart", "preflight"', script)
        self.assertNotIn('"open"', script)
        self.assertIn("New-ScheduledTaskTrigger -AtLogOn", script)
        self.assertIn("-RunLevel Limited", script)
        self.assertIn("pythonw.exe", script)
        self.assertIn("-AllowStartIfOnBatteries", script)
        self.assertIn("-DontStopIfGoingOnBatteries", script)
        self.assertIn("-RestartCount 3 -RestartInterval (New-TimeSpan -Minutes 1)", script)
        self.assertIn("stdout=subprocess.DEVNULL", launcher)
        self.assertIn("stderr=service_err", launcher)
        self.assertIn("service_launcher.pyw", script)
        self.assertIn("sys._base_executable", script)
        self.assertIn("CREATE_NO_WINDOW", launcher)
        self.assertIn('"batonworks-service.exe"', launcher)
        self.assertIn('$taskName = "batonworks"', script)
        self.assertNotIn("batonworks-shared-service", script)
        self.assertIn("function Initialize-HubEnvironment", script)
        common = (HUB_ROOT / "scripts" / "setup-common.ps1").read_text(encoding="utf-8")
        self.assertIn("$startInfo.CreateNoWindow = $true", common)  # every batonctl child runs through Invoke-Streamed
        self.assertIn('"-m batonworks.ops.preflight"', script)
        self.assertIn('" --install"', script)
        self.assertIn('"preflight" { exit (Invoke-Preflight) }', script)
        self.assertNotIn("Start-Process -FilePath $powershell", script)
        self.assertIn('Join-Path $env:SystemRoot "System32', script)
        self.assertNotIn("Get-Command powershell.exe", script)
        # The URL follows settings.http.port through the connection file; the default applies before a first start.
        url = script[script.index("function Get-HubUrl"):script.index("function Test-HubHealth")]
        self.assertIn("Get-ConnectionPath", url)
        self.assertIn(r"'^http://127\.0\.0\.1:\d{4,5}$'", url)
        self.assertIn('return "http://127.0.0.1:8765"', url)
        self.assertNotIn("$url", script)
        for route in ('/health"', '/dashboard/api/service/shutdown"', '/dashboard/api/status"'):
            self.assertIn(f'"$(Get-HubUrl){route}', script)
        self.assertNotIn('"open"', script[script.index("[ValidateSet("):script.index("]", script.index("[ValidateSet("))])
        self.assertIn('"Clients: {0}{1}"', script)
        self.assertNotIn("Stop-ScheduledTask", script)
        # The dashboard API takes the admin token from the connection file, never the client token in service.json.
        self.assertNotIn("Get-ServiceToken", script)
        self.assertNotIn(r"config\private\service.json", script)
        self.assertIn("Get-Content -LiteralPath $connectionPath -Raw", script)
        self.assertIn("return [string]$connection.token", script)
        self.assertGreaterEqual(script.count('"Bearer $(Get-AdminToken)"'), 4)
        lookup = script[script.index("function Get-ConnectionPath"):script.index("function Get-AdminToken")]
        for source in ("$env:BATONWORKS_CONNECTION_FILE", "$env:BATONWORKS_PRIVATE_DIR", r'"batonworks\connection.json"'):
            self.assertIn(source, lookup)


    def test_service_launcher_rotates_an_oversized_stderr_file_at_start(self) -> None:
        launcher = load_launcher()
        with tempfile.TemporaryDirectory() as tmp:
            logs = Path(tmp) / "logs"
            logs.mkdir()
            (logs / "batonworks-service.err").write_bytes(b"x" * (launcher.SERVICE_ERR_MAX_BYTES + 1))
            with launcher.open_service_err(logs) as err:
                err.write(b"new run")
            self.assertEqual((logs / "batonworks-service.err").read_bytes(), b"new run")
            self.assertEqual((logs / "batonworks-service.err.1").stat().st_size, launcher.SERVICE_ERR_MAX_BYTES + 1)
            with launcher.open_service_err(logs) as err:
                err.write(b" appended")
            self.assertEqual((logs / "batonworks-service.err").read_bytes(), b"new run appended")

    def make_checkout(self, tmp: str, *, lock: bytes | None = b"lock v1") -> Path:
        root = Path(tmp)
        (root / ".venv").mkdir()
        if lock is not None:
            (root / "uv.lock").write_bytes(lock)
        return root

    def test_the_launcher_sees_a_stale_environment_by_the_lock_stamp(self) -> None:
        launcher = load_launcher()
        digest = hashlib.sha256(b"lock v1").hexdigest()
        with tempfile.TemporaryDirectory() as tmp:
            root = self.make_checkout(tmp)
            stamp = root / ".venv" / launcher.LOCK_STAMP_NAME
            self.assertTrue(launcher.environment_stale(root))  # never synced by start.ps1 -Prepare
            stamp.write_text(digest + "\n", encoding="ascii")
            self.assertFalse(launcher.environment_stale(root))  # a trailing newline is fine
            (root / "uv.lock").write_bytes(b"lock v2")  # a git pull changed the dependencies
            self.assertTrue(launcher.environment_stale(root))
            stamp.unlink()
            stamp.mkdir()  # unreadable: refresh rather than trust it
            self.assertTrue(launcher.environment_stale(root))
        with tempfile.TemporaryDirectory() as tmp:
            self.assertFalse(launcher.environment_stale(self.make_checkout(tmp, lock=None)))  # no lock, nothing to sync

    def test_the_launcher_runs_the_one_sync_path_and_reports_whether_it_finished(self) -> None:
        launcher = load_launcher()
        with tempfile.TemporaryDirectory() as tmp, patch.dict("os.environ", {"SystemRoot": "WinRoot"}):
            root = Path(tmp)
            run = MagicMock(return_value=SimpleNamespace(returncode=0))
            self.assertTrue(launcher.sync_environment(root, "log", run))
            command = run.call_args.args[0]
            self.assertTrue(command[0].lower().endswith("powershell.exe"))
            self.assertEqual(command[-3:], ["-File", str(root / "scripts" / "start.ps1"), "-Prepare"])
            self.assertEqual(run.call_args.kwargs["cwd"], root)
            self.assertEqual(run.call_args.kwargs["timeout"], launcher.SYNC_TIMEOUT_SECONDS)
            self.assertEqual(run.call_args.kwargs["stderr"], "log")  # its messages land in logs/batonworks-service.err
            for failure in (SimpleNamespace(returncode=1), subprocess.TimeoutExpired("sync", 1), OSError("no powershell")):
                run = MagicMock(side_effect=failure) if isinstance(failure, Exception) else MagicMock(return_value=failure)
                self.assertFalse(launcher.sync_environment(root, "log", run))
        with patch.dict("os.environ", {}, clear=True):
            self.assertFalse(launcher.sync_environment(Path("."), "log", MagicMock()))

    def run_main(self, root: Path, sync_ok: bool) -> list[str]:
        """Run the launcher's main with the sync and the service faked; returns what ran, in order."""
        launcher = load_launcher()
        ran: list[str] = []

        def sync(_root, _err):
            ran.append("sync")
            return sync_ok

        def service(*_args, **_kwargs):
            ran.append("service")
            return SimpleNamespace(returncode=0)

        with patch.object(launcher, "sync_environment", sync), patch.object(launcher.subprocess, "run", service):
            self.assertEqual(launcher.main(root), 0)
        return ran

    def test_a_stale_environment_is_synced_before_the_service_starts(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            self.assertEqual(self.run_main(self.make_checkout(tmp), sync_ok=True), ["sync", "service"])

    def test_a_current_environment_starts_the_service_without_a_sync(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = self.make_checkout(tmp)
            (root / ".venv" / load_launcher().LOCK_STAMP_NAME).write_text(hashlib.sha256(b"lock v1").hexdigest(), encoding="ascii")
            self.assertEqual(self.run_main(root, sync_ok=True), ["service"])

    def test_a_failed_sync_never_keeps_the_hub_from_starting_and_is_logged(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = self.make_checkout(tmp)
            self.assertEqual(self.run_main(root, sync_ok=False), ["sync", "service"])
            log = (root / "logs" / "batonworks-service.err").read_text(encoding="utf-8")
        self.assertIn("environment sync did not finish", log)

    def test_start_script_stamps_the_lock_only_after_a_successful_sync(self) -> None:
        launcher = load_launcher()
        script = (HUB_ROOT / "scripts" / "start.ps1").read_text(encoding="utf-8")
        prepare = script[script.index("if ($Prepare) {"):script.index("$previousClientName")]
        self.assertLess(prepare.index("sync --locked"), prepare.index("if ($LASTEXITCODE -eq 0)"))
        self.assertLess(prepare.index("if ($LASTEXITCODE -eq 0)"), prepare.index("Get-Sha256Hex"))
        self.assertNotIn("Get-FileHash", prepare)  # not available in every powershell.exe that batonctl starts
        self.assertIn("Get-Sha256Hex -Path $lockFile", prepare)  # .NET hashing, shared with batonctl
        self.assertIn(f'".venv\\{launcher.LOCK_STAMP_NAME}"', prepare)  # the same name the launcher reads
        self.assertIn("exit $LASTEXITCODE", prepare)  # the sync's own exit code is what the caller sees
        self.assertEqual(script.count(launcher.LOCK_STAMP_NAME), 1)  # one writer
        batonctl = (HUB_ROOT / "scripts" / "batonctl.ps1").read_text(encoding="utf-8")
        self.assertIn("-Prepare", batonctl)  # batonctl's sync goes through the same path, so it stamps too

    def test_install_restricts_a_checkout_other_accounts_can_write(self) -> None:
        script = (HUB_ROOT / "scripts" / "batonctl.ps1").read_text(encoding="utf-8")
        register = script[script.index("function Register-HubTask"):script.index("function Write-ConnectedClients")]
        self.assertLess(register.index("Protect-HubCheckout"), register.index("Register-ScheduledTask"))
        self.assertIn("if (Test-OthersCanWrite -Path $repoRoot)", script)
        self.assertIn('icacls $repoRoot /inheritance:r /grant:r "${UserId}:(OI)(CI)F" "*S-1-5-18:(OI)(CI)F"', script)
        self.assertIn("(Test-OthersCanWrite -Path $repoRoot)) { throw", script)

    def test_install_leaves_the_desktop_app_to_its_own_installer(self) -> None:
        script = (HUB_ROOT / "scripts" / "batonctl.ps1").read_text(encoding="utf-8")
        self.assertNotIn("Register-StatusAppTask", script)
        self.assertNotIn("Remove-LegacyStatusAppTask", script)  # no version ever registered a task named batonworks-status
        self.assertNotIn("$statusAppTaskName", script)
        install = script[script.index('"install" {'):script.index('"status" {')]
        # The running service locks its entry-point exe, so it stops before the environment sync.
        self.assertLess(install.index("Stop-HubTask"), install.index("Initialize-HubEnvironment"))
        self.assertLess(install.index("Start-HubTask"), install.index("Open-StatusApp"))
        self.assertIn('"preflight", "app", "autostart", "update", "pins", "migrate"', script)
        self.assertNotIn("approvals", script)
        self.assertIn('if ($Install) { Install-StatusApp } else { Open-StatusApp; Write-StatusAppHint }', script)

    def test_app_opens_the_installed_exe_or_else_runs_from_source(self) -> None:
        script = (HUB_ROOT / "scripts" / "batonctl.ps1").read_text(encoding="utf-8")
        self.assertIn('$statusAppKey = "HKCU:\\Software\\batonworks-status"', script)
        installed = script[script.index("function Get-InstalledStatusApp"):script.index("function Start-SourceStatusApp")]
        self.assertIn("-Name InstallPath", installed)
        self.assertIn('Join-Path $installPath "batonworks-status.exe"', installed)
        source = script[script.index("function Start-SourceStatusApp"):script.index("function Open-StatusApp")]
        self.assertIn("pythonw -m batonworks.desktop", source)  # through uv run --group desktop: Qt is not in the Hub environment
        opener = script[script.index("function Open-StatusApp"):script.index("function Write-ConnectedClients")]
        self.assertLess(opener.index("Get-InstalledStatusApp"), opener.index("Start-SourceStatusApp"))

    def test_environment_sync_stops_the_status_app_first_and_reopens_it(self) -> None:
        script = (HUB_ROOT / "scripts" / "batonctl.ps1").read_text(encoding="utf-8")
        initialize = script[script.index("function Initialize-HubEnvironment"):script.index("function Set-LaunchMode")]
        self.assertLess(initialize.index("Stop-StatusApp"), initialize.index("Sync-HubEnvironment"))
        # A sync blocked by a bridge holding its exe still starts the Hub, but only on an environment that imports.
        self.assertIn("if (-not (Test-HubEnvironment)) { throw", initialize)
        self.assertLess(initialize.index("Sync-HubEnvironment"), initialize.index("Test-HubEnvironment"))
        check = script[script.index("function Test-HubEnvironment"):script.index("function Initialize-HubEnvironment")]
        self.assertIn('-Arguments \'-c "import batonworks.app.service"\'', check)
        stop = script[script.index("function Stop-StatusApp"):script.index("function Restore-StatusApp")]
        # Only this checkout's app: its venv launcher and the interpreter that launcher started.
        self.assertIn("$_.CommandLine.Contains($venv)", stop)
        self.assertIn('$_.CommandLine.Contains("-m batonworks.desktop")', stop)
        self.assertIn("$launcherIds -contains $_.ParentProcessId", stop)
        start = script[script.index("function Start-HubTask"):script.index("function Stop-HubTask")]
        self.assertLess(start.index("Start-ScheduledTask -TaskName $taskName"), start.index("Restore-StatusApp"))

    def test_ui_flag_writes_a_one_shot_launch_file_and_default_start_removes_it(self) -> None:
        script = (HUB_ROOT / "scripts" / "batonctl.ps1").read_text(encoding="utf-8")
        self.assertIn("[switch]$Ui", script)
        self.assertIn('$launchPath = Join-Path $repoRoot "config\\private\\launch.json"', script)
        self.assertIn("""[IO.File]::WriteAllText($launchPath, '{"extensions": ["activity-ui"]}')""", script)
        self.assertIn("Remove-Item -LiteralPath $launchPath -Force", script)
        self.assertIn("if (-not $Ui) { Set-LaunchMode }", script)
        # The launch file is written right before the task starts, never while a Hub is running.
        self.assertLess(script.index("Set-LaunchMode -Ui:$Ui"), script.index("Start-ScheduledTask -TaskName $taskName"))
        self.assertIn("-not (Test-HubActivityUi)", script)
        for command in (
            '"start" {\n        Start-HubTask -Ui:$Ui',
            'Start-HubTask -Ui:$Ui\n        Write-SetupLine -Text "Restarted',
            "Start-HubTask -SkipPrepare -Ui:$Ui",
        ):
            self.assertIn(command, script)
        self.assertNotIn("Open-HubDashboard", script)


    def test_autostart_switches_only_the_logon_trigger_and_install_keeps_it(self) -> None:
        script = (HUB_ROOT / "scripts" / "batonctl.ps1").read_text(encoding="utf-8")
        self.assertIn("$autostartTasks = [ordered]@{ hub = $taskName }", script)
        self.assertIn('[ValidateSet("hub")]', script)
        self.assertIn('[ValidateSet("on", "off")]', script)
        switch = script[script.index("function Set-Autostart"):script.index("function Write-Autostart")]
        # The task stays enabled so batonctl start and the app's Start button can still run it.
        self.assertIn("foreach ($trigger in $task.Triggers) { $trigger.Enabled = $Enabled }", switch)
        self.assertIn("Set-ScheduledTask -InputObject $task", switch)
        self.assertNotIn("Disable-ScheduledTask", script)
        self.assertIn("ConvertTo-Json -Compress", script)
        trigger = script[script.index("function New-LogonTrigger"):script.index("function Register-HubTask")]
        self.assertIn("New-ScheduledTaskTrigger -AtLogOn -User $UserId", trigger)
        self.assertIn("$trigger.Enabled = -not $wasOff", trigger)
        hub = script[script.index("function Register-HubTask"):script.index("function Stop-OldHub")]
        self.assertIn("New-LogonTrigger -Name $taskName", hub)
        command = script[script.index('"autostart" {'):]
        self.assertLess(command.index("Set-Autostart"), command.index("Write-Autostart"))


def load_build_script():
    path = HUB_ROOT / "scripts" / "build_desktop.py"
    spec = importlib.util.spec_from_file_location("build_desktop", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


# The signature of a fake Invoke-Streamed: the status app installer is run through it, not through Start-Process.
FAKE_STREAMED = (
    "param($FilePath, $Arguments, $Label, $Context, $WorkingDirectory, $HeartbeatSeconds, $Environment, $Indent, [switch]$NoLog)"
)


@unittest.skipUnless(os.name == "nt", "Windows PowerShell only")
class StatusAppRefreshTest(unittest.TestCase):
    """Run the real installer functions with offline release/process boundaries."""

    def run_install(self, body: str) -> str:
        batonctl = HUB_ROOT / "scripts" / "batonctl.ps1"
        installer = (HUB_ROOT / "packaging" / "desktop" / "installer.iss").read_text(encoding="utf-8")
        guid = re.search(r'#define AppGuid "([A-F0-9-]+)"', installer)[1]
        uninstall = rf"HKCU:\Software\Microsoft\Windows\CurrentVersion\Uninstall\{{{guid}}}_is1"
        with tempfile.TemporaryDirectory() as temp:
            script = (
                "$ErrorActionPreference = 'Stop'; Import-Module Microsoft.PowerShell.Utility; "
                f". '{batonctl}'; $repoRoot = '{temp}'; $script:DownloadRetryDelaySeconds = 0; "  # loads the functions (no command runs); no log lands in the checkout
                f"$env:TEMP = '{temp}'; $script:installed = Join-Path $env:TEMP 'batonworks-status.exe'; "
                "[IO.File]::WriteAllText($script:installed, 'current app'); "
                f"$script:uninstall = '{uninstall}'; $script:displayVersion = '1.0.0'; $statusAppKey = 'unused'; "
                "function Get-ItemProperty { [CmdletBinding()] param($Path, $Name) "
                "if ($Name -eq 'batonworks-status') { return $null }; "
                "if ($Name -eq 'InstallPath') { return [pscustomobject]@{ InstallPath = $env:TEMP } }; "
                "if ($Name -ne 'DisplayVersion' -or $Path -cne $script:uninstall) { throw 'wrong version registry key' }; "
                "[pscustomobject]@{ DisplayVersion = $script:displayVersion } }; "
                "function Set-ItemProperty { [CmdletBinding()] param($Path, $Name, $Value) }; "
                "function Remove-ItemProperty { [CmdletBinding()] param($Path, $Name) }; "
                "function Get-CimInstance { @() }; "
                "function Get-ReleasesUrl { 'https://github.com/example/example/releases' }; "
                "function Invoke-RestMethod { param($Uri) if ($Uri -notlike '*/latest') { throw 'wrong release endpoint' }; "
                "[pscustomobject]@{ draft = $false; prerelease = $false; tag_name = 'v2.0.0'; assets = @( "
                "[pscustomobject]@{name='batonworks-status-setup-2.0.0.exe'; browser_download_url='installer'}, "
                "[pscustomobject]@{name='batonworks-status-setup-2.0.0.exe.sha256'; browser_download_url='checksum'}) } }; "
                "function Invoke-WebRequest { param($Uri, $OutFile, [switch]$UseBasicParsing, $TimeoutSec) "
                "if ($Uri -eq 'installer') { [IO.File]::WriteAllText($OutFile, 'release') } "
                "else { Get-Sha256Hex -Path ($OutFile -replace '\\.sha256$', '') "
                "| Set-Content -LiteralPath $OutFile } }; "
                f"function Invoke-Streamed {{ {FAKE_STREAMED} "
                "Write-Host ('RUN=' + (Split-Path $FilePath -Leaf) + ';ARGS=' + $Arguments); "
                "[pscustomobject]@{ ExitCode = 0; Tail = @(); Lines = @(); Warnings = 0 } }; "
                "function Start-Process { param($FilePath, $ArgumentList) Write-Host ('STARTED=' + $FilePath) }; "
                "function Find-LocalInstaller { throw 'LOCAL FALLBACK USED' }; "
                "function Start-SourceStatusApp { throw 'SOURCE FALLBACK USED' }; "
                + body
            )
            result = subprocess.run(
                [shutil.which("powershell.exe"), "-NoProfile", "-NonInteractive", "-Command", script],
                capture_output=True, text=True, timeout=60,
            )
            self.assertEqual(result.returncode, 0, result.stderr + result.stdout)
            return result.stdout

    def test_refresh_hashes_with_dotnet_not_get_filehash(self) -> None:
        # Get-FileHash is missing from some powershell.exe builds batonctl starts; the refresh path must not need it.
        batonctl = (HUB_ROOT / "scripts" / "batonctl.ps1").read_text(encoding="utf-8")
        common = (HUB_ROOT / "scripts" / "setup-common.ps1").read_text(encoding="utf-8")
        self.assertNotIn("Get-FileHash", batonctl + common)
        self.assertIn("[Security.Cryptography.SHA256]::Create()", common)

    def test_older_installed_app_runs_verified_release_silently(self) -> None:
        output = self.run_install("Install-StatusApp")
        self.assertIn("RUN=batonworks-status-setup-2.0.0.exe;ARGS=/VERYSILENT", output)
        # the release download has a line before and after it: SC-001, never silent for more than 20 seconds
        self.assertLess(output.index("Downloading batonworks-status-setup-2.0.0.exe"), output.index("Downloaded batonworks-status-setup-2.0.0.exe."))
        self.assertLess(output.index("Downloaded batonworks-status-setup-2.0.0.exe."), output.index("RUN="))

    def test_running_app_closes_before_refresh_and_keeps_its_sign_in_choice(self) -> None:
        body = r"""
$script:runKey = 'HKCU:\Software\Microsoft\Windows\CurrentVersion\Run'
$script:startup = $null
$script:closed = $false
function Get-ItemProperty {
    [CmdletBinding()] param($Path, $Name)
    if ($Path -eq $script:runKey) {
        if ($null -eq $script:startup) { return $null }
        return [pscustomobject]@{ 'batonworks-status' = $script:startup }
    }
    if ($Name -eq 'InstallPath') { return [pscustomobject]@{ InstallPath = $env:TEMP } }
    if ($Name -eq 'DisplayVersion') { return [pscustomobject]@{ DisplayVersion = $script:displayVersion } }
    throw 'wrong registry value'
}
function Set-ItemProperty { param($Path, $Name, $Value) $script:startup = $Value }
function Remove-ItemProperty { param($Path, $Name) $script:startup = $null }
function Get-CimInstance { @([pscustomobject]@{ ProcessId = 4321; ExecutablePath = $script:installed }) }
function Get-Process {
    $process = [pscustomobject]@{}
    $process | Add-Member ScriptMethod CloseMainWindow { $script:closed = $true; return $true }
    $process | Add-Member ScriptMethod WaitForExit { param($Timeout); return $script:closed }
    return $process
}
function Invoke-Streamed {
    param($FilePath, $Arguments, $Label)
    if ($FilePath -like '*batonworks-status-setup-2.0.0.exe') {
        if (-not $script:closed) { throw 'installer started before the app closed' }
        $script:startup = 'installer-default'
        Write-Host 'INSTALLER'
        return [pscustomobject]@{ ExitCode = 0; Tail = @() }
    }
    throw 'unexpected process'
}
function Start-Process {
    param($FilePath, $ArgumentList)
    if ($FilePath -eq $script:installed) { Write-Host 'RELAUNCHED'; return }
    throw 'unexpected process'
}
Install-StatusApp
if ($null -eq $script:startup) { 'SIGNIN=off' } else { 'SIGNIN=' + $script:startup }
"""
        for sign_in in ("off", "'custom-startup-command'"):
            with self.subTest(sign_in=sign_in):
                output = self.run_install(body.replace("$script:startup = $null", f"$script:startup = {('$null' if sign_in == 'off' else sign_in)}"))
                self.assertIn("INSTALLER", output)
                self.assertIn("RELAUNCHED", output)
                expected = "SIGNIN=off" if sign_in == "off" else "SIGNIN=custom-startup-command"
                self.assertIn(expected, output)

    CLOSE_FAKES = r"""
$script:stopped = $false
function Get-CimInstance { @([pscustomobject]@{ ProcessId = 4321; ExecutablePath = $script:installed }) }
function Stop-Process { [CmdletBinding()] param($Id, [switch]$Force) $script:stopped = $%s; Write-Host "FORCED=$Id" }
function Get-Process {
    $process = [pscustomobject]@{}
    $process | Add-Member ScriptMethod CloseMainWindow { return $false }
    $process | Add-Member ScriptMethod WaitForExit { param($Timeout); return $script:stopped }
    return $process
}
"""

    def test_app_that_cannot_be_stopped_is_kept_and_installer_does_not_run(self) -> None:
        body = self.CLOSE_FAKES % "false" + r"""
function Invoke-Streamed { throw 'installer must not run' }
Install-StatusApp
Get-Content -LiteralPath $script:installed
"""
        output = self.run_install(body)
        self.assertIn("FORCED=4321", output)  # the window would not close, so the process was stopped
        self.assertIn("Close the Status app and run Setup again.", output)
        self.assertIn("current app", output)
        self.assertNotIn("installer must not run", output)

    def test_hidden_or_mini_bar_app_is_stopped_when_it_has_no_window_to_close(self) -> None:
        body = self.CLOSE_FAKES % "true" + r"""
function Invoke-Streamed { param($FilePath, $Arguments, $Label)
    if ($FilePath -like '*setup-2.0.0.exe') { Write-Host 'INSTALLER'; return [pscustomobject]@{ ExitCode = 0; Tail = @() } }
}
Install-StatusApp
"""
        output = self.run_install(body)
        self.assertIn("FORCED=4321", output)
        self.assertIn("INSTALLER", output)
        self.assertNotIn("Close the Status app", output)

    def test_a_rate_limited_release_lookup_says_so(self) -> None:
        output = self.run_install(
            "function Invoke-RestMethod { " + RATE_LIMITED + " }; Install-StatusApp; Get-Content -LiteralPath $script:installed"
        )
        self.assertIn("WARNING:", output)
        self.assertIn("rate limit", output)
        self.assertIn("current app", output)

    def test_same_and_newer_app_skip_download_and_installer(self) -> None:
        for version in ("2.0.0", "3.0.0"):
            with self.subTest(version=version):
                output = self.run_install(
                    f"$script:displayVersion = '{version}'; "
                    "function Invoke-WebRequest { throw 'unexpected download' }; Install-StatusApp"
                )
                self.assertNotIn("RUN=", output)
                self.assertNotIn("WARNING:", output)

    def test_stale_registry_and_missing_app_keep_first_install_behavior(self) -> None:
        for registry in ("[pscustomobject]@{ InstallPath = $env:TEMP }", "$null"):
            with self.subTest(registry=registry):
                output = self.run_install(
                    "Remove-Item -LiteralPath $script:installed; "
                    f"function Get-ItemProperty {{ {registry} }}; Install-StatusApp"
                )
                self.assertIn("RUN=batonworks-status-setup-2.0.0.exe;ARGS=/SILENT /SUPPRESSMSGBOXES /NORESTART /LOG=", output)
                self.assertNotIn("/VERYSILENT", output)

    def test_first_install_waits_for_the_silent_installer_and_checks_its_exit_code(self) -> None:
        recorder = (
            "function Invoke-Streamed { param($FilePath, $Arguments, $Label) "
            "Write-Host ('STREAMED=' + $Label); [pscustomobject]@{ ExitCode = %d; Tail = @() } }; "
        )
        remove = "Remove-Item -LiteralPath $script:installed; "
        ok = self.run_install(remove + recorder % 0 + "Install-StatusApp")
        self.assertIn("STREAMED=Status app installer", ok)  # waited for, with its output and a heartbeat shown
        self.assertIn("Running the Status app installer", ok)  # a line before the silent installer ...
        self.assertIn("The Status app installer finished.", ok)  # ... and one after it
        failed = self.run_install(
            remove + recorder % 5 + "function Find-LocalInstaller { $null }; function Start-SourceStatusApp { }; "
            "Install-StatusApp; 'CONTINUED'"
        )
        self.assertIn("WARNING:", failed)
        self.assertIn("exit code 5", failed)
        self.assertIn("CONTINUED", failed)

    def test_the_local_installer_runs_silently_and_a_failing_one_is_reported(self) -> None:
        offline = ("Remove-Item -LiteralPath $script:installed; function Invoke-RestMethod { throw 'offline' }; "
                   "function Find-LocalInstaller { 'local-setup.exe' }; ")
        ok = self.run_install(offline + "Install-StatusApp")
        self.assertIn("RUN=local-setup.exe;ARGS=/SILENT /SUPPRESSMSGBOXES /NORESTART /LOG=", ok)
        failed = self.run_install(
            offline + "function Invoke-Streamed { [pscustomobject]@{ ExitCode = 5; Tail = @() } }; "
            "try { Install-StatusApp } catch { 'THROWN: ' + $_.Exception.Message }"
        )
        self.assertIn("THROWN: The Status app installer failed (exit code 5)", failed)

    def test_existing_app_failures_preserve_app_and_never_fall_back(self) -> None:
        failures = {
            "lookup": "function Invoke-RestMethod { throw 'offline' }",
            "download": "function Invoke-WebRequest { throw 'offline' }",
            "checksum": "function Get-Sha256Hex { [guid]::NewGuid().ToString('N') }",
            "installer": "function Invoke-Streamed { [pscustomobject]@{ ExitCode = 1; Tail = @() } }",
            "launch": "function Invoke-Streamed { throw 'launch failed' }",
            "prerelease": "function Invoke-RestMethod { [pscustomobject]@{ prerelease = $true } }",
        }
        for failure, override in failures.items():
            with self.subTest(failure=failure):
                output = self.run_install(
                    override + "; Install-StatusApp; 'CONTINUED'; Get-Content -LiteralPath $script:installed"
                )
                self.assertIn("WARNING:", output)
                self.assertIn("CONTINUED", output)
                self.assertIn("current app", output)
                self.assertNotIn("FALLBACK USED", output)
                if failure not in ("installer", "launch"):
                    self.assertNotIn("RUN=", output)

    def test_missing_app_retains_local_fallback(self) -> None:
        output = self.run_install(
            "Remove-Item -LiteralPath $script:installed; function Invoke-RestMethod { throw 'offline' }; "
            "function Find-LocalInstaller { 'local-setup.exe' }; Install-StatusApp"
        )
        self.assertIn("RUN=local-setup.exe", output)

    def test_version_comes_from_installer_registry_without_launching_app(self) -> None:
        output = self.run_install(
            "$script:displayVersion = '1.2.3'; function Start-Process { throw 'version process forbidden' }; "
            "try { 'VERSION=' + (Get-StatusAppVersion) } catch { 'REJECTED' }"
        )
        self.assertIn("VERSION=1.2.3", output)

    def test_missing_or_malformed_registry_version_preserves_existing_app(self) -> None:
        for value in ("$null", "''", "'unknown'", "'1.2'", "'1.2.3-beta'", "'999999999999.2.3'"):
            with self.subTest(value=value):
                output = self.run_install(
                    f"$script:displayVersion = {value}; Install-StatusApp; 'CONTINUED'; "
                    "Get-Content -LiteralPath $script:installed"
                )
                self.assertIn("WARNING:", output)
                self.assertIn("CONTINUED", output)
                self.assertIn("current app", output)
                self.assertNotIn("RUN=", output)


BATONCTL = HUB_ROOT / "scripts" / "batonctl.ps1"
POWERSHELL = shutil.which("powershell.exe") if os.name == "nt" else None


def run_batonctl(body: str, timeout: float = 90) -> str:
    """Dot-source batonctl.ps1 (which loads setup-common.ps1 and runs no command), run `body`, and return stdout."""
    script = f"$ErrorActionPreference = 'Stop'; . '{BATONCTL}'; " + body
    result = subprocess.run(
        [POWERSHELL, "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass", "-Command", script],
        capture_output=True, text=True, timeout=timeout, stdin=subprocess.DEVNULL,
    )
    if result.returncode != 0:
        raise AssertionError(result.stderr + result.stdout)
    return result.stdout


def value_of(output: str, key: str) -> str:
    return next(line[len(key) + 1:] for line in output.splitlines() if line.startswith(key + "="))


FAKE_PROCESS = """
import sys, time

def emit(stream, text):
    stream.write(text + "\\n")
    stream.flush()

emit(sys.stdout, "out1"); time.sleep(0.2)
emit(sys.stderr, "err1"); time.sleep(0.2)
emit(sys.stdout, "out2"); time.sleep(2.9)
emit(sys.stdout, "out3")
sys.exit(3)
"""


@unittest.skipUnless(POWERSHELL, "Windows PowerShell only")
class StreamedOutputTest(unittest.TestCase):
    """Invoke-Streamed, the Setup log, and the failure classes (scripts/setup-common.ps1, loaded by batonctl.ps1)."""

    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.logs = self.root / "logs"

    def test_a_streamed_process_yields_every_line_in_order_one_heartbeat_the_exit_code_and_a_tail(self) -> None:
        fake = self.root / "fake.py"
        fake.write_text(FAKE_PROCESS, encoding="utf-8")
        output = run_batonctl(
            f"$log = Start-SetupLog -LogDirectory '{self.logs}'; "
            f"$r = Invoke-Streamed -FilePath '{sys.executable}' -Arguments '-u \"{fake}\"' "
            "-Label 'Fake step' -HeartbeatSeconds 2; "  # the one beat falls 2.4 s in, the process ends 3.3 s in, the next beat would be 4.4 s
            "'EXIT=' + $r.ExitCode; 'TAIL=' + ($r.Tail -join '|'); 'LOG=' + $log"
        )
        self.assertEqual(value_of(output, "EXIT"), "3")
        self.assertEqual(value_of(output, "TAIL"), "out1|err1|out2|out3")
        lines = Path(value_of(output, "LOG")).read_text(encoding="utf-8").splitlines()
        positions = [next(i for i, line in enumerate(lines) if f" {level} " in line and line.endswith(text))
                     for level, text in (("OUT", "out1"), ("ERR", "err1"), ("OUT", "out2"), ("OUT", "out3"))]
        self.assertEqual(positions, sorted(positions))
        self.assertEqual(sum("still working: Fake step" in line for line in lines), 1)
        for text in ("out1", "err1", "out2", "out3"):
            self.assertIn(text, output)  # the console shows the same lines

    def test_a_program_past_its_time_limit_is_stopped_with_its_children_and_says_so(self) -> None:
        pid_file = self.root / "child.pid"
        fake = self.root / "hang.py"
        fake.write_text(
            "import subprocess, sys, time\n"
            "child = subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(60)'])\n"
            f"open(r'{pid_file}', 'w').write(str(child.pid))\n"
            "print('started', flush=True)\n"
            "time.sleep(60)\n", encoding="utf-8")
        started = time.monotonic()
        output = run_batonctl(
            f"$r = Invoke-Streamed -FilePath '{sys.executable}' -Arguments '-u \"{fake}\"' -Label 'Hanging step' -TimeoutSeconds 3; "
            "'EXIT=' + $r.ExitCode; 'TIMEDOUT=' + $r.TimedOut; 'TAIL=' + ($r.Tail -join '|'); "
            "'CLASS=' + (Resolve-SetupFailure -Tail $r.Tail).Class"
        )
        self.assertLess(time.monotonic() - started, 45)  # it did not wait the 60 seconds
        self.assertEqual((value_of(output, "EXIT"), value_of(output, "TIMEDOUT"), value_of(output, "CLASS")), ("124", "True", "timed_out"))
        self.assertIn("Timed out after", value_of(output, "TAIL"))
        self.assertIn("Hanging step", value_of(output, "TAIL"))
        alive = run_batonctl(f"'ALIVE=' + [bool](Get-Process -Id {pid_file.read_text(encoding='utf-8')} -ErrorAction SilentlyContinue)")
        self.assertEqual(value_of(alive, "ALIVE"), "False")  # the grandchild went with its parent

    def test_a_program_that_finishes_in_time_is_not_marked_timed_out(self) -> None:
        output = run_batonctl(
            f"$r = Invoke-Streamed -FilePath '{sys.executable}' -Arguments '-c \"print(1)\"' -TimeoutSeconds 30; "
            "'EXIT=' + $r.ExitCode; 'TIMEDOUT=' + $r.TimedOut"
        )
        self.assertEqual((value_of(output, "EXIT"), value_of(output, "TIMEDOUT")), ("0", "False"))

    def test_a_quiet_step_names_the_programs_it_started(self) -> None:
        output = run_batonctl(
            "$p = Start-Process -FilePath cmd.exe -ArgumentList '/c ping -n 8 127.0.0.1 > nul' -PassThru -WindowStyle Hidden; "
            "Start-Sleep -Seconds 2; 'WAIT=' + (Get-WaitingOn -ProcessId $p.Id); "
            "'NONE=' + (Get-WaitingOn -ProcessId 999999) + '|'; Stop-Process -Id $p.Id -Force"
        )
        self.assertIn("running:", value_of(output, "WAIT"))
        self.assertIn("ping", value_of(output, "WAIT").lower())
        self.assertEqual(value_of(output, "NONE"), "|")

    def test_a_process_that_prints_nothing_still_returns_its_exit_code(self) -> None:
        output = run_batonctl(
            f"$r = Invoke-Streamed -FilePath '{sys.executable}' -Arguments '-c \"raise SystemExit(7)\"'; "
            "'EXIT=' + $r.ExitCode; 'TAILCOUNT=' + @($r.Tail).Count"
        )
        self.assertEqual(value_of(output, "EXIT"), "7")
        self.assertEqual(value_of(output, "TAILCOUNT"), "0")

    def test_the_setup_log_keeps_the_five_newest_files_and_names_itself_in_an_environment_variable(self) -> None:
        self.logs.mkdir()
        for day in range(1, 8):
            (self.logs / f"setup-2026010{day}-000000.log").write_text("old", encoding="utf-8")
        (self.logs / "batonworks.jsonl").write_text("other", encoding="utf-8")
        output = run_batonctl(f"$log = Start-SetupLog -LogDirectory '{self.logs}'; 'LOG=' + $log; 'ENV=' + $env:BATONWORKS_SETUP_LOG")
        path = Path(value_of(output, "LOG"))
        self.assertEqual(value_of(output, "ENV"), str(path))
        self.assertRegex(path.name, r"^setup-\d{8}-\d{6}\.log$")
        names = sorted(item.name for item in self.logs.glob("setup-*.log"))
        self.assertEqual(len(names), 5)
        self.assertNotIn("setup-20260101-000000.log", names)
        self.assertNotIn("setup-20260103-000000.log", names)
        self.assertTrue((self.logs / "batonworks.jsonl").is_file())  # only setup logs are pruned

    def test_a_setup_line_is_timestamped_leveled_and_shown_on_the_console_and_in_the_log(self) -> None:
        output = run_batonctl(
            f"$log = Start-SetupLog -LogDirectory '{self.logs}'; "
            "Write-SetupLine -Text 'hello there' -Level WARN -Context '3/Install'; 'LOG=' + $log"
        )
        self.assertIn("hello there", output)
        self.assertRegex(Path(value_of(output, "LOG")).read_text(encoding="utf-8").strip(),
                         r"^[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2} WARN \[3/Install\] hello there$")

    def test_a_setup_line_without_an_active_log_only_prints(self) -> None:
        output = run_batonctl("Remove-Item Env:BATONWORKS_SETUP_LOG -ErrorAction SilentlyContinue; Write-SetupLine -Text 'only console'")
        self.assertIn("only console", output)

    def test_failures_map_to_a_reason_and_a_next_step(self) -> None:
        cases = {
            "network": ["error sending request", "No such host is known"],
            "rate_limit": ["GitHub rate limit exceeded (403)"],
            "no_winget": ["winget is not installed"],
            "not_admin": ["mcp-sqlserver  dotnet  FAIL  missing; automatic install failed (winget Microsoft.DotNet.SDK.10)"],
            "files_locked": ["error: failed to remove file batonworks-bridge.exe: os error 32"],
            "acl_failed": ["Could not restrict access to config\\private."],  # a supported drive where the install stops
            "no_acl": ["icacls is not supported on this volume"],
        }
        for expected, tail in cases.items():
            with self.subTest(expected=expected):
                output = run_batonctl(
                    "$f = Resolve-SetupFailure -Tail @(" + ",".join(f"'{line}'" for line in tail) + "); "
                    "'CLASS=' + $f.Class; 'WHY=' + $f.Why; 'NEXT=' + $f.Next"
                )
                self.assertEqual(value_of(output, "CLASS"), expected)
                self.assertTrue(value_of(output, "WHY").strip())
                self.assertTrue(value_of(output, "NEXT").strip())
        self.assertIn("Microsoft.DotNet.SDK.10", run_batonctl(
            "(Resolve-SetupFailure -Tail @('x FAIL automatic install failed (winget Microsoft.DotNet.SDK.10)')).Why"))

    def test_an_unknown_failure_shows_the_last_ten_lines_and_the_log_path(self) -> None:
        lines = ",".join(f"'line {number}'" for number in range(1, 16))
        output = run_batonctl(
            "$env:BATONWORKS_SETUP_LOG = '/somewhere/setup-1.log'; "
            f"$f = Resolve-SetupFailure -Tail @({lines}); 'CLASS=' + $f.Class; "
            "'WHY=' + ($f.Why -replace '\\s+', ' '); 'NEXT=' + $f.Next"
        )
        self.assertEqual(value_of(output, "CLASS"), "unknown")
        why = value_of(output, "WHY")
        self.assertIn("line 6 line 7", why)
        self.assertIn("line 15", why)
        self.assertNotIn("line 5 ", why)
        self.assertIn("setup-1.log", value_of(output, "NEXT"))

    def test_the_shared_script_is_ascii_and_used_by_batonctl_setup_and_start(self) -> None:
        common = (HUB_ROOT / "scripts" / "setup-common.ps1").read_text(encoding="utf-8")
        self.assertTrue(common.isascii())  # Windows PowerShell 5.1 reads a BOM-less script as ANSI
        for name in ("batonctl.ps1", "setup.ps1"):
            self.assertIn("setup-common.ps1", (HUB_ROOT / "scripts" / name).read_text(encoding="utf-8"), name)
        self.assertNotIn("function Invoke-Hidden", BATONCTL.read_text(encoding="utf-8"))


RATE_LIMITED = (
    "$e = New-Object System.Exception 'The remote server returned an error: (403) Forbidden.'; "
    "Add-Member -InputObject $e -NotePropertyName Response -NotePropertyValue "
    "([pscustomobject]@{ StatusCode = 403; Headers = @{ 'X-RateLimit-Remaining' = '0' } }); throw $e"
)


@unittest.skipUnless(POWERSHELL, "Windows PowerShell only")
class DownloadAndBootstrapTest(unittest.TestCase):
    """Invoke-Download, the uv version check, and the other install-robustness helpers (offline, faked boundaries)."""

    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)

    def download(self, behavior: str) -> str:
        return run_batonctl(
            "$script:calls = 0; function Invoke-WebRequest { param($Uri, $OutFile, [switch]$UseBasicParsing, $TimeoutSec) "
            f"$script:calls++; Write-Host ('PROGRESS=' + $ProgressPreference); {behavior} }}; "
            "try { Invoke-Download -Uri 'https://example.com/x' -OutFile 'x' -RetryDelaySeconds 0; 'RESULT=ok' } "
            "catch { 'RESULT=' + $_.Exception.Message }; 'CALLS=' + $script:calls; "
            "'TLS12=' + (([Net.ServicePointManager]::SecurityProtocol -band [Net.SecurityProtocolType]::Tls12) -ne 0)"
        )

    def test_a_download_forces_tls12_hides_progress_and_succeeds_on_the_third_try(self) -> None:
        output = self.download("if ($script:calls -lt 3) { throw 'offline' }")
        self.assertEqual(value_of(output, "RESULT"), "ok")
        self.assertEqual(value_of(output, "CALLS"), "3")
        self.assertEqual(value_of(output, "TLS12"), "True")
        self.assertEqual(value_of(output, "PROGRESS"), "SilentlyContinue")

    def test_every_download_has_a_time_limit_because_powershell_5_waits_for_ever_by_default(self) -> None:
        output = run_batonctl(
            "function Invoke-WebRequest { param($Uri, $OutFile, [switch]$UseBasicParsing, $TimeoutSec) Write-Host ('LIMIT=' + $TimeoutSec) }; "
            "Invoke-Download -Uri 'https://example.com/x' -OutFile 'x'"
        )
        self.assertEqual(value_of(output, "LIMIT"), "120")

    def test_a_download_gives_up_after_three_attempts_with_the_reason(self) -> None:
        output = self.download("throw 'offline'")
        self.assertEqual(value_of(output, "CALLS"), "3")
        self.assertIn("Could not download https://example.com/x after 3 attempts", value_of(output, "RESULT"))
        self.assertIn("offline", value_of(output, "RESULT"))

    def test_a_github_rate_limit_stops_at_once_and_is_named(self) -> None:
        output = self.download(RATE_LIMITED)
        self.assertEqual(value_of(output, "CALLS"), "1")
        self.assertIn("rate limit", value_of(output, "RESULT"))
        failure = run_batonctl(f"(Resolve-SetupFailure -Message '{value_of(output, 'RESULT')}').Class")
        self.assertEqual(failure.strip(), "rate_limit")

    def test_the_release_lookup_names_a_rate_limit_instead_of_a_private_repository(self) -> None:
        output = run_batonctl(
            "function Invoke-RestMethod { " + RATE_LIMITED + " }; "
            "try { Get-LatestInstaller -Releases 'https://github.com/example/example/releases' } "
            "catch { 'RESULT=' + $_.Exception.Message }"
        )
        self.assertIn("rate limit", value_of(output, "RESULT"))
        self.assertNotIn("private repository", value_of(output, "RESULT"))

    def uv(self, version_line: str) -> Path:
        fake = self.root / "fake-uv.cmd"
        fake.write_text(f"@echo {version_line}\r\n", encoding="ascii")
        return fake

    def test_only_a_uv_at_least_as_new_as_the_pinned_one_is_used_from_the_path(self) -> None:
        for line, expected in (("uv 0.4.0 (abc 2024-01-01)", "False"), ("uv 0.12.3 (abc 2026-01-01)", "True"),
                               ("uv 0.13.1 (abc 2026-06-01)", "True"), ("garbage", "False")):
            with self.subTest(line=line):
                output = run_batonctl(f"Test-UvAtLeast -UvPath '{self.uv(line)}' -Minimum ([version]'0.12.3')")
                self.assertEqual(output.strip(), expected)
        self.assertEqual(run_batonctl(f"Test-UvAtLeast -UvPath '{self.root / 'missing.exe'}' -Minimum ([version]'0.12.3')").strip(), "False")

    def test_start_script_uses_the_checked_helpers_the_pinned_uv_and_the_slim_environment(self) -> None:
        start = (HUB_ROOT / "scripts" / "start.ps1").read_text(encoding="utf-8")
        self.assertIn('. (Join-Path $PSScriptRoot "setup-common.ps1")', start)
        self.assertNotIn("Get-FileHash", start)
        self.assertIn("Get-Sha256Hex -Path $installerPath", start)
        self.assertIn("Invoke-Download -Uri", start)
        self.assertNotIn("Invoke-WebRequest", start)
        self.assertLess(start.index("Test-UvAtLeast"), start.index("$uvPath = $uvCommand.Source"))
        # End users never get the QC tools or Qt; the stdio launcher must not add them back through `uv run`.
        self.assertIn("sync --locked --no-default-groups --inexact", start)  # a developer's ruff, coverage, and Qt stay
        self.assertIn("run --locked --no-default-groups", start)

    def test_the_hub_service_never_imports_the_desktop_libraries(self) -> None:
        code = ("import sys, batonworks.app.service, batonworks.hub.bridge, batonworks.ops.update_runner, batonworks.ops.preflight; "
                "bad = [name for name in ('PySide6', 'qfluentwidgets') if name in sys.modules]; "
                "raise SystemExit(','.join(bad) or None)")
        result = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, timeout=60, cwd=HUB_ROOT)
        self.assertEqual(result.returncode, 0, result.stderr)

    def test_qt_lives_in_the_desktop_group_that_dev_and_build_include(self) -> None:
        import tomllib

        project = tomllib.loads((HUB_ROOT / "pyproject.toml").read_text(encoding="utf-8"))
        runtime = " ".join(project["project"]["dependencies"]).lower()
        self.assertNotIn("pyside6", runtime)
        groups = project["dependency-groups"]
        self.assertTrue({"pyside6-essentials>=6.8", "pyside6-fluent-widgets>=1.11.3"} <= {item.lower() for item in groups["desktop"]})
        for name in ("dev", "build"):
            self.assertIn({"include-group": "desktop"}, groups[name])
        self.assertEqual(project["tool"]["uv"]["default-groups"], ["dev"])
        lock = (HUB_ROOT / "uv.lock").read_text(encoding="utf-8")
        self.assertIn('desktop = [', lock)  # the lock records the group, so --locked still passes

    def test_the_app_from_source_runs_with_the_desktop_group(self) -> None:
        script = BATONCTL.read_text(encoding="utf-8")
        source = script[script.index("function Start-SourceStatusApp"):script.index("function Get-StatusAppVersion")]
        self.assertIn("--group desktop", source)
        self.assertIn("pythonw -m batonworks.desktop", source)

    def test_the_default_release_repository_is_used_without_a_usable_origin(self) -> None:
        from batonworks.desktop import constants as names

        script = BATONCTL.read_text(encoding="utf-8")
        self.assertIn(f'$defaultReleaseRepository = "{names.UPDATE_REPOSITORY}"', script)
        expected = f"https://github.com/{names.UPDATE_REPOSITORY}/releases"
        self.assertEqual(run_batonctl("function Get-Command { $null }; Get-ReleasesUrl").strip(), expected)  # ZIP, no git
        def origin(url: str) -> str:
            fake = self.root / "fake-git.cmd"
            fake.write_text(f"@echo {url}\r\n", encoding="ascii")
            return run_batonctl(f"function Get-Command {{ [pscustomobject]@{{ Source = '{fake}' }} }}; Get-ReleasesUrl").strip()

        self.assertEqual(origin("https://example.com/team/repo.git"), expected)  # an origin that is not on GitHub
        self.assertEqual(origin("https://github.com/me/batonworks.git"), "https://github.com/me/batonworks/releases")

    def test_the_status_app_hint_and_the_installer_print_runnable_commands(self) -> None:
        hint = run_batonctl("function Get-InstalledStatusApp { $null }; Write-StatusAppHint")
        self.assertIn("powershell -ExecutionPolicy Bypass -File", hint)
        self.assertIn("batonctl.ps1", hint)
        iss = (HUB_ROOT / "packaging" / "desktop" / "installer.iss").read_text(encoding="utf-8")
        self.assertIn("powershell -ExecutionPolicy Bypass -File scripts\\batonctl.ps1 install", iss)

    def test_the_updater_is_not_among_the_processes_stopped_before_a_sync(self) -> None:
        output = run_batonctl(
            "$venv = '/work/.venv'; $updater = '\"/work/.venv/Scripts/python.exe\" -m batonworks.ops.update_runner'; "
            "$procs = @([pscustomobject]@{ ProcessId = 10; ParentProcessId = 1; CommandLine = $updater }, "
            "[pscustomobject]@{ ProcessId = 11; ParentProcessId = 10; CommandLine = $updater }, "
            "[pscustomobject]@{ ProcessId = 12; ParentProcessId = 11; CommandLine = 'powershell batonctl.ps1 restart' }, "
            "[pscustomobject]@{ ProcessId = 20; ParentProcessId = 1; CommandLine = '\"/work/.venv/Scripts/batonworks-bridge.exe\"' }); "
            "'BEFORE=' + ((Get-VenvProcessIds -Processes $procs -Venv $venv -Keep @(12)) -join ','); "
            "'AFTER=' + ((Get-VenvProcessIds -Processes $procs -Venv $venv -Keep @(12, 11)) -join ',')"
        )
        self.assertEqual(value_of(output, "BEFORE"), "10,20")  # without the updater's id its launcher (10) is stopped
        self.assertEqual(value_of(output, "AFTER"), "20")  # the updater and its launcher survive
        script = BATONCTL.read_text(encoding="utf-8")
        self.assertIn("[int]$KeepPid", script)
        self.assertIn("-Keep @($PID, $KeepPid)", script)

    def test_acl_hardening_warns_and_continues_on_a_drive_without_permissions(self) -> None:
        output = run_batonctl(
            f"$repoRoot = '{self.root}'; function Test-AclSupported {{ param($Path) $false }}; $script:icacls = 0; "
            "function icacls { $script:icacls++ }; function Test-OthersCanWrite { throw 'must not be checked' }; "
            "Protect-HubCheckout -UserId 'me'; Protect-PrivateConfig -UserId 'me'; 'ICACLS=' + $script:icacls; 'CONTINUED'"
        )
        self.assertIn("WARNING:", output)
        self.assertIn("does not support Windows permissions", output)
        self.assertEqual(output.count("does not support Windows permissions"), 1)
        self.assertEqual(value_of(output, "ICACLS"), "0")
        self.assertIn("CONTINUED", output)

    def test_acl_failures_on_a_supported_drive_still_stop_the_install(self) -> None:
        output = run_batonctl(
            f"$repoRoot = '{self.root}'; function Test-AclSupported {{ param($Path) $true }}; "
            "function icacls { $global:LASTEXITCODE = 5 }; "
            "try { Protect-PrivateConfig -UserId 'me' } catch { 'THROWN=' + $_.Exception.Message }"
        )
        self.assertEqual(value_of(output, "THROWN"), "Could not restrict access to config\\private.")

    def test_only_ntfs_style_drives_support_acls(self) -> None:
        output = run_batonctl(
            "'SYSTEM=' + (Test-AclSupported -Path $env:SystemRoot); 'UNC=' + (Test-AclSupported -Path '\\\\server\\share\\batonworks')"
        )
        self.assertEqual(value_of(output, "SYSTEM"), "True")
        self.assertEqual(value_of(output, "UNC"), "False")


def ps_quote(path: Path | str) -> str:
    return str(path).replace("'", "''")


FAKE_FAIL = """
import sys
print("boom happened")
sys.exit(3)
"""

FAKE_EXPLAINED = """
import sys
print("     Why: the nested step explained itself")
print("     Next: do the nested thing")
sys.exit(1)
"""

FAKE_NOISY = """
import os
print("ENV=" + os.environ.get("FAKE_SETTING", ""))
print("WARNING: first warning")
print("  |  ")
print("-----")
print("WARNING: second warning")
print("a real line")
"""


@unittest.skipUnless(POWERSHELL, "Windows PowerShell only")
class SetupReliabilityHelpersTest(unittest.TestCase):
    """The shared Setup helpers (scripts/setup-common.ps1) and the batonctl steps that print progress (offline, faked boundaries)."""

    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.logs = self.root / "logs"

    def script(self, name: str, text: str) -> str:
        path = self.root / name
        path.write_text(text, encoding="utf-8")
        return str(path).replace("'", "''")

    def python(self) -> str:
        return sys.executable.replace("'", "''")

    # -- the log context is [<step>/<sub-step>]

    def test_the_log_context_is_the_step_and_the_sub_step(self) -> None:
        output = run_batonctl(
            "Remove-Item Env:BATONWORKS_SETUP_STEP -ErrorAction SilentlyContinue; "
            "Set-SetupContext -SubStep 'Prepare'; 'NONE=' + $script:SetupContext; "
            "Set-SetupContext -Step 3; 'STEP=' + $script:SetupContext; "
            "Set-SetupContext -SubStep 'Prepare'; 'BOTH=' + $script:SetupContext; 'ENV=' + $env:BATONWORKS_SETUP_STEP"
        )
        self.assertEqual(value_of(output, "NONE"), "-/Prepare")
        self.assertEqual(value_of(output, "STEP"), "3/-")
        self.assertEqual(value_of(output, "BOTH"), "3/Prepare")
        self.assertEqual(value_of(output, "ENV"), "3")  # a batonctl that Setup starts writes the same step

    def test_a_sub_step_logs_under_its_own_context_and_restores_the_outer_one(self) -> None:
        output = run_batonctl(
            f"$log = Start-SetupLog -LogDirectory '{self.logs}'; Set-SetupContext -Step 2; "
            "$r = Invoke-SubStep -Name 'Fake step' -Action { Write-SetupLine -Text 'inside' }; "
            "Write-SetupLine -Text 'after'; 'LOG=' + $log"
        )
        text = Path(value_of(output, "LOG")).read_text(encoding="utf-8")
        self.assertRegex(text, r"INFO \[2/Fake step\] inside")
        self.assertRegex(text, r"INFO \[2/-\] after")

    # -- Invoke-SubStep explains a failure that only returned FAILED

    def test_a_sub_step_that_only_returns_failed_still_gets_why_and_next_from_its_last_program(self) -> None:
        fake = self.script("fail.py", FAKE_FAIL)
        output = run_batonctl(
            f"$log = Start-SetupLog -LogDirectory '{self.logs}'; "
            f"$r = Invoke-SubStep -Name 'Fake step' -Action {{ $x = Invoke-Streamed -FilePath '{self.python()}' -Arguments '\"{fake}\"'; "
            "if ($x.ExitCode) { 'FAILED' } }; 'STATUS=' + $r.Status; 'HASFAILURE=' + [bool]$r.Failure; 'LOG=' + $log"
        )
        self.assertEqual(value_of(output, "STATUS"), "FAILED")
        self.assertEqual(value_of(output, "HASFAILURE"), "True")
        self.assertIn("Why: The step stopped with an error. Last lines:", output)
        self.assertIn("boom happened", output)
        self.assertIn("Next: See the full log:", output)
        self.assertNotIn("At line:", output)

    def test_a_failure_a_nested_script_already_explained_is_not_explained_twice(self) -> None:
        fake = self.script("explained.py", FAKE_EXPLAINED)
        output = run_batonctl(
            f"$r = Invoke-SubStep -Name 'Fake step' -Action {{ $x = Invoke-Streamed -FilePath '{self.python()}' -Arguments '\"{fake}\"'; "
            "if ($x.ExitCode) { 'FAILED' } }; 'STATUS=' + $r.Status"
        )
        self.assertEqual(value_of(output, "STATUS"), "FAILED")
        self.assertEqual(output.count("Next:"), 1)  # the nested one only
        self.assertNotIn("The step stopped with an error", output)

    def test_an_exception_in_a_sub_step_gets_why_and_next_from_the_message(self) -> None:
        output = run_batonctl(
            "$r = Invoke-SubStep -Name 'Fake step' -Action { throw 'Windows Package Manager (winget) is not installed.' }; 'STATUS=' + $r.Status"
        )
        self.assertEqual(value_of(output, "STATUS"), "FAILED")
        self.assertIn("Why: Windows Package Manager (winget) is not installed.", output)
        self.assertIn("Next: Install 'App Installer'", output)

    def test_a_script_that_stops_ends_with_its_reason_and_a_next_step(self) -> None:
        known = run_batonctl("Write-TerminalFailure -Message 'Unable to connect: error sending request'")
        self.assertIn("error sending request", known)
        self.assertIn("Why: No internet connection", known)
        self.assertIn("Next: Check the connection", known)
        unknown = run_batonctl(
            f"$log = Start-SetupLog -LogDirectory '{self.logs}'; Write-TerminalFailure -Message 'something odd'; 'LOG=' + $log"
        )
        self.assertIn("something odd", unknown)
        self.assertNotIn("Why:", unknown)  # nothing to add to a message that is its own reason
        self.assertIn("Next: See the full log:", unknown)
        self.assertIn("Write-TerminalFailure -Message $_.Exception.Message", BATONCTL.read_text(encoding="utf-8"))

    # -- Invoke-Streamed extras

    def test_a_streamed_process_gets_its_environment_drops_spinner_lines_and_counts_warnings(self) -> None:
        fake = self.script("noisy.py", FAKE_NOISY)
        output = run_batonctl(
            f"$log = Start-SetupLog -LogDirectory '{self.logs}'; "
            f"$r = Invoke-Streamed -FilePath '{self.python()}' -Arguments '\"{fake}\"' -Environment @{{ FAKE_SETTING = 'on' }} -NoLog; "
            "'LINES=' + ($r.Lines -join '|'); 'WARNINGS=' + $r.Warnings; 'LOG=' + $log"
        )
        self.assertEqual(value_of(output, "LINES"), "ENV=on|WARNING: first warning|WARNING: second warning|a real line")
        self.assertEqual(value_of(output, "WARNINGS"), "2")
        self.assertIn("a real line", output)  # shown ...
        self.assertNotIn("a real line", Path(value_of(output, "LOG")).read_text(encoding="utf-8"))  # ... but not logged again

    def test_a_process_can_be_started_with_no_console_and_nothing_to_read(self) -> None:
        output = run_batonctl(
            "$p = Start-HiddenProcess -FilePath $env:ComSpec -Arguments '/c exit 4' -RedirectOutput $false; $p.WaitForExit(); 'EXIT=' + $p.ExitCode"
        )
        self.assertEqual(value_of(output, "EXIT"), "4")
        common = (HUB_ROOT / "scripts" / "setup-common.ps1").read_text(encoding="utf-8")
        self.assertEqual(common.count("$startInfo.CreateNoWindow = $true"), 1)  # one helper starts every hidden process

    def test_arguments_with_spaces_or_quotes_are_quoted_for_a_process(self) -> None:
        output = run_batonctl("ConvertTo-ArgumentString @('-C', '\\Program Files\\x', 'a\"b', '')")
        self.assertEqual(output.strip(), '-C "\\Program Files\\x" "a\\"b" ""')

    # -- FR-018: commands printed for the user run from a fresh window

    def test_a_printed_batonctl_command_is_absolute_and_bypasses_the_execution_policy(self) -> None:
        command = run_batonctl("Get-BatonctlCommand 'restart'").strip()
        self.assertEqual(command, f'powershell -ExecutionPolicy Bypass -File "{BATONCTL}" restart')
        script = BATONCTL.read_text(encoding="utf-8")
        for verb in ("start", "install", "restart", "preflight"):
            self.assertNotRegex(script, rf"(?i)run:? batonctl {verb}\b")
        self.assertIn('(Get-BatonctlCommand "preflight")', script)
        self.assertIn('(Get-BatonctlCommand "restart")', script)
        hint = run_batonctl("function Get-InstalledStatusApp { $null }; Write-StatusAppHint")
        self.assertIn(f'-File "{BATONCTL}" app -Install', hint)

    # -- the private config files are created by `private_config.py init` before the Hub starts

    def test_install_creates_the_private_config_files_before_it_registers_and_starts_the_hub(self) -> None:
        script = BATONCTL.read_text(encoding="utf-8")
        install = script[script.index('"install" {'):script.index('"status" {')]
        self.assertLess(install.index("Initialize-HubEnvironment"), install.index("Initialize-PrivateConfig"))  # needs the venv Python
        self.assertLess(install.index("Initialize-PrivateConfig"), install.index("Register-HubTask"))
        protect = script[script.index("function Protect-PrivateConfig"):script.index("function Test-OthersCanWrite")]
        self.assertNotIn("New-Item", protect)  # the folder comes from init (or its fallback), not an empty-folder step here

    def test_the_private_config_step_creates_nothing_itself_and_only_warns_when_init_fails(self) -> None:
        body = (
            f"$repoRoot = '{ps_quote(self.root)}'; $venvPython = 'python.exe'; $script:code = %d; "
            "function Invoke-PrivateConfigInit { param($Python, $RepoRoot) [pscustomobject]@{ ExitCode = $script:code; Files = @() } }; "
            "Initialize-PrivateConfig; 'DIR=' + (Test-Path -LiteralPath (Join-Path $repoRoot 'config\\private'))"
        )
        ok = run_batonctl(body % 0)
        self.assertEqual(value_of(ok, "DIR"), "False")
        self.assertNotIn("WARNING:", ok)
        failed = run_batonctl(body % 1)
        self.assertIn("WARNING:", failed)
        self.assertIn("Some private config files were not created; the Hub still starts", failed)
        self.assertIn("private_config.py", failed)
        self.assertEqual(value_of(failed, "DIR"), "True")  # Protect-PrivateConfig still has its folder

    # -- SC-001: never silent for more than 20 seconds

    def test_waiting_for_the_hub_prints_a_line_while_it_waits(self) -> None:
        output = run_batonctl(
            "function Test-HubHealth { $false }; Wait-HubHealthy -TimeoutSeconds 3 -HeartbeatSeconds 1"
        )
        self.assertIn("still waiting for the Hub to answer", output)
        quick = run_batonctl("function Test-HubHealth { $true }; Wait-HubHealthy -TimeoutSeconds 30; 'DONE'")
        self.assertNotIn("still waiting", quick)

    def test_each_long_batonctl_step_says_what_it_is_doing_before_and_after(self) -> None:
        script = BATONCTL.read_text(encoding="utf-8")
        register = script[script.index("function Register-HubTask"):script.index("function Stop-OldHub")]
        self.assertLess(register.index("Registering the Hub's sign-in task"), register.index("Register-ScheduledTask"))
        self.assertLess(register.index("Register-ScheduledTask"), register.index("Registered the Hub's sign-in task"))
        start = script[script.index("function Start-HubTask"):script.index("function Wait-HubHealthy")]
        self.assertLess(start.index("Starting the Hub (it can take up to 2 minutes)"), start.index("Start-ScheduledTask"))
        self.assertLess(start.index("Wait-HubHealthy"), start.index("The Hub is running."))
        installer = script[script.index("function Invoke-StatusAppInstaller"):script.index("function Update-InstalledStatusApp")]
        self.assertLess(installer.index("Running the Status app installer"), installer.index("Invoke-Streamed"))
        self.assertLess(installer.index("Invoke-Streamed"), installer.index("The Status app installer finished."))

    # -- the status app run from source

    def test_the_source_status_app_starts_without_a_console_window_and_without_waiting(self) -> None:
        output = run_batonctl(
            "$repoRoot = '\\fake\\hub'; function Get-UvPath { '\\fake\\uv.exe' }; "
            "function Start-Process { throw 'Start-Process must not start a console program' }; "
            "function Start-HiddenProcess { param($FilePath, $Arguments, $WorkingDirectory, $Environment, $RedirectOutput) "
            "Write-Host \"FILE=$FilePath\"; Write-Host \"ARGS=$Arguments\"; Write-Host \"REDIRECT=$RedirectOutput\"; "
            "Write-Host \"CWD=$WorkingDirectory\"; [pscustomobject]@{} }; Start-SourceStatusApp"
        )
        self.assertEqual(value_of(output, "FILE"), "\\fake\\uv.exe")
        self.assertEqual(value_of(output, "ARGS"), "run --locked --inexact --no-default-groups --group desktop pythonw -m batonworks.desktop")
        self.assertEqual(value_of(output, "REDIRECT"), "False")  # nothing to read, nothing to wait for
        self.assertEqual(value_of(output, "CWD"), "\\fake\\hub")
        script = BATONCTL.read_text(encoding="utf-8")
        self.assertNotIn("Start-Process", script[script.index("function Start-SourceStatusApp"):script.index("function Get-StatusAppVersion")])

    def test_a_source_run_status_app_is_still_found_and_stopped_before_a_sync(self) -> None:
        """uv run starts the venv's pythonw launcher, which starts the real interpreter: both are stopped, only for this checkout."""
        output = run_batonctl(
            "$repoRoot = '\\fake\\hub'; $script:stopped = @(); "
            "function Get-CimInstance { @("
            "[pscustomobject]@{ ProcessId = 100; ParentProcessId = 1; CommandLine = '\"\\fake\\hub\\.venv\\Scripts\\pythonw.exe\" -m batonworks.desktop' }, "
            "[pscustomobject]@{ ProcessId = 101; ParentProcessId = 100; CommandLine = '\"\\base\\pythonw.exe\" -m batonworks.desktop' }, "
            "[pscustomobject]@{ ProcessId = 200; ParentProcessId = 1; CommandLine = '\"\\other\\.venv\\Scripts\\pythonw.exe\" -m batonworks.desktop' }) }; "
            "function Stop-Process { [CmdletBinding()] param($Id) $script:stopped += $Id }; "
            "'FOUND=' + (Stop-StatusApp); 'STOPPED=' + ($script:stopped -join ',')"
        )
        self.assertEqual(value_of(output, "FOUND"), "True")
        self.assertEqual(value_of(output, "STOPPED"), "100,101")
        none = run_batonctl("function Get-CimInstance { @() }; 'FOUND=' + (Stop-StatusApp)")
        self.assertEqual(value_of(none, "FOUND"), "False")

    # -- the development environment keeps its tools

    def test_the_prepare_sync_keeps_the_tools_a_developer_already_installed(self) -> None:
        start = (HUB_ROOT / "scripts" / "start.ps1").read_text(encoding="utf-8")
        sync = next(line for line in start.splitlines() if "$uvPath sync" in line)
        for option in ("--locked", "--no-default-groups", "--inexact"):
            self.assertIn(option, sync)  # an exact sync removes ruff, coverage and Qt on every batonctl install, start and restart
        launcher = (HUB_ROOT / "scripts" / "service_launcher.pyw").read_text(encoding="utf-8")
        # the sign-in launcher has no sync options of its own: it runs this same script, so the options cannot differ
        self.assertIn('"-Prepare"', launcher)
        self.assertNotIn("--no-default-groups", launcher)
        for name in ("docs/manual-setup.md", "docs/packaging-and-qc.md", "docs/desktop-app.md", "AGENTS.md"):
            text = (HUB_ROOT / name).read_text(encoding="utf-8")
            self.assertIn("--no-default-groups --inexact", text, name)  # every description names the final sync options
            self.assertNotIn("uv sync --locked --no-default-groups`", text, name)


@unittest.skipUnless(POWERSHELL, "Windows PowerShell only")
class UninstallTest(unittest.TestCase):
    """`batonctl uninstall` on a copy of the layout in a temporary folder, with the Hub, task, app and process steps faked."""

    FAKES = (
        "function Stop-HubForUninstall { Write-Host 'STEP=hub' }; function Remove-HubTask { Write-Host 'STEP=task' }; "
        "function Uninstall-StatusApp { Write-Host 'STEP=app' }; function Stop-RepoProcesses { Write-Host 'STEP=processes' }; "
    )

    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.outside = Path(self.tmp.name) / "mcp-jira-sync"  # a child repository: next to batonworks, never inside it
        self.repo = Path(self.tmp.name) / "bat onworks tést"  # spaces and an accent: a path some users really have
        for folder in (".venv/Lib", ".tools", "logs", "vendor/bitnet", "build", "config/private", "kb"):
            (self.repo / folder).mkdir(parents=True)
        (self.repo / "pyproject.toml").write_text('[project]\nname = "batonworks"\n', encoding="utf-8")
        (self.repo / ".venv/Lib/x.py").write_text("x", encoding="utf-8")
        (self.repo / "config/private/secret.json").write_text("account", encoding="utf-8")
        (self.repo / "vendor/bitnet/model.bin").write_text("model", encoding="utf-8")
        self.outside.mkdir()
        (self.outside / "keep.txt").write_text("child", encoding="utf-8")

    def run_uninstall(self, switches: str = "$Yes = $true", extra: str = "") -> str:
        return run_batonctl(f"$repoRoot = '{ps_quote(self.repo)}'; {self.FAKES}{extra}{switches}; Invoke-Uninstall")

    def test_the_list_holds_what_setup_creates_and_never_the_users_files(self) -> None:
        output = self.run_uninstall("$WhatIf = $true")
        lines = output.splitlines()
        for removed in (".venv", ".tools", "logs"):
            self.assertIn(f"  {removed}", lines)
        for kept in ("config", "vendor", "build", "kb", "mcp-jira-sync"):
            self.assertFalse([line for line in lines if line.startswith(f"  {kept}")], kept)
        self.assertIn("-WhatIf: nothing was removed", output)
        self.assertTrue((self.repo / ".venv/Lib/x.py").exists())
        self.assertNotIn("STEP=", output)

    def test_a_root_given_as_an_8_3_short_name_still_lists_its_folders(self) -> None:
        # CI's TEMP holds an 8.3 short name (RUNNER~1): GetFullPath expands it, so both sides of the check must be expanded.
        import ctypes
        buffer = ctypes.create_unicode_buffer(1024)
        ctypes.windll.kernel32.GetShortPathNameW(str(self.repo), buffer, len(buffer))
        if "~" not in buffer.value:
            self.skipTest("8.3 names are off on this volume")
        output = run_batonctl(f"$repoRoot = '{ps_quote(buffer.value)}'; {self.FAKES}$WhatIf = $true; Invoke-Uninstall")
        self.assertIn("  .venv", output.splitlines())

    def test_it_stops_the_hub_removes_the_task_and_the_app_then_the_folders_and_keeps_the_rest(self) -> None:
        output = self.run_uninstall()
        self.assertEqual(re.findall(r"STEP=(\w+)", output), ["hub", "task", "app", "processes"])
        for gone in (".venv", ".tools", "logs"):
            self.assertFalse((self.repo / gone).exists(), gone)
        self.assertEqual((self.repo / "config/private/secret.json").read_text(encoding="utf-8"), "account")
        self.assertTrue((self.repo / "vendor/bitnet/model.bin").exists())
        self.assertTrue((self.repo / "build").exists())
        self.assertEqual((self.outside / "keep.txt").read_text(encoding="utf-8"), "child")

    def test_a_junction_inside_a_folder_is_removed_as_a_link_and_what_it_points_to_stays(self) -> None:
        link = self.repo / ".venv" / "Lib" / "linked"
        made = subprocess.run(["cmd", "/c", "mklink", "/J", str(link), str(self.outside)], capture_output=True, check=False)
        if made.returncode:
            self.skipTest("this account cannot make a junction")
        self.run_uninstall()
        self.assertFalse((self.repo / ".venv").exists())
        self.assertEqual((self.outside / "keep.txt").read_text(encoding="utf-8"), "child")

    def test_a_second_run_finds_nothing_left_to_remove(self) -> None:
        self.run_uninstall()
        output = self.run_uninstall()
        self.assertIn("(none: they are already gone)", output)

    def test_a_folder_that_is_not_the_batonworks_repository_is_refused_before_anything_is_touched(self) -> None:
        (self.repo / "pyproject.toml").write_text('[project]\nname = "other"\n', encoding="utf-8")
        with self.assertRaises(AssertionError) as refused:
            self.run_uninstall()
        self.assertIn("does not look like the batonworks repository", str(refused.exception))
        self.assertTrue((self.repo / ".venv").exists())

    def test_a_path_outside_the_repository_is_never_removed(self) -> None:
        with self.assertRaises(AssertionError) as refused:
            run_batonctl(f"$repoRoot = '{ps_quote(self.repo)}'; Remove-RepoFolder -Path '{ps_quote(self.outside)}'")
        self.assertIn("outside the repository", str(refused.exception))
        self.assertTrue((self.outside / "keep.txt").exists())

    def test_without_the_yes_switch_it_asks_and_anything_but_YES_cancels(self) -> None:
        with self.assertRaises(AssertionError) as refused:
            self.run_uninstall("function Read-Host { 'no' }")
        self.assertIn("Cancelled: nothing was removed", str(refused.exception))
        self.assertTrue((self.repo / ".venv").exists())


@unittest.skipUnless(POWERSHELL, "Windows PowerShell only")
class MoveFromOldNameTest(unittest.TestCase):
    """`batonctl migrate` (Move-FromMcpHub): the machine side of the rename, with every cmdlet faked (spec 011 T037)."""

    FAKES = r"""
$script:log = @()
$script:tasks = @{ 'mcp-hub' = 'Running'; 'mcp-hub-status' = 'Ready' }
$script:autostart = $true
$script:envOk = $true
$script:origin = 'https://github.com/o/mcp-hub.git'
function Write-SetupLine { param([string]$Text, [string]$Level = 'INFO', [string]$Context) $script:log += "$Level|$Text" }
function Get-ScheduledTask { param($TaskName) if ($script:tasks.ContainsKey($TaskName)) { [pscustomobject]@{ State = $script:tasks[$TaskName] } } }
function Stop-HubTask { $script:log += "stophub:$env:BATONWORKS_CONNECTION_FILE|$taskName" }
function Unregister-ScheduledTask { param($TaskName, $Confirm) $script:log += "unregister:$TaskName"; $script:tasks.Remove($TaskName) }
function Register-HubTask { $script:log += 'register' }
function Test-Autostart { param($Name) return $script:autostart }
function Set-Autostart { param($Name, $Enabled) $script:log += "autostart:$Name=$Enabled" }
function Get-ItemProperty { param($Path, $Name) $null }
function Test-HubEnvironment { return $script:envOk }
function Stop-StatusApp { return $false }
function Stop-VenvProcesses { }
function Restore-StatusApp { }
function Sync-HubEnvironment { $script:log += 'sync' }
function Invoke-Streamed {
    param($FilePath, $Arguments, $WorkingDirectory, $Label)
    $script:log += "run:$Arguments"
    return [pscustomobject]@{ ExitCode = $script:exit; Tail = @(); Warnings = 0; Lines = @(
        '  changed       client:Cursor:config           renamed', '  manual        client:Codex:config            change it by hand') }
}
function git { $global:LASTEXITCODE = 0; return $script:origin }
$script:exit = 0
"""

    def run_move(self, setup: str = "", *, old_hub: bool = True) -> list[str]:
        local = tempfile.TemporaryDirectory()
        self.addCleanup(local.cleanup)
        if old_hub:  # the old Hub's connection file, as an earlier version left it
            (Path(local.name) / "mcp-hub").mkdir()
            (Path(local.name) / "mcp-hub" / "connection.json").write_text("{}", encoding="utf-8")
        body = (f"$env:LOCALAPPDATA = '{local.name}'; " + self.FAKES + setup
                + "\nMove-FromMcpHub\n$script:log += 'ENV=' + [string]$env:BATONWORKS_CONNECTION_FILE\n$script:log -join \"`n\"")
        return run_batonctl(body).splitlines()

    def test_the_old_hub_is_stopped_through_its_own_connection_file_and_task_name(self) -> None:
        log = self.run_move()
        self.assertRegex(log[0], r"^stophub:.*mcp-hub[\\/]connection\.json\|mcp-hub$")
        self.assertEqual(log[-1], "ENV=")  # the override of the connection file does not outlive the stop
        self.assertFalse(any(line.startswith("stophub:") for line in self.run_move(old_hub=False)))

    def test_the_old_status_app_is_stopped_through_its_old_install_key_before_the_files_move(self) -> None:
        stop = 'function Stop-InstalledStatusApp { param($Executable, $ProcessName) $script:log += "stopapp:$Executable|$ProcessName" }; '
        installed = ('function Get-ItemProperty { param($Path, $Name) $script:log += "key:$Path|$Name"; '
                     "[pscustomobject]@{ InstallPath = '\\fake\\old-app' } }; ")
        log = self.run_move(stop + installed)
        self.assertEqual([line for line in log if line.startswith("key:")], ["key:HKCU:\\Software\\mcp-hub-status|InstallPath"])
        stopped = "stopapp:\\fake\\old-app\\mcp-hub-status.exe|mcp-hub-status.exe"
        self.assertEqual([line for line in log if line.startswith("stopapp:")], [stopped])
        self.assertLess(log.index(stopped), next(i for i, line in enumerate(log) if line.startswith("run:")))
        self.assertFalse(any(line.startswith("stopapp:") for line in self.run_move(stop)))  # no old install key, nothing to stop

    def test_the_old_task_is_stopped_the_migration_runs_and_the_task_moves(self) -> None:
        log = self.run_move()
        self.assertIn('run:-m batonworks.ops.migrate "' + str(HUB_ROOT), "\n".join(log))
        order = [log.index(entry) for entry in ("register", "unregister:mcp-hub", "unregister:mcp-hub-status")]
        self.assertEqual(order, sorted(order))
        self.assertGreater(order[0], next(i for i, line in enumerate(log) if line.startswith("run:")))  # files first, tasks after
        self.assertNotIn("sync", log)  # a working environment is not synced for this step
        self.assertFalse(any(line.startswith("autostart:") for line in log))

    def test_an_autostart_the_user_turned_off_stays_off(self) -> None:
        log = self.run_move("$script:autostart = $false")
        self.assertIn("autostart:batonworks=False", log)
        self.assertLess(log.index("register"), log.index("autostart:batonworks=False"))

    def test_a_manual_item_becomes_a_warning_with_the_change(self) -> None:
        log = self.run_move()
        self.assertIn("WARN|Change this by hand: manual        client:Codex:config            change it by hand", log)

    def test_a_stale_environment_is_synced_first(self) -> None:
        log = self.run_move("$script:envOk = $false")
        self.assertLess(log.index("sync"), next(i for i, line in enumerate(log) if line.startswith("run:")))

    def test_the_github_rename_is_printed_and_never_run(self) -> None:
        log = self.run_move()
        self.assertIn("INFO|Then run: git remote set-url origin https://github.com/o/batonworks.git", log)
        self.assertTrue(any("Settings > General > Repository name = batonworks" in line for line in log))

    def test_a_machine_with_nothing_old_changes_no_task_and_prints_no_hint(self) -> None:
        log = self.run_move("$script:tasks = @{}; $script:origin = 'https://github.com/o/batonworks.git'", old_hub=False)
        self.assertEqual([line for line in log if not line.startswith(("run:", "WARN|"))], ["ENV="])

    def test_a_failed_migration_stops_before_any_task_changes(self) -> None:
        with self.assertRaises(AssertionError) as raised:
            self.run_move("$script:exit = 4")
        self.assertIn("Moving from mcp-hub failed (exit code 4)", str(raised.exception))

    def test_migrate_is_a_command_of_the_script(self) -> None:
        script = BATONCTL.read_text(encoding="utf-8")
        self.assertIn('"pins", "migrate", "uninstall")]', script)
        self.assertIn('"migrate" {', script)
        self.assertIn('"uninstall" { Invoke-Uninstall }', script)


class DesktopPackagingTest(unittest.TestCase):
    """The desktop app's installer: a separate, per-user product that bundles nothing of the Hub."""

    def test_spec_bundles_the_app_and_its_locales_with_relative_paths(self) -> None:
        spec = (HUB_ROOT / "packaging" / "desktop" / "batonworks-status.spec").read_text(encoding="utf-8")
        self.assertIn("ROOT = Path(SPECPATH).resolve().parents[1]", spec)
        self.assertIn('LOCALE_DEST = "batonworks/desktop/locales"', spec)
        self.assertIn('(str(LOCALES / "en.json"), LOCALE_DEST), (str(LOCALES / "vi.json"), LOCALE_DEST)', spec)
        self.assertIn("console=False", spec)
        self.assertNotRegex(spec, r"[A-Za-z]:\\\\")
        entry = (HUB_ROOT / "packaging" / "desktop" / "entry.py").read_text(encoding="utf-8")
        self.assertIn("from batonworks.desktop.cli import main", entry)

    def test_installer_is_per_user_and_cleans_up_its_sign_in_entry(self) -> None:
        iss = (HUB_ROOT / "packaging" / "desktop" / "installer.iss").read_text(encoding="utf-8")
        for line in (
            "PrivilegesRequired=lowest",
            r"DefaultDirName={localappdata}\Programs\batonworks Status",
            r"AppMutex=Local\batonworks-status",
            'ValueName: "InstallPath"; ValueData: "{app}"; Flags: uninsdeletekey',
            'ValueName: "batonworks-status"; ValueData: """{app}\\{#AppExe}"""; Flags: uninsdeletevalue; Tasks: startup',
            "RegDeleteValue(HKEY_CURRENT_USER, '{#RunKey}', 'batonworks-status')",
            'AppUserModelID: "batonworks.status"',
        ):
            self.assertIn(line, iss)
        self.assertNotIn("{commonpf}", iss)

    def test_releases_are_built_by_ci_from_master_or_a_version_tag(self) -> None:
        workflow = (HUB_ROOT / ".github" / "workflows" / "desktop-release.yml").read_text(encoding="utf-8")
        qc = (HUB_ROOT / ".github" / "workflows" / "qc.yml").read_text(encoding="utf-8")
        self.assertIn("branches: [master]", workflow)
        self.assertIn('tags: ["v*"]', workflow)
        # Write access only for the job that publishes; actions pinned to the same commits as QC.
        self.assertIn("permissions:\n  contents: read", workflow)
        self.assertIn("contents: write", workflow)
        for action in re.findall(r"uses: (\S+@[0-9a-f]{40})", workflow):
            self.assertIn(action, qc)
        # The decision runs first; the Windows build and the publish come after QC, in order.
        order = [workflow.index(step) for step in (
            "does not match the project version", "scripts/package_qc.py", "scripts/build_desktop.py",
            "Get-FileHash", "scripts/build_bitnet_runtime.py", "gh release create",
        )]
        self.assertEqual(order, sorted(order))
        # The BitNet runtime and its manifest go into the same Release as the installer.
        self.assertIn('-like "bitnet-*"', workflow)
        self.assertIn("needs.plan.outputs.build == 'true'", workflow)
        self.assertIn("needs.plan.outputs.publish == 'true'", workflow)
        # A push to master creates the tag at the built commit; a tag push verifies the existing tag.
        self.assertIn("--target", workflow)
        self.assertIn("--verify-tag", workflow)
        self.assertIn("gh release view", workflow)
        self.assertIn("group: desktop-release", workflow)

    def test_batonctl_points_to_the_release_and_installs_only_a_checked_one(self) -> None:
        script = (HUB_ROOT / "scripts" / "batonctl.ps1").read_text(encoding="utf-8")
        install = script[script.index("function Install-ReleasedStatusApp"):script.index("function Write-ConnectedClients")]
        # The SHA-256 is compared before either the first-install or refresh installer runs.
        self.assertLess(install.index("if ($actual -ne $expected)"), install.index("Invoke-StatusAppInstaller -Installer $path"))
        self.assertIn("Remove-Item -LiteralPath $path -Force", install)
        # The published Release is tried before a build left in dist/, which may be older.
        status = script[script.index("function Install-StatusApp"):script.index("function Write-ConnectedClients")]
        self.assertLess(status.index("Install-ReleasedStatusApp"), status.index("Find-LocalInstaller"))
        latest = script[script.index("function Get-LatestInstaller"):script.index("function Install-StatusApp")]
        self.assertIn(r"'^batonworks-status-setup-\d+\.\d+\.\d+\.exe$'", latest)
        self.assertIn('"$($setup.name).sha256"', latest)
        self.assertIn("Write-StatusAppHint", script[script.index('"install" {'):script.index('"status" {')])
        self.assertIn("if ($Install) { Install-StatusApp } else { Open-StatusApp; Write-StatusAppHint }", script)

    def test_the_desktop_names_match_in_every_copy(self) -> None:
        """The installer, the spec, and batonctl cannot import desktop/constants.py, so they repeat its values."""
        from batonworks.desktop import constants as names

        packaging = HUB_ROOT / "packaging" / "desktop"
        iss = (packaging / "installer.iss").read_text(encoding="utf-8")
        spec = (packaging / f"{names.APP_NAME}.spec").read_text(encoding="utf-8")
        batonctl = (HUB_ROOT / "scripts" / "batonctl.ps1").read_text(encoding="utf-8")
        for copy in (
            f'#define AppExe "{names.EXE_NAME}"', f"AppMutex={names.MUTEX_NAME}",
            f'ValueName: "{names.RUN_VALUE}"', f"'{{#RunKey}}', '{names.RUN_VALUE}')",
            f'Name: "{{userappdata}}\\{names.APP_DATA_DIR}"', f'Subkey: "Software\\{names.APP_NAME}"',
            f"OutputBaseFilename={names.APP_NAME}-setup-",
        ):
            self.assertIn(copy, iss)
        self.assertEqual(iss.count(f'AppUserModelID: "{names.APP_USER_MODEL_ID}"'), 2)
        self.assertEqual(spec.count(f'name="{names.APP_NAME}"'), 2)
        for copy in (f'$taskName = "{names.HUB_TASK}"', f'"HKCU:\\Software\\{names.APP_NAME}"', f'"{names.EXE_NAME}"'):
            self.assertIn(copy, batonctl)

    def test_installer_never_installs_over_the_same_or_a_newer_version(self) -> None:
        iss = (HUB_ROOT / "packaging" / "desktop" / "installer.iss").read_text(encoding="utf-8")
        self.assertIn("AppId={{{#AppGuid}}", iss)
        self.assertIn(r"CurrentVersion\Uninstall\{{#AppGuid}}_is1", iss)
        self.assertIn("ComparePackedVersion(Old, New)", iss)
        setup = iss[iss.index("function InitializeSetup"):iss.index("function SpaceLine")]
        # Only an older installed version may be updated; anything else stops setup, silent runs included.
        self.assertIn("if CompareInstalled(Installed) < 0 then\n    Result := ConfirmUpdate(Installed)", setup)
        self.assertIn("ReportInstalled(Installed);\n    Result := False;", setup)
        self.assertIn("['Uninstall', 'Close']", iss)
        self.assertIn("['Update', 'Close']", iss)
        self.assertIn("Exec(RemoveQuotes(Uninstaller)", iss)
        self.assertNotIn("Install {#AppVersion}", iss)

    def test_installer_shows_the_gpl_license_and_ships_the_notices(self) -> None:
        # The desktop app is GPL-3.0-only because it links PyQt-Fluent-Widgets (GPL-3.0); the Hub stays MIT.
        iss = (HUB_ROOT / "packaging" / "desktop" / "installer.iss").read_text(encoding="utf-8")
        self.assertIn(r"LicenseFile=..\..\src\batonworks\desktop\LICENSE", iss)
        self.assertIn('Source: "..\\..\\THIRD-PARTY-NOTICES.md"; DestDir: "{app}"', iss)
        license_text = (HUB_ROOT / "src" / "batonworks" / "desktop" / "LICENSE").read_text(encoding="utf-8")
        self.assertTrue(license_text.startswith("                    GNU GENERAL PUBLIC LICENSE\n"))
        self.assertIn("Version 3, 29 June 2007", license_text)

    def test_readme_names_the_hub_and_the_app_licenses(self) -> None:
        readme = (HUB_ROOT / "README.md").read_text(encoding="utf-8")
        section = readme[readme.index("## License"):]
        self.assertIn("MIT", section)
        self.assertIn("GPL-3.0-only", section)
        self.assertIn("src/batonworks/desktop", section)
        self.assertIn("THIRD-PARTY-NOTICES.md", section)

    def test_installer_clears_the_previous_bundle_before_copying(self) -> None:
        # A stale batonworks-<old>.dist-info made the app read its old version and reinstall itself in a loop.
        iss = (HUB_ROOT / "packaging" / "desktop" / "installer.iss").read_text(encoding="utf-8")
        section = iss[iss.index("[InstallDelete]"):iss.index("[Files]")]
        self.assertIn('Type: filesandordirs; Name: "{app}\\_internal"', section)

    def test_installer_checks_the_system_first(self) -> None:
        iss = (HUB_ROOT / "packaging" / "desktop" / "installer.iss").read_text(encoding="utf-8")
        self.assertIn("MinVersion=10.0.17763", iss)
        self.assertIn("CreateOutputMsgMemoPage(wpWelcome, 'System check'", iss)
        self.assertIn("Result := (CurPageID <> CheckPage.ID) or EnoughSpace;", iss)
        # The Hub check looks only at whether the connection file exists; the token is never read.
        self.assertIn(r"FileExists(ExpandConstant('{localappdata}\batonworks\connection.json'))", iss)
        self.assertNotIn("LoadStringFromFile", iss)

    def test_build_requires_the_bundled_visual_cpp_runtime(self) -> None:
        build = load_build_script()
        with tempfile.TemporaryDirectory() as tmp:
            bundle = Path(tmp)
            for name in build.BUNDLED_RUNTIME[:-1]:
                (bundle / "_internal" / name).parent.mkdir(parents=True, exist_ok=True)
                (bundle / "_internal" / name).write_bytes(b"")
            with self.assertRaises(SystemExit) as caught:
                build.check_runtime_libraries(bundle)
            self.assertIn(build.BUNDLED_RUNTIME[-1], str(caught.exception))
            (bundle / "_internal" / build.BUNDLED_RUNTIME[-1]).write_bytes(b"")
            build.check_runtime_libraries(bundle)

    def test_build_script_finds_inno_and_builds_the_commands(self) -> None:
        build = load_build_script()
        self.assertRegex(build.project_version(), r"^\d+\.\d+\.\d+")
        with tempfile.TemporaryDirectory() as tmp:
            iscc = Path(tmp) / "Programs" / "Inno Setup 6" / "ISCC.exe"
            iscc.parent.mkdir(parents=True)
            iscc.write_bytes(b"")
            self.assertEqual(build.find_iscc(lambda _name: None, {"LOCALAPPDATA": tmp}), iscc)
            with self.assertRaises(SystemExit) as caught:
                build.find_iscc(lambda _name: None, {"ProgramFiles": str(Path(tmp) / "none")})
            self.assertIn("winget install JRSoftware.InnoSetup", str(caught.exception))
        self.assertEqual(build.find_iscc(lambda _name: "/bin/ISCC", {}), Path("/bin/ISCC"))
        command = build.iscc_command(Path("ISCC.exe"), "1.2.3", Path("app.ico"))
        self.assertIn("/DAppVersion=1.2.3", command)
        self.assertEqual(command[-1], str(build.PACKAGING / "installer.iss"))
        self.assertTrue(all(str(build.ROOT) in part for part in command[2:4]))
        pyinstaller = build.pyinstaller_command()
        self.assertEqual(pyinstaller[1:3], ["-m", "PyInstaller"])
        self.assertTrue(pyinstaller[-1].endswith("batonworks-status.spec"))

    def test_pyinstaller_does_not_inherit_unrelated_native_dll_paths(self) -> None:
        build = load_build_script()
        foreign_path = "foreign-native-dlls"
        system_root = "windows"
        # The build folders are temporary, so the test neither names nor touches the checkout's dist/ and build/.
        tmp = Path(self.enterContext(tempfile.TemporaryDirectory()))
        with (
            patch.object(build, "BUILD", tmp / "build"),
            patch.object(build, "DIST", tmp / "dist"),
            patch.object(build, "os", SimpleNamespace(environ={"PATH": foreign_path, "SystemRoot": system_root},
                                                         pathsep=os.pathsep)),
            patch.object(build, "find_iscc", return_value=Path("ISCC.exe")),
            patch.object(build, "project_version", return_value="1.2.3"),
            patch.object(build, "draw_icon", return_value=Path("app.ico")),
            patch.object(build, "check_runtime_libraries"),
            patch.object(build, "check_bundle"),
            patch.object(build, "check_bundle_version"),
            patch.object(build.subprocess, "run") as run,
        ):
            build.main()

        environment = run.call_args_list[0].kwargs["env"]
        self.assertEqual(
            environment["PATH"].split(os.pathsep),
            [str(Path(build.sys.executable).resolve().parent), str(Path(system_root) / "System32"), system_root],
        )
        self.assertNotIn(foreign_path, environment["PATH"])

    def test_bundle_self_check_uses_the_same_clean_environment(self) -> None:
        build = load_build_script()
        with tempfile.TemporaryDirectory() as tmp:
            build.BUILD = Path(tmp)
            observed = {}

            def renders(command, **kwargs):
                observed.update(kwargs)
                Path(command[2]).mkdir(parents=True, exist_ok=True)
                (Path(command[2]) / "running.png").write_bytes(b"png")
                return SimpleNamespace(returncode=0)

            with patch.dict(os.environ, {"PATH": "foreign-native-dlls", "SystemRoot": "windows",
                                         "QT_QPA_PLATFORM": "offscreen"}):
                build.check_bundle(renders)

        self.assertNotIn("foreign-native-dlls", observed["env"]["PATH"])
        self.assertNotIn("QT_QPA_PLATFORM", observed["env"])

    def test_build_script_self_checks_the_bundle(self) -> None:
        import subprocess
        from types import SimpleNamespace

        build = load_build_script()
        with tempfile.TemporaryDirectory() as tmp:
            build.BUILD = Path(tmp)

            def renders(command, **_kwargs):
                Path(command[2]).mkdir(parents=True, exist_ok=True)
                (Path(command[2]) / "running-en-light.png").write_bytes(b"png")
                return SimpleNamespace(returncode=0)

            build.check_bundle(renders)
            for run in (lambda *_a, **_k: SimpleNamespace(returncode=1),
                        lambda *_a, **_k: SimpleNamespace(returncode=0),  # no image written
                        lambda *_a, **_k: (_ for _ in ()).throw(subprocess.TimeoutExpired("exe", 1))):
                with self.subTest(run=run), self.assertRaises(SystemExit):
                    build.check_bundle(run)

    def test_build_script_checks_the_bundled_metadata_version(self) -> None:
        build = load_build_script()
        with tempfile.TemporaryDirectory() as temp:
            bundle = Path(temp)
            metadata = bundle / "_internal" / "batonworks-1.2.3.dist-info" / "METADATA"
            metadata.parent.mkdir(parents=True)
            metadata.write_text("Metadata-Version: 2.1\nName: batonworks\nVersion: 1.2.3\n", encoding="utf-8")
            with patch.object(build, "BUNDLE", bundle):
                build.check_bundle_version("1.2.3")
                metadata.write_text("Metadata-Version: 2.1\nName: batonworks\nVersion: 1.2.4\n", encoding="utf-8")
                with self.assertRaises(SystemExit):
                    build.check_bundle_version("1.2.3")
                metadata.unlink()
                with self.assertRaises(SystemExit):
                    build.check_bundle_version("1.2.3")
        main = Path(build.__file__).read_text(encoding="utf-8")
        self.assertLess(main.index("check_bundle()\n    check_bundle_version(version)"), main.index("iscc_command(iscc, version"))

    def test_the_spec_bundles_the_package_metadata_the_update_check_reads(self) -> None:
        spec = (HUB_ROOT / "packaging" / "desktop" / "batonworks-status.spec").read_text(encoding="utf-8")
        self.assertIn('copy_metadata("batonworks")', spec)
        name = re.search(r'^name = "([^"]+)"', (HUB_ROOT / "pyproject.toml").read_text(encoding="utf-8"), re.M)[1]
        self.assertEqual(name, "batonworks")  # update.app_version() reads this distribution

    def test_the_update_repository_names_this_projects_releases(self) -> None:
        from batonworks.desktop import constants as names

        workflow = (HUB_ROOT / ".github" / "workflows" / "desktop-release.yml").read_text(encoding="utf-8")
        self.assertIn("gh release create", workflow)  # the Releases the app reads come from this workflow
        self.assertRegex(names.UPDATE_REPOSITORY, r"^[\w.-]+/[\w.-]+$")
        self.assertIn(f"{names.APP_NAME}-setup-", (HUB_ROOT / "packaging" / "desktop" / "installer.iss").read_text(encoding="utf-8"))

    def test_build_script_draws_an_icon_file(self) -> None:
        try:
            import PySide6.QtGui  # noqa: F401
        except ImportError as exc:  # Qt's system libraries are missing (for example a bare Linux host)
            self.skipTest(f"Qt is unavailable: {exc}")
        build = load_build_script()
        with tempfile.TemporaryDirectory() as tmp:
            icon = build.draw_icon(Path(tmp) / "icons" / "app.ico")
            self.assertEqual(icon.read_bytes()[:4], b"\x00\x00\x01\x00")  # the ICO header

    def test_build_output_is_ignored_by_git(self) -> None:
        ignored = (HUB_ROOT / ".gitignore").read_text(encoding="utf-8").splitlines()
        self.assertIn("build/", ignored)
        self.assertIn("dist/", ignored)


if __name__ == "__main__":
    unittest.main()
