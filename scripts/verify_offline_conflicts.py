"""Run from Orbit with PYTHONPATH=tests .venv/bin/python -m pytest -qs scripts/verify_offline_conflicts.py.

Synthetic Orbit demo fixture and production snapshot/worker code, without network or real storage.
"""
from datetime import date, timedelta
import json
from pathlib import Path
import subprocess

import pytest

from server import schedule, seed
from server.db import get_db
from test_google_workspace import client, connect  # noqa: F401


@pytest.fixture
def snapshots(client, monkeypatch):
    user = client.get('/api/me').raise_for_status().json()['user']
    assert user['home_timezone'] == 'Asia/Shanghai'
    uid = user['id']
    target = date.today() + timedelta(days=41)
    day = target.isoformat()
    week = (target - timedelta(days=target.weekday())).isoformat()
    ids = {}
    with get_db() as db:
        def add(name, lo, hi, kind='focus'):
            ids[name] = seed.add_block(db, uid, day, lo, hi, name, name, 'human', kind)
        add('google_only', '18:00', '18:08')
        add('both', '18:10', '18:20')
        add('bothMeeting', '18:12', '18:16', 'meeting')
        add('local', '12:00', '12:30')
        add('localMeeting', '12:15', '12:25', 'meeting')
        add('pairA', '11:00', '11:20')
        add('pairB', '11:10', '11:45')
        add('clear', '08:00', '08:15')
        add('preference', '07:00', '07:15')
    # Preserve local conflict sources not deducible from visible blocks.
    monkeypatch.setattr(schedule, 'memory_blocked_windows', lambda db, uid, d, **kw:
                        [(420, 435)] if not kw.get('soft') and d == day else [])
    paths = {'day': '/api/state?schedule_date=' + day,
             'week': '/api/schedule/week?start_date=' + week,
             'month': '/api/schedule/month?month=' + day[:7]}
    def snapshot():
        return {k: client.get(url).raise_for_status().json() for k, url in paths.items()}
    def flags(views):
        def rows(k, v):
            if k == 'day':
                return v['schedule']
            return next(row['blocks'] for row in v['days'] if row['date'] == day)
        return {k: {name: next(b['conflict'] for b in rows(k, v) if b['id'] == bid)
                    for name, bid in ids.items()} for k, v in views.items()}
    connect(client, 'busy', lifetime='session')
    client.post('/api/google/day', json={'day': day, 'zone': 'Asia/Tokyo'}).raise_for_status()
    before = snapshot()
    client.post('/api/google/manage', json={'kind': 'busy', 'action': 'remove'}).raise_for_status()
    after = snapshot()
    current = client.get('/api/state').raise_for_status().json()
    expected = {name: name in ['local', 'pairA', 'pairB', 'both', 'preference'] for name in ids}
    assert all(group == {**expected, 'google_only': True} for group in flags(before).values()), flags(before)
    assert all(group == expected for group in flags(after).values()), flags(after)
    assert current['schedule_date'] != day
    return {'before': before, 'after': after, 'today': current, 'paths': paths, 'day': day,
            'ids': ids, 'local': expected}


def test_busy_snapshot_offline(snapshots):
    result = subprocess.run(['node', str(Path(__file__).with_name('verify_offline_conflicts.cjs'))],
                            text=True, input=json.dumps(snapshots), capture_output=True)
    assert result.returncode == 0, result.stderr
    report = json.loads(result.stdout)
    print(json.dumps(report, ensure_ascii=False))
    assert not report['failed'], report['failed']
