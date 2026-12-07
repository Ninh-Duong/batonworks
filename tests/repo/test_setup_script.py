"""scripts/setup.ps1 (Setup.cmd): the unattended setup. Its steps are loaded by dot-sourcing and driven with fake git,
winget, batonctl, and smoke, so nothing is installed, downloaded, or asked, and nothing is written outside a temp folder."""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

HUB_ROOT = Path(__file__).resolve().parents[2]
SETUP = HUB_ROOT / "scripts" / "setup.ps1"
POWERSHELL = shutil.which("powershell.exe") if os.name == "nt" else None
DEFAULTS = json.loads((HUB_ROOT / "config" / "hub.example.json").read_text(encoding="utf-8"))["servers"]
REPOSITORIES = {name: server["repository"] for name, server in DEFAULTS.items()}

# A fake Invoke-Tool (git and winget) that records every call and fails for repositories named in $failClone.
FAKE_GIT = """
$script:gitCalls = @(); $script:failClone = @()
function Invoke-Tool { param($Name, $Arguments, $Label) $script:gitCalls += ($Arguments -join ' ')
    foreach ($bad in $script:failClone) { if (($Arguments -join ' ') -like "*$bad*") { return 1 } }; return 0 }
"""


def ps_path(path: Path | str) -> str:
    return str(path).replace("'", "''")


def run_steps(body: str, timeout: float = 60) -> str:
    """Dot-source setup.ps1, make any prompt fail the run, run `body`, and return its output."""
    script = (
        f"$ErrorActionPreference = 'Stop'; . '{SETUP}'; "
        "function Read-Host { throw 'a prompt was shown' }; "
        + body
    )
    result = subprocess.run(
        [POWERSHELL, "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass", "-Command", script],
        capture_output=True, text=True, timeout=timeout, stdin=subprocess.DEVNULL,
    )
    if result.returncode != 0:
        raise AssertionError(result.stderr or result.stdout)
    return result.stdout


class SetupScriptTextTest(unittest.TestCase):
    def setUp(self) -> None:
        self.script = SETUP.read_text(encoding="utf-8")

    def test_setup_cmd_runs_the_setup_with_windows_powershell(self) -> None:
        cmd = (HUB_ROOT / "Setup.cmd").read_text(encoding="utf-8")
        self.assertIn(r'"%SystemRoot%\System32\WindowsPowerShell\v1.0\powershell.exe"', cmd)
        self.assertIn(r'-File "%~dp0scripts\setup.ps1"', cmd)
        self.assertTrue(self.script.isascii())  # Windows PowerShell 5.1 reads a BOM-less script as ANSI

    def test_setup_cmd_waits_for_a_key_and_then_returns_the_setup_exit_code(self) -> None:
        cmd = (HUB_ROOT / "Setup.cmd").read_text(encoding="utf-8")
        saved = cmd.index('set "setup_exit=%ERRORLEVEL%"')  # saved before pause can change it
        self.assertLess(cmd.index("-File"), saved)
        self.assertLess(saved, cmd.index("pause"))
        self.assertLess(cmd.index("pause"), cmd.index("exit /b %setup_exit%"))

    def test_the_steps_run_in_order_and_reuse_batonctl_and_smoke(self) -> None:
        flow = self.script[self.script.index("function Invoke-SetupSteps"):]
        order = [flow.index(step) for step in (
            "Get-ChildRepositories", "Install-StatusApp", '@("install")', "Show-Check", "Copy-ClientPrompt",
            "Initialize-PrivateConfigFiles", "Show-AccountNextSteps",
        )]
        self.assertEqual(order, sorted(order))
        self.assertIn('if ($MyInvocation.InvocationName -ne ".")', self.script)
        self.assertIn("scripts\\smoke.py", self.script)
        self.assertIn('. (Join-Path $PSScriptRoot "setup-common.ps1")', self.script)
        self.assertLess(self.script.index("Start-SetupLog"), self.script.index("Invoke-SetupSteps\n"))

    def test_setup_never_asks_and_never_touches_accounts(self) -> None:
        """Accounts are filled in the private config files by the user; Setup only says which."""
        for forbidden in (
            "Read-Host", "Read-YesNo", "Start-Process", "notepad", "cli.py\"", "& node", "& $hubPython cli.py",
            "-AsSecureString", "ConvertTo-Json", "Set-Content", "WriteAllText", "Copy-Item", "New-Item",
            "service.json", "connection.json", "agents.json", "OPENOBSERVE_TOKEN=", "BITBUCKET_REPOSITORY",
        ):
            self.assertNotIn(forbidden, self.script, forbidden)

    def test_the_default_children_come_only_from_the_hub_config(self) -> None:
        self.assertIn("config\\hub.example.json", self.script)
        self.assertNotIn("github.com/", self.script)  # the repository addresses live in the config, once
        # the files to fill come from `private_config.py init`, not from a table of hints kept here
        self.assertNotIn("Get-AccountSteps", self.script)
        for server_id in DEFAULTS:
            self.assertNotIn(f'"{server_id}"', self.script, server_id)

    def test_every_long_program_goes_through_the_streamed_runner_and_no_command_is_printed_bare(self) -> None:
        self.assertNotIn("Invoke-NativeLogged", self.script)  # git and winget went through a plain pipe: silent while they ran
        self.assertNotIn("| Out-Host", self.script)
        self.assertIn("Invoke-Streamed", self.script[self.script.index("function Invoke-Batonctl"):self.script.index("function Invoke-Tool")])
        self.assertIn("Invoke-Streamed", self.script[self.script.index("function Invoke-Tool"):self.script.index("function Get-DefaultChildren")])
        batonctl = (HUB_ROOT / "scripts" / "batonctl.ps1").read_text(encoding="utf-8")
        for name, text in (("setup.ps1", self.script), ("batonctl.ps1", batonctl)):
            with self.subTest(script=name):
                self.assertNotRegex(text, r"(?i)\brun:? batonctl \w")  # a command for the user runs from a fresh window
                self.assertNotRegex(text, r"(?i)\bthen run batonctl")
        installer = batonctl[batonctl.index("function Invoke-StatusAppInstaller"):batonctl.index("function Write-ConnectedClients")]
        for unlogged in ("Write-Output", "Write-Warning", "Write-Host"):
            self.assertNotIn(unlogged, installer)  # the install messages reach the Setup log


