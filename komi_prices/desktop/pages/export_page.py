"""Экспорт: выбор набора данных, формата, колонок, периода и разделителя.

Наблюдения цен (пункт 1.6 SRS): CSV, Excel (XLSX) или JSON, выбор колонок и период.
Фильтр по периоду и колонки применяет сервер. Товары, магазины и журнал аудита выгружаются в CSV.
Пункт «Журнал аудита» в списке есть только у администратора.
"""
from pathlib import Path

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QComboBox, QFileDialog, QHBoxLayout, QLabel, QListWidget, QListWidgetItem, QWidget

from ...api_client import ApiClientError
from ...export_formats import PRICE_COLUMNS
from ..period_range import PeriodRange, replace_widget
from .base import BasePage

ENTITIES = {
    'Наблюдения цен': ('prices', 'prices.csv'),
    'Товары': ('products', 'products.csv'),
    'Магазины': ('stores', 'stores.csv'),
    'Журнал аудита': ('audit', 'audit.csv'),
}

# Подпись в списке формата -> (расширение, фильтр диалога сохранения)
FORMATS = {
    'CSV': ('csv', 'CSV (*.csv)'),
    'Excel (XLSX)': ('xlsx', 'Excel (*.xlsx)'),
    'JSON': ('json', 'JSON (*.json)'),
}


class ExportPage(BasePage):
    ui_file = 'export_page.ui'

    def setup(self):
        self.period = PeriodRange('Все периоды')
        replace_widget(self.w('periodCombo'), self.period)
        self.w('exportButton').clicked.connect(lambda *_: self.do_export())
        self.w('entityCombo').currentIndexChanged.connect(lambda _i: self._sync_prices_controls())
        self._build_prices_controls()
        self.formatCombo.currentIndexChanged.connect(lambda _i: self._sync_prices_controls())

    def _build_prices_controls(self):
        """Формат и список колонок для наблюдений. Вставляются в панель перед подписью."""
        self.formatCombo = QComboBox()
        for label in FORMATS:
            self.formatCombo.addItem(label)
        self.formatRow = QWidget()
        row = QHBoxLayout(self.formatRow)
        row.setContentsMargins(0, 0, 0, 0)
        row.addWidget(QLabel('Формат:'))
        row.addWidget(self.formatCombo)
        row.addStretch(1)

        self.columnsList = QListWidget()
        self.columnsList.setMaximumHeight(150)
        for name in PRICE_COLUMNS:
            item = QListWidgetItem(name)
            item.setFlags(item.flags() | Qt.ItemFlag.ItemIsUserCheckable)
            item.setCheckState(Qt.CheckState.Checked)
            self.columnsList.addItem(item)
        self.columnsBox = QWidget()
        box = QHBoxLayout(self.columnsBox)
        box.setContentsMargins(0, 0, 0, 0)
        box.addWidget(QLabel('Колонки (наблюдения):'))
        box.addWidget(self.columnsList, 1)

        panel_layout = self.w('panel').layout()
        index = panel_layout.indexOf(self.w('noteLabel'))
        if index < 0:
            index = panel_layout.count()
        panel_layout.insertWidget(index, self.formatRow)
        panel_layout.insertWidget(index + 1, self.columnsBox)

    def _selected_columns(self):
        return [self.columnsList.item(i).text() for i in range(self.columnsList.count())
                if self.columnsList.item(i).checkState() == Qt.CheckState.Checked]

    def _sync_prices_controls(self):
        is_prices = self.w('entityCombo').currentText() == 'Наблюдения цен'
        self.formatRow.setVisible(is_prices)
        self.columnsBox.setVisible(is_prices)
        self.w('separatorCombo').setEnabled(not is_prices or self.formatCombo.currentText() == 'CSV')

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
        sep = self.w('separatorCombo')
        if sep.count() == 0:
            sep.addItems([';', ','])
        self._sync_prices_controls()

    def do_export(self):
        entity = self.w('entityCombo').currentText()
        dataset, default_name = ENTITIES[entity]
        if dataset == 'prices':
            self._export_prices()
            return
        path, _ = QFileDialog.getSaveFileName(self, 'Сохранить CSV', default_name, 'CSV (*.csv)')
        if not path:
            return
        try:
            self.win.gw.export_dataset(dataset, path)
        except (ApiClientError, OSError) as error:
            self.win.toast(str(error), 'err')
            return
        self.win.toast(f'Файл сохранён: {Path(path).name}', 'ok')

    def _export_prices(self):
        columns = self._selected_columns()
        if not columns:
            self.win.toast('Выберите хотя бы одну колонку', 'err')
            return
        label = self.formatCombo.currentText()
        ext, dialog_filter = FORMATS[label]
        path, _ = QFileDialog.getSaveFileName(self, 'Сохранить выгрузку',
                                              f'prices.{ext}', dialog_filter)
        if not path:
            return
        if not path.lower().endswith(f'.{ext}'):
            path = f'{path}.{ext}'
        date_from, date_to = self.period.range()
        separator = self.w('separatorCombo').currentText() or ';'
        try:
            count = self.win.gw.export_prices_format(
                path, ext, columns=','.join(columns),
                date_from=date_from, date_to=date_to, delimiter=separator,
            )
        except (ApiClientError, OSError) as error:
            self.win.toast(str(error), 'err')
            return
        self.win.toast(f'Сохранено строк: {count} ({label})', 'ok')
