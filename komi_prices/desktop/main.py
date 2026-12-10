#!/usr/bin/env python3
"""Настольное приложение «Мониторинг цен Коми»: главное окно и точка входа.

Главное окно (MainWindow) держит меню слева и QStackedWidget справа. Каждая страница —
отдельный виджет, созданный из своего .ui-файла в папке ui/. Меню строится только из
разделов, доступных роли: недоступные разделы не выводятся и нигде не упоминаются.
Все данные приходят из собственного HTTP API через шлюз; прямого доступа к БД нет.

Запуск: python -m komi_prices   (или python -m komi_prices.desktop.main)
"""
from __future__ import annotations

import sys

from PySide6.QtCore import QSettings, QTimer, Qt
from PySide6.QtGui import QColor, QKeySequence, QShortcut
from PySide6.QtWidgets import (
    QApplication, QHBoxLayout, QLabel, QLineEdit, QListWidget, QListWidgetItem, QMainWindow,
    QPushButton, QStackedWidget, QVBoxLayout, QWidget,
)

from ..api_client import ApiClient, ApiClientError
from .error_dialog import show_error
from ..models import StoreSearchError
from .data import ROLE_NAMES, load
from .gateway import Gateway
from .pages.admin_page import AdminPage
from .pages.audit_page import AuditPage
from .pages.cache_page import CachePage
from .pages.roles_page import RolesPage
from .sync_dialogs import NotificationsDialog, OfflineDialog
from .hotkeys_dialog import HotkeysDialog
from .pages.logs_page import LogsPage
from .pages.compare_page import ComparePage
from .pages.dashboard_page import DashboardPage
from .pages.districts_page import DistrictsPage
from .pages.export_page import ExportPage
from .pages.forbidden_page import ForbiddenPage
from .pages.import_page import ImportPage
from .pages.login_page import LoginPage
from .pages.map_page import MapPage
from .pages.prices_page import PricesPage
from .pages.products_page import ProductsPage
from .pages.reports_page import ReportsPage
from .pages.store_search_page import StoreSearchPage
from .pages.stores_page import StoresPage
from .pages.trash_page import TrashPage

# Доступ к разделам задаётся правами role_permission (SRS 1.2): право section.<раздел>.
# Для раздела «Роли и права» используется право roles.manage.
SECTION_PERMISSION = {'roles': 'roles.manage'}

# Пункты меню. store_search открывается из раздела «Магазины», в меню не выводится.
MENU = [
    ('Главная', [('dashboard', 'Дашборд')]),
    ('Справочники', [('products', 'Товары'), ('stores', 'Магазины'), ('districts', 'Районы'), ('trash', 'Корзина')]),
    ('Наблюдения', [('prices', 'История цен'), ('import', 'Импорт CSV'), ('export', 'Экспорт CSV')]),
    ('Анализ', [('compare', 'Сравнение цен'), ('map', 'Карта магазинов'), ('reports', 'Отчёты')]),
    ('Администрирование', [('admin', 'Пользователи'), ('roles', 'Роли и права'), ('audit', 'Журнал аудита'), ('logs', 'Журнал работы'), ('cache', 'Кеш API')]),
]


# Действия и сочетания по умолчанию (пункт 3.5 SRS). Сохранённые в QSettings значения их переопределяют.
HOTKEY_ACTIONS = (
    ('search', 'Поиск на открытой странице', 'Ctrl+F'),
    ('import', 'Открыть импорт CSV', 'Ctrl+I'),
    ('export', 'Открыть экспорт CSV', 'Ctrl+E'),
    ('save', 'Сохранить открытую форму', 'Ctrl+S'),
    ('refresh', 'Обновить страницу', 'F5'),
    ('sync', 'Синхронизировать: перечитать данные страницы', 'Ctrl+R'),
    ('cache', 'Очистить устаревший кеш API (администратор)', 'Ctrl+K'),
)


