"""A flight event and its citation must come from the same completed search answer."""
import io
import json
from datetime import UTC, date, datetime
from functools import partial

import pytest

from server import llm, ops


DAY = date(2031, 4, 10)
CHECKED = datetime(2031, 4, 10, 9, tzinfo=UTC)
URL = "https://airport.example/live"
SEARCH = {"type": "web_search_call", "status": "completed"}


def _claim(**fields):
    return json.dumps(dict({"flight_number": "MM578", "departure_date": DAY.isoformat(),
                            "status": "landed", "event_time": "2031-04-10T17:45:00+09:00",
                            "source_url": URL}, **fields))


def _message(text, *, cited=True, **fields):
    annotations = [{"type": "url_citation", "url": URL, "title": "Report"}] if cited else []
    return {"type": "message", "content": [{"type": "output_text", "text": text, "annotations": annotations}], **fields}


@pytest.fixture
def gateway(monkeypatch):
    cfg = dict(base_url="https://gateway.example", api_key="test", effective_proxy="", fallback_model="",
               provider="openai-compatible")
    monkeypatch.setattr(llm, "_live_config", lambda *_: (cfg, "fixture"))

    class Clock(datetime):
        @classmethod
        def now(cls, tz=None):
            return CHECKED.astimezone(tz)

    monkeypatch.setattr(llm, "datetime", Clock)

    def run(output, *, stream=True, number="MM578", trailing=(), **fields):
        response = {"output": output, **fields}

        class Transport:
            def open(self, req, **kwargs):
                body = json.loads(req.data)
                assert json.loads(body["input"]) == {"flight_number": number, "departure_date": DAY.isoformat()}
                assert body["include"] == ["web_search_call.action.sources"]
                assert bool(body.get("stream")) == stream
                if stream:
                    frames = ({"type": "response.output_text.delta", "delta": _claim()},
                              {"type": "response.completed", "response": response}, *trailing)
                    return io.BytesIO("".join(f"data: {json.dumps(f)}\n\n" for f in frames).encode())
                return io.BytesIO(json.dumps(response).encode())

        monkeypatch.setattr(ops, "build_llm_opener", lambda *_: Transport())
        return llm.try_live_flight_status(None, 1, None, number, DAY, on_stage=list().append if stream else None)

    return run


@pytest.fixture(params=[False, True], ids=["sync", "stream"])
def lookup(gateway, request):
    return partial(gateway, stream=request.param)


def test_final_answer_supersedes_pre_search_text_and_aggregate(lookup):
    early = _message(_claim(), cited=False)
    result = lookup([early, SEARCH, _message(_claim(status="unknown"))], output_text=_claim())
    assert result["web_searched"] and result["flight_status"] is None
    result = lookup([_message(_claim(status="unknown")), SEARCH, _message(_claim())])
    assert result["flight_status"]["status"] == "landed"


@pytest.mark.parametrize("output", [
    [_message(_claim()), SEARCH],
    [SEARCH, _message(_claim()), SEARCH, _message(_claim(), cited=False)],
    [SEARCH, _message(_claim()), {"type": "web_search_call", "status": "failed"}, _message(_claim())],
    [SEARCH, _message(_claim(), status="incomplete")],
    [SEARCH, _message(_claim(), phase="commentary")],
    [SEARCH, _message(_claim(), role="user")],
    [SEARCH, {"type": "message", "content": _message(_claim(), cited=False)["content"] +
              _message(_claim(status="unknown"))["content"]}],
    [SEARCH, _message(_claim() + "\n" + _claim(status="unknown"))],
])
def test_never_borrow_another_response_part_or_use_unfinished_results(lookup, output):
    assert lookup(output)["flight_status"] is None


def test_incomplete_response_is_not_verification(lookup):
    assert lookup([SEARCH, _message(_claim())], status="incomplete")["flight_status"] is None


def test_stream_cannot_splice_late_deltas_into_the_cited_part(gateway):
    for text, delta in [("", _claim()), (_claim()[:-1], "}")]:
        result = gateway([SEARCH, _message(text)], trailing=[{"type": "response.output_text.delta", "delta": delta}])
        assert result["flight_status"] is None


def test_conflicting_terminal_events_void_verification(gateway):
    for kind in ("response.failed", "response.incomplete", "error", "response.completed"):
        tail = {"type": kind, "response": {"output": [SEARCH, _message(_claim())]}}
        result = gateway([SEARCH, _message(_claim())], trailing=[tail])
        assert result["flight_status"] is None and not result["flight_citations"]


@pytest.mark.parametrize("url", ["https://", "https://[", "https://bad host/status", "https://host:bad/",
                                 "https://user@airport.example/", "https://a.example/\nstatus"])
def test_invalid_url_is_not_a_citation_even_when_claim_and_annotation_match(lookup, url):
    message = _message(_claim(source_url=url))
    message["content"][0]["annotations"][0]["url"] = url
    result = lookup([SEARCH, message])
    assert result["flight_status"] is None and not result["flight_citations"]


