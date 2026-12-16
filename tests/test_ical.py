"""Calendar links: events and free nights, as Airbnb writes them."""

import logging

import httpx
import pytest

from app.connectors.ical_reader import IcalReader
from app.engine.actions import ActionError
from app.log_redact import SecretUrlFilter
from tests.test_cloud_connectors import _action

AIRBNB = (
    "BEGIN:VCALENDAR\r\nVERSION:2.0\r\nPRODID:-//Airbnb Inc//Hosting Calendar 1.0//EN\r\n"
    "BEGIN:VEVENT\r\nDTSTART;VALUE=DATE:20261205\r\nDTEND;VALUE=DATE:20261208\r\nUID:a1@airbnb.com\r\n"
    "DESCRIPTION:Reservation URL: https://www.airbnb.com/hosting/reservations/details/HMABC\\n"
    "Phone Number (Last 4 Digits): 1234\r\n"
    "SUMMARY:Reserved\r\nEND:VEVENT\r\n"
    "BEGIN:VEVENT\r\nDTSTART;VALUE=DATE:20261201\r\nDTEND;VALUE=DATE:20261203\r\nUID:a0@airbnb.com\r\n"
    "SUMMARY:Airbnb (Not available)\r\nEND:VEVENT\r\n"
    "BEGIN:VEVENT\r\nDTSTART;VALUE=DATE:20261210\r\nDTEND;VALUE=DATE:20261212\r\nUID:a2\r\nSTATUS:CANCELLED\r\n"
    "SUMMARY:A long title that is\r\n  folded onto the next line\r\nEND:VEVENT\r\n"
    "END:VCALENDAR\r\n"
)


def test_events_come_in_date_order_with_nights_and_unfolded_text():
    events = IcalReader.events(AIRBNB)
    assert [e["uid"] for e in events] == ["a0@airbnb.com", "a1@airbnb.com", "a2"]
    stay = events[1]
    assert (stay["start"], stay["end"], stay["nights"], stay["all_day"]) == ("2026-12-05", "2026-12-08", 3, True)
    assert "Last 4 Digits): 1234" in stay["description"] and "\n" in stay["description"]
    assert (
        events[2]["summary"] == "A long title that is folded onto the next line" and events[2]["status"] == "CANCELLED"
    )


def test_a_period_keeps_only_the_events_that_touch_it():
    events = IcalReader.events(AIRBNB, start="2026-12-03", end="2026-12-06")
    assert [e["uid"] for e in events] == ["a1@airbnb.com"]  # a0 ends the 3rd, the stay starts the 5th
    assert IcalReader.events(AIRBNB, limit=1)[0]["uid"] == "a0@airbnb.com"


def test_free_nights_skip_booked_stretches_and_cancelled_events():
    free = IcalReader.gaps(IcalReader.events(AIRBNB), "2026-12-01", "2026-12-15")
    assert free == [
        {"from": "2026-12-03", "to": "2026-12-05", "nights": 2},
        {"from": "2026-12-08", "to": "2026-12-15", "nights": 7},  # cancelled 10th-12th doesn't block
    ]
    with pytest.raises(ValueError):
        IcalReader.gaps([], "2026-12-05", "2026-12-01")


def test_times_and_things_that_are_not_calendars():
    text = (
        "BEGIN:VCALENDAR\nBEGIN:VEVENT\nDTSTART:20261205T150000Z\nDTEND:20261206T110000Z\nUID:t\n"
        "END:VEVENT\nEND:VCALENDAR"
    )
    (event,) = IcalReader.events(text)
    assert (event["start"], event["end"], event["all_day"], event["nights"]) == (
        "2026-12-05T15:00:00Z", "2026-12-06T11:00:00Z", False, 1,
    )  # fmt: skip
    with pytest.raises(ValueError):
        IcalReader.events("<html>sign in</html>")


async def test_each_listing_is_one_connection_whose_login_is_its_link():
    def serve(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, text=AIRBNB, headers={"content-type": "text/calendar"})

    link = "https://www.airbnb.com/calendar/ical/1.ics?s=abc"
    secret = {"token": link}
    events = _action("ical", "read_calendar", serve)
    params = events._checked({"from": "2026-12-04"})
    assert str(events._request({"params": params}, secret).url) == link  # the link's own query is kept
    value = events._result(await events._send(params, secret), params)["value"]
    assert [e["uid"] for e in value] == ["a1@airbnb.com", "a2"]
    gaps = _action("ical", "free_nights", serve)
    params = gaps._checked({"from": "2026-12-01", "to": "2026-12-10"})
    value = gaps._result(await gaps._send(params, secret), params)["value"]
    assert [(g["from"], g["nights"]) for g in value] == [("2026-12-03", 2), ("2026-12-08", 2)]
    html = _action("ical", "read_calendar", lambda request: httpx.Response(200, text="<html>login</html>"))
    params = html._checked({})
    with pytest.raises(ActionError):
        html._result(await html._send(params, secret), params)


def test_a_calendar_link_is_kept_out_of_the_logs():
    record = logging.LogRecord(
        "httpx",
        logging.INFO,
        "",
        0,
        'HTTP Request: GET %s "HTTP/1.1 200 OK"',
        ("https://www.airbnb.com/calendar/ical/1.ics?s=SECRET",),
        None,
    )
    SecretUrlFilter().filter(record)
    assert "SECRET" not in record.getMessage() and "www.airbnb.com" in record.getMessage()
