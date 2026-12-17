"""A calendar zone on the desktop: a small month view and today's / upcoming events.

  ┌──────────────────────────────────┐
  │ 캘린더 (오늘 2)                ▾ │  title bar, like every zone (collapse, move, resize)
  ├──────────────────────────────────┤
  │  ‹        2026년 12월         ›  │  ‹ › another month, the month name = back to this month
  │  일  월  화  수  목  금  토      │
  │       1   2   3   4   5   6      │  today in a circle, a dot under days with events,
  │  ...                             │  holidays (Korea / Madagascar) in red
  ├──────────────────────────────────┤
  │  오늘 · 12월 13일 (일)           │
  │  09:00  주간 회의                │  the user's own events in bold,
  │  14:00  참고 일정                │  reference events faded
  └──────────────────────────────────┘

Read only: there is nothing to edit or add here.  It behaves like a folder zone for
everything else (see zone_widget.py): clicks never fall through, moving and resizing
only in 배치 편집, menus without a parent.
"""

from __future__ import annotations

from datetime import date, datetime, timedelta
from typing import Callable

import shiboken6

from PySide6.QtCore import QEvent, QPoint, QRect, QRectF, Qt, Signal
from PySide6.QtGui import QAction, QColor, QFont, QFontMetrics, QPainter
from PySide6.QtWidgets import QMenu, QToolTip

from versedesk.calendar_data import CalendarData, Event, Holidays, day_heading, describe, time_label
from versedesk.ui.zone_widget import PAD, TITLE_H, ZoneWidget

HEADER_H = 24
WEEKDAY_H = 18
CELL_H = 24
NAV_W = 28
SEPARATOR_GAP = 8
MAX_TIP_EVENTS = 10

TEXT_COLOR = QColor(255, 255, 255)
FAINT = QColor(255, 255, 255, 150)
SUNDAY = QColor(255, 150, 150)
SATURDAY = QColor(160, 200, 255)
TODAY_FILL = QColor(255, 255, 255, 70)
REFERENCE_OPACITY = 0.45
WEEK_HEAD = "일월화수목금토"  # weeks start on Sunday (Korean calendars)

TEXT_CHOOSE_FILE = "일정 파일 정하기…"
TEXT_RENAME = "이름 변경"
TEXT_DELETE = "구역 삭제"
STATUS_NO_PATH = "일정 파일을 아직 정하지 않았습니다\n(제목줄 우클릭 → 일정 파일 정하기)"
STATUS_MISSING = "일정 파일 없음"
STATUS_BROKEN = "일정 파일을 읽을 수 없음"
STATUS_EMPTY = "다가오는 일정 없음"
STATUS_LOADING = "일정 읽는 중…"


def _month_add(year: int, month: int, delta: int) -> tuple[int, int]:
    m = year * 12 + (month - 1) + delta
    return m // 12, m % 12 + 1


