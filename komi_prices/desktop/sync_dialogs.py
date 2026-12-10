"""Окна офлайн-режима и уведомлений: очередь изменений с конфликтами (пункт 1.9 SRS)
и журнал уведомлений с настройкой типов (пункт 1.11 SRS).
"""
from datetime import datetime

from PySide6.QtWidgets import (
    QCheckBox, QComboBox, QDialog, QDialogButtonBox, QHBoxLayout, QHeaderView, QLabel, QPushButton,
    QTabWidget, QTableWidget, QTableWidgetItem, QVBoxLayout, QWidget,
)

from .offline import CONFLICT, DONE, ERROR, KIND_TEXT, PENDING, REJECTED, STATUS_TEXT


def _fmt_time(value: str) -> str:
    try:
        return datetime.strptime(value, '%Y-%m-%d %H:%M:%S').strftime('%d.%m.%Y %H:%M:%S')
    except (TypeError, ValueError):
        return str(value or '')


def _table(headers) -> QTableWidget:
    table = QTableWidget(0, len(headers))
    table.setHorizontalHeaderLabels(headers)
    table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
    table.setSelectionBehavior(QTableWidget.SelectionBehavior.SelectRows)
    table.setSelectionMode(QTableWidget.SelectionMode.SingleSelection)
    table.verticalHeader().setVisible(False)
    table.horizontalHeader().setStretchLastSection(True)
    return table


class NotificationsDialog(QDialog):
    """Журнал уведомлений и настройка типов. Журнал пишется всегда; тип «показывать сообщение»
    задаёт, появляется ли всплывающее сообщение (toast) для этого типа."""

    def __init__(self, parent, store, settings):
        super().__init__(parent)
        self.setWindowTitle('Уведомления')
        self.setMinimumSize(720, 460)
        self.store = store
        self.settings = settings
        root = QVBoxLayout(self)
        tabs = QTabWidget()
        root.addWidget(tabs)

        journal = QWidget()
        jl = QVBoxLayout(journal)
        bar = QHBoxLayout()
        bar.addWidget(QLabel('Тип:'))
        self.kind_box = QComboBox()
        self.kind_box.addItem('Все', None)
        for kind, text in KIND_TEXT.items():
            self.kind_box.addItem(text, kind)
        self.kind_box.currentIndexChanged.connect(lambda *_: self.reload())
        bar.addWidget(self.kind_box)
        bar.addStretch()
        clear = QPushButton('Очистить журнал')
        clear.clicked.connect(lambda *_: self._clear())
        bar.addWidget(clear)
        jl.addLayout(bar)
        self.table = _table(['Время', 'Тип', 'Сообщение'])
        self.table.horizontalHeader().setSectionResizeMode(0, QHeaderView.ResizeMode.ResizeToContents)
        self.table.horizontalHeader().setSectionResizeMode(1, QHeaderView.ResizeMode.ResizeToContents)
        jl.addWidget(self.table)
        tabs.addTab(journal, 'Журнал')

        types = QWidget()
        tl = QVBoxLayout(types)
        tl.addWidget(QLabel('Всплывающее сообщение (toast) показывается только для отмеченных типов. '
                            'В журнале уведомления сохраняются в любом случае.'))
        self.boxes: dict[str, QCheckBox] = {}
        self.os_boxes: dict[str, QCheckBox] = {}
        for kind, text in KIND_TEXT.items():
            box = QCheckBox(f'{text}: показывать всплывающее сообщение')
            box.setChecked(bool(settings.value(f'notify/toast_{kind}', True, type=bool)))
            self.boxes[kind] = box
            tl.addWidget(box)
            os_box = QCheckBox(f'{text}: системное уведомление ОС (в трее)')
            os_box.setChecked(bool(settings.value(f'notify/os_{kind}', False, type=bool)))
            self.os_boxes[kind] = os_box
            tl.addWidget(os_box)
        tl.addStretch()
        tabs.addTab(types, 'Настройка типов')

        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Save | QDialogButtonBox.StandardButton.Close)
        buttons.button(QDialogButtonBox.StandardButton.Save).clicked.connect(lambda *_: self._save_types())
        buttons.rejected.connect(self.reject)
        root.addWidget(buttons)
        self.reload()

    def reload(self) -> None:
        kind = self.kind_box.currentData()
        rows = self.store.notifications(kind=kind)
        self.table.setRowCount(len(rows))
        for r, row in enumerate(rows):
            self.table.setItem(r, 0, QTableWidgetItem(_fmt_time(row['created_at'])))
            self.table.setItem(r, 1, QTableWidgetItem(KIND_TEXT.get(row['kind'], row['kind'])))
            self.table.setItem(r, 2, QTableWidgetItem(row['text']))

    def _clear(self) -> None:
        self.store.clear_notifications()
        self.reload()

    def _save_types(self) -> None:
        for kind, box in self.boxes.items():
            self.settings.setValue(f'notify/toast_{kind}', box.isChecked())
            self.settings.setValue(f'notify/os_{kind}', self.os_boxes[kind].isChecked())
        self.accept()


