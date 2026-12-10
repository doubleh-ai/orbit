"""Preserve the user's actual itinerary address and match complete postal addresses."""

import re
import unicodedata
import urllib.parse


_NOTE_SEPARATORS = " \t\r\n；;|｜·，,"
_ADDRESS_LABEL = re.compile(r"(?:酒店地址|住宿地址|地址|住所|\baddress)\s*[:：]\s*", re.I)
_NEXT_NOTE = re.compile(r"[\n;；|｜·]|(?:[,，。]\s*|\s+)(?=(?:入住|退房|早餐|押金|预订编号|check[ -]?(?:in|out)|breakfast))", re.I)


def _address_span(note):
    if not isinstance(note, str) or not note:
        return None
    label = _ADDRESS_LABEL.search(note)
    start = label.end() if label else 0
    delimiter = _NEXT_NOTE.search(note, start)
    end = delimiter.start() if delimiter else len(note)
    value = note[start:end].strip()
    if not value:
        return None
    if label:
        return label.start(), end, value
    if re.search(r"入住|退房|预订|確認|check[ -](?:in|out)", value, re.I):
        return None
    if (re.match(r"^〒\s*\d{3}[-−－]\d{4}\s*\S+", value)
            or re.search(r"[都道府県市区縣县區鎮镇].*(?:路|街|巷|道|丁目)\s*\d+(?:[-－]\d+)*(?:号|號)?", value)
            or re.search(r"\d+\s*丁目\s*\d+", value)
            or re.search(r"^\d+\s+.+\b(?:street|avenue|road|lane|boulevard|chome)\b", value, re.I)):
        return start, end, value
    return None


def legacy_address(*notes):
    """Older stay cards stored an address alongside booking notes."""
    for note in notes:
        if span := _address_span(note):
            return span[2][:400]
    return ""


def location_note(note):
    """Display only the remaining notes, preserving the unmodified booking text in storage."""
    if span := _address_span(note):
        return " · ".join(part for part in (note[:span[0]].strip(_NOTE_SEPARATORS),
                                            note[span[1]:].strip(_NOTE_SEPARATORS)) if part)
    return note or ""


def address_identity(value):
    value = unicodedata.normalize("NFKC", value).casefold().translate(str.maketrans(
        {"东": "東", "區": "区", "－": "-", "−": "-", "‐": "-", "–": "-", "—": "-"}))
    postal = set(re.findall(r"(?<!\d)\d{3}-\d{4}(?!\d)", value))
    value = re.sub(r"(?:〒|邮编|郵便番号)?\s*\b\d{3}-\d{4}\b", "", value)
    value = re.sub(r"(?:〒|邮编|郵便番号)\s*\d{3}-\d{4}", "", value)
    value = re.sub(r"(?<=\d)\s*(?:丁目|番地|番|chome)[\s-]*(?=\d)", "-", value)
    value = re.sub(r"(?<=\d)号", "", value)
    value = re.sub(r"(?<!\d)-|-(?!\d)", "", value)
    value = value.removeprefix("日本").removesuffix("japan")
    return re.sub(r"[^\w-]+", "", value), postal


def same_address(value, variants):
    primary = re.split(r"[（(]", value, maxsplit=1)[0]
    identity, postal = address_identity(primary)
    if not identity:
        return False
    expected_postal = address_identity(variants[0])[1]
    if postal and expected_postal and postal != expected_postal:
        return False
    return any(identity == address_identity(variant)[0] for variant in variants)


_DECIMAL = r"[+-]?\d{1,3}(?:\.\d+)?"
_PAIR = re.compile(rf"({_DECIMAL})\s*,\s*({_DECIMAL})")
_GOOGLE_HOST = re.compile(r"(?:(?:www|maps)\.)?google\.(?:com|co\.jp|co\.uk|cn|com\.hk|com\.tw|ca|de|fr|com\.au)")


def _coordinates(pair):
    if pair:
        lat, lon = float(pair[0]), float(pair[1])
        if -90 <= lat <= 90 and -180 <= lon <= 180:
            return lat, lon
    return None


def explicit_coordinates(address):
    """Recognize explicit pins only. Google camera centres and opaque short links are not pins."""
    value = unicodedata.normalize("NFKC", address).strip()
    plain = re.fullmatch(rf"(?:(?:geo:|经纬度[:：]?|坐标[:：]?)\s*)?{_PAIR.pattern}", value, re.I)
    if plain:
        return _coordinates(plain.groups())
    if not value.startswith("https://"):
        return None
    try:
        url = urllib.parse.urlsplit(value)
        if (not _GOOGLE_HOST.fullmatch(url.hostname or "") or url.username or url.password
                or url.port not in (None, 443)):
            return None
    except ValueError:
        return None
    path = urllib.parse.unquote(url.path)
    if not (path == "/maps" or path.startswith("/maps/") or
            (url.hostname.startswith("maps.") and path in ("", "/"))):
        return None
    if path.startswith("/maps/dir/"):
        return None
    params = urllib.parse.parse_qs(url.query)
    points = []
    for key in ("query", "q"):
        for candidate in params.get(key, []):
            if pair := _PAIR.fullmatch(candidate.strip()):
                points.append(pair.groups())
    if path.startswith("/maps/place/"):
        label = path.split("/", 4)[3]
        if pair := _PAIR.fullmatch(label.strip()):
            points.append(pair.groups())
        # Google Maps place URLs carry the selected facility separately from the /@... camera.
        data = [part[5:] for part in path.split("/") if part.startswith("data=")] + params.get("data", [])
        for item in data:
            points.extend(re.findall(rf"!3d({_DECIMAL})!4d({_DECIMAL})(?=!|$)", item))
    pins = {_coordinates(point) for point in points}
    return next(iter(pins)) if len(pins) == 1 else None
