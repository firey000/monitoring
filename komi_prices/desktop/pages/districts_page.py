"""Справочник районов с количеством магазинов в каждом районе."""
from ..data import DB
from .base import BasePage, fill_table


class DistrictsPage(BasePage):
    ui_file = 'districts_page.ui'

    def refresh(self):
        rows = [[d['id'], d['name'], sum(1 for s in DB['stores'] if s['district'] == d['name'])]
                for d in DB['districts']]
        fill_table(self.w('table'), rows, [d['id'] for d in DB['districts']])
