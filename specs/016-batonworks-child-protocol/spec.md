# Feature Specification: Batonworks Child Protocol (BCP) v1 and a health gate

**Feature Branch**: `feat/016-batonworks-child-protocol` (spec folder `016-batonworks-child-protocol`)
**Created**: `2026-12-15`
**Status**: `Implemented`
**Author**: Claude (agent), for the batonworks maintainer
**Input**: Maintainer request of 2026-12-15: batonworks must stay the standard. A child MCP that wants to connect follows the batonworks standard: a connection handshake, an output tool through which the child returns data to batonworks, and the other tools the Hub needs. Adding a child must never need a Hub code change. Every enhancement must then pass a health check that connects and tests each important case, so the repo is not broken and the Hub is not blocked.

## 1. Executive Summary & Problem Statement

The Hub reaches its five children through plain MCP, but it also knows each child by name:

- **Tool names in code.** The workflow, scope and policy code compares tool names (`jira__read_ticket`, `jira__sync_ticket`, `pr__get_pr_file_context`) and prefixes (`source__`, `pr__`, `jira__`); `core/tool_meta.py` lists cache-sync and connection-check tools by name; `agents/rules.py` maps tool families to server IDs.
- **Output parsed per child.** The Hub reads the text tree of `source__callers` to unlock reads, and it decides that a result failed from `isError` or an `Error:` prefix.
- **Meaning kept in prose.** Which tool reads, writes or syncs a cache, which argument is a project or an issue key, and what is evidence live in `contracts/<id>/skills.md` and in code, not in a form the Hub can read.

So a new child, or an outside MCP, needs Hub code changes before a playbook or a workflow can use it. The format of the data is not the problem (MCP already gives text and structured content); the missing piece is a declared meaning that the Hub can read.

This feature defines **BCP v1**: one handshake marker, three Hub-only tools (`baton_describe`, `baton_health`, `baton_fetch`), a describe manifest that declares what each tool means, and one result envelope. The Hub reads meaning from the manifest instead of from code. The five existing children keep working through a legacy manifest kept in the Hub until each migrates, and then legacy mode is removed. A new health gate (`scripts/health_check.py`) runs a real Hub against fake children after every phase and proves the ten critical cases, including that a slow or hung child never stalls the Hub.

## Clarifications

### Session 2026-12-15

The maintainer asked for an autonomous run without stops between phases, so open questions were answered with the recommended option and recorded here for later review.

- Q: Do existing children get a grace period? → A: Yes. A child without BCP runs in legacy mode with a manifest kept at `contracts/<id>/manifest.json`; the last phase removes legacy mode.
- Q: Prefix of the reserved tools? → A: `baton_`.
- Q: Are the five child repositories in scope? → A: Yes, one phase each (logs, jira, pr, source, sql), committed locally on a branch named `feat/016-batonworks-child-protocol` in each repository; nothing is pushed without the maintainer's word.
- Q: Which protocol versions does the Hub accept? → A: The marker is a `MAJOR.MINOR` string. The Hub accepts major `1` with any minor and ignores manifest fields it does not know; another major is `rejected` with `unsupported_protocol`.
- Q: How do agent-facing connection checks (`*check_connection`) relate to `baton_health`? → A: They stay as domain tools and get a new kind `check`; the Hub's connection-check list comes from that kind. `baton_health` is Hub-only: `config` replaces `config_status` (removed in the last phase) and `connection` is what `smoke.py` and `check_child.py` use.
- Q: A read that may refresh a local cache (the PR readers, `jira__sync_ticket` aside)? → A: It keeps kind `read` and declares `writes: "local_cache"`; policy treats any tool with `writes` as write-capable, as `CACHE_SYNC_TOOLS` does today.
- Q: Do playbooks switch to capabilities? → A: No. Playbooks are data and keep listing exposed tool aliases; adding a child needs a playbook file, not code. `capability` is declared for discovery and the checker, not used for routing in v1.
- Q: Does the allowlist in the Hub config stay? → A: Yes, it still decides exposure. Adding a child is a config entry, not code. `contracts/<id>/` (rules, skills, setup) stays required for default children and is optional for others; without it, a plan carries only the manifest's tool descriptions.
- Q: Where does the protocol state show? → A: In `hub__status`, `GET /dashboard/api/status` and audit events (`child.protocol.accepted`, `child.protocol.rejected`). The desktop app is out of scope; it already shows what the status API returns as text.
- Q: How are manifest changes trusted? → A: The manifest's hash is pinned with the tool pins and a change is audited under `security.toolPinMode`, like a tool definition change.
- Q: Evidence IDs across children? → A: Unique within one result; the Hub prefixes them with the server ID when it records receipts. An expired `baton_fetch` reference returns `status: error` with `error.kind: not_found`.
- Q: H5 on a busy CI machine? → A: The 500 ms bound is checked on the median of three `hub__status` probes taken during the slow call.
- Q (found by health case H2 during P2): the `capabilities.experimental` marker is not delivered to the client in the MCP 2026-07-28 discover handshake, which the Hub's children use by default. How does the Hub detect a BCP child? → A: By `baton_describe` in `tools/list`; the version is the manifest's `protocol` field. The experimental marker stays optional and informative. FR-010 and the reason code `no_marker` (now `not_bcp`) follow.
- Q: Where is the template child? → A: `templates/child-mcp/`, Python, with the fake modes the health check needs behind environment variables; `tests/fake_stdio_child.py` stays for the existing tests.

