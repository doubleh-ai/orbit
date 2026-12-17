"""Synthetic Gmail MIME parts only. No network, account or mailbox access."""
import pytest

from server.google_mail import preview
from test_google_mail_selection import part


CURRENT = "QA812 · PVG → KIX · 18:30"
OLD = "QA812 · PVG → KIX · 15:30"


def group(kind, *children, params=""):
    mime = "multipart/" + kind
    return {"mimeType": mime, "headers": [{"name": "Content-Type", "value": mime + params}],
            "parts": list(children)}


def identified(text, name):
    item = part(text)
    item["headers"].append({"name": "Content-ID", "value": f"<{name}>"})
    return item


def test_related_uses_the_designated_root_instead_of_the_first_text_resource():
    payload = group("related", identified(OLD, "resource"), identified(CURRENT, "main"),
                    params='; type="text/plain"; start="<main>"; boundary="mixed"')
    assert preview({"payload": payload, "snippet": OLD}) == {"text": CURRENT}
    default = group("related", part(CURRENT), part(OLD))
    assert preview({"payload": default}) == {"text": CURRENT}


@pytest.mark.parametrize("payload", [
    group("related", part(OLD), params='; start="<missing>"'),
    group("related", identified(OLD, "dup"), identified(CURRENT, "dup"), params='; start="<dup>"'),
    group("related", {"mimeType": "image/png", "body": {"attachmentId": "asset"}}, part(OLD)),
])
def test_unavailable_or_ambiguous_related_root_never_uses_another_resource(payload):
    assert preview({"payload": payload, "snippet": OLD}) is None


def test_mixed_preserves_body_sections_but_picks_only_one_alternative():
    plain = part(CURRENT, "text/plain; charset=utf-8")
    payload = group("mixed", part("Flight update"), group("alternative", part(OLD, "text/html"), plain),
                    {"mimeType": "message/rfc822", "parts": [part(OLD)]}, part("Passenger: Alex"))
    assert preview({"payload": payload}) == {"text": "Flight update\n" + CURRENT + "\nPassenger: Alex"}


def test_charset_from_mime_type_is_used_when_the_part_has_no_headers():
    text = "航班改签 18:30"
    body = part(text, "text/plain; charset=gb18030", "gb18030", headers=[])
    assert preview({"payload": body}) == {"text": text}


@pytest.mark.parametrize("header, value", [
    ("Content-Disposition", "inline; filename*0*=utf-8''old; filename*1*=.txt"),
    ("Content-Type", 'text/plain; name*0="old"; name*1=".txt"'),
    ("Content-Disposition", "attachment"),
    ("Content-Type", "text/plain; name*=UTF-8''old.txt"),
])
def test_named_parts_do_not_replace_or_extend_the_body(header, value):
    attachment = part(OLD, headers=[{"name": header, "value": value}])
    payload = group("mixed", attachment, part(CURRENT))
    assert preview({"payload": payload}) == {"text": CURRENT}
    assert preview({"payload": attachment, "snippet": OLD}) is None


@pytest.mark.parametrize("headers", [
    [{"name": "Content-Disposition", "value": "attachment"}, {"name": "Content-Disposition", "value": "inline"}],
    [{"name": "Content-Type", "value": "message/rfc822"}],
    [{"name": "Content-Type", "value": "application/octet-stream"}],
    [{"name": "Content-Type", "value": "text/plain;" + " " * 4096 + 'name="history.txt"'}],
])
def test_ambiguous_or_incomplete_mime_headers_suppress_both_body_and_snippet(headers):
    payload = part(OLD, headers=headers)
    assert preview({"payload": payload, "snippet": OLD}) is None
    assert preview({"payload": group("mixed", payload, part(CURRENT))}) == {"text": CURRENT}


@pytest.mark.parametrize("payload", [
    {"mimeType": "message/rfc822", "parts": [part(OLD)]},
    {"mimeType": "message/global", "parts": [part(OLD)]},
    group("mixed", part(OLD, filename="history.txt"), {"mimeType": "message/rfc822", "parts": [part(OLD)]}),
    group("digest", part(OLD)),
    part(OLD, filename="history.txt"),
    part("", body={"attachmentId": "do-not-load", "data": part(OLD)["body"]["data"]}),
    part(f'<div class="gmail_quote">{OLD}</div>', "text/html"),
    part(f'<div aria-hidden="TRUE">{OLD}</div>', "text/html"),
    {"mimeType": "application/pdf", "body": {"attachmentId": "do-not-load"}},
])
def test_subject_and_snippet_cannot_reveal_excluded_content(payload):
    payload.setdefault("headers", []).append({"name": "Subject", "value": "Updated flight"})
    assert preview({"payload": payload, "snippet": OLD}) is None


def test_preformatted_passenger_and_flight_remain_separate_from_hidden_or_quoted_times():
    html = (f'<div style="max-height: 0px !important; overflow: hidden; font-size:0;">{OLD}</div>'
            f'<div style="mso-hide:all">{OLD}</div>'
            f'<pre>Passenger: Alex\n<strong>{CURRENT}</strong>\nGate 7</pre>'
            '<img src="https://example.invalid/pixel">'
            f'<blockquote class="gmail_quote">{OLD}</blockquote>'
            f'<blockquote type="cite">{OLD}</blockquote>'
            '<div style="max-height: 0.8em; overflow: hidden">Local time</div>')
    assert preview({"payload": part(html, "text/html")}) == {
        "text": "Passenger: Alex\n" + CURRENT + "\nGate 7\nLocal time"}


def test_mixed_truncation_and_plain_snippet_stay_marked_as_partial():
    body = group("mixed", part("A" * 11999), part(CURRENT))
    assert preview({"payload": body}) == {"text": "A" * 11999 + "\n", "excerpt": True}
    damaged = part("", body={"data": "!!!"})
    assert preview({"payload": damaged, "snippet": "Check original"}) == {"text": "Check original", "excerpt": True}
