"""Focused, isolated coverage for the personal assistant's local actions."""

import time
from datetime import date, datetime, timedelta
from uuid import uuid4
from zoneinfo import ZoneInfo

from server import agent_brain, assistant_queries, db, followups, seed
from test_assistant_journeys import expense_ref, send, state
from test_orbit_api import app, owner  # noqa: F401,F811


def account(conn, uid):
    return conn.execute('SELECT * FROM users WHERE id=?', (uid,)).fetchone()


def decide(owner, item, choice, expected=200):
    result = owner.post(f"/api/followups/{item['id']}", {'choice': choice, 'version': item['version']})
    assert result.status_code == expected, result.text
    return result.json()


def test_party_calendars_intersect_across_dates_and_hide_private_titles(owner):
    uid = state(owner)['user']['id']
    now = datetime(2027, 1, 14, 10, tzinfo=ZoneInfo('Asia/Shanghai'))
    with db.get_db() as conn:
        user = account(conn, uid)
        alex = conn.execute("SELECT id FROM users WHERE username='alex'").fetchone()[0]
        seed.add_block(conn, uid, '2027-01-16', '02:30', '03:00', '家庭安排', 'Private family plan', 'human', 'meeting')
        seed.add_block(conn, alex, '2027-01-15', '19:00', '19:30', '客户秘密', 'Private client', 'human', 'meeting')
        question = 'Is @alex free at 18:30 on 2027-01-15 London time?'
        reply = assistant_queries.contact_time(conn, user, question, now)
        assert '18:30 is unavailable' in reply['en']
        assert 'Suggested 2027-01-16 03:30–04:00 Asia/Shanghai' in reply['en']
        assert '2027-01-15 19:30–20:00 Europe/London' in reply['en']
        assert reply['en'].count('Alternative ') == 1
        assert all(s not in str(reply) for s in ('Private family plan', 'Private client', '客户秘密'))
        conn.execute('DELETE FROM user_delegation_grants WHERE host_user_id=? AND grantee_user_id=?', (alex, uid))
        reply = assistant_queries.contact_time(conn, user, question, now)
        assert 'only' in reply['en'] and '03:00–03:30 Asia/Shanghai' in reply['en']
        assert 'both calendars' not in reply['en']
        ambiguous = assistant_queries.contact_time(conn, user, 'Is Alex free at 01:30 on 2027-10-31 London time?', now)
        assert 'UTC offset' in ambiguous['en'] and 'Suggested' not in ambiguous['en']
        resolved = assistant_queries.contact_time(conn, user, 'Is Alex free at 01:30 UTC+00:00 on 2027-10-31 London time?', now)
        assert '01:30–02:00 Europe/London (UTC+00:00)' in resolved['en']
        days = assistant_queries.contact_time(conn, user, 'Is Alex free today or tomorrow?', now)
        assert 'Which date' in days['en']


def test_calendar_offers_split_and_next_day_only_when_they_fit(owner):
    uid = state(owner)['user']['id']
    now = datetime(2027, 1, 14, 10, tzinfo=ZoneInfo('Asia/Shanghai'))
    with db.get_db() as conn:
        conn.execute('DELETE FROM schedule_blocks WHERE user_id=?', (uid,))
        conn.execute('DELETE FROM trip_items')
        conn.execute('DELETE FROM companion_memories WHERE user_id=?', (uid,))
        seed.add_block(conn, uid, '2027-01-15', '15:40', '16:20', '插会', 'Meeting', 'human', 'meeting')
        reply = assistant_queries.time_answer(conn, account(conn, uid), '明天下午 3 点到 5 点有 75 分钟的空档吗？', now)
        assert '15:00–15:40 + 16:20–16:55' in reply['zh']
        assert '2027-01-16 15:00–16:15' in reply['zh']
        assert not conn.execute("SELECT 1 FROM schedule_blocks WHERE user_id=? AND date='2027-01-16'", (uid,)).fetchone()


