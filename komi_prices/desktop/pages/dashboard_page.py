"""Главная страница: показатели, быстрые действия и последние события журнала.

Кнопки быстрых действий показываются только если раздел доступен роли.
"""
from ..data import DB
from .base import BasePage, fill_table, role_can_edit


class DashboardPage(BasePage):
    ui_file = 'dashboard_page.ui'

    def setup(self):
        self.w('priceButton').clicked.connect(lambda *_: self.win.go('prices'))
        self.w('importButton').clicked.connect(lambda *_: self.win.go('import'))
        self.w('compareButton').clicked.connect(lambda *_: self.win.go('compare'))
        self.w('mapButton').clicked.connect(lambda *_: self.win.go('map'))
        self.w('exportButton').clicked.connect(lambda *_: self.win.go('export'))

    def refresh(self):
        win = self.win
        self.w('titleLabel').setText(f'Добро пожаловать, {win.user}')
        kpis = [
            ('Товаров (активных)', sum(1 for p in DB['products'] if p['active'])),
            ('Магазинов', len(DB['stores'])),
            ('Записей о ценах', len(DB['prices'])),
            ('Районов', len(DB['districts'])),
        ]
        for i, (caption, value) in enumerate(kpis, start=1):
            self.w(f'kpi{i}Caption').setText(caption)
            self.w(f'kpi{i}Value').setText(str(value))
        self.w('priceButton').setVisible(role_can_edit(win.role))
        self.w('importButton').setVisible(win.can('import'))
        self.w('exportButton').setVisible(win.can('export'))
        fill_table(self.w('activityTable'), [[a['when'], a['who'], a['action']] for a in DB['audit'][:3]])
