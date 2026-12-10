"""Автовыгрузка по расписанию (SRS 4.7 REC): список расписаний, форма, ручной запуск.

Файлы создаются на сервере и скачиваются в разделе выгрузок (как ручная выгрузка).
Время расписания — московское.
"""
from datetime import datetime
from zoneinfo import ZoneInfo

from PySide6.QtCore import QTime
from PySide6.QtWidgets import (QCheckBox, QComboBox, QDialog, QFormLayout, QHBoxLayout, QLabel, QLineEdit,
                               QPushButton, QSpinBox, QTableWidget, QTableWidgetItem, QTimeEdit, QVBoxLayout)

from .dialogs import dialog_buttons, set_hint

MSK = ZoneInfo('Europe/Moscow')
FORMAT_ITEMS = [('CSV', 'csv'), ('JSON', 'json'), ('XLSX (Excel)', 'xlsx'), ('PDF', 'pdf')]
FREQ_ITEMS = [('Ежедневно', 'daily'), ('Еженедельно', 'weekly')]
WEEKDAY_ITEMS = [('понедельник', 0), ('вторник', 1), ('среда', 2), ('четверг', 3),
                 ('пятница', 4), ('суббота', 5), ('воскресенье', 6)]
STATUS_TEXT = {'done': 'Готово', 'failed': 'Ошибка', 'running': 'Выполняется', 'queued': 'В очереди', None: '—'}


def fmt_when(value) -> str:
    if not value:
        return '—'
    try:
        return datetime.fromisoformat(str(value)).astimezone(MSK).strftime('%d.%m.%Y %H:%M')
    except ValueError:
        return str(value)


def _fill(combo, items):
    for label, data in items:
        combo.addItem(label, data)


