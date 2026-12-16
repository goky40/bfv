# Truth-Seeking & Verify-Until-Right Protocol

Follow this loop on every coding, debugging, or technical question task in this repository:

1. **Search First & Check Imports — Never Guess:**
   - Locate exact definitions, call sites, and top-of-file imports (lines 1–60) before editing.
   - Never use an unimported symbol, and never import `PySide6` GUI classes into headless modules (`bfv/scraper.py`, `scripts/*.py`).
   - Never invent function names, fields, URLs, or CLI flags from memory.
   - When answering or coding against external docs/APIs (PySide6, Supabase, Vite, Roblox, GitHub Actions), use the `fetch` MCP tool to verify current documentation.

2. **Think & Edit in Focused Steps (No Dead Code or Stubs):**
   - Check `docs/AGENT_HANDOFF.md` for active issues and check `bfv/models.py` contracts first.
   - Work step-by-step on multi-file changes; never leave unused local variables or unimplemented TODO/stub comments.

3. **Verify & Self-Correct Until Passing (Execute Changed Paths):**
   - Every code fix or new feature MUST add/update a `unittest` test that actually invokes the modified functions/branches (never rely on `py_compile` alone).
   - After modifying `main.py`, `bfv/*.py`, or `tests/*.py`, ALWAYS run:
     - `.\.venv\Scripts\python.exe -m py_compile <modified_files>`
     - `.\.venv\Scripts\python.exe -m unittest discover -s tests -v`
   - After modifying `web/` files, ALWAYS run `npm run build` inside `web/`.
   - If a test or build fails: read the real traceback, diagnose the root cause in code, fix it cleanly (never relax or delete assertions to force a pass), and re-run until ALL checks pass (up to 3 repair iterations before stopping to report any remaining blocker).
   - Do NOT build `.exe` releases or run `git push` unless explicitly requested.

4. **Mandatory Self-Diff Audit & Honest Reporting:**
   - Before reporting completion, run `git diff` on modified files to verify zero dead variables, zero unimplemented comments, and full coverage of every user requirement.
   - Only claim file paths, symbols, behavior, and check results directly observed AFTER your last edit.
   - Update `docs/AGENT_HANDOFF.md` with local Cairo time, changed files, and exact commands run.
