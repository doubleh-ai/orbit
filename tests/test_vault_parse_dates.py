"""Local Life Vault drafts contain only fields supported by the submitted text."""

import pytest

from server.travel import parse_vault_local


@pytest.mark.parametrize("text,expected", [
    ("护照 2032-02-29", "2032-02-29"),
    ("中华人民共和国护照\n签发日 2024/2/3 到期日 2034/2/2", "2034-02-02"),
    ("证件 2020-12-14 签发，有效期至 2030-12-13", "2030-12-13"),
    ("签证 有效期：2026年12月14日 至 2027年12月13日", "2027-12-13"),
    ("身份证 有效期限 2020.01.01-2040.01.01", "2040-01-01"),
    ("Valid from 2026-12-15 through 2027-01-14", "2027-01-14"),
    ("Passport issued 14 DEC 2021. Date of expiry: 14 DEC 2031", "2031-12-14"),
    ("Passport valid until February 29th, 2032", "2032-02-29"),
    ("Expiry: 29-Feb-2032\nIssued on 28-Feb-2022", "2032-02-29"),
    ("Payment card expires 12/31/2032", "2032-12-31"),
    ("Valid through 31/12/2032", "2032-12-31"),
    ("You will be billed on 2028-02-29", "2028-02-29"),
    ("订阅 交易时间 2026年11月12日，下次扣费 2026年12月12日 HK$68", "2026-12-12"),
    ("账单日 2026-12-10 月付 68元 下次自动续费日期 2027-01-10", "2027-01-10"),
    ("会员 2027年2月3日自动续费", "2027-02-03"),
    ("Invoice date 2026-11-13. Next billing date: December 13, 2026", "2026-12-13"),
    ("Subscription billed USD 59.99 on 2026/11/13. Next charge December 13, 2026", "2026-12-13"),
    ("Subscription period 2026/1/13 – 2026/2/12. Renews on 2026/2/13", "2026-02-13"),
    ("Next payment on 2026-12-30. Renewals, billing date 2026-11-30", "2026-12-30"),
    ("Invoice 2026-11-10, renewal date: 10 Dec 2026", "2026-12-10"),
    ("下次体检时间：2032年１月２日", "2032-01-02"),
    ("会员到期 2031-07-20，下次扣费日 2031-07-20", "2031-07-20"),
])
def test_explicit_deadline(text, expected):
    assert parse_vault_local(text, "2026-12-16")["expiry_date"] == expected


@pytest.mark.parametrize("text", [
    "", "护照", "护照已签发 2025-04-15", "身份证签发日期 2023年1月2日",
    "会员订阅 交易时间 2026-12-16", "上次续费日 2026-12-16", "会员 2026-12-16 已扣费",
    "订阅 账单日期 2027/05/01", "账单日：2027-02-01  下次扣费：待确认",
    "Issued: 2029-01-01", "Plan billed on 2026-05-01", "Billing date: 2028-10-03",
    "Subscription invoice 2032-02-29 USD 9.99", "iCloud subscription 2027-02-02",
    "签发: 2026-01-01  到期: 2027-02-29", "日期: 2027-02-29 到期",
    "会员有效期：2026年1月1日至长期", "有效期限 2027/1/2 ~ 2027/2/29",
    "护照 2026-01-01 到 2027年1月", "有效期 2030-05-01 至 2029-05-01",
    "valid from 2026-12-16", "Subscription renews 03/04/2027",
    "Expiry: 29 Feb 2031", "Expires 2032.01/12", "到期日 2032-01-013",
    "订单编号 REF2032-12-12", "会员 2027-01-01 或 2028-02-02",
    "会员到期 2031-07-20，下次扣费日 2031-07-21",
    "会员 2029年2月1日到期，会员 2030年2月1日到期",
    "到期日 2027-01-01 或 2028-02-02", "签发日 2027-02-03 到期为待确认",
    "会员 2026-12-18 扣费成功", "会员 2026-12-18 续费成功",
    "Last renewal date 2028-06-01", "签发护照 2025-11-11",
])
def test_undated_or_ambiguous_has_no_invented_deadline(text):
    for today in ("2026-12-16", "2099-01-01"):
        assert parse_vault_local(text, today)["expiry_date"] == ""


