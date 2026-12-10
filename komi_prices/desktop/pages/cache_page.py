"""Кеш API (администратор): размер, TTL, выборочная инвалидация, ручная синхронизация и журнал
запросов к внешним сервисам (пункты 1.7, 1.8, 4.5 SRS).

Синхронизация здесь означает удаление устаревших записей кеша и перечитывание журнала запросов.
Автоматического расписания очистки в этой версии нет.
"""
from datetime import datetime

from PySide6.QtWidgets import QBoxLayout, QPushButton

from ...api_client import ApiClientError
from ..dialogs import ConfirmDialog
from .base import BasePage, fill_table, row_key

OUTCOME_TEXT = {
    'ok': 'Успешно',
    'rate_limited': 'Лимит запросов (429)',
    'timeout': 'Таймаут',
    'error': 'Ошибка',
}


def fmt_dt(value) -> str:
    if not value:
        return ''
    try:
        return datetime.fromisoformat(str(value)).strftime('%d.%m.%Y %H:%M:%S')
    except ValueError:
        return str(value)


def fmt_bytes(size) -> str:
    size = int(size or 0)
    if size < 1024:
        return f'{size} Б'
    if size < 1024 * 1024:
        return f'{size / 1024:.1f} КБ'
    return f'{size / (1024 * 1024):.1f} МБ'


def fmt_ttl(seconds) -> str:
    seconds = int(seconds or 0)
    if seconds <= 0:
        return 'истекла'
    hours, rest = divmod(seconds, 3600)
    minutes = rest // 60
    if hours:
        return f'{hours} ч {minutes} мин'
    if minutes:
        return f'{minutes} мин'
    return f'{seconds} с'


class CachePage(BasePage):
    ui_file = 'cache_page.ui'

    def setup(self):
        self.w('refreshCacheButton').clicked.connect(lambda *_: self.reload_with_feedback())
        self.w('purgeButton').clicked.connect(lambda *_: self.purge_expired())
        self.w('deleteButton').clicked.connect(lambda *_: self.delete_selected())
        self.w('clearAllButton').clicked.connect(lambda *_: self.clear_all())
        # Настройки внешних API (SRS 4.4 REC): рядом с кнопками кеша, по праву cache.manage
        self.api_btn = QPushButton('Внешние API')
        self.api_btn.setObjectName('externalApiButton')
        self.api_btn.clicked.connect(lambda *_: self.open_external_services())
        bar = self.w('refreshCacheButton').parentWidget().layout()
        if isinstance(bar, QBoxLayout):
            bar.addWidget(self.api_btn)
        cache = self.w('cacheTable')
        cache.setColumnCount(6)
        cache.setHorizontalHeaderLabels(
            ['Источник', 'Запрос (начало ключа)', 'Получено', 'Осталось TTL', 'Размер', 'Статус'])
        log = self.w('logTable')
        log.setColumnCount(6)
        log.setHorizontalHeaderLabels(['Время', 'Сервис', 'Исход', 'HTTP', 'мс', 'Сообщение'])

    def refresh(self):
        self.api_btn.setVisible(self.win.can_action('cache.manage'))
        self.load()

    def open_external_services(self):
        from ..external_dialog import ExternalServicesDialog
        ExternalServicesDialog(self.win).exec()

    def reload_with_feedback(self):
        self.load()
        self.win.toast('Кеш и журнал обновлены', 'ok')

    def load(self):
        gw = self.win.gw
        try:
            data = gw.cache_overview()
            journal = gw.external_requests(100)
        except ApiClientError as error:
            self.win.report_error(error)
            return
        overview = data['overview']
        self.w('summaryLabel').setText(
            f"Записей в кеше: {overview['entries']}, устаревших: {overview['expired']}, "
            f"общий размер: {fmt_bytes(overview['size_bytes'])}"
        )
        rows, keys = [], []
        for entry in data['entries']:
            rows.append([
                entry['source_name'], entry['request_short'], fmt_dt(entry['received_at']),
                fmt_ttl(entry['ttl_seconds']), fmt_bytes(entry['size_bytes']), entry['status'],
            ])
            keys.append(entry['cache_id'])
        fill_table(self.w('cacheTable'), rows, keys)

        summary = journal['summary']
        self.w('logNote').setText(
            f"За 24 ч запросов: {summary['requests']}, ошибок: {summary['errors']}, "
            f"лимитов (429): {summary['rate_limited']}, таймаутов: {summary['timeouts']}"
        )
        fill_table(self.w('logTable'), [
            [fmt_dt(e['created_at']), e['service'], OUTCOME_TEXT.get(e['outcome'], e['outcome']),
             e['http_code'] or '', e['duration_ms'], e['message']]
            for e in journal['entries']
        ])

    def purge_expired(self):
        try:
            deleted = self.win.gw.cache_purge_expired()
        except ApiClientError as error:
            self.win.report_error(error)
            return
        self.win.toast(f'Удалено устаревших записей: {deleted}', 'ok')
        self.load()

    def delete_selected(self):
        table = self.w('cacheTable')
        rows = sorted({index.row() for index in table.selectionModel().selectedRows()})
        if not rows:
            self.win.toast('Выберите записи в таблице кеша', 'err')
            return
        ids = [row_key(table, r) for r in rows]
        try:
            deleted = sum(self.win.gw.cache_invalidate(cache_id=cache_id) for cache_id in ids)
        except ApiClientError as error:
            self.win.report_error(error)
            return
        self.win.toast(f'Удалено записей кеша: {deleted}', 'ok')
        self.load()

    def clear_all(self):
        dlg = ConfirmDialog(
            self.win, 'Очистить весь кеш?',
            'Все сохранённые ответы внешних сервисов будут удалены. '
            'Следующие поиски снова обратятся к сервисам.',
            'Очистить', danger=True,
        )
        self.open_dialog(dlg, self._clear_all_confirmed)

    def _clear_all_confirmed(self):
        try:
            deleted = self.win.gw.cache_invalidate()
        except ApiClientError as error:
            self.win.report_error(error)
            return
        self.win.toast(f'Кеш очищен, удалено записей: {deleted}', 'ok')
        self.load()
