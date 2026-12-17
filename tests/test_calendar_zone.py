"""Calendar zones: created from the tray, saved like any zone, file read in the background,
quiet notes when the file is missing or broken, the file is never written."""

import json
import os
import time
from datetime import date, datetime

from PySide6.QtCore import QObject, QPoint, QPointF, Qt, Signal
from PySide6.QtGui import QFontMetrics, QMouseEvent
from PySide6.QtWidgets import QApplication

from versedesk.calendar_data import CalendarData, Holidays, parse_calendar
from versedesk.calendar_io import CalendarIO, Problem, read_file
from versedesk.desktop_layer import NullDesktopLayer
from versedesk.geometry import Rect
from versedesk.settings import SettingsStore
from versedesk.ui.calendar_widget import STATUS_BROKEN, STATUS_MISSING, STATUS_NO_PATH, CalendarWidget
from versedesk.zone_manager import ZoneManager
from versedesk.zones import zone_from_dict, zone_to_dict

from tests.test_zone_manager import FakeIO

SCREEN = Rect(0, 0, 1920, 1040)


class SyncCalendarIO(QObject):
    """CalendarIO without the thread: reads at once (the same read_file as the app)."""

    loaded = Signal(str, object)

    def __init__(self):
        super().__init__()
        self.polls = []
        self._known = {}

    def start(self):
        pass

    def stop(self):
        pass

    def poll(self, path, force=False):
        self.polls.append(path)
        sig, result = read_file(path)
        key = (sig, type(result).__name__, getattr(result, "missing", None))
        if not force and self._known.get(path) == key and sig is not None:
            return
        self._known[path] = key
        self.loaded.emit(path, result)


def _schedule(path, events):
    path.write_text(json.dumps({"generated_at": "2026-12-13T06:00:00+03:00", "events": events},
                               ensure_ascii=False), encoding="utf-8")


def _manager(qapp, tmp_path, pick):
    store = SettingsStore(tmp_path / "settings.json")
    store.load()
    notes = []
    picks = list(pick)
    m = ZoneManager(
        store, NullDesktopLayer(),
        notify=lambda title, text, warning=False: notes.append((title, text, warning)),
        screen_rects=lambda: ([SCREEN], SCREEN),
        apply_reload=lambda result: None,
        io=FakeIO(),
        ask_name=lambda title, default: None,
        confirm_delete=lambda name, count, calendar=False: calendar,
        ask_calendar_file=lambda current: picks.pop(0) if picks else None,
        calendar_io=SyncCalendarIO(),
    )
    m.start()
    return m, store, notes


def _saved(tmp_path):
    return json.loads((tmp_path / "settings.json").read_text(encoding="utf-8"))["zones"]


def test_zone_kind_round_trips_and_old_files_stay_folder_zones():
    z, w = zone_from_dict({"id": "c1", "name": "캘린더", "kind": "calendar", "calendar_file": "C:\\Data\\위젯일정.json",
                           "items": ["C:\\x"]}, set(), 0)
    assert z.is_calendar and z.calendar_file == "C:\\Data\\위젯일정.json" and z.items == [] and not w
    d = zone_to_dict(z)
    assert d["kind"] == "calendar" and d["calendar_file"] == "C:\\Data\\위젯일정.json"
    plain, _ = zone_from_dict({"id": "a", "name": "업무"}, set(), 0)
    assert not plain.is_calendar and "kind" not in zone_to_dict(plain)
    future, _ = zone_from_dict({"id": "b", "kind": "notes"}, set(), 0)
    assert not future.is_calendar and zone_to_dict(future)["kind"] == "notes"  # kept as written


def test_new_calendar_zone_reads_the_chosen_file(qapp, tmp_path):
    f = tmp_path / "위젯일정.json"
    today = datetime.now().replace(hour=23, minute=0, second=0, microsecond=0)
    _schedule(f, [{"title": "내 일정", "start": today.isoformat(), "mine": True},
                  {"title": "참고 일정", "start": today.isoformat(), "mine": False}])
    before = f.read_bytes(), os.stat(f).st_mtime_ns
    m, store, notes = _manager(qapp, tmp_path, [str(f)])
    m.add_calendar()
    zones = _saved(tmp_path)
    assert len(zones) == 1 and zones[0]["kind"] == "calendar" and zones[0]["calendar_file"] == str(f)
    assert zones[0]["name"] == "캘린더" and zones[0]["x"] is not None
    w = m.widgets[zones[0]["id"]]
    assert isinstance(w, CalendarWidget) and w.isVisible()
    assert w.data is not None and [e.title for e in w.data.events] == ["내 일정", "참고 일정"]
    assert w.status == "" and w._title_suffix() == " (오늘 2)"
    assert notes and notes[-1][0] == "캘린더 구역을 만들었습니다"
    assert (f.read_bytes(), os.stat(f).st_mtime_ns) == before  # read only
    w.grab()  # paints without errors


