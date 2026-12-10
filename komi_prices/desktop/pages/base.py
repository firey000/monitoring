"""Базовый класс страницы: загружает .ui-файл из папки ui/ и даёт общие функции для таблиц, кнопок и бейджей."""
import csv
import os

from PySide6.QtCore import QFile, Qt
from PySide6.QtGui import QColor
from PySide6.QtUiTools import QUiLoader
from PySide6.QtWidgets import (
    QBoxLayout, QFileDialog, QHBoxLayout, QHeaderView, QLabel, QPushButton, QTableWidget,
    QTableWidgetItem, QVBoxLayout, QWidget,
)

from ...paths import resource_root

UI_DIR = os.path.join(str(resource_root()), 'komi_prices', 'desktop', 'ui')

BADGES = {
    'ok': 'background:#d8f3e1; color:#17693a; border-radius:9px; padding:2px 8px;',
    'off': 'background:#fde2e2; color:#a12a2a; border-radius:9px; padding:2px 8px;',
    'role': 'background:#e4ecfb; color:#1d4ea8; border-radius:9px; padding:2px 8px;',
}


class BasePage(QWidget):
    """Страница-обёртка: грузит ui_file и даёт доступ к виджетам по objectName."""

    ui_file = ''
    export_selected = False  # True: над таблицей появляется «Экспорт выделенных строк» (пункт 3.6)

    def __init__(self, win):
        super().__init__()
        self.win = win
        qf = QFile(os.path.join(UI_DIR, self.ui_file))
        if not qf.open(QFile.OpenModeFlag.ReadOnly):
            raise FileNotFoundError(qf.fileName())
        self.ui = QUiLoader().load(qf, self)
        qf.close()
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.addWidget(self.ui)
        if self.ui.layout() is not None:
            self.ui.layout().setContentsMargins(16, 12, 16, 12)
        for table in self.ui.findChildren(QTableWidget):
            header = table.horizontalHeader()
            header.setSectionResizeMode(QHeaderView.ResizeMode.Stretch)
            header.setSectionsMovable(True)  # порядок колонок меняется перетаскиванием
        if self.export_selected:
            self._add_export_selected_button()
        self.setup()
        fit_buttons(self)

    def _add_export_selected_button(self):
        table = self.ui.findChild(QTableWidget, 'table')
        if table is None:
            return
        button_ = QPushButton('Экспорт выделенных строк')
        button_.setObjectName('exportSelectedButton')
        stem = self.ui_file.replace('_page.ui', '') or 'выделенные_строки'
        button_.clicked.connect(lambda *_: export_selected_rows(self.win, table, stem))
        layout = table.parentWidget().layout() if table.parentWidget() else None
        if isinstance(layout, QBoxLayout):
            layout.insertWidget(layout.indexOf(table), button_)
        else:
            self.ui.layout().addWidget(button_)

    def w(self, name):
        obj = self.ui.findChild(QWidget, name)
        if obj is None:
            raise KeyError(f'{self.ui_file}: нет виджета {name}')
        return obj

    def setup(self):
        """Подключение сигналов. Вызывается один раз при создании страницы."""

    def refresh(self):
        """Обновление содержимого перед показом страницы."""

    def open_dialog(self, dlg, on_ok):
        """Открывает модальное окно; при подтверждении вызывает on_ok. Диалог хранится в win.active_dialog."""
        self.win.active_dialog = dlg
        dlg.accepted.connect(on_ok)
        dlg.open()
        return dlg


STORE_ROLE = Qt.ItemDataRole.UserRole + 1


def fit_buttons(root):
    """Кнопки не сжимаются меньше своего текста: минимальная ширина = ширина по содержимому."""
    for b in root.findChildren(QPushButton):
        b.setMinimumWidth(b.sizeHint().width())


def fill_table(table, rows, keys=None, row_height=34):
    """Заполняет QTableWidget. Ячейка — текст или готовый виджет. keys — id строк (в UserRole первой колонки)."""
    table.setUpdatesEnabled(False)
    table.setRowCount(0)
    widget_cols = set()
    for i, row in enumerate(rows):
        r = table.rowCount()
        table.insertRow(r)
        for c, v in enumerate(row):
            if isinstance(v, QWidget):
                table.setCellWidget(r, c, v)
                widget_cols.add(c)
            else:
                item = QTableWidgetItem('' if v is None else str(v))
                if c == 0 and keys is not None:
                    item.setData(Qt.ItemDataRole.UserRole, keys[i])
                table.setItem(r, c, item)
        table.setRowHeight(r, row_height)
    for c in widget_cols:
        # колонка с кнопками подгоняется под их ширину, текст кнопок не обрезается
        table.horizontalHeader().setSectionResizeMode(c, QHeaderView.ResizeMode.ResizeToContents)
    table.setUpdatesEnabled(True)


