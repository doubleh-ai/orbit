"""Local Gmail preview. Do not fetch URLs, attachments or forwarded messages."""
import base64
import re
from email.errors import HeaderParseError
from email.header import decode_header
from html.parser import HTMLParser


def _decode(raw, charset=""):
    # Mail headers are untrusted. Restrict the codecs to text encodings used in mail.
    name = (charset or "").lower().replace("_", "-")
    if re.fullmatch(r"utf-?8|gbk|gb2312|gb18030|big5|shift-jis|iso-?2022-jp|euc-(?:jp|kr)|"
                    r"cp(?:932|125[0-8])|windows-125[0-8]|iso-8859-\d{1,2}", name):
        try:
            return raw.decode(name)
        except (UnicodeError, LookupError):
            pass
    return raw.decode("utf-8", "replace")


def _clean(text):
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    return re.sub(r"[\x00-\x08\x0b-\x1f\x7f\u200b\u202a-\u202e\u2066-\u2069]", "", text).strip()


def _current_message(text):
    """Exclude quoted reply history without discarding a carrier's own old/new comparison."""
    lines = text.split("\n")
    current = []
    for index, line in enumerate(lines):
        stripped = line.strip()
        if re.fullmatch(r"-{3,}\s*(?:Original Message|原始邮件|原始郵件)\s*-{3,}", stripped, re.I):
            break
        if stripped.startswith((">", "＞")):
            continue
        # Only omit an attribution directly before a quote. Inline replies may
        # contain more current information after the quoted lines.
        if (index + 1 < len(lines) and lines[index + 1].lstrip().startswith((">", "＞"))
                and re.fullmatch(r"(?:On .+ wrote|.+写道|.+寫道)\s*[:：]", stripped, re.I)):
            continue
        current.append(line)
    return "\n".join(current).strip()


def _headers(part, *, strict_mime=False):
    headers = part.get("headers", [])
    if not isinstance(headers, list):
        return None if strict_mime else {}
    parsed = {}
    for field in headers:
        if not isinstance(field, dict) or not isinstance(field.get("name"), str):
            continue
        name, value = field["name"].strip().lower(), field.get("value")
        if strict_mime and name in {"content-type", "content-disposition", "content-id"}:
            # Truncating or taking the last declaration could hide an attachment.
            if name in parsed or not isinstance(value, str) or len(value) > 4096:
                return None
        if isinstance(value, str):
            parsed[name] = value[:4096]
    return parsed


def summary(payload):
    headers = _headers(payload)

    def field(name, limit):
        value = headers.get(name, "")
        try:
            value = "".join(_decode(v, cs) if isinstance(v, bytes) else v for v, cs in decode_header(value))
        except (HeaderParseError, UnicodeError, ValueError):
            pass
        return " ".join(_clean(value).split())[:limit]

    return {"subject": field("subject", 200), "from": field("from", 128)}


class _VisibleText(HTMLParser):
    """Keep table cells and lines legible, never send markup or image URLs to the UI."""
    blocks = {"br", "hr", "div", "p", "li", "tr", "h1", "h2", "h3", "table", "section", "pre", "dt", "dd"}
    void = {"br", "hr", "input", "img", "meta", "link", "base", "source", "wbr", "area", "col", "embed"}

    def __init__(self):
        super().__init__()
        self.skip = []
        self.fragments = []
        self.pre = 0
        self.history = False

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        style = (attrs.get("style") or "").lower()
        classes = (attrs.get("class") or "").lower().split()
        # Ignore quoted older itineraries and the hidden preheader commonly used
        # as inbox preview text. Never follow links or load remote styles.
        hidden = (tag in {"head", "script", "style", "template", "svg", "noscript", "iframe", "object"}
                  or "hidden" in attrs or (attrs.get("aria-hidden") or "").lower() == "true"
                  or "gmail_quote" in classes or "yahoo_quoted" in classes
                  or (tag == "blockquote" and (attrs.get("type") or "").lower() == "cite")
                  or re.search(r"display\s*:\s*none|visibility\s*:\s*hidden|mso-hide\s*:\s*all", style)
                  or re.search(r"(?:^|;)\s*opacity\s*:\s*0(?:\.0+)?%?\s*(?:;|!|$)", style)
                  or (re.search(r"(?:^|;)\s*(?:max-)?height\s*:\s*0(?:px|em|rem|%)?\s*(?:;|!|$)", style)
                      and re.search(r"overflow(?:-y)?\s*:\s*hidden", style)))
        # Outlook marks the header only. The rest of the quoted message is
        # usually a sibling, so skipping just this element leaks the old flight.
        if not self.skip and not hidden and (attrs.get("id") or "").lower() in {"divrplyfwdmsg", "x_divrplyfwdmsg"}:
            self.history = True
        if self.history:
            return
        if self.skip or hidden:
            if tag not in self.void:
                self.skip.append(tag)
        elif tag in self.blocks:
            if tag == "pre":
                self.pre += 1
            self.fragments.append("\n")
        elif tag in ("td", "th"):
            self.fragments.append("\t")

    def handle_endtag(self, tag):
        if self.history:
            return
        if self.skip:
            if tag == self.skip[-1]:
                self.skip.pop()
        elif tag in self.blocks:
            if tag == "pre" and self.pre:
                self.pre -= 1
            self.fragments.append("\n")

    def handle_data(self, data):
        if not self.skip and not self.history:
            self.fragments.append(data if self.pre else re.sub(r"\s+", " ", data))

    @staticmethod
    def _row(line):
        # Keep the name field bounded, without separating a date or arrow
        # from its time when the carrier lays them out in multiple cells.
        row = []
        needs_name = has_name = False
        for cell in line.split("\t"):
            cell = " ".join(cell.split())
            if not cell:
                continue
            label = re.match(r"(?:passenger(?: name)?|旅客(?:姓名)?|乘机人|乗客)\s*[:：]", cell, re.I)
            if row:
                row.append(" | " if has_name or label else " ")
            row.append(cell)
            has_name = needs_name or bool(label and label.end() < len(cell))
            needs_name = bool(label and label.end() == len(cell))
        return "".join(row)

    def text(self):
        return "\n".join(self._row(line) for line in "".join(self.fragments).splitlines() if line.strip())


