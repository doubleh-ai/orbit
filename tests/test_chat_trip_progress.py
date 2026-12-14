import json
from datetime import UTC, datetime

from server import db, timezones, trip_progress, trip_status
from test_v0171_coop_fixes import _setup
from test_workspace_tools import gateway


def _clock(monkeypatch, instant):
    class Clock(datetime):
        current = instant

        @classmethod
        def now(cls, tz=None):
            return cls.current.astimezone(tz)

    monkeypatch.setattr(timezones, "datetime", Clock)
    return Clock


def _flight(actor, pid, traveler, badge, start, end, **fields):
    response = actor.post(f"/api/trips/{pid}/ingest/commit", {
        "kind": "transit", "title_zh": "PVG → CTS", "badge": badge, "day_index": 1,
        "start_time": start, "end_time": end, "travelers": [traveler], **fields,
    })
    assert response.status_code == 201, response.text


def _send(actor, text, **context):
    response = actor.post("/api/chat/send", {"message": text, **context})
    assert response.status_code == 200, response.text
    message = response.json()["messages"][-1]
    assert message["action"] is None
    return message


def test_trip_progress_in_real_chat_respects_reader_and_scheduled_times(tmp_path, monkeypatch):
    maya, jo, pid = _setup(tmp_path, monkeypatch)
    future = jo.post("/api/projects", {"name": "Future itinerary", "domain": "trip", "start_date": "2031-05-01",
                                       "end_date": "2031-05-02", "timezone": "Asia/Tokyo"})
    assert future.status_code in (200, 201)
    _flight(maya, pid, "mayademo", "MU111", "23:50", "03:00", day_offset=1)
    _flight(maya, pid, "jodemo", "MU222", "08:15", "12:20")
    activity = maya.post(f"/api/trips/{pid}/items", {
        "kind": "activity", "title": "Shared museum", "day_index": 2, "start_time": "09:00", "travelers": [],
    })
    assert activity.status_code == 201, activity.text
    clock = _clock(monkeypatch, datetime(2031, 4, 10, 17, tzinfo=UTC))

    maya_msg = _send(maya, "What is my trip progress?", cabin="trips", project_id=pid,
                     page_context={"project_id": pid, "traveler": "jodemo"})
    en = maya_msg["content"]["en"]
    assert "MU111" in en and "MU222" not in en
    assert "scheduled transit window" in en and "2031-04-11 03:00 (Asia/Tokyo)" in en
    assert "Shared museum" in en and "no verified departure, arrival or current location" in en
    assert maya_msg["meta"]["reply_kind"] == "grounded_qa" and maya_msg["meta"]["citations"]

    jo_msg = _send(jo, "Have I landed yet?")
    en = jo_msg["content"]["en"]
    assert "MU222" in en and "MU111" not in en and "has passed" in en
    assert f"行程 #{pid}" in jo_msg["meta"]["citations"]
    clock.current = datetime(2031, 4, 10, 18, 1, tzinfo=UTC)
    stream = maya.post("/api/chat/stream", {"message": "我到北海道了吗？", "project_id": pid, "cabin": "trips"})
    assert stream.status_code == 200
    events = [json.loads(line[6:]) for line in stream.text.splitlines() if line.startswith("data: ")]
    delivered = "".join(event["text"] for event in events if event["type"] == "delta")
    assert "MU111" in delivered and "计划抵达时间" in delivered and "已过" in delivered
    assert "Orbit 没有核实实际起降或当前位置" in delivered