def test_cancelling_the_file_dialog_creates_nothing(qapp, tmp_path):
    m, store, notes = _manager(qapp, tmp_path, [])
    m.add_calendar()
    assert store.settings.zones == [] and not m.widgets


def test_missing_and_broken_files_are_quiet_notes_and_the_last_contents_stay(qapp, tmp_path):
    f = tmp_path / "위젯일정.json"
    m, store, notes = _manager(qapp, tmp_path, [str(f)])
    m.add_calendar()
    w = next(iter(m.widgets.values()))
    assert w.data is None and w.status == STATUS_MISSING
    w.grab()

    _schedule(f, [{"title": "회의", "start": "2026-12-14T09:00:00"}])
    m._poll_calendars()
    assert w.data is not None and w.status == ""

    f.write_text("{ broken", encoding="utf-8")
    os.utime(f, ns=(time.time_ns(), time.time_ns() + 5_000_000_000))
    m._poll_calendars()
    assert w.status == STATUS_BROKEN and [e.title for e in w.data.events] == ["회의"]
    w.grab()

    f.unlink()
    m._poll_calendars()
    assert w.status == STATUS_MISSING and w.data is not None
    assert not [n for n in notes if n[2]]  # no warning pop-ups: only the quiet note in the zone


def test_a_calendar_without_a_file_says_how_to_choose_one(qapp, tmp_path):
    store = SettingsStore(tmp_path / "settings.json")
    store.load()
    store.update(lambda s: s.zones.append(zone_from_dict({"id": "c1", "kind": "calendar"}, set(), 0)[0]))
    m, _, _ = _manager(qapp, tmp_path, [])
    w = m.widgets["c1"]
    assert isinstance(w, CalendarWidget) and w.status == STATUS_NO_PATH


def test_choosing_another_file_and_deleting_keep_the_file(qapp, tmp_path):
    a, b = tmp_path / "a.json", tmp_path / "b.json"
    _schedule(a, [{"title": "A", "start": "2026-12-14T09:00:00"}])
    _schedule(b, [{"title": "B", "start": "2026-12-14T09:00:00"}])
    m, store, _ = _manager(qapp, tmp_path, [str(a), str(b)])
    m.add_calendar()
    zid = store.settings.zones[0].id
    m.choose_calendar_file(zid)
    assert _saved(tmp_path)[0]["calendar_file"] == str(b)
    assert [e.title for e in m.widgets[zid].data.events] == ["B"]
    m.delete_zone(zid)
    assert _saved(tmp_path) == [] and a.exists() and b.exists()


def test_switching_kind_in_settings_json_swaps_the_window(qapp, tmp_path):
    m, store, _ = _manager(qapp, tmp_path, [])
    store.update(lambda s: s.zones.append(zone_from_dict({"id": "z1", "name": "업무"}, set(), 0)[0]))
    m.sync_from_settings()
    assert not isinstance(m.widgets["z1"], CalendarWidget)

    def to_calendar(s):
        s.zones[0].kind = "calendar"

    store.update(to_calendar)
    m.sync_from_settings()
    assert isinstance(m.widgets["z1"], CalendarWidget)


def test_month_navigation_and_tick(qapp):
    now = [datetime(2026, 12, 13, 10, 0)]
    w = CalendarWidget("c", Holidays(), clock=lambda: now[0])
    w.set_zone("캘린더", [], False, 300, 440)
    w.set_source("/x.json", CalendarData(), "")
    w.tick()
    assert w.shown_month == (2026, 12)
    def click(pt):
        for kind in (QMouseEvent.Type.MouseButtonPress, QMouseEvent.Type.MouseButtonRelease):
            ev = QMouseEvent(kind, QPointF(pt), QPointF(w.mapToGlobal(pt)), Qt.MouseButton.LeftButton,
                             Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier)
            qapp_send(w, ev)

    click(w.next_rect().center())
    assert w.shown_month == (2027, 1)
    click(w.prev_rect().center())
    click(w.prev_rect().center())
    assert w.shown_month == (2026, 11)
    click(w.month_label_rect().center())
    assert w.shown_month == (2026, 12)
    assert w.day_at(w.day_rect(date(2026, 12, 13)).center()) == date(2026, 12, 13)
    assert w.day_at(QPoint(1, 1)) is None

    click(w.next_rect().center())
    assert w.tick() is False  # nothing changed
    now[0] = datetime(2026, 12, 14, 0, 0, 30)
    assert w.tick() is True and w.shown_month == (2026, 12)  # a new day: back to this month