@unittest.skipUnless(POWERSHELL, "Windows PowerShell only")
class SetupStepsTest(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.parent = Path(self.tmp.name)
        self.prelude = f"$parent = '{self.parent}'; function Test-Command {{ param($Name) $true }}; " + FAKE_GIT

    def steps(self, body: str) -> str:
        return run_steps(self.prelude + body)

    def test_status_app_is_refreshed_even_when_registry_entry_exists(self) -> None:
        output = self.steps(
            "function Get-ItemProperty { [pscustomobject]@{ InstallPath = 'unused' } }; "
            "function Invoke-Batonctl { param($Arguments) 'CALL=' + ($Arguments -join ' ') | Write-Host; $true }; "
            "Install-StatusApp"
        )
        self.assertIn("CALL=app -Install", output)

    def check_status(self, exit_code: int, *lines: str) -> str:
        quoted = ", ".join("'" + line.replace("'", "''") + "'" for line in lines) or "@()"
        output = self.steps(f"'STATUS=' + (Resolve-CheckStatus -ExitCode {exit_code} -Lines @({quoted}) | Select-Object -Last 1)")
        return next(line[len("STATUS="):] for line in output.splitlines() if line.startswith("STATUS="))

    LOGS_UNREACHABLE = "mcp-server-logs   FAIL  13 tools, logs__list_openobserve_organizations dev=failed stg=unset prod=failed"
    SQL_UNREACHABLE = "mcp-sqlserver     FAIL  14 tools, sql__check_connection failed"
    HUB_OK = "batonworks        PASS  hub__status ok, 5/5 children connected"

    def test_a_child_whose_own_service_does_not_answer_is_a_warning_with_advice_not_a_failed_install(self) -> None:
        output = self.steps(
            f"$r = Resolve-CheckStatus -ExitCode 1 -Lines @('{self.LOGS_UNREACHABLE}', '{self.SQL_UNREACHABLE}', '{self.HUB_OK}'); 'STATUS=' + $r"
        )
        flat = " ".join(output.split())  # the console wraps a long warning
        self.assertIn("STATUS=WARN", flat)
        self.assertIn("the service behind these did not answer: mcp-server-logs, mcp-sqlserver.", flat)
        self.assertIn("not a failed install", flat)

    def test_a_child_or_hub_that_does_not_work_is_still_a_failed_step(self) -> None:
        for name, lines in {
            "not connected": ("mcp-jira-sync     FAIL  not connected: server.connect.failed (TimeoutError)",),
            "no tools": ("mcp-jira-sync     FAIL  no exposed tools: jira__read_ticket",),
            "tool missing": ("mcp-jira-sync     FAIL  5 tools, check tool not exposed: jira__check_connection",),
            "hub": ("batonworks        FAIL  hub__status is missing or malformed (see logs/batonworks.jsonl)",),
            "mixed": (self.LOGS_UNREACHABLE, "mcp-jira-sync     FAIL  not connected: server.connect.failed (TimeoutError)"),
            "no FAIL line": ("smoke=FAIL (RuntimeError: Hub config is invalid)",),
        }.items():
            with self.subTest(name):
                self.assertEqual(self.check_status(1, *lines), "FAILED")

    def test_a_passing_check_is_ok_and_prints_no_advice(self) -> None:
        self.assertEqual(self.check_status(0, self.HUB_OK), "OK")

    def test_the_check_runs_with_a_time_limit_and_keeps_its_lines(self) -> None:
        (self.parent / "scripts").mkdir()
        (self.parent / "scripts" / "smoke.py").write_text("print('mcp-x   PASS  1 tools, x ok')\n", encoding="utf-8")
        output = self.steps(
            f"$repoRoot = '{ps_path(self.parent)}'; $hubPython = '{ps_path(sys.executable)}'; $script:CheckLines = @(); "
            "$exit = Show-Check; 'EXIT=' + $exit; 'LINES=' + ($script:CheckLines -join '|'); 'LIMIT=' + $limits.Check"
        )
        self.assertIn("EXIT=0", output)
        self.assertIn("LINES=mcp-x   PASS  1 tools, x ok", output)
        self.assertIn("LIMIT=600", output)

    def test_every_long_program_has_a_time_limit(self) -> None:
        text = SETUP.read_text(encoding="utf-8")
        for call in ("Invoke-Batonctl @(\"migrate\") -TimeoutSeconds $limits.Migrate", "Invoke-Batonctl @(\"install\") -TimeoutSeconds $limits.Install",
                     "Invoke-Batonctl @(\"app\", \"-Install\") -TimeoutSeconds $limits.StatusApp", "-TimeoutSeconds $limits.Clone",
                     "-TimeoutSeconds $limits.Winget", "-TimeoutSeconds $limits.Check"):
            self.assertIn(call, text)

    def test_the_pc_check_names_a_path_that_tends_to_break_node_tools(self) -> None:
        output = self.steps(
            "$repoRoot = 'work\\Ng' + [char]0x00F4 + '\\OneDrive\\batonworks'; (Get-PcProblems | ForEach-Object { $_.Level + ':' + $_.Text }) -join \"`n\""
        )
        self.assertIn("WARN:The folder path has characters outside plain English letters", output)
        self.assertIn("WARN:This folder is inside OneDrive", output)

    def test_a_plain_short_path_has_nothing_to_warn_about(self) -> None:
        output = self.steps(
            "$repoRoot = $env:SystemDrive + '\\batonworks'; $found = @(Get-PcProblems | Where-Object { $_.Level -eq 'WARN' -and $_.Text -notlike 'Only*' }); 'COUNT=' + $found.Count"
        )
        self.assertIn("COUNT=0", output)

    def test_the_pc_check_warns_when_github_does_not_answer_and_stops_only_for_a_fail(self) -> None:
        warned = self.steps("function Get-PcProblems { @() }; function Test-GitHubReachable { $false }; 'RESULT=' + (Invoke-PcCheck | Select-Object -Last 1)")
        self.assertIn("github.com did not answer", warned)
        self.assertIn("RESULT=True", warned)
        stopped = self.steps(
            "function Test-GitHubReachable { $true }; function Get-PcProblems { [pscustomobject]@{ Level = 'FAIL'; Text = 'Only 0.2 GB is free' } }; "
            "'RESULT=' + (Invoke-PcCheck | Select-Object -Last 1)"
        )
        self.assertIn("Only 0.2 GB is free", stopped)
        self.assertIn("RESULT=False", stopped)

    def test_status_app_failure_warns_and_setup_can_continue(self) -> None:
        output = self.steps(
            "function Get-ItemProperty { $null }; function Invoke-Batonctl { $false }; "
            "Install-StatusApp; 'CONTINUED'"
        )
        self.assertIn("WARNING:", output)
        self.assertIn("CONTINUED", output)

    def test_status_app_warnings_printed_by_batonctl_make_the_step_a_warning(self) -> None:
        output = self.steps(
            "function Invoke-Batonctl { $script:BatonctlWarnings = 1; $true }; 'STATUS=' + (Install-StatusApp)"
        )
        self.assertIn("STATUS=WARN", output)

    def clone_calls(self, body: str = "") -> list[str]:
        output = self.steps(f"{body} $failed = @(Get-ChildRepositories); $script:gitCalls | ForEach-Object {{ \"CALL $_\" }}")
        return [line[5:] for line in output.splitlines() if line.startswith("CALL ")]

    def test_every_missing_child_is_cloned_from_its_configured_address(self) -> None:
        calls = self.clone_calls()
        self.assertEqual(len(calls), len(REPOSITORIES))
        for url in REPOSITORIES.values():
            self.assertTrue(any(call.endswith(url) and "clone" in call for call in calls), url)
        self.assertEqual(list(self.parent.iterdir()), [])  # the fake git created nothing: Setup writes no files itself

    def test_only_the_missing_children_are_cloned_and_a_complete_set_clones_nothing(self) -> None:
        names = list(REPOSITORIES)
        for name in names[:2]:
            (self.parent / name).mkdir()
            (self.parent / name / "README.md").write_text("a child", encoding="utf-8")
        calls = self.clone_calls()
        self.assertEqual(len(calls), len(names) - 2)
        self.assertFalse(any(names[0] in call or names[1] in call for call in calls))
        for name in names:
            (self.parent / name).mkdir(exist_ok=True)
            (self.parent / name / "README.md").write_text("a child", encoding="utf-8")
        self.assertEqual(self.clone_calls(), [])

    def test_an_empty_folder_left_by_a_cancelled_clone_is_downloaded_again(self) -> None:
        names = list(REPOSITORIES)
        for name in names:
            (self.parent / name).mkdir()
            (self.parent / name / "README.md").write_text("a child", encoding="utf-8")
        (self.parent / names[0] / "README.md").unlink()  # an empty folder, as a cancelled clone leaves it
        calls = self.clone_calls()
        self.assertEqual(len(calls), 1)
        self.assertTrue(calls[0].endswith(REPOSITORIES[names[0]]))

    def test_a_folder_path_with_spaces_and_accents_reaches_git_as_one_argument(self) -> None:
        output = self.steps(
            "$odd = 'work\\bat onworks\\t' + [char]0x00E9 + 'st'; $text = ConvertTo-ArgumentString @('-C', $odd, 'clone', '--quiet', 'https://example.com/x.git'); "
            "'ARGS=' + ($text -replace [char]0x00E9, 'e')"  # the accent is replaced so that the output needs no console code page
        )
        self.assertIn('ARGS=-C "work\\bat onworks\\test" clone --quiet https://example.com/x.git', output)

    def test_one_failed_download_is_reported_and_the_others_are_still_downloaded(self) -> None:
        bad = list(REPOSITORIES)[0]
        output = self.steps(
            f"$script:failClone = @('{bad}'); $failed = @(Get-ChildRepositories 3>$null); "
            "\"FAILED=$($failed -join ',')\"; \"CLONES=$($script:gitCalls.Count)\""
        )
        self.assertIn(f"FAILED={bad}", output)
        self.assertIn(f"CLONES={len(REPOSITORIES)}", output)

    def test_a_failed_download_explains_itself_from_its_own_output_not_a_later_good_one(self) -> None:
        """The real runner, with a fake git.cmd on PATH: its stderr becomes the Why and Next of the step."""
        (self.parent / "fakebin").mkdir()
        (self.parent / "fakebin" / "git.cmd").write_text(
            "@echo off\r\necho fatal: unable to access the address: Could not resolve host: example.invalid 1>&2\r\nexit /b 128\r\n",
            encoding="ascii")
        output = run_steps(
            f"$parent = '{self.parent}'; $env:Path = '{self.parent / 'fakebin'};' + $env:Path; "
            "function Test-Command { param($Name) $true }; "
            "$r = Invoke-SubStep -Name 'Download' -Action { $script:FailedChildren = @(Get-ChildRepositories 3>$null); "
            "if ($script:FailedChildren.Count) { 'FAILED' } }; 'STATUS=' + $r.Status",
            timeout=120,
        )
        self.assertIn("STATUS=FAILED", output)
        self.assertIn("fatal: unable to access the address", output)  # git's output is streamed, not swallowed
        self.assertIn("Why: No internet connection", output)
        self.assertIn("Next: Check the connection", output)

    def test_git_is_installed_when_missing_and_setup_stops_when_that_does_not_help(self) -> None:
        body = (
            "$script:winget = @(); function Invoke-Tool { param($Name, $Arguments, $Label) $script:winget += \"$Name $($Arguments -join ' ')\"; 0 }; "
            "function Test-Command { param($Name) $Name -eq 'winget' }; function Update-SessionPath { }; "
            "try { Assert-Git } catch { \"STOPPED: $($_.Exception.Message)\" }; \"WINGET=$($script:winget.Count)\"; $script:winget"
        )
        output = self.steps(body)
        self.assertIn("STOPPED: Git could not be installed", output)
        self.assertIn("WINGET=1", output)
        self.assertIn("winget install --id Git.Git", output)  # through the streamed runner, so it shows output and a heartbeat

    def test_a_missing_winget_stops_with_its_own_reason_before_anything_runs(self) -> None:
        body = (
            "$script:winget = @(); function Invoke-Tool { param($Name) $script:winget += $Name }; "
            "function Test-Command { param($Name) $false }; "
            "try { Assert-Git } catch { $failure = Resolve-SetupFailure -Message $_.Exception.Message; "
            "\"STOPPED: $($_.Exception.Message)\"; \"CLASS=$($failure.Class)\" }; \"WINGET=$($script:winget.Count)\""
        )
        output = self.steps(body)
        self.assertIn("STOPPED: Windows Package Manager (winget) is not installed", output)
        self.assertIn("CLASS=no_winget", output)
        self.assertIn("WINGET=0", output)

    def test_ai_clients_are_found_by_folder_or_command(self) -> None:
        profile = self.parent / "profile"
        for folder in (".codex", ".cursor", ".gemini/antigravity"):
            (profile / folder).mkdir(parents=True)
        body = (f"$env:USERPROFILE = '{profile}'; function Test-Command {{ param($Name) $Name -eq 'claude' }}; "
                "(Find-AiClients) -join ','")
        self.assertEqual(self.steps(body).strip(), "Claude Code,Codex,Antigravity,Cursor")
        empty = f"$env:USERPROFILE = '{self.parent / 'none'}'; function Test-Command {{ param($Name) $false }}; @(Find-AiClients).Count"
        self.assertEqual(self.steps(empty).strip(), "0")

    def test_the_client_prompt_names_this_clone_and_the_clients_found(self) -> None:
        output = self.steps("function Set-Clipboard { throw 'no clipboard' }; Copy-ClientPrompt -Clients @('Codex','Cursor')")
        self.assertIn(f"Read {str(HUB_ROOT).replace(chr(92), '/')}/docs/connecting-a-client.md", output)
        self.assertIn("install the always-on rule and the /batonworks command", output)
        self.assertIn("AI clients found on this PC: Codex, Cursor.", output)

    def test_the_client_prompt_still_helps_when_no_client_is_installed(self) -> None:
        output = self.steps("function Set-Clipboard { param($Value) }; Copy-ClientPrompt -Clients @()")
        self.assertIn("No AI client was found on this PC", output)
        self.assertIn("It is already copied", output)

    def test_printed_commands_run_from_a_fresh_window_in_any_folder(self) -> None:
        """FR-018: scripts are blocked by the default execution policy, and the current folder is not the checkout."""
        output = self.steps("Show-AccountNextSteps -Files @('config\\private\\projects.json (x)')")
        self.assertIn("powershell -ExecutionPolicy Bypass -File", output)
        self.assertIn(f'"{HUB_ROOT / "scripts" / "batonctl.ps1"}" restart', output)
        self.assertIn(f'"{HUB_ROOT / "scripts" / "smoke.py"}"', output)  # an absolute smoke.py, not scripts\smoke.py
        self.assertNotIn(" scripts\\smoke.py", output)
        self.assertNotIn("run: uv run", output)

    def test_account_next_steps_list_the_files_to_fill_and_no_value(self) -> None:
        output = self.steps(
            "Show-AccountNextSteps -Files @('config\\private\\mcps\\mcp-jira-sync.json (Jira address, email, API token)', "
            "'config\\private\\projects.json (project aliases and log targets)')"
        )
        self.assertIn("  1. config\\private\\mcps\\mcp-jira-sync.json (Jira address, email, API token)", output)
        self.assertIn("  2. config\\private\\projects.json", output)
        self.assertIn("never through Setup or an AI chat", output)
        self.assertNotIn("BITBUCKET_REPOSITORY", output)
        empty = self.steps("Show-AccountNextSteps")
        self.assertIn("Run Setup again once the Hub is installed", empty)

    def test_the_files_to_fill_are_read_from_the_output_of_init(self) -> None:
        output = self.steps(
            "$lines = @('created config/private/projects.json', 'Files to fill:', "
            "'  1. config/private/mcps/mcp-jira-sync.json (Jira address, email, API token)', "
            "'  2. ../mcp-read-source/config/private/projects.json (your project folders, one alias per project)', "
            "'  3. config/private/agents.json'); Get-FilesToFill -Lines $lines"
        )
        lines = output.splitlines()
        self.assertEqual(lines[0], "config\\private\\mcps\\mcp-jira-sync.json (Jira address, email, API token)")
        self.assertEqual(lines[1], "..\\mcp-read-source\\config\\private\\projects.json (your project folders, one alias per project)")
        self.assertEqual(lines[2], "config\\private\\agents.json")
        self.assertEqual(len(lines), 3)  # the "created" line before the list is not a file to fill

    def test_init_runs_with_the_hub_python_and_reports_the_files(self) -> None:
        fake = self.parent / "scripts"
        fake.mkdir()
        (fake / "private_config.py").write_text(
            "import sys\nprint('created config/private/projects.json')\nprint('Files to fill:')\n"
            "print('  1. config/private/projects.json (project aliases and log targets)')\nsys.exit(int(sys.argv[1] == 'init') - 1)\n",
            encoding="utf-8")
        output = self.steps(
            f"$r = Invoke-PrivateConfigInit -Python '{ps_path(sys.executable)}' -RepoRoot '{ps_path(self.parent)}'; "
            "'EXIT=' + $r.ExitCode; 'FILES=' + ($r.Files -join '|'); "
            f"$none = Invoke-PrivateConfigInit -Python '{ps_path(self.parent / 'missing.exe')}' -RepoRoot '{ps_path(self.parent)}'; "
            "'NOENV=' + $none.ExitCode"
        )
        self.assertIn("EXIT=0", output)
        self.assertIn("FILES=config\\private\\projects.json (project aliases and log targets)", output)
        self.assertIn("NOENV=2", output)  # no Hub environment yet: nothing is run

    def test_the_smoke_check_runs_unbuffered_by_its_absolute_path_and_returns_its_exit_code(self) -> None:
        (self.parent / "scripts").mkdir()
        (self.parent / "scripts" / "smoke.py").write_text(
            "import os, sys\nprint('UNBUFFERED=' + os.environ.get('PYTHONUNBUFFERED', ''))\nprint('ARG=' + sys.argv[0])\nsys.exit(1)\n",
            encoding="utf-8")
        output = self.steps(
            f"$repoRoot = '{ps_path(self.parent)}'; $hubPython = '{ps_path(sys.executable)}'; 'EXIT=' + (Show-Check)"
        )
        self.assertIn("UNBUFFERED=1", output)
        self.assertIn(f"ARG={self.parent / 'scripts' / 'smoke.py'}", output)
        self.assertIn("EXIT=1", output)

    def test_batonctl_runs_through_the_streamed_runner_and_its_warnings_are_counted(self) -> None:
        fake = self.parent / "fake-batonctl.ps1"
        fake.write_text("param([string]$Command)\nWrite-Warning 'careful'\nWrite-Host \"ran $Command\"\nexit 0\n", encoding="ascii")
        failing = self.parent / "failing-batonctl.ps1"
        failing.write_text("Write-Host 'about to fail'\nexit 3\n", encoding="ascii")
        output = self.steps(
            f"$repoRoot = '{ps_path(self.parent)}'; $setupLogDirectory = '{ps_path(self.parent)}'; [void](Start-SetupLog -LogDirectory '{ps_path(self.parent)}'); "
            f"$batonctl = '{ps_path(fake)}'; $ok = Invoke-Batonctl @('install'); 'OK=' + $ok; 'WARNINGS=' + $script:BatonctlWarnings; "
            f"$batonctl = '{ps_path(failing)}'; 'FAILED=' + (-not (Invoke-Batonctl @('install'))); "
            "'TAIL=' + ($script:SetupLastTail -join '|'); "
            "'LOGGED=' + [bool](Select-String -LiteralPath $env:BATONWORKS_SETUP_LOG -Pattern 'ran install' -Quiet)"
        )
        self.assertIn("ran install", output)  # shown on the console
        self.assertIn("OK=True", output)
        self.assertIn("WARNINGS=1", output)
        self.assertIn("FAILED=True", output)
        self.assertIn("TAIL=about to fail", output)
        self.assertIn("LOGGED=False", output)  # batonctl writes the log itself: no second copy from the parent


@unittest.skipUnless(POWERSHELL, "Windows PowerShell only")
class SetupFlowTest(unittest.TestCase):
    """Invoke-Setup with every step faked: the order, the exit code, and what a failure does not stop."""

    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)

    def flow(self, *, failed: str = "@()", batonctl_ok: str = "$true", check_exit: int = 0, status_app: str = "",
             migrate_ok: str = "$true", extra: str = "") -> list[str]:
        body = (
            f"$parent = '{self.tmp.name}'; $setupLogDirectory = '{self.tmp.name}'; $script:order = @(); "
            f"function Get-ChildRepositories {{ $script:order += 'clone'; {failed} }}; "
            f"function Install-StatusApp {{ $script:order += 'status'; {status_app} }}; "
            f"function Invoke-Batonctl {{ param($Arguments) $script:order += ('batonctl ' + $Arguments[0]); "
            f"if ($Arguments[0] -eq 'migrate') {{ {migrate_ok} }} else {{ {batonctl_ok} }} }}; "
            f"function Show-Check {{ $script:order += 'check'; {check_exit} }}; "
            "function Find-AiClients { $script:order += 'find' }; function Copy-ClientPrompt { $script:order += 'prompt' }; "
            "function Invoke-PrivateConfigInit { $script:order += 'init'; [pscustomobject]@{ ExitCode = 0; "
            "Files = @('config\\private\\projects.json (project aliases and log targets)') } }; "
            "function Show-AccountNextSteps { param($Files) $script:order += 'accounts' }; "
            "function Invoke-PcCheck { $true }; "
            + extra +
            " try { $code = Invoke-Setup | Select-Object -Last 1; \"CODE=$code\" } catch { \"THROWN: $($_.Exception.Message)\" }; "
            "\"ORDER=$($script:order -join ',')\""
        )
        return run_steps(body).splitlines()

    FULL_ORDER = "ORDER=batonctl migrate,clone,status,batonctl install,check,find,prompt,init,accounts"

    def test_everything_runs_in_order_without_a_prompt_and_exits_zero(self) -> None:
        lines = self.flow()
        self.assertIn("CODE=0", lines)
        self.assertIn(self.FULL_ORDER, lines)

    def test_a_failed_check_still_reaches_the_client_and_account_steps_and_exits_one(self) -> None:
        lines = self.flow(check_exit=1)
        self.assertIn("CODE=1", lines)
        self.assertIn(self.FULL_ORDER, lines)

    def test_every_failed_sub_step_prints_why_and_next_even_when_it_only_returned_failed(self) -> None:
        """Steps 1 (the move), 2 (a clone), 4 (batonctl install) and 5 (smoke) report FAILED without throwing: each still explains itself."""
        for name, kwargs in (("move", {"migrate_ok": "$false"}), ("download", {"failed": "@('mcp-jira-sync')"}),
                             ("hub", {"batonctl_ok": "$false"}), ("check", {"check_exit": 1})):
            with self.subTest(step=name):
                text = "\n".join(self.flow(**kwargs))
                self.assertRegex(text, r"Why: ")
                self.assertRegex(text, r"Next: ")
                self.assertIn("..... FAILED", text)

    def test_a_failed_sub_step_shows_the_tail_of_the_program_that_failed(self) -> None:
        text = "\n".join(self.flow(
            check_exit=1,
            extra="function Show-Check { $script:SetupLastTail = @('smoke: mcp-jira-sync  FAIL  boom'); 1 }; ",
        ))
        self.assertIn("smoke: mcp-jira-sync  FAIL  boom", text)

    def test_a_hub_install_that_explained_itself_is_not_explained_a_second_time(self) -> None:
        text = "\n".join(self.flow(
            batonctl_ok="$script:SetupLastTail = @('     Why: Windows did not allow installing Node.js.', '     Next: Ask an administrator.'); $false"
        ))
        self.assertEqual(text.count("Next:"), 0)  # the lines were in batonctl's own output (not printed by the fake); no new Why
        self.assertNotRegex(text, r"Why: The step stopped with an error")

    def test_a_child_that_could_not_be_downloaded_exits_one_but_the_rest_still_runs(self) -> None:
        lines = self.flow(failed="@('mcp-jira-sync')")
        self.assertIn("CODE=1", lines)
        self.assertIn(self.FULL_ORDER, lines)

    def test_a_failed_move_exits_one_but_the_rest_still_runs(self) -> None:
        lines = self.flow(migrate_ok="$false")
        self.assertIn("CODE=1", lines)
        self.assertIn(self.FULL_ORDER, lines)

    def test_manual_items_the_move_printed_make_its_row_a_warning(self) -> None:
        text = "\n".join(self.flow(extra="function Invoke-Batonctl { param($Arguments) $script:order += ('batonctl ' + $Arguments[0]); "
                                          "if ($Arguments[0] -eq 'migrate') { $script:BatonctlWarnings = 1 }; $true }; "))
        self.assertRegex(text, r"\[1/7\] Move from mcp-hub\s+WARN")
        self.assertIn("CODE=0", text)

    def test_children_whose_own_service_does_not_answer_make_step_5_a_warning_and_the_run_still_succeeds(self) -> None:
        text = "\n".join(self.flow(extra=(
            "function Show-Check { $script:CheckLines = @('mcp-server-logs   FAIL  13 tools, logs__x dev=failed', "
            "'batonworks        PASS  hub__status ok, 5/5 children connected'); 1 }; ")))
        self.assertRegex(text, r"\[5/7\] Check the children and the Hub\s+WARN")
        self.assertIn("CODE=0", text)
        self.assertIn("Check the account or the network of the children named in step 5", text)

    def test_a_child_that_does_not_work_keeps_step_5_failed(self) -> None:
        text = "\n".join(self.flow(extra=(
            "function Show-Check { $script:CheckLines = @('mcp-jira-sync     FAIL  not connected: server.connect.failed (TimeoutError)'); "
            "$script:SetupLastTail = $script:CheckLines; 1 }; ")))
        self.assertRegex(text, r"\[5/7\] Check the children and the Hub\s+FAILED")
        self.assertIn("did not pass its check", text)  # the plain Why for a FAIL line, not "The step stopped with an error"
        self.assertIn("CODE=1", text)

    def test_a_pc_that_cannot_run_setup_stops_it_before_any_step(self) -> None:
        lines = self.flow(extra="function Invoke-PcCheck { $false }; ")
        self.assertIn("CODE=1", lines)
        self.assertIn("ORDER=", lines)  # nothing ran
        self.assertIn("Setup stopped before it changed anything", "\n".join(lines))

    def test_a_hub_that_cannot_be_installed_skips_the_steps_that_need_it_and_exits_one(self) -> None:
        lines = self.flow(batonctl_ok="$false")
        self.assertIn("CODE=1", lines)
        self.assertIn("ORDER=batonctl migrate,clone,status,batonctl install,init,accounts", lines)  # no check, no client prompt
        self.assertFalse(any(line.startswith("THROWN") for line in lines))
        self.assertTrue(any("Skipped: the Hub was not installed (step 4)" in line for line in lines))

    def test_warnings_batonctl_printed_make_the_hub_step_a_warning_not_a_failure(self) -> None:
        text = "\n".join(self.flow(batonctl_ok="$script:BatonctlWarnings = 2; $true"))
        self.assertRegex(text, r"\[4/7\] Install and start the Hub\s+WARN")
        self.assertIn("CODE=0", text)

    def test_a_child_that_could_not_be_downloaded_is_named_in_the_to_do_list(self) -> None:
        lines = self.flow(failed="@('mcp-jira-sync')")
        self.assertTrue(any("Run Setup again later to download: mcp-jira-sync." in line for line in lines))

    def test_the_summary_lists_every_step_with_its_status_and_a_numbered_to_do_list(self) -> None:
        text = "\n".join(self.flow(status_app="'WARN'"))
        self.assertRegex(text, r"Summary\s+Status\s+Time")
        self.assertRegex(text, r"\[1/7\] Move from mcp-hub\s+OK\s+\d+s")
        self.assertRegex(text, r"\[2/7\] Download child MCPs\s+OK\s+\d+s")
        self.assertRegex(text, r"\[3/7\] Install the status app\s+WARN\s+\d+s")
        self.assertRegex(text, r"\[4/7\] Install and start the Hub\s+OK")
        self.assertIn("What to do now:", text)
        self.assertIn("Full log: ", text)
        self.assertIn("CODE=0", text)  # a warning never fails Setup

    def test_what_to_do_now_lists_the_files_init_reported_not_a_fixed_table(self) -> None:
        text = "\n".join(self.flow())
        self.assertRegex(text, r"\n\s+1\. Fill config\\private\\projects\.json \(project aliases and log targets\)")
        self.assertRegex(text, r"\n\s+2\. Restart the Hub: powershell -ExecutionPolicy Bypass -File \".*batonctl\.ps1\" restart")
        self.assertNotIn("BITBUCKET_REPOSITORY", text)

    def test_without_a_hub_environment_step_seven_warns_and_asks_for_another_run(self) -> None:
        text = "\n".join(self.flow(extra=(
            "function Invoke-PrivateConfigInit { [pscustomobject]@{ ExitCode = 2; Files = @() } }; "
            "function Show-AccountNextSteps { param($Files) Write-Host ('FILES=' + @($Files).Count) }; ")))
        self.assertRegex(text, r"\[7/7\] Your accounts\s+WARN")
        self.assertIn("no Hub environment yet", text)
        self.assertIn("FILES=0", text)
        self.assertIn("Run Setup again once the Hub is installed", text)
        self.assertIn("CODE=0", text)

    def test_a_failing_step_prints_why_and_next_not_a_stack_trace_and_the_rest_still_runs(self) -> None:
        lines = self.flow(failed="throw 'Windows Package Manager (winget) is not installed. It is needed to install Git.'")
        text = "\n".join(lines)
        self.assertIn("Why: Windows Package Manager (winget) is not installed.", text)
        self.assertIn("Next: Install 'App Installer'", text)
        self.assertRegex(text, r"\[2/7\] Download child MCPs\s+FAILED")
        self.assertNotIn("At line:", text)
        self.assertNotIn("CategoryInfo", text)
        self.assertIn("CODE=1", lines)
        self.assertIn(self.FULL_ORDER, lines)

    def test_a_step_that_throws_outside_a_sub_step_still_reaches_the_summary_and_the_to_do_list(self) -> None:
        """Steps 6 and 7 run no sub-step of their own for 6: an exception there must not end Setup with a stack trace."""
        for name, extra in (
            ("step 6", "function Copy-ClientPrompt { throw 'clipboard exploded' }; "),
            ("step 7", "function Show-AccountNextSteps { throw 'listing exploded' }; "),
        ):
            with self.subTest(step=name):
                lines = self.flow(extra=extra)
                text = "\n".join(lines)
                self.assertNotIn("THROWN", text)
                self.assertNotIn("At line:", text)
                self.assertNotIn("CategoryInfo", text)
                self.assertRegex(text, r"Why: The step stopped with an error")
                self.assertIn("exploded", text)
                self.assertRegex(text, r"\[[67]/7\] [^\n]+\s+FAILED")
                self.assertIn("What to do now:", text)
                self.assertIn("Full log: ", text)
                self.assertIn("Fix the problem shown for step", text)
                self.assertIn("CODE=1", lines)

    def test_a_zip_download_warns_that_updates_need_a_git_clone(self) -> None:
        """FR-019: no .git folder, no update path."""
        zip_copy = Path(self.tmp.name) / "zipcopy"
        zip_copy.mkdir()
        lines = self.flow(extra=f"$repoRoot = '{ps_path(zip_copy)}'; ")
        text = "\n".join(lines)
        self.assertIn("WARNING: This copy of batonworks has no .git folder", text)
        self.assertIn("Hub updates need a Git clone", text)
        self.assertIn("CODE=0", lines)  # a warning, not a failure
        (zip_copy / ".git").mkdir()
        self.assertNotIn("no .git folder", "\n".join(self.flow(extra=f"$repoRoot = '{ps_path(zip_copy)}'; ")))

    def test_the_setup_log_records_the_run_and_stays_out_of_the_checkout(self) -> None:
        self.flow()
        logs = list(Path(self.tmp.name).glob("setup-*.log"))
        self.assertEqual(len(logs), 1)
        text = logs[0].read_text(encoding="utf-8")
        # the context is [<step>/<sub-step>]: the header carries the step, a sub-step line carries both
        self.assertRegex(text, r"INFO \[2/-\] \[2/7\] Download the default child MCPs")
        self.assertRegex(text, r"INFO \[2/Download the missing child MCPs\]   -> Download the missing child MCPs")
        self.assertNotIn("[2/7] [2/7]", text)
        self.assertIn("Full log: ", text)

    def test_what_setup_prints_at_the_end_is_in_the_log_too(self) -> None:
        self.flow()
        text = next(Path(self.tmp.name).glob("setup-*.log")).read_text(encoding="utf-8")
        self.assertIn("Done. The Hub starts by itself at every sign-in.", text)
        self.assertIn("Restart the Hub:", text)


if __name__ == "__main__":
    unittest.main()
