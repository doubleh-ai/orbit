"""Render the supplied Orbit app vectors in Chrome at the platform sizes.

The 32, 192 and 512px originals live beside the SVGs. Render only system masks.
Leave the adaptive, transparent versions for in-app use and browser tabs.
"""

from pathlib import Path

from playwright.sync_api import sync_playwright

from ui_viewport_gate import _launch_browser

ICONS = Path(__file__).resolve().parents[1] / "web/public/icons"
TARGETS = {
    "icon-maskable-512.png": (512, .74, 0),
    "apple-touch-icon.png": (180, 1, 0),
}


def main():
    with sync_playwright() as playwright:
        browser = _launch_browser(playwright)
        page = browser.new_page(color_scheme="dark", device_scale_factor=1)
        for color, prefix in (("jade", ""), ("dusk", "dusk-")):
            source = (ICONS / f"{color}-app.svg").read_text()
            for name, (size, scale, radius) in TARGETS.items():
                page.set_viewport_size({"width": size, "height": size})
                page.set_content("<style>body {margin:0} svg {display:block;width:100%;height:auto}</style>" + source)
                # The two approved marks have different rotations and clearances.
                # Scale around the native origin to keep both stars in the safe circle.
                page.locator("svg").evaluate("""(svg, {scale, radius}) => {
                    svg.querySelector(":scope > rect").setAttribute("rx", radius);
                    for (const group of svg.querySelectorAll(":scope > g")) {
                        group.setAttribute("transform", "scale(" + scale + ")");
                    }
                }""", {"scale": scale, "radius": radius})
                page.screenshot(path=str(ICONS / (prefix + name)), omit_background=bool(radius))
        browser.close()


if __name__ == "__main__":
    main()
