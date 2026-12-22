import asyncio
import json
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, call, patch

from mcp.types import CallToolResult, TextContent

from scripts.smoke import (CHECKS, DURATIONS, NOTES, RULES_MARK, _envelope_ok, _has_organizations, add_declared_checks, _has_project_aliases, _leaf_error, _unsettled_skips, _hub_report,
                           _is_connected, _not_set, _plan_checks, _probe, _report, _source_ready, _stale_client_copies, main)


class SmokeChecksTest(unittest.TestCase):
    def setUp(self) -> None:
        self.check = _has_organizations

    def test_a_child_not_in_checks_is_checked_by_its_declared_check_tool(self) -> None:
        def tool(name, server, kind, required=()):
            meta = {"batonworks/tool": {"server": server, "kind": kind}}
            return SimpleNamespace(name=name, meta=meta, inputSchema={"required": list(required)})

        listed = [tool("new__ping", "new-child", "check"), tool("new__read", "new-child", "read"),
                  tool("new__env_ping", "new-child", "check", ["env"]), tool("jira__extra", "mcp-jira-sync", "check")]
        with patch.dict(CHECKS, clear=False):
            add_declared_checks(listed)
            self.assertEqual(CHECKS["new-child"], (("new__ping", "new__ping", {}, _envelope_ok),))
            self.assertEqual(CHECKS["mcp-jira-sync"][0][1], "jira__check_connection")
        self.assertNotIn("new-child", CHECKS)
        ok = CallToolResult(content=[], _meta={"batonworks/result": {"status": "ok"}})
        self.assertTrue(_envelope_ok(ok))
        self.assertFalse(_envelope_ok(CallToolResult(content=[])))

    def test_a_tool_with_the_snake_case_schema_of_sdk_2_is_read_too(self) -> None:
        meta = {"batonworks/tool": {"server": "new-child", "kind": "check"}}
        listed = [SimpleNamespace(name="new__ping", meta=meta, input_schema={"required": []}),
                  SimpleNamespace(name="new__env_ping", meta=meta, input_schema={"required": ["env"]})]
        with patch.dict(CHECKS, clear=False):
            add_declared_checks(listed)
            self.assertEqual([check[1] for check in CHECKS["new-child"]], ["new__ping"])
        self.assertNotIn("new-child", CHECKS)

    def test_no_ready_children_is_a_valid_hub_startup(self) -> None:
        with patch("scripts.smoke.load_config", return_value=SimpleNamespace(servers={})), patch("builtins.print") as output:
            with self.assertRaises(SystemExit) as result:
                main()
        self.assertEqual(result.exception.code, 0)
        output.assert_called_once()

    def test_logs_check_runs_for_each_openobserve_environment(self) -> None:
        checks = CHECKS["mcp-server-logs"]
        self.assertEqual([label for label, *_ in checks], ["dev", "stg", "prod"])
        self.assertEqual({tool for _, tool, _, _ in checks}, {"logs__list_openobserve_organizations"})
        self.assertEqual([args for _, _, args, _ in checks], [{"env": "dev"}, {"env": "stg"}, {"env": "prod"}])

    def test_probe_calls_the_read_only_check_for_each_environment(self) -> None:
        client = AsyncMock()
        client.__aenter__.return_value = client
        client.list_tools.return_value = SimpleNamespace(tools=[listed_tool("logs__list_openobserve_organizations")])
        client.list_prompts.return_value = SimpleNamespace(prompts=[SimpleNamespace(name="mcp-server-logs")])
        client.call_tool.return_value = CallToolResult(content=[TextContent(type="text", text='{"organizations":[]}')])

        with patch("scripts.smoke.stdio_client", return_value=object()), patch("scripts.smoke.Client", return_value=client):
            connected, calls = asyncio.run(_probe(["mcp-server-logs"]))

        self.assertEqual(connected, {"mcp-server-logs"})
        self.assertEqual(calls["mcp-server-logs"], {"dev": True, "stg": True, "prod": True})
        checks = [args for args in client.call_tool.await_args_list if args.args[0] != "hub__plan"]
        self.assertEqual(checks, [
            call("logs__list_openobserve_organizations", {"env": "dev"}),
            call("logs__list_openobserve_organizations", {"env": "stg"}),
            call("logs__list_openobserve_organizations", {"env": "prod"}),
        ])

    def test_a_check_that_hangs_fails_at_its_timeout_and_the_next_child_still_runs(self) -> None:
        async def call_tool(tool, _args):
            if tool == "jira__check_connection":
                await asyncio.sleep(30)
            return CallToolResult(content=[TextContent(type="text", text='{"connected": true}')])

        client = AsyncMock()
        client.__aenter__.return_value = client
        client.list_tools.return_value = SimpleNamespace(tools=[
            listed_tool("jira__check_connection"), listed_tool("pr__check_bitbucket_connection"),
        ])
        client.list_prompts.return_value = SimpleNamespace(prompts=[
            SimpleNamespace(name="mcp-jira-sync"), SimpleNamespace(name="mcp-pr-companion"),
        ])
        client.call_tool.side_effect = call_tool
        with patch("scripts.smoke.CHECK_TIMEOUT_SECONDS", 0.05), patch("scripts.smoke.stdio_client", return_value=object()), \
             patch("scripts.smoke.Client", return_value=client):
            _, calls = asyncio.run(asyncio.wait_for(_probe(["mcp-jira-sync", "mcp-pr-companion"]), 5))

        self.assertEqual(calls["mcp-jira-sync"], {"default": False})
        self.assertEqual(calls["mcp-pr-companion"], {"bitbucket": True})
        self.assertLess(DURATIONS["mcp-jira-sync"], 5)
        self.assertIn("mcp-pr-companion", DURATIONS)

    def test_probe_skips_environments_without_an_account(self) -> None:
        providers = '{"openobserve_environments":[{"env":"dev","configured":true},{"env":"stg","configured":false}]}'
        client = AsyncMock()
        client.__aenter__.return_value = client
        client.list_tools.return_value = SimpleNamespace(tools=[
            listed_tool("logs__list_log_providers"), listed_tool("logs__list_openobserve_organizations"),
        ])
        client.list_prompts.return_value = SimpleNamespace(prompts=[SimpleNamespace(name="mcp-server-logs")])
        client.call_tool.side_effect = lambda tool, _args: CallToolResult(content=[TextContent(
            type="text", text=providers if tool == "logs__list_log_providers" else '{"organizations":[]}',
        )])

        with patch("scripts.smoke.stdio_client", return_value=object()), patch("scripts.smoke.Client", return_value=client):
            _, calls = asyncio.run(_probe(["mcp-server-logs"]))

        self.assertEqual(calls["mcp-server-logs"], {"dev": True, "stg": None, "prod": True})
        self.assertNotIn(call("logs__list_openobserve_organizations", {"env": "stg"}), client.call_tool.await_args_list)

    def test_report_passes_with_unset_environment_and_warns_when_all_are_unset(self) -> None:
        connected = [{"server": "mcp-server-logs", "event": "server.connected", "tools_count": 12}]
        state, detail = _report("mcp-server-logs", {"mcp-server-logs"}, {"mcp-server-logs": {"dev": True, "stg": None, "prod": True}}, connected)
        self.assertEqual(state, "PASS")
        self.assertIn("dev=ok stg=unset prod=ok", detail)
        state, _ = _report("mcp-server-logs", {"mcp-server-logs"}, {"mcp-server-logs": {"dev": None, "stg": None, "prod": None}}, connected)
        self.assertEqual(state, "WARN")  # no account yet: the user fills it in the child's repository

    def test_logs_check_accepts_organizations_payload(self) -> None:
        result = CallToolResult(content=[TextContent(type="text", text='{"organizations":[]}')])
        self.assertTrue(self.check(result))

    def test_logs_check_rejects_malformed_or_wrong_payload(self) -> None:
        for text in ("not json", '{"organizations":"unexpected"}', "{}"):
            with self.subTest(text=text):
                result = CallToolResult(content=[TextContent(type="text", text=text)])
                self.assertFalse(self.check(result))

    def test_logs_check_rejects_error_result_even_with_valid_payload(self) -> None:
        result = CallToolResult(content=[TextContent(type="text", text='{"organizations":[]}')], isError=True)
        self.assertFalse(self.check(result))

    def test_sqlserver_check_uses_the_read_only_connection_tool(self) -> None:
        self.assertEqual(
            CHECKS["mcp-sqlserver"],
            tuple((env, "sql__check_connection", {"env": env}, _is_connected) for env in ("dev", "stg", "prod")),
        )

    def test_pr_companion_check_uses_the_bitbucket_health_tool(self) -> None:
        self.assertEqual(CHECKS["mcp-pr-companion"], (("bitbucket", "pr__check_bitbucket_connection", {}, _is_connected),))

    def test_pr_companion_check_requires_connected_true(self) -> None:
        ok = CallToolResult(content=[TextContent(type="text", text='{"connected":true}')])
        self.assertTrue(_is_connected(ok))
        for text in ('{"connected":false}', '{"connected":"true"}', "{}", "not json"):
            with self.subTest(text=text):
                self.assertFalse(_is_connected(CallToolResult(content=[TextContent(type="text", text=text)])))
        self.assertFalse(_is_connected(CallToolResult(content=[TextContent(type="text", text='{"connected":true}')], isError=True)))

    def test_source_check_accepts_aliases_but_never_requires_a_registered_root(self) -> None:
        self.assertEqual(CHECKS["mcp-read-source"][0][1], "source__check_connection")
        self.assertTrue(_has_project_aliases(CallToolResult(content=[TextContent(type="text", text='{"configured_projects":[]}')])))
        self.assertTrue(_has_project_aliases(CallToolResult(content=[TextContent(type="text", text='{"configured_projects":["app"]}')])))
        self.assertFalse(_has_project_aliases(CallToolResult(content=[TextContent(type="text", text='{"configured_projects":"root/path"}')])))

    def test_report_shows_status_for_all_environments(self) -> None:
        state, detail = _report(
            "mcp-server-logs",
            {"mcp-server-logs"},
            {"mcp-server-logs": {"dev": True, "stg": True, "prod": True}},
            [{"server": "mcp-server-logs", "event": "server.connected", "tools_count": 12}],
        )
        self.assertEqual(state, "PASS")
        self.assertEqual(detail, "12 tools, logs__list_openobserve_organizations dev=ok stg=ok prod=ok")

    def test_report_fails_when_one_environment_is_unavailable(self) -> None:
        state, detail = _report(
            "mcp-server-logs",
            {"mcp-server-logs"},
            {"mcp-server-logs": {"dev": True, "stg": False, "prod": True}},
            [{"server": "mcp-server-logs", "event": "server.connected", "tools_count": 12}],
        )
        self.assertEqual(state, "FAIL")
        self.assertIn("dev=ok stg=failed prod=ok", detail)


