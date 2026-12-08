# doubleh Orbit — Agent & Contributor Rules

These rules apply to all coding agents and human contributors working in this repository.

## 1. Fixed Two-Branch (`dev` → `main`) Workflow
- Only two persistent branches exist: **`main`** (protected release trunk) and **`dev`** (active integration branch).
- Never commit or push directly to `main`. All day-to-day development and commits land on `dev`.

## 2. Prism-Family Visual & Bilingual Restraint Rules
- Maintain the warm botanical paper (`#f7f8f4` / `#2d6b58`) and obsidian dark (`#101114` / `#8abb9e`) design system with **zero colorful Unicode emojis** (`1.65px` geometric SVGs only).
- Every user-facing string must exist in both `zh` and `en` inside `web/src/i18n/dictionary.ts` (instant switch with zero reload).
- Companion naming: use **`伙伴 / 六席伙伴`** (`Companions`, including 德文总管秘书 Devon、阿比 Aby、小灵缇节律教练 Iggy 等), never legacy `幕僚`.
- CSS Grid safety: never write bare `grid-template-columns: 1fr` or `repeat(N, 1fr)` — always use `minmax(0, 1fr)` so wide `<select>` / `<code>` children cannot blow out card borders.
- Flex container safety: `.toolbar`, `.sec-hd`, `.form-row`, `.list-row`, and `.action-card` must wrap cleanly (`flex-wrap: wrap`) and respect container queries (`@container topbar` and `@container main-area`).

## 3. Mandatory Pre-Commit Verification Gate
Before every UI or layout commit on `dev`:
1. Run static hygiene & CSS invariant check + full test suite + deterministic 4-viewport native Playwright geometric & runtime gate:
   ```bash
   .venv/bin/python scripts/check_ui_hygiene.py
   npm run build --prefix web
   .venv/bin/python -m pytest -q
   .venv/bin/python scripts/ui_viewport_gate.py --profile orbit --ephemeral
   ```
   - Use `.venv/bin/python scripts/ui_viewport_gate.py --profile orbit` against a live local preview (`:8097` or `:8095`), or pass `--ephemeral` to spin up an isolated `ORBIT_DEMO=1` server automatically.
   - Zero screenshot inspection is required when the gate JSON reports `"ok": true` (`"failed_checks": 0`); screenshots are saved only for failing viewports (or with `--always-screenshot`).
2. Follow [.agents/skills/orbit-ui-acceptance/SKILL.md](.agents/skills/orbit-ui-acceptance/SKILL.md) to verify all 6 cabins, modals, and the bottom-right `<dh-companion>` perch / Agent dock across **all 4 viewports (`1440×900`, `1120×860` split-open, `430×860`, `390×844`) × both languages (`中文` / `EN`) × Light & Dark themes** using native Playwright `boundingBox()` assertions (never relying solely on `scrollWidth`).

## 4. Antigravity + `codex-fuel` Dual-Engine Collaboration
- **Quota-Aware Routing (`codex-collab`)**: Check dual-engine quota via `check_fuel` before large multi-file implementations; use Gemini (Antigravity) for planning, multimodal/UI inspection, and surgical edits, and delegate heavy coding, refactoring, or test-fix loops to Codex CLI via `codex_exec`.
- **Prompt Cache Session Reuse & Isolation**: Pass `resume_session_id` to `codex_exec` for follow-ups or verification fixes on the same task to preserve Prompt Cache and avoid cold repository rescans; pass `worktree: true` whenever concurrent edits could overlap the same working tree.
- **Execution Discipline & Cross-Model Review**: Delegated `codex_exec` tasks must keep changes uncommitted on `dev` (never auto-commit, tag, or push), stop after 2 identical test/build failures (2-strike circuit breaker) and escalate with exact assertions, and return `<= 300`-char structured receipts. Run `codex_review({ cwd: "<repo-root>", target: "uncommitted" })` for independent cross-model review before final sign-off.

## 5. Versioning & Visual Release Notes Discipline
- Whenever shipping user-facing features or UX updates, bump `CURRENT_VERSION` in `web/src/releases.ts` (and `"version"` in `web/package.json`) and prepend a new bilingual `RELEASES` entry with concrete per-feature breakdowns and animated or static visual scenes so the persistent UI version badge and "What's New" modal clearly document every change.
- When reporting a release to the user, enumerate every concrete feature point clearly and pair it with visual evidence (animated/static previews or verified Playwright screenshots).