def export_selected_rows(win, table, stem='выделенные_строки'):
    """Экспорт выделенных строк в CSV (пункт 3.6 SRS). Колонки идут в порядке, как на экране."""
    rows = sorted({index.row() for index in table.selectionModel().selectedRows()})
    if not rows:
        win.toast('Выделите строки в таблице', 'err')
        return
    path, _ = QFileDialog.getSaveFileName(win, 'Экспорт выделенных строк', f'{stem}.csv', 'CSV (*.csv)')
    if not path:
        return
    header = table.horizontalHeader()
    columns = [header.logicalIndex(visual) for visual in range(table.columnCount())]
    titles = []
    for column in columns:
        item = table.horizontalHeaderItem(column)
        titles.append(item.text() if item else '')
    with open(path, 'w', encoding='utf-8-sig', newline='') as handle:
        writer = csv.writer(handle, delimiter=';')
        writer.writerow(titles)
        for row in rows:
            writer.writerow([table.item(row, column).text() if table.item(row, column) else ''
                             for column in columns])
    win.toast(f'Экспортировано строк: {len(rows)}', 'ok')


def row_key(table, row):
    """Возвращает id строки, сохранённый в fill_table."""
    item = table.item(row, 0) if row >= 0 else None
    return item.data(Qt.ItemDataRole.UserRole) if item else None


def filter_table(table, text):
    """Скрывает строки, в которых нет введённого текста (поиск по текстовым ячейкам)."""
    text = text.strip().lower()
    for r in range(table.rowCount()):
        hit = not text
        for c in range(table.columnCount()):
            item = table.item(r, c)
            if item and text in item.text().lower():
                hit = True
                break
        table.setRowHidden(r, not hit)


def badge(text, kind='ok'):
    lbl = QLabel(text)
    lbl.setStyleSheet(BADGES[kind])
    lbl.setAlignment(Qt.AlignmentFlag.AlignCenter)
    return lbl


def actions(*buttons):
    """Строка кнопок для ячейки таблицы."""
    box = QWidget()
    lay = QHBoxLayout(box)
    lay.setContentsMargins(4, 2, 4, 2)
    lay.setSpacing(6)
    for b in buttons:
        lay.addWidget(b)
    lay.addStretch(1)
    fit_buttons(box)
    box.setMinimumWidth(box.sizeHint().width())
    return box


def button(text, slot, kind='small'):
    """Кнопка с обработчиком без аргументов. kind: 'primary', 'small', 'link', 'danger' или ''."""
    b = QPushButton(text)
    if kind:
        b.setObjectName(kind)
    b.clicked.connect(lambda *_: slot())
    return b


def muted(text):
    lbl = QLabel(text)
    lbl.setObjectName('muted')
    return lbl



def fill_combo(combo, items, all_label=None):
    """Заполняет комбобокс парами (текст, данные), сохраняя выбранное значение.

    all_label — пункт «Все …» с данными None в начале списка (если нужен).
    """
    previous = combo.currentData()
    combo.blockSignals(True)
    combo.clear()
    if all_label is not None:
        combo.addItem(all_label, None)
    for text, data in items:
        combo.addItem(text, data)
    index = combo.findData(previous) if previous is not None else -1
    combo.setCurrentIndex(max(index, 0))
    combo.blockSignals(False)


def fix_column_width(table, col, width):
    """Колонка фиксированной ширины (например, «Действие»): не сжимается, поэтому кнопки не обрезаются."""
    header = table.horizontalHeader()
    header.setStretchLastSection(False)
    header.setSectionResizeMode(col, QHeaderView.ResizeMode.Fixed)
    header.resizeSection(col, width)


def mark_store_links(table, col, store_ids):
    """Ячейки с названием магазина становятся ссылками: id магазина хранится в ячейке, клик открывает карту."""
    for r, sid in enumerate(store_ids):
        item = table.item(r, col)
        if item is None or sid is None:
            continue
        item.setData(STORE_ROLE, sid)
        item.setForeground(QColor('#1f6feb'))
        font = item.font()
        font.setUnderline(True)
        item.setFont(font)
        item.setToolTip('Показать магазин на карте')


def connect_store_links(table, col, on_store):
    """Клик по ссылке магазина вызывает on_store(store_id)."""
    def clicked(row, column):
        if column != col:
            return
        item = table.item(row, column)
        sid = item.data(STORE_ROLE) if item else None
        if sid is not None:
            on_store(sid)
    table.cellClicked.connect(clicked)


def apply_view(table, text, page, page_size):
    """Поиск по тексту и постраничный просмотр (пункт 1.4 SRS).

    Сначала отбираются строки, подходящие под текст, затем показывается одна страница
    из них. page_size=0 — все строки. Возвращает (страница, всего страниц, всего строк).
    """
    needle = text.strip().lower()
    matched = []
    for r in range(table.rowCount()):
        hit = not needle
        if not hit:
            for c in range(table.columnCount()):
                item = table.item(r, c)
                if item and needle in item.text().lower():
                    hit = True
                    break
        if hit:
            matched.append(r)
    total = len(matched)
    if page_size and page_size > 0:
        pages = max(1, -(-total // page_size))
        page = min(max(page, 0), pages - 1)
        visible = set(matched[page * page_size:(page + 1) * page_size])
    else:
        pages, page = 1, 0
        visible = set(matched)
    for r in range(table.rowCount()):
        table.setRowHidden(r, r not in visible)
    return page, pages, total