def text_result(text: str, error: bool = False) -> CallToolResult:
    return CallToolResult(content=[TextContent(type="text", text=text)], isError=error)


def listed_tool(name: str) -> SimpleNamespace:
    return SimpleNamespace(name=name, meta=None, inputSchema={})


def fake_client(tool_names: list[str], children: list[str], answers: dict) -> AsyncMock:
    """A Hub client whose tools answer from `answers` (a result, or an exception to raise)."""
    client = AsyncMock()
    client.__aenter__.return_value = client
    client.list_tools.return_value = SimpleNamespace(tools=[listed_tool(name) for name in tool_names])
    client.list_prompts.return_value = SimpleNamespace(prompts=[SimpleNamespace(name=name) for name in children])

    async def call_tool(tool, _args):
        answer = answers[tool]
        if isinstance(answer, Exception):
            raise answer
        return answer

    client.call_tool.side_effect = call_tool
    return client


def probe(client: AsyncMock, children: list[str]):
    with patch("scripts.smoke.stdio_client", return_value=object()), patch("scripts.smoke.Client", return_value=client):
        return asyncio.run(_probe(children))


def verdict(server_id: str, calls: dict) -> str:
    events = [{"server": server_id, "event": "server.connected", "tools_count": 3}]
    return _report(server_id, {server_id}, calls, events)[0]


