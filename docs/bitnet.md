# Local BitNet extension

The optional `bitnet` extension runs a local 1-bit quantized model (Microsoft BitNet b1.58, 2B parameters) through `llama-server` on loopback. It adds two local AI capabilities without sending prompt tokens outside the machine:

1. **Deterministic planning assistant:** When a client calls `hub__plan` without a playbook, the planner inspects the natural-language task to detect the playbook of the routing table in [client-rules.md](client-rules.md) that its words point to (all six, for example a Jira key with the words "review" or "requirements" is `ticket-review`, otherwise `jira-ticket-bug`), the target environment and the candidate child MCPs, filling missing fields before execution. The model is asked only when these rules find no playbook. It never fills a time window: words such as "today" or "24h" are not turned into `since` and `until`, because the user gives log times (COMMON-R09).
2. **Result condenser:** Works alongside core structural JSON/table compaction (which runs even without BitNet, above `settings.bitnet.condenseMinChars`, default 9,000 chars). BitNet model line selection runs only for oversized multi-line unstructured text, while original non-lossless outputs are saved in memory for `hub__get_full_result`.

BitNet is not used by investigations. `hub__submit_issue` and the `flow__*` tools run the agent team, which needs model providers (OpenAI, Anthropic, Gemini, or OpenCode) configured in `config/private/agents.json`; there is no offline draft summary and no BitNet plan hint for a job. The same holds inside a run: `hub__plan` never calls the planning assistant for a flow agent's own session, and it does not call it after the user confirmed "no playbook".
## Install from the desktop app

Users never run a command or install build tools. In the desktop status app, **⚙ Settings → Hub** shows **Install BitNet** while BitNet is not installed:

