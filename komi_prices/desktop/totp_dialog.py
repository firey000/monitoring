"""Двухфакторная защита (TOTP): создание ключа, QR-код для приложения-аутентификатора, включение и отключение."""
from PySide6.QtCore import Qt
from PySide6.QtGui import QImage, QPainter, QPixmap
from PySide6.QtWidgets import (
    QDialog, QHBoxLayout, QLabel, QLineEdit, QMessageBox, QPushButton, QVBoxLayout,
)

from ..api_client import ApiClientError

QR_SCALE = 6     # размер одного модуля QR в пикселях
QR_BORDER = 4    # белая рамка вокруг QR в модулях (рекомендация стандарта)


def qr_pixmap(text: str) -> QPixmap:
    """QR-код для адреса otpauth:// рисуется в QImage (библиотека qrcode, без Pillow и сети)."""
    import qrcode

    qr = qrcode.QRCode(border=0, box_size=1)
    qr.add_data(text)
    qr.make(fit=True)
    matrix = qr.get_matrix()
    count = len(matrix)
    side = (count + 2 * QR_BORDER) * QR_SCALE
    image = QImage(side, side, QImage.Format.Format_RGB32)
    image.fill(Qt.GlobalColor.white)
    painter = QPainter(image)
    painter.setPen(Qt.PenStyle.NoPen)
    painter.setBrush(Qt.GlobalColor.black)
    for y, row in enumerate(matrix):
        for x, dark in enumerate(row):
            if dark:
                painter.drawRect((x + QR_BORDER) * QR_SCALE, (y + QR_BORDER) * QR_SCALE, QR_SCALE, QR_SCALE)
    painter.end()
    return QPixmap.fromImage(image)


class TotpDialog(QDialog):
    """Окно «Двухфакторная защита». Работает через API: ключ и проверка кода хранятся на сервере."""

    def __init__(self, parent, gateway):
        super().__init__(parent)
        self.gw = gateway
        self.setWindowTitle('Двухфакторная защита входа')
        self.setMinimumWidth(460)
        self._state = 'none'
        self._awaiting_code = False  # QR показан в этой сессии диалога, ждём код
        layout = QVBoxLayout(self)

        self.infoLabel = QLabel()
        self.infoLabel.setWordWrap(True)
        layout.addWidget(self.infoLabel)

        self.qrLabel = QLabel()
        self.qrLabel.setAlignment(Qt.AlignmentFlag.AlignCenter)
        layout.addWidget(self.qrLabel)

        self.secretEdit = QLineEdit()
        self.secretEdit.setReadOnly(True)
        self.secretEdit.hide()
        layout.addWidget(self.secretEdit)

        self.codeEdit = QLineEdit()
        self.codeEdit.setPlaceholderText('6 цифр из приложения')
        self.codeEdit.setMaxLength(8)
        layout.addWidget(self.codeEdit)

        self.errorLabel = QLabel()
        self.errorLabel.setStyleSheet('color:#a12a2a;')
        self.errorLabel.setWordWrap(True)
        self.errorLabel.hide()
        layout.addWidget(self.errorLabel)

        buttons = QHBoxLayout()
        self.primaryButton = QPushButton()
        self.primaryButton.clicked.connect(lambda *_: self.primary_action())
        self.closeButton = QPushButton('Закрыть')
        self.closeButton.clicked.connect(self.reject)
        buttons.addStretch(1)
        buttons.addWidget(self.primaryButton)
        buttons.addWidget(self.closeButton)
        layout.addLayout(buttons)

        self.refresh()

    # ---- состояние ----------------------------------------------------------------------------

    def _error(self, text: str) -> None:
        self.errorLabel.setText(text)
        self.errorLabel.show()

    def _clear_error(self) -> None:
        self.errorLabel.hide()

    def refresh(self) -> None:
        self._clear_error()
        try:
            status = self.gw.totp_status()
        except ApiClientError as error:
            self._error(str(error))
            return
        self.qrLabel.clear()
        self.secretEdit.hide()
        self.codeEdit.clear()
        self._state = 'enabled' if status.get('enabled') else ('pending' if status.get('pending') else 'none')
        self._awaiting_code = False
        if status.get('enabled'):
            self.infoLabel.setText(
                'Двухфакторная защита включена. При входе нужен код из приложения-аутентификатора.\n'
                'Чтобы отключить, введите текущий код.')
            self.codeEdit.show()
            self.primaryButton.setText('Отключить 2FA')
            self.primaryButton.show()
        elif status.get('pending'):
            self.infoLabel.setText(
                'Ключ создан, но ещё не подтверждён. Нажмите «Создать новый ключ»: '
                'QR-код будет показан заново, и старый ключ перестанет работать.')
            self.primaryButton.setText('Создать новый ключ')
            self.primaryButton.show()
            self.codeEdit.show()
        else:
            self.infoLabel.setText(
                'Включите вход с кодом из приложения-аутентификатора (Google Authenticator, Aegis, '
                'Яндекс Ключ и др.). Сначала создайте ключ и отсканируйте QR-код.')
            self.primaryButton.setText('Создать ключ')
            self.primaryButton.show()
            self.codeEdit.hide()

    def _show_setup(self, secret: str, uri: str) -> None:
        self.qrLabel.setPixmap(qr_pixmap(uri))
        self.secretEdit.setText(secret)
        self.secretEdit.show()
        self.infoLabel.setText(
            'Отсканируйте QR-код в приложении-аутентификаторе. Если сканировать не получается, '
            'введите ключ вручную. Затем введите 6-значный код из приложения и нажмите «Подтвердить».')
        self.primaryButton.setText('Подтвердить и включить')
        self.codeEdit.show()
        self.codeEdit.setFocus()

    # ---- действия -----------------------------------------------------------------------------

    def primary_action(self) -> None:
        self._clear_error()
        try:
            if self._state == 'enabled':
                self._disable()
            elif self._awaiting_code:
                self._confirm()
            else:
                self._create()
        except ApiClientError as error:
            self._error(str(error))
        except Exception as error:  # ошибка QR или библиотеки не должна молча глотаться
            self._error(f'Не удалось показать QR-код: {error}. Проверьте установку пакета qrcode.')

    def _create(self) -> None:
        # Ключ создаётся на сервере, затем строится QR. Если QR не построился, показывается
        # ошибка, и можно снова нажать «Создать ключ» (новый ключ заменит прежний).
        result = self.gw.totp_setup()
        self._show_setup(result['secret'], result['otpauth_uri'])
        self._state = 'pending'
        self._awaiting_code = True

    def _confirm(self) -> None:
        code = self.codeEdit.text().strip()
        if not code:
            self._error('Введите код из приложения.')
            return
        self.gw.totp_confirm(code)
        QMessageBox.information(self, 'Двухфакторная защита', 'Защита включена. Следующий вход потребует код.')
        self.refresh()

    def _disable(self) -> None:
        code = self.codeEdit.text().strip()
        if not code:
            self._error('Введите текущий код из приложения, чтобы отключить защиту.')
            return
        self.gw.totp_disable(code)
        QMessageBox.information(self, 'Двухфакторная защита', 'Защита отключена.')
        self.refresh()
