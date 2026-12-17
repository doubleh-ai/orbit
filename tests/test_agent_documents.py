"""Read a shared trip document as the caller, confirm its contents, and recheck before writing."""

import base64
import json

import pytest

from server import agent_documents as docs, db as db_mod, llm
from test_v0140_trip_hub import make_flate_pdf
from test_v0171_coop_fixes import PNG_1PX, _setup


@pytest.fixture()
def case(tmp_path, monkeypatch):
    maya, jo, trip = _setup(tmp_path, monkeypatch)
    with db_mod.get_db() as db:
        user = dict(db.execute("SELECT * FROM users WHERE username='mayademo'").fetchone())
    return maya, jo, trip, user


def upload(actor, trip, filename="SCAN_8342.png", *, raw=None, private=False):
    mime = "application/pdf" if filename.endswith(".pdf") else "image/png"
    blob = base64.b64encode(raw).decode() if raw is not None else PNG_1PX
    res = actor.post(f"/api/trips/{trip}/documents", {
        "filename": filename, "mime_type": mime, "data_url": f"data:{mime};base64,{blob}",
        "auto_parse": False, "auto_commit": False, "visibility": "private" if private else "shared",
    })
    assert res.status_code == 201, res.text
    return res.json()["document"]


def turn(db, case, text, lang="zh", **page):
    return docs.prepare_document_turn(db, case[3], case[2], {"tab": "vault", "traveler": "jodemo", **page}, text, lang)


FLIGHT = {"kind": "flight", "badge": "JL123", "date": "2031-04-10", "origin_code": "NGO",
          "dest_code": "FUK", "start_time": "09:00", "end_time": "10:30"}


def mock_vision(monkeypatch, response):
    calls = []
    monkeypatch.setattr(llm, "_live_config", lambda db, uid, agent, **kw: ({"test": True}, "stub"))
    def read(config, model, system, payload, images, tokens, **kwargs):
        calls.append((payload, images, kwargs))
        return json.dumps({"bookings": response}), {"model": model, "prompt_tokens": 10, "completion_tokens": 8}
    monkeypatch.setattr(llm, "_chat_completion", read)
    return calls


def test_shared_unclassified_image_sourced_for_specific_traveler_and_approval(case, monkeypatch):
    _, jo, trip, user = case
    doc = upload(jo, trip)
    assert doc["doc_kind"] == "other"
    calls = mock_vision(monkeypatch, [FLIGHT, FLIGHT])
    with db_mod.get_db() as db:
        result = turn(db, case, "J不是跟我航班同行的，你看下她上传的存根，帮她添加一下航班信息")
        assert result["tools"] == ["trip_documents_search", "trip_document_read"]
        assert len(result["actions"]) == 1
        action = result["actions"][0]
        assert action["travelers"] == ["jodemo"] and action["badge"] == "JL123"
        assert action["_source_document_id"] == doc["id"] and action["date"] == "2031-04-10"
        assert result["evidence"][0]["label"] == "SCAN_8342.png"
        assert result["evidence"][0]["tool"] == "trip_document_read"
        assert docs.source_action_status(db, user["id"], trip, action) == "valid"
        assert calls[0][1] == [f"data:image/png;base64,{PNG_1PX}"] and not calls[0][2].get("web_search")
        assert db.execute("SELECT COUNT(*) FROM trip_items WHERE project_id=?", (trip,)).fetchone()[0] == 0
        # Row revocation between proposal and approval also hides it from the original search.
        db.execute("UPDATE trip_documents SET visibility='private' WHERE id=?", (doc["id"],))
        assert docs.source_action_status(db, user["id"], trip, action) == "denied"
        denied = turn(db, case, "看看J上传的存根，帮她添加航班")
        assert denied["tools"] == ["trip_documents_search"] and not denied["evidence"] and not denied["actions"]
        assert len(calls) == 1


@pytest.mark.parametrize("flights", [[], [{**FLIGHT, "date": ""}], [{**FLIGHT, "origin_code": ""}],
                                      [{**FLIGHT, "start_time": ""}], [{**FLIGHT, "kind": "hotel"}]])