HUB_OK = text_result('{"connected":1,"children":{}}')


class SmokeWarningTest(unittest.TestCase):
    """An account the user has not filled in is a WARN; any other problem stays a FAIL."""

    def check(self, server_id: str, tool: str, result: CallToolResult) -> str:
        client = fake_client([tool, "hub__status"], [server_id], {tool: result, "hub__status": HUB_OK})
        _, calls = probe(client, [server_id])
        return verdict(server_id, calls)

    def test_jira_without_an_account_warns_but_any_other_failure_fails(self) -> None:
        tool = "jira__check_connection"
        self.assertEqual(self.check("mcp-jira-sync", tool, text_result("❌ Jira credentials are not configured yet.")), "WARN")
        self.assertEqual(self.check("mcp-jira-sync", tool, text_result("❌ Jira rejected the credentials (HTTP 401).")), "FAIL")
        self.assertEqual(self.check("mcp-jira-sync", tool, text_result("✅ Connected to Jira.")), "PASS")

    def test_pr_companion_without_an_account_warns_but_rejected_credentials_fail(self) -> None:
        tool = "pr__check_bitbucket_connection"
        missing = text_result("Error: No Bitbucket credentials: set BITBUCKET_EMAIL and BITBUCKET_API_TOKEN.", error=True)
        self.assertEqual(self.check("mcp-pr-companion", tool, missing), "WARN")
        rejected = text_result("Error: Bitbucket rejected the credentials (HTTP 401).", error=True)
        self.assertEqual(self.check("mcp-pr-companion", tool, rejected), "FAIL")
        self.assertEqual(self.check("mcp-pr-companion", tool, text_result('{"connected":true}')), "PASS")

    def test_sqlserver_without_an_account_warns_but_any_other_failure_fails(self) -> None:
        tool = "sql__check_connection"
        missing = text_result('{"success":false,"connected":false,"error_message":"SQL Server is not configured: '
                              'server is required."}', error=True)
        self.assertEqual(self.check("mcp-sqlserver", tool, missing), "WARN")
        login = text_result('{"success":false,"connected":false,"error_message":"Login failed."}', error=True)
        self.assertEqual(self.check("mcp-sqlserver", tool, login), "FAIL")
        self.assertEqual(self.check("mcp-sqlserver", tool, text_result("not json")), "FAIL")
        self.assertEqual(self.check("mcp-sqlserver", tool, text_result('{"connected":true}', error=True)), "FAIL")
        self.assertEqual(self.check("mcp-sqlserver", tool, text_result('{"success":true,"connected":true}')), "PASS")

    def test_source_reader_warns_until_a_project_folder_is_registered(self) -> None:
        tool = "source__check_connection"
        self.assertEqual(self.check("mcp-read-source", tool, text_result('{"configured_projects":[]}')), "WARN")
        self.assertEqual(self.check("mcp-read-source", tool, text_result('{"configured_projects":["app"]}')), "PASS")
        self.assertEqual(self.check("mcp-read-source", tool, text_result("not json")), "FAIL")

    def test_source_reader_warns_when_a_hub_project_has_no_branch_for_an_allowed_env(self) -> None:
        """Spec 019 FR-003: the note names the project and the environments, never a path, url or branch."""
        def reply(environments: dict) -> CallToolResult:
            return text_result(json.dumps({"configured_projects": ["be", "local"], "environments": environments}))

        with patch("scripts.smoke._hub_projects", return_value={"be": ("dev", "stg", "prod"), "unknown": ("dev",)}), \
                patch.dict(NOTES, clear=True):
            self.assertIsNone(_source_ready(reply({})))
            self.assertEqual(NOTES["mcp-read-source"], "be has no branch for dev,stg,prod")
            NOTES.clear()
            self.assertIsNone(_source_ready(reply({"be": {"default": "dev", "branches": {"dev": "develop-x"}}})))
            self.assertEqual(NOTES["mcp-read-source"], "be has no branch for stg,prod")
            self.assertNotIn("develop-x", NOTES["mcp-read-source"])
            NOTES.clear()
            branches = {"dev": "develop-x", "stg": "release/stg-x", "prod": "main-x"}
            self.assertTrue(_source_ready(reply({"be": {"default": "dev", "branches": branches}})))
            self.assertNotIn("mcp-read-source", NOTES)
            self.assertFalse(_source_ready(text_result('{"configured_projects":"root/path"}')))
            self.assertEqual(self.check("mcp-read-source", "source__check_connection", reply({})), "WARN")
            state, detail = _report("mcp-read-source", {"mcp-read-source"}, {"mcp-read-source": {"projects": None}}, [])
            self.assertEqual(state, "WARN")
            self.assertIn("be has no branch for", detail)

    def test_not_set_detection_is_limited_to_the_documented_markers(self) -> None:
        self.assertTrue(_not_set(text_result("Jira credentials are NOT CONFIGURED")))
        self.assertFalse(_not_set(text_result("Bitbucket is unreachable")))
        self.assertFalse(_not_set(text_result('{"configured_projects":["app"]}')))

    def test_a_child_that_raises_fails_alone_and_the_others_are_still_checked(self) -> None:
        children = ["mcp-jira-sync", "mcp-read-source"]
        client = fake_client(
            ["jira__check_connection", "source__check_connection", "hub__status"], children,
            {"jira__check_connection": RuntimeError("boom"),
             "source__check_connection": text_result('{"configured_projects":["app"]}'), "hub__status": HUB_OK},
        )
        _, calls = probe(client, children)
        self.assertEqual(calls["mcp-jira-sync"], {"default": False})
        self.assertEqual(calls["mcp-read-source"], {"projects": True})
        self.assertEqual(verdict("mcp-jira-sync", calls), "FAIL")
        self.assertEqual(verdict("mcp-read-source", calls), "PASS")


