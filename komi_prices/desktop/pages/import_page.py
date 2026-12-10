"""Мастер импорта CSV цен (пункты 1.5, 3.8, 4.7 SRS): четыре шага в одном окне.

1. Выбор файла (CSV, до 10 МБ).
2. Сопоставление колонок файла с полями приложения, сохранённые сопоставления, строгий режим,
   предпросмотр на сервере (строки и ошибки по номерам строк).
3. Импорт одной транзакцией пакетами; при строгом режиме любая ошибка откатывает весь пакет.
4. Итог и отчёт об ошибках (CSV).

Структура файла и значения проверяет сервер (API). Клиент не обращается к БД.
Состояние шага хранится в win.import_step, чтобы страница возвращалась к нему при переходах.
"""
import csv
import re
from pathlib import Path

from PySide6.QtWidgets import (QCheckBox, QComboBox, QFileDialog, QHBoxLayout, QInputDialog,
                               QLabel, QPushButton, QVBoxLayout, QWidget)

from ...api_client import ApiClientError
from ...csv_import import read_csv_text
from ..background import run_with_progress
from ..dialogs import ConfirmDialog
from .base import BasePage, badge, fill_table

STEP_STYLE = {
    'on': 'background:#1f6feb; color:#ffffff; border-radius:4px; padding:8px; font-weight:600;',
    'done': 'background:#d8f3e1; color:#17693a; border-radius:4px; padding:8px;',
    'todo': 'background:#e3e8ef; color:#1f2933; border-radius:4px; padding:8px;',
}
# Поля приложения и подписи для сопоставления (порядок совпадает с шаблоном).
MAP_FIELDS = (
    ('product_id', 'Товар (ID)'),
    ('store_id', 'Магазин (ID)'),
    ('period_id', 'Период (ID)'),
    ('source_id', 'Источник (ID)'),
    ('price_value', 'Цена'),
    ('observed_at', 'Дата наблюдения'),
    ('is_promotional', 'Акция (да/нет)'),
)
NONE_LABEL = '— не сопоставлять —'
# Шаблон встроен в код, чтобы работал и в собранном exe (папка data/ в exe не входит).
PRICES_TEMPLATE_HEADER = 'product_id;store_id;period_id;source_id;price_value;observed_at;is_promotional'
PREVIEW_HEADERS = ['Строка', 'Товар', 'Магазин', 'Период', 'Цена', 'Дата', 'Статус']


