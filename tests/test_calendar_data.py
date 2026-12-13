"""Calendar zone data: reading 위젯일정.json, days with events, the agenda, holidays."""

import json
from datetime import date, datetime, timedelta, timezone

import pytest

from versedesk import paths
from versedesk.calendar_data import (
    CalendarFileError,
    Holidays,
    day_heading,
    event_from_dict,
    parse_calendar,
    time_label,
)


def _file(events, **top):
    data = {"generated_at": "2026-12-13T06:00:00+03:00", "range_start": "2026-12-01",
            "range_end": "2027-01-31", "events": events}
    data.update(top)
    return json.dumps(data, ensure_ascii=False).encode("utf-8")


def _local(iso):
    """What the app shows for an aware ISO time: this PC's local time, naive."""
    return datetime.fromisoformat(iso).astimezone().replace(tzinfo=None)


def test_a_timed_event_is_shown_in_local_time():
    e = event_from_dict({"title": "회의", "start": "2026-12-14T09:00:00+03:00",
                         "end": "2026-12-14T10:00:00+03:00", "all_day": False, "mine": True})
    assert e.start == _local("2026-12-14T09:00:00+03:00")
    assert e.end - e.start == timedelta(hours=1)
    assert e.mine and not e.all_day


def test_zulu_and_naive_times_are_accepted():
    z = event_from_dict({"title": "a", "start": "2026-12-14T06:00:00Z"})
    assert z.start == datetime(2026, 12, 14, 6, 0, tzinfo=timezone.utc).astimezone().replace(tzinfo=None)
    n = event_from_dict({"title": "b", "start": "2026-12-14T09:30:00"})
    assert n.start == datetime(2026, 12, 14, 9, 30)  # no zone: already local


def test_all_day_end_date_is_exclusive_and_not_moved_by_time_zones():
    one = event_from_dict({"title": "휴가", "start": "2026-12-24", "end": "2026-12-25", "all_day": True})
    assert (one.first_day, one.last_day) == (date(2026, 12, 24), date(2026, 12, 24))
    three = event_from_dict({"title": "출장", "start": "2026-12-28T00:00:00+09:00",
                             "end": "2026-12-31T00:00:00+09:00", "all_day": True})
    assert (three.first_day, three.last_day) == (date(2026, 12, 28), date(2026, 12, 30))
    no_end = event_from_dict({"title": "x", "start": "2026-12-24", "all_day": True})
    assert no_end.first_day == no_end.last_day == date(2026, 12, 24)


def test_an_event_ending_at_midnight_does_not_touch_the_next_day():
    e = event_from_dict({"title": "저녁", "start": "2026-12-14T22:00:00", "end": "2026-12-15T00:00:00"})
    assert e.last_day == date(2026, 12, 14)
    late = event_from_dict({"title": "야간", "start": "2026-12-14T22:00:00", "end": "2026-12-15T02:00:00"})
    assert late.last_day == date(2026, 12, 15)


def test_mine_false_is_reference_and_missing_mine_is_the_users_own():
    assert event_from_dict({"title": "a", "start": "2026-12-14", "all_day": True, "mine": False}).mine is False
    assert event_from_dict({"title": "a", "start": "2026-12-14", "all_day": True}).mine is True


def test_unusable_entries_are_skipped_not_fatal():
    data = parse_calendar(_file([
        {"title": "ok", "start": "2026-12-14T09:00:00+03:00"},
        {"title": "no start"},
        {"title": "bad", "start": "tomorrow"},
        "not an object",
        {"start": "2026-12-15", "all_day": True},  # no title
    ]))
    assert [e.title for e in data.events] == ["ok", "(제목 없음)"]
    assert data.skipped == 3
    assert data.generated_at == _local("2026-12-13T06:00:00+03:00")
    assert data.range_end == date(2027, 1, 31)


def test_duplicates_are_listed_once():
    ev = {"title": "회의", "start": "2026-12-14T09:00:00+03:00", "end": "2026-12-14T10:00:00+03:00"}
    assert len(parse_calendar(_file([ev, dict(ev, uid="other")])).events) == 1


