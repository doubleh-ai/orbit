"""Check local Chrome timing reports produced by verify_startup_journey.py --runs 3 --output FILE.

Run on an idle host. This measures time to a usable control, not production
latency, model response time or the time a human takes to finish a task.
"""
import argparse
import json
import math
from itertools import product
from pathlib import Path
from statistics import median


def check(report):
    checks, errors = [], []
    for width, network, page in product((390, 1440), ("local", "slow"), ("login", "today")):
        key = f"{width}-{network}-{page}"
        samples = report.get(key, {}).get("samples", [])
        if len(samples) < 3:
            errors.append(f"{key}: need at least three fresh samples")
            continue
        startup = 1500 if network == "slow" else 300
        limits = {f"{page}_ms": startup}
        if page == "today":
            limits.update(launcher_ms=startup, navi_ms=100, reopened_ms=100, work_ms=300, back_ms=100)
            if any(s.get("covered_frames") != 0 for s in samples):
                errors.append(f"{key}: blocked input or missing frame count")
        for field, limit in limits.items():
            values = [s.get(field) for s in samples]
            if not all(type(v) in (int, float) and math.isfinite(v) and v >= 0 for v in values):
                errors.append(f"{key}: missing or invalid {field}")
                continue
            value = median(values)
            checks.append(dict(case=key, field=field, samples=len(values), median=value, limit=limit))
            if value > limit:
                errors.append(f"{key}: {field} median {value} exceeds {limit}")
    return {"ok": not errors, "errors": errors, "checks": checks}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("report", type=Path)
    result = check(json.loads(parser.parse_args().report.read_text(encoding="utf-8")))
    print(json.dumps(result, indent=2))
    raise SystemExit(0 if result["ok"] else 1)