STYLE = """
QWidget { font-family: 'Segoe UI', 'Arial', 'DejaVu Sans'; font-size: 13px; color: #1f2933; }
#central { background: #eef1f5; }
#topbar { background: #1f3b63; }
#topbar QLabel { color: #ffffff; }
#title { font-size: 15px; font-weight: 600; }
#topbar QPushButton { background: transparent; color: #ffffff; border: 1px solid #4b6a95; }
QListWidget#sidebar { background: #263a57; color: #dbe4f0; border: none; outline: none; }
QListWidget#sidebar::item { padding: 8px 16px; }
QListWidget#sidebar::item:hover { background: #31496b; }
QListWidget#sidebar::item:selected { background: #31496b; color: #ffffff; }
#muted { color: #6b7785; }
#bold { font-weight: 700; font-size: 14px; }
#hint { color: #6b7785; font-size: 12px; }
#err { background: #fde2e2; color: #a12a2a; padding: 8px 10px; border-radius: 4px; }
QPushButton { background: #ffffff; border: 1px solid #b8c2cc; border-radius: 4px; padding: 6px 14px; }
QPushButton:hover { background: #f3f6f9; }
QPushButton:disabled { color: #9aa5b1; background: #f3f6f9; }
QPushButton#primary { background: #1f6feb; border-color: #1f6feb; color: #ffffff; }
QPushButton#primary:hover { background: #1859c4; }
QPushButton#primary:disabled { background: #9fbff5; border-color: #9fbff5; color: #ffffff; }
QPushButton#danger { background: #d64545; border-color: #d64545; color: #ffffff; }
QPushButton#link { border: none; color: #1f6feb; background: transparent; padding: 0; }
QPushButton#small { padding: 3px 9px; font-size: 12px; }
QLineEdit, QComboBox, QDateEdit { background: #ffffff; border: 1px solid #b8c2cc; border-radius: 4px; padding: 5px 8px; min-height: 20px; }
QTableWidget { background: #ffffff; gridline-color: #e5eaf0; alternate-background-color: #f8fafc; }
QHeaderView::section { background: #f4f6f9; border: none; border-bottom: 1px solid #e5eaf0; padding: 6px; font-weight: 600; }
QLabel#toast { color: #ffffff; padding: 10px 14px; border-radius: 5px; }
QLabel#toast[kind="ok"] { background: #2e8b57; }
QLabel#toast[kind="err"] { background: #c53a3a; }
QLabel#toast[kind="info"] { background: #2f6fb0; }
"""

PAGE_CLASSES = {
    'dashboard': DashboardPage, 'products': ProductsPage, 'stores': StoresPage,
    'store_search': StoreSearchPage, 'districts': DistrictsPage, 'prices': PricesPage,
    'import': ImportPage, 'export': ExportPage, 'compare': ComparePage, 'reports': ReportsPage,
    'map': MapPage, 'admin': AdminPage, 'audit': AuditPage, 'logs': LogsPage, 'trash': TrashPage,
    'cache': CachePage, 'roles': RolesPage,
}


