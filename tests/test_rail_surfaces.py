"""A railway booking stays a train across Orbit's personal and shared surfaces."""

import json

from server import agent_documents, db, entry_helper, trip_hub, trip_notifications, trip_status
from test_debt_ledger import A, B, ok
from test_ledger_stages import accounts  # noqa: F401


def train(owner, pid, **values):
    return ok(owner.post(f"/api/trips/{pid}/items", {
        "kind": "transit", "date": "2031-04-10", "start_time": "10:30", "end_time": "11:25",
        "origin_tz": "Asia/Shanghai", "dest_tz": "Asia/Shanghai", "title": "上海虹桥站 → 杭州东站",
        "badge": "G103", "travelers": [A], **values,
    }))["id"]


def test_voucher_category_uses_the_legs_instead_of_a_transfer_note():
    flight = {"kind": "transit", "title": "PVG → NRT", "badge": "MU123"}
    train_leg = {"kind": "train", "title": "東京駅 → 大阪駅"}
    assert trip_hub.infer_doc_kind("flight.pdf", "Transfer to the airport train", [flight]) == "flight"
    assert trip_hub.infer_doc_kind("trip.pdf", drafts=[flight, train_leg]) == "ticket"
    assert trip_hub.infer_doc_kind("trip.pdf", drafts=[train_leg, flight]) == "ticket"


def test_rail_schedule_and_reassignment_are_still_personal(accounts):
    owner, editor, pid, _ = accounts
    iid = train(owner, pid)
    path = "/api/state?schedule_date=2031-04-10"

    def blocks(actor):
        return [s for s in ok(actor.get(path))["schedule"] if s.get("trip_item_id") == iid]

    row, = blocks(owner)
    assert row["transport_mode"] == "rail" and row["badge"] == "G103"
    assert row["transit"]["departure"].endswith("10:30+08:00") and not blocks(editor)
    assert "SHA" not in str(row) and "HGH" not in str(row)
    ok(owner.patch(f"/api/trips/items/{iid}", {"travelers": [B]}))
    assert not blocks(owner) and blocks(editor)[0]["transport_mode"] == "rail"
    ok(owner.patch(f"/api/trips/items/{iid}", {
        "title": "上海浦东 → 杭州萧山", "badge": "QA123", "meta": "到达后坐高铁",
    }))
    assert "transport_mode" not in blocks(editor)[0]


def test_rail_details_are_not_a_public_reservation_or_a_flight(accounts):
    owner, _, pid, _ = accounts
    path = f"/api/trips/{pid}"
    train(owner, pid, badge="AB123", meta="Booking No. AB123")
    train(owner, pid, badge="D285", title="D285 南京南站 → 上海虹桥站", start_time="15:30", end_time="17:30")
    token = ok(owner.patch(path + "/coop", {"enabled": True}))["coop"]["token"]
    coop = ok(owner.get("/api/public/trip-coop/" + token))
    assert [r["transport_mode"] for r in coop["items"]] == ["rail", "rail"]
    for detailed in (False, True):
        key = ok(owner.post(path + "/share", {"include_details": detailed}))["token"]
        data = ok(owner.get("/api/public/trip/" + key))
        first, second = data["items"]
        assert "AB123" not in json.dumps(data) and "flight_number" not in first
        assert first["location"]["zh"] == "" and "train_number" not in first
        if detailed:
            assert first["transport_mode"] == second["transport_mode"] == "rail"
            assert "train_number" not in second and "D285" not in json.dumps(data)
        else:
            assert "train_number" not in second and "traveler_ids" not in first


def test_rail_with_flight_like_reference_never_generates_a_flight(accounts):
    owner, _, pid, _ = accounts
    iid = train(owner, pid, badge="AB123", title="上海虹桥站 → 杭州东站", dest_tz="Asia/Tokyo",
                end_time="12:25")
    with db.get_db() as conn:
        project = conn.execute("SELECT * FROM projects WHERE id=?", (pid,)).fetchone()
        row = conn.execute("SELECT * FROM trip_items WHERE id=?", (iid,)).fetchone()
        assert trip_status.is_rail(row)
        assert not trip_notifications._flight_leg(row)
        assert not entry_helper._bookings(conn, project, A)[0]
        assert not agent_documents.compatible_flight_route(row, {"origin_code": "SHA", "dest_code": "HGH"})
        assert not agent_documents.text_flights("2031-04-10 AB123 上海虹桥站 10:30 → 杭州东站 11:25", project)
        assert trip_hub.infer_doc_kind("travel.pdf", drafts=[dict(row)]) == "train"
        assert trip_hub.infer_doc_kind("travel.pdf", "上海虹桥站 → 杭州东站") == "train"
        assert not agent_documents._normalize_flight({**dict(row), "badge": "AB123", "origin_code": "SHA",
                                                      "dest_code": "HGH", "date": "2031-04-10"}, project)