class OfflineDialog(QDialog):
    """Очередь изменений: статусы, решение конфликтов, повтор ошибок, ручная синхронизация."""

    def __init__(self, parent, gw):
        super().__init__(parent)
        self.setWindowTitle('Офлайн-режим и синхронизация')
        self.setMinimumSize(820, 480)
        self.gw = gw
        self.store = gw.offline
        root = QVBoxLayout(self)
        self.status = QLabel()
        self.status.setWordWrap(True)
        root.addWidget(self.status)
        self.table = _table(['Создано', 'Операция', 'Статус', 'Подробности'])
        self.table.itemSelectionChanged.connect(self._update_buttons)
        self.table.horizontalHeader().setSectionResizeMode(3, QHeaderView.ResizeMode.Stretch)
        root.addWidget(self.table)
        self.detail = QLabel('')
        self.detail.setWordWrap(True)
        root.addWidget(self.detail)

        bar = QHBoxLayout()
        self.sync_btn = QPushButton('Синхронизировать сейчас')
        self.sync_btn.clicked.connect(lambda *_: self._sync())
        self.mine_btn = QPushButton('Оставить мою версию')
        self.mine_btn.clicked.connect(lambda *_: self._resolve('mine'))
        self.server_btn = QPushButton('Принять версию сервера')
        self.server_btn.clicked.connect(lambda *_: self._resolve('server'))
        self.retry_btn = QPushButton('Повторить')
        self.retry_btn.clicked.connect(lambda *_: self._retry())
        self.remove_btn = QPushButton('Убрать из списка')
        self.remove_btn.clicked.connect(lambda *_: self._remove())
        for button in (self.sync_btn, self.mine_btn, self.server_btn, self.retry_btn, self.remove_btn):
            # Кнопки не сжимаются меньше своего текста (на других шрифтах и масштабе текст не обрезается)
            button.setMinimumWidth(button.sizeHint().width())
            bar.addWidget(button)
        bar.addStretch()
        root.addLayout(bar)
        self.setMinimumWidth(max(self.minimumWidth(), 760))
        close = QDialogButtonBox(QDialogButtonBox.StandardButton.Close)
        close.rejected.connect(self.reject)
        root.addWidget(close)
        self.reload()

    def reload(self) -> None:
        counts = self.store.counts()
        link = 'Связь с API есть' if self.gw.online else 'Связи с API нет: работа из локальной копии'
        self.status.setText(
            f'{link}. Ждут отправки: {counts[PENDING]}, конфликтов: {counts[CONFLICT]}, '
            f'ошибок: {counts[ERROR]}.'
        )
        items = self.store.items()
        self.table.setRowCount(len(items))
        self._items = items
        for r, item in enumerate(items):
            details = item['message']
            if item['status'] == CONFLICT and item['server_value']:
                details = 'Версия на сервере отличается от той, что вы видели при правке.'
            self.table.setItem(r, 0, QTableWidgetItem(_fmt_time(item['created_at'])))
            self.table.setItem(r, 1, QTableWidgetItem(item['label']))
            self.table.setItem(r, 2, QTableWidgetItem(STATUS_TEXT.get(item['status'], item['status'])))
            self.table.setItem(r, 3, QTableWidgetItem(details))
        self._update_buttons()

    def _selected(self):
        rows = self.table.selectionModel().selectedRows()
        if not rows:
            return None
        return self._items[rows[0].row()]

    def _update_buttons(self) -> None:
        item = self._selected()
        status = item['status'] if item else None
        self.mine_btn.setEnabled(status == CONFLICT)
        self.server_btn.setEnabled(status == CONFLICT)
        self.retry_btn.setEnabled(status == ERROR)
        self.remove_btn.setEnabled(status in (ERROR, REJECTED, DONE))
        if item and item['status'] == CONFLICT:
            server = item['server_value'] or {}
            mine = ', '.join(f'{k}: {v}' for k, v in item['base'].items()) if item['base'] else ''
            self.detail.setText(f'Вы видели: {mine}\nНа сервере сейчас: '
                                f'{", ".join(f"{k}: {v}" for k, v in server.items()) or "запись удалена"}')
        else:
            self.detail.setText('')

    def _sync(self) -> None:
        result = self.gw.sync()
        self.reload()
        if hasattr(self.parent(), 'after_sync'):
            self.parent().after_sync(result)

    def _resolve(self, choice: str) -> None:
        item = self._selected()
        if item:
            self.gw.resolve_conflict(item['id'], choice)
            self._sync()

    def _retry(self) -> None:
        item = self._selected()
        if item:
            self.store.set_status(item['id'], PENDING, '')
            self._sync()

    def _remove(self) -> None:
        item = self._selected()
        if item:
            self.store.remove(item['id'])
            self.reload()