class ImportPage(BasePage):
    ui_file = 'import_page.ui'

    def setup(self):
        self.info = None          # файл: имя, заголовки, разделитель, число строк, первые строки
        self.result = None        # ответ сервера после импорта
        self.preview = None       # ответ предпросмотра сервера
        self.preview_state = None # сопоставление/разделитель/строгость, с которыми сделан предпросмотр
        self.combos = {}          # поле приложения -> QComboBox с колонкой файла
        self._combos_for = None   # имя файла, для которого построена таблица сопоставления
        self.saved = []           # сохранённые сопоставления с сервера
        self.w('chooseFileButton').clicked.connect(lambda *_: self.pick_file())
        self.w('backButton').clicked.connect(lambda *_: self.prev_step())
        self.w('nextButton').clicked.connect(lambda *_: self.next_step())
        self.w('importButton').clicked.connect(lambda *_: self.confirm_import())
        self.w('historyButton').clicked.connect(lambda *_: self.finish())
        self.w('downloadErrorsButton').clicked.connect(lambda *_: self.save_errors())
        self._add_template_button()
        self._build_check_toolbar()

    # ---- общие элементы ----------------------------------------------------------------------

    def _add_template_button(self):
        """Кнопка «Скачать шаблон» рядом с выбором файла (в .ui не редактируется, чтобы не менять макет)."""
        choose = self.w('chooseFileButton')
        button = QPushButton('Скачать шаблон CSV')
        button.setObjectName('templateButton')
        button.clicked.connect(lambda *_: self.save_template())
        layout = choose.parentWidget().layout() if choose.parentWidget() else None
        if layout is not None and layout.indexOf(choose) >= 0:
            layout.insertWidget(layout.indexOf(choose) + 1, button)
        else:
            choose.parentWidget().layout().addWidget(button)

    def _build_check_toolbar(self):
        """Панель шага 2: сохранённые сопоставления, строгий режим, предпросмотр. Вставляется над таблицей колонок."""
        panel = self.w('columnsTable').parentWidget()
        row1 = QHBoxLayout()
        row1.setContentsMargins(0, 0, 0, 0)
        row1.addWidget(QLabel('Сохранённое сопоставление:'))
        self.savedCombo = QComboBox()
        self.savedCombo.setMinimumWidth(220)
        row1.addWidget(self.savedCombo)
        for text, slot in (('Применить', self.load_saved), ('Сохранить как…', self.save_mapping),
                           ('Удалить', self.delete_saved)):
            button = QPushButton(text)
            button.clicked.connect(lambda *_, s=slot: s())
            row1.addWidget(button)
        row1.addStretch(1)
        row2 = QHBoxLayout()
        row2.setContentsMargins(0, 0, 0, 0)
        self.delimiterLabel = QLabel('')
        row2.addWidget(self.delimiterLabel)
        self.encodingCombo = QComboBox()
        for label, code in (('Кодировка: авто', 'auto'), ('UTF-8', 'utf-8'), ('Windows-1251', 'cp1251')):
            self.encodingCombo.addItem(label, code)
        self.encodingCombo.setToolTip('Авто: сначала UTF-8, если не читается — Windows-1251')
        self.encodingCombo.currentIndexChanged.connect(lambda _i: self._reinspect())
        row2.addWidget(self.encodingCombo)
        self.strictBox = QCheckBox('Строгий режим: при любой ошибке откатить весь пакет')
        row2.addWidget(self.strictBox)
        row2.addStretch(1)
        self.previewButton = QPushButton('Проверить файл (предпросмотр)')
        self.previewButton.setObjectName('previewButton')
        self.previewButton.clicked.connect(lambda *_: self.run_preview())
        row2.addWidget(self.previewButton)
        bar = QWidget()
        column = QVBoxLayout(bar)
        column.setContentsMargins(0, 0, 0, 0)
        column.addLayout(row1)
        column.addLayout(row2)
        panel.layout().insertWidget(1, bar)

    @staticmethod
    def template_text() -> str:
        return PRICES_TEMPLATE_HEADER + '\n'

    def save_template(self):
        path, _ = QFileDialog.getSaveFileName(self, 'Сохранить шаблон', 'prices_template.csv', 'CSV (*.csv)')
        if not path:
            return
        with open(path, 'w', encoding='utf-8-sig', newline='') as file:
            file.write(self.template_text())
        self.win.toast('Шаблон сохранён. Заполните строки и загрузите файл.', 'ok')

    def _encoding(self) -> str:
        combo = getattr(self, 'encodingCombo', None)
        return combo.currentData() if combo is not None and combo.currentData() else 'auto'

    def _reinspect(self):
        """Смена кодировки: перечитывает файл, разделитель определяется заново (SRS 4.7 REC)."""
        if not self.win.import_file or self.info is None:
            return
        try:
            self.info = self._inspect(Path(self.win.import_file), None, self._encoding())
        except (OSError, UnicodeDecodeError, csv.Error, ValueError) as error:
            self.win.toast(f'Не удалось прочитать файл в этой кодировке: {error}', 'err')
            return
        self.combos = {}
        self._combos_for = None
        self._fill_mapping()
        self.delimiterLabel.setText(f"Разделитель: «{self.info['delimiter']}»")
        self.refresh()

    # ---- шаг 1: выбор файла ------------------------------------------------------------------

    def pick_file(self):
        path, _ = QFileDialog.getOpenFileName(self, 'Выберите CSV-файл', '', 'CSV (*.csv)')
        if not path:
            return
        if Path(path).suffix.casefold() != '.csv':
            self.win.toast('Для импорта выберите файл CSV.', 'err')
            return
        if Path(path).stat().st_size > 10_000_000:
            self.win.toast('Размер CSV-файла не должен превышать 10 МБ.', 'err')
            return
        try:
            self.info = self._inspect(Path(path), None, self._encoding())
        except (OSError, UnicodeDecodeError, csv.Error, ValueError) as error:
            self.info = None
            self.win.import_file = None
            self.win.toast(f'Не удалось прочитать файл: {error}', 'err')
            self.refresh()
            return
        self.win.import_file = path
        self.preview = None
        self.preview_state = None
        self.combos = {}
        self._combos_for = None
        self.refresh()

    @staticmethod
    def _inspect(path: Path, delimiter: str | None = None, encoding: str = 'auto') -> dict:
        # Кодировка выбирается пользователем (SRS 4.7 REC); auto — UTF-8, иначе Windows-1251
        text = read_csv_text(path, encoding)
        first = text.split('\n', 1)[0]
        if delimiter is None:
            delimiter = ';' if first.count(';') >= first.count(',') else ','
        reader = list(csv.reader(text.splitlines(), delimiter=delimiter))
        headers = [h.strip() for h in (reader[0] if reader else [])]
        return {
            'name': path.name,
            'headers': headers,
            'rows': max(len(reader) - 1, 0),
            'preview': reader[1:4],
            'delimiter': delimiter,
        }

    # ---- переходы по шагам -------------------------------------------------------------------

    def refresh(self):
        st = self.win.import_step
        self.w('stepStack').setCurrentIndex(st - 1)
        for i, name in enumerate(('step1Label', 'step2Label', 'step3Label'), start=1):
            kind = 'on' if i == st else ('done' if i < st else 'todo')
            self.w(name).setStyleSheet(STEP_STYLE[kind])
        has_file = bool(self.win.import_file) and self.info is not None
        if has_file:
            self.w('fileInfoLabel').setText(
                f"Файл: {self.info['name']} · {self.info['rows']} строк · разделитель «{self.info['delimiter']}»")
        else:
            self.w('fileInfoLabel').setText('Файл не выбран')
        self.w('backButton').setVisible(st > 1)
        self.w('nextButton').setVisible(st == 1)
        self.w('nextButton').setEnabled(has_file)
        self.w('importButton').setVisible(st == 2)
        self.w('importButton').setEnabled(self.preview is not None and st == 2)
        self.w('historyButton').setVisible(st == 3)
        if st == 2 and has_file:
            self._fill_mapping()
            self._fill_saved()
        if st == 2 and self.preview is not None:
            self._fill_preview()
        if st == 3 and self.result:
            self._fill_result()

    def next_step(self):
        self.win.import_step = 2
        self.refresh()

    def prev_step(self):
        self.win.import_step = max(1, self.win.import_step - 1)
        self.refresh()

    # ---- шаг 2: сопоставление колонок --------------------------------------------------------

    def _fill_mapping(self):
        """Строит таблицу сопоставления. Колонки с тем же именем, что поле приложения, выбираются сами."""
        if self.combos and self._combos_for == self.info['name']:
            return
        headers = self.info['headers']
        self.combos = {}
        rows = []
        for field, label in MAP_FIELDS:
            combo = QComboBox()
            combo.addItem(NONE_LABEL, None)
            for header in headers:
                combo.addItem(header, header)
            if field in headers:
                combo.setCurrentIndex(headers.index(field) + 1)
            self.combos[field] = combo
            rows.append([label, combo])
        fill_table(self.w('columnsTable'), rows)
        self.w('columnsTable').setHorizontalHeaderLabels(['Поле приложения', 'Колонка файла'])
        self._combos_for = self.info['name']

    def current_mapping(self) -> dict[str, str | None]:
        return {field: combo.currentData() for field, combo in self.combos.items()}

    def _fill_saved(self):
        try:
            self.saved = self.win.gw.import_mappings()
        except ApiClientError as error:
            self.saved = []
            self.win.report_error(error)
        self.savedCombo.blockSignals(True)
        self.savedCombo.clear()
        for item in self.saved:
            self.savedCombo.addItem(item['name'], item['import_mapping_id'])
        self.savedCombo.blockSignals(False)
        self.delimiterLabel.setText(f"Разделитель: «{self.info['delimiter']}»")

    def load_saved(self):
        index = self.savedCombo.currentIndex()
        if index < 0 or index >= len(self.saved):
            self.win.toast('Сохранённых сопоставлений нет', 'info')
            return
        item = self.saved[index]
        delimiter = item['delimiter']
        if delimiter != self.info['delimiter']:
            try:
                self.info = self._inspect(Path(self.win.import_file), delimiter, self._encoding())
            except (OSError, UnicodeDecodeError, csv.Error) as error:
                self.win.toast(f'Не удалось перечитать файл: {error}', 'err')
                return
        self.combos = {}
        self._combos_for = None
        self._fill_mapping()
        mapping = item['mapping'] or {}
        for field, combo in self.combos.items():
            column = mapping.get(field)
            position = combo.findData(column) if column else 0
            combo.setCurrentIndex(max(position, 0))
        self.delimiterLabel.setText(f"Разделитель: «{self.info['delimiter']}»")
        self.preview = None
        self.refresh()
        self.win.toast(f"Сопоставление «{item['name']}» применено", 'ok')

    def save_mapping(self):
        mapping = self.current_mapping()
        missing = [label for field, label in MAP_FIELDS if not mapping.get(field)]
        if missing:
            self.win.toast('Сопоставьте все поля перед сохранением: ' + ', '.join(missing), 'err')
            return
        name, ok = QInputDialog.getText(self, 'Сохранить сопоставление', 'Название:')
        if not ok or not name.strip():
            return
        try:
            self.win.gw.save_import_mapping(name.strip(), self.info['delimiter'],
                                            {k: v for k, v in mapping.items() if v})
        except ApiClientError as error:
            self.win.report_error(error)
            return
        self._fill_saved()
        self.win.toast(f'Сопоставление «{name.strip()}» сохранено', 'ok')

    def delete_saved(self):
        index = self.savedCombo.currentIndex()
        if index < 0 or index >= len(self.saved):
            self.win.toast('Сохранённых сопоставлений нет', 'info')
            return
        item = self.saved[index]
        dlg = ConfirmDialog(self.win, 'Удалить сопоставление?',
                            f"Сопоставление «{item['name']}» будет удалено.", 'Удалить', danger=True)

        def do():
            try:
                self.win.gw.delete_import_mapping(item['import_mapping_id'])
            except ApiClientError as error:
                self.win.report_error(error)
                return
            self._fill_saved()
            self.win.toast('Сопоставление удалено', 'info')
        return self.open_dialog(dlg, do)

    def run_preview(self):
        if not self.win.import_file or self.info is None:
            self.win.toast('Сначала выберите файл', 'err')
            return
        mapping = self.current_mapping()
        delimiter = self.info['delimiter']
        encoding = self._encoding()
        gw, path = self.win.gw, self.win.import_file

        def done(preview):
            self.preview = preview
            self.preview_state = {
                'mapping': {k: v for k, v in mapping.items() if v},
                'delimiter': delimiter,
                'encoding': encoding,
                'strict': self.strictBox.isChecked(),
            }
            p = self.preview
            self.win.toast(
                f"Проверено: строк {p['total_rows']}, корректных {p['valid_rows']}, ошибок {p['error_count']}",
                'ok' if p['error_count'] == 0 else 'info')
            self.refresh()

        def failed(error):
            self.preview = None
            self.win.report_error(error)
            self.refresh()

        run_with_progress(self.win, 'Проверка файла на сервере…',
                          lambda: gw.import_preview(path, mapping, delimiter, encoding), done, failed)

    def _fill_preview(self):
        p = self.preview
        rows = []
        for item in p['rows']:
            rows.append((item['line'], [item['line'], item['product_id'], item['store_id'], item['period_id'],
                                         item['price_value'], item['observed_at'], badge('корректна', 'ok')]))
        for error in p['errors']:
            line, text = self._split_error(error)
            rows.append((int(line) if line.isdigit() else 0,
                         [line, '', '', '', '', '', badge(text, 'off')]))
        rows.sort(key=lambda item: item[0])
        self.w('previewTable').setColumnCount(len(PREVIEW_HEADERS))
        fill_table(self.w('previewTable'), [cells for _, cells in rows])
        self.w('previewTable').setHorizontalHeaderLabels(PREVIEW_HEADERS)
        note = (f"Строк в файле: {p['total_rows']} · корректных: {p['valid_rows']} · ошибок: {p['error_count']}. "
                + ('Показаны первые 200 ошибок. ' if p['error_count'] > 200 else '')
                + ('Строгий режим: при ошибке импорт будет отменён целиком.' if self.preview_state['strict']
                   else 'Обычный режим: ошибочные строки пропускаются, остальные загружаются.'))
        self.w('noteLabel2').setText(note)

    # ---- шаг 2 → 3: импорт -------------------------------------------------------------------

    def confirm_import(self):
        if self.preview is None or self.preview_state is None:
            self.win.toast('Сначала выполните предпросмотр', 'err')
            return
        strict = self.preview_state['strict']
        dlg = ConfirmDialog(self.win, 'Импортировать данные?',
                            'Будет создан пакет импорта и записи аудита. '
                            + ('Строгий режим: при любой ошибке весь пакет будет отменён.' if strict
                               else 'Ошибочные строки не загружаются, остальные сохраняются.'),
                            'Импортировать')

        def do():
            state = self.preview_state
            gw, path = self.win.gw, self.win.import_file
            source_id = gw.manual_source_id()  # в потоке интерфейса: может читать локальную базу
            run_with_progress(
                self.win, 'Импорт выполняется на сервере. Не закрывайте программу…',
                lambda: gw.import_apply(path, state['mapping'], state['delimiter'], source_id,
                                        state['strict'], state.get('encoding', 'auto')),
                self._after_import, self.win.report_error)
        return self.open_dialog(dlg, do)

    def _after_import(self, result):
        self.result = result
        self.win.import_step = 3
        r = self.result
        if r.get('rolled_back'):
            self.win.toast('Импорт отменён: есть ошибки, ничего не записано', 'err')
        else:
            self.win.toast(f"Импорт завершён: {r['loaded']} строк загружено, {len(r['errors'])} ошибок",
                           'ok' if not r['errors'] else 'info')
        self.win.reload()
        self.refresh()

    # ---- шаг 3: итог и отчёт -----------------------------------------------------------------

    def _fill_result(self):
        r = self.result
        errors = r['errors']
        fill_table(self.w('errorsTable'), [list(self._split_error(e)) for e in errors])
        total = self.preview['total_rows'] if self.preview else r['loaded'] + r['failed']
        self.w('totalValue').setText(str(total))
        self.w('loadedValue').setText(str(r['loaded']))
        self.w('errorsValue').setText(str(len(errors)))
        self.w('batchValue').setText(f"#{r['batch_id']}")
        self.w('noteLabel2').setText(
            'Строгий режим: пакет отменён, ничего не записано.' if r.get('rolled_back')
            else 'Обычный режим: ошибочные строки пропущены, успешные сохранены одной транзакцией.')

    @staticmethod
    def _split_error(text: str) -> tuple[str, str]:
        match = re.match(r'Строка (\d+): (.*)', text)
        return (match.group(1), match.group(2)) if match else ('', text)

    def save_errors(self):
        if not self.result or not self.result['errors']:
            self.win.toast('Ошибок нет — отчёт не нужен', 'info')
            return
        path, _ = QFileDialog.getSaveFileName(self, 'Сохранить отчёт об ошибках', 'import_errors.csv', 'CSV (*.csv)')
        if not path:
            return
        with Path(path).open('w', encoding='utf-8-sig', newline='') as stream:
            writer = csv.writer(stream, delimiter=';')
            writer.writerow(['Строка', 'Ошибка'])
            for error in self.result['errors']:
                writer.writerow(self._split_error(error))
        self.win.toast(f'Отчёт сохранён: {Path(path).name}', 'info')

    def finish(self):
        self.win.import_step = 1
        self.info = None
        self.result = None
        self.preview = None
        self.preview_state = None
        self.combos = {}
        self.win.import_file = None
        self.win.go('prices')