class ExportScheduleDialog(QDialog):
    def __init__(self, win):
        super().__init__(win)
        self.win = win
        self.gw = win.gw
        self.setWindowTitle('Автовыгрузка по расписанию')
        self.setMinimumWidth(700)
        self.rows = []
        self.current_id = None
        lay = QVBoxLayout(self)

        self.table = QTableWidget(0, 5)
        self.table.setHorizontalHeaderLabels(['Название', 'Формат', 'Расписание', 'Следующий запуск', 'Последний запуск'])
        self.table.setSelectionBehavior(QTableWidget.SelectionBehavior.SelectRows)
        self.table.setSelectionMode(QTableWidget.SelectionMode.SingleSelection)
        self.table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        self.table.itemSelectionChanged.connect(self._on_select)
        self.table.horizontalHeader().setStretchLastSection(True)
        lay.addWidget(self.table)

        top = QHBoxLayout()
        new_btn = QPushButton('Новое расписание')
        new_btn.clicked.connect(lambda *_: self._new())
        run_btn = QPushButton('Выполнить сейчас')
        run_btn.clicked.connect(lambda *_: self.run_now())
        del_btn = QPushButton('Удалить')
        del_btn.clicked.connect(lambda *_: self.delete())
        for button in (new_btn, run_btn, del_btn):
            top.addWidget(button)
        top.addStretch(1)
        lay.addLayout(top)

        form = QFormLayout()
        self.name = QLineEdit()
        self.name.setPlaceholderText('например, Цены за неделю')
        self.format = QComboBox()
        _fill(self.format, FORMAT_ITEMS)
        self.delimiter = QComboBox()
        self.delimiter.addItems([';', ','])
        self.encoding = QComboBox()
        self.encoding.addItem('UTF-8 с BOM (Excel)', 'utf-8-sig')
        self.encoding.addItem('Windows-1251', 'cp1251')
        self.related = QCheckBox('Добавить товары, магазины и районы (CSV — ZIP)')
        self.columns = QLineEdit()
        self.columns.setPlaceholderText('пусто — стандартный набор колонок')
        self.period = QSpinBox()
        self.period.setRange(0, 3650)
        self.period.setSuffix(' дн. (0 — все данные)')
        self.frequency = QComboBox()
        _fill(self.frequency, FREQ_ITEMS)
        self.weekday = QComboBox()
        _fill(self.weekday, WEEKDAY_ITEMS)
        self.run_time = QTimeEdit(QTime(6, 0))
        self.run_time.setDisplayFormat('HH:mm')
        self.keep = QSpinBox()
        self.keep.setRange(1, 365)
        self.keep.setValue(30)
        self.keep.setSuffix(' шт.')
        self.enabled = QCheckBox('Расписание включено')
        self.enabled.setChecked(True)
        self.frequency.currentIndexChanged.connect(lambda _i: self._sync())
        self.format.currentIndexChanged.connect(lambda _i: self._sync())
        form.addRow('Название', self.name)
        form.addRow('Формат', self.format)
        form.addRow('Разделитель (CSV)', self.delimiter)
        form.addRow('Кодировка (CSV)', self.encoding)
        form.addRow('', self.related)
        form.addRow('Колонки', self.columns)
        form.addRow('Период', self.period)
        form.addRow('Периодичность', self.frequency)
        form.addRow('День недели', self.weekday)
        form.addRow('Время (МСК)', self.run_time)
        form.addRow('Хранить файлов', self.keep)
        form.addRow('', self.enabled)
        lay.addLayout(form)

        self.result = QLabel('')
        self.result.setWordWrap(True)
        lay.addWidget(self.result)
        hint = QLabel('Файлы создаются на сервере по расписанию и скачиваются в разделе выгрузок. '
                      'Старые файлы удаляются сверх числа «Хранить файлов».')
        hint.setObjectName('hint')
        hint.setWordWrap(True)
        lay.addWidget(hint)

        bb = dialog_buttons('Сохранить')
        bb.accepted.connect(self.save)
        bb.rejected.connect(self.reject)
        lay.addWidget(bb)
        self._reload()
        self._new()

    def _sync(self):
        is_csv = self.format.currentData() == 'csv'
        self.delimiter.setEnabled(is_csv)
        self.encoding.setEnabled(is_csv)
        self.related.setEnabled(is_csv)
        weekly = self.frequency.currentData() == 'weekly'
        self.weekday.setEnabled(weekly)

    def _reload(self):
        try:
            self.rows = self.gw.export_schedules()
        except Exception as error:
            self.win.report_error(error)
            self.rows = []
        self.table.setRowCount(0)
        for r in self.rows:
            i = self.table.rowCount()
            self.table.insertRow(i)
            freq = 'ежедневно' if r['frequency'] == 'daily' else 'еженедельно'
            when = f"{freq}, {r['run_time']}" + ('' if r['enabled'] else ' (выключено)')
            last = f"{fmt_when(r['last_run_at'])} · {STATUS_TEXT.get(r['last_status'], r['last_status'])}"
            cells = [r['name'], r['file_format'].upper(), when, fmt_when(r['next_run_at']), last]
            for col, text in enumerate(cells):
                self.table.setItem(i, col, QTableWidgetItem(str(text)))
            self.table.item(i, 0).setData(256, r['schedule_id'])  # Qt.UserRole

    def _selected(self):
        items = self.table.selectedItems()
        if not items:
            return None
        return next((r for r in self.rows if r['schedule_id'] == items[0].data(256)), None)

    def _on_select(self):
        r = self._selected()
        if r is None:
            return
        self.current_id = r['schedule_id']
        self.name.setText(r['name'])
        self.format.setCurrentIndex(max(self.format.findData(r['file_format']), 0))
        self.delimiter.setCurrentText(r['delimiter'])
        self.encoding.setCurrentIndex(max(self.encoding.findData(r['encoding']), 0))
        self.related.setChecked(bool(r['include_related']))
        self.columns.setText(r['columns_list'] or '')
        self.period.setValue(int(r['period_days']))
        self.frequency.setCurrentIndex(max(self.frequency.findData(r['frequency']), 0))
        self.weekday.setCurrentIndex(int(r['weekday']))
        hh, mm = str(r['run_time'])[:5].split(':')
        self.run_time.setTime(QTime(int(hh), int(mm)))
        self.keep.setValue(int(r['keep_files']))
        self.enabled.setChecked(bool(r['enabled']))
        self._sync()
        self.result.setText('')

    def _new(self):
        self.table.clearSelection()
        self.current_id = None
        self.name.clear()
        self.format.setCurrentIndex(0)
        self.delimiter.setCurrentIndex(0)
        self.encoding.setCurrentIndex(0)
        self.related.setChecked(False)
        self.columns.clear()
        self.period.setValue(0)
        self.frequency.setCurrentIndex(0)
        self.weekday.setCurrentIndex(0)
        self.run_time.setTime(QTime(6, 0))
        self.keep.setValue(30)
        self.enabled.setChecked(True)
        self._sync()
        self.result.setText('')

    def values(self):
        return {
            'schedule_id': self.current_id,
            'name': self.name.text().strip(),
            'format': self.format.currentData(),
            'columns': self.columns.text().strip(),
            'delimiter': self.delimiter.currentText(),
            'encoding': self.encoding.currentData(),
            'related': self.related.isChecked(),
            'period_days': self.period.value(),
            'frequency': self.frequency.currentData(),
            'weekday': self.weekday.currentData(),
            'run_time': self.run_time.time().toString('HH:mm'),
            'enabled': self.enabled.isChecked(),
            'keep_files': self.keep.value(),
        }

    def save(self) -> bool:
        values = self.values()
        if not values['name']:
            set_hint(self.result, 'Укажите название расписания.')
            return False
        ok = self.win.act(lambda: self.gw.save_export_schedule(values), 'Расписание сохранено')
        if ok:
            self._reload()
            self._new()
        return bool(ok)

    def run_now(self):
        r = self._selected()
        if r is None:
            set_hint(self.result, 'Выберите расписание в списке.')
            return
        self.win.act(lambda: self.gw.run_export_schedule(r['schedule_id']),
                     'Выгрузка запущена. Файл появится в разделе выгрузок через несколько секунд.')
        self._reload()

    def delete(self):
        r = self._selected()
        if r is None:
            set_hint(self.result, 'Выберите расписание в списке.')
            return
        if self.win.act(lambda: self.gw.delete_export_schedule(r['schedule_id']), 'Расписание удалено'):
            self._reload()
            self._new()
