"""A named availability question takes precedence over an incidental peer clock."""

import pytest

from server import db, seed
from test_assistant_journeys import send
from test_orbit_api import app, owner  # noqa: F401


def ask(owner, question):
    reply = send(owner, question, single_agent=True, cabin="schedule")
    assert reply["action"] is None
    return reply["content"]


@pytest.mark.parametrize("question", [
    "Are @alex and @lin free at 15:00 on 2035-01-08?",
    "When are Alex and Lin free tomorrow?",
    "@alex 和 @lin 在 2035-01-08 15:00 都有空吗？",
])
def test_multiple_contacts_require_a_choice_without_guessing_an_availability_or_zone(owner, question):
    with db.get_db() as conn:
        before = [conn.execute(f"SELECT count(*) FROM {table}").fetchone()[0]
                  for table in ("schedule_blocks", "triage_items")]
    reply = ask(owner, question)
    assert "specify one contact" in reply["en"] and "指定一位" in reply["zh"]
    assert all(handle in reply["en"] for handle in ("@alex", "@lin"))
    assert "Suggested" not in reply["en"] and "→" not in str(reply)
    with db.get_db() as conn:
        assert before == [conn.execute(f"SELECT count(*) FROM {table}").fetchone()[0]
                          for table in ("schedule_blocks", "triage_items")]


def test_an_unknown_second_handle_cannot_fall_back_to_the_known_contact(owner):
    reply = ask(owner, "Are @alex and @unlisted free at 15:00 on 2035-01-08?")
    assert "No matching contact" in reply["en"] and "Suggested" not in reply["en"]


@pytest.mark.parametrize("question", [
    "Are @alex and I free at 13:00 on 2035-01-08 London time?",
    "Is @alex free at 13:00 on 2035-01-08 London time?",
    "伦敦时间 2035-01-08 13:00 我和 @alex 都有空吗？",
])
def test_one_peer_uses_current_permission_and_never_returns_private_titles(owner, question):
    uid = owner.get("/api/me").json()["user"]["id"]
    with db.get_db() as conn:
        peer = conn.execute("SELECT id FROM users WHERE username='alex'").fetchone()[0]
        seed.add_block(conn, peer, "2035-01-08", "13:00", "13:30", "私事", "Private appointment", "human", "meeting")
    shared = ask(owner, question)
    assert "both Orbit calendars" in shared["en"] and "13:30–14:00 Europe/London" in shared["en"]
    assert "Private appointment" not in str(shared) and "私事" not in str(shared)
    with db.get_db() as conn:
        conn.execute("DELETE FROM user_delegation_grants WHERE host_user_id=? AND grantee_user_id=?", (peer, uid))
    mine = ask(owner, question)
    assert "my Orbit calendar only" in mine["en"] and "13:00–13:30 Europe/London" in mine["en"]


@pytest.mark.parametrize("question", [
    "Convert 2035-01-08 15:00 London time to Shanghai time?",
    "2035-01-08 伦敦时间 15:00 是上海几点？",
])
def test_genuine_zone_conversion_remains_a_read_only_clock_question(owner, question):
    reply = ask(owner, question)
    assert "15:00 Europe/London → 2035-01-08 23:00 Asia/Shanghai" in reply["en"]
