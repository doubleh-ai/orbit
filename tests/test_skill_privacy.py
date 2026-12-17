"""Privacy checks from the current sharing instruction to the reader's copy."""

from contextlib import closing

import pytest

from server import shared_skills
from test_orbit_api import app, owner, register  # noqa: F401
from test_shared_skills import LIBRARY, SHARE_PREVIOUS, confirm
from test_single_assistant import send
from test_workspace_tools import gateway


@pytest.mark.parametrize("private", [
    "乘客姓名：林样本", "护照号是 E00001234", "身份证号 99000019990101009X",
    "身份证号 990000 19990101 009X", "验证码：55 88 22",
    "订单号是 ZX-92145", "预订编号 ZC1234", "订位码 UVYZWX", "验证码 683724",
    "我家在样例路 88 号 2 单元", "我家地址：样例路 88 号", "酒店房号 1804", "门禁码 674391",
    "微信号 test_user_042", "车牌号 浙A8A000", "手机尾号 7791",
    "Passenger: Demo Tester", "passport no. E12340987", "Booking ref: AZXYWX",
    "Passenger name Demo Tester", "room number is 1723", "access code: 123 456",
    "confirmation code ZEDA77", "PNR: ABSDEF", "PIN: 6734", "door code is 672188",
    "home address is 77 Sample Street, Apt 3B", "+1 (212) 555-0199", "+44 7700 900123",
])
def test_private_fields_leave_no_fragments_between_public_steps(private):
    text = f"Terminal T4. {private}. Take elevator 4 to B2."
    clean = shared_skills._redact(text)
    assert clean == "Terminal T4. […]. Take elevator 4 to B2."
    assert shared_skills._redact(clean) == clean


@pytest.mark.parametrize("public", [
    "请记住在杭州萧山机场 T4 坐 4 号电梯去 B2 的 K4。",
    "我叫车前先看上车点。我叫网约车，直接上 B2。",
    "请保留酒店地址、航站楼和登机口，删掉家庭住址、姓名和手机号。",
    "入住首晚酒店，先检查订单上的姓名、预订号和航站楼。记住接驳点是 P5。",
    "Check your passport number and booking reference. Booking opens at 05:30. Order total is $5.",
    "Keep your reservation code secure. Write your home address on the form and take elevator 4.",
    "HGH T4, exit 12. Take elevator 4 to B2 and wait at K4 for flight HX718.",
])
def test_wayfinding_and_instructions_without_private_values_are_unchanged(public):
    assert shared_skills._redact(public) == public


def test_adjacent_private_fields_do_not_hide_each_other_or_the_meeting_point():
    text = "姓名：林样本 护照号 E00000000 订位码 ABC123。Passenger: Demo Tester at K2."
    assert shared_skills._redact(text) == "[…] […] […]。[…] at K2."


def test_explicitly_empty_chat_reference_cannot_publish_another_tabs_guide(owner, monkeypatch):
    send(owner, "记住：杭州机场叫车指南。请记住在机场 P4 等车。")
    gateway(monkeypatch, lambda *_: {"kind": "share", "previous": True})
    reply = send(owner, SHARE_PREVIOUS, reply_to_id=None)
    assert not reply["meta"].get("shared_skill_source")
    assert "还没有发布" in reply["content"]["zh"]
    assert not owner.get(LIBRARY, params={"mine": True}).json()["skills"]


def test_private_fields_are_removed_from_chat_before_editing_or_intent_parsing(owner, monkeypatch):
    saved = send(owner, "记住：杭州机场叫车指南。请记住在机场 P4 等车。房号 1723，门禁码 753913。")
    calls = gateway(monkeypatch, lambda *_: {"kind": "share", "previous": True})
    reply = send(owner, "把上面这个做成全站指南，去掉我的护照号 E12341000、订位码 UVYZWX 和门禁码 656402。",
                 reply_to_id=saved["id"])
    assert all(secret not in str(calls) for secret in ("E12341000", "UVYZWX", "656402", "1723", "753913"))
    assert reply["meta"]["shared_skill_source"] == saved["id"]
    draft = owner.get(f"{LIBRARY}/from-chat/{reply['id']}").raise_for_status().json()
    assert "在机场 P4 等车" in draft["body"]
    assert all(secret not in str(draft) for secret in ("1723", "753913"))
    assert not owner.get(LIBRARY, params={"mine": True}).json()["skills"]


def test_edited_title_and_body_cannot_restore_private_fields_on_publish(app, owner):
    send(owner, "记住：杭州机场叫车指南。T4 坐 4 号电梯去 B2 的 K4。")
    reply = send(owner, SHARE_PREVIOUS)
    draft = owner.get(f"{LIBRARY}/from-chat/{reply['id']}").raise_for_status().json()
    edited = {"title": draft["title"] + "，乘客姓名：林样本",
              "body": draft["body"] + " Booking ref: AZXYWX. Call +1 (212) 555-0199."}
    review = owner.post(f"{LIBRARY}/preview", edited).raise_for_status().json()
    assert review["redacted"]
    assert "杭州机场" in review["title"] and "T4 坐 4 号电梯去 B2 的 K4" in review["body"]
    assert all(secret not in str(review) for secret in ("林样本", "AZXYWX", "555-0199"))
    assert owner.post(LIBRARY, confirm(review, **edited)).status_code == 409
    assert owner.post(LIBRARY, confirm(review)).status_code == 201
    with closing(register(app, "skill-reader")) as reader:
        copy = reader.get(f"{LIBRARY}/{review['id']}").raise_for_status().json()
        assert (copy["title"], copy["body"]) == (review["title"], review["body"])
        assert not reader.get(LIBRARY, params={"q": "林样本"}).json()["skills"]
