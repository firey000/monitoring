"""Служебная страница «Доступ запрещён». Открывается только при переходе в обход меню."""
from .base import BasePage


class ForbiddenPage(BasePage):
    ui_file = 'forbidden_page.ui'

    def setup(self):
        self.w('homeButton').clicked.connect(lambda *_: self.win.go('dashboard'))
        self.w('backButton').clicked.connect(lambda *_: self.win.back())
