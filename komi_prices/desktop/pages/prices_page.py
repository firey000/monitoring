"""История цен: фильтры по товару, району и периоду, поиск, ввод и изменение наблюдений.

Ввод и изменение цен — только администратор и оператор. Запись в журнал аудита делает сервер.
"""
from ..data import DB
from ..dialogs import ConfirmDialog, PriceDialog
from ..period_range import PeriodRange, replace_widget
from .base import (BasePage, actions, button, connect_store_links, fill_combo, fill_table, filter_table,
                   fix_column_width, mark_store_links, muted, role_can_edit)


class PricesPage(BasePage):
    ui_file = 'prices_page.ui'

    def setup(self):
        self.period = PeriodRange('Все периоды')
        replace_widget(self.w('periodFilter'), self.period)
        self.period.changed.connect(self.refresh)
        for name in ('productFilter', 'districtFilter'):
            self.w(name).currentIndexChanged.connect(lambda _i: self.refresh())
        self.w('searchEdit').textChanged.connect(lambda *_: self._apply_search())
        self.w('addPriceButton').clicked.connect(lambda *_: self.open_price_form(None))
        table = self.w('table')
        fix_column_width(table, 8, 230)
        fix_column_width(table, 7, 175)  # «Дата наблюдения»: заголовок и дата не обрезаются
        connect_store_links(table, 2, self.win.show_store_on_map)

    def refresh(self):
        can_edit = role_can_edit(self.win.role)
        is_admin = self.win.role == 'administrator'
        self.w('addPriceButton').setVisible(can_edit)
        fill_combo(self.w('productFilter'), [(p['name'], p['id']) for p in DB['products']],
                   all_label='Все товары')
        fill_combo(self.w('districtFilter'), [(d['name'], d['name']) for d in DB['districts']],
                   all_label='Все районы')
        pid = self.w('productFilter').currentData()
        district = self.w('districtFilter').currentData()
        date_from, date_to = self.period.range()
        products = {p['id']: p for p in DB['products']}
        stores = {s['id']: s for s in DB['stores']}
        periods = {p['id']: p for p in DB['periods']}
        rows, keys, store_ids = [], [], []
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
            rows.append([p['id'], pr['name'], st['name'], st['district'], pd['name'],
                         f"{p['price']:.2f} ₽", 'акция' if p['promo'] else '', p['date'], cell])
            keys.append(p['id'])
            store_ids.append(st['id'])
        fill_table(self.w('table'), rows, keys)
        mark_store_links(self.w('table'), 2, store_ids)
        self._apply_search()

    def _apply_search(self):
        filter_table(self.w('table'), self.w('searchEdit').text())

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
