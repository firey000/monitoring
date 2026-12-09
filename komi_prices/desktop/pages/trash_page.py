"""Корзина: отключённые товары и магазины с восстановлением (мягкое удаление, пункт 1.3 SRS).

Раздел виден при праве section.trash (таблица role_permission, SRS 1.2). Восстановление — тот же вызов,
что и отключение, с active=true, поэтому история цен и связи не теряются.
"""
from ..data import DB
from .base import BasePage, actions, button, fill_table


class TrashPage(BasePage):
    ui_file = 'trash_page.ui'

    def setup(self):
        pass

    def refresh(self):
        rows, keys = [], []
        for p in DB['products']:
            if p['active']:
                continue
            rows.append(['Товар', p['id'], p['name'], p['cat'] or '',
                         actions(button('Восстановить', lambda pid=p['id']: self.restore_product(pid), 'small'))])
            keys.append(('product', p['id']))
        for s in DB['stores']:
            if s['active']:
                continue
            rows.append(['Магазин', s['id'], s['name'], s['district'] or '',
                         actions(button('Восстановить', lambda sid=s['id']: self.restore_store(sid), 'small'))])
            keys.append(('store', s['id']))
        fill_table(self.w('table'), rows, keys)
        self.w('emptyLabel').setVisible(not rows)
        self.w('table').setVisible(bool(rows))

    def restore_product(self, pid):
        gw = self.win.gw
        self.win.act(lambda: gw.set_product_active(pid, True), 'Товар восстановлен')

    def restore_store(self, sid):
        gw = self.win.gw
        self.win.act(lambda: gw.set_store_active(sid, True), 'Магазин восстановлен')