def test_recommendation_rechecks_review_fit_and_only_ignores_soft_preference_once(owner):
    uid = state(owner)['user']['id']
    with db.get_db() as conn:
        user = account(conn, uid)
        now = datetime.now(ZoneInfo(user['home_timezone'])).replace(hour=10, minute=0, second=0, microsecond=0)
        day = now.date().isoformat()
        conn.execute('DELETE FROM schedule_blocks WHERE user_id=?', (uid,))
        conn.execute('DELETE FROM trip_items')
        conn.execute('DELETE FROM triage_items WHERE user_id=?', (uid,))
        conn.execute('DELETE FROM companion_memories WHERE user_id=?', (uid,))
        task = conn.execute("SELECT t.* FROM tasks t JOIN project_members m ON m.project_id=t.project_id "
                            "WHERE m.user_id=? AND m.role IN ('owner','editor') AND t.status!='done' AND t.due_date!='' LIMIT 1", (uid,)).fetchone()
        change = (now.date() + timedelta(days=4)).isoformat()
        card = seed.add_triage(conn, uid, 'action', 'forge', 'milestone_approval', '核对评审', 'Review decision',
                               payload={'task_id': task['id'], 'old_due': task['due_date'], 'new_due': change,
                                        'review_minutes': 12}, pid=task['project_id'])
        rec = assistant_queries.recommendation(conn, user, 20, now)
        assert rec['minutes'] == 12 and rec['triage_id'] == card and change in rec['reason']['en']
        assert assistant_queries.recommendation(conn, user, 20, now, low_energy=True)['minutes'] == 2
        preference = '每天尽量在 10:08-10:50 不排会'
        agent_brain.create_memory(conn, uid, 'tempo', 'schedule_rule', preference)
        rec = assistant_queries.recommendation(conn, user, 20, now)
        assert rec['minutes'] == 2 and rec['preference'] == preference
        assert 'Draft a short reply' in rec['title']['en']
        assert assistant_queries.recommendation(conn, user, 20, now, ignore_preference=True)['minutes'] == 12
        assert assistant_queries.recommendation(conn, user, 20, now)['minutes'] == 2
        seed.add_block(conn, uid, day, '10:06', '10:50', '插会', 'Added meeting', 'human', 'meeting')
        recalculated = assistant_queries.recommendation(conn, user, 20, now, ignore_preference=True)
        assert recalculated['minutes'] == 2 and 'Draft' in recalculated['title']['en']
        agent_brain.create_memory(conn, uid, 'tempo', 'schedule_rule', '每天 10:00-10:05 不排会')
        assert assistant_queries.recommendation(conn, user, 20, now, ignore_preference=True) is None


def test_recommendation_respects_my_upcoming_task_blocks_only(owner):
    peer = state(owner)['user']['id']
    now = datetime(2035, 1, 1, 9, tzinfo=ZoneInfo('Asia/Shanghai'))
    today, tomorrow = now.date().isoformat(), (now.date() + timedelta(days=1)).isoformat()
    with db.get_db() as conn:
        uid = seed.new_user(conn, 'planner', 'Planner', None)
        user = account(conn, uid)
        pid = seed.add_project(conn, uid, 'next-work', '交付', 'Delivery', '', '', '', members=[(peer, 'editor')])
        task = seed.add_task(conn, pid, '核对清单', 'Check list', prio='P0')
        other = seed.add_task(conn, pid, '核对清单', 'Check list', prio='P1')
        theirs = seed.add_block(conn, peer, tomorrow, '08:00', '09:00', '核对清单', 'Check list', 'human', 'focus', task_id=task)
        seed.add_block(conn, uid, today, '08:30', '09:00', '已结束', 'Ended', 'human', 'focus', task_id=task)
        seed.add_block(conn, uid, today, '10:00', '10:30', '巡检', 'Check', 'agent', 'agent_duty', task_id=task)
        seed.add_block(conn, uid, tomorrow, '10:00', '10:30', '未关联', 'No task', 'human', 'meeting')

        def recommended(minutes=60):
            return assistant_queries.recommendation(conn, user, minutes, now)['task_id']

        assert recommended() == task
        later = seed.add_block(conn, uid, today, '15:00', '15:30', '准备', 'Prep', 'human', 'meeting', task_id=task)
        assert recommended() == other
        conn.execute('DELETE FROM schedule_blocks WHERE id=?', (later,))
        assert recommended() == task
        future = seed.add_block(conn, uid, tomorrow, '07:00', '08:00', '准备', 'Prep', 'human', 'focus', task_id=task)
        assert recommended() == recommended(10) == other  # Also skip the short "outline" fallback.
        seed.add_block(conn, uid, tomorrow, '11:00', '11:30', '核对', 'Check', 'human', 'focus', task_id=other)
        assert assistant_queries.recommendation(conn, user, 60, now) is None
        conn.execute('DELETE FROM schedule_blocks WHERE id=?', (future,))
        assert recommended() == task
        assert conn.execute('SELECT task_id FROM schedule_blocks WHERE id=? AND user_id=?', (theirs, peer)).fetchone()[0] == task


