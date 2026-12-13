# BFV project context for Cline

- Read `README.md` and the applicable files in `docs/` before changing the project.
- This is a Windows-first Python/PySide6 application. See `docs/architecture.md` and `docs/modules.md` for the data flow and module ownership.
- Keep code edits focused and preserve the data contracts in `bfv/models.py`.
- Do not expose, inspect, or load generated private data from `cache/`, `logs/`, `debug_frames/`, or `screenshots/`; `.clineignore` excludes these paths.
- Do not write API keys or tokens to project files or chat. FreeLLMAPI is a gateway that must be configured separately for each compatible client; consult `docs/ai-integration.md`.
- Do not assume the Claude Desktop app or this hosted Codex session can be redirected to a local gateway.
- Do not run tests unless asked. Report any verification actually performed.
