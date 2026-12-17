"""Cross-session confirmation, cancellation and source checks for shared guides."""

from concurrent.futures import ThreadPoolExecutor
from contextlib import closing, contextmanager
from threading import Event
from types import SimpleNamespace

import pytest

from server import shared_skills
from server.db import get_db
from test_orbit_api import Session, app, owner, register  # noqa: F401
from test_shared_skills import DRAFT, EMPTY, LIBRARY, SHARE_PREVIOUS, _send, confirm
from test_workspace_tools import gateway

PREVIEW = f"{LIBRARY}/preview"


@pytest.fixture
def second(app, owner):
    with closing(Session(app)) as device:
        device.start(device.c.post("/api/auth/demo"))
        assert owner.csrf != device.csrf
        yield device


@pytest.fixture
def reader(app):
    with closing(register(app, "guide-reader")) as other:
        yield other


@pytest.fixture
def source(owner):
    saved = _send(owner, "记住：换乘复核指南：先确认车站，再从北口进站。联系 guide@example.test")
    answer = _send(owner, SHARE_PREVIOUS)
    assert answer["meta"]["shared_skill_source"] == saved["id"]
    draft = owner.get(f"{LIBRARY}/from-chat/{answer['id']}").raise_for_status().json()
    assert "北口" in draft["body"] and "guide@example.test" not in draft["body"]
    return {**draft, "answer_id": answer["id"]}, saved


def preview(device, text):
    response = device.post(PREVIEW, text)
    assert response.status_code == 200, response.text
    return response.json()


def publish(device, review):
    return device.post(LIBRARY, confirm(review))


def cancel(device, review):
    return device.delete(f"{PREVIEW}/{review['id']}")


def visible(device):
    return [item["id"] for item in device.get(LIBRARY).raise_for_status().json()["skills"]]


@pytest.mark.parametrize("has_prior", [False, True])
def test_previous_guide_is_pinned_before_another_device_sends_a_message(owner, second, monkeypatch, has_prior):
    if has_prior:
        prior = _send(owner, "记住：杭州机场换乘指南：前往一号楼。", single_agent=True)
    else:
        with get_db() as conn:
            assert not conn.execute("SELECT 1 FROM agent_messages").fetchone()

    def interleave(payload, n):
        assert n == 1
        later = _send(second, "记住：苏州酒店指南：先看大堂。", single_agent=True)
        assert later["action_results"][0]["status"] == "applied"
        return {"kind": "share", "previous": True}

    calls = gateway(monkeypatch, interleave)
    answer = _send(owner, SHARE_PREVIOUS, single_agent=True)
    assert len(calls) == 1
    draft = owner.get(f"{LIBRARY}/from-chat/{answer['id']}").raise_for_status().json()
    if has_prior:
        assert answer["meta"]["shared_skill_source"] == prior["id"]
        assert "杭州机场" in draft["body"] and "苏州酒店" not in draft["body"]
    else:
        assert not answer["meta"].get("shared_skill_source") and draft == EMPTY
    assert not visible(second)


@contextmanager
def blocked_confirmation(monkeypatch, device, review):
    """Wait for the confirm handler to reach SQLite while another writer owns the lock."""
    waiting = Event()

    @contextmanager
    def trace_writer():
        with get_db() as conn:
            # Establish a deterministic ordering without a sleep or a wall-clock race.
            conn.set_trace_callback(lambda sql: waiting.set() if sql.lstrip().upper().startswith(
                ("BEGIN IMMEDIATE", "UPDATE SHARED_SKILLS")
            ) else None)
            yield conn

    monkeypatch.setattr(shared_skills, "get_db", trace_writer)
    with ThreadPoolExecutor(1) as pool:
        with get_db() as held:
            held.execute("BEGIN IMMEDIATE")
            future = pool.submit(publish, device, review)
            assert waiting.wait(timeout=3)
            yield held
        assert future.result(timeout=5).status_code in (404, 409)


def test_confirm_waiting_for_database_lock_must_not_use_expired_review(owner, second, reader, monkeypatch):
    now = 1000
    monkeypatch.setattr(shared_skills, "time", SimpleNamespace(time=lambda: now))
    review = preview(owner, DRAFT)
    with blocked_confirmation(monkeypatch, second, review):
        now += shared_skills.REVIEW_TTL
    assert not visible(reader)


def test_memory_removed_by_first_writer_invalidates_waiting_confirmation(owner, second, reader, source, monkeypatch):
    draft, saved = source
    review = preview(owner, draft)
    with blocked_confirmation(monkeypatch, second, review) as conn:
        memory_id = saved["action_results"][0]["id"]
        assert conn.execute("DELETE FROM companion_memories WHERE id=?", (memory_id,)).rowcount == 1
    assert not visible(reader)


def test_same_confirmation_is_idempotent_across_devices_and_stays_revoked(owner, second, reader):
    review = preview(owner, DRAFT)
    url = f"{LIBRARY}/{review['id']}"
    assert reader.get(f"{url}/availability").json() == {"available": False}
    with ThreadPoolExecutor(2) as pool:
        responses = list(pool.map(publish, (owner, second), (review, review)))
    assert [r.status_code for r in responses] == [201, 201]
    assert visible(reader) == [review["id"]]
    assert reader.get(f"{url}/availability").json() == {"available": True}
    assert second.delete(url).status_code == 200
    assert publish(owner, review).status_code == 409
    assert reader.get(url).status_code == 404 and not visible(reader)
    assert reader.get(f"{url}/availability").json() == {"available": False}