def test_explicit_habit_refusal_expires_and_keeps_other_reminders(owner):
    initial = state(owner)
    uid, day = initial['user']['id'], initial['today']
    with db.get_db() as conn:
        habit = seed.add_triage(conn, uid, 'action', 'iggy', 'duty_reminder', '打卡提醒', 'Habit prompt',
                                payload={'duty_key': f'habit_evening:example:{day}'})
        other = seed.add_triage(conn, uid, 'action', 'navi', 'duty_reminder', '护照提醒', 'Passport prompt',
                                payload={'duty_key': f'vault:example:{day}'})
        conn.execute("UPDATE triage_items SET status='snoozed',wake_at=? WHERE id=?", (int(time.time()) + 5000, habit))
    reply = send(owner, '累了，别再提醒打卡。')
    assert '今天的习惯提醒已暂停' in reply['content']['zh']
    assert '未执行任何更改' not in reply['content']['zh']
    send(owner, '累了，别再提醒打卡。')
    with db.get_db() as conn:
        assert conn.execute('SELECT day FROM assistant_pauses WHERE user_id=?', (uid,)).fetchone()[0] == day
        assert conn.execute('SELECT COUNT(*) FROM assistant_followups WHERE user_id=? AND kind=\'relief\'', (uid,)).fetchone()[0] == 1
        assert [row[0] for row in conn.execute('SELECT status FROM triage_items WHERE id IN (?,?) ORDER BY id', (habit, other))] == ['dismissed', 'pending']
    send(owner, '明天别提醒我打卡。')
    with db.get_db() as conn:
        assert conn.execute('SELECT day FROM assistant_pauses WHERE user_id=?', (uid,)).fetchone()[0] == day


def test_repeat_followup_snoozes_offer_per_item_summary(owner):
    send(owner, '帮我跟进设备交接')
    item = state(owner)['followups'][0]
    first = decide(owner, item, 'tomorrow')
    assert 'summary-only' not in [c['value'] for c in first['choices']]
    second = decide(owner, first, 'tomorrow')
    assert 'Next check' in second['detail']['en']
    decide(owner, first, 'summary-only', 409)
    updated = decide(owner, second, 'summary-only')
    assert updated['check_at'] == second['check_at']
    send(owner, '帮我跟进另一项交接')
    with db.get_db() as conn:
        conn.execute('UPDATE assistant_followups SET check_at=1')
        assert followups.due(conn)
        assert not followups.due(conn)
        (notice,) = conn.execute("SELECT title_zh FROM triage_items WHERE kind='followup'").fetchall()
        assert '另一项交接' in notice[0]
    summary = next(row for row in state(owner)['followups'] if row['id'] == item['id'])
    assert 'Ready to review in Today' in summary['detail']['en']


def test_vault_renewal_names_actual_record_and_rechecks_changes(owner):
    today = date.fromisoformat(state(owner)['today'])
    expiry = (today + timedelta(days=35)).isoformat()
    special = owner.post('/api/life/vault', {'kind': 'document', 'title': '公务护照', 'expiry_date': expiry})
    assert special.status_code == 201
    record = special.json()['id']
    reply = send(owner, '公务护照到期了怎么续办？', cabin='life')
    assert expiry in reply['content']['zh'] and '还有 35 天' in reply['content']['zh']
    assert '办理地' in reply['content']['zh'] and '体检' not in reply['content']['zh']
    send(owner, '帮我跟进证照续办', cabin='life')
    assert not state(owner)['followups']
    send(owner, '帮我跟进公务护照续办', cabin='life')
    (item,) = state(owner)['followups']
    assert item['vault_id'] == record and '公务护照' in item['title']['zh'] and '主管机构' in item['detail']['zh']
    with db.get_db() as conn:
        conn.execute('UPDATE life_vault SET title_zh=? WHERE id=?', ('另一本护照', record))
    decide(owner, item, 'complete', 409)
    assert not state(owner)['followups']