class StartupSkipsTest(unittest.TestCase):
    """The Hub registers its first routes at start; a child accepted a moment later was only briefly `protocol pending`."""

    SKIP = {"server": "child", "event": "route.skipped", "tool": "child__read", "reason": "protocol pending"}
    ACCEPTED = {"server_id": "child", "event": "child.protocol.accepted"}
    CONNECTED = {"server": "child", "event": "server.connected", "tools_count": 3}

    def report(self, events: list[dict]) -> tuple[str, str]:
        return _report("child", {"child"}, {"child": {}}, events)

    def test_a_pending_skip_followed_by_acceptance_is_not_a_failure(self) -> None:
        events = [self.CONNECTED, self.SKIP, self.ACCEPTED]
        self.assertEqual(_unsettled_skips("child", [self.SKIP], events), [])
        self.assertNotIn("tool not found", self.report(events)[1])

    def test_a_pending_skip_without_acceptance_still_fails(self) -> None:
        events = [self.CONNECTED, self.SKIP]
        self.assertEqual(_unsettled_skips("child", [self.SKIP], events), ["child__read"])
        self.assertEqual(self.report(events)[0], "FAIL")
        self.assertIn("tool not found: child__read", self.report(events)[1])

    def test_a_skip_for_another_reason_fails_even_when_the_child_was_accepted(self) -> None:
        skip = {**self.SKIP, "reason": "not described by the child's manifest"}
        self.assertEqual(_unsettled_skips("child", [skip], [self.CONNECTED, skip, self.ACCEPTED]), ["child__read"])

    def test_an_exception_group_is_reduced_to_its_innermost_error(self) -> None:
        inner = AttributeError("no attribute 'x'")
        group = ExceptionGroup("outer", [ExceptionGroup("inner", [inner])])
        self.assertIs(_leaf_error(group), inner)
        self.assertIs(_leaf_error(inner), inner)


