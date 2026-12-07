---
name: orbit-ui-acceptance
description: >-
  Mandatory multi-viewport, bilingual (zh/EN), dual-theme (Light/Dark) UI and layout
  acceptance gate for doubleh Orbit. Use this skill whenever modifying CSS, layout,
  navigation, forms, modals, or responsive components in Orbit before committing to dev.
---

# Orbit UI & Multi-Scenario Layout Acceptance Gate

Modeled after `Prism`'s `prism-release-readiness` standard, this skill ensures **no toolbar button, select box, card, modal, or timeline block is ever clipped or misaligned** across desktop, compact split-pane, side-pane, or mobile viewports in either Chinese or English.

> [!IMPORTANT]
> **Why `scrollWidth <= innerWidth` alone is NOT enough**:
> Because `body` uses `overflow-x: hidden`, horizontal clipping of flex children (e.g. a `.toolbar` pushing `1-click reflow` off the right edge) can be hidden from `scrollWidth`. Every browser acceptance pass **MUST verify real `locator.boundingBox()` bounds** (`x >= 0` and `x + width <= viewportWidth + 1`, plus `child.right <= card.right + 1`).

---

## Step 1: Static Hygiene, CSS Invariants & Build Gate

Run all three commands from `.` and require `0` errors:

```bash
.venv/bin/python scripts/check_ui_hygiene.py
npm run build --prefix web
.venv/bin/python -m pytest -q
```

`scripts/check_ui_hygiene.py` enforces:
1. Zero colorful Unicode emojis and zero legacy banned terms (`幕僚`).
2. Zero bare `grid-template-columns: 1fr` / `repeat(N, 1fr)` tracks (must use `minmax(0, 1fr)`).
3. Lockstep `HOUR_PX` alignment between `ScheduleView.tsx` and `prism-design.css`.
4. Zero missing `zh` / `en` keys in `web/src/i18n/dictionary.ts`.

---

## Step 2: Mandatory 4-Viewport × Bilingual × Dual-Theme Chrome Verification

Delegate to the `browser` subagent (`Model: "flash"`, native Playwright locators + `boundingBox()` only — never `page.evaluate`) following [scenario_matrix.md](./references/scenario_matrix.md):

1. **V1 — Desktop Full (`1440×900`, Light & Dark, `中文` & `EN`)**: Dock closed + Dock split open.
2. **V2 — Compact Desktop Split (`1120×860`, Dock Split Open, `EN`)**: Stress-tests `@container topbar` and `@container main-area` when `.col-main` shrinks to `~660px`.
3. **V3 — Narrow Side-Pane (`430×860`, `EN` & `中文`, Light)**: Matches embedded side browser panes; explicitly audits `#schedule` toolbar, `#trips` radar/finder, and `#agents` Time & Notifications cards.
4. **V4 — Mobile Portrait (`390×844`, `中文` & `EN`, Light & Dark)**: Audits bottom dock, mobile topbar (with mascot avatar pill), full-screen Agent drawer, and modals.

---

## Step 3: Visual Sign-Off & Zero-Defect Bar

- Inspect `latest_screenshot` (from `BROWSER_HOST_FACTS`) with `read_file` before committing.
- Require:
  - `0` elements clipping outside viewport (`x < 0` or `x + width > viewportWidth + 1`);
  - `0` controls overflowing parent `.card` / `.modal` / `.copilot-shell`;
  - `0` JS console errors and `0` unexpected HTTP `>= 400` responses;
  - Clean `git status -sb` on `dev` after commit (never commit to `main`).
