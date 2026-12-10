"""Справочник районов с количеством магазинов в каждом районе."""
from PySide6.QtWidgets import QPushButton, QTableWidgetItem

from ..data import DB
from ..dialogs import DistrictDialog
from .base import BasePage, actions, badge, button, fill_table


class DistrictsPage(BasePage):
    ui_file = 'districts_page.ui'

    def setup(self):
        # Кнопка «Новый район» над таблицей (SRS 4.3 REC: CRUD из интерфейса)
        self.add_btn = QPushButton('+ Новый район')
        self.add_btn.setObjectName('primary')
        self.add_btn.clicked.connect(lambda *_: self.open_form(None))
        self.ui.layout().insertWidget(2, self.add_btn, 0, self.ui.layout().alignment())

    def refresh(self):
        adm = self.win.can_action('catalog.edit')
        self.add_btn.setVisible(adm)
        table = self.w('table')
        if table.columnCount() < 4:
            table.setColumnCount(4)
            table.setHorizontalHeaderItem(3, QTableWidgetItem('Публикация'))
        rows = []
        for d in DB['districts']:
            published = d.get('published', True)
            count = sum(1 for s in DB['stores'] if s['district'] == d['name'])
            status = badge('опубликован', 'ok') if published else badge('снят', 'off')
            if adm:
                # Изменение и переключение публикации одной кнопкой (SRS 4.3 REC)
                cell = actions(
                    status,
                    button('Изменить', lambda d=d: self.open_form(d), 'small'),
                    button('Снять с публикации' if published else 'Опубликовать',
                           lambda d=d, p=published: self.toggle(d, p), 'small'))
            else:
                cell = status
            rows.append([d['id'], d['name'], count, cell])
        fill_table(table, rows, [d['id'] for d in DB['districts']])

    def open_form(self, district):
        dlg = DistrictDialog(self.win, district)
        gw = self.win.gw
        district_id = district['id'] if district else None

        def save():
            values = dlg.data()
            self.win.act(lambda: gw.save_district(values, district_id),
                         'Район обновлён' if district_id else 'Район добавлен')
        return self.open_dialog(dlg, save)

    def toggle(self, district, published):
        gw = self.win.gw
        msg = 'Район снят с публикации' if published else 'Район опубликован'
        self.win.act(lambda: gw.set_district_published(district['id'], not published), msg)
