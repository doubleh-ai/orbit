"""Local receipt parsing is also used for direct expense creation."""

import pytest

from server.travel import parse_receipt_local


@pytest.mark.parametrize(("receipt", "amount", "currency"), [
    ("一兰拉面 札幌店 JPY 2480 晚餐", 2480, "JPY"),
    ("一兰拉面 合计 JPY 2,480 晚餐", 2480, "JPY"),
    ("订单号 658321\n2026-12-16 18:25\n车费 实付 30元，尾号 5555", 30, "CNY"),
    ("午餐 30 块", 30, "CNY"),
    ("地铁 2026-12-16 07:10 JPY 760", 760, "JPY"),
    ("打车 CNY 38.00 2026-12-16", 38, "CNY"),
    ("总计 130元 实收 150元 找零 20元", 130, "CNY"),
    ("小票 合计 150元 优惠 20元 实付金额：人民币 130.00 元", 130, "CNY"),
    ("订单金额 RMB 288.90\n实付 ¥188.90元", 188.90, "CNY"),
    ("金额: CNY 0.01", .01, "CNY"),
    ("酒店 2026/12/16\nJPY 1,500", 1500, "JPY"),
    ("合計（税込）￥２，４８０円", 2480, "JPY"),
    ("合计 22,222 日元", 22222, "JPY"),
    ("交通卡充值 3,500 yen", 3500, "JPY"),
    ("Order 642181\nTotal USD 27.40\nAmount paid US$21.99", 21.99, "USD"),
    ("GRAND TOTAL (USD): 1,234.89", 1234.89, "USD"),
    ("Currency: USD\nTotal $19.99", 19.99, "USD"),
    ("币种：JPY\n金额 2,480", 2480, "JPY"),
    ("Subtotal: HK$210\nTax HK$20\nTotal HK$230\nCash HK$300\nChange HK$70", 230, "HKD"),
    ("Total HKD $132", 132, "HKD"),
    ("金额 55.5 港币", 55.5, "HKD"),
    ("Taxi £8.50", 8.50, "GBP"),
    ("车票 11 英镑", 11, "GBP"),
    ("金额 10 美元", 10, "USD"),
    ("门票 24.50 EUR", 24.5, "EUR"),
    ("Total €123.40", 123.4, "EUR"),
    ("Subtotal SGD 12.5\nTax SGD 0.75\nPaid: S$13.25", 13.25, "SGD"),
    ("总计 28.40 新加坡元", 28.40, "SGD"),
    ("合计 10,000,000.00 日币", 10_000_000, "JPY"),
])
def test_price_has_local_evidence(receipt, amount, currency):
    draft = parse_receipt_local(receipt)
    assert (draft["amount"], draft["currency"]) == (amount, currency)


@pytest.mark.parametrize("receipt", [
    "", "酒店消费", "晚餐 19:30", "订单号 658321 2026年12月16日", "小票 1,280.00",
    "实付 76.50", "Total 900", "支付金额 ¥1,200", "金额 ￥120.00", "Paid $49.95",
    "合计 35 澳元", "打车 澳元 45", "Total CAD 100", "Paid 10 TWD", "合计 18 韩元",
    "币种：JPY\n合计 CNY 100", "总计 58 EUR CNY", "合计 CNY 11 澳元", "2块蛋糕",
    "CAD 20元", "负30元",
    "门票 300 元\n实付 150", "小计 CNY 300\n总计：", "USD 8 JPY", "合计 EUR 42 美元",
    "HK$15 + S$10", "消费 20元 30元", "合计 38元\n合计 50元", "实付 JPY 3000\n实付 CNY 100",
])
def test_missing_unsupported_or_ambiguous_currency_is_not_inferred(receipt):
    for default in ("JPY", "CNY"):
        draft = parse_receipt_local(receipt, default_currency=default)
        assert draft["amount"] is None and draft["currency"] is None


@pytest.mark.parametrize("receipt", [
    "编号：123456元", "订单 1234567 CNY", "Invoice #123456 USD", "JPY 2026-12-13",
    "合计 USD 18:30", "合计 0元", "一共 80元 实付 0.00元", "金额 USD 10,000,000.01",
    "总计 9999999999999999999999999円", "合计 JPY " + "9" * 5900,
    "USD 1e5", "CNY 1,23", "HK$ 00.006", "CNY 12. 50", "JPY 1,??0", "EUR 1.300,00",
    "CNY 10 000", "Total 123.456 USD", "订单金额 CNY 300 实付 -20元", "-2,480円",
    "扣款金额 −人民币 28", "Total (USD 10)", "HK$-500", "GBP 25-", "JPY 20 /人",
    "退款 60元", "Refund USD 40", "票价 300元起", "20 元 × 2", "消费 50元-80元",
    "小计 USD 30\nTax USD 2", "折扣金额 20元", "优惠 30元", "金额 CNY 30%",
    "收据号 1234元", "票号 98765 JPY", "税费 12元", "单价 80元", "优惠券金额 10元",
    "未付款 80元", "预估 120 元", "找零 HKD 29",
])
def test_uncertain_or_non_positive_amount_cannot_be_posted(receipt):
    assert parse_receipt_local(receipt)["amount"] is None


def test_unknown_price_keeps_merchant_and_category_for_manual_review():
    draft = parse_receipt_local("西湖酒店\n订单号 20261216")
    assert draft == {"title": "西湖酒店", "category": "stay", "amount": None, "currency": None, "spent_date": None}
    assert parse_receipt_local("Taxi £24")["category"] == "transit"


@pytest.mark.parametrize(("receipt", "expected"), [
    ("2026-12-14 19:32 实付 58元", "2026-12-14"),
    ("消费日期：2026年12月14日\n金额 HK$120", "2026-12-14"),
    ("付款 ２０２６年 １ 月 ４ 日 车费 23 元", "2026-01-04"),
    ("Transaction Date: 2024/2/29\nPaid: SGD 10", "2024-02-29"),
    ("2026.12.14\n2026-12-14T10:00:00+08:00\nTotal 56 USD", "2026-12-14"),
    ("2026-12-14 订单号：20261213000002 实付76元", "2026-12-14"),
    ("2026-12-14 2026-12-15", None),
    ("2026年2月29日", None),
    ("2026-13-01", None),
    ("12/01/2026", None),
    ("12/14/2026\n2026-12-13", None),
    ("2026/01-02", None),
    ("20261213", None),
    ("打印日期：2026年12月14日", None),
    ("到期日：2026-12-14", None),
    ("有效期至 2026-12-14", None),
    ("上车券 2026-12-14 到期", None),
    ("Print time: 2026-12-14 17:15", None),
    ("Valid until: 2026-12-14", None),
    ("Payment due: 2026-12-14", None),
    ("消费日期 2026-12-14，打印时间 2026-12-15", None),
    ("票号：2026-12-14", None),
    ("发票号 2026/12/14", None),
    ("订单号 12342026-12-1456", None),
    ("Receipt No. 2026-12-14-123", None),
    ("order ID: 2026-12-14", None),
    ("AB2026-12-14F", None),
])
def test_date_requires_one_valid_purchase_day(receipt, expected):
    assert parse_receipt_local(receipt)["spent_date"] == expected


@pytest.mark.parametrize(("receipt", "expected"), [
    ("轮渡 22元", "transit"), ("渡轮船票 88港币", "transit"),
    ("Ferry ticket HKD 88", "transit"), ("Dinner JPY 2400", "dining"),
    ("营业收据 28元", "other"), ("Business CNY 28", "other"),
])
def test_receipt_category(receipt, expected):
    assert parse_receipt_local(receipt)["category"] == expected