def test_unreadable_or_incomplete_image_never_uses_booking_template_defaults(case, monkeypatch, flights):
    upload(case[1], case[2])
    mock_vision(monkeypatch, flights)
    with db_mod.get_db() as db:
        r = turn(db, case, "看J上传的凭证，导入航班")
        assert "找到了 SCAN_8342" in r["reply"] and not r["actions"]


def test_ambiguous_explicit_filename_private_boundaries_and_view_only(case, monkeypatch):
    maya, jo, trip, user = case
    first = upload(jo, trip)
    pdf = make_flate_pdf(["2031-04-11 NH959 ITM 14:10 -> NKG 16:00"])
    second = upload(jo, trip, "booking_2.pdf", raw=pdf)
    private = upload(jo, trip, "private.pdf", raw=make_flate_pdf(["private ticket"]), private=True)
    calls = mock_vision(monkeypatch, [])
    with db_mod.get_db() as db:
        ambiguous = turn(db, case, "帮她添加凭证里的航班")
        assert {r["document_id"] for r in ambiguous["evidence"]} == {first["id"], second["id"]}
        assert "请指定文件名" in ambiguous["reply"] and not ambiguous["actions"] and not calls
        assert not turn(db, case, "请打开 private.pdf", document_id=private["id"])["evidence"]
        no_file = turn(db, case, "请看 missing.pdf 的航班")
        assert not no_file["actions"] and not no_file["evidence"]
        self_user = dict(db.execute("SELECT * FROM users WHERE username='jodemo'").fetchone())
        own = docs.prepare_document_turn(db, self_user, trip, {}, "打开 private.pdf", "zh")
        assert own["evidence"][0]["document_id"] == private["id"]
        r = turn(db, case, "请用 booking_2.pdf 添加J的航班")
        assert r["actions"][0]["badge"] == "NH959" and not calls
        db.execute("UPDATE project_members SET role='viewer' WHERE project_id=? AND user_id=?", (trip, user["id"]))
        assert docs.source_action_status(db, user["id"], trip, r["actions"][0]) == "denied"
        read = turn(db, case, "Add J's flights from booking_2.pdf", "en")
        assert "NH959" in read["reply"] and "read-only" in read["reply"] and not read["actions"]
        read = turn(db, case, "看下 booking_2.pdf 的航班，不要添加")
        assert "NH959" in read["reply"] and not read["actions"]
        other_project = db.execute("SELECT id FROM projects WHERE id!=? LIMIT 1", (trip,)).fetchone()[0]
        assert docs.source_action_status(db, user["id"], other_project, r["actions"][0]) == "denied"
        db.execute("DELETE FROM project_members WHERE project_id=? AND user_id=?", (trip, user["id"]))
        assert not turn(db, case, "读J的机票存根")["evidence"]
        assert docs.source_action_status(db, user["id"], trip, r["actions"][0]) == "denied"
        assert turn(db, case, "你有什么能力") is None


