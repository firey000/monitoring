"""Выбор периода: быстрый вариант или даты «От» и «До».

Используется на экранах «Сравнение цен», «История цен» и «Экспорт CSV» вместо длинного списка
периодов. Варианты «Последние N дней» считаются от сегодняшней даты по Москве.
"""
from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo

from PySide6.QtCore import QDate, Signal
from PySide6.QtWidgets import QComboBox, QDateEdit, QHBoxLayout, QLabel, QWidget

ALL_PERIODS = 'Все периоды'
CUSTOM = 'Произвольный период'
PRESETS = (
    (ALL_PERIODS, None),
    ('Последние 7 дней', 7),
    ('Последние 30 дней', 30),
    ('Последние 3 месяца', 90),
    (CUSTOM, 'custom'),
)
UNSET = QDate(2000, 1, 1)


def today_moscow() -> date:
    return datetime.now(ZoneInfo('Europe/Moscow')).date()


class PeriodRange(QWidget):
    """Комбобокс быстрых вариантов и два поля дат. Сигнал changed — при смене варианта или дат."""

    changed = Signal()

    def __init__(self, default: str = 'Последние 30 дней', parent=None):
        super().__init__(parent)
        self._muted = False
        layout = QHBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        self.preset = QComboBox()
        for text, value in PRESETS:
            self.preset.addItem(text, value)
        self.date_from = self._date_edit()
        self.date_to = self._date_edit()
        layout.addWidget(self.preset)
        layout.addWidget(QLabel('От'))
        layout.addWidget(self.date_from)
        layout.addWidget(QLabel('До'))
        layout.addWidget(self.date_to)
        self.preset.currentIndexChanged.connect(self._on_preset)
        self.date_from.dateChanged.connect(self._on_dates)
        self.date_to.dateChanged.connect(self._on_dates)
        self.set_preset(default)

    @staticmethod
    def _date_edit() -> QDateEdit:
        edit = QDateEdit(calendarPopup=True)
        edit.setDisplayFormat('dd.MM.yyyy')
        edit.setMinimumDate(UNSET)
        edit.setSpecialValueText('не задано')
        return edit

    def set_preset(self, text: str) -> None:
        index = self.preset.findText(text)
        if index >= 0:
            self.preset.setCurrentIndex(index)

    def set_range(self, date_from: date | None, date_to: date | None) -> None:
        """Ставит даты из сохранённого отчёта. None и None — «Все периоды»."""
        if date_from is None and date_to is None:
            self.set_preset(ALL_PERIODS)
            return
        self._muted = True
        self.set_preset(CUSTOM)
        self.date_from.setDate(QDate(date_from.year, date_from.month, date_from.day))
        self.date_to.setDate(QDate(date_to.year, date_to.month, date_to.day))
        self._muted = False
        self.changed.emit()

    def range(self) -> tuple[date | None, date | None]:
        """(начало, конец) включительно. (None, None) — без ограничения по датам."""
        if self.preset.currentData() is None:
            return None, None
        return self.date_from.date().toPython(), self.date_to.date().toPython()

    def describe(self) -> str:
        date_from, date_to = self.range()
        if date_from is None:
            return ALL_PERIODS
        return f'{date_from:%d.%m.%Y} – {date_to:%d.%m.%Y}'

    def _on_preset(self, index: int) -> None:
        value = self.preset.itemData(index)
        if value == 'custom' or self._muted:
            return
        self._muted = True
        if value is None:
            self.date_from.setDate(UNSET)
            self.date_to.setDate(UNSET)
            self.date_from.setEnabled(False)
            self.date_to.setEnabled(False)
        else:
            today = today_moscow()
            start = today - timedelta(days=value - 1)
            self.date_from.setEnabled(True)
            self.date_to.setEnabled(True)
            self.date_from.setDate(QDate(start.year, start.month, start.day))
            self.date_to.setDate(QDate(today.year, today.month, today.day))
        self._muted = False
        self.changed.emit()

    def _on_dates(self, *_args) -> None:
        if self._muted:
            return
        self._muted = True
        self.set_preset(CUSTOM)
        self.date_from.setEnabled(True)
        self.date_to.setEnabled(True)
        self._muted = False
        self.changed.emit()


def replace_widget(old, new) -> None:
    """Ставит new на место old в том же layout и прячет old (он остаётся в макете)."""
    def find_layout(layout):
        for i in range(layout.count()):
            item = layout.itemAt(i)
            if item.widget() is old:
                return layout
            if item.layout() is not None:
                found = find_layout(item.layout())
                if found is not None:
                    return found
        return None

    layout = find_layout(old.parentWidget().layout())
    if layout is None:
        raise RuntimeError('Не найден layout для замены периода')
    layout.insertWidget(layout.indexOf(old), new)
    old.hide()
