"""Журнал аудита (только администратор): фильтры по пользователю и датам, выгрузка с сервера."""
from PySide6.QtCore import QDate
from PySide6.QtWidgets import QFileDialog

from ...api_client import ApiClientError
from ..data import DB
from .base import BasePage, fill_combo, fill_table


class AuditPage(BasePage):
    ui_file = 'audit_page.ui'

    def setup(self):
        # Конечная дата по умолчанию — сегодня, чтобы свежие записи журнала попадали в список.
        self.w('toDate').setDate(QDate.currentDate())
        self.w('userFilter').currentIndexChanged.connect(lambda _i: self.refresh())
        self.w('fromDate').dateChanged.connect(lambda _d: self.refresh())
        self.w('toDate').dateChanged.connect(lambda _d: self.refresh())
        self.w('exportLogButton').clicked.connect(lambda *_: self.export_log())

    def refresh(self):
        logins = sorted({a['who'] for a in DB['audit'] if a['who']})
        fill_combo(self.w('userFilter'), [(x, x) for x in logins], all_label='Все пользователи')
        who = self.w('userFilter').currentText()
        d_from = self.w('fromDate').date().toString('yyyy-MM-dd')
        d_to = self.w('toDate').date().toString('yyyy-MM-dd')
        rows = [[a['when'], a['who'], a['action'], a['obj']] for a in DB['audit']
                if (who.startswith('Все') or a['who'] == who) and d_from <= a['when'][:10] <= d_to]
        fill_table(self.w('table'), rows)
        self.w('noteLabel').setText('Записи журнала нельзя изменить или удалить через интерфейс.')

    def export_log(self):
        path, _ = QFileDialog.getSaveFileName(self, 'Сохранить журнал', 'audit.csv', 'CSV (*.csv)')
        if not path:
            return
        try:
            self.win.gw.export_dataset('audit', path)
        except ApiClientError as error:
            self.win.toast(str(error), 'err')
            return
        self.win.toast('Журнал выгружен в audit.csv', 'ok')
