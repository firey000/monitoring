from __future__ import annotations

import sys

from PySide6.QtWidgets import QApplication, QMessageBox

from .api_client import ApiClient, RemoteRepository
from .config import api_base_url
from .ui.login import LoginDialog
from .ui.main_window import MainWindow


class Application:
    def __init__(self, application: QApplication, api_client: ApiClient):
        self.application = application
        self.api_client = api_client
        self.repository = RemoteRepository(api_client)
        self.login_dialog: LoginDialog | None = None
        self.main_window: MainWindow | None = None
        self.active_user = None

    def show_login(self) -> None:
        self.login_dialog = LoginDialog(self.api_client)
        if self.login_dialog.exec() != LoginDialog.DialogCode.Accepted:
            self.application.quit()
            return
        user = self.login_dialog.user
        if user is None:
            self.application.quit()
            return

        self.active_user = user
        self.main_window = MainWindow(self.repository, user)
        self.main_window.logout_requested.connect(self.logout)
        self.main_window.shutdown_requested.connect(self.shutdown)
        self.main_window.show()

    def shutdown(self) -> None:
        if self.active_user is not None:
            try:
                self.api_client.logout()
            except Exception:
                pass
        self.application.quit()

    def logout(self) -> None:
        if self.main_window is not None:
            self.main_window.logging_out = True
            self.main_window.close()
            self.main_window = None
        if self.active_user is not None:
            try:
                self.api_client.logout()
            except Exception:
                pass
        self.active_user = None
        self.login_dialog = None
        self.show_login()


def main() -> int:
    application = QApplication(sys.argv)
    application.setApplicationName("Мониторинг цен Коми")
    application.setOrganizationName("Учебный проект")
    application.setQuitOnLastWindowClosed(False)

    try:
        api_client = ApiClient(api_base_url())
        api_client.check_connection()
    except Exception as error:
        QMessageBox.critical(
            None,
            "Не удалось запустить приложение",
            f"{error}\n\nПроверьте файл .env и запущенный API-сервер.",
        )
        return 1

    controller = Application(application, api_client)
    controller.show_login()
    return application.exec()


if __name__ == "__main__":
    raise SystemExit(main())