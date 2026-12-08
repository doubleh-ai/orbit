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
> Because `body` uses `overflow-x: hidden`, horizontal clipping of flex children (e.g. a `.toolbar` pushing `1-click reflow` off the right edge) can be hidden from `scrollWidth`. And a flex-wrap container with `.grow { flex: 1 1 0% }` can crush headings into a 68px vertical column (`Prism / V2 核 / 心`) without overflowing `viewportWidth` at all. Every browser acceptance pass **MUST enforce all 4 Geometric & Optical Gates below via real `locator.boundingBox()` measurements + direct screenshot inspection**.

---

## Step 1: Static Hygiene, CSS Invariants & Build Gate

Run all three commands from the repository root and require `0` errors:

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
5. Single-line `.badge`/`.chip` (`white-space: nowrap`), anti-crushing `flex-basis >= 200px` on `.proj-head > .grow, .trip-head > .grow`, and zero raw `<select>` elements in `web/src/components/*.tsx` (all dropdowns must use `<Select>` from `ui.tsx`).

---

## Step 2: Mandatory 4-Viewport × Bilingual × Dual-Theme Browser Verification

First run the deterministic native Playwright 4-viewport geometric & runtime gate (zero vision tokens when `"ok": true`):

```bash
# Against a running local preview (auto-detects :8097 or :8095)
.venv/bin/python scripts/ui_viewport_gate.py --profile orbit

# Or spin up a self-contained ephemeral ORBIT_DEMO=1 preview automatically
.venv/bin/python scripts/ui_viewport_gate.py --profile orbit --ephemeral
```

Then run targeted interactive, bilingual (`中文` / `EN`), and dual-theme (Light / Dark) verification using native Playwright locators + `boundingBox()` measurements following [scenario_matrix.md](./references/scenario_matrix.md):

1. **V1 — Desktop Full (`1440×900`, Light & Dark, `中文` & `EN`)**: Dock closed + Dock split open.
2. **V2 — Compact Desktop Split (`1120×860`, Dock Split Open, `EN`)**: Stress-tests `@container topbar` and `@container main-area` when `.col-main` shrinks to `~660px`.
3. **V3 — Narrow Side-Pane (`430×860`, `EN` & `中文`, Light)**: Matches embedded side browser panes; explicitly audits `#schedule` toolbar, `#trips` radar/finder, and `#agents` Time & Notifications cards.
4. **V4 — Mobile Portrait (`390×844`, `中文` & `EN`, Light & Dark)**: Audits bottom dock, mobile topbar (with mascot avatar pill), full-screen Agent drawer, and modals.

---

## Step 3: 4 Mandatory Geometric & Optical Gates + Visual Sign-Off

Inspect captured screenshots with `read_file` before committing (at minimum `#work`, `#schedule` sharing/delegation drawers, bottom-right `<dh-companion>` perch, and `#agents -> 时区与通知` at narrow `430×860` / `390×844` viewports), and require:
1. **Gate 1 — Zero Viewport & Card Overflow**: `0` elements clipping outside viewport (`x < 0` or `x + width > viewportWidth + 1`) and `0` controls overflowing parent `.card` / `.modal` / `.copilot-shell`.
2. **Gate 2 — Zero Text-Column Crushing (`Anti-Vertical-Noodle Gate`)**: Every visible `h1, h2, h3, p` and non-empty `.grow` content block inside `.card` must have `width >= 140px` (and `.proj-head > .grow` / `.trip-head > .grow` `width >= 220px`).
3. **Gate 3 — Single-Line Pill & Badge Integrity**: Every `.badge` (`height <= 28px`), `.chip` (`height <= 34px`), and `.btn` (`height <= 42px`) stays single-line.
4. **Gate 4 — Dropdown (`<Select>`) Centering & Anchored Popover Gate**: Inside every `.select-btn`, `.select-label` and `.select-chev` vertical midpoints match `.select-btn` midpoint within `<= 1.5px`; inside `#schedule` `.tz-card.tz-select`, `.tz-dot`, `.select-btn`, and time `.tnum` share the same horizontal centerline (`<= 1.5px`); opened `.select-menu` anchors below the trigger (`top ≈ trigger.bottom + 6`) strictly within viewport bounds.
5. **Runtime & Git Cleanliness**: `0` JS console errors, `0` unexpected HTTP `>= 400` responses, and clean `git status -sb` on `dev` after commit (never commit to `main`).
