"""Synthetic expense input. The ledger may suggest a price but never post it during parsing."""
import json

import pytest

from server import ledger, llm
from test_orbit_api import app, owner  # noqa: F401


@pytest.mark.parametrize(("instruction", "review"), [
    ("2 人平摊", False), ("两个人均摊", False), ("三人分", True),
    ("帮陌生人代付", True), ("B 一人分摊", False), ("B 和另一个人，2 人平摊", True),
])
def test_split_count_never_identifies_people(instruction, review):
    people = [{"member_key": name} for name in ("a", "b")]
    draft = ledger.parse_ledger_text_local(f"打车 760 泰铢，{instruction}", "CNY", people)
    assert draft["review"] is review


@pytest.mark.parametrize(("text", "amount", "currency"), [
    ("2026-12-14 19:26 QA812 机票实付 76.50 元", 76.50, "CNY"),
    ("单号 99872\n2026/12/12 打车 760 泰铢，2 人平摊", 760, "THB"),
    ("地铁 8:00 花了 2.10 元，5 人分", 2.1, "CNY"),
    ("打车七百六十泰铢，明早八点打电话", 760, "THB"),
    ("车费二十三点五元", 23.5, "CNY"),
    ("公交一千零二十日元", 1020, "JPY"),
    ("订单号 999999\n实付 THB 1,234.56", 1234.56, "THB"),
    ("车票原价300元，实付 76.55元", 76.55, "CNY"),
    ("train HK$18.90", 18.9, "HKD"),
    ("taxi S$13.25", 13.25, "SGD"),
    ("12:13 Lunch AUD 24.50", 24.5, "AUD"),
    ("晚饭 120 加元", 120, "CAD"),
    ("晚饭 1,000 韩元", 1000, "KRW"),
    ("车费 180 新台币", 180, "TWD"),
    ("taxi 55", 55, "EUR"),
    ("早餐 12.5", 12.5, "EUR"),
])
def test_price_is_not_largest_number(text, amount, currency):
    draft = ledger.parse_ledger_text_local(text, "EUR")
    assert (draft["amount"], draft["currency"]) == (amount, currency)


@pytest.mark.parametrize("text", [
    "2026-12-16 18:30", "19:20 咖啡 2人平摊", "QA812 车次", "订单号 124588", "Order 65124",
    "123.456 THB", "USD 1,23", "港币 -40", "¥2,000", "HK$20 + S$30", "退款 60元",
    "CNY 100 USD", "24元 48元", "1.2.3", "午餐 10:20 3份", "打车一百二泰铢", "USD 0",
    "一零五元", "三元九毛九", "十元五角", "退款 USD 25", "Refund USD 25", "晚餐 SEK 150",
    "Subtotal USD 77", "Order number 1562", "invoice ref 654331", "unpaid EUR 15",
    "2块蛋糕", "车费一万五元", "七百六十泰铢，实际 50 元", "打车 2点30",
])
def test_unknown_price_stays_blank(text):
    assert not ledger.parse_ledger_text_local(text, "EUR")["amount"]


def test_private_reminder_never_becomes_part_of_the_shared_receipt():
    text = "单号 99872，2026-12-13 18:25 打车七百六十泰铢，2 人平摊，明早8点叫我给酒店打个电话"
    draft = ledger.parse_ledger_text_local(text)
    assert (draft["amount"], draft["title"], draft["spent_date"]) == (760, "打车", "2026-12-13")
    assert draft["category"] == "transit"
    later = ledger.parse_ledger_text_local("机票1780元，2026-12-19 提醒我值机", today_str="2026-12-16")
    assert (later["amount"], later["title"], later["spent_date"]) == (1780, "机票", "2026-12-16")
    assert ledger.expense_label("Lunch, remind me to call friend@example.org") == "Lunch"


def test_ledger_names_are_independent_of_currency_and_description():
    people = [{"member_key": "b", "display_name": "B"}, {"member_key": "in", "display_name": "Lin"}]
    draft = ledger.parse_ledger_text_local("Bus to Berlin THB 760", "CNY", people)
    assert draft["beneficiaries"] == []
    assert ledger.parse_ledger_text_local("出租车 760 泰铢，帮 B 付", "CNY", people)["beneficiaries"] == ["b"]


def test_parse_cannot_save_or_wipe_a_draft_on_missing_vision(owner):
    book = owner.post("/api/ledgers", {"name": "Mixed", "kind": "shared"}).json()["id"]
    path = f"/api/ledgers/{book}/parse"
    day = owner.post(path, {"text": "2026-12-13 19:26 打车 76.50元"}).json()["draft"]
    assert (day["spent_date"], day["amount"]) == ("2026-12-13", 76.5)
    image = "data:image/png;base64,iVBORw0KGgo="
    assert owner.post(path, {"image_data_url": image}).json()["draft"] is None
    assert owner.post(path, {"image_data_url": "invalid"}).status_code == 422
    assert not next(b for b in owner.get("/api/state").json()["ledgers"] if b["id"] == book)["entries"]


@pytest.mark.parametrize("values", [
    {"amount": True}, {"amount": 4.567}, {"amount": "Infinity"}, {"currency": "XYZ"},
    {"amount": 100_000_001}, {"currency": ""}, {"amount": -5},
    {"payer_key": "removed"}, {"beneficiaries": ["a", "removed"]}, {"beneficiaries": ["a", "a"]},
    {"spent_date": "2026-02-30"}, {"title": ["bad"]}, {"splits": {"a": True}}, {"split_mode": "exact"},
    {"split_mode": "exact", "splits": {"a": 44}}, {"split_mode": "reimburse"},
])
def test_bad_vision_price_does_not_become_a_real_price(monkeypatch, values):
    result = dict(title="Coffee", amount=50.5, currency="THB")
    monkeypatch.setattr(llm, "feature_config", lambda *a: ("local",))
    monkeypatch.setattr(llm, "_chat_completion", lambda *a: (json.dumps(result), {"model": "local"}))
    def parse():
        return llm.try_live_ledger_parse(None, 1, None, text="", image_data_url="image",
            ledger_info={"base_currency": "CNY"}, participants=[{"member_key": "a", "display_name":"Alex"}], today_str="2026-12-16")["draft"]
    assert parse()["amount"] == 50.5
    result.update(values)
    assert parse() is None