def test_manual_review_deduplication_is_per_author_and_exact_text(owner, reader):
    first = preview(owner, DRAFT)
    changed = preview(owner, {**DRAFT, "body": "A different method with the same heading."})
    other = preview(reader, DRAFT)
    for author, review in ((owner, first), (owner, changed), (reader, other)):
        assert publish(author, review).status_code == 201
    assert set(visible(reader)) == {first["id"], changed["id"], other["id"]}
    assert owner.delete(f"{LIBRARY}/{first['id']}").status_code == 200
    assert set(visible(reader)) == {changed["id"], other["id"]}


def test_cancel_is_scoped_to_one_review_and_cannot_withdraw_a_publication(owner, second, reader):
    left, right = preview(owner, DRAFT), preview(second, DRAFT)
    assert left["id"] != right["id"]
    assert cancel(reader, left).status_code == 404
    assert cancel(second, left).status_code == 200
    assert publish(owner, left).status_code in (404, 409)
    assert not visible(reader)
    assert publish(owner, right).status_code == 201
    assert cancel(second, right).status_code == 409
    assert visible(reader) == [right["id"]]


def test_cancel_and_confirm_same_review_have_one_winner(owner, second, reader):
    review = preview(owner, DRAFT)
    with ThreadPoolExecutor(2) as pool:
        write = pool.submit(publish, owner, review)
        discard = pool.submit(cancel, second, review)
        result = write.result(timeout=5).status_code, discard.result(timeout=5).status_code
    if result[0] == 201:
        assert result[1] == 409 and visible(reader) == [review["id"]]
    else:
        assert result in ((404, 200), (409, 200)) and not visible(reader)
        assert publish(second, review).status_code in (404, 409)


@pytest.mark.parametrize("from_chat", [False, True])
def test_competing_previews_cannot_duplicate_or_revive_a_withdrawn_guide(owner, second, reader, source, from_chat):
    draft, _ = source
    if from_chat:
        left = preview(owner, draft)
        right = preview(second, {**draft, "body": "另一台设备核对过的不同文字。"})
        pending = preview(second, {**draft, "title": "第三份待确认稿"})
    else:
        left = preview(owner, DRAFT)
        right = preview(second, {**DRAFT, "body": DRAFT["body"].replace("sample@", "another@")})
        assert (left["title"], left["body"]) == (right["title"], right["body"])
        pending = preview(second, DRAFT)
    with ThreadPoolExecutor(2) as pool:
        responses = list(pool.map(publish, (owner, second), (left, right)))
    codes = sorted(r.status_code for r in responses)
    assert codes in ([201, 404], [201, 409])
    published = next(r.json()["id"] for r in responses if r.status_code == 201)
    assert visible(reader) == [published]
    assert owner.delete(f"{LIBRARY}/{published}").status_code == 200
    # This preview was never submitted until after withdrawal.
    for old in (left, right, pending):
        assert publish(second, old).status_code in (404, 409)
    assert not visible(reader)


@pytest.mark.parametrize("from_chat", [False, True])
def test_withdrawal_also_retires_previews_opened_after_publication(owner, second, reader, source, from_chat):
    draft = source[0] if from_chat else DRAFT
    first = preview(owner, draft)
    assert publish(owner, first).status_code == 201
    # The original confirmation could not have invalidated a preview created later.
    another = {**draft, "title": "新标题，同一出处"} if from_chat else draft
    pending = second.post(PREVIEW, another)
    assert pending.status_code in (200, 409)
    assert owner.delete(f"{LIBRARY}/{first['id']}").status_code == 200
    if pending.status_code == 200:
        assert publish(second, pending.json()).status_code in (404, 409)
    assert not visible(reader)


def test_chat_review_cannot_borrow_a_save_receipt_or_another_users_answer(owner, reader, source):
    draft, saved = source
    for device, answer in ((reader, draft["answer_id"]), (owner, saved["id"]), (owner, 987654)):
        response = device.post(PREVIEW, {**draft, "answer_id": answer})
        assert response.status_code in (404, 409)
        assert "北口" not in response.text
    assert not visible(reader)


@pytest.mark.parametrize("change", ["delete", "edit", "membership"])
def test_source_must_still_be_valid_at_preview_and_at_commit(owner, second, reader, source, change):
    draft, saved = source
    review = preview(owner, draft)
    memory = f"/api/memories/{saved['action_results'][0]['id']}"
    if change == "delete":
        second.delete(memory).raise_for_status()
    elif change == "edit":
        second.patch(memory, {"content": "修订后请从南口进站。"}).raise_for_status()
    else:
        uid = second.get("/api/me").json()["user"]["id"]
        with get_db() as conn:
            conn.execute("DELETE FROM project_members WHERE user_id=? AND project_id=?",
                         (uid, saved["meta"]["scope_project"]))
    assert owner.get(f"{LIBRARY}/from-chat/{draft['answer_id']}").json() == EMPTY
    assert publish(owner, review).status_code in (404, 409)
    assert second.post(PREVIEW, draft).status_code in (404, 409)
    assert reader.get(f"{LIBRARY}/{review['id']}").status_code == 404 and not visible(reader)