## 2. User Scenarios & Workflows

### User Story 1 - A child author has one standard and a checker (Priority: P1)

A developer builds a new child MCP. They read one document, start from a template, run one checker, and get PASS or FAIL with the reason for each failure.

**Acceptance Scenarios**:

1. **Given** the template child, **When** the checker runs against it, **Then** every check passes.
2. **Given** a child whose `baton_describe` names a tool it does not list, **When** the checker runs, **Then** it fails and names the tool.
3. **Given** a child whose read tool is not marked read-only, **When** the checker runs, **Then** it fails and names the mismatch.

### User Story 2 - The Hub accepts a compliant child without code changes (Priority: P1)

The maintainer adds a compliant child to the private Hub config. The Hub connects it, reads its manifest, exposes its tools, enforces plan scope, cache sync and write rules from the manifest, and reads its results, with no change to Hub code.

**Acceptance Scenarios**:

1. **Given** a compliant child that is unknown to the Hub code, **When** the Hub starts, **Then** its state is `compliant` and its tools are routed.
2. **Given** a read tool that declares `cache.missing_error` and `cache.sync_tool`, **When** a read returns that error in a plan that allows auto sync, **Then** the Hub runs the sync tool once and reads again.
3. **Given** a tool of kind `write`, **When** a plan does not list it in `writes`, **Then** the Hub refuses the call with `Policy:`.

### User Story 3 - The Hub refuses a non-compliant child and says why (Priority: P1)

A child without the handshake marker, or with an invalid manifest, is not routed once legacy mode is gone. `hub__status`, the dashboard and the audit log name the reason. Other children are not affected.

**Acceptance Scenarios**:

1. **Given** a child with an invalid manifest, **When** the Hub connects it, **Then** its state is `rejected`, an audit event names the reason, and the other children stay `connected`.

### User Story 4 - Existing children keep working while they migrate (Priority: P1)

Until a child ships BCP, the Hub reads its legacy manifest. Every playbook, workflow and flow keeps its current behavior.

**Acceptance Scenarios**:

1. **Given** a child without BCP and with `contracts/<id>/manifest.json`, **When** the Hub connects it, **Then** its state is `legacy` and playbooks behave as before.
2. **Given** a child that ships BCP, **When** the Hub connects it, **Then** its own `baton_describe` wins over the legacy file.

### User Story 5 - Every enhancement passes a health gate (Priority: P1)

After each phase, the maintainer (or the agent) runs one command. It starts a real Hub with fake children, tests each critical case under a hard deadline, and prints PASS or FAIL with times. `package_qc.py` and CI run it too.

**Acceptance Scenarios**:

1. **Given** a slow child call in progress, **When** `hub__status` is called, **Then** it answers within 500 ms.
2. **Given** a child that hangs on initialize, **When** the Hub starts, **Then** it serves within the startup wait and the other children connect.
3. **Given** any H1 to H10 case fails, **When** the gate runs, **Then** it exits non-zero and names the case.

### User Story 6 - Large results come back in pages through one output tool (Priority: P2)

A child returns one page and a reference; the Hub fetches further pages or one evidence item through `baton_fetch`, and `hub__get_full_result` uses it.

**Acceptance Scenarios**:

1. **Given** a result whose envelope has `page.next_cursor` and `page.ref`, **When** the client asks for the full result, **Then** the Hub fetches the remaining pages through `baton_fetch`.

### Edge Cases

- A child lists `baton_describe` but the call times out: the child is `legacy` if a legacy manifest exists, otherwise `rejected`; the probe never blocks the tool-call path.
- A child sends `tools/list_changed`: the Hub calls `baton_describe` again and rebuilds routes without reconnecting.
- A manifest names a protocol version the Hub does not support: `rejected` with `unsupported_protocol`.
- A tool result has no envelope: the Hub wraps it (status from `isError`, no evidence) and keeps working.
- A manifest declares a tool the allowlist does not hold: the tool stays hidden; the allowlist still decides what is exposed.
- An outside child sends secrets in a manifest field: manifest text goes through the same redaction as tool descriptions.

## 3. Functional Requirements

**Standard**