def shared_book(owner):
    response = owner.post('/api/ledgers', {'name': 'Test shared', 'kind': 'shared', 'base_currency': 'JPY'})
    assert response.status_code == 201
    return response.json()['id']


def virtual_person(owner, book, name):
    response = owner.post(f'/api/ledgers/{book}/participants', {'display_name': name, 'role': 'editor'})
    assert response.status_code == 201, response.text
    return response.json()['member_key']


def test_named_split_explicitly_confirms_participant_and_handles_paid_refund(owner):
    book = shared_book(owner)
    a = virtual_person(owner, book, '小林')
    b = virtual_person(owner, book, '小林')
    other = virtual_person(owner, book, '小王')
    context = {'cabin': 'ledger', 'page_context': {'ledger_id': book}}
    send(owner, '我垫了车费 1,200 日元，就我和小林分。别发。', **context)
    (item,) = state(owner)['followups']
    assert len(item['choices']) == 2
    assert '600.00' in str(item['choices']) and '小王' not in str(item['choices'])
    assert all(any('@' + key in c['label']['zh'] for c in item['choices']) for key in (a, b))
    send(owner, '改成 1300 日元', expense_ref=expense_ref(item), **context)
    (updated,) = state(owner)['followups']
    decide(owner, item, item['choices'][0]['value'], 409)
    selection = next(c['value'] for c in updated['choices'] if '@' + a in c['label']['zh'])
    assert '650.00' in str(updated['choices'])
    decide(owner, updated, selection)
    path = f'/api/ledgers/{book}/entries'
    entry, = next(row for row in state(owner)['ledgers'] if row['id'] == book)['entries']
    assert entry['amount'] == 1300 and set(entry['beneficiaries']) == {'avery', a}
    assert owner.post(path, {'entry_type': 'settlement', 'amount': 650, 'currency': 'JPY',
                             'payer_key': a, 'beneficiaries': ['avery'], 'title': 'Repayment'}).status_code == 201
    refund = f"{path}/{entry['id']}/refund"
    assert owner.post(refund, {'amount': 300}).status_code == 201
    assert owner.post(refund, {'amount': 300}).status_code == 409
    ledger = next(row for row in state(owner)['ledgers'] if row['id'] == book)
    transfer, = ledger['settlements']
    assert (transfer['from_key'], transfer['to_key'], transfer['amount_base']) == ('avery', a, 150)
    shares = {p['member_key']: p['owed_base'] for p in ledger['participants']}
    assert shares[b] == shares[other] == 0
    reply = send(owner, '这个账本还有谁没结清？', **context)
    assert '150.00' in reply['content']['en']


def test_unclear_payer_and_changed_participant_do_not_post(owner):
    book = shared_book(owner)
    key = virtual_person(owner, book, 'Lin')
    context = {'cabin': 'ledger', 'page_context': {'ledger_id': book}}
    reply = send(owner, '记一笔车费 1200 日元，我和 Lin 平摊。', **context)
    assert '实际由谁支付' in reply['content']['zh'] and not state(owner)['followups']
    forwarded = send(owner, '转发：我付了车费 1200 日元，我和 Lin 平摊。', **context)
    assert '实际由谁支付' in forwarded['content']['zh'] and not state(owner)['followups']
    send(owner, 'I paid 1200 JPY for a ride, split with Lin.', **context)
    (item,) = state(owner)['followups']
    (choice,) = item['choices']
    with db.get_db() as conn:
        conn.execute('UPDATE ledger_participants SET display_name=? WHERE ledger_id=? AND member_key=?', ('Other', book, key))
    decide(owner, item, choice['value'], 409)
    target = next(row for row in state(owner)['ledgers'] if row['id'] == book)
    assert target['entries'] == []
    reply = send(owner, '记一笔车费退款 300 日元', **context)
    assert '原支出' in reply['content']['zh']


def test_confirmed_payer_and_explicit_split_can_exclude_the_sender(owner):
    book = shared_book(owner)
    payer = virtual_person(owner, book, 'Lin')
    other = virtual_person(owner, book, 'Mo')
    context = {'cabin': 'ledger', 'page_context': {'ledger_id': book}}
    send(owner, 'Lin paid 1200 JPY, split between Lin and Mo.', **context)
    (item,) = state(owner)['followups']
    (choice,) = item['choices']
    assert 'Mo → Lin (JPY 600.00 each)' in choice['label']['en']
    decide(owner, item, choice['value'])
    entry, = next(row for row in state(owner)['ledgers'] if row['id'] == book)['entries']
    assert entry['payer_key'] == payer and set(entry['beneficiaries']) == {payer, other}