class SmokeHubTest(unittest.TestCase):
    def test_the_hub_passes_when_hub_status_answers_and_fails_when_it_does_not(self) -> None:
        _, calls = probe(fake_client(["hub__status"], [], {"hub__status": HUB_OK}), [])
        self.assertEqual(_hub_report(set(), calls, ["mcp-jira-sync"]), ("PASS", "hub__status ok, 0/1 children connected"))
        for tools, answers in ((["hub__status"], {"hub__status": text_result("{}")}),
                               (["hub__status"], {"hub__status": RuntimeError("down")}), ([], {})):
            with self.subTest(tools=tools):
                _, calls = probe(fake_client(tools, [], answers), [])
                self.assertEqual(_hub_report(set(), calls, [])[0], "FAIL")
        self.assertEqual(_hub_report(set(), {}, [])[0], "FAIL")  # the Hub exited before answering


class SmokeMainTest(unittest.TestCase):
    def run_main(self, calls: dict, connected: set[str]) -> tuple[int, list[str]]:
        servers = {name: None for name in ("mcp-jira-sync", "mcp-read-source")}
        events = [{"server": name, "event": "server.connected", "tools_count": 3} for name in servers]
        with patch("scripts.smoke.load_config", return_value=SimpleNamespace(servers=servers)), \
             patch("scripts.smoke._probe", new=AsyncMock(return_value=(connected, calls))), \
             patch("scripts.smoke._events_since", return_value=events), \
             patch("scripts.smoke._stale_client_copies", return_value=[".codex/AGENTS.md"]), patch("builtins.print") as output:
            with self.assertRaises(SystemExit) as result:
                main()
        return result.exception.code, [str(item.args[0]) for item in output.call_args_list]

    def test_each_child_line_shows_its_duration(self) -> None:
        calls = {"mcp-jira-sync": {"default": True}, "mcp-read-source": {"projects": True}, "batonworks": {"status": True}}
        with patch.dict("scripts.smoke.DURATIONS", {"mcp-jira-sync": 1.25}, clear=True):
            _, lines = self.run_main(calls, {"mcp-jira-sync", "mcp-read-source"})
        self.assertRegex(lines[0], r"mcp-jira-sync\s+PASS .*\(1\.2 s\)$")
        self.assertNotRegex(lines[1], r" s\)$")

    def test_a_stale_client_copy_warns_without_failing(self) -> None:
        calls = {"mcp-jira-sync": {"default": True}, "mcp-read-source": {"projects": True}, "batonworks": {"status": True}}
        code, lines = self.run_main(calls, {"mcp-jira-sync", "mcp-read-source"})
        self.assertEqual(code, 0)
        self.assertIn("WARN client copy ~/.codex/AGENTS.md is older than this repo", lines[-1])

    def test_warnings_do_not_fail_the_run_and_point_to_the_child_repository(self) -> None:
        calls = {"mcp-jira-sync": {"default": None}, "mcp-read-source": {"projects": True}, "batonworks": {"status": True}}
        code, lines = self.run_main(calls, {"mcp-jira-sync", "mcp-read-source"})
        self.assertEqual(code, 0)
        self.assertRegex(lines[0], r"mcp-jira-sync\s+WARN")
        self.assertRegex(lines[2], r"batonworks\s+PASS")  # the Hub is reported after the children
        self.assertIn("WARN mcp-jira-sync: fill in its account or project folders in ../mcp-jira-sync", "\n".join(lines))

    def test_one_failure_fails_the_run_after_every_child_was_reported(self) -> None:
        calls = {"mcp-jira-sync": {"default": False}, "mcp-read-source": {"projects": True}, "batonworks": {"status": True}}
        code, lines = self.run_main(calls, {"mcp-jira-sync", "mcp-read-source"})
        self.assertEqual(code, 1)
        self.assertRegex(lines[0], r"mcp-jira-sync\s+FAIL")
        self.assertRegex(lines[1], r"mcp-read-source\s+PASS")
        self.assertRegex(lines[2], r"batonworks\s+PASS")

    def test_a_probe_that_raises_prints_its_cause_and_fails_every_line(self) -> None:
        servers = {"mcp-jira-sync": None}
        error = ExceptionGroup("tasks", [AttributeError("'Tool' object has no attribute 'x'")])
        with patch("scripts.smoke.load_config", return_value=SimpleNamespace(servers=servers)), \
             patch("scripts.smoke._probe", new=AsyncMock(side_effect=error)), \
             patch("scripts.smoke._events_since", return_value=[]), \
             patch("scripts.smoke._stale_client_copies", return_value=[]), patch("builtins.print") as output:
            with self.assertRaises(SystemExit) as result:
                main()
        lines = [str(item.args[0]) for item in output.call_args_list]
        self.assertEqual(result.exception.code, 1)
        self.assertIn("WARN the Hub probe failed: AttributeError: 'Tool' object has no attribute 'x'", lines[0])

    def test_a_hub_that_exited_fails_every_line(self) -> None:
        code, lines = self.run_main({}, set())
        self.assertEqual(code, 1)
        self.assertEqual([line.split()[1] for line in lines[:3]], ["FAIL", "FAIL", "FAIL"])


