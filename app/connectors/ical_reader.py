"""An .ics calendar as events (read_as: ical): {uid, summary, description, status, start, end, all_day, nights}, or
the free stretches between them (ical_gaps). RRULE isn't expanded: booking calendars don't use it."""

import re
from datetime import date, timedelta

MAX_EVENTS = 500


class IcalReader:
    @staticmethod
    def events(text: str, start: str = "", end: str = "", limit: int = MAX_EVENTS) -> list[dict]:
        """ValueError when not a calendar. start and end keep only events touching that period."""
        lines = IcalReader._unfold(text)
        if not any(line.upper().startswith("BEGIN:VCALENDAR") for line in lines):
            raise ValueError("Not an iCalendar file (it should start with BEGIN:VCALENDAR)")
        found: list[dict] = []
        current: dict | None = None
        for line in lines:
            tag = line.upper()
            if tag == "BEGIN:VEVENT":
                current = {}
            elif tag == "END:VEVENT" and current is not None:
                found.append(IcalReader._event(current))
                current = None
            elif current is not None and ":" in line:
                name, _, value = line.partition(":")
                key, *options = name.split(";")
                current[key.upper()] = (value, options)
        found.sort(key=lambda e: e["start"])
        return [e for e in found if IcalReader._touches(e, start, end)][: max(1, min(limit, MAX_EVENTS))]

    @staticmethod
    def gaps(events: list[dict], start: str, end: str) -> list[dict]:
        """Free whole days between start and end: [{from, to, nights}]. Cancelled events don't count."""
        first, last = IcalReader._day(start), IcalReader._day(end)
        if first is None or last is None or last <= first:
            raise ValueError("Give from and to as dates (like 2026-12-01), with to after from")
        busy = sorted(
            (IcalReader._day(e["start"]), IcalReader._day(e["end"]) or IcalReader._day(e["start"]))
            for e in events
            if e["status"] != "CANCELLED" and IcalReader._day(e["start"])
        )
        free: list[dict] = []
        cursor = first
        for begin, finish in busy:
            if begin > cursor and cursor < last:
                free.append(IcalReader._span(cursor, min(begin, last)))
            cursor = max(cursor, finish)
        if cursor < last:
            free.append(IcalReader._span(cursor, last))
        return [g for g in free if g["nights"] > 0]

    @staticmethod
    def _span(first: date, last: date) -> dict:
        return {"from": first.isoformat(), "to": last.isoformat(), "nights": (last - first).days}

    @staticmethod
    def _unfold(text: str) -> list[str]:
        """A line starting with a space or tab continues the previous one."""
        lines: list[str] = []
        for raw in text.replace("\r\n", "\n").replace("\r", "\n").split("\n"):
            if raw[:1] in (" ", "\t") and lines:
                lines[-1] += raw[1:]
            elif raw.strip():
                lines.append(raw.rstrip())
        return lines

    @staticmethod
    def _event(props: dict) -> dict:
        def value(name: str) -> str:
            return IcalReader._unescape(props.get(name, ("", []))[0])

        start, all_day = IcalReader._when(props.get("DTSTART"))
        end, _ = IcalReader._when(props.get("DTEND"))
        first, last = IcalReader._day(start), IcalReader._day(end or start)
        return {
            "uid": value("UID"),
            "summary": value("SUMMARY"),
            "description": value("DESCRIPTION"),
            "status": value("STATUS").upper(),
            "start": start,
            "end": end or start,
            "all_day": all_day,
            "nights": (last - first).days if first and last else 0,
        }

    @staticmethod
    def _when(prop: tuple | None) -> tuple[str, bool]:
        """(ISO text, whole day?) of a DTSTART or DTEND."""
        if not prop:
            return "", False
        raw, options = prop
        raw = raw.strip()
        if "VALUE=DATE" in [o.upper() for o in options] or (len(raw) == 8 and raw.isdigit()):
            return f"{raw[:4]}-{raw[4:6]}-{raw[6:8]}", True
        if len(raw) >= 15 and raw[8:9].upper() == "T":
            stamp = f"{raw[:4]}-{raw[4:6]}-{raw[6:8]}T{raw[9:11]}:{raw[11:13]}:{raw[13:15]}"
            return stamp + ("Z" if raw.upper().endswith("Z") else ""), False
        return raw, False

    @staticmethod
    def _day(text: str) -> date | None:
        try:
            return date.fromisoformat(text[:10])
        except ValueError:
            return None

    @staticmethod
    def _unescape(text: str) -> str:
        """\\n is a line break; \\, \\; and \\\\ stand for the plain character."""
        return re.sub(r"\\(.)", lambda m: "\n" if m.group(1) in "nN" else m.group(1), text)

    @staticmethod
    def _touches(event: dict, start: str, end: str) -> bool:
        first, last = IcalReader._day(event["start"]), IcalReader._day(event["end"])
        low, high = IcalReader._day(start), IcalReader._day(end)
        if first is None:
            return False
        last = last if last and last > first else first + timedelta(days=1)
        return (low is None or last > low) and (high is None or first < high)
