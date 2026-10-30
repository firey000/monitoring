from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QDialog,
    QFormLayout,
    QFrame,
    QLabel,
    QLineEdit,
    QPushButton,
    QVBoxLayout,
)

from ..api_client import ApiClient
from ..auth import User
from .styles import APP_STYLE


class RegistrationDialog(QDialog):
    def __init__(self, api_client: ApiClient):
        super().__init__()
        self.api_client = api_client
        self.user: User | None = None
        self.setWindowTitle("Регистрация — Мониторинг цен Коми")
        self.setFixedWidth(440)
        self.setStyleSheet(APP_STYLE)

        outer = QVBoxLayout(self)
        outer.setContentsMargins(28, 28, 28, 26)
        outer.setSpacing(16)

        title = QLabel("Создать аккаунт")
        title.setObjectName("pageTitle")
        outer.addWidget(title)
        note = QLabel(
            "Самостоятельная регистрация создаёт аккаунт с правами наблюдателя. "
            "Администратор может назначить другую роль."
        )
        note.setWordWrap(True)
        note.setObjectName("pageSubtitle")
        outer.addWidget(note)

        surface = QFrame()
        surface.setObjectName("surface")
        form = QFormLayout(surface)
        form.setContentsMargins(20, 20, 20, 20)
        form.setSpacing(13)

        self.full_name_input = QLineEdit()
        self.full_name_input.setMaxLength(150)
        self.full_name_input.setPlaceholderText("Имя для отображения")
        self.login_input = QLineEdit()
        self.login_input.setMaxLength(60)
        self.login_input.setPlaceholderText("Не менее 3 символов")
        self.password_input = QLineEdit()
        self.password_input.setMaxLength(256)
        self.password_input.setEchoMode(QLineEdit.EchoMode.Password)
        self.password_input.setPlaceholderText("Не менее 12 символов")
        self.confirm_input = QLineEdit()
        self.confirm_input.setMaxLength(256)
        self.confirm_input.setEchoMode(QLineEdit.EchoMode.Password)
        self.confirm_input.setPlaceholderText("Повторите пароль")
        self.confirm_input.returnPressed.connect(self._submit)
        form.addRow("Имя", self.full_name_input)
        form.addRow("Логин", self.login_input)
        form.addRow("Пароль", self.password_input)
        form.addRow("Повтор пароля", self.confirm_input)
        outer.addWidget(surface)

        self.error_label = QLabel("")
        self.error_label.setObjectName("errorText")
        self.error_label.setWordWrap(True)
        outer.addWidget(self.error_label)

        actions = QVBoxLayout()
        self.submit_button = QPushButton("Зарегистрироваться")
        self.submit_button.setObjectName("primaryButton")
        self.submit_button.clicked.connect(self._submit)
        cancel = QPushButton("Отмена")
        cancel.clicked.connect(self.reject)
        actions.addWidget(self.submit_button)
        actions.addWidget(cancel)
        outer.addLayout(actions)
        self.full_name_input.setFocus()

    def _submit(self) -> None:
        full_name = self.full_name_input.text().strip()
        login = self.login_input.text().strip()
        password = self.password_input.text()
        if not full_name:
            self.error_label.setText("Укажите имя.")
            return
        if len(login) < 3:
            self.error_label.setText("Логин должен содержать не менее 3 символов.")
            return
        if len(password) < 12:
            self.error_label.setText("Пароль должен содержать не менее 12 символов.")
            return
        if password != self.confirm_input.text():
            self.error_label.setText("Пароли не совпадают.")
            self.confirm_input.clear()
            self.confirm_input.setFocus()
            return

        self.submit_button.setEnabled(False)
        self.error_label.clear()
        user, error = self.api_client.register(login, password, full_name)
        if error or user is None:
            self.error_label.setText(error or "Не удалось создать аккаунт.")
            self.submit_button.setEnabled(True)
            return
        self.user = user
        self.accept()


class LoginDialog(QDialog):
    def __init__(self, api_client: ApiClient):
        super().__init__()
        self.api_client = api_client
        self.user: User | None = None
        self.setWindowTitle("Вход — Мониторинг цен Коми")
        self.setFixedWidth(440)
        self.setStyleSheet(APP_STYLE)

        outer = QVBoxLayout(self)
        outer.setContentsMargins(28, 28, 28, 26)
        outer.setSpacing(16)

        brand = QLabel("Мониторинг цен Коми")
        brand.setObjectName("pageTitle")
        outer.addWidget(brand)

        subtitle = QLabel("Войдите, чтобы работать с ценовыми наблюдениями")
        subtitle.setObjectName("pageSubtitle")
        outer.addWidget(subtitle)

        surface = QFrame()
        surface.setObjectName("surface")
        form = QFormLayout(surface)
        form.setContentsMargins(20, 20, 20, 20)
        form.setSpacing(13)

        self.login_input = QLineEdit()
        self.login_input.setMaxLength(60)
        self.login_input.setPlaceholderText("Например, admin")
        self.login_input.setClearButtonEnabled(True)
        self.password_input = QLineEdit()
        self.password_input.setPlaceholderText("Пароль")
        self.password_input.setEchoMode(QLineEdit.EchoMode.Password)
        self.password_input.returnPressed.connect(self._submit)
        form.addRow("Логин", self.login_input)
        form.addRow("Пароль", self.password_input)
        outer.addWidget(surface)

        self.error_label = QLabel("")
        self.error_label.setObjectName("errorText")
        self.error_label.setWordWrap(True)
        outer.addWidget(self.error_label)

        self.submit_button = QPushButton("Войти")
        self.submit_button.setObjectName("primaryButton")
        self.submit_button.clicked.connect(self._submit)
        outer.addWidget(self.submit_button)

        self.register_button = QPushButton("Зарегистрироваться")
        self.register_button.clicked.connect(self._register)
        outer.addWidget(self.register_button)

        note = QLabel("Новые аккаунты получают права наблюдателя.")
        note.setObjectName("hint")
        note.setAlignment(Qt.AlignmentFlag.AlignCenter)
        outer.addWidget(note)
        self.login_input.setFocus()

    def _register(self) -> None:
        dialog = RegistrationDialog(self.api_client)
        if dialog.exec() == RegistrationDialog.DialogCode.Accepted:
            self.user = dialog.user
            self.accept()

    def _submit(self) -> None:
        self.submit_button.setEnabled(False)
        self.error_label.clear()
        try:
            user, error = self.api_client.authenticate(
                self.login_input.text(), self.password_input.text()
            )
        except Exception:
            self.error_label.setText(
                "Не удалось связаться с API. Проверьте адрес сервера и "
                "обратитесь к администратору."
            )
            self.submit_button.setEnabled(True)
            return

        if error or user is None:
            self.error_label.setText(error or "Не удалось выполнить вход.")
            self.password_input.clear()
            self.password_input.setFocus()
            self.submit_button.setEnabled(True)
            return

        self.user = user
        self.accept()