"""Static UI hygiene, i18n completeness, and CSS layout invariant checker for Orbit."""

from __future__ import annotations

import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
WEB_SRC = ROOT / "web" / "src"
EMOJI_RE = re.compile("[\U0001F300-\U0001FAFF\u2600-\u27BF\u2B50\u2B55]")
BANNED_COMPANION_TERM = "\u5e55\u50da"
GRID_TRACKS_RE = re.compile(r"grid-template(?:-columns|-rows)?\s*:\s*([^;{}]+)")
MINMAX_RE = re.compile(r"minmax\([^()]*\)")
BARE_FR_RE = re.compile(r"(?<![\w.-])1fr\b")


def run_checks() -> list[str]:
    errors: list[str] = []

    # 1. Zero colorful Unicode emojis & zero legacy banned terms
    paths = [*WEB_SRC.rglob("*"), *(ROOT / "server").rglob("*")]
    for path in sorted(paths):
        if not path.is_file() or path.suffix not in {".ts", ".tsx", ".css", ".py", ".js", ".html", ".json", ".svg"}:
            continue
        text = path.read_text(encoding="utf-8")
        if EMOJI_RE.search(text):
            errors.append(f"emoji found in {path.relative_to(ROOT)}")
        if BANNED_COMPANION_TERM in text:
            errors.append(f"legacy companion terminology found in {path.relative_to(ROOT)}")

    # 2. CSS Grid safety: disallow bare `1fr` tracks (must use `minmax(0, 1fr)`)
    css_path = WEB_SRC / "styles" / "prism-design.css"
    css = css_path.read_text(encoding="utf-8")
    for style_path in sorted((WEB_SRC / "styles").rglob("*.css")):
        style = style_path.read_text(encoding="utf-8")
        for match in GRID_TRACKS_RE.finditer(style):
            if BARE_FR_RE.search(MINMAX_RE.sub("", match[1])):
                idx = style.count("\n", 0, match.start()) + 1
                errors.append(f"unsafe bare 1fr grid track in {style_path.name}:{idx}: {match[0][:100]}")

    # 3. Timeline HOUR_PX lockstep between ScheduleView.tsx and prism-design.css
    sched = (WEB_SRC / "components" / "ScheduleView.tsx").read_text(encoding="utf-8")
    m_ts = re.search(r"const\s+HOUR_PX\s*=\s*(\d+)\s*;", sched)
    m_css = re.search(r"\.tl-tracks\s*\{[^}]*transparent\s+(\d+)px\)", css)
    if not m_ts or not m_css or m_ts.group(1) != m_css.group(1):
        errors.append(
            f"timeline HOUR_PX mismatch: ScheduleView={m_ts.group(1) if m_ts else None} vs CSS={m_css.group(1) if m_css else None}"
        )

    # 4. i18n completeness: every static t("key") call resolves in dictionary.ts
    dict_text = (WEB_SRC / "i18n" / "dictionary.ts").read_text(encoding="utf-8")
    defined = set(re.findall(r"^\s+([A-Za-z_0-9]+):\s*\{\s*zh:", dict_text, re.M))
    used: set[str] = set()
    for path in WEB_SRC.rglob("*.tsx"):
        src = path.read_text(encoding="utf-8")
        used |= set(re.findall(r'\bt\("([A-Za-z_0-9]+)"', src))
        used |= set(re.findall(r'key:\s*"([A-Za-z_0-9]+)"', src))
    for g in ("global", "areas", "crew"):
        used.add(f"group_{g}")
    for g in ("shadow", "copilot", "autopilot"):
        used.add(f"gear_{g}")
    for r in ("owner", "editor", "viewer"):
        used.add(f"role_{r}")
    missing = sorted(used - defined)
    if missing:
        errors.append(f"missing i18n keys: {missing}")

    # 5. Anti-crushing flex-basis, single-line pill, and unified <Select> invariants
    for sel in (r"\.badge\s*\{[^}]*\}", r"\.chip\s*\{[^}]*\}"):
        m = re.search(sel, css)
        if not m or "white-space: nowrap" not in m.group(0):
            errors.append(f"missing 'white-space: nowrap' in {sel} of prism-design.css")
    m_head = re.search(r"\.proj-head\s*>\s*\.grow,\s*\.trip-head\s*>\s*\.grow\s*\{[^}]*flex:\s*1\s+1\s+(\d+)px", css)
    if not m_head or int(m_head.group(1)) < 200:
        errors.append("missing non-zero flex-basis (>=200px) on '.proj-head > .grow, .trip-head > .grow'")
    for path in sorted((WEB_SRC / "components").glob("*.tsx")):
        if "<select" in path.read_text(encoding="utf-8"):
            errors.append(f"raw <select> found in {path.relative_to(ROOT)} (use <Select> from ui.tsx)")

    # 6. i18n placeholder interpolation check: every t("key", ...) passes all required {var} placeholders
    entry_re = re.compile(r'^\s*([A-Za-z0-9_]+):\s*\{\s*zh:\s*"([^"]*)",\s*en:\s*"([^"]*)"\s*\}', re.M)
    placeholders: dict[str, set[str]] = {}
    for m in entry_re.finditer(dict_text):
        key, zh_val, en_val = m.group(1), m.group(2), m.group(3)
        vars_zh = set(re.findall(r"\{([A-Za-z0-9_]+)\}", zh_val))
        vars_en = set(re.findall(r"\{([A-Za-z0-9_]+)\}", en_val))
        if vars_zh != vars_en:
            errors.append(f"i18n placeholder mismatch in dictionary.ts for '{key}': zh={sorted(vars_zh)} en={sorted(vars_en)}")
        if vars_zh or vars_en:
            placeholders[key] = vars_zh | vars_en
    call_re = re.compile(r'\bt\(\s*["\']([A-Za-z0-9_]+)["\']\s*(?:,\s*\{([^}]*)\})?\s*\)')
    for path in sorted(WEB_SRC.rglob("*.ts*")):
        if path.name == "dictionary.ts":
            continue
        for idx, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
            for m in call_re.finditer(line):
                key, args_raw = m.group(1), m.group(2)
                req = placeholders.get(key)
                if not req:
                    continue
                if args_raw is None:
                    errors.append(f"missing i18n vars in {path.relative_to(ROOT)}:{idx}: t('{key}') requires {sorted(req)}")
                else:
                    passed = {
                        (part.split(":", 1)[0].strip() if ":" in part else part.strip())
                        for part in args_raw.split(",")
                        if part.strip()
                    }
                    missing_vars = sorted(req - passed)
                    if missing_vars:
                        errors.append(
                            f"wrong i18n vars in {path.relative_to(ROOT)}:{idx}: t('{key}') missing {missing_vars}"
                        )

    return errors


def main() -> int:
    errs = run_checks()
    if errs:
        for e in errs:
            print(f"ERROR: {e}", file=sys.stderr)
        return 1
    print("ORBIT_UI_HYGIENE_OK")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
