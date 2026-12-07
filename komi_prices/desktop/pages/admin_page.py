"""Управление пользователями: смена роли и блокировка. Доступно только администратору."""
from ..data import DB, ROLE_NAMES
from ..dialogs import ConfirmDialog, RoleDialog
from .base import BasePage, actions, badge, button, fill_table, muted


class AdminPage(BasePage):
    ui_file = 'admin_page.ui'

    def refresh(self):
        rows = []
        for i, u in enumerate(DB['users']):
            if u['login'] == self.win.user:
                cell = muted('это вы')
            else:
                blocking = u['status'] == 'активен'
                cell = actions(
                    button('Роль', lambda i=i: self.open_role_form(i), 'small'),
                    button('Заблокировать' if blocking else 'Разблокировать',
                           lambda i=i: self.confirm_block(i), 'small'))
            status = badge('активен', 'ok') if u['status'] == 'активен' else badge('заблокирован', 'off')
            rows.append([u['login'], badge(ROLE_NAMES[u['role']], 'role'), status, cell])
        fill_table(self.w('usersTable'), rows)

    def open_role_form(self, i):
        u = DB['users'][i]
        dlg = RoleDialog(self.win, u)
        gw = self.win.gw

        def save():
            role = dlg.data()['role']
            if role == u['role']:
                return
            self.win.act(lambda: gw.set_user_role(u['id'], role), 'Роль изменена')
        return self.open_dialog(dlg, save)

    def confirm_block(self, i):
        u = DB['users'][i]
        blocking = u['status'] == 'активен'
        dlg = ConfirmDialog(self.win, ('Заблокировать' if blocking else 'Разблокировать') + ' пользователя?',
                            f'Логин: {u["login"]}',
                            'Заблокировать' if blocking else 'Разблокировать', danger=blocking)
        gw = self.win.gw

        def do():
            self.win.act(lambda: gw.set_user_active(u['id'], not blocking),
                         'Пользователь заблокирован' if blocking else 'Пользователь разблокирован')
        return self.open_dialog(dlg, do)
