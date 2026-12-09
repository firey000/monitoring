"""Роли и права (администратор, право roles.manage): матрица «право × роль» из таблицы role_permission (SRS 1.2 REC).

Изменения сохраняются на сервере; сервер не даёт снять управляющие права у администратора.
"""
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QTableWidgetItem

from ...api_client import ApiClientError
from .base import BasePage

ROLE_TITLES = {
    'administrator': 'Администратор', 'operator': 'Оператор',
    'analyst': 'Аналитик', 'viewer': 'Наблюдатель',
}

PERMISSION_TITLES = {
    'section.dashboard': 'Раздел: Дашборд', 'section.products': 'Раздел: Товары',
    'section.stores': 'Раздел: Магазины', 'section.districts': 'Раздел: Районы',
    'section.prices': 'Раздел: История цен', 'section.compare': 'Раздел: Сравнение цен',
    'section.map': 'Раздел: Карта магазинов', 'section.reports': 'Раздел: Отчёты',
    'section.import': 'Раздел: Импорт CSV', 'section.export': 'Раздел: Экспорт CSV',
    'section.admin': 'Раздел: Пользователи и администрирование', 'section.audit': 'Раздел: Журнал аудита',
    'section.logs': 'Раздел: Журнал работы', 'section.cache': 'Раздел: Кеш API',
    'section.store_search': 'Раздел: Поиск магазинов', 'section.trash': 'Раздел: Корзина',
    'catalog.edit': 'Товары, магазины, районы: изменение', 'prices.edit': 'Цены: ввод и изменение',
    'prices.delete': 'Цены: удаление', 'import.run': 'Импорт: запуск и применение',
    'import.mappings': 'Импорт: сохранённые сопоставления', 'export.dataset': 'Экспорт: выгрузка таблиц CSV',
    'store_search.run': 'Поиск магазинов: загрузка из внешних сервисов', 'cache.manage': 'Кеш API: очистка и инвалидация',
    'logs.view': 'Журнал работы и запросы к внешним сервисам', 'audit.view': 'Журнал аудита: просмотр',
    'users.manage': 'Пользователи: роли и активность', 'roles.manage': 'Роли и права: редактирование',
}


class RolesPage(BasePage):
    ui_file = 'roles_page.ui'

    def setup(self):
        self.w('saveRoleButton').clicked.connect(lambda *_: self.save())

    def refresh(self):
        try:
            matrix = self.win.gw.role_permissions()
        except ApiClientError as error:
            self.win.report_error(error)
            return
        self._roles = list(matrix['roles'])
        self._perms = list(matrix['permissions'])
        self._initial = {role: set(matrix['allowed'].get(role, [])) for role in self._roles}
        table = self.w('matrixTable')
        table.clear()
        table.setRowCount(len(self._perms))
        table.setColumnCount(len(self._roles))
        table.setHorizontalHeaderLabels([ROLE_TITLES.get(role, role) for role in self._roles])
        table.setVerticalHeaderLabels([PERMISSION_TITLES.get(perm, perm) for perm in self._perms])
        for col, role in enumerate(self._roles):
            for row, perm in enumerate(self._perms):
                item = QTableWidgetItem()
                item.setFlags(Qt.ItemFlag.ItemIsUserCheckable | Qt.ItemFlag.ItemIsEnabled)
                item.setCheckState(Qt.CheckState.Checked if perm in self._initial[role] else Qt.CheckState.Unchecked)
                table.setItem(row, col, item)
        table.resizeColumnsToContents()
        self.w('noteLabel').setText('')

    def selected(self, col: int) -> set[str]:
        table = self.w('matrixTable')
        return {self._perms[row] for row in range(len(self._perms))
                if table.item(row, col).checkState() == Qt.CheckState.Checked}

    def save(self):
        changed = []
        for col, role in enumerate(self._roles):
            wanted = self.selected(col)
            if wanted != self._initial[role]:
                changed.append((role, sorted(wanted)))
        if not changed:
            self.win.toast('Изменений нет', 'info')
            return
        for role, permissions in changed:
            try:
                self.win.gw.save_role_permissions(role, permissions)
            except ApiClientError as error:
                self.win.report_error(error)
                self.refresh()
                return
        self.win.toast('Права сохранены. Пользователям нужно войти заново, чтобы изменения вступили в силу.', 'ok')
        self.refresh()