class PlanChecksTest(unittest.TestCase):
    def test_the_session_question_is_answered_auto_then_no_playbook_is_confirmed(self) -> None:
        def text(value: str) -> CallToolResult:
            return CallToolResult(content=[TextContent(type="text", text=value)])

        client = AsyncMock()
        client.call_tool.side_effect = [
            text("ask one question ... confirm_mode ...\nconfirm_token: mode1."),
            text("Choices: ...\nconfirm_token: pb1."),
            text('Plan accepted. Pass hub_plan_id="plan-1" with every call'),
        ]
        self.assertEqual(asyncio.run(_plan_checks(client, ["mcp-jira-sync"])), {"hub_plan_id": "plan-1"})
        second, third = client.call_tool.call_args_list[1].args[1], client.call_tool.call_args_list[2].args[1]
        self.assertEqual((second["confirm_mode"], second["confirm_token"]), ("auto", "mode1"))
        self.assertNotIn("confirm_mode", third)
        self.assertEqual(third["confirm_token"], "pb1")


class StaleClientCopiesTest(unittest.TestCase):
    def setUp(self) -> None:
        self.dir = tempfile.TemporaryDirectory()
        self.addCleanup(self.dir.cleanup)
        self.repo, self.home = Path(self.dir.name, "repo"), Path(self.dir.name, "home")
        self.write(self.repo / "docs/client-rules.md", f"{RULES_MARK}\n\nVersion: 2026-12-14.2.\n")
        self.write(self.repo / "docs/clients/templates/batonworks/SKILL.md", "new skill\n")
        self.write(self.repo / "docs/clients/templates/batonworks.toml", "new command\n")

    @staticmethod
    def write(path: Path, text: str) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")

    def test_no_installed_copy_is_not_stale(self) -> None:
        self.assertEqual(_stale_client_copies(self.home, self.repo), [])

    def test_current_copies_pass(self) -> None:
        self.write(self.home / ".claude/skills/batonworks/SKILL.md", "new skill\n")
        self.write(self.home / ".codex/AGENTS.md", f"other notes\n{RULES_MARK}\n\nVersion: 2026-12-14.2.\n")
        self.write(self.home / ".gemini/config/rules/batonworks.md", f"---\ntrigger: always_on\n---\n\n{RULES_MARK}\nVersion: 2026-12-14.2.\n")
        self.assertEqual(_stale_client_copies(self.home, self.repo), [])

    def test_an_old_skill_or_rule_version_is_stale(self) -> None:
        self.write(self.home / ".agents/skills/batonworks/SKILL.md", "old skill\n")
        self.write(self.home / ".codex/AGENTS.md", f"{RULES_MARK}\n\nVersion: 2026-12-07.2.\n")
        self.assertEqual(_stale_client_copies(self.home, self.repo), [".agents/skills/batonworks/SKILL.md", ".codex/AGENTS.md"])

    def test_a_codex_file_without_batonworks_rules_is_left_alone(self) -> None:
        self.write(self.home / ".codex/AGENTS.md", "only other tools\n")
        self.assertEqual(_stale_client_copies(self.home, self.repo), [])


if __name__ == "__main__":
    unittest.main()
