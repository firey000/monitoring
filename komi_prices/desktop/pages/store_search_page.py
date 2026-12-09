"""Поиск магазинов через API (OpenStreetMap Nominatim, только администратор).

Переход: поиск → список магазинов → форма с предзаполненными полями (src = «OpenStreetMap Nominatim»).
Запросы идут через сервер приложения, результаты кешируются на сервере на 24 часа.
"""
from datetime import datetime

from ..data import DB
from ...models import StoreSearchError
from ...api_client import ApiClientError
from .base import BasePage, actions, button, fill_table

SEARCH_SOURCE = 'OpenStreetMap Nominatim'


class StoreSearchPage(BasePage):
    ui_file = 'store_search_page.ui'

    def setup(self):
        self.w('queryEdit').setText('Продукты')
        self.w('searchButton').clicked.connect(lambda *_: self.search_run())
        self.w('backButton').clicked.connect(lambda *_: self.win.go('stores'))

    def refresh(self):
        self._render()

    def search_run(self):
        q = self.w('queryEdit').text().strip()
        if len(q) < 2:
            self.win.toast('Введите минимум 2 символа', 'err')
            return
        try:
            results = self.win.gw.search_stores(q, DB['districts'])
        except (ApiClientError, StoreSearchError) as error:
            self.win.toast(str(error), 'err')
            return
        self.win.search_results = results
        self._render()
        self._show_source(len(results))
        self.win.toast(f'Найдено: {len(results)}', 'info')

    def _show_source(self, count):
        """Источник данных и время ответа (пункт 1.8 SRS): из кеша или запрошено сейчас."""
        meta = getattr(self.win.gw, 'last_search_meta', None) or {}
        text = f'Найдено: {count}' if count else 'Ничего не найдено'
        when = meta.get('received_at')
        if when:
            try:
                stamp = datetime.fromisoformat(str(when)).strftime('%d.%m.%Y %H:%M')
            except ValueError:
                stamp = str(when)
            origin = 'из кеша' if meta.get('from_cache') else 'получено сейчас'
            text += f'. Источник: © OpenStreetMap contributors (ODbL), {origin}, ответ от {stamp}'
        self.w('infoLabel').setText(text)

    def _render(self):
        results = self.win.search_results
        rows = [[r['name'], r['addr'], f"{r['lat']}, {r['lon']}",
                 actions(button('Выбрать', lambda i=i: self.pick(i), 'primary'))]
                for i, r in enumerate(results)]
        fill_table(self.w('resultsTable'), rows)
        self.w('infoLabel').setText(f'Найдено: {len(results)}' if results else
                                    'Введите запрос и нажмите «Найти»')

    def pick(self, i):
        r = self.win.search_results[i]
        self.win.prefill = {'name': r['name'], 'addr': r['addr'], 'district': r['district'],
                            'lat': r['lat'], 'lon': r['lon'], 'src': SEARCH_SOURCE,
                            'external_id': r['external_id'], 'source_id': r.get('source_id')}
        self.win.go('stores')
        self.win.pages['stores'].open_store_form(None)