def test_repeated_snooze_can_stay_in_today_and_wake_manually(owner):
    uid = state(owner)["user"]["id"]
    with db.get_db() as conn:
        item = seed.add_triage(conn, uid, "action", "navi", "personal_reminder", "复查", "Review")
    path = f"/api/triage/{item}"
    quiet = {"action":"snooze", "summary_only":True}
    assert owner.post(path+"/decide", quiet).status_code == 422
    for i in (1, 2):
        assert owner.post(path+"/decide", {"action":"snooze"}).status_code == 200
        assert owner.post(path+"/wake", {}).status_code == 200
        assert next(r for r in state(owner)["triage"] if r["id"] == item)["snooze_count"] == i
    assert owner.post(path+"/decide", quiet).status_code == 200
    row = next(r for r in state(owner)["snoozed"] if r["id"] == item)
    assert not row["wake_on_focus"] and row["wake_at"] is None
    assert owner.post(path+"/wake", {}).json()["status"] == "pending"


def test_fare_without_payer_keeps_private_draft_until_explicit_confirmation(owner):
    before = state(owner)['ledgers']
    text = '我到京都了，机场快线 1200 日元，提醒我一小时后联系 Lin，别发到群里。'
    sent = send(owner, text, cabin='trips')
    assert '待记费用' in sent['content']['zh']
    draft, = state(owner)['followups']
    assert '1200' in draft['title']['zh']
    assert any(r['title']['zh'] == '联系 Lin' for r in state(owner)['snoozed'])
    send(owner, '记到个人账本', cabin='trips', expense_ref=expense_ref(draft))
    assert state(owner)['ledgers'] == before
    send(owner, '记到个人账本，我付', cabin='trips', expense_ref=expense_ref(draft))
    saved, = state(owner)['followups']
    assert saved['id'] == draft['id'] and saved['status'] == 'done'


def test_voice_handoff_request_and_confirmation_recovery(owner):
    request_id = uuid4().hex
    # Final text from a corrected, reviewed call. No outbound clause remains.
    text = "我到大阪了，帮我记一下机场大巴 1300 日元，我自己付。"
    before = state(owner)
    sent = send(owner, text, request_id=request_id)
    receipt = owner.get("/api/chat/requests/"+request_id).json()
    assert receipt["status"] == "done" and receipt["messages"][-1]["id"] == sent["id"]
    assert send(owner, text, request_id=request_id)["id"] == sent["id"]
    pending, = state(owner)["followups"]
    assert "1300" in pending["title"]["zh"]
    assert before["ledgers"] == state(owner)["ledgers"]
    confirm_id = uuid4().hex
    ref = expense_ref(pending)
    confirmed = send(owner, "记到个人账本", request_id=confirm_id, expense_ref=ref)
    assert send(owner, "记到个人账本", request_id=confirm_id, expense_ref=ref)["id"] == confirmed["id"]
    changed = owner.post("/api/chat/send", {"message": "记到个人账本", "request_id": confirm_id,
                                            "expense_ref": {**ref, "version": ref["version"] + 1}})
    assert changed.status_code == 409
    ledger = next(b for b in state(owner)["ledgers"] if b["kind"]=="personal")
    assert len([e for e in ledger["entries"] if e["currency"]=="JPY" and e["amount"]==1300])==1
    with db.get_db() as conn:
        assert not conn.execute("SELECT 1 FROM direct_notification_queue").fetchone()


