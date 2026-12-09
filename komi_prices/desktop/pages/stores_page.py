"""Справочник магазинов: список, поиск, выбор строки, добавление и изменение.

Поиск магазинов (OpenStreetMap Nominatim), добавление и изменение доступны только администратору.
"""
from ..data import DB
from ..dialogs import StoreDialog
from .base import BasePage, badge, connect_store_links, fill_table, filter_table, mark_store_links, row_key


class StoresPage(BasePage):
    ui_file = 'stores_page.ui'
    export_selected = True

    def setup(self):
        self.w('searchEdit').textChanged.connect(lambda t: filter_table(self.w('table'), t))
        self.w('findStoresButton').clicked.connect(lambda *_: self.win.go('store_search'))
        self.w('addButton').clicked.connect(lambda *_: self.open_store_form(None))
        self.w('editButton').clicked.connect(lambda *_: self.open_store_form(self.win.sel_store))
        self.w('showMapButton').clicked.connect(lambda *_: self.win.go('map'))
        self.w('table').itemSelectionChanged.connect(self._on_select)
        connect_store_links(self.w('table'), 1, self.win.show_store_on_map)

    def refresh(self):
        adm = self.win.can_action('catalog.edit')
        for name in ('findStoresButton', 'addButton', 'editButton'):
            self.w(name).setVisible(adm)
        table = self.w('table')
        rows, keys = [], []
        for s in DB['stores']:
            status = badge('активен', 'ok') if s['active'] else badge('отключён', 'off')
            rows.append([s['id'], s['name'], s['addr'], s['district'], s['src'], status])
            keys.append(s['id'])
        table.blockSignals(True)
        fill_table(table, rows, keys)
        mark_store_links(table, 1, keys)
        if self.win.sel_store in keys:
            table.selectRow(keys.index(self.win.sel_store))
        table.blockSignals(False)
        self._sync_buttons()
        filter_table(table, self.w('searchEdit').text())

    def _on_select(self):
        table = self.w('table')
        rows = table.selectionModel().selectedRows()
        if rows:
            self.win.sel_store = row_key(table, rows[0].row())
        self._sync_buttons()

    def _sync_buttons(self):
        has = self.win.sel_store is not None
        self.w('showMapButton').setEnabled(has)
        self.w('editButton').setEnabled(has)

    def open_store_form(self, sid):
        store = next((s for s in DB['stores'] if s['id'] == sid), None) if sid else None
        prefill = None if store else self.win.prefill
        self.win.prefill = None
        dlg = StoreDialog(self.win, store=store, prefill=prefill,
                          districts=[d['name'] for d in DB['districts']])

        def save():
            data = dlg.data()
            district = next((d for d in DB['districts'] if d['name'] == data['district']), None)
            if district is None:
                self.win.toast('Выберите район из списка', 'err')
                return
            gw = self.win.gw
            values = {
                'district_id': district['id'],
                'name': data['name'],
                'address': data['addr'],
                'latitude': data['lat'],
                'longitude': data['lon'],
            }
            if store:
                values['source_id'] = store['source_id']
                values['external_id'] = store['external_id']
                self.win.act(lambda: gw.save_store(values, store['id']), 'Магазин сохранён')
                return

            def create():
                # Магазин из поиска получает источник OpenStreetMap, введённый вручную — источник manual.
                values['source_id'] = (
                    (prefill or {}).get('source_id') or gw.search_source_id()
                ) if prefill else gw.manual_source_id()
                values['external_id'] = (prefill or {}).get('external_id') or None
                gw.save_store(values)
            self.win.act(create, 'Магазин добавлен')
        return self.open_dialog(dlg, save)