class CalendarWidget(ZoneWidget):
    file_requested = Signal()  # 일정 파일 정하기

    def __init__(self, zone_id: str, holidays: Holidays, extra_flags=Qt.WindowType.Widget,
                 clock: Callable[[], datetime] = datetime.now):
        super().__init__(zone_id, extra_flags)
        self.setObjectName(f"calendar:{zone_id}")
        self.setWindowTitle(f"VerseDesk Calendar {zone_id}")
        self.setAcceptDrops(False)  # nothing can be dropped into a calendar
        self._holidays = holidays
        self._clock = clock
        self._now = clock()
        self._data: CalendarData | None = None
        self._path: str | None = None
        self._status = STATUS_LOADING
        self._month_shift = 0
        self._shown_key: object = None
        self._lines: list[tuple[QRect, Event | None, str]] = []  # agenda rows for tooltips
        self._small = QFont()
        self._small.setPointSizeF(8.5)
        self._bold = QFont(self._small)
        self._bold.setBold(True)
        self._head = QFont()
        self._head.setPointSizeF(9.5)
        self._head.setBold(True)

    # ------------------------------------------------------------------ state

    def set_source(self, path: str | None, data: CalendarData | None, status: str) -> None:
        """``data`` = the last good contents (kept while the file is briefly missing or being
        rewritten); ``status`` = a short note when the file cannot be used right now."""
        self._path, self._data, self._status = path, data, status
        self._shown_key = self._view_key()
        self.update()

    def tick(self) -> bool:
        """Called every so often: repaints only when what is shown would change (a new day,
        an event that has just ended).  Returns True when it repainted."""
        self._now = self._clock()
        key = self._view_key()
        if key == self._shown_key:
            return False
        if self._shown_key is not None and isinstance(self._shown_key, tuple) and key[0] != self._shown_key[0]:
            self._month_shift = 0  # a new day: back to the current month
        self._shown_key = key
        self.update()
        return True

    def _view_key(self) -> tuple:
        today = self._now.date()
        ended = 0
        if self._data is not None:
            ended = sum(1 for e in self._data.events if e.touches(today) and not e.all_day and e.end <= self._now)
        return (today, ended)

    @property
    def data(self) -> CalendarData | None:
        return self._data

    @property
    def status(self) -> str:
        return self._status

    @property
    def shown_month(self) -> tuple[int, int]:
        today = self._now.date()
        return _month_add(today.year, today.month, self._month_shift)

    def _title_suffix(self) -> str:
        if self._data is None:
            return ""
        n = len(self._data.on_day(self._now.date()))
        return f" (오늘 {n})" if n else ""

    def _title_tip(self) -> str:
        lines = [self._name, f"일정 파일: {self._path or '(정하지 않음)'}"]
        if self._data is not None and self._data.generated_at is not None:
            g = self._data.generated_at
            lines.append(f"일정 파일 만든 시각: {g.year}-{g.month:02d}-{g.day:02d} {g.hour:02d}:{g.minute:02d}")
        if self._status:
            lines.append(self._status)
        lines.append("읽기 전용 — 일정 파일이 바뀌면 자동으로 다시 읽습니다.")
        return "\n".join(lines)

    # ------------------------------------------------------------------ layout

    def _header_rect(self) -> QRect:
        return QRect(PAD, TITLE_H + 6, self.width() - 2 * PAD, HEADER_H)

    def prev_rect(self) -> QRect:
        h = self._header_rect()
        return QRect(h.left(), h.top(), NAV_W, h.height())

    def next_rect(self) -> QRect:
        h = self._header_rect()
        return QRect(h.right() - NAV_W + 1, h.top(), NAV_W, h.height())

    def month_label_rect(self) -> QRect:
        h = self._header_rect()
        return h.adjusted(NAV_W, 0, -NAV_W, 0)

    def _weeks(self) -> list[list[date | None]]:
        year, month = self.shown_month
        first = date(year, month, 1)
        lead = (first.weekday() + 1) % 7  # Sunday = 0
        days: list[date | None] = [None] * lead
        d = first
        while d.month == month:
            days.append(d)
            d += timedelta(days=1)
        while len(days) % 7:
            days.append(None)
        return [days[i:i + 7] for i in range(0, len(days), 7)]

    def _cell_w(self) -> float:
        return (self.width() - 2 * PAD) / 7.0

    def _grid_top(self) -> int:
        return TITLE_H + 6 + HEADER_H + WEEKDAY_H

    def day_rect(self, day: date) -> QRect | None:
        for row, week in enumerate(self._weeks()):
            for col, d in enumerate(week):
                if d == day:
                    cw = self._cell_w()
                    return QRect(int(PAD + col * cw), self._grid_top() + row * CELL_H, int(cw), CELL_H)
        return None

    def _agenda_top(self) -> int:
        return self._grid_top() + len(self._weeks()) * CELL_H + SEPARATOR_GAP

    def day_at(self, pos: QPoint) -> date | None:
        top = self._grid_top()
        if self._collapsed or pos.y() < top or pos.x() < PAD:
            return None
        row = (pos.y() - top) // CELL_H
        col = int((pos.x() - PAD) // self._cell_w())
        weeks = self._weeks()
        if 0 <= row < len(weeks) and 0 <= col < 7:
            return weeks[row][col]
        return None

    # ------------------------------------------------------------------ painting

    def _paint_body(self, p: QPainter) -> None:
        self._now = self._clock()
        today = self._now.date()
        year, month = self.shown_month
        marks = self._data.days_in_month(year, month) if self._data is not None else {}

        # month header
        p.setFont(self._head)
        p.setPen(TEXT_COLOR)
        p.drawText(self.month_label_rect(), int(Qt.AlignmentFlag.AlignCenter), f"{year}년 {month}월")
        p.setPen(FAINT)
        p.drawText(self.prev_rect(), int(Qt.AlignmentFlag.AlignCenter), "‹")
        p.drawText(self.next_rect(), int(Qt.AlignmentFlag.AlignCenter), "›")

        # weekday names
        cw = self._cell_w()
        p.setFont(self._small)
        for col, name in enumerate(WEEK_HEAD):
            r = QRect(int(PAD + col * cw), TITLE_H + 6 + HEADER_H, int(cw), WEEKDAY_H)
            p.setPen(SUNDAY if col == 0 else SATURDAY if col == 6 else FAINT)
            p.drawText(r, int(Qt.AlignmentFlag.AlignCenter), name)

        # days
        for row, week in enumerate(self._weeks()):
            for col, d in enumerate(week):
                if d is None:
                    continue
                r = QRect(int(PAD + col * cw), self._grid_top() + row * CELL_H, int(cw), CELL_H)
                if d == today:
                    p.setPen(Qt.PenStyle.NoPen)
                    p.setBrush(TODAY_FILL)
                    s = min(r.width(), CELL_H) - 2
                    p.drawEllipse(QRectF(r.center().x() - s / 2 + 0.5, r.top() + 1, s, s))
                red = col == 0 or self._holidays.is_holiday(d)
                p.setFont(self._bold if d == today else self._small)
                p.setPen(SUNDAY if red else SATURDAY if col == 6 else TEXT_COLOR)
                p.drawText(r.adjusted(0, 0, 0, -5), int(Qt.AlignmentFlag.AlignCenter), str(d.day))
                if d.day in marks:
                    p.setPen(Qt.PenStyle.NoPen)
                    p.setBrush(QColor(255, 255, 255, 235 if marks[d.day] else 110))
                    p.drawEllipse(QRectF(r.center().x() - 2, r.bottom() - 5, 4, 4))

        # separator
        top = self._agenda_top()
        p.setPen(QColor(255, 255, 255, 60))
        p.drawLine(PAD, top - SEPARATOR_GAP // 2, self.width() - PAD, top - SEPARATOR_GAP // 2)
        self._paint_agenda(p, top)

    def _paint_agenda(self, p: QPainter, top: int) -> None:
        self._lines = []
        bottom = self.height() - PAD
        width = self.width() - 2 * PAD
        fm = QFontMetrics(self._small)
        line_h = fm.height() + 3
        if self._data is None:
            p.setFont(self._small)
            p.setPen(FAINT)
            p.drawText(QRect(PAD, top, width, max(0, bottom - top)),
                       int(Qt.AlignmentFlag.AlignHCenter | Qt.AlignmentFlag.AlignTop | Qt.TextFlag.TextWordWrap),
                       self._status or STATUS_EMPTY)
            return
        note_h = line_h if self._status else 0
        rows: list[tuple[str, object]] = []
        today = self._now.date()
        for d, events in self._data.agenda(self._now):
            rows.append(("day", d))
            rows.extend(("event", (d, e)) for e in events)
        if not rows:
            rows.append(("empty", None))
        capacity = max(0, (bottom - note_h - top) // line_h)
        hidden = 0
        if len(rows) > capacity:
            shown = rows[:max(0, capacity - 1)]
            while shown and shown[-1][0] == "day":
                shown.pop()  # no heading without anything under it
            if not shown and capacity >= 2:
                shown = [next(row for row in rows if row[0] == "event")]  # a small box: at least the next event
            hidden = sum(1 for kind, _ in rows if kind == "event") - sum(1 for kind, _ in shown if kind == "event")
            rows = shown
        y = top
        time_w = fm.horizontalAdvance("00:00") + 8
        for kind, value in rows:
            r = QRect(PAD, y, width, line_h)
            if kind == "day":
                d = value  # type: ignore[assignment]
                p.setFont(self._bold)
                p.setPen(SUNDAY if (d.weekday() == 6 or self._holidays.is_holiday(d)) else TEXT_COLOR)
                head = day_heading(d, today)
                p.drawText(r, int(Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft), head)
                hol = self._holidays.label(d)
                if hol:
                    x = QFontMetrics(self._bold).horizontalAdvance(head) + 8
                    p.setFont(self._small)
                    p.setPen(FAINT)
                    p.drawText(r.adjusted(x, 0, 0, 0), int(Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft),
                               fm.elidedText(hol, Qt.TextElideMode.ElideRight, max(0, width - x)))
                self._lines.append((r, None, self._holidays.label(d)))
            elif kind == "event":
                d, e = value  # type: ignore[misc]
                over = not e.all_day and e.end <= self._now
                p.save()
                p.setOpacity((1.0 if e.mine else REFERENCE_OPACITY) * (0.6 if over else 1.0))
                p.setFont(self._small)
                p.setPen(TEXT_COLOR)
                p.drawText(r.adjusted(6, 0, 0, 0), int(Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft),
                           time_label(e, d))
                font = self._bold if e.mine else self._small
                p.setFont(font)
                title_rect = r.adjusted(6 + time_w, 0, 0, 0)
                p.drawText(title_rect, int(Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft),
                           QFontMetrics(font).elidedText(e.title, Qt.TextElideMode.ElideRight, title_rect.width()))
                p.restore()
                self._lines.append((r, e, ""))
            else:
                p.setFont(self._small)
                p.setPen(FAINT)
                p.drawText(r, int(Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft), STATUS_EMPTY)
            y += line_h
        if hidden:
            p.setFont(self._small)
            p.setPen(FAINT)
            p.drawText(QRect(PAD, y, width, line_h), int(Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft),
                       f"… 외 {hidden}개")
        if self._status:
            p.setFont(self._small)
            p.setPen(FAINT)
            p.drawText(QRect(PAD, bottom - line_h, width, line_h),
                       int(Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignRight),
                       fm.elidedText(self._status, Qt.TextElideMode.ElideLeft, width))

    # ------------------------------------------------------------------ mouse

    def event(self, e):  # tooltips: a day's events, an event's details
        if e.type() == QEvent.Type.ToolTip and not self._collapsed and e.pos().y() >= TITLE_H:
            pos = e.pos()
            text = ""
            d = self.day_at(pos)
            if d is not None:
                lines = [day_heading(d, self._now.date())]
                hol = self._holidays.label(d)
                if hol:
                    lines.append(hol)
                events = self._data.on_day(d) if self._data is not None else []
                lines += [describe(ev) for ev in events[:MAX_TIP_EVENTS]]
                if len(events) > MAX_TIP_EVENTS:
                    lines.append(f"… 외 {len(events) - MAX_TIP_EVENTS}개")
                text = "\n".join(lines)
            elif self.month_label_rect().contains(pos) and self._month_shift:
                text = "이번 달로 돌아가기"
            else:
                for r, ev, tip in self._lines:
                    if r.contains(pos):
                        text = describe(ev) if ev is not None else tip
                        break
            if text:
                QToolTip.showText(e.globalPos(), text, self)
            else:
                QToolTip.hideText()
            return True
        return super().event(e)

    def mousePressEvent(self, event):  # noqa: N802
        pos = event.position().toPoint()
        if (event.button() == Qt.MouseButton.LeftButton and not self._edit and not self._collapsed):
            shift = None
            if self.prev_rect().contains(pos):
                shift = self._month_shift - 1
            elif self.next_rect().contains(pos):
                shift = self._month_shift + 1
            elif self.month_label_rect().contains(pos):
                shift = 0
            if shift is not None:
                self.pressed.emit()
                self._month_shift = max(-120, min(120, shift))
                self.update()
                event.accept()
                return
        super().mousePressEvent(event)

    def mouseDoubleClickEvent(self, event):  # noqa: N802
        event.accept()  # nothing to open; a quick second click on ‹ › still turns the page
        if event.button() == Qt.MouseButton.LeftButton:
            self.mousePressEvent(event)

    def wheelEvent(self, event):  # noqa: N802
        event.accept()

    def contextMenuEvent(self, event):  # noqa: N802
        menu = QMenu()  # no parent: see zone_widget.py
        act_file = QAction(TEXT_CHOOSE_FILE, menu)
        act_rename = QAction(TEXT_RENAME, menu)
        act_delete = QAction(TEXT_DELETE, menu)
        menu.addAction(act_file)
        menu.addAction(act_rename)
        menu.addSeparator()
        menu.addAction(act_delete)
        chosen = menu.exec(event.globalPos())
        if not shiboken6.isValid(self):
            return
        if chosen is act_file:
            self.file_requested.emit()
        elif chosen is act_rename:
            self.rename_requested.emit()
        elif chosen is act_delete:
            self.delete_requested.emit()


__all__ = ["CalendarWidget", "STATUS_MISSING", "STATUS_BROKEN", "STATUS_NO_PATH", "STATUS_LOADING"]