@pytest.mark.parametrize("raw", [b"", b"{", b"[]", b'{"events": 3}', "한".encode("utf-16"), b"\xff\xfe\x00"])
def test_a_broken_file_raises_a_quiet_error(raw):
    with pytest.raises(CalendarFileError):
        parse_calendar(raw)


def test_a_bom_is_fine():
    assert parse_calendar(b"\xef\xbb\xbf" + _file([])).events == []


def test_days_in_month_marks_own_and_reference_days():
    data = parse_calendar(_file([
        {"title": "내 일정", "start": "2026-12-14T09:00:00", "mine": True},
        {"title": "참고", "start": "2026-12-15T09:00:00", "mine": False},
        {"title": "둘 다", "start": "2026-12-16T09:00:00", "mine": False},
        {"title": "둘 다2", "start": "2026-12-16T11:00:00", "mine": True},
        {"title": "해 넘김", "start": "2026-12-31", "end": "2027-01-03", "all_day": True, "mine": False},
    ]))
    marks = data.days_in_month(2026, 12)
    assert marks == {14: True, 15: False, 16: True, 31: False}
    assert data.days_in_month(2027, 1) == {1: False, 2: False}


def test_agenda_today_and_upcoming_in_order():
    data = parse_calendar(_file([
        {"title": "지난주", "start": "2026-12-07T09:00:00"},
        {"title": "오후", "start": "2026-12-13T15:00:00", "end": "2026-12-13T16:00:00"},
        {"title": "아침(끝남)", "start": "2026-12-13T08:00:00", "end": "2026-12-13T09:00:00"},
        {"title": "종일", "start": "2026-12-13", "all_day": True},
        {"title": "어제부터", "start": "2026-12-12T20:00:00", "end": "2026-12-13T11:00:00"},
        {"title": "내일", "start": "2026-12-14T10:00:00", "mine": False},
    ]))
    now = datetime(2026, 12, 13, 10, 0)
    groups = data.agenda(now)
    assert [d for d, _ in groups] == [date(2026, 12, 13), date(2026, 12, 14)]
    assert [e.title for e in groups[0][1]] == ["종일", "어제부터", "아침(끝남)", "오후"]
    assert [e.title for e in groups[1][1]] == ["내일"]
    assert time_label(groups[0][1][1], date(2026, 12, 13)) == "계속"
    assert time_label(groups[0][1][3], date(2026, 12, 13)) == "15:00"
    assert time_label(groups[0][1][0], date(2026, 12, 13)) == "종일"


def test_day_headings():
    today = date(2026, 12, 13)
    assert day_heading(today, today) == "오늘 · 12월 13일 (일)"
    assert day_heading(date(2026, 12, 14), today) == "내일 · 12월 14일 (월)"
    assert day_heading(date(2026, 12, 18), today) == "12월 18일 (금)"


def test_built_in_holiday_table():
    h = Holidays.load(paths.holidays_path())
    assert h.is_korean(date(2026, 1, 1)) and h.is_korean(date(2026, 10, 9))
    assert h.is_holiday(date(2026, 6, 26))  # Madagascar Independence Day
    assert "한국" in h.label(date(2026, 12, 25)) and "마다가스카르" in h.label(date(2026, 12, 25))
    assert not h.is_holiday(date(2026, 12, 14))


def test_holiday_table_matches_the_package_when_installed():
    holidays = pytest.importorskip("holidays")
    table = json.loads(paths.holidays_path().read_text(encoding="utf-8"))
    first, last = table["years"]
    kr = holidays.country_holidays("KR", years=range(first, last + 1), language="ko")
    assert table["KR"] == {d.isoformat(): n for d, n in sorted(kr.items())} or \
        table["source"].split()[1] != holidays.__version__  # a newer package may know more


def test_a_missing_holiday_table_means_no_holidays(tmp_path):
    h = Holidays.load(tmp_path / "nope.json")
    assert not h.is_holiday(date(2026, 1, 1)) and h.label(date(2026, 1, 1)) == ""