- **FR-001**: `docs/child-protocol.md` MUST define BCP v1: the handshake marker, the three reserved tools, the manifest, the result envelope, the fixed vocabularies, versioning, and the behavior rules kept from `docs/child-mcp-compatibility.md`.
- **FR-002**: Machine-readable JSON Schemas MUST exist for the manifest (`batonworks.describe/v1`), the health report (`batonworks.health/v1`), the fetch input, and the result envelope (`batonworks.result/v1`).
- **FR-003**: The vocabularies MUST be fixed in one module: tool `kind` (`read`, `list`, `search`, `check`, `cache_sync`, `write`), entities, which are the plan's scope keys plus discovered anchors (`project`, `env`, `issue_key`, `pr_url`, `rcid`, `service`, `organization`, `stream`, `field`, `glob`, `database`, `from`, `to`, `file_path`, `file_id`, `snapshot`), result `status` (`ok`, `empty`, `partial`, `error`), and error `kind` (`not_configured`, `no_access`, `not_found`, `cache_missing`, `invalid_input`, `upstream`, `timeout`).

**Handshake and registration**

- **FR-010**: A compliant child MUST list `baton_describe`, `baton_health` and `baton_fetch`, and its manifest's `protocol` MUST be a version the Hub supports; it MAY also advertise `capabilities.experimental.batonworks.protocol`.
- **FR-011**: After each connect and each `tools/list_changed`, the Hub MUST call `baton_describe` and `baton_health` (`check: "config"`) in the background with a timeout, validate the answers, and check them against `tools/list` and the annotations.
- **FR-012**: The Hub MUST give each child one protocol state: `compliant`, `legacy` or `rejected`, with a reason code, and report it in `hub__status`, `GET /dashboard/api/status` and an audit event.
- **FR-013**: The `baton_*` tools MUST NOT be routed to clients or agents.
- **FR-014**: The probe MUST NOT block the tool-call path or another child; a failed probe MUST fall back as the edge cases describe.

**Legacy mode**

- **FR-020**: For a child without BCP, the Hub MUST load `contracts/<id>/manifest.json` (same schema) and mark the child `legacy`; a child's own `baton_describe` MUST win over the file.
- **FR-021**: A check in `package_qc.py` MUST verify each legacy manifest against the schema and the allowlist in `config/hub.example.json`.
- **FR-022**: The final phase MUST delete the legacy manifests and the legacy path, after which a child without BCP is `rejected`.

**Generic semantics**

- **FR-030**: Workflow, scope, policy, tool-meta, agent-rule and reader code MUST read tool meaning (kind, entities, cache, capability, evidence) from the manifest registry and MUST NOT compare child tool names or prefixes.
- **FR-031**: The behavior of the existing playbooks, workflows and flows MUST stay the same, proven by the existing tests and the surface contract baseline.
- **FR-032**: Playbooks MAY keep naming exposed tool aliases; they are data, and the check that their tools exist reads the manifest registry.
- **FR-033**: Any tool that declares `writes` MUST be treated as write-capable by policy, whatever its `kind`.

**Results and output tool**

- **FR-040**: A compliant child's domain tools MUST return the envelope in `structuredContent` plus one text summary block, and MUST set `isError` when `status` is `error`.
- **FR-041**: The Hub MUST normalize every result into the envelope shape for receipts and evidence: a native envelope is used as is; any other result is wrapped.
- **FR-042**: `baton_fetch` MUST return a further page of a result (`ref`, `cursor`) or one evidence item (`ref`), and `hub__get_full_result` MUST use it when a child supports it.

**Conformance tools**

- **FR-050**: `scripts/check_child.py <server-id>` MUST connect a configured child, run the handshake, validate every schema, compare the manifest with `tools/list` and the annotations, call `baton_health` (`config`), and print PASS or FAIL per check.
- **FR-051**: A template child MUST exist in the repository, pass the checker, and serve as the compliant fake in tests.
- **FR-052**: `scripts/smoke.py` MUST use `baton_health` (`connection`) for compliant children, with a timeout per check and a duration column.

**Health gate**

- **FR-060**: `scripts/health_check.py` MUST start a real Hub process with temporary private and log folders and fake children, run cases H1 to H10 below, each under a hard deadline, print a PASS/FAIL table with durations, and exit non-zero on any failure.

