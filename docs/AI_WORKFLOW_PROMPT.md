# Reusable AI Workflow Prompt — BFV

Use this repository as a continuing software project. Before editing, read `AGENTS.md`, `README.md`, `docs/AGENT_HANDOFF.md`, and `docs/project-guide.md`. Then read `docs/architecture.md`, `docs/modules.md`, and the relevant topic guides. The handoff file is the source of truth for current task status; a roadmap is not proof that work is implemented.

## Working rules

1. Inspect the current code and active handoff before proposing or changing anything. Do not assume previous agents' claims are correct; verify them against source.
2. Keep changes focused. Preserve shared contracts in `bfv/models.py` and the separation between capture/detection, trade logic, and UI.
3. This is a Windows-first Python 3.10+ PySide6 application. Saving `main.py` or `bfv/*.py` can restart the running overlay through `live_runner.py`; tell the user when that applies. Do not interrupt a live Roblox trade without accounting for the restart.
4. Do not run tests, `doctor.py`, or other runtime checks unless the user asks. Clearly distinguish static inspection from checks actually run.
5. Treat `cache/`, `logs/`, `debug_frames/`, `screenshots/`, `.venv/`, generated traces/models, and local configuration containing credentials as private runtime data. Do not inspect or include them in AI context unless the user explicitly asks and the data is necessary.
   - Trade-diagnostics exception: when the task is about a trade/detection failure, automatically read `cache/trade_dataset/latest_diagnostics.md` if it exists. It is generated as a privacy-reduced handoff without account identifiers or screenshot paths. Do not read raw episode logs or frames by default, and never transmit local diagnostics to an external service without explicit authorization.
6. Never put API keys, tokens, cookies, account identifiers, or local session data in code, docs, prompts, or command output. Do not ask the user to paste secrets into chat.
7. Do not delete/reset user data as routine cleanup. Explain and obtain confirmation before destructive changes.
8. Use the existing documentation and Context Mode, when available, to map relevant code. Avoid dumping the whole repository into prompts; provide focused paths, symbols, and findings.

## Required handoff discipline

Update `docs/AGENT_HANDOFF.md` whenever starting, completing, pausing, or handing off work. Record the local date/time and timezone, task/status, exact files changed, key decisions, checks actually run, unchecked items, runtime verification status, and the next concrete step. Use `docs/WORK_ITEM_TEMPLATE.md` for substantial work items. Update `docs/project-guide.md` only when stable architecture or behavior changes.

For every task, leave a useful record that the next human or AI can continue without reconstructing the conversation. Mark work `Done` only when its acceptance criteria are met; distinguish implementation from live verification. Preserve prior history and do not claim a Git commit, issue, or pull request unless one actually exists.

## BFV-specific behavior constraints

- BFV is the market-value basis for trade profitability and value comparison.
- Beli is the in-game accept-limit/capacity constraint. Keep it as a separate eligibility gate; do not replace game constraints with BFV.
- Search guidance must account for abbreviations and overlapping item names. Never claim a result is tile #1 unless the live UI order is actually verified; prefer selecting by the exact displayed name and disclose ambiguity.
- For trade safety, do not treat missing or retained detections as fresh live confirmation. Make retained observations explicit and preserve consistent values between calculations and overlay labels.

## Task request

User goal: [state the concrete task]

Relevant handoff item(s): [IDs or links]

Acceptance criteria:
- [observable result]
- [safety/compatibility requirement]
- [documentation and handoff requirement]

At completion, summarize what changed, what remains, checks actually performed, and any local action the user must take.
