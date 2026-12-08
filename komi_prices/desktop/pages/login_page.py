"""Страница входа: проверка логина и пароля через API, регистрация с ролью «Наблюдатель»."""
from ..dialogs import RegisterDialog, mark_invalid, set_hint
from ..gateway import Gateway
from .base import BasePage

TOTP_REQUIRED = 'totp_required'  # код, который отдаёт сервер, когда пароль верен, а кода 2FA нет


class LoginPage(BasePage):
    ui_file = 'login_page.ui'

    def setup(self):
        self.w('loginButton').clicked.connect(lambda *_: self.do_login())
        self.w('passwordEdit').returnPressed.connect(self.do_login)
        self.w('registerButton').clicked.connect(lambda *_: self.open_register())
        self.w('totpEdit').returnPressed.connect(self.do_login)
        self._show_totp(False)

    def _show_totp(self, visible):
        self.w('totpCaption').setVisible(visible)
        self.w('totpEdit').setVisible(visible)
        if visible:
            self.w('totpEdit').setFocus()
        else:
            self.w('totpEdit').clear()

    def refresh(self):
        self.w('usernameEdit').clear()
        self.w('passwordEdit').clear()
        self._show_totp(False)
        self._reset()

    def _reset(self):
        self.w('errorLabel').hide()
        self.w('usernameHint').clear()
        self.w('passwordHint').clear()
        mark_invalid(self.w('usernameEdit'), False)
        mark_invalid(self.w('passwordEdit'), False)

    def _error(self, text):
        self.w('errorLabel').setText(text)
        self.w('errorLabel').show()

    def do_login(self):
        self._reset()
        login = self.w('usernameEdit').text().strip()
        pwd = self.w('passwordEdit').text()
        if not login:
            mark_invalid(self.w('usernameEdit'), True)
            set_hint(self.w('usernameHint'), 'Введите логин')
            return
        if not pwd:
            mark_invalid(self.w('passwordEdit'), True)
            set_hint(self.w('passwordHint'), 'Введите пароль')
            return
        totp_code = self.w('totpEdit').text().strip() if self.w('totpEdit').isVisible() else None
        gw, error = Gateway.login_with(self.win.client, login, pwd, totp_code or None)
        if gw is None:
            if error == TOTP_REQUIRED:
                self._show_totp(True)
                self._error('Для этого аккаунта включена 2FA. Введите код из приложения-аутентификатора.')
                return
            self._error(error or 'Неверный логин или пароль')
            return
        self.win.sign_in(gw)

    def open_register(self):
        dlg = RegisterDialog(self.win)
        return self.open_dialog(dlg, lambda: self._register(dlg))

    def _register(self, dlg):
        data = dlg.data()
        error = Gateway.register_account(self.win.client, data['login'], data['password'])
        if error:
            self.win.toast(error, 'err')
            return
        self.win.toast('Аккаунт создан. Войдите с новым логином', 'ok')
