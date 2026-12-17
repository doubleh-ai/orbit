"""Whitelisted itinerary details for links that explicitly include them."""

import re
from datetime import date, timedelta

from . import timezones, travel, trip_status

_TIME = re.compile(r"(?:[01]\d|2[0-3]):[0-5]\d")
_ROUTE = re.compile(r"\s*(?:→|->|—>)\s*")
_FLIGHT_NUMBER = re.compile(r"(?:[A-Z]{2}|[A-Z]\d|\d[A-Z])\d{1,4}[A-Z]?")
_PRIVATE_REFERENCE_LABEL = re.compile(
    r"(?:\b(?:pnr|record locator|(?:booking|reservation|confirmation|ticket|order|seat|room)"
    r"\s+(?:code|reference|number|no\.?))\b|订位编号|预订编号|预订号|确认号|票号|订单号)[\s.:：#-]*",
    re.I,
)
_TITLED_DATE = re.compile(
    r"\s*[·|｜]\s*(?:\d{4}[-/年]\s*)?\d{1,2}\s*(?:月|[-/])\s*\d{1,2}\s*日?"
    r"\s*[–—−-]\s*(?:\d{1,2}\s*(?:月|[/]))?\s*\d{1,2}\s*日?\s*$"
)


def verified_city(address, title):
    """Return a known city in the item's own address or title, never the full address."""
    localities = {**travel.WEATHER_COORDS, "東京": travel.WEATHER_COORDS["tokyo"]}
    for text in (address, title["zh"], title["en"]):
        matches = {
            (info[2], info[3]) for label, info in localities.items()
            if (re.search(r"(?<![a-z])" + re.escape(label) + r"(?![a-z])", text.casefold()) if label.isascii()
                else label in text)
        }
        # Province plus its city is common in Japanese addresses.
        if len(matches) > 1:
            matches.discard(("北海道", "Hokkaido"))
        if len(matches) == 1:
            zh, en = next(iter(matches))
            return {"zh": zh, "en": en}
        if matches:
            break
    return {"zh": "", "en": ""}


def _end_date(row, start):
    if not start:
        return ""
    if row["kind"] == "transit" and _TIME.fullmatch(row["end_time"]):
        offset = row["day_offset"]
    elif row["kind"] == "stay" and row["end_day"] > row["day_index"]:
        offset = row["end_day"] - row["day_index"]
    else:
        return ""
    try:
        return (date.fromisoformat(start) + timedelta(days=offset)).isoformat()
    except (ValueError, OverflowError):
        return ""


def _travel_endpoints(title):
    origin = {"zh": "", "en": ""}
    destination = origin.copy()
    for lang, label in title.items():
        parts = _ROUTE.split(label)
        if len(parts) == 2 and all(parts):
            origin[lang], destination[lang] = parts
    return origin, destination


def _public_flight_number(row, title):
    badge = row["code_badge"].strip().upper().replace(" ", "")
    if not _FLIGHT_NUMBER.fullmatch(badge) or not _TIME.fullmatch(row["start_time"]):
        return ""
    # The same badge column also stores private reservation references. Share a flight number
    # only with a known flight route and no indication that the badge denotes a private reference.
    origin, destination = travel.infer_transit_codes(title["zh"], title["en"])
    if not (origin and destination and origin != destination):
        return ""
    for value in (row["title_zh"], row["title_en"], row["meta_zh"], row["meta_en"]):
        for marker in _PRIVATE_REFERENCE_LABEL.finditer(value):
            if value[marker.end():].upper().replace(" ", "").startswith(badge):
                return ""
    return badge


def add_details(payload, rows, roster):
    trip = payload["trip"]
    title = trip["title"]
    heading = {lang: _TITLED_DATE.sub("", text).strip() for lang, text in title.items()}
    if heading != title:
        trip["display_title"] = {lang: value or title[lang] for lang, value in heading.items()}

    identities = {
        person["username"]: chr(65 + index) if index < 26 else f"A{index - 24}"
        for index, person in enumerate(roster)
    }
    dates = {alias: [] for alias in identities.values()}
    shared_dates = []
    for row, item in zip(rows, payload["items"], strict=True):
        end_date = _end_date(row, item["date"])
        if end_date:
            item["end_date"] = end_date
        if _TIME.fullmatch(row["end_time"]) and row["kind"] in ("transit", "stay"):
            item["end_time"] = row["end_time"]
        if row["kind"] == "transit":
            for key, source in (("origin_timezone", "origin_tz"), ("destination_timezone", "dest_tz")):
                if timezones.valid_tz(row[source]):
                    item[key] = row[source]
            origin, destination = _travel_endpoints(item["title"])
            if any(origin.values()):
                item.update(origin=origin, destination=destination)
            if trip_status.is_rail(row):
                item["transport_mode"] = "rail"
                # Keep the badge private. Train numbers and order references share one free-form field.
            elif flight := _public_flight_number(row, item["title"]):
                item["flight_number"] = flight

        requested = travel.parse_travelers_json(row["travelers_json"])
        assigned = [identities[name] for name in requested if name in identities]
        item_dates = [value for value in (item["date"], end_date) if value]
        if not requested or set(requested) == identities.keys():
            item["traveler_ids"] = []
            shared_dates.extend(item_dates)
            for period in dates.values():
                period.extend(item_dates)
        elif assigned:
            item["traveler_ids"] = assigned
            for alias in assigned:
                dates[alias].extend(item_dates)
    if len(dates) > 1:
        payload["travelers"] = [
            {"id": alias, "start_date": min(period, default=""), "end_date": max(period, default="")}
            for alias, period in dates.items()
        ]
        if shared_dates:
            trip.update(shared_start_date=min(shared_dates), shared_end_date=max(shared_dates))
    return payload
