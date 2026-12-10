"""Управление пользователями: смена роли и блокировка. Доступно только администратору."""
from ..data import DB, ROLE_NAMES
from ..dialogs import AccessDialog, ConfirmDialog, PasswordDialog, RoleDialog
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
                    button('Доступ', lambda i=i: self.open_access_form(i), 'small'),
                    button('Пароль', lambda i=i: self.open_password_form(i), 'small'),
                    button('Сеансы', lambda i=i: self.confirm_end_sessions(i), 'small'),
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

    def open_access_form(self, i):
        """Имя, IP-сети и разрешённые устройства (SRS 4.1 и 4.2 REC)."""
        u = DB['users'][i]
        gw = self.win.gw
        try:
            settings = gw.user_access(u['id'])
        except Exception as error:  # ошибка API показывается в окне ошибок
            self.win.report_error(error)
            return None
        dlg = AccessDialog(self.win, settings)

        def save():
            data = dlg.data()
            self.win.act(lambda: gw.save_user_access(u['id'], data['ip_rules'], data['device_rules'],
                                                     data['full_name']),
                         'Доступ пользователя сохранён')
        return self.open_dialog(dlg, save)

    def open_password_form(self, i):
        u = DB['users'][i]
        dlg = PasswordDialog(self.win, u['login'])
        gw = self.win.gw

        def save():
            password = dlg.data()
            self.win.act(lambda: gw.reset_user_password(u['id'], password), 'Пароль сброшен, сеансы завершены')
        return self.open_dialog(dlg, save)

    def confirm_end_sessions(self, i):
        u = DB['users'][i]
        dlg = ConfirmDialog(self.win, 'Завершить все сеансы?',
                            f'Пользователь {u["login"]} будет выведен из приложения на всех компьютерах '
                            'и сможет войти снова.', 'Завершить сеансы', danger=True)
        gw = self.win.gw
        return self.open_dialog(dlg, lambda: self.win.act(lambda: gw.end_user_sessions(u['id']),
                                                          'Сеансы пользователя завершены'))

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
