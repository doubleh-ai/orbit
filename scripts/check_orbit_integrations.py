"""Check integration configuration from the service environment and encrypted Ops settings and emit redacted JSON."""

import argparse
import json
import sys
from pathlib import Path

from fastapi import HTTPException

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from server import config, google_link, orbit_call


def report():
    demo = config.demo_enabled()
    callback = google_link.callback_issues()
    if not google_link.enabled():
        callback["ORBIT_GOOGLE_ENABLED"] = "disabled"
    encryption = google_link.token_key_issues()
    picker = google_link.picker_issues()
    voice = orbit_call.realtime_issues()

    def result(issues, blocked_by=()):
        return {"ready": not (issues or blocked_by), "issues": issues, "blocked_by": list(blocked_by)}

    demo_block = ["demo_mode"] if demo else []
    oauth_block = demo_block + (["google_token_encryption"] if encryption else [])
    return {
        "google_callback": result(callback, oauth_block),
        "google_picker": result(picker, (["google_callback"] if callback or oauth_block else [])),
        "google_token_encryption": result(encryption),
        "realtime_voice": result(voice, demo_block),
    }


def main():
    parser = argparse.ArgumentParser(description=(
        "Check effective Orbit settings without opening the database or making requests. "
        "Exit 0 when all four checks pass, or 1 when any check is incomplete, including optional Picker or voice."
    ))
    if parser.parse_known_args()[1]:
        parser.exit(2, "Unexpected arguments. Run with --help.\n")
    try:
        checks = report()
    except HTTPException:
        checks = {key: {"ready": False, "issues": {}, "blocked_by": ["integration_locked"]}
                  for key in ("google_callback", "google_picker", "google_token_encryption", "realtime_voice")}
    print(json.dumps(checks, indent=2, sort_keys=True))
    return 0 if all(item["ready"] for item in checks.values()) else 1


if __name__ == "__main__":
    raise SystemExit(main())