1. The app calls `POST /dashboard/api/bitnet/install` (admin token). The Hub answers `202` at once and installs on a worker thread (`hub/ext/bitnet/installer.py`); a second call while one runs starts nothing, and a call when BitNet is installed answers `409`.
2. Before touching disk or the network, the installer checks for Windows x64 and asks Windows whether AVX2 is available to this process. Unsupported CPUs receive the fixed `cpu` error; other operating systems and architectures receive `platform`. The installer then checks free space (`settings.bitnet.minFreeBytes`, 3 GiB) and reads the GitHub Release of this Hub version (`v<version>`, or the latest Release when this version was never released) from `settings.bitnet.releaseRepository`.
3. That Release carries `bitnet-manifest.json` and `bitnet-runtime-win-x64.zip`, built by CI (see [Prebuilt runtime](#prebuilt-runtime)). The manifest names the runtime's SHA-256 and size, and the model file, its pinned Hugging Face URL, SHA-256, and size.
4. Each file is streamed into `vendor/bitnet/` as `<name>.part`, hashed while it downloads, never allowed past its size, and kept only when its SHA-256 matches; a file already present with the right hash is not downloaded again. The zip is unpacked into `vendor/bitnet/runtime/` (paths that would leave the folder are refused). `install.json` is written last.
5. The Hub switches BitNet on in `hub.json`. If BitNet already runs in this Hub, the sidecar starts at once; otherwise the app shows **Restart Hub**, because the planner and condenser join the Hub only at start.

The app's dot for BitNet turns green only when llama-server answers `/health` ([desktop-app.md](desktop-app.md#bitnet-install)).

**Status.** `GET /dashboard/api/status` always has a `bitnet` block, also while the extension is off:

```json
{"bitnet": {"installed": false, "enabled": false, "state": "installing", "restarts": 0, "restart_needed": false,
            "install": {"running": true, "step": "model", "progress": 42, "error": null}}}
```

`state` is `not_installed` or `off` without the extension, `installing` during an install, and otherwise the sidecar's state. `step` is `prepare`, `runtime`, `model`, or `extract`; `progress` is a percent while a file downloads. `error` is a short code, never a path or URL: `platform`, `cpu`, `disk`, `network`, `release`, `checksum`, `extract`, `cancelled` (the Hub stopped), or `unexpected`.

Without the extension, `app/service.py` installs only this install state and route (`hub/ext/bitnet/setup.py`); no planner, condenser, or sidecar is added, so tool calls stay route → audit → child.

`python -m batonworks.ops.preflight` (and `batonctl start`) only reports whether BitNet is installed; a start never downloads it.

## Enabling the extension

The extension is disabled by default. The install switches it on; afterwards it can be turned off or on in:
- The desktop status app under **⚙ Settings → Hub → BitNet (local AI)** (shown once BitNet is installed).
- Or via the desktop app's settings API (`POST /dashboard/api/settings/bitnet`).

When enabled, the Hub starts the background supervisor (`Sidecar`), which ensures `llama-server.exe` is running on `127.0.0.1:8766`. The Hub calls it directly and ignores any configured proxy, so prompts stay on this machine.

## Processing stream

With BitNet enabled, `GET /dashboard/api/bitnet/processing/stream` provides a transient SSE timeline independently of Track AI clients. The route requires the admin token used by the desktop app; the MCP client token is denied. The route is absent when BitNet is off, including on older Hubs without this feature.

The first SSE message is `snapshot`, with `{stream_id, sequence, events}`. `events` contains at most the latest three events, oldest first. Live messages use SSE name `event` and contain one event. SSE IDs are `<stream_id>:<sequence>`. Sequences increase within one Hub process; a restart creates a new stream ID. Each subscriber has a one-item queue: overflow discards stale deltas and sends a fresh `snapshot`. Idle streams send a content-free SSE comment heartbeat every 15 seconds without advancing the sequence or history. Disconnecting removes the subscriber.

Event fields are a fixed allowlist: `stream_id`, `sequence`, `at` (UTC ISO timestamp), `operation`, `state`, `source`, and optional `server_id`, `tool_name`, `duration_ms`, `error_code`. Operations are `plan`, `child_call`, and `condense`; states are `started`, `succeeded`, `failed`, and `fallback`. Sources are `bitnet`, `rules`, `child`, `cache`, `fallback`, and `local`. Assisted planning and condensation start as `local`; outcomes identify the actual model/rules source, or fallback. Deterministic batch packing starts and succeeds as `rules`. Child calls identify cache hits with `cache`.

Server/tool names must match configured routing metadata and contain at most 128 safe identifier characters. Duration is clamped to 0–3,600,000 milliseconds. Error codes are only `timeout`, `unavailable`, `cancelled`, `tool_error`, or `unexpected`. No prompt, task, question, arguments, results, model output, client identity, job ID, paths, URLs, or exception text is accepted. The feed uses only bounded process memory: no persistent history, audit payloads, or Activity UI storage.

## Requirements

- **Operating System:** Windows 10/11 x64, with AVX2 available to the process. Windows ARM64 and x86 CPUs without AVX2 are not supported by the current runtime.
- **Disk Space:** about 1.3 GB in `vendor/bitnet/` (the runtime and the model); the install needs 3 GB free.
- **Memory:** 2–3 GB RAM while the server is active.
- **Network:** `api.github.com`, `github.com` (the Release), and `huggingface.co` (the model) during the install only.

## Installation path

The runtime and model live under `vendor/bitnet/` (untracked, excluded by `.gitignore`):
- `vendor/bitnet/runtime/llama-server.exe`: the prebuilt server with the DLLs it needs, the Visual C++ runtime included.
- `vendor/bitnet/models/BitNet-b1.58-2B-4T/ggml-model-i2_s.gguf`: the model.
- `vendor/bitnet/install.json`: `{server, model, version}`, both paths relative to the Hub folder. The sidecar starts only when both files exist.

## Prebuilt runtime

`.github/workflows/desktop-release.yml` runs `scripts/build_bitnet_runtime.py` in the same job that builds the desktop installer:

- It checks out `microsoft/BitNet` at a pinned commit and downloads the model at a pinned Hugging Face revision, checking its SHA-256 (`BITNET_COMMIT`, `MODEL_REVISION`, `MODEL_SHA256`).
- It runs the same kernel generation as that repository's `setup_env.py -q i2_s` and builds only llama-server with CMake and ClangCL, with static libraries (`ggml-base.dll` cannot link BitNet's `i2_s` kernels on Windows) and without OpenSSL or curl (the server listens only on loopback).
- The x64 build disables `GGML_NATIVE`, explicitly enables AVX/AVX2, and disables BMI2, AVX-VNNI, and AVX-512 extensions, so CPU features on the release runner cannot raise the runtime's minimum ISA. `settings.bitnet.threads` still controls inference parallelism separately.
- It zips llama-server with every DLL it imports that Windows does not provide (read with `dumpbin /dependents`; the Visual C++ runtime is always shipped).
- It unpacks the zip into an empty folder, starts llama-server there with the model, and requires `/health` to answer 200 before it writes `bitnet-manifest.json` and the zip's `.sha256`.

The three files are attached to the Release with the app's installer (see [versioning.md](versioning.md#make-a-release)). The model is not attached: the manifest points to it on Hugging Face (MIT license). To move to a newer BitNet or model, change the pinned values and release a new version.

## Settings

All `settings.bitnet.*` keys, defaults, and ranges are documented in [settings.md](settings.md) under `bitnet`.

## Audit events

BitNet operations log structured audit events to `logs/batonworks.jsonl`:
- `bitnet.sidecar.state`: Sidecar lifecycle transitions (`off`, `starting`, `ready`, `restarting`, `unavailable`, `stopped`).
- `bitnet.install.started`, `bitnet.install.step`, `bitnet.install.finished`, `bitnet.install.failed`, `bitnet.install.enable_failed`: the install from the desktop app (step names and error codes only).
- `tool.result.condensed`: Result condenser activity (`kept_lines`, `total_lines`, `source`, `duration_ms`).

See [security-and-logging.md](security-and-logging.md#event-reference-logsbatonworksjsonl) for logging details.

## Fallback behavior

BitNet is designed with zero-downtime graceful fallbacks:
- With the extension on, if BitNet is not installed, is installing, or the sidecar is stopped or unavailable, `hub__plan` falls back to deterministic rule matching.
- Result condensing falls back to extractive rule-based deduplication without calling the local model.
- If condensation fails or times out, the raw uncompressed result is returned untouched.
- Investigations never use the local model: without a configured model for an agent the run needs, it ends with a message that names the missing agent.

## Uninstalling

To uninstall BitNet:
1. Turn off the extension in the desktop app's settings.
2. Stop the Hub (`scripts/batonctl.ps1 stop`).
3. Delete the `vendor/bitnet/` folder.