| Case | What it proves |
|---|---|
| H1 | The Hub serves within `children.startupWaitSeconds` while one child hangs on initialize; the others connect. |
| H2 | Protocol states: compliant, legacy and rejected children each get the right state; others are unaffected. |
| H3 | A plan and a call per tool kind: read and search succeed, `cache_missing` triggers one sync and a re-read, an undeclared write is refused with `Policy:`. |
| H4 | A batch of 8 reads on one slow child takes about the slowest call, not the sum, and the per-child cap holds. |
| H5 | While a 5 s call runs, `hub__status` answers within 500 ms; a hung call ends at `timeoutSeconds` and other calls still run. |
| H6 | A child that crashes mid-call returns `ChildUnavailable` at once, reconnects, and the next call succeeds. |
| H7 | `tools/list_changed` re-runs the describe probe and rebuilds routes without a reconnect. |
| H8 | A large result carries a page reference and `hub__get_full_result` returns the rest. |
| H9 | A result without an envelope is normalized with the right status. |
| H10 | A call through the stdio bridge returns the same result as over HTTP. |

Cases whose feature does not exist yet (H2 states, H7 describe, H8 fetch, H9 envelope) first assert today's behavior and gain their new assertions in the phase that adds the feature.
- **FR-061**: `package_qc.py` MUST run the health check after the unit tests.
- **FR-062**: `scripts/health_check.py --live <server-id>` MUST run the Hub with that real child and check the handshake and `baton_health` (`config`) without upstream network calls.

**Child migration**

- **FR-070**: Each of `mcp-server-logs`, `mcp-jira-sync`, `mcp-pr-companion`, `mcp-read-source` and `mcp-sqlserver` MUST implement BCP v1 in its own repository, keep its existing tool names and inputs, and pass `check_child.py`.
- **FR-071**: `config_status` and `*check_connection` MAY stay as aliases during migration; the final phase moves the Hub's config-source probe to `baton_health`.

## 4. Non-Functional Requirements & Constraints

- **Non-blocking**: No probe, normalization or fetch runs blocking work on the event loop; `hub__status` answers within 500 ms while a child call is slow or hung (H5).
- **Bounded**: Every probe and every health case has a timeout; probe timeouts are settings in `core/settings.py`.
- **Compatibility**: No exposed tool name or input schema of an existing child changes; the surface contract baseline changes only for the new status fields and audit events.
- **Security**: Manifests hold no secrets; manifest text is redacted and pinned like tool definitions; the allowlist still decides what is exposed.
- **Health gate speed**: The offline health check runs in under 60 seconds on the maintainer's machine.
- **Process**: Follow `AGENTS.md` (English, functions of at most 50 lines, module boundaries, tests offline, docs with code). Every code phase ends with: changed tests, the health check, `/ponytail-review` of the phase diff, `package_qc.py` (or the child repo's own checks plus `check_child.py`), and a local commit.

## 5. Non-Goals (Out of Scope)

- Changing the MCP protocol itself or replacing MCP transports.
- New playbooks, pipelines or agents; flows change only where they named child tools.
- Changing how gates, approvals or plan confirmation work.
- Pushing branches or raising the version without the maintainer's word.
- A non-Python template child (one Python template; the doc covers other languages).

## 6. Acceptance Criteria

- [ ] AC-1: `docs/child-protocol.md` and the four JSON Schemas exist; the vocabularies live in one module. (US1, FR-001..003)
- [ ] AC-2: A compliant fake child unknown to Hub code becomes `compliant`, its tools route, and plan, cache-sync and write rules apply from its manifest. (US2, FR-010..014, FR-030)
- [ ] AC-3: A child with an invalid manifest or no marker (after legacy removal) is `rejected` with a reason in `hub__status`, the dashboard and the audit log; other children are unaffected. (US3, FR-012, FR-022)
- [ ] AC-4: With legacy manifests, every existing test and the surface contract baseline pass unchanged except the declared new fields. (US4, FR-020, FR-021, FR-031)
- [ ] AC-5: No child tool name or prefix is compared in `hub/planning`, `core/tool_meta.py` or `agents/`. (FR-030)
- [ ] AC-6: Results are normalized; `baton_fetch` pages a large result and `hub__get_full_result` uses it. (US6, FR-040..042)
- [ ] AC-7: `check_child.py` passes on the template and fails with named reasons on broken fakes; `smoke.py` has per-check timeouts. (US1, FR-050..052)
- [ ] AC-8: `health_check.py` passes H1 to H10 in under 60 s and runs in `package_qc.py`. (US5, FR-060..062)
- [ ] AC-9: All five children pass `check_child.py` and `health_check.py --live`, with their own test suites green. (FR-070)
- [ ] AC-10: Legacy manifests and the legacy path are gone; `package_qc.py` passes; docs (`adding-a-child-mcp.md`, `child-mcp-compatibility.md`, `client-rules.md`, `AGENTS.md`) match. (FR-022, FR-071)

## 7. Assumptions

- The five child repositories are sibling folders (`../<repo>`) with their own agent rules and test commands, and the maintainer allows local commits there on a branch of the same name.
- MCP SDKs used by the children (TypeScript, Python, C#) can set `capabilities.experimental` and return `structuredContent`.
- Children start without credentials, so `--live` health checks need no network.