def test_only_tracking_arguments_can_be_dropped_from_the_source_url(lookup):
    message = _message(_claim(source_url=URL + "?day=10"))
    annotation = message["content"][0]["annotations"][0]
    annotation["url"] = URL + "?day=10&utm_source=chat"
    assert lookup([SEARCH, message])["flight_status"]["status"] == "landed"
    annotation["url"] = URL + "?day=11&utm_source=chat"
    assert lookup([SEARCH, message])["flight_status"] is None


def test_non_tracking_url_fields_survive_verification_byte_for_byte(lookup):
    raw = URL + "?Type=Departure&gate=A%20B&k=1&k=2&standby&ts=~233&literal=%2b#terminal"
    opened = raw.replace("&k=1", "&%75tm_medium=agent&k=1")
    answer = _message(_claim(source_url=raw, status="departed"), cited=False)
    result = lookup([_search(opened), _opened(opened), answer])
    assert result["flight_citations"] == ["airport.example | " + raw]
    for changed in [raw.replace("%20", "+"), raw.replace("&standby&", "&standby=&"),
                    raw.replace("Departure", "Arrival"), raw.replace("k=1&k=2", "k=2&k=1")]:
        assert not lookup([_search(changed), _opened(changed), answer])["flight_status"]


BOARD = {"number": "MM 578", "airport": "NRT", "direction": "arrival",
         "scheduled": "2031-04-10T17:45+09:00", "revised": "2031-04-10T19:00+09:00"}


def _delay(lookup, board, *, url=URL, **fields):
    claim = _claim(**{"status": "delayed", "source_updated_at": "2031-04-10T17:59+09:00",
                      "event_time": None, "board": board, "source_url": url, **fields})
    return lookup([_search(url), _opened(url), _message(claim, cited=False)])


def test_delay_requires_one_matching_row_and_never_promotes_a_passed_estimate(lookup):
    result = _delay(lookup, BOARD, url=URL + "?Type=Arriva&date=2031-04-10")
    assert result["flight_status"]["board"] == dict(BOARD, number="MM578")
    assert result["flight_status"]["event_time"] is None
    stale = _delay(lookup, dict(BOARD, revised="2031-04-10T18:00:00+09:00"))
    assert "revised" not in stale["flight_status"]["board"]
    assert not _delay(lookup, None)["flight_status"]
    assert not _delay(lookup, BOARD, event_time="2031-04-10T17:48+09:00")["flight_status"]
    assert not _delay(lookup, BOARD, source_updated_at="2031-04-10T18:00:01+09:00")["flight_citations"]


@pytest.mark.parametrize("change", [
    {"number": "MM579"}, {"number": None}, {"airport": "fake"}, {"direction": "clock"},
    {"scheduled": "2031-04-10T17:45"}, {"scheduled": "2031-04-09T12:00+09:00", "revised": None},
    {"direction": "departure", "scheduled": "2031-04-11T08:00+09:00", "revised": None},
    {"revised": "2031-04-10T17:40+09:00"}, {"revised": "2031-04-10T19:00+03:00"},
    {"revised": "2031-04-12T18:01+09:00"}, {"revised": 0},
])
def test_contradictory_board_is_not_usable_or_presented_as_a_source(lookup, change):
    result = _delay(lookup, {**BOARD, **change})
    assert result["web_searched"] and not result["flight_status"] and not result["flight_citations"]


@pytest.mark.parametrize("selector", [
    "?Type=Departure", "?date=2031-04-09", "/departures", "?direction=dep&direction=arrival",
    "/arrivals/2031-04-09/MM578", "/#/departures", "/#/arrivals?date=2031-04-09",
    "#!/%64epartures/2031-04-10", "?flightNumber=MM579", "#direction=departure",
])
def test_do_not_change_or_accept_a_conflicting_board_selector(lookup, selector):
    assert not _delay(lookup, BOARD, url=URL + selector)["flight_status"]


def test_local_arrival_date_can_be_the_next_day(lookup):
    row = dict(BOARD, scheduled="2031-04-11T00:30+09:00", revised="2031-04-11T01:05+09:00")
    result = _delay(lookup, row, url=URL + "/arrivals?date=2031-04-11")
    assert result["flight_status"]["board"]["scheduled"] == row["scheduled"]


def test_departure_event_uses_the_board_local_day(lookup):
    row = dict(BOARD, airport="CTS", direction="departure", revised=None)
    def departure(time):
        return lookup([SEARCH, _message(_claim(board=row, status="departed", event_time=time))])
    assert not departure("2031-04-09T20:45+09:00")["flight_status"]
    assert departure("2031-04-10T08:50Z")["flight_status"]


def test_valid_arrival_can_cross_the_date_line(lookup):
    row = dict(BOARD, airport="HNL", scheduled="2031-04-09T22:00-10:00", revised=None)
    answer = _message(_claim(board=row, event_time="2031-04-09T22:20-10:00"))
    assert lookup([SEARCH, answer])["flight_status"]


