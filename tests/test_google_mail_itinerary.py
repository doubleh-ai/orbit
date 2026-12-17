"""Synthetic change notices only. The Gmail endpoint uses a stub transport."""
import pytest

from server.google_mail import preview
from test_google_mail_selection import client, listing, mail, oauth_devices, part  # noqa: F401

CURRENT = "Passenger: Alex\nQA812 PVG → KIX\n2026-12-20 23:55 → 2026-12-21 00:25"
HISTORY = "Passenger: Sam\nQA345 KIX → PVG\n2026-12-14 09:00 → 11:40"


@pytest.mark.parametrize("history", [
    "  > Passenger: Sam\r\n>> QA345 KIX → PVG\r\n > 2026-12-14 09:00 → 11:40",
    "-----Original Message-----\n" + HISTORY,
    "-------- 原始邮件 --------\n" + HISTORY,
    "On Dec 14, Example <airline@example.invalid> wrote:\n> " + HISTORY.replace("\n", "\n> "),
    "2026年12月14日，Example <airline@example.invalid> 写道：\n> " + HISTORY.replace("\n", "\n> "),
])
def test_reply_cannot_mix_an_old_flight_passenger_and_dates_with_current_notice(history):
    body = part(CURRENT + "\r\n\r\n" + history)
    assert preview({"payload": body, "snippet": HISTORY}) == {"text": CURRENT, "excerpt": True}


def test_interleaved_reply_preserves_current_text_and_does_not_drop_actual_previous_time():
    text = "Original flight: QA812 at 23:55\n> QA345 KIX → PVG\nNew flight: QA812 at 00:25 (+1)"
    assert preview({"payload": part(text)}) == {
        "text": "Original flight: QA812 at 23:55\nNew flight: QA812 at 00:25 (+1)", "excerpt": True}


def test_reply_only_and_damaged_body_cannot_restore_old_flight_from_snippet():
    history = "> " + HISTORY.replace("\n", "\n> ")
    assert preview({"payload": part(history), "snippet": HISTORY}) is None
    assert preview({"payload": part("", body={"data": "!!!"}), "snippet": history}) is None


@pytest.mark.parametrize("name, expected", [
    ("<td>Passenger: Alex</td>", "Passenger: Alex"),
    ("<th>旅客：</th><td>陈小明</td>", "旅客： 陈小明"),
    ("<td>乗客： サトウ</td>", "乗客： サトウ"),
])
def test_html_table_keeps_passenger_separate_from_flight_and_midnight_time_change(name, expected):
    html = ("<table><tr>" + name + "<td>QA812</td><td>23:55 &rarr; 00:25 (+1)</td></tr></table>")
    assert preview({"payload": part(html, "text/html")}) == {"text": expected + " | QA812 23:55 → 00:25 (+1)"}


def test_opened_alternative_does_not_mix_quoted_leg_into_evidence(mail):
    reader, _, source = mail
    token = listing(reader)["matches"][0]["id"]
    source["body"] = {"payload": {"mimeType": "multipart/alternative", "parts": [
        part(CURRENT + "\n> " + HISTORY.replace("\n", "\n> ")),
        part(f'<pre>{CURRENT}</pre><div class="gmail_quote">{HISTORY}</div>', "text/html"),
    ]}}
    opened = listing(reader, message=token)
    assert opened["text"] == CURRENT and opened["excerpt"]
    assert len(source["calls"]) == 4


def test_labelled_original_departure_and_midnight_change_can_span_many_table_cells():
    html = ("<table><tr><td>Passenger: Alex</td><td>Departure: 23:55</td>"
            "<td>→</td><td>00:25 (+1)</td></tr></table>")
    assert preview({"payload": part(html, "text/html")}) == {
        "text": "Passenger: Alex | Departure: 23:55 → 00:25 (+1)"}


def test_outlook_html_reply_does_not_leak_the_old_itinerary_after_its_header_closes():
    html = (f'<pre>{CURRENT}</pre><div id="divRplyFwdMsg">From: Example<br>'
            'Sent: Monday<br>To: Sam<br>Subject: QA345</div>'
            f'<pre>{HISTORY}</pre>')
    assert preview({"payload": part(html, "text/html")}) == {"text": CURRENT, "excerpt": True}


def test_invisible_preheader_does_not_mix_with_visible_details():
    html = (f'<div style="opacity: 0.0 !important;">{HISTORY}</div>'
            f'<pre style="opacity: 0.95">{CURRENT}</pre>')
    assert preview({"payload": part(html, "text/html")}) == {"text": CURRENT}


def test_empty_quoted_plain_alternative_does_not_hide_visible_current_html():
    payload = {"mimeType": "multipart/alternative", "parts": [
        part("> " + HISTORY.replace("\n", "\n> ")), part(f"<pre>{CURRENT}</pre>", "text/html")]}
    assert preview({"payload": payload, "snippet": HISTORY}) == {"text": CURRENT}
