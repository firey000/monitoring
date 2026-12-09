"""Справочник товаров: список, фильтр по категории, добавление, изменение и мягкое отключение."""
from ..data import DB
from ..dialogs import ConfirmDialog, ProductDialog
from .base import BasePage, actions, badge, button, fill_combo, filter_table, fill_table, muted

# Допустимые единицы измерения задаёт CHECK-ограничение chk_product_unit в БД.
DEFAULT_UNITS = ('шт.', 'кг', 'л', 'упак.')


class ProductsPage(BasePage):
    ui_file = 'products_page.ui'
    export_selected = True

    def setup(self):
        self.w('searchEdit').textChanged.connect(lambda *_: self._apply_search())
        self.w('categoryCombo').currentIndexChanged.connect(lambda _i: self.refresh())
        self.w('addButton').clicked.connect(lambda *_: self.open_product_form(None))

    def refresh(self):
        adm = self.win.can_action('catalog.edit')
        self.w('addButton').setVisible(adm)
        cats = sorted({p['cat'] for p in DB['products'] if p['cat']})
        fill_combo(self.w('categoryCombo'), [(c, c) for c in cats], all_label='Все категории')
        cat = self.w('categoryCombo').currentText()
        rows, keys = [], []
        for p in DB['products']:
            if cat != 'Все категории' and p['cat'] != cat:
                continue
            status = badge('активен', 'ok') if p['active'] else badge('отключён', 'off')
            if adm:
                acts = [button('Изменить', lambda pid=p['id']: self.open_product_form(pid), 'small')]
                if p['active']:
                    acts.append(button('Отключить', lambda pid=p['id']: self.confirm_disable(pid), 'small'))
                cell = actions(*acts)
            else:
                cell = muted('только просмотр')
            rows.append([p['id'], p['name'], p['cat'], p['unit'], status, cell])
            keys.append(p['id'])
        fill_table(self.w('table'), rows, keys)
        self._apply_search()
        self.w('noteLabel').setText('Отключение — мягкое: товар не удаляется и пропадает из выбора при вводе цен.')

    def _apply_search(self):
        filter_table(self.w('table'), self.w('searchEdit').text())

    def open_product_form(self, pid):
        prod = next((p for p in DB['products'] if p['id'] == pid), None) if pid else None
        categories = sorted({p['cat'] for p in DB['products'] if p['cat']}) or ['Прочее']
        units = tuple(dict.fromkeys(DEFAULT_UNITS + tuple(sorted({p['unit'] for p in DB['products'] if p['unit']}))))
        dlg = ProductDialog(self.win, prod, categories=categories, units=units)

        def save():
            data = dlg.data()
            gw = self.win.gw
            if prod:
                self.win.act(lambda: gw.save_product(data, pid), 'Товар сохранён')
            else:
                self.win.act(lambda: gw.save_product(data), 'Товар добавлен')
        return self.open_dialog(dlg, save)

    def confirm_disable(self, pid):
        p = next(x for x in DB['products'] if x['id'] == pid)
        dlg = ConfirmDialog(self.win, 'Отключить товар?',
                            f'«{p["name"]}» будет скрыт при вводе новых цен. История цен сохранится.',
                            'Отключить', danger=True)

        def do():
            self.win.act(lambda: self.win.gw.set_product_active(pid, False), 'Товар отключён')
        return self.open_dialog(dlg, do)