def test_busy_day_chat_to_receipts(owner, monkeypatch):
    """One login, one review, an interruption, a quiet evening, and tomorrow."""
    initial = state(owner)
    uid = initial['user']['id']
    day = date.fromisoformat(initial['today'])
    tomorrow = (day + timedelta(days=1)).isoformat()
    change = (day + timedelta(days=7)).isoformat()

    class Morning(datetime):
        @classmethod
        def now(cls, tz=None):
            return cls(day.year, day.month, day.day, 9, tzinfo=ZoneInfo('Asia/Shanghai')).astimezone(tz)

    monkeypatch.setattr(assistant_queries, 'datetime', Morning)
    with db.get_db() as conn:
        conn.execute('DELETE FROM schedule_blocks WHERE user_id=?', (uid,))
        conn.execute('DELETE FROM trip_items')
        conn.execute('DELETE FROM triage_items WHERE user_id=?', (uid,))
        conn.execute('DELETE FROM companion_memories WHERE user_id=?', (uid,))
        task = conn.execute("SELECT t.* FROM tasks t JOIN project_members m ON m.project_id=t.project_id "
                            "WHERE m.user_id=? AND m.role IN ('owner','editor') AND t.status!='done' AND t.due_date!='' LIMIT 1", (uid,)).fetchone()
        seed.add_triage(conn, uid, 'action', 'forge', 'milestone_approval', '核对评审', 'Review decision',
                        payload={'task_id': task['id'], 'old_due': task['due_date'], 'new_due': change,
                                 'review_minutes': 12}, pid=task['project_id'])
        seed.add_block(conn, uid, tomorrow, '09:30', '10:00', '复核报告', 'Review report', 'human', 'meeting')

    def turn(text):
        key = uuid4().hex
        result = send(owner, text, request_id=key, cabin='triage')
        receipt = owner.get('/api/chat/requests/' + key).json()
        assert receipt['status'] == 'done' and receipt['messages'][-1]['id'] == result['id']
        return result['content']['zh']

    first = turn('我只有 20 分钟，先做什么？')
    assert '12 分钟' in first and change in first
    with db.get_db() as conn:
        seed.add_block(conn, uid, day.isoformat(), '09:08', '10:00', '插会', 'Meeting', 'human', 'meeting')
    reduced = turn('我只有 20 分钟，先做什么？')
    assert '2 分钟' in reduced and '12 分钟' not in reduced and '简短回复' in reduced
    assert '今天的习惯提醒已暂停' in turn('累了，别再提醒打卡。')
    assert '复核报告' in turn('收工了，明天第一件事是什么？')
    with db.get_db() as conn:
        assert conn.execute('SELECT day FROM assistant_pauses WHERE user_id=?', (uid,)).fetchone()[0] == day.isoformat()
        assert conn.execute('SELECT due_date FROM tasks WHERE id=?', (task['id'],)).fetchone()[0] == task['due_date']


def test_home_work_chat_recomputes_after_calendar_change_and_revocation(owner):
    initial = state(owner)
    uid = initial['user']['id']
    date1 = date.fromisoformat(initial['today']) + timedelta(days=24)
    date2 = date1 + timedelta(days=1)
    london = ZoneInfo('Europe/London')
    with db.get_db() as conn:
        alex = conn.execute("SELECT id FROM users WHERE username='alex'").fetchone()[0]
        moment = datetime.combine(date1, datetime.min.time(), london).replace(hour=18, minute=30)
        home = moment.astimezone(ZoneInfo(initial['user']['home_timezone']))
        seed.add_block(conn, uid, home.date().isoformat(), home.strftime('%H:%M'),
                       (home + timedelta(minutes=30)).strftime('%H:%M'),
                       '私事甲', 'Private home title', 'human', 'meeting')
        seed.add_block(conn, alex, date1.isoformat(), '19:00', '19:30', '私事乙', 'Private work title', 'human', 'meeting')
    def check(day):
        key = uuid4().hex
        reply = send(owner, f'Is @alex free at 18:30 on {day} London time?', request_id=key)
        assert owner.get('/api/chat/requests/' + key).json()['status'] == 'done'
        assert reply['action'] is None
        assert not any(marker in str(reply['content']) for marker in ('私事甲','私事乙','Private home title','Private work title'))
        return reply['content']['en']
    original = check(date1)
    assert '19:30' in original and 'both Orbit calendars' in original and 'Draft reply' in original
    updated = check(date2)
    assert f'{date2} 18:30' in updated and str(date1) not in updated
    with db.get_db() as conn:
        conn.execute('DELETE FROM user_delegation_grants WHERE host_user_id=? AND grantee_user_id=?', (alex, uid))
    own = check(date1)
    assert 'only' in own and 'both Orbit calendars' not in own and '19:00' in own
    assert not state(owner)['followups']