def test_user_report_is_scoped_to_its_chat_and_never_becomes_verified(tmp_path, monkeypatch):
    maya, jo, pid = _setup(tmp_path, monkeypatch)
    now = datetime(2031, 4, 11, tzinfo=UTC)
    _clock(monkeypatch, now)
    _flight(maya, pid, "mayademo", "MU111", "08:00", "12:00")
    # Set only this user-authored message timestamp to the fixture's travel clock.
    reported = _send(maya, "我已经到达北海道了，Orbit 为什么没看到？", cabin="trips", project_id=pid)
    assert "你在聊天中报备已抵达北海道" in reported["content"]["zh"]
    assert "没有核实实际起降或当前位置" in reported["content"]["zh"]
    with db.get_db() as conn:
        conn.execute("UPDATE agent_messages SET created_at=? WHERE id=?", (int(now.timestamp()), reported["id"] - 1))
    followup = _send(maya, "Have I arrived yet?", cabin="trips", project_id=pid)
    assert "You reported arriving at 北海道" in followup["content"]["en"]
    peer = _send(jo, "Have I arrived yet?", cabin="trips", project_id=pid)
    assert "北海道" not in peer["content"]["zh"] and "报备" not in peer["content"]["zh"]


def test_conversational_arrival_report_and_questions(tmp_path, monkeypatch):
    for message, place in (
        ("我已经到北海道了", "北海道"), ("我到札幌啦！", "札幌"), ("我刚到新千岁机场", "新千岁机场"),
        ("我刚刚落地了", ""), ("我到了", ""), ("我已经抵达东京了，看看下一段", "东京"),
    ):
        assert trip_progress.arrival_report(message) == place
    for message in ("我到北海道了吗？", "我到哪了", "我到了再找你", "我到时候再说", "我还没到札幌", "我到札幌以后呢"):
        assert trip_progress.arrival_report(message) is None
    for message in ("我到底有几个待办？", "我今天到几点有空？", "我到哪里能查看账单？", "我已经到账了",
                    "我已经到期了", "我现在在哪里修改预算？", "我已经到账了吗？"):
        assert not trip_progress.requested(message, "work"), message

    maya, _, pid = _setup(tmp_path, monkeypatch)
    now = datetime(2031, 4, 11, tzinfo=UTC)
    _clock(monkeypatch, now)
    _flight(maya, pid, "mayademo", "MU111", "08:00", "12:00")
    reported = _send(maya, "我已经到北海道了", mode="direct", target="navi")
    assert "报备已抵达北海道" in reported["content"]["zh"]
    with db.get_db() as conn:
        conn.execute("UPDATE agent_messages SET created_at=? WHERE id=?", (int(now.timestamp()), reported["id"] - 1))
    assert "报备已抵达北海道" in _send(maya, "行程进度", mode="direct", target="navi")["content"]["zh"]
    assert "报备" not in _send(maya, "行程进度", mode="direct", target="forge")["content"]["zh"]
    assert "报备" not in _send(maya, "行程进度")["content"]["zh"]


def test_inactive_trip_can_be_inspected_without_becoming_current(tmp_path, monkeypatch):
    maya, _, pid = _setup(tmp_path, monkeypatch)
    now = datetime(2031, 4, 11, tzinfo=UTC)
    _clock(monkeypatch, now)
    other = maya.post("/api/projects", {"name": "Active itinerary", "domain": "trip", "start_date": "2031-04-11",
                                        "end_date": "2031-04-15", "timezone": "Asia/Tokyo"}).json()["id"]
    _flight(maya, pid, "mayademo", "OLD111", "08:00", "12:00")
    _flight(maya, other, "mayademo", "MU888", "10:00", "14:00")
    for status in trip_status.INACTIVE_STATUSES:
        with db.get_db() as conn:
            conn.execute("UPDATE projects SET status=? WHERE id=?", (status, pid))
            projects = [dict(p, name=p["name_en"], destination="") for p in conn.execute(
                "SELECT * FROM projects WHERE domain='trip'")]
            shield = trip_status.current_shield(conn, projects, {"username": "mayademo", "home_timezone": "UTC"}, now)
            assert shield["project_id"] == other
        assert "Active itinerary" in _send(maya, "行程进度")["content"]["en"]
        historical = _send(maya, "行程进度", cabin="trips", project_id=pid)
        assert "归档" in historical["content"]["zh"] and "OLD111" not in historical["content"]["zh"]


