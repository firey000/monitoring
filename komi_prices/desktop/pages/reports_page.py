"""Список сохранённых отчётов (сохранённые параметры сравнения)."""
from ..data import DB
from .base import BasePage, actions, button, fill_table


class ReportsPage(BasePage):
    ui_file = 'reports_page.ui'

    def setup(self):
        self.w('newCompareButton').clicked.connect(lambda *_: self.win.go('compare'))

    def refresh(self):
        rows = [[r['id'], r['name'], r['by'], r['date'],
                 actions(button('Открыть', lambda r=r: self.open_report(r)))]
                for r in DB['reports']]
        fill_table(self.w('table'), rows, [r['id'] for r in DB['reports']])

    def open_report(self, report):
        """Восстанавливает параметры отчёта и сразу выполняет сравнение."""
        district = next((d['name'] for d in DB['districts'] if d['id'] == report.get('district_id')), '')
        self.win.cmp_params = {'prod': report.get('product_id'), 'per': report.get('period_id'), 'dist': district}
        self.win.go('compare')
