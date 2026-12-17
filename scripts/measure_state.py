"""Measure /api/state on small and large private accounts in a disposable local database.

Run with .venv/bin/python scripts/measure_state.py. No production data or network.
"""
import argparse
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
import gzip
import json
import os
from pathlib import Path
import sqlite3
from statistics import median
import sys
from tempfile import TemporaryDirectory
from time import perf_counter, sleep
from unittest.mock import patch

from fastapi.testclient import TestClient

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))


def populate(client, username, units):
    from server import db as database, ledger, seed

    result = client.post("/api/auth/register", json={
        "username": username, "password": "isolated-synthetic", "timezone": "Asia/Shanghai",
    })
    assert result.is_success, result.status_code
    with database.get_db() as db:
        user = dict(db.execute("SELECT * FROM users WHERE username=?", (username,)).fetchone())
        uid = user["id"]
        projects = [seed.add_project(db, uid, f"{username}-{i}", f"项目 {i}", f"Project {i}", "", "", "")
                    for i in range(units)]
        for i in range(max(1, units // 4)):
            trip = seed.add_project(db, uid, f"{username}-trip-{i}", "行程", "Trip", "", "", "",
                                    domain="trip", start="2025-01-01", end="2025-01-10")
            for j in range(20):
                seed.add_trip_item(db, trip, "activity", "游览", "Visit", day=j % 10 + 1)
                seed.add_trip_expense(db, trip, username, 10, "CNY", "other", "门票", "Ticket", user_id=uid)
        ledger.ensure_ledgers_synced(db, user)
        lid = db.execute("SELECT id FROM ledgers WHERE owner_id=? AND project_id IS NULL", (uid,)).fetchone()[0]
        for i in range(30 * units):
            tid = seed.add_task(db, projects[i % units], f"任务 {i}", f"Task {i}", status="done" if i % 5 else "backlog")
            db.execute("INSERT INTO focus_sessions(id,user_id,task_id,title,started_at,ended_at,created_at) "
                       "VALUES(?,?,?,'Focus','2025-02-01T01:00:00Z','2025-02-01T01:25:00Z','2025-02-01T01:25:00Z')",
                       (f"f-{tid}", uid, tid))
        db.executemany(
            "INSERT INTO ledger_entries(ledger_id,payer_key,amount,amount_base,title_zh,title_en,spent_date,created_by_user_id,created_at) "
            "VALUES (?,?,12,12,'午餐','Lunch','2025-01-03',?,?)", ((lid, username, uid, i) for i in range(100 * units)))
        db.executemany(
            "INSERT INTO network_contacts(owner_id,display_name,notes,created_at,updated_at) VALUES(?,?,?,1,1)",
            ((uid, f"Contact {i}", username) for i in range(25 * units)))
        db.executemany(
            "INSERT INTO agent_messages(user_id,project_id,mode,sender_kind,content_zh,content_en,created_at) "
            "VALUES(?,?,'router','agent',?,?,?)",
            ((uid, projects[i % units], username + " 记录" * 32, "Message " * 32, i) for i in range(200 * units)))
    return user


def fetch(client):
    start = perf_counter()
    response = client.get("/api/state")
    elapsed = perf_counter() - start
    assert response.is_success, response.status_code
    return round(elapsed * 1000, 1), response


def measure(client, user, repeats):
    from server import app

    timings = []
    cold, _ = fetch(client)
    for _ in range(repeats):
        elapsed, response = fetch(client)
        timings.append(elapsed)
    data = response.json()
    assert data["user"]["username"] == user["username"]
    assert all(x["notes"] == user["username"] for x in data["connections"]["external_contacts"])
    assert len(data["messages"]) == 60
    sizes = {k: len(json.dumps(value, ensure_ascii=False, separators=(",", ":")).encode()) for k, value in data.items()}
    direct, encoding = [], []
    for _ in range(repeats):
        start = perf_counter()
        snapshot = app._state_snapshot(None, None, {"user": user})
        built = perf_counter()
        app.JSONResponse(snapshot)
        encoding.append(round((perf_counter() - built) * 1000, 1))
        direct.append(round((built - start) * 1000, 1))
    # Instrument a separate request so expanded SQLite trace text does not skew latencies.
    sql = Counter()
    connect = sqlite3.connect
    def traced(*args, **kwargs):
        conn = connect(*args, **kwargs)
        conn.set_trace_callback(lambda s: sql.update([" ".join(s.split())[:60]]))
        return conn
    with patch.object(sqlite3, "connect", traced):
        fetch(client)
    print(json.dumps({
        "account": user["username"], "first_ms": cold, "asgi_median_ms": median(timings),
        "handler_median_ms": median(direct), "encode_median_ms": median(encoding),
        "sql_count": sum(sql.values()), "repeated_sql": sql.most_common(4),
        "bytes": len(response.content), "gzip_bytes": len(gzip.compress(response.content, 6)),
        "largest_sections_bytes": dict(Counter(sizes).most_common(6)),
    }, ensure_ascii=False), flush=True)


def run(repeats, scale, distinct, lag_ms):
    from server import app, db

    db.init_db()
    small, large = TestClient(app.app), TestClient(app.app)
    light = populate(small, "lightfixture", 1)
    heavy = populate(large, "heavyfixture", scale)
    measure(small, light, repeats)
    measure(large, heavy, repeats)
    bulk = [(large, heavy)]
    for index in range(2):
        if distinct:
            another = TestClient(app.app)
            bulk.append((another, populate(another, f"activefixture{index}", scale)))
        else:
            bulk.append((large, heavy))
    users = bulk + [(small, light)]
    rounds = []
    with ThreadPoolExecutor(max_workers=4) as workers:
        for _ in range(repeats):
            jobs = [workers.submit(fetch, client) for client, _ in bulk]
            sleep(lag_ms / 1000)
            jobs.append(workers.submit(fetch, small))
            times = [job.result() for job in jobs]
            for (_, response), (_, expected) in zip(times, users):
                state = response.json()
                assert state["user"]["id"] == expected["id"]
                units = 1 if expected is light else scale
                personal = next(b for b in state["ledgers"] if b["project_id"] is None)
                assert personal["total_base"] == 1200 * units
                assert len(personal["entries"]) == min(100 * units, app._STATE_PREVIEW)
                assert len(state["connections"]["external_contacts"]) == 25 * units
                assert all(c["notes"] == expected["username"] for c in state["connections"]["external_contacts"])
                assert all(m["content"]["zh"].startswith(expected["username"]) for m in state["messages"])
            rounds.append([ms for ms, _ in times])
    print(json.dumps({"distinct_heavy": distinct, "light_delay_ms": lag_ms, "rounds_ms": rounds,
                      "heavy_median_ms": median(ms for row in rounds for ms in row[:3]),
                      "light_median_ms": median(row[3] for row in rounds),
                      "last_heavy_ms": median(max(row[:3]) for row in rounds)}))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--repeats", type=int, default=3)
    parser.add_argument("--scale", type=int, default=40, help="30 tasks, 200 messages, 25 contacts and 100 entries per unit")
    parser.add_argument("--distinct", action="store_true", help="Use three separate heavy accounts instead of three tabs")
    parser.add_argument("--lag-ms", type=int, default=30, help="Start the light request this many ms after the heavy ones")
    args = parser.parse_args()
    with TemporaryDirectory(prefix="orbit-state-") as directory, patch.dict(
        os.environ, {"ORBIT_DATA_DIR": directory, "ORBIT_DEMO": "1", "ORBIT_HEARTBEAT_SEC": "0"}, clear=True
    ), patch("urllib.request.urlopen", side_effect=AssertionError("offline only")):
        run(max(1, args.repeats), max(1, args.scale), args.distinct, max(0, args.lag_ms))
