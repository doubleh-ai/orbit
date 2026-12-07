# Orbit Chrome Multi-Scenario Acceptance Matrix

Use native Playwright locator APIs (`boundingBox()`, `innerText()`, `click()`, `fill()`) — never `page.evaluate` — against `http://127.0.0.1:8095`.

## Viewport Matrix
| ID | Viewport | Dock State | Languages | Themes | Purpose |
| :--- | :--- | :--- | :--- | :--- | :--- |
| **V1** | `1440×900` | Closed + Split Open | `中文` + `EN` | Light + Dark | Primary desktop ergonomics & 1-row forms |
| **V2** | `1120×860` | Split Open (`~660px` main) | `EN` | Light | Container-query stress test (`@container topbar` & `main-area`) |
| **V3** | `430×860` | Closed + Drawer | `EN` + `中文` | Light | Side-pane browser layout (especially `#schedule` & `#agents`) |
| **V4** | `390×844` | Closed + Drawer | `中文` + `EN` | Light + Dark | Mobile portrait, bottom dock, touch targets & modals |

## Surface Checklist (Verify `boundingBox()` Bounds on Every Surface)
1. **Login (`/`)**: 5 mascot portraits (`naturalWidth > 0`), form inputs inside `.login-card`.
2. **Triage (`#triage`)**: 4 KPIs, 5-companion strip, `.prep` action buttons (`Approve and schedule` / `Snooze` / `Dismiss` stay inside `.card`), Briefings, unfolded Pulse chips.
3. **Schedule (`#schedule`)**:
   - `.toolbar` wraps cleanly; `+ Add block` and `1-click reflow` stay strictly inside `viewportWidth` (`x + width <= viewportWidth`).
   - `.tz-card.tz-select` items (`.tz-dot`, `.select-btn.inline`, `.tnum`) share the same horizontal centerline (`|mid_i - mid_card| <= 1.5px`); no orphan `+` on narrow wrap; opening `<Select>` anchors `.select-menu` cleanly below the pill inside viewport bounds.
   - `+ Add block` form fits inside viewport; `.tl-head` labels never collide; red `.now` pill sits in the left gutter without covering event titles (`Write Orbit PRD`); 30-min compact `.blk` cards do not clip text.
4. **Work (`#work`)**: Project tabs, `.proj-head > .grow` (`width >= 220px`, never crushed beside `.members`), single-line `.badge` pills (`height <= 28px`), member timezone pills, `+ New task` form row, Kanban columns, and `+ Invite` modal (`y >= 0`, `y + height <= viewportHeight`, `<Select>` role dropdown opens above `.scrim`).
5. **Trips (`#trips`)**:
   - `.trip-head > .grow` (`width >= 220px`), single-line `.badge` pills (`height <= 28px`).
   - Travel Radar (`5` weather pills aligned cleanly + `.radar-alert > .grow` `width >= 160px` never crushed beside CTA button).
   - Flight Finder inputs sit on 1 horizontal row at `1440×900` and wrap cleanly at `430×860`/`390×844`; `.flight-row > .grow` `width >= 160px`; Google Flights & Trip.com links and `+ Add flight` stay inside `.card`.
   - `Import booking` modal + parsed draft `<Select>` fields scroll cleanly within `100dvh - 32px`; checklist `+` input row and `.day` `.form-row.compact` stay on 1 row.
   - Boarding passes (`NH960` / `NH959`) render 3-letter IATA codes (`PVG` / `KIX`) without crowding.
6. **Life (`#life`)**: Add-item form row and 3 status columns (`In motion` / `Later` / `Done`).
7. **Companions (`#agents`)**:
   - `Seats`: 5 mascot cards, segmented controls, 17-animal grid.
   - `Models and FinOps`: table scrolls inside `.table-wrap` without widening `.card`.
   - `Time and notifications`: `.select-btn` label & chevron centered within `<= 1.5px`, opened `.select-menu` anchored below trigger (`top ≈ btn.bottom + 6`) inside viewport, ICS `<code>` + `Copy` button, and all 6 channel switch rows (`On` + `Respect focus`) stay strictly inside `.card`.
8. **Global Overlays**: `⌘K CommandPalette` and `CopilotDock` (including `Direct` mode `<Select>` and drafted `.action-card > .grow` `width >= 140px` with `Apply` / `Undo`).
