"""Calendar zone ("캘린더 구역"): reading the schedule file, kept free of Qt so it can be tested anywhere.

The file is written by the user's mail backup program (MailBackup\\일정\\위젯일정.json):

    {
      "generated_at": "2026-12-13T06:00:00+03:00",
      "range_start": "2026-12-01", "range_end": "2027-01-31",
      "events": [
        {"uid": "...", "title": "주간 회의", "start": "2026-12-14T09:00:00+03:00",
         "end": "2026-12-14T10:00:00+03:00", "all_day": false, "location": "회의실", "mine": true}
      ]
    }

``mine`` true = the user's own event (drawn bold), false = for reference (drawn faded).
VerseDesk only reads the file; it never writes or changes it.

Times: an event with a time zone is shown in this PC's local time; one without is taken
as local time already.  An all-day event keeps its calendar date(s) as written, and its
end date is exclusive (the usual calendar convention: 12-13 to 12-14 = one day, the 13th).
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from datetime import date, datetime, time, timedelta
from pathlib import Path
from typing import Any

MAX_FILE_BYTES = 20 * 1024 * 1024
MAX_EVENTS = 5000
TITLE_MAX = 200

NO_TITLE = "(제목 없음)"
WEEKDAYS = "월화수목금토일"  # date.weekday(): Monday = 0


class CalendarFileError(Exception):
    """The file is there but cannot be used (shown quietly in the zone)."""


@dataclass(frozen=True)
class Event:
    title: str
    start: datetime  # local, naive
    end: datetime  # local, naive; > start (or == start for a moment-in-time event)
    all_day: bool
    location: str
    mine: bool
    first_day: date
    last_day: date  # inclusive

    def touches(self, day: date) -> bool:
        return self.first_day <= day <= self.last_day


@dataclass
class CalendarData:
    events: list[Event] = field(default_factory=list)
    generated_at: datetime | None = None
    range_start: date | None = None
    range_end: date | None = None
    skipped: int = 0  # entries that could not be read

    def days_in_month(self, year: int, month: int) -> dict[int, bool]:
        """Day of month -> True when one of the user's own events touches it, False when only
        reference events do."""
        first = date(year, month, 1)
        last = (first.replace(day=28) + timedelta(days=4)).replace(day=1) - timedelta(days=1)
        out: dict[int, bool] = {}
        for e in self.events:
            if e.last_day < first or e.first_day > last:
                continue
            d = max(e.first_day, first)
            stop = min(e.last_day, last)
            while d <= stop:
                out[d.day] = out.get(d.day, False) or e.mine
                d += timedelta(days=1)
        return out

    def on_day(self, day: date) -> list[Event]:
        return sorted((e for e in self.events if e.touches(day)), key=_order)

    def agenda(self, now: datetime, limit: int = 60) -> list[tuple[date, list[Event]]]:
        """Today's events (all of them, also those already over) and the upcoming ones,
        grouped by day in time order.  An event that began on an earlier day and is still
        going on is listed under today."""
        today = now.date()
        picked: list[tuple[date, Event]] = []
        for e in self.events:
            if e.last_day < today:
                continue
            if e.first_day <= today:
                picked.append((today, e))
            else:
                picked.append((e.first_day, e))
        picked.sort(key=lambda de: (de[0], _order(de[1])))
        groups: list[tuple[date, list[Event]]] = []
        for d, e in picked[:limit]:
            if not groups or groups[-1][0] != d:
                groups.append((d, []))
            groups[-1][1].append(e)
        return groups


def _order(e: Event) -> tuple:
    return (not e.all_day, e.start, not e.mine, e.title)


# --------------------------------------------------------------------------- reading


def _text(v: Any, limit: int) -> str:
    if not isinstance(v, str):
        return ""
    return " ".join(v.split())[:limit]


def _parse_when(v: Any) -> tuple[datetime, bool] | None:
    """(local naive datetime, had a time part) from an ISO text, or None."""
    if not isinstance(v, str) or not v.strip():
        return None
    s = v.strip()
    if s.endswith(("Z", "z")):
        s = s[:-1] + "+00:00"
    try:
        if len(s) == 10:
            return datetime.combine(date.fromisoformat(s), time()), False
        dt = datetime.fromisoformat(s)
    except ValueError:
        return None
    if dt.tzinfo is not None:
        try:
            dt = dt.astimezone().replace(tzinfo=None)  # this PC's local time
        except (OverflowError, OSError, ValueError):
            return None
    return dt, True


def _date_part(v: Any) -> date | None:
    if not isinstance(v, str):
        return None
    try:
        return date.fromisoformat(v.strip()[:10])
    except ValueError:
        return None


def event_from_dict(d: Any) -> Event | None:
    if not isinstance(d, dict):
        return None
    all_day = d.get("all_day") is True
    start = _parse_when(d.get("start"))
    if start is None:
        return None
    end = _parse_when(d.get("end"))
    title = _text(d.get("title"), TITLE_MAX) or NO_TITLE
    location = _text(d.get("location"), TITLE_MAX)
    mine = d.get("mine") is not False  # missing = the user's own
    if all_day:
        # The calendar date as written, not moved by the time zone.
        first = _date_part(d.get("start"))
        if first is None:
            return None
        last = _date_part(d.get("end")) if end is not None else None
        if last is None or last <= first:
            last = first
        else:
            last = last - timedelta(days=1)  # the end date is exclusive
        last = min(last, first + timedelta(days=366))
        s = datetime.combine(first, time())
        return Event(title, s, datetime.combine(last + timedelta(days=1), time()), True, location, mine, first, last)
    s = start[0]
    e = end[0] if end is not None else s
    if e < s:
        e = s
    e = min(e, s + timedelta(days=366))
    last_moment = e - timedelta(microseconds=1) if e > s else e  # ending at 00:00 does not touch that day
    return Event(title, s, e, False, location, mine, s.date(), last_moment.date())


def parse_calendar(raw: bytes) -> CalendarData:
    if len(raw) > MAX_FILE_BYTES:
        raise CalendarFileError("파일이 너무 큽니다")
    try:
        text = raw.decode("utf-8-sig")
    except UnicodeDecodeError:
        raise CalendarFileError("UTF-8 텍스트가 아닙니다") from None
    try:
        data = json.loads(text)
    except json.JSONDecodeError as e:
        raise CalendarFileError(f"JSON 형식 오류 ({e.lineno}번째 줄)") from None
    if not isinstance(data, dict) or not isinstance(data.get("events"), list):
        raise CalendarFileError("\"events\" 목록이 없습니다")
    out = CalendarData()
    gen = _parse_when(data.get("generated_at"))
    out.generated_at = gen[0] if gen else None
    out.range_start = _date_part(data.get("range_start"))
    out.range_end = _date_part(data.get("range_end"))
    seen: set[tuple] = set()
    for entry in data["events"][:MAX_EVENTS]:
        e = event_from_dict(entry)
        if e is None:
            out.skipped += 1
            continue
        key = (e.title, e.start, e.end, e.all_day, e.mine)
        if key in seen:
            continue
        seen.add(key)
        out.events.append(e)
    out.skipped += max(0, len(data["events"]) - MAX_EVENTS)
    return out


# --------------------------------------------------------------------------- holidays


class Holidays:
    """Korean and Malagasy public holidays from versedesk/data/holidays.json (built by
    tools/build_holidays.py).  Missing or broken table = no holidays shown."""

    COUNTRIES = (("KR", "한국"), ("MG", "마다가스카르"))

    def __init__(self, table: dict[str, dict[str, str]] | None = None):
        self._days: dict[date, list[tuple[str, str]]] = {}
        for code, _label in self.COUNTRIES:
            for iso, name in ((table or {}).get(code) or {}).items():
                try:
                    d = date.fromisoformat(iso)
                except (TypeError, ValueError):
                    continue
                if isinstance(name, str) and name:
                    self._days.setdefault(d, []).append((code, name))

    @classmethod
    def load(cls, path: Path) -> "Holidays":
        try:
            table = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return cls()
        return cls(table if isinstance(table, dict) else None)

    def on(self, day: date) -> list[tuple[str, str]]:
        return list(self._days.get(day, ()))

    def is_korean(self, day: date) -> bool:
        return any(code == "KR" for code, _ in self._days.get(day, ()))

    def is_holiday(self, day: date) -> bool:
        return day in self._days

    def label(self, day: date) -> str:
        """'한국 추석 · 마다가스카르 Christmas Day'."""
        names = dict(self.COUNTRIES)
        return " · ".join(f"{names[c]} {n}" for c, n in self._days.get(day, ()))


# --------------------------------------------------------------------------- text helpers


def day_heading(day: date, today: date) -> str:
    base = f"{day.month}월 {day.day}일 ({WEEKDAYS[day.weekday()]})"
    if day == today:
        return f"오늘 · {base}"
    if day == today + timedelta(days=1):
        return f"내일 · {base}"
    return base


def time_label(e: Event, day: date) -> str:
    if e.all_day:
        return "종일"
    if e.first_day < day:
        return "계속"
    return f"{e.start.hour:02d}:{e.start.minute:02d}"


def describe(e: Event) -> str:
    """One line for a tooltip."""
    when = "종일" if e.all_day else f"{e.start.hour:02d}:{e.start.minute:02d}–{e.end.hour:02d}:{e.end.minute:02d}"
    tail = f" ({e.location})" if e.location else ""
    return f"{when} {e.title}{tail}" + ("" if e.mine else " [참고]")


__all__ = [
    "CalendarData", "CalendarFileError", "Event", "Holidays", "parse_calendar", "event_from_dict",
    "day_heading", "time_label", "describe",
]