def _mime(part):
    if not isinstance(part, dict) or not isinstance(part.get("mimeType"), str):
        return ""
    return part["mimeType"].partition(";")[0].strip().lower()


def _inline_type(part):
    mime = _mime(part)
    if not mime:
        return ""
    body = part.get("body")
    if part.get("filename") or (isinstance(body, dict) and body.get("attachmentId")):
        return ""
    headers = _headers(part, strict_mime=True)
    if headers is None:
        return ""
    content_type = headers.get("content-type", part["mimeType"])
    if content_type.partition(";")[0].strip().lower() != mime:
        return ""
    disposition = headers.get("content-disposition", "")
    if disposition and disposition.partition(";")[0].strip().lower() != "inline":
        return ""
    # A long filename can be encoded as filename*0*=...; filename*1*=...
    if re.search(r";\s*(?:filename|name)(?:\*\d+)?\*?\s*=",
                 ";".join((disposition, content_type, part["mimeType"])), re.I):
        return ""
    return content_type if ";" in content_type else part["mimeType"]


def _related_root(children, content_type):
    # Other parts are supporting resources, even if they happen to be text.
    start = re.search(r";\s*start\s*=\s*", content_type, re.I)
    if not start:
        return children[0] if children else None
    target = content_type[start.end():].partition(";")[0].strip().strip("\"'<>")
    if not target:
        return None
    matches = [child for child in children if isinstance(child, dict)
               and _headers(child).get("content-id", "").strip().strip("<>") == target]
    return matches[0] if len(matches) == 1 else None


def _body(part, depth=0) -> tuple[str, bool]:
    """Return visible content and whether reply history was excluded."""
    if depth > 12 or not (content_type := _inline_type(part)):
        return "", False
    mime = _mime(part)
    if mime.startswith("multipart/"):
        children = part.get("parts") or []
        if not isinstance(children, list) or mime == "multipart/digest":
            return "", False
        if mime == "multipart/related":
            return _body(_related_root(children, content_type), depth + 1)
        if mime == "multipart/mixed":
            sections = [_body(child, depth + 1) for child in children]
            return "\n".join(text for text, _ in sections if text), any(omitted for _, omitted in sections)
        if mime == "multipart/alternative":
            children = sorted(children, key=lambda child: _mime(child) != "text/plain")
        for child in children:
            text, omitted = _body(child, depth + 1)
            if text:
                return text, omitted
        return "", False
    body = part.get("body")
    if mime not in ("text/plain", "text/html") or not isinstance(body, dict):
        return "", False
    data = body.get("data")
    if not isinstance(data, str) or not data:
        return "", False
    charset = re.search(r"""charset\s*=\s*["']?([\w-]+)""", content_type, re.I)
    try:
        raw = base64.b64decode(data + "=" * (-len(data) % 4), altchars=b"-_", validate=True)
        text = _decode(raw, charset[1] if charset else "")
        omitted = False
        if mime == "text/html":
            parser = _VisibleText()
            parser.feed(text)
            parser.close()
            text = parser.text()
            omitted = parser.history
    except (ValueError, AssertionError):  # Broken base64 or a malformed HTML declaration.
        return "", False
    cleaned = _clean(text)
    current = _current_message(cleaned)
    return current, omitted or current != cleaned


def preview(mail):
    payload = mail.get("payload")
    text, omitted = _body(payload)
    if text:
        partial = omitted or len(text) > 12000
        return {"text": text[:12000], **({"excerpt": True} if partial else {})}
    # A whole-message snippet can quote an attachment, embedded message or
    # hidden HTML. Only use it as a fallback for a single inline plain body.
    if (omitted or _mime(payload) != "text/plain" or not _inline_type(payload)
            or payload.get("parts") or not isinstance(payload.get("body"), dict)):
        return None
    snippet = mail.get("snippet")
    if isinstance(snippet, str) and (text := _current_message(_clean(snippet))):
        return {"text": text[:4096], "excerpt": True}
    return None
