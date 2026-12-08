"""Журнал работы программы (только администратор): уровни, поиск по тексту, обновление."""
from ...api_client import ApiClientError
from .base import BasePage, fill_table

LEVEL_CHOICES = ('DEBUG', 'INFO', 'WARNING', 'ERROR', 'CRITICAL')
ROW_LIMIT = 200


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
            self.win.toast(str(error), 'err')
            return
        rows = [[e['time'], e['level'], e['logger'], e['message']] for e in data.get('entries', [])]
        fill_table(self.w('table'), rows)
        shown = len(rows)
        note = (f'Показано записей: {shown} (не больше {ROW_LIMIT}). '
                'Файл api.log хранится на сервере. Ротация: при 5 МБ, сохраняются 5 копий.')
        if not shown:
            note = ('Записей нет. Сервер пишет запуск, входы и ошибки в файл api.log в папке logs '
                    'проекта на сервере. Если файла нет, проверьте, что API запущен этой версией кода.')
        self.w('noteLabel').setText(note)
