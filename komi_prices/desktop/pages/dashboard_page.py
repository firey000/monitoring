"""Главная страница: счётчики, график за 14 дней и быстрые действия.

Счётчики и график берутся с сервера (пункт 4.6 SRS: количество записей, импортов, ошибок API,
пользователей) и обновляются по таймеру каждые 15 секунд. Кнопки быстрых действий показываются
только если раздел доступен роли.
"""
from datetime import datetime

from PySide6.QtCore import QTimer
from PySide6.QtWidgets import QLabel

from ...api_client import ApiClientError
from ..charts import BarChart
from ..data import DB
from .base import BasePage, fill_table, role_can_edit

REFRESH_MS = 15000


def _day_label(day) -> str:
    text = str(day)  # YYYY-MM-DD
    return f'{text[8:10]}.{text[5:7]}' if len(text) >= 10 else text


class DashboardPage(BasePage):
    ui_file = 'dashboard_page.ui'

    def setup(self):
        self.w('priceButton').clicked.connect(lambda *_: self.win.go('prices'))
        self.w('importButton').clicked.connect(lambda *_: self.win.go('import'))
        self.w('compareButton').clicked.connect(lambda *_: self.win.go('compare'))
        self.w('mapButton').clicked.connect(lambda *_: self.win.go('map'))
        self.w('exportButton').clicked.connect(lambda *_: self.win.go('export'))
        self.chart = BarChart(self, ('Импорты за день', 'Ошибки внешних API'), ('#2f6fb3', '#c0392b'))
        self.stamp = QLabel('')
        self.stamp.setStyleSheet('color:#6b7785;')
        self.ui.layout().addWidget(self.chart)
        self.ui.layout().addWidget(self.stamp)
        self.timer = QTimer(self)
        self.timer.setInterval(REFRESH_MS)
        self.timer.timeout.connect(self.refresh_stats)
        self.timer.start()

    def refresh(self):
        win = self.win
        self.w('titleLabel').setText(f'Добро пожаловать, {win.user}')
        self.w('priceButton').setVisible(role_can_edit(win.role))
        self.w('importButton').setVisible(win.can('import'))
        self.w('exportButton').setVisible(win.can('export'))
        fill_table(self.w('activityTable'), [[a['when'], a['who'], a['action']] for a in DB['audit'][:3]])
        self.refresh_stats()

    def refresh_stats(self):
        if not self.win.user:
            return
        try:
            stats = self.win.gw.dashboard_stats()
        except ApiClientError as error:
            self.stamp.setText(f'Статистика не обновлена: {error}')
            return
        kpis = [
            ('Записей о ценах', stats['observations']),
            ('Импортов', stats['imports']),
            ('Ошибок API за 24 ч', stats['api_errors_24h']),
            ('Пользователей', stats['users']),
        ]
        for i, (caption, value) in enumerate(kpis, start=1):
            self.w(f'kpi{i}Caption').setText(caption)
            self.w(f'kpi{i}Value').setText(str(value))
        series = stats['series']
        self.chart.set_data(
            [_day_label(row['day']) for row in series],
            [[row['imports'] for row in series], [row['api_errors'] for row in series]],
        )
        self.stamp.setText(f'Обновлено: {datetime.now():%H:%M:%S}, график за 14 дней')
