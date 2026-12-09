"""Диалог ошибки: что случилось, что делать, контакт поддержки и кнопка «Повторить» там, где это безопасно."""
from __future__ import annotations

from typing import Callable

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QDialog, QHBoxLayout, QLabel, QPushButton, QVBoxLayout

from ..api_client import ApiClientError
from ..config import support_contact

# (заголовок, подсказка, можно ли повторить действие)
_BY_STATUS = {
    401: ('Сессия недействительна', 'Войдите в приложение снова.', False),
    403: ('Недостаточно прав',
          'Это действие доступно другой роли. Обратитесь к администратору системы.', False),
    404: ('Запись не найдена',
          'Возможно, её уже удалили. Обновите таблицу клавишей F5.', False),
    409: ('Конфликт данных',
          'Проверьте, не существует ли уже такая запись (например, с тем же логином или названием).', False),
    429: ('Слишком много запросов',
          'Подождите около минуты и повторите действие.', True),
}


def describe_error(error: Exception) -> tuple[str, str, str, bool]:
    """Возвращает (заголовок, текст, подсказка, можно_повторить) для ошибки клиента."""
    if not isinstance(error, ApiClientError):
        return ('Действие не выполнено', str(error),
                'Повторите действие. Если ошибка повторится, сообщите администратору.', True)
    status = error.status_code
    if status is None:
        return ('Нет связи с сервером', str(error),
                'Проверьте, что сервер API запущен, и что в настройках верно указан адрес API_BASE_URL. '
                'Затем нажмите «Повторить».', True)
    if status in _BY_STATUS:
        title, hint, retry = _BY_STATUS[status]
        return (title, str(error), hint, retry)
    if status >= 500:
        return ('Ошибка сервера', str(error),
                'Повторите действие. Если ошибка повторится, сообщите администратору код из сообщения.', True)
    return ('Действие не выполнено', str(error), 'Проверьте введённые данные и попробуйте снова.', False)


def support_text() -> str:
    contact = support_contact()
    if contact:
        return f'Контакт поддержки: {contact}'
    return ('Контакт поддержки не задан. Укажите SUPPORT_CONTACT в файле .env '
            'или обратитесь к администратору системы.')


class ErrorDialog(QDialog):
    def __init__(self, error: Exception, parent=None, retry: Callable[[], object] | None = None):
        super().__init__(parent)
        self.setWindowTitle('Ошибка')
        self.setModal(True)
        self.setMinimumWidth(460)
        title, text, hint, can_retry = describe_error(error)
        self._retry = retry if (retry and can_retry) else None

        head = QLabel(title)
        head.setStyleSheet('font-size: 15pt; font-weight: 600; color: #b42318;')
        message = QLabel(text)
        message.setWordWrap(True)
        advice = QLabel(f'<b>Что делать:</b> {hint}')
        advice.setWordWrap(True)
        support = QLabel(support_text())
        support.setWordWrap(True)
        support.setStyleSheet('color: #6b7785;')

        buttons = QHBoxLayout()
        buttons.addStretch(1)
        if self._retry:
            again = QPushButton('Повторить')
            again.setDefault(True)
            again.clicked.connect(self._do_retry)
            buttons.addWidget(again)
        close = QPushButton('Закрыть')
        close.clicked.connect(self.reject)
        buttons.addWidget(close)

        layout = QVBoxLayout(self)
        for widget in (head, message, advice, support):
            layout.addWidget(widget)
        layout.addLayout(buttons)

    def _do_retry(self) -> None:
        self.accept()
        if self._retry:
            self._retry()


def show_error(parent, error: Exception, retry: Callable[[], object] | None = None) -> None:
    """Показывает диалог ошибки без блокировки цикла событий; окно остаётся модальным и удаляется после закрытия."""
    dialog = ErrorDialog(error, parent, retry)
    dialog.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
    dialog.open()
