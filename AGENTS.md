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
1. Run static hygiene & CSS invariant check + full test suite:
   ```bash
   .venv/bin/python scripts/check_ui_hygiene.py
   npm run build --prefix web
   .venv/bin/python -m pytest -q
   ```
2. Follow [.agents/skills/orbit-ui-acceptance/SKILL.md](.agents/skills/orbit-ui-acceptance/SKILL.md) to verify all 6 cabins, modals, and the bottom-right `<dh-companion>` perch / Agent dock across **all 4 viewports (`1440×900`, `1120×860` split-open, `430×860`, `390×844`) × both languages (`中文` / `EN`) × Light & Dark themes** using real browser automation / Playwright `boundingBox()` assertions (never relying solely on `scrollWidth`).