class MainWindow(QMainWindow):
    """Главное окно: верхняя панель, меню по роли и стек страниц."""

    def __init__(self, client: ApiClient):
        super().__init__()
        self.client = client
        self.gw: Gateway | None = None
        self.setWindowTitle('Мониторинг цен Коми')
        self._tray = None           # значок в трее для системных уведомлений ОС (пункт 1.11 SRS)
        self._os_notifier = self._show_os_message   # подменяется в тестах
        self.resize(1280, 800)
        self._restore_geometry()    # размер и положение окна (пункт 3.1 SRS)
        self.setMinimumSize(1024, 768)

        # Состояние сеанса (общее для страниц)
        self.user = None            # логин
        self.role = None
        self.screen = None          # ключ текущей страницы
        self.history = []
        self.forward_stack = []     # страницы для кнопки «Вперёд» (пункт 3.2 SRS)
        self.sel_store = None       # выбранный магазин (таблица и карта)
        self.cmp = None             # результат сравнения цен
        self.cmp_params = None      # параметры сравнения, восстановленные из отчёта
        self.prefill = None         # данные из поиска магазинов для формы магазина
        self.search_results = []
        self.import_step = 1
        self.import_file = None
        self.drag_mode = False
        self.map_district = ''
        self.active_dialog = None

        self.pages = {}             # ключ → страница
        self.session_keys = []      # страницы текущего сеанса (создаются по роли)

        central = QWidget()
        central.setObjectName('central')
        self.setCentralWidget(central)
        root = QVBoxLayout(central)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)

        self.topbar = QWidget()
        self.topbar.setObjectName('topbar')
        tl = QHBoxLayout(self.topbar)
        tl.setContentsMargins(14, 6, 14, 6)
        title = QLabel('Мониторинг цен Коми')
        title.setObjectName('title')
        self.back_btn = QPushButton('◀ Назад')
        self.back_btn.setToolTip('Вернуться к предыдущей странице')
        self.back_btn.clicked.connect(lambda *_: self.back())
        self.fwd_btn = QPushButton('Вперёд ▶')
        self.fwd_btn.setToolTip('Перейти вперёд по истории')
        self.fwd_btn.clicked.connect(lambda *_: self.forward())
        tl.addWidget(self.back_btn)
        tl.addWidget(self.fwd_btn)
        self.top_user = QLabel()
        self.sync_btn = QPushButton('Связь: онлайн')
        self.sync_btn.setToolTip('Офлайн-режим: очередь изменений и синхронизация')
        self.sync_btn.clicked.connect(lambda *_: self.open_offline_dialog())
        notes_btn = QPushButton('Уведомления')
        notes_btn.clicked.connect(lambda *_: self.open_notifications())
        keys_btn = QPushButton('Клавиши')
        keys_btn.clicked.connect(lambda *_: self.open_hotkey_settings())
        twofa = QPushButton('2FA')
        twofa.setToolTip('Двухфакторная защита входа')
        twofa.clicked.connect(lambda *_: self.open_totp())
        logout = QPushButton('Выйти')
        logout.clicked.connect(lambda *_: self.logout())
        self._top_title = title  # на узком окне скрывается, заголовок окна остаётся
        self.top_user.setMinimumWidth(self.top_user.sizeHint().width())
        tl.addWidget(title)
        tl.addStretch()
        tl.addWidget(self.top_user)
        tl.addWidget(self.sync_btn)
        tl.addWidget(notes_btn)
        tl.addWidget(keys_btn)
        tl.addWidget(twofa)
        tl.addWidget(logout)
        root.addWidget(self.topbar)

        body = QHBoxLayout()
        body.setSpacing(0)
        self.sidebar = QListWidget()
        self.sidebar.setObjectName('sidebar')
        self.sidebar.setFixedWidth(210)
        self.sidebar.itemClicked.connect(self.on_sidebar_click)
        self.stack = QStackedWidget()
        body.addWidget(self.sidebar)
        body.addWidget(self.stack, 1)
        root.addLayout(body, 1)

        self.toast_lbl = QLabel(central)
        self.toast_lbl.setObjectName('toast')
        self.toast_lbl.setWordWrap(True)
        self.toast_lbl.hide()
        self.toast_timer = QTimer(self)
        self.toast_timer.setSingleShot(True)
        self.toast_timer.timeout.connect(self.toast_lbl.hide)
        self.sync_timer = QTimer(self)
        self.sync_timer.timeout.connect(lambda: self.background_sync())
        self.sync_timer.start(20000)

        self.setup_hotkeys()

        # Служебные страницы, доступные без входа
        for key, cls in (('login', LoginPage), ('forbidden', ForbiddenPage)):
            self.pages[key] = cls(self)
            self.stack.addWidget(self.pages[key])
        self.show_login()

    # ---- сеанс ----------------------------------------------------------------------------------

    def can(self, key):
        """Раздел доступен, если у сеанса есть право section.<раздел> (SRS 1.2)."""
        perm = SECTION_PERMISSION.get(key, f'section.{key}')
        return bool(getattr(self, 'gw', None)) and perm in self.gw.permissions

    def can_action(self, permission):
        """Действие разрешено, если право есть у сеанса (кнопки и операции)."""
        return bool(getattr(self, 'gw', None)) and permission in self.gw.permissions

    def sign_in(self, gw: Gateway):
        self.gw = gw
        self.user = gw.login
        self.apply_hotkeys()  # клавиши этого логина
        self.role = gw.role
        self.history = []
        self.forward_stack = []
        self._build_session_pages()
        self.topbar.show()
        self.sidebar.show()
        self.top_user.setText(f'{self.user} · {ROLE_NAMES[self.role]}')
        self.reload()
        self._update_sync_label()
        self.toast(f'Вход выполнен: {self.user}', 'ok')
        self.go('dashboard', replace=True)

    def open_totp(self):
        if self.gw is None:
            return
        from .totp_dialog import TotpDialog
        TotpDialog(self, self.gw).exec()

    def logout(self):
        if self.gw is not None:
            self.gw.logout()
        self.show_login()
        self.toast('Вы вышли из системы', 'info')

    def show_login(self):
        self.gw = None
        self.user = None
        self.role = None
        self.screen = None
        self.history = []
        self.forward_stack = []
        self.active_dialog = None
        self.sel_store = None
        self.cmp = None
        self.topbar.hide()
        self.sidebar.hide()
        self._drop_session_pages()
        self.stack.setCurrentWidget(self.pages['login'])
        self.pages['login'].refresh()

    def _drop_session_pages(self):
        for key in self.session_keys:
            page = self.pages.pop(key)
            self.stack.removeWidget(page)
            page.deleteLater()
        self.session_keys = []

    def _build_session_pages(self):
        """Создаёт только страницы, доступные роли. Остальные разделы не существуют в сеансе."""
        self._drop_session_pages()
        for key, cls in PAGE_CLASSES.items():
            if self.can(key):
                self.pages[key] = cls(self)
                self.stack.addWidget(self.pages[key])
                self.session_keys.append(key)

    # ---- данные ---------------------------------------------------------------------------------

    def reload(self):
        """Перечитывает справочники с сервера и обновляет открытую страницу."""
        if self.gw is None:
            return
        load(self.gw, self.role)
        if self.screen in self.pages:
            self.pages[self.screen].refresh()

    def act(self, fn, ok: str | None = None) -> bool:
        """Выполняет изменение через API. Ошибка сервера показывается текстом из ответа."""
        try:
            fn()
        except (ApiClientError, StoreSearchError) as error:
            self.report_error(error, retry=fn)
            return False
        if getattr(self.gw, 'last_queued', False):
            self.toast('Сохранено в очередь: отправится при появлении связи с сервером.', 'sync')
        elif ok:
            self.toast(ok, 'ok')
        self._update_sync_label()
        self.reload()
        return True

    # ---- навигация ------------------------------------------------------------------------------

    def go(self, key, replace=False):
        if not self.user:
            self.show_login()
            return
        if key not in self.session_keys:
            key = 'forbidden'       # раздел недоступен роли или не существует
        if not replace and self.screen and self.screen != key:
            self.history.append(self.screen)
            self.forward_stack.clear()
        self.show_page(key)

    def show_store_on_map(self, sid):
        """Переход на карту с выбранным магазином (из таблиц по клику на название магазина)."""
        self.sel_store = sid
        self.map_district = ''          # все районы, чтобы метка магазина была видна
        self.go('map')

    def back(self):
        if not self.history:
            self.go('dashboard', replace=True)
            return
        if self.screen:
            self.forward_stack.append(self.screen)
        self.show_page(self.history.pop())

    def forward(self):
        if not self.forward_stack:
            return
        if self.screen:
            self.history.append(self.screen)
        self.show_page(self.forward_stack.pop())

    def show_page(self, key):
        self.screen = key
        page = self.pages[key]
        self.stack.setCurrentWidget(page)
        page.refresh()
        self.refresh_sidebar()
        self._update_nav()

    def _update_nav(self):
        if hasattr(self, 'back_btn'):
            self.back_btn.setEnabled(bool(self.history) and self.user is not None)
            self.fwd_btn.setEnabled(bool(self.forward_stack) and self.user is not None)

    def on_sidebar_click(self, item):
        key = item.data(Qt.ItemDataRole.UserRole)
        if key:
            self.go(key)

    def refresh_sidebar(self):
        """Меню строится только из разделов роли. Пустые группы не выводятся."""
        self.sidebar.blockSignals(True)
        self.sidebar.clear()
        for group, items in MENU:
            visible = [(key, label) for key, label in items if self.can(key)]
            if not visible:
                continue
            head = QListWidgetItem(group.upper())
            head.setFlags(Qt.ItemFlag.NoItemFlags)
            head.setForeground(QColor('#8ea3c2'))
            self.sidebar.addItem(head)
            for key, label in visible:
                it = QListWidgetItem(label)
                it.setData(Qt.ItemDataRole.UserRole, key)
                self.sidebar.addItem(it)
                if key == self.screen:
                    self.sidebar.setCurrentItem(it)
        self.sidebar.blockSignals(False)

    # ---- уведомления и вспомогательное -------------------------------------------------------

    def report_error(self, error, retry=None):
        """Ошибка действия: проверка полей (422) остаётся уведомлением, остальное — диалог с подсказкой."""
        if isinstance(error, ApiClientError) and error.status_code == 422:
            self.toast(str(error), 'err')
            return
        self.notify('err', str(error))
        show_error(self, error, retry)

    def notify(self, kind, msg):
        """Журнал уведомлений (пункт 1.11 SRS): запись сохраняется всегда."""
        if getattr(self, 'gw', None) is not None:
            self.gw.offline.notify(kind, str(msg))

    def toast(self, msg, kind='info'):
        self.notify(kind, msg)
        self.os_notify(kind, msg)
        if not self._settings().value(f'notify/toast_{kind}', True, type=bool):
            return
        self.toast_lbl.setText(msg)
        self.toast_lbl.setProperty('kind', kind)
        self.toast_lbl.style().unpolish(self.toast_lbl)
        self.toast_lbl.style().polish(self.toast_lbl)
        self.toast_lbl.setMaximumWidth(520)
        self.toast_lbl.adjustSize()
        self._place_toast()
        self.toast_lbl.show()
        self.toast_lbl.raise_()
        self.toast_timer.start(5000)

    def os_notify(self, kind, msg):
        """Системное уведомление ОС (пункт 1.11 SRS). Включается отдельно для каждого типа; по умолчанию выключено."""
        if not self._settings().value(f'notify/os_{kind}', False, type=bool):
            return False
        return bool(self._os_notifier(kind, str(msg)))

    def _show_os_message(self, kind, msg):
        from PySide6.QtWidgets import QSystemTrayIcon
        if not QSystemTrayIcon.isSystemTrayAvailable():
            return False
        if self._tray is None:
            self._tray = QSystemTrayIcon(self.windowIcon(), self)
            self._tray.show()
        icon = (QSystemTrayIcon.MessageIcon.Warning if kind == 'err'
                else QSystemTrayIcon.MessageIcon.Information)
        self._tray.showMessage('Мониторинг цен Коми', msg, icon, 5000)
        return True

    def _restore_geometry(self):
        """Восстанавливает размер и положение окна; если монитора с окном больше нет, окно переносится на основной."""
        from PySide6.QtGui import QGuiApplication
        from PySide6.QtCore import QPoint
        saved = self._settings().value('window/geometry')
        if not saved or not self.restoreGeometry(saved):
            return
        if QGuiApplication.screenAt(self.frameGeometry().center()) is None:
            area = QGuiApplication.primaryScreen().availableGeometry()
            self.resize(min(1280, area.width()), min(800, area.height()))
            self.move(area.topLeft() + QPoint(40, 40))

    def closeEvent(self, event):
        self._settings().setValue('window/geometry', self.saveGeometry())
        super().closeEvent(event)

    def _place_toast(self):
        c = self.centralWidget()
        self.toast_lbl.move(c.width() - self.toast_lbl.width() - 16,
                            c.height() - self.toast_lbl.height() - 16)

    def resizeEvent(self, e):
        super().resizeEvent(e)
        if hasattr(self, '_top_title'):
            self._top_title.setVisible(self.width() >= 1180)  # на узком окне заголовок скрыт
        if self.toast_lbl.isVisible():
            self._place_toast()

    # ---- горячие клавиши (таблица в docs/hotkeys.md) ----------------------------------------

    def hotkey_open(self, key):
        """Ctrl+I и Ctrl+E: открыть раздел, если он есть в меню роли."""
        if self.user and key in self.session_keys and self.screen != 'login':
            self.go(key)

    def hotkey_save(self):
        """Ctrl+S: подтвердить открытую форму (сохранить). Без открытой формы — подсказка."""
        dlg = getattr(self, 'active_dialog', None)
        if dlg is not None and dlg.isVisible():
            dlg.accept()
        else:
            self.toast('Сохранять нечего: откройте форму, например «Ввести цену».', 'info')

    def hotkey_refresh(self):
        """F5: обновить данные текущей страницы."""
        if self.user and self.screen in self.pages and self.screen != 'login':
            self.show_page(self.screen)

    # ---- настраиваемые горячие клавиши и действия сочетаний (пункт 3.5 SRS) ----------------

    def setup_hotkeys(self):
        handlers = {
            'search': self.focus_search,
            'import': lambda: self.hotkey_open('import'),
            'export': lambda: self.hotkey_open('export'),
            'save': self.hotkey_save,
            'refresh': self.hotkey_refresh,
            'sync': self.hotkey_sync,
            'cache': self.hotkey_cache_purge,
        }
        self.shortcuts = {
            key: QShortcut(QKeySequence(), self, activated=handler) for key, handler in handlers.items()
        }
        QShortcut(QKeySequence('Ctrl+,'), self, activated=self.open_hotkey_settings)
        self.apply_hotkeys()

    @staticmethod
    def _settings() -> QSettings:
        return QSettings('KomiPriceMonitor', 'MonitoringDesktop')

    def _hotkey_prefix(self) -> str:
        # горячие клавиши личные для каждого логина на этом компьютере
        return f'hotkeys/{self.user or "_"}/'

    def hotkey_bindings(self) -> dict[str, str]:
        settings = self._settings()
        result = {}
        for key, _label, default in HOTKEY_ACTIONS:
            value = settings.value(self._hotkey_prefix() + key, None)
            result[key] = default if value is None else str(value)
        return result

    def apply_hotkeys(self):
        for key, sequence in self.hotkey_bindings().items():
            self.shortcuts[key].setKey(QKeySequence(sequence))

    def open_hotkey_settings(self):
        if not self.user or self.screen == 'login':
            return
        defaults = {key: default for key, _label, default in HOTKEY_ACTIONS}
        dlg = HotkeysDialog(self, HOTKEY_ACTIONS, self.hotkey_bindings(), defaults)
        self._hotkey_dialog = dlg
        dlg.accepted.connect(lambda: self.save_hotkeys(dlg.values()))
        dlg.open()

    def save_hotkeys(self, values):
        settings = self._settings()
        for key, sequence in values.items():
            settings.setValue(self._hotkey_prefix() + key, sequence)
        self.apply_hotkeys()
        self.toast('Горячие клавиши сохранены', 'ok')

    # ---- офлайн-режим и синхронизация (пункт 1.9 SRS) -----------------------------------

    def background_sync(self, force: bool = False):
        """Отправляет очередь, если она не пуста или связи нет (раз в 20 с). force — отправить сейчас."""
        if not self.user or getattr(self, 'gw', None) is None:
            return
        if force or self.gw.offline.active() or not self.gw.online:
            self.after_sync(self.gw.sync())
        else:
            self._update_sync_label()

    def after_sync(self, result):
        if not result.get('offline') and (result['sent'] or result['conflicts'] or result['errors']):
            text = (f"Синхронизация: отправлено {result['sent']}, конфликтов {result['conflicts']}, "
                    f"ошибок {result['errors']}.")
            self.toast(text, 'err' if result['errors'] else 'sync')
            if result['sent']:
                self.reload()
        self._update_sync_label()

    def _update_sync_label(self):
        if getattr(self, 'gw', None) is None:
            return
        counts = self.gw.offline.counts()
        if counts['conflict']:
            text = f"Конфликты: {counts['conflict']}"
        elif not self.gw.online:
            text = f"Офлайн, в очереди: {counts['pending'] + counts['error']}"
        elif counts['pending'] or counts['error']:
            text = f"В очереди: {counts['pending'] + counts['error']}"
        else:
            text = 'Связь: онлайн'
        self.sync_btn.setText(text)

    def open_offline_dialog(self):
        if not self.user or getattr(self, 'gw', None) is None:
            return
        dlg = OfflineDialog(self, self.gw)
        dlg.exec()
        self._update_sync_label()

    def open_notifications(self):
        if not self.user or getattr(self, 'gw', None) is None:
            return
        dlg = NotificationsDialog(self, self.gw.offline, self._settings())
        dlg.exec()

    def hotkey_sync(self):
        """Ctrl+R: перечитать данные открытой страницы с сервера."""
        if not self.user or self.screen == 'login':
            return
        self.background_sync(force=True)
        page = self.pages.get(self.screen)
        if page is not None:
            page.refresh()
        self.toast('Данные страницы перечитаны с сервера', 'ok')

    def hotkey_cache_purge(self):
        """Ctrl+K: удалить устаревшие записи кеша API (только администратор)."""
        if not self.user or not self.can('cache'):
            return
        try:
            deleted = self.gw.cache_purge_expired()
        except (ApiClientError, StoreSearchError) as error:
            self.report_error(error)
            return
        self.toast(f'Удалено устаревших записей кеша: {deleted}', 'ok')

    def focus_search(self):
        if self.stack.currentWidget() is None:
            return
        field = self.stack.currentWidget().findChild(QLineEdit)
        if field:
            field.setFocus()


def main():
    # Дробное масштабирование (125%, 150%) без искажения размеров (пункт 3.1 SRS)
    QApplication.setHighDpiScaleFactorRoundingPolicy(Qt.HighDpiScaleFactorRoundingPolicy.PassThrough)
    app = QApplication(sys.argv)
    app.setStyleSheet(STYLE)
    client = ApiClient()
    win = MainWindow(client)
    win.show()
    sys.exit(app.exec())


if __name__ == '__main__':
    main()
