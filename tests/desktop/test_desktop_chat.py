"""The Chat page without its window: which agents are found, what they are started with, their streams, and the history."""
from __future__ import annotations

import io
import json
import os
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from types import SimpleNamespace

from batonworks.desktop import chat_agents, chat_runner, chat_store, win32
from batonworks.desktop.chat_agents import ANTIGRAVITY, CLAUDE, CODEX, ChatAgent, Limit, Model
from batonworks.desktop.chat_runner import Event, Turn, TurnProcess, Usage

ROOT = Path("hub")
LIMIT_SECONDS = 20


def agent(agent_id: str, profile: str = "default") -> ChatAgent:
    return ChatAgent(agent_id, agent_id.title(), Path(f"{agent_id}.exe"), profile, Path(f".{agent_id}-{profile}"))


def feed(agent_id: str, *lines: dict, used: Usage = Usage()) -> list[tuple]:  # noqa: B008
    parser = chat_runner.PARSERS[agent_id](used)
    return [(event.kind, event.value) for line in lines for event in chat_runner._events(parser, json.dumps(line))]


class AgentsTest(unittest.TestCase):
    def setUp(self) -> None:
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.home = Path(folder.name)

    def file(self, path: str) -> Path:
        target = self.home / path
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text("", encoding="utf-8")
        return target

    def test_the_newest_extension_wins_and_each_profile_is_a_choice(self) -> None:
        self.file(".vscode/extensions/anthropic.claude-code-2.1.99-win32-x64/resources/native-binary/claude.exe")
        newest = self.file(".vscode/extensions/anthropic.claude-code-2.1.358-win32-x64/resources/native-binary/claude.exe")
        self.file(".vscode/extensions/openai.chatgpt-26.1-win32-x64/bin/windows-x86_64/codex.exe")  # not signed in
        self.file(".claude/.credentials.json")
        self.file(".claude-acc2/.credentials.json")
        found = chat_agents.available(self.home, lambda name: "tools/agy.exe" if name == "agy" else None)
        self.assertEqual([item.key for item in found], ["claude:default", "claude:acc2", "antigravity:default"])
        self.assertEqual(found[0].program, newest)

    @unittest.skipUnless(os.name == "nt", "shims are a Windows matter")
    def test_a_cmd_shim_is_not_a_program(self) -> None:
        self.assertIsNone(chat_agents.find_program(CLAUDE, self.home, lambda _name: "npm/claude.cmd"))
        self.assertEqual(chat_agents.find_program(CLAUDE, self.home, lambda _name: "bin/claude.EXE"), Path("bin/claude.EXE"))

    def test_the_environment_names_the_profile_and_holds_no_api_key(self) -> None:
        base = {"PATH": "x", "ANTHROPIC_API_KEY": "k", "CLAUDE_CONFIG_DIR": "elsewhere"}
        self.assertEqual(agent(CLAUDE).environment(base), {"PATH": "x"})
        self.assertEqual(agent(CLAUDE, "acc2").environment(base), {"PATH": "x", "CLAUDE_CONFIG_DIR": ".claude-acc2"})

    def test_models_of_each_agent(self) -> None:
        self.assertEqual(chat_agents.read_models(agent(CLAUDE))[0].id_for("low"), "sonnet")
        codex = {"models": [
            {"slug": "b", "visibility": "list", "priority": 2, "supported_reasoning_levels": [{"effort": "low"}]},
            {"slug": "hidden", "visibility": "hide"}, {"slug": "a", "display_name": "A", "visibility": "list", "priority": 1}]}
        self.assertEqual(chat_agents.codex_models(json.dumps(codex)), (Model("a", "A"), Model("b", "b", ("low",))))
        answers = {"models": "Fetching...\ng-x-high\tG X (High)\ng-x-low\tG X (Low)\norch\tOrchestrator (X)\n",
                   "mcp": "NAME TYPE STATUS COMMAND/URL\nbatonworks stdio enabled run\n"}
        def run(argv, **_):
            return SimpleNamespace(returncode=0, stdout=answers[argv[1]])

        models = chat_agents.read_models(agent(ANTIGRAVITY), run)
        self.assertEqual(models, (Model("g-x", "G X", ("low", "high"), True), Model("orch", "Orchestrator (X)")))
        self.assertEqual(models[0].id_for("high"), "g-x-high")
        self.assertEqual(chat_agents.other_servers(agent(ANTIGRAVITY), run), ("batonworks",))
        self.assertEqual(chat_agents.other_servers(agent(CLAUDE), run), ())

    def test_a_program_that_fails_or_hangs_is_an_os_error(self) -> None:
        def hangs(argv: list[str], **_: object) -> None:
            raise subprocess.TimeoutExpired(argv, 1)

        for run in (hangs, lambda *_a, **_k: SimpleNamespace(returncode=1, stdout="")):
            with self.assertRaises(OSError):
                chat_agents.read_models(agent(CODEX), run)

    def test_limits_of_each_agent(self) -> None:
        info = {"unifiedWindows": {"five_hour": {"utilization": 0.28, "resetsAt": 5}, "seven_day": {"utilization": 0.11}}}
        self.assertEqual(chat_agents.claude_limits(info), (Limit(300, 0.28, 5), Limit(10080, 0.11)))
        self.assertEqual(chat_agents.claude_limits({}), ())
        self.assertEqual(chat_agents.read_limits(agent(CLAUDE), "Sonnet"), ())
        groups = [{"description": "G X, G Y", "buckets": [{"window": "5h", "remaining_fraction": 0.75, "reset_time": "2026-12-28T06:00:00Z"}]},
                  {"description": "Other", "buckets": [{"window": "weekly", "remaining_fraction": 1}]}]
        usage = json.dumps({"command": {"data": {"groups": groups}}})
        run = lambda *_a, **_k: SimpleNamespace(returncode=0, stdout=usage)  # noqa: E731
        self.assertEqual(chat_agents.read_limits(agent(ANTIGRAVITY), "G Y", run), (Limit(300, 0.25, 1798437600.0),))
        self.assertEqual(chat_agents.read_limits(agent(ANTIGRAVITY), "Unknown", run), ())

    def test_the_codex_limits_come_from_its_app_server(self) -> None:
        limits = {"primary": {"usedPercent": 40, "windowDurationMins": 300, "resetsAt": 9}, "secondary": None}
        lines = [{"id": 1, "result": {}}, {"method": "note"}, {"id": 2, "result": {"rateLimits": limits}}]
        code = f"import sys\nfor _ in range(3): sys.stdin.readline()\nprint({chr(10).join(map(json.dumps, lines))!r}, flush=True)\nsys.stdin.read()"
        start = lambda _argv, **kwargs: subprocess.Popen([sys.executable, "-c", code], **kwargs)  # noqa: E731
        self.assertEqual(chat_agents.read_limits(agent(CODEX), "", start=start), (Limit(300, 0.4, 9),))


