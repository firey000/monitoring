"""Журнал работы программы (только администратор): уровни, поиск по тексту, обновление."""
import csv

from PySide6.QtWidgets import QBoxLayout, QFileDialog, QPushButton

from ...api_client import ApiClientError
from .base import BasePage, fill_table

LEVEL_CHOICES = ('DEBUG', 'INFO', 'WARNING', 'ERROR', 'CRITICAL')
ROW_LIMIT = 200
EXPORT_LIMIT = 500


class LogsPage(BasePage):
    ui_file = 'logs_page.ui'

    def setup(self):
        combo = self.w('levelFilter')
        combo.addItem('Все уровни', None)
        for level in LEVEL_CHOICES:
            combo.addItem(level, level)
        combo.currentIndexChanged.connect(lambda _i: self.refresh())
        self.w('searchEdit').textChanged.connect(lambda _t: self.refresh())
        self.w('refreshLogButton').clicked.connect(lambda *_: self.reload_with_feedback())
        export = QPushButton('Экспорт журнала (CSV)')
        export.setObjectName('exportLogButton')
        export.clicked.connect(lambda *_: self.export_csv())
        layout = self.w('refreshLogButton').parentWidget().layout()
        (layout if isinstance(layout, QBoxLayout) else self.ui.layout()).addWidget(export)

    def export_csv(self):
        """Экспорт записей с текущими фильтрами уровня и поиска (пункт 4.8 SRS: экспорт)."""
        level = self.w('levelFilter').currentData()
        query = self.w('searchEdit').text().strip()
        path, _ = QFileDialog.getSaveFileName(self, 'Экспорт журнала', 'журнал_работы.csv', 'CSV (*.csv)')
        if not path:
            return
        try:
            data = self.win.gw.work_log(level=level, query=query or None, limit=EXPORT_LIMIT)
        except ApiClientError as error:
            self.win.report_error(error)
            return
        entries = data.get('entries', [])
        with open(path, 'w', encoding='utf-8-sig', newline='') as handle:
            writer = csv.writer(handle, delimiter=';')
            writer.writerow(['Время', 'Уровень', 'Модуль', 'Сообщение'])
            for entry in entries:
                writer.writerow([entry['time'], entry['level'], entry['logger'], entry['message']])
        self.win.toast(f'Экспортировано записей журнала: {len(entries)}', 'ok')

    def reload_with_feedback(self):
        self.refresh()
        count = self.w('table').rowCount()
        self.win.toast(f'Журнал обновлён: записей {count}' if count else 'Журнал обновлён: записей нет', 'ok')

    def refresh(self):
        level = self.w('levelFilter').currentData()
        query = self.w('searchEdit').text().strip()
        try:
            data = self.win.gw.work_log(level=level, query=query or None, limit=ROW_LIMIT)
        except ApiClientError as error:
            self.win.report_error(error)
            return
        rows = [[e['time'], e['level'], e['logger'], e['message']] for e in data.get('entries', [])]
        fill_table(self.w('table'), rows)
        shown = len(rows)
        note = (f'Показано записей: {shown} (не больше {ROW_LIMIT}). '
                'Файл api.log хранится на сервере. Ротация: при 5 МБ, сохраняются 5 копий.')
        if not shown:
            note = ('Записей нет. Сервер пишет запуск, входы и ошибки в файл api.log в папке logs '
                    'проекта на сервере. Если файла нет, проверьте, что API запущен этой версией кода.')
        self.w('noteLabel').setWordWrap(True)  # длинная подпись переносится
        self.w('noteLabel').setText(note)