@pytest.mark.parametrize("document", ["Passport", "Visa"])
def test_document_renewal_is_not_a_subscription(document):
    draft = parse_vault_local(f"{document} renewal: Date of issue 2023-08-12, Date of expiry 2033-08-11")
    assert (draft["kind"], draft["expiry_date"], draft["billing_cycle"]) == ("document", "2033-08-11", "once")


@pytest.mark.parametrize("sep", [" ", ", ", ". ", "\n"])
def test_billing_date_and_price(sep):
    draft = parse_vault_local(f"Start date 2026-08-12, next billing date 2026-11-12{sep}USD 28.50 quarterly")
    assert (draft["kind"], draft["expiry_date"]) == ("subscription", "2026-11-12")
    assert (draft["amount"], draft["currency"], draft["billing_cycle"]) == (28.5, "USD", "quarterly")


@pytest.mark.parametrize("text,amount,currency,cycle,cadence", [
    ("订阅 12.9元/月 到期 2030年1月2日", 12.9, "CNY", "monthly", 30),
    ("会员 2032年1月31日到期，68 元/月", 68, "CNY", "monthly", 30),
    ("Subscription US$9.99 per month", 9.99, "USD", "monthly", 30),
    ("订阅 年付 JPY ¥1,200", 1200, "JPY", "yearly", 365),
    ("订阅 1,200日元/年", 1200, "JPY", "yearly", 365),
    ("Plan €20 / quarter", 20, "EUR", "quarterly", 90),
    ("Membership billed annually GBP 9.99", 9.99, "GBP", "yearly", 365),
    ("会员 季度付 HK$60", 60, "HKD", "quarterly", 90),
    ("Plan one-time S$99", 99, "SGD", "once", 0),
    ("会员 一次性买断 500元", 500, "CNY", "once", 0),
    ("订阅下次扣费 2032年3月5日 金额 19元", 19, "CNY", "", 0),
    ("Subscription USD 20", 20, "USD", "", 0),
    ("会员订阅 12元 年付或月付", 12, "CNY", "", 0),
])
def test_subscription_only_explicit_amount_and_cycle(text, amount, currency, cycle, cadence):
    draft = parse_vault_local(text)
    assert draft["kind"] == "subscription"
    assert (draft["amount"], draft["currency"]) == (amount, currency)
    assert draft["price_uncertain"] is False
    assert (draft["billing_cycle"], draft["cadence_days"]) == (cycle, cadence)


@pytest.mark.parametrize("text", [
    "iCloud+ 2TB 订阅 到期日 2032年3月5日", "Subscription 200 GB", "会员 年付",
    "Plan #122400, renews 19 Jan 2032", "会员订阅 订单号 410456", "会员 2032-02-29 到期",
    "Plan monthly 200 GB", "订阅 月付 2TB", "会员 年付 365 天",
])
def test_no_price_is_distinct_from_uncertain_price(text):
    draft = parse_vault_local(text)
    assert (draft["amount"], draft["currency"], draft["price_uncertain"]) == (0, "", False)


@pytest.mark.parametrize("text", [
    "会员 首月优惠 1元", "会员 1元试用，之后 20元/月", "会员 促销价 9.99元/月",
    "Annual plan $99", "会员 ¥18/月", "会员 ￥68 / 月", "会员 月费 30",
    "Plan CAD 18/month", "Plan USD 9.999/month", "Plan EUR -7", "会员 -7元",
    "会员 10000001元", "订阅 1.00-9.00元", "会员 月付20元 年付200元",
    "Subscription US$1 first month, then $9.99/mo", "会员 充值金额 CNY 10，实付 CNY 8",
    "Subscription USD 10.00, annual price EUR 10", "会员 20/月",
    "会员 月付 99", "会员 99 每月", "会员 99 台币",
])
def test_uncertain_price_requires_review(text):
    draft = parse_vault_local(text)
    assert (draft["amount"], draft["currency"], draft["price_uncertain"]) == (0, "", True)