def test_trip_model_context_separates_reader_progress_from_visible_page_selection(tmp_path, monkeypatch):
    maya, _, pid = _setup(tmp_path, monkeypatch)
    _clock(monkeypatch, datetime(2031, 4, 10, 17, tzinfo=UTC))
    _flight(maya, pid, "mayademo", "MU111", "23:50", "03:00", day_offset=1)
    _flight(maya, pid, "jodemo", "MU222", "08:15", "12:20")

    def handle(payload, _):
        progress = payload["workspace"]["trip_progress"]
        assert payload["page_context"]["traveler"] == "jodemo"
        assert progress["current_scheduled_transit"]["badge"] == "MU111"
        assert progress["flight_status"] == "unconfirmed" and progress["physical_location"] == "unknown"
        assert "MU222" not in str(progress)
        return {"reply": "I checked your planned travel window.", "reply_kind": "grounded_qa", "actions": []}

    calls = gateway(monkeypatch, handle)
    _send(maya, "Which of my plans should I review?", cabin="trips", project_id=pid, web_search=False,
          page_context={"project_id": pid, "traveler": "jodemo"})
    assert len(calls) == 1


def test_scheduled_transit_handles_date_line_missing_zones_and_dst():
    item = {"day_index": 1, "day_offset": -1, "start_time": "01:00", "end_time": "18:00",
            "title_zh": "HND → LAX", "title_en": "", "meta_zh": "", "origin_tz": "", "dest_tz": ""}
    depart, arrive = trip_status.scheduled_transit({"start_date": "2031-04-10"}, item)
    assert depart.astimezone(UTC) == datetime(2031, 4, 9, 16, tzinfo=UTC)
    assert arrive.astimezone(UTC) == datetime(2031, 4, 10, 1, tzinfo=UTC)
    unknown = {**item, "title_zh": "Unspecified route"}
    assert trip_status.scheduled_transit({"start_date": "2031-04-10", "timezone": "UTC"}, unknown) == (None, None)
    for day, time in (("2031-03-09", "02:30"), ("2031-11-02", "01:30")):
        dst = {**unknown, "origin_tz": "America/Los_Angeles", "start_time": time}
        assert trip_status.scheduled_transit({"start_date": day}, dst) == (None, None)

def test_day_agenda_keeps_the_date_traveler_and_selected_trip(tmp_path, monkeypatch):
    from server import assistant_queries

    maya, jo, pid = _setup(tmp_path, monkeypatch)
    _flight(maya, pid, "mayademo", "MU111", "11:00", "13:00")
    _flight(maya, pid, "jodemo", "MU222", "08:15", "12:20")
    with db.get_db() as conn:
        conn.execute("UPDATE users SET home_timezone='Asia/Tokyo'")
        conn.execute(
            "INSERT INTO schedule_blocks(user_id,date,start_time,end_time,title_zh,title_en,track,kind,created_at) "
            "SELECT id,'2031-04-10','08:00','08:30','晨会','Team sync','human','meeting',1 "
            "FROM users WHERE username='mayademo'"
        )
    clock = _clock(monkeypatch, datetime(2031, 4, 9, 12, tzinfo=UTC))
    monkeypatch.setattr(assistant_queries, "datetime", clock)
    prompt = "帮我梳理一下今天的行程"
    empty = _send(maya, prompt, cabin="triage", web_search=True)["content"]["zh"]
    assert "2031-04-09" in empty and "没有" in empty and "MU111" not in empty and "合计" not in empty
    clock.current = datetime(2031, 4, 9, 22, tzinfo=UTC)
    daily = _send(maya, prompt, cabin="triage", web_search=True)["content"]
    assert "2031-04-10" in daily["zh"] and "Asia/Tokyo" in daily["zh"]
    assert daily["zh"].index("晨会") < daily["zh"].index("MU111") and "MU222" not in daily["zh"]
    assert "MU111" in daily["en"] and "Team sync" in daily["en"]
    selected = _send(maya, "Show me today's itinerary", cabin="trips", project_id=pid)["content"]["en"]
    assert "MU111" in selected and "Team sync" not in selected and "MU222" not in selected
    other = _send(jo, "What's my schedule today?", cabin="triage")["content"]["en"]
    assert "MU222" in other and "MU111" not in other and "Team sync" not in other
