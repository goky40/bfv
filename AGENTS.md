# Instructions for AI coding agents

## Start here

Use [docs/AI_WORKFLOW_PROMPT.md](docs/AI_WORKFLOW_PROMPT.md) as the reusable cross-agent workflow prompt. The live task state remains in `docs/AGENT_HANDOFF.md`; do not treat the prompt roadmap as proof of completion.

Before changing code, read [README.md](README.md), [docs/AGENT_HANDOFF.md](docs/AGENT_HANDOFF.md), [docs/project-guide.md](docs/project-guide.md), and [docs/security-architecture.md](docs/security-architecture.md) (mandatory before any Supabase, Edge Function, auth, or `web/` change), along with the relevant guides in `docs/`. For architecture and ownership, begin with `docs/project-guide.md`, `docs/architecture.md`, and `docs/modules.md`; for local runtime/configuration details, use `docs/configuration-and-data.md` and `docs/ai-integration.md`.

Always check `docs/AGENT_HANDOFF.md` first for active P0 bugs, in-progress work, and hot-reload warnings (`live_runner.py` restarts the running overlay when `main.py` or `bfv/*.py` is saved).

## Project constraints

- This is a Windows-first Python 3.10+ PySide6 application. Win32 capture, global hotkeys, and the overlay are platform-sensitive.
- Keep changes focused. Preserve the shared data contracts in `bfv/models.py` and the existing separation between capture/detection, trade logic, and UI.
- Do not assume a local AI gateway is the model provider for every editor or hosted chat. Read `docs/ai-integration.md` and verify the selected client's actual configuration.
- Never put API keys, tokens, cookies, account identifiers, or local session data in source, docs, prompts, or command output. Do not ask the user to paste a secret into chat; use the target application's local secret field.
- Treat `cache/`, `logs/`, `debug_frames/`, `screenshots/`, `.venv/`, and generated traces/models as private runtime data. Do not inspect, summarize, modify, or include them in AI context unless the user specifically asks for that data and it is necessary.
- **Trade-bug handoff exception:** When investigating a trade/detection issue, automatically read `cache/trade_dataset/latest_diagnostics.md` if it exists. This is a generated, privacy-reduced latest-session handoff (no account identifiers or screenshot paths). Do not inspect raw `episodes.jsonl`, keyframes, or other runtime data unless the user specifically requests it and it is necessary. Never transmit the handoff or other runtime data to an external service without explicit authorization.
- Do not delete or reset user data as part of routine fixes. Explain and obtain confirmation before destructive cleanup.
- Do not run tests unless the user asks. `doctor.py` contains smoke checks, not a complete automated test suite.

## When finishing a task

Update [docs/AGENT_HANDOFF.md](docs/AGENT_HANDOFF.md) whenever you start, complete, pause, or hand off a task. Record local date/time and timezone, task/status, changed files, decisions, checks actually run, unchecked items, and the next step. Use [docs/WORK_ITEM_TEMPLATE.md](docs/WORK_ITEM_TEMPLATE.md) for new work items. Consult [docs/AI_WORKFLOW_PROMPT.md](docs/AI_WORKFLOW_PROMPT.md) for the reusable cross-agent prompt. Update the project guide only when architecture or stable behavior changes. Summarize what changed, identify any remaining client-specific setup the user must do locally, and distinguish checks actually run from checks merely recommended.
