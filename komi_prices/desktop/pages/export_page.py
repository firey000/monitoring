"""Экспорт CSV: выбор набора данных, периода и разделителя.

Файлы формирует сервер: наблюдения (prices.csv), товары (products.csv), магазины (stores.csv),
журнал аудита (audit.csv). Период и разделитель применяются при сохранении файла, который отдал сервер.
Пункт «Журнал аудита» в списке есть только у администратора.
"""
import csv
import tempfile
from pathlib import Path

from PySide6.QtWidgets import QFileDialog

from ...api_client import ApiClientError
from ..data import DB
from .base import BasePage, fill_combo

ENTITIES = {
    'Наблюдения цен': ('prices', 'prices.csv'),
    'Товары': ('products', 'products.csv'),
    'Магазины': ('stores', 'stores.csv'),
    'Журнал аудита': ('audit', 'audit.csv'),
}


class ExportPage(BasePage):
    ui_file = 'export_page.ui'

    def setup(self):
        self.w('exportButton').clicked.connect(lambda *_: self.do_export())

    def refresh(self):
        self.w('noteLabel').setText('Файлы формирует сервер. Для наблюдений выгружается до 2000 строк.')
        ent = self.w('entityCombo')
        current = ent.currentText()
        ent.blockSignals(True)
        ent.clear()
        ent.addItems([name for name in ENTITIES if name != 'Журнал аудита'])
        if self.win.role == 'administrator':
            ent.addItem('Журнал аудита')
        index = ent.findText(current)
        ent.setCurrentIndex(max(index, 0))
        ent.blockSignals(False)
        fill_combo(self.w('periodCombo'), [(p['name'], p['id']) for p in DB['periods']])
        sep = self.w('separatorCombo')
        if sep.count() == 0:
            sep.addItems([';', ','])

    def do_export(self):
        entity = self.w('entityCombo').currentText()
        dataset, default_name = ENTITIES[entity]
        path, _ = QFileDialog.getSaveFileName(self, 'Сохранить CSV', default_name, 'CSV (*.csv)')
        if not path:
            return
        gw = self.win.gw
        try:
            if dataset == 'prices':
                count = self._export_prices(gw, Path(path))
                self.win.toast(f'Сохранено строк: {count}', 'ok')
                return
            gw.export_dataset(dataset, path)
        except (ApiClientError, OSError) as error:
            self.win.toast(str(error), 'err')
            return
        self.win.toast(f'Файл сохранён: {Path(path).name}', 'ok')

    def _export_prices(self, gw, target: Path) -> int:
        """Скачивает серверную выгрузку во временный файл, затем применяет период и разделитель."""
        period_id = self.w('periodCombo').currentData()
        separator = self.w('separatorCombo').currentText() or ';'
        with tempfile.TemporaryDirectory() as tmp:
            source = Path(tmp) / 'prices.csv'
            gw.export_prices(source)
            with source.open(encoding='utf-8-sig', newline='') as stream:
                rows = list(csv.DictReader(stream, delimiter=';'))
            if period_id is not None:
                rows = [r for r in rows if r['period_id'] == str(period_id)]
            with target.open('w', encoding='utf-8-sig', newline='') as stream:
                writer = csv.DictWriter(stream, fieldnames=list(rows[0].keys()) if rows else
                                        ['price_id', 'product_id', 'store_id', 'period_id', 'source_id',
                                         'price_value', 'observed_at', 'is_promotional'],
                                        delimiter=separator)
                writer.writeheader()
                writer.writerows(rows)
        return len(rows)