class CommandTest(unittest.TestCase):
    def build(self, agent_id: str, **values: object) -> tuple[list[str], str]:
        return chat_runner.command(agent(agent_id), Turn(**{"prompt": "SECRET question", "model": "m", "effort": "low", **values}), ROOT)

    def test_the_question_is_only_on_stdin_and_the_bridge_names_the_chat(self) -> None:
        for agent_id in (CLAUDE, CODEX):
            argv, stdin = self.build(agent_id)
            self.assertNotIn("SECRET", " ".join(argv))
            self.assertEqual(stdin, "SECRET question")
            self.assertIn(chat_runner.CLIENT_NAME, " ".join(argv))
        argv, stdin = self.build(ANTIGRAVITY)
        self.assertNotIn("SECRET", " ".join(argv))
        self.assertEqual(json.loads(stdin)["message"]["content"], "SECRET question")

    def test_the_agents_own_tools_are_off(self) -> None:
        claude, _ = self.build(CLAUDE)
        self.assertEqual(claude[claude.index("--tools") + 1], "")
        self.assertIn("--strict-mcp-config", claude)
        codex, _ = self.build(CODEX)
        self.assertIn('sandbox_mode="read-only"', codex)
        self.assertIn("--ignore-user-config", codex)
        self.assertEqual(codex[codex.index("shell_tool") - 1], "--disable")
        self.assertNotIn("code_mode_host", codex)  # without it Codex runs no MCP tool
        antigravity, _ = self.build(ANTIGRAVITY, other_servers=("batonworks", "batonworks-chat", "mail"))
        rules = json.loads(antigravity[antigravity.index("--settings") + 1])["permissions"]
        self.assertEqual(rules["allow"], ["mcp(batonworks-chat/*)"])
        self.assertLessEqual({"command(*)", "write_file(*)", "mcp(batonworks/*)", "mcp(mail/*)"}, set(rules["deny"]))
        self.assertNotIn("mcp(batonworks-chat/*)", rules["deny"])

    def test_a_second_turn_continues_the_session(self) -> None:
        claude, _ = self.build(CLAUDE, session_id="s1")
        self.assertEqual(claude[claude.index("--resume") + 1], "s1")
        codex, _ = self.build(CODEX, session_id="s1")
        self.assertEqual((codex[1:3], codex[-2:]), (["exec", "resume"], ["s1", "-"]))
        antigravity, _ = self.build(ANTIGRAVITY, session_id="s1")
        self.assertEqual(antigravity[antigravity.index("--conversation") + 1], "s1")

    def test_only_antigravity_gets_files_in_its_folder(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            self.assertEqual(list(chat_runner.prepare_folder(agent(CLAUDE), Path(tmp), ROOT).iterdir()), [])
            folder = chat_runner.prepare_folder(agent(ANTIGRAVITY), Path(tmp), ROOT)
            servers = json.loads((folder / ".agents" / "mcp_config.json").read_text(encoding="utf-8"))["mcpServers"]
            self.assertEqual(servers["batonworks-chat"]["args"][-1], chat_runner.CLIENT_NAME)


class StreamTest(unittest.TestCase):
    def test_claude(self) -> None:
        def delta(message: str, text: str) -> dict:
            return {"type": "stream_event", "api_message_id": message, "event": {"index": 0, "delta": {"type": "text_delta", "text": text}}}

        call = {"type": "tool_use", "name": "mcp__batonworks__sql__describe_table", "input": {"env": "dev", "table": "Orders"}}
        events = feed(
            CLAUDE, {"type": "system", "subtype": "init", "session_id": "s"}, delta("a", "Let"), delta("a", " me"),
            {"type": "assistant", "message": {"content": [{"type": "text", "text": "Let me"}, call]}}, delta("b", "42"),
            {"type": "rate_limit_event", "rate_limit_info": {"unifiedWindows": {"five_hour": {"utilization": 0.5}}}},
            {"type": "result", "is_error": False, "result": "42",
             "usage": {"input_tokens": 1, "cache_creation_input_tokens": 2, "cache_read_input_tokens": 3, "output_tokens": 4}})
        self.assertEqual(events, [
            ("session", "s"), ("text", "Let"), ("text", " me"), ("tool", "sql__describe_table (dev)"), ("text", "\n\n42"),
            ("limits", (Limit(300, 0.5),)), ("usage", Usage(6, 4))])
        self.assertEqual(feed(CLAUDE, {"is_error": True, "result": "Not signed in", "usage": {}})[-1], ("error", "Not signed in"))

    def test_codex_counts_only_this_turn(self) -> None:
        call = {"id": "i", "type": "mcp_tool_call", "tool": "hub__batch",
                "arguments": {"calls": [{"tool": "logs__query_logs", "arguments": {"env": "dev"}}, {"tool": "jira__read_ticket"}]}}
        done = {"type": "turn.completed", "usage": {"input_tokens": 100, "output_tokens": 10}}
        events = feed(
            CODEX, {"type": "thread.started", "thread_id": "t"}, {"type": "item.started", "item": call},
            {"type": "item.completed", "item": call}, {"type": "item.completed", "item": {"type": "error", "message": "deprecated"}},
            {"type": "item.completed", "item": {"id": "m", "type": "agent_message", "text": "42"}}, done, used=Usage(60, 4))
        self.assertEqual(events, [("session", "t"), ("tool", "hub__batch: logs__query_logs (dev), jira__read_ticket"),
                                  ("text", "42"), ("usage", Usage(40, 6))])
        self.assertEqual(feed(CODEX, done, used=Usage(500, 5)), [("usage", Usage(100, 10))])
        self.assertEqual(feed(CODEX, {"type": "turn.failed", "error": {"message": "limit"}}), [("error", "limit")])

    def test_antigravity(self) -> None:
        def step(index: int, **values: object) -> dict:
            return {"event": "step_update", "step_update": {"step_index": index, **values}}

        tool = {"step_type": "tool", "tool_name": "call_mcp_tool",
                "tool_info": {"parameters": {"ToolName": "sql__describe_table", "Arguments": {"env": "stg"}}}}
        events = feed(
            ANTIGRAVITY, {"event": "init", "conversation_id": "c"},
            step(1, state="DONE", step_type="agent_response", usage={"input_tokens": 5, "output_tokens": 1}),
            step(2, state="ACTIVE", **tool), step(2, state="DONE", **tool),
            step(3, state="ACTIVE", text_delta="4"), step(3, state="DONE", text_delta="2", usage={"input_tokens": 2, "cache_read_tokens": 3, "output_tokens": 1}),
            {"event": "result", "result": {"status": "SUCCESS", "usage": {"input_tokens": 999}}})
        self.assertEqual(events, [("session", "c"), ("tool", "sql__describe_table (stg)"), ("text", "4"), ("text", "2"), ("usage", Usage(10, 2))])
        failed = feed(ANTIGRAVITY, {"event": "result", "result": {"status": "ERROR", "error": "bad model"}})
        self.assertEqual(failed[-1], ("error", "bad model"))

    def test_an_unknown_or_changed_line_is_ignored(self) -> None:
        for agent_id, parser in chat_runner.PARSERS.items():
            for line in ("not json", "[1]", '{"type": "new"}', '{"type": "stream_event"}', '{"type": "turn.completed"}', '{"event": "step_update"}'):
                with self.subTest(agent=agent_id, line=line):
                    self.assertEqual(chat_runner._events(parser(), line), [])


class ProcessTest(unittest.TestCase):
    def run_code(self, turn: TurnProcess, code: str, stdin: str = "") -> tuple[int, list[Event]]:
        events: list[Event] = []
        result: list[int] = []
        worker = threading.Thread(target=lambda: result.append(turn.run(
            [sys.executable, "-c", code], stdin, Path.cwd(), dict(os.environ), chat_runner.CodexParser(), events.append)), daemon=True)
        worker.start()
        worker.join(LIMIT_SECONDS)
        self.assertFalse(worker.is_alive(), "the turn did not end")
        return result[0], events

    def test_the_question_reaches_the_program_and_its_answer_comes_back(self) -> None:
        code = ("import json, sys; sys.stdin.reconfigure(encoding='utf-8'); "
                "print(json.dumps({'type': 'item.completed', 'item': {'id': 1, 'type': 'agent_message', 'text': sys.stdin.read()}})); sys.exit(3)")
        question = "caf\u00e9 \u1ed9?"  # outside every Windows code page used here
        self.assertEqual(self.run_code(TurnProcess(), code, question), (3, [Event("text", question)]))

    def test_stop_ends_the_program_and_what_it_started(self) -> None:
        turn = TurnProcess()
        code = ("import json, subprocess, sys, time; subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(60)']); "
                "print(json.dumps({'type': 'thread.started', 'thread_id': 't'}), flush=True); time.sleep(60)")
        threading.Timer(1.0, turn.stop).start()
        started = time.monotonic()
        self.run_code(turn, code)  # its child holds the output pipe, so this returns only when both have ended
        self.assertLess(time.monotonic() - started, LIMIT_SECONDS)
        self.assertTrue(turn.stopped)

    def test_a_silent_program_is_ended(self) -> None:
        turn = TurnProcess(idle_seconds=0.5)
        self.run_code(turn, "import time; time.sleep(60)")
        self.assertTrue(turn.timed_out)

    def test_a_turn_stopped_before_it_started_never_starts(self) -> None:
        turn = TurnProcess(start=lambda *_a, **_k: self.fail("started"))
        turn.stop()
        self.assertEqual(turn.run([], "", Path("."), {}, chat_runner.CodexParser(), lambda _event: None), 0)

    def test_a_program_that_ends_before_it_reads_is_not_an_error_of_the_app(self) -> None:
        class ClosedPipe(io.StringIO):
            def write(self, _text: str) -> int:
                raise BrokenPipeError

        process = SimpleNamespace(stdin=ClosedPipe(), stdout=io.StringIO(), wait=lambda: 1)
        turn = TurnProcess(start=lambda *_a, **_k: process)
        self.assertEqual(turn.run([], "q", Path("."), {}, chat_runner.CodexParser(), lambda _event: None), 1)


class StoreTest(unittest.TestCase):
    def setUp(self) -> None:
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.folder = Path(folder.name) / "chats"

    def conversation(self, text: str, updated: float) -> chat_store.Conversation:
        return chat_store.Conversation("claude:default", updated=updated, messages=[chat_store.Message("user", text)])

    def store(self) -> chat_store.ChatStore:
        return chat_store.ChatStore(self.folder, lambda data: data[::-1], lambda data: data[::-1])

    def test_conversations_come_back_newest_first_and_can_be_deleted(self) -> None:
        store = self.store()
        old, new = self.conversation("old", 1), self.conversation("new\n question " + "x" * 80, 2)
        for conversation in (old, new):
            store.save(conversation)
        self.assertEqual(store.load_all(), [new, old])
        self.assertEqual((len(new.title), new.title[:12]), (chat_store.TITLE_CHARS, "new question"))
        store.delete(new.id)
        self.assertEqual(store.load_all(), [old])
        store.clear()
        self.assertEqual(self.store().load_all(), [])

    def test_a_damaged_file_is_skipped_and_kept(self) -> None:
        self.folder.mkdir()
        damaged = self.folder / f"x{chat_store.SUFFIX}"
        damaged.write_bytes(b"?")
        self.assertEqual(self.store().load_all(), [])
        self.assertTrue(damaged.exists())

    def test_nothing_is_written_when_it_cannot_be_encrypted(self) -> None:
        def refuse(_data: bytes) -> bytes:
            raise OSError("no DPAPI")

        with self.assertRaises(OSError):
            chat_store.ChatStore(self.folder, refuse).save(self.conversation("q", 1))
        self.assertFalse(self.folder.exists())

    @unittest.skipUnless(os.name == "nt", "DPAPI is Windows only")
    def test_windows_encrypts_the_file(self) -> None:
        store = chat_store.ChatStore(self.folder)
        conversation = self.conversation("a secret question", 1)
        store.save(conversation)
        self.assertNotIn(b"secret", next(self.folder.iterdir()).read_bytes())
        self.assertEqual(store.load_all(), [conversation])
        with self.assertRaises(OSError):
            win32.unprotect_data(b"not encrypted")


if __name__ == "__main__":
    unittest.main()
