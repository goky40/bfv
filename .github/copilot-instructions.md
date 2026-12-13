# BFV Project Instructions

- **Project Context**: Windows desktop application (Python/PySide6) for Blox Fruits Overlay.
- **Core Constraints**:
  - No Git repository; `live_runner.py` restarts the overlay on `main.py` or `bfv/*.py` saves.
  - Preserve `bfv/models.py` data contracts and separation of capture, logic, and UI.
  - **Privacy**: Never read, modify, or mention `cache/`, `logs/`, `debug_frames/`, `screenshots/`, `.venv/`, or any credentials/account identifiers.
- **Workflow**:
  - Always check `docs/AGENT_HANDOFF.md` (top section) for active P0 bugs and current status.
  - Use `docs/project-guide.md` for architecture.
  - Do not run `doctor.py` or modify code without explicit user request.
  - Keep changes surgical and focused.
- **Patch 4 Focus**: Implement per-account economy (`bfv/economy.py`, `cache/accounts/economy_<uid>.json`) without manual price invention.