def test_dates_duplicates_and_pending_confirmations_are_by_passenger_and_calendar_day(case, monkeypatch):
    maya, jo, trip, user = case
    file = upload(jo, trip, "b.pdf", raw=make_flate_pdf(["2031-04-10 NH959 ITM 14:10 -> NKG 16:00"]))
    uid = user["id"]
    with db_mod.get_db() as db:
        # The original project was Maya's trip. A PDF may explicitly show a departure a day earlier.
        db.execute("UPDATE projects SET start_date='2031-04-11' WHERE id=?", (trip,))
        db.execute("INSERT INTO trip_items(project_id,day_index,kind,title_zh,title_en,code_badge,start_time,travelers_json,created_at) "
                   "VALUES(?,1,'transit','ITM → NKG','ITM → NKG','NH959','14:10','[]',0)", (trip,))
        result = turn(db, case, "用 b.pdf 给 J 添加航班")
        action = result["actions"][0]
        assert action["date"] == "2031-04-10" and docs.source_action_status(db, uid, trip, action) == "valid"
        saved = {"kind": "structured_plan", "queued": [{"index": 0, "action": action}], "results": []}
        db.execute("INSERT INTO agent_messages (user_id,project_id,mode,sender_kind,speaker_slug,speaker_zh,speaker_en,"
                   "content_zh,content_en,action_json,created_at) VALUES(?,?,'router','agent','roam','Roam','Roam','','',?,0)",
                   (uid, trip, json.dumps(saved)))
        r = turn(db, case, "用 b.pdf 给 J 添加航班")
        assert "待确认" in r["reply"] and not r["actions"]
        # Approval extended the trip window then wrote J's Apr 10 ticket. The same flight next day stays separate.
        db.execute("UPDATE projects SET start_date='2031-04-10' WHERE id=?", (trip,))
        db.execute("UPDATE trip_items SET day_index=2 WHERE project_id=?", (trip,))
        db.execute("INSERT INTO trip_items(project_id,day_index,kind,title_zh,title_en,code_badge,start_time,travelers_json,created_at) "
                   """VALUES(?,1,'transit','ITM → NKG','ITM → NKG','NH959','14:10','["jodemo"]',0)""", (trip,))
        assert docs.source_action_status(db, uid, trip, action) == "link"
        matched = docs.source_duplicate_item_id(db, trip, uid, action)
        docs.trip_document_links.append_items(db, trip, file["id"], [matched])
        assert docs.source_action_status(db, uid, trip, action) == "duplicate"
        assert docs.source_action_status(db, uid, trip, {**action, "travelers": ["mayademo"]}) == "denied"
        duplicate = turn(db, case, "用 b.pdf 给 J 添加航班")
        assert not duplicate["actions"] and "已经在" in duplicate["reply"]


def test_uploader_is_account_identity_and_unknown_actor_never_substitutes_selected_traveler(case, monkeypatch):
    maya, jo, trip, _user = case
    actual = upload(jo, trip, "real.pdf", raw=make_flate_pdf(["2031-04-11 NH959 ITM 14:10 -> NKG 16:00"]))
    colliding_member = upload(maya, trip, "same-name.pdf", raw=make_flate_pdf(["2031-04-11 NH960 ITM 14:10 -> NKG 16:00"]))
    colliding_guest = upload(maya, trip, "guest.pdf", raw=make_flate_pdf(["2031-04-11 NH961 ITM 14:10 -> NKG 16:00"]))
    calls = mock_vision(monkeypatch, [])
    with db_mod.get_db() as db:
        db.execute("UPDATE trip_documents SET uploader_name='J' WHERE id IN (?,?)",
                   (colliding_member["id"], colliding_guest["id"]))
        db.execute("UPDATE trip_documents SET uploader_user_id=NULL WHERE id=?", (colliding_guest["id"],))
        found = turn(db, case, "J 上传的文件有哪些？")
        assert [source["document_id"] for source in found["evidence"]] == [actual["id"]]
        for text in ("看看 C 上传的存根，帮她添加航班", "C 不是跟我同行的，看下她上传的存根，帮她添加航班", "look at the voucher uploaded by C", "查看小赵上传的存根，给她添加航班"):
            result = turn(db, case, text)
            assert not result["evidence"] and not result["actions"] and result["tools"] == ["trip_documents_search"]
        assert not calls


def test_file_inventory_differs_from_its_flight_list_and_negative_turns_do_not_propose(case, monkeypatch):
    upload(case[1], case[2], "details.pdf", raw=make_flate_pdf(["2031-04-11 NH959 ITM 14:10 -> NKG 16:00"]))
    calls = mock_vision(monkeypatch, [])
    with db_mod.get_db() as db:
        listing = turn(db, case, "列出 J 上传的机票凭证")
        assert listing["tools"] == ["trip_documents_search"] and "NH959" not in listing["reply"]
        for text in ("J 的凭证里有哪些航班？", "列出 J 凭证中的航班", "看凭证，暂不添加航班", "只读凭证，不添加航班",
                     "List flights in J’s voucher", "Read J’s voucher without adding any flights", "Don’t add flights from this voucher"):
            result = turn(db, case, text)
            assert "NH959" in result["reply"], text
            assert result["tools"] == ["trip_documents_search", "trip_document_read"]
            assert not result["actions"], text
        assert not calls
