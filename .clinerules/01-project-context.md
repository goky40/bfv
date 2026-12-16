# BFV project context for Cline

- Read `AGENTS.md`, `README.md`, `docs/AGENT_HANDOFF.md`, `docs/project-guide.md`, and `docs/security-architecture.md` (mandatory before any `web/`, Supabase, or auth edit) before changing code.
- **Desktop (`main.py`, `bfv/*.py`)**: Windows-first Python 3.10+ (`.venv/Scripts/python.exe`) / PySide6 app (`live_runner.py` restarts the running overlay when `main.py` or `bfv/*.py` is saved). Preserve `bfv/models.py` contracts, zero automated Roblox mouse clicks (`bfv/search_helper.py` is clipboard/`F1` only), and separation of capture, AI/trade logic, and UI.
- **Web (`web/`)**: React + TypeScript + Vite + Supabase (`npm run build` runs `tsc`, `vite build`, and `scripts/obfuscate.mjs`). Deployed to `gh-pages`; `.github/workflows/sync-bfv.yml` syncs live stock/catalog.
- **Privacy**: Do not expose, inspect, or load `cache/`, `logs/`, `debug_frames/`, `screenshots/`, `.venv/`, or credentials/account identifiers (`.clineignore` excludes these paths).
- **Gateway Notes**: Do not write API keys or tokens to project files or chat. Consult `docs/ai-integration.md` for FreeLLMAPI (`127.0.0.1:31415/v1`) and local Ollama (`qwen2.5-coder:7b`). Do not assume Claude Desktop or hosted Antigravity chat redirects to `127.0.0.1:31415`.
- **Verification**: Do not build `.exe` or push to Git unless asked. Whenever you modify `*.py` or `web/` code, follow `02-verify-until-right.md` (`py_compile` + `.\.venv\Scripts\python.exe -m unittest discover -s tests -v`, or `npm run build` in `web/`) and report only checks actually run.