def qapp_send(widget, event):
    QApplication.sendEvent(widget, event)


def test_edit_mode_moves_instead_of_turning_pages(qapp):
    w = CalendarWidget("c", Holidays(), clock=lambda: datetime(2026, 12, 13, 10, 0))
    w.set_zone("캘린더", [], False, 300, 440)
    w.set_edit_mode(True)

    pt = w.next_rect().center()
    qapp_send(w, QMouseEvent(QMouseEvent.Type.MouseButtonPress, QPointF(pt), QPointF(w.mapToGlobal(pt)),
                             Qt.MouseButton.LeftButton, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier))
    assert w.shown_month == (2026, 12) and w._press is not None and w._press[0] == "move"


def test_many_events_end_with_a_count_of_the_hidden_ones(qapp):
    events = [{"title": f"일정 {i}", "start": f"2026-12-{14 + i // 5:02d}T{8 + i % 5:02d}:00:00"} for i in range(40)]
    data = parse_calendar(json.dumps({"events": events}).encode())
    w = CalendarWidget("c", Holidays(), clock=lambda: datetime(2026, 12, 13, 10, 0))
    w.set_zone("캘린더", [], False, 300, 440)
    w.set_source("/x.json", data, "")
    w.grab()
    shown = [e for _r, e, _t in w._lines if e is not None]
    assert 0 < len(shown) < 40


def test_background_reader_reads_only_when_the_file_changed(qapp, tmp_path):
    f = tmp_path / "s.json"
    _schedule(f, [])
    reads = []

    def reader(path):
        reads.append(path)
        return read_file(path)

    io = CalendarIO(reader=reader)
    got = []
    io.loaded.connect(lambda p, r: got.append(r))
    io._look(str(f), False)
    io._look(str(f), False)
    assert len(reads) == 1 and isinstance(got[0], CalendarData)
    _schedule(f, [{"title": "새 일정", "start": "2026-12-14T09:00:00"}])
    os.utime(f, ns=(time.time_ns(), time.time_ns() + 5_000_000_000))
    io._look(str(f), False)
    assert len(reads) == 2 and got[-1].events[0].title == "새 일정"
    f.unlink()
    io._look(str(f), False)
    io._look(str(f), False)
    assert got[-1] == Problem(True) and len(got) == 3  # "missing" is said once


def test_background_thread_delivers_on_the_gui_thread(qapp, tmp_path):
    f = tmp_path / "s.json"
    _schedule(f, [{"title": "회의", "start": "2026-12-14T09:00:00"}])
    io = CalendarIO()
    got = []
    io.loaded.connect(lambda p, r: got.append(r))
    io.poll(str(f))
    deadline = time.time() + 5
    while not got and time.time() < deadline:
        qapp.processEvents()
        time.sleep(0.01)
    io.stop()
    assert got and got[0].events[0].title == "회의"


def test_a_file_caught_half_written_is_read_again(tmp_path, monkeypatch):
    f = tmp_path / "s.json"
    f.write_text('{"events": [', encoding="utf-8")
    sigs = iter([(10, 1), (12, 2)])
    monkeypatch.setattr("versedesk.calendar_io._signature", lambda p: next(sigs))
    sig, result = read_file(str(f))
    assert sig is None and isinstance(result, Problem) and result.transient



def test_a_squeezed_calendar_still_shows_the_next_event(qapp):
    events = [{"title": f"일정 {i}", "start": f"2026-12-{14 + i // 5:02d}T{8 + i % 5:02d}:00:00"} for i in range(27)]
    data = parse_calendar(json.dumps({"events": events}).encode())
    w = CalendarWidget("c", Holidays(), clock=lambda: datetime(2026, 12, 13, 10, 0))
    w.set_zone("캘린더", [], False, 300, 440)
    w.set_source("/x.json", data, "")
    w.grab()
    line_h = QFontMetrics(w._small).height() + 3
    # squeezed so the list has room for two lines (what the user's box looked like): the old
    # code showed only "… 외 27개"
    w.set_zone("캘린더", [], False, 300, w._agenda_top() + 2 * line_h + 8)
    w.grab()
    shown = [e for _r, e, _t in w._lines if e is not None]
    assert [e.title for e in shown] == ["일정 0"]