def test_malformed_gateway_data_is_unverified(lookup):
    message = _message(_claim())
    message["content"][0]["annotations"] = 42
    for output in (42, [SEARCH, message], [dict(SEARCH, error="failed"), _message(_claim())],
                   [SEARCH, _message(_claim(), error="failed")]):
        assert lookup(output)["flight_status"] is None


def test_duplicate_status_keys_do_not_override_unknown(lookup):
    claim = _claim().replace('"status":', '"status":"unknown","status":')
    assert lookup([SEARCH, _message(claim)])["flight_status"] is None


@pytest.mark.parametrize("status,event", [
    ("departed", "2031-04-09T01:00:00+14:00"),
    ("landed", "2031-04-09T09:59:59Z"),
    ("landed", "2031-04-10T17:45:00+15:00"),
    ("diverted", "2031-04-10T09:05:00Z"),
    ("delayed", "2031-04-10T09:05:00Z"),
])
def test_impossible_observed_event_is_not_evidence(status, event):
    claim = _claim(status=status, event_time=event, source_updated_at="2031-04-10T09:00:00Z")
    assert llm._validated_flight_status(claim, ["Report | " + URL], "MM578", DAY, CHECKED) is None


@pytest.mark.parametrize("updated", [
    "2031-04-10T08:44:59Z", "2031-04-10T09:00:01Z", "not a timestamp", "2031-04-10T08:50:00",
])
def test_actual_status_requires_coherent_source_clock(updated):
    assert llm._validated_flight_status(_claim(source_updated_at=updated), ["Report | " + URL],
                                        "MM578", DAY, CHECKED) is None


@pytest.mark.parametrize("status,event,updated", [
    ("landed", "2031-04-09T22:45:00-10:00", "2031-04-10T17:45:00+09:00"),
    ("departed", "2031-04-10T15:45:00+08:00", "2031-04-10T08:00:00Z"),
    ("estimated_arrival", "2031-04-11T00:05:00+09:00", "2031-04-10T08:59:59Z"),
])
def test_zone_offsets_and_future_estimates_are_compared_as_instants(status, event, updated):
    claim = _claim(status=status, event_time=event, source_updated_at=updated)
    assert llm._validated_flight_status(claim, ["Report | " + URL], "MM578", DAY, CHECKED)["status"] == status


def test_single_digit_flight_and_exact_allowlist(lookup):
    for number in ("NH1", "9C8", "U26234"):
        assert lookup([SEARCH, _message(_claim(flight_number=number))], number=number)["flight_status"]
    for number in ("NH", "NH１２", "NH12345", "NH1\nprivate", "NH 1", "1234"):
        assert lookup([], number=number) is None

def _search(url=URL):
    return {**SEARCH, "action": {"type": "search", "sources": [{"type": "url", "url": url}]}}


def _opened(url=URL):
    return {**SEARCH, "action": {"type": "open_page", "url": url}}


def test_verified_opened_source_can_substantiate_a_json_answer_without_inline_annotations(lookup):
    output = [_search(URL + "?utm_source=example"), _opened(), _message(_claim(), cited=False)]
    status = lookup(output)["flight_status"]
    assert status and status["citation"] == f"airport.example | {URL}"


@pytest.mark.parametrize("trace", [
    [_search()], [_opened()], [_opened(), _search()],
    [_search(URL + "?date=yesterday"), _opened()], [_search(), _opened(URL + "/other")],
    [_search(), _message("other answer"), _opened()], [_search(), _opened(), SEARCH],
    [_search(), {**_opened(), "status": "failed"}], [{**_search(), "status": "failed"}, _opened()],
    [_search(), {**SEARCH, "action": 1}], [{**SEARCH, "action": {"type": "search", "sources": 1}}, _opened()],
])
def test_only_match_an_actually_opened_result_from_the_same_search_sequence(lookup, trace):
    result = lookup([*trace, _message(_claim(), cited=False)])
    assert not result["flight_citations"] and not result["flight_status"]


def test_opened_link_does_not_override_a_conflicting_inline_citation(lookup):
    answer = _message(_claim())
    answer["content"][0]["annotations"][0]["url"] += "/other"
    assert not lookup([_search(), _opened(), answer])["flight_status"]


def test_diversion_must_be_possible_on_the_service_date(lookup):
    for stamp, updated in (("2027-04-02T00:02:00Z", "2031-04-10T08:59:00Z"),
                           (None, "2031-04-09T01:00:00Z")):
        claim = _claim(status="diverted", event_time=stamp, source_updated_at=updated)
        assert not lookup([SEARCH, _message(claim)])["flight_status"]


def test_inline_citation_cannot_override_conflicting_tool_evidence(lookup):
    other = URL + "/other"
    result = lookup([_search(other), _opened(other), _message(_claim())])
    assert result["flight_status"] is None
