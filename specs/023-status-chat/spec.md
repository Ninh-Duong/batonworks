# Feature Specification: Chat page in batonworks Status

**Feature Branch**: `feat/023-status-chat` (spec folder `023-status-chat`)
**Created**: `2026-12-28`
**Status**: `Implemented`
**Author**: Claude (agent), for the batonworks maintainer
**Input**: Maintainer request of 2026-12-28: a small question-and-answer page for AI agents inside batonworks, using the local sign-in of Claude Code, Antigravity and Codex, with a choice of model and effort and the agent's usage, so a quick question ("how many columns does this table have on dev?") does not need an IDE. It may grow into an IDE later.

## 1. Problem

Every question about the Hub's data needs VS Code or Antigravity open first. The status app is already running and knows the Hub, but it cannot ask anything.

## Clarifications

### Session 2026-12-28

- Q: Where? → A: A Chat page in batonworks Status, plus a system-wide hotkey.
- Q: What may the agent do? → A: Read through the Hub freely; write through the Hub only after the user approved that exact call. No shell and no file edits.
- Q: The Hub's once-per-session question? → A: Always `auto`, with a switch on the page.
- Q: History? → A: Kept on this PC, encrypted, with delete.

## 2. Requirements

- **FR-001** The page runs the official CLI of the chosen agent (Claude Code, Codex, Antigravity) headless, one process per turn, with that CLI's own sign-in. The app never opens a sign-in file. The prompt goes in on stdin.
- **FR-002** Each agent reaches the Hub as the client `batonworks Chat`. Its shell, file, browser and web tools and its other MCP servers are off or denied. An agent that cannot be held to this is not offered.
- **FR-003** The user picks agent and profile, model and effort. A conversation keeps its agent and profile; model and effort may change each turn. A conversation continues with the CLI's own session ID.
- **FR-004** The answer streams in; each tool call shows as one line. Stop ends the CLI and everything it started. A CLI that is missing, fails or hangs shows one plain sentence.
- **FR-005** The page shows the tokens of the turn and the agent's limits (percent used and reset time) as the agent reports them. What an agent does not report is shown as not reported, never estimated.
- **FR-006** The Hub refuses a call of a tool that may write when the client is `batonworks Chat`, until the user approves it in the app. An approval covers the exact tool and arguments, once, for `policy.writeApprovalSeconds`. Only the admin token can approve. A new question ends every older request and approval. The Hub's own one-time sync of a never-synced Jira ticket inside a read (it was there before, and writes only the local cache) is not asked for. The plan and access switches still apply.
- **FR-007** The plan mode (`auto` or `plan`) the user set on the page answers the Hub's session question for this client.
- **FR-008** Conversations are stored encrypted for the Windows user (DPAPI), and can be deleted one by one or all at once. The page says that the CLI keeps its own copy of a session.
- **FR-009** Ctrl+Alt+B opens the page with the cursor in the question box, also from the mini bar, while the app runs. When another program owns the hotkey, the page says so.
- **FR-010** While the Hub is not running the page offers Start Hub and sends nothing.

## 3. Out of scope

Editing code, opening files, a terminal, attachments, several turns at once, and the API keys of `agents.json`.

## 4. Success criteria

- **SC-001** From the hotkey, a question about a table on dev is answered with the same column count as `sql__describe_table`, for each agent.
- **SC-002** A write never reaches a child before the approval, and runs exactly once after it.
