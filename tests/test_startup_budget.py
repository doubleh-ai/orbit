"""Timing limits apply to each screen and network separately."""
from itertools import product

from scripts.check_startup_budget import check


def report():
    sample = dict(login_ms=200, today_ms=300, launcher_ms=300, navi_ms=50,
                  reopened_ms=100, work_ms=300, back_ms=70, covered_frames=0)
    return {f"{width}-{network}-{page}": {"samples": [sample.copy() for _ in range(3)]}
            for width, network, page in product((390, 1440), ("local", "slow"), ("login", "today"))}


def test_each_median_is_recomputed_from_raw_samples():
    data = report()
    group = data["390-slow-today"]
    group["median"] = {"today_ms": 500}
    group["samples"][0]["today_ms"] = 1501
    group["samples"][1]["today_ms"] = 1500
    assert check(data)["ok"]
    group["samples"][1]["today_ms"] += 1
    assert not check(data)["ok"]


def test_one_blocked_frame_fails_even_when_medians_pass():
    data = report()
    data["1440-local-today"]["samples"][1]["covered_frames"] = 1
    assert not check(data)["ok"]


def test_missing_evidence_cannot_pass():
    data = report()
    del data["390-slow-today"]
    data["1440-local-login"]["samples"].pop()
    data["390-local-today"]["samples"][0]["work_ms"] = float("nan")
    del data["1440-slow-today"]["samples"][2]["navi_ms"]
    assert len(check(data)["errors"]) == 4
