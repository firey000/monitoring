"""История цен: фильтры по товару, району, периоду и тексту (4 критерия, пункт 1.4 SRS).

Сортировка по заголовку, постраничный просмотр и сохранение фильтров. Фильтры хранятся
в настройках клиента отдельно для каждой учётной записи (QSettings), на сервер не уходят.

Ввод и изменение цен — только администратор и оператор. Запись в журнал аудита делает сервер.
"""
from datetime import date

from PySide6.QtCore import QSettings
from PySide6.QtWidgets import QHBoxLayout, QLabel, QPushButton, QComboBox

from ..data import DB
from ..dialogs import ConfirmDialog, PriceDialog
from ..period_range import ALL_PERIODS, CUSTOM, PeriodRange, replace_widget
from .base import (BasePage, actions, apply_view, button, connect_store_links, fill_combo, fill_table,
                   fix_column_width, mark_store_links, muted, role_can_edit)

PAGE_SIZES = (('50', 50), ('100', 100), ('200', 200), ('Все', 0))
HEADERS_SORTABLE = range(8)  # колонка 8 — действия, по ней не сортируем


class PricesPage(BasePage):
    ui_file = 'prices_page.ui'
    export_selected = True

    def setup(self):
        self.period = PeriodRange(ALL_PERIODS)
        replace_widget(self.w('periodFilter'), self.period)
        self.period.changed.connect(self._filters_changed)
        for name in ('productFilter', 'districtFilter'):
            self.w(name).currentIndexChanged.connect(lambda _i: self._filters_changed())
        self.w('searchEdit').textChanged.connect(lambda *_: self._search_changed())
        self.w('addPriceButton').clicked.connect(lambda *_: self.open_price_form(None))
        table = self.w('table')
        fix_column_width(table, 8, 230)
        fix_column_width(table, 7, 175)  # «Дата наблюдения»: заголовок и дата не обрезаются
        connect_store_links(table, 2, self.win.show_store_on_map)
        table.horizontalHeader().sectionClicked.connect(self._on_header)
        self.sort_col, self.sort_desc = None, False
        self.page_index = 0
        self.page_size = 50
        self._restored = False
        self._build_pager()

    def _build_pager(self):
        """Строка пагинации под таблицей (вставляется в layout страницы)."""
        table = self.w('table')
        layout = table.parentWidget().layout()
        bar = QHBoxLayout()
        self.prevButton = QPushButton('‹ Назад')
        self.nextButton = QPushButton('Вперёд ›')
        self.pageLabel = QLabel()
        self.sizeCombo = QComboBox()
        for text, value in PAGE_SIZES:
            self.sizeCombo.addItem(text, value)
        self.sizeCombo.setCurrentIndex(0)
        self.prevButton.clicked.connect(lambda *_: self._go_page(self.page_index - 1))
        self.nextButton.clicked.connect(lambda *_: self._go_page(self.page_index + 1))
        self.sizeCombo.currentIndexChanged.connect(lambda _i: self._size_changed())
        bar.addWidget(QLabel('Строк на странице:'))
        bar.addWidget(self.sizeCombo)
        bar.addStretch(1)
        bar.addWidget(self.prevButton)
        bar.addWidget(self.pageLabel)
        bar.addWidget(self.nextButton)
        index = layout.indexOf(table)
        layout.insertLayout(index + 1, bar)

    def _filters_changed(self):
        self.page_index = 0
        self.refresh()

    def _search_changed(self):
        self.page_index = 0
        self._apply_search()
        self._save_filters()

    def _size_changed(self):
        self.page_size = self.sizeCombo.currentData()
        self.page_index = 0
        self._apply_search()

    def _go_page(self, index):
        self.page_index = index
        self._apply_search()

    def _on_header(self, col):
        if col not in HEADERS_SORTABLE:
            return
        if self.sort_col == col:
            self.sort_desc = not self.sort_desc
        else:
            self.sort_col, self.sort_desc = col, False
        self.refresh()

    def _login(self):
        return getattr(self.win, 'user', None) or ''

    def _settings(self):
        return QSettings('KomiPrices', 'PriceMonitoring')

    def _save_filters(self):
        if not self._restored:
            return
        s = self._settings()
        prefix = f'prices/{self._login()}/'
        product = self.w('productFilter').currentData()
        date_from, date_to = self.period.range()
        s.setValue(prefix + 'product', '' if product is None else product)
        s.setValue(prefix + 'district', self.w('districtFilter').currentData() or '')
        s.setValue(prefix + 'period', self.period.preset.currentText())
        s.setValue(prefix + 'date_from', date_from.isoformat() if date_from else '')
        s.setValue(prefix + 'date_to', date_to.isoformat() if date_to else '')
        s.setValue(prefix + 'search', self.w('searchEdit').text())
        s.setValue(prefix + 'page_size', self.page_size)

    def _restore_filters(self):
        """Восстанавливает сохранённые фильтры учётной записи. Вызывается один раз.

        Пока идёт восстановление, сохранение выключено: иначе промежуточные значения
        (например, пустой поиск) перезаписали бы сохранённые.
        """
        self._restored = False
        try:
            self._apply_saved_filters()
        finally:
            self._restored = True

    def _apply_saved_filters(self):
        s = self._settings()
        prefix = f'prices/{self._login()}/'
        if not s.contains(prefix + 'period'):
            return
        product = s.value(prefix + 'product', '')
        district = s.value(prefix + 'district', '')
        for name, value in (('productFilter', product), ('districtFilter', district)):
            combo = self.w(name)
            index = next((i for i in range(combo.count())
                          if combo.itemData(i) is not None and str(combo.itemData(i)) == str(value)), -1)
            if index >= 0:
                combo.blockSignals(True)
                combo.setCurrentIndex(index)
                combo.blockSignals(False)
        preset = s.value(prefix + 'period', ALL_PERIODS)
        d_from, d_to = s.value(prefix + 'date_from', ''), s.value(prefix + 'date_to', '')
        self.period.blockSignals(True)
        try:
            if preset == CUSTOM and d_from and d_to:
                self.period.set_range(date.fromisoformat(d_from), date.fromisoformat(d_to))
            else:
                self.period.set_preset(preset)
        finally:
            self.period.blockSignals(False)
        size = int(s.value(prefix + 'page_size', 50))
        index = self.sizeCombo.findData(size)
        if index >= 0:
            self.sizeCombo.blockSignals(True)
            self.sizeCombo.setCurrentIndex(index)
            self.sizeCombo.blockSignals(False)
            self.page_size = size
        self.w('searchEdit').blockSignals(True)
        self.w('searchEdit').setText(s.value(prefix + 'search', ''))
        self.w('searchEdit').blockSignals(False)

    def refresh(self):
        fill_combo(self.w('productFilter'), [(p['name'], p['id']) for p in DB['products']],
                   all_label='Все товары')
        fill_combo(self.w('districtFilter'), [(d['name'], d['name']) for d in DB['districts']],
                   all_label='Все районы')
        if not self._restored:
            self._restore_filters()
        can_edit = role_can_edit(self.win.role)
        is_admin = self.win.role == 'administrator'
        self.w('addPriceButton').setVisible(can_edit)
        pid = self.w('productFilter').currentData()
        district = self.w('districtFilter').currentData()
        date_from, date_to = self.period.range()
        products = {p['id']: p for p in DB['products']}
        stores = {s['id']: s for s in DB['stores']}
        periods = {p['id']: p for p in DB['periods']}
        records = []
        for p in DB['prices']:
            if pid is not None and p['product'] != pid:
                continue
            day = p['date'][:10]
            if date_from and day < date_from.isoformat():
                continue
            if date_to and day > date_to.isoformat():
                continue
            st = stores.get(p['store'])
            if st is None or (district and st['district'] != district):
                continue
            pr = products.get(p['product'])
            pd = periods.get(p['period'])
            if pr is None or pd is None:
                continue
            if can_edit:
                buttons = [button('Изменить', lambda x=p['id']: self.open_price_form(x), 'small')]
                if is_admin:
                    buttons.append(button('Удалить', lambda x=p['id']: self.confirm_delete(x), 'danger'))
                cell = actions(*buttons)
            else:
                cell = muted('—')
            cells = [p['id'], pr['name'], st['name'], st['district'], pd['name'],
                     f"{p['price']:.2f} ₽", 'акция' if p['promo'] else '', p['date'], cell]
            sort = [p['id'], pr['name'].casefold(), st['name'].casefold(), st['district'].casefold(),
                    pd['name'].casefold(), float(p['price']), 1 if p['promo'] else 0, p['date'], None]
            records.append({'id': p['id'], 'store': st['id'], 'cells': cells, 'sort': sort})
        if self.sort_col is not None:
            records.sort(key=lambda r: r['sort'][self.sort_col], reverse=self.sort_desc)
        fill_table(self.w('table'), [r['cells'] for r in records], [r['id'] for r in records])
        mark_store_links(self.w('table'), 2, [r['store'] for r in records])
        self._apply_search()

    def _apply_search(self):
        page, pages, total = apply_view(self.w('table'), self.w('searchEdit').text(),
                                        self.page_index, self.page_size)
        self.page_index = page
        self.pageLabel.setText(f'Стр. {page + 1} из {pages} · записей: {total}')
        self.prevButton.setEnabled(page > 0)
        self.nextButton.setEnabled(page < pages - 1)
        self._save_filters()

    def open_price_form(self, pid):
        price = next((p for p in DB['prices'] if p['id'] == pid), None) if pid else None
        products = [(p['id'], p['name']) for p in DB['products'] if p['active'] or (price and p['id'] == price['product'])]
        stores = [(s['id'], s['name']) for s in DB['stores'] if s['active'] or (price and s['id'] == price['store'])]
        dlg = PriceDialog(self.win, price, products=products, stores=stores)

        def save():
            values = dlg.data()
            gw = self.win.gw
            if price:
                self.win.act(lambda: gw.save_price(values, pid), 'Цена обновлена')
            else:
                self.win.act(lambda: gw.save_price(values), 'Цена сохранена. Запись в журнал аудита')
        return self.open_dialog(dlg, save)

    def confirm_delete(self, pid):
        p = next((x for x in DB['prices'] if x['id'] == pid), None)
        if p is None:
            return
        name = next((x['name'] for x in DB['products'] if x['id'] == p['product']), '')
        store = next((x['name'] for x in DB['stores'] if x['id'] == p['store']), '')
        dlg = ConfirmDialog(self.win, 'Удалить цену?',
                            f'«{name}», {store}, {p["price"]:.2f} ₽, {p["date"][:10]}.\n'
                            'Запись будет удалена физически. Действие попадёт в журнал аудита.',
                            'Удалить', danger=True)
        gw = self.win.gw

        def do():
            self.win.act(lambda: gw.delete_price(pid), 'Цена удалена. Запись в журнал аудита')
        return self.open_dialog(dlg, do)
