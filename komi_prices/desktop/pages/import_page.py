"""Мастер импорта CSV в три шага: файл → проверка → результат.

Проверка заголовков выполняется на клиенте (до отправки). Построчную проверку значений делает сервер:
ошибочные строки не блокируют остальные, успешные сохраняются, ошибки возвращаются в ответе.
Состояние шага хранится в win.import_step, чтобы страница возвращалась к нему при переходах.
"""
import csv
import re
from pathlib import Path

from PySide6.QtWidgets import QFileDialog, QPushButton

from ...api_client import ApiClientError
from ..dialogs import ConfirmDialog
from .base import BasePage, badge, fill_table

STEP_STYLE = {
    'on': 'background:#1f6feb; color:#ffffff; border-radius:4px; padding:8px; font-weight:600;',
    'done': 'background:#d8f3e1; color:#17693a; border-radius:4px; padding:8px;',
    'todo': 'background:#e3e8ef; color:#1f2933; border-radius:4px; padding:8px;',
}
REQUIRED_COLUMNS = ('product_id', 'store_id', 'period_id', 'price_value', 'observed_at')
CHECKED_COLUMNS = REQUIRED_COLUMNS + ('source_id',)
# Шаблон встроен в код, чтобы работал и в собранном exe (папка data/ в exe не входит).
PRICES_TEMPLATE_HEADER = 'product_id;store_id;period_id;source_id;price_value;observed_at;is_promotional'


class ImportPage(BasePage):
    ui_file = 'import_page.ui'

    def setup(self):
        self.info = None          # результат проверки файла (заголовки, строки, превью)
        self.result = None        # ответ сервера после импорта
        self.w('chooseFileButton').clicked.connect(lambda *_: self.pick_file())
        self.w('backButton').clicked.connect(lambda *_: self.prev_step())
        self.w('nextButton').clicked.connect(lambda *_: self.next_step())
        self.w('importButton').clicked.connect(lambda *_: self.confirm_import())
        self.w('historyButton').clicked.connect(lambda *_: self.finish())
        self.w('downloadErrorsButton').clicked.connect(lambda *_: self.save_errors())
        self._add_template_button()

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

    # ---- шаг 1: выбор и проверка файла -------------------------------------------------------

    def pick_file(self):
        path, _ = QFileDialog.getOpenFileName(self, 'Выберите CSV-файл', '', 'CSV (*.csv)')
        if not path:
            return
        try:
            self.info = self._inspect(Path(path))
        except (OSError, UnicodeDecodeError, csv.Error) as error:
            self.info = None
            self.win.import_file = None
            self.win.toast(f'Не удалось прочитать файл: {error}', 'err')
            self.refresh()
            return
        self.win.import_file = path
        self.refresh()

    @staticmethod
    def _inspect(path: Path) -> dict:
        text = path.read_text(encoding='utf-8-sig')
        delimiter = ';' if text.split('\n', 1)[0].count(';') >= text.split('\n', 1)[0].count(',') else ','
        reader = list(csv.reader(text.splitlines(), delimiter=delimiter))
        headers = [h.strip() for h in (reader[0] if reader else [])]
        return {
            'name': path.name,
            'headers': headers,
            'rows': max(len(reader) - 1, 0),
            'preview': reader[1:4],
            'delimiter': delimiter,
        }

    def _headers_ok(self) -> bool:
        return bool(self.info) and all(c in self.info['headers'] for c in REQUIRED_COLUMNS)

    def refresh(self):
        st = self.win.import_step
        self.w('stepStack').setCurrentIndex(st - 1)
        for i, name in enumerate(('step1Label', 'step2Label', 'step3Label'), start=1):
            kind = 'on' if i == st else ('done' if i < st else 'todo')
            self.w(name).setStyleSheet(STEP_STYLE[kind])
        has_file = bool(self.win.import_file) and self.info is not None
        if has_file:
            ok = self._headers_ok()
            self.w('fileInfoLabel').setText(
                f"Файл: {self.info['name']} · {self.info['rows']} строк · "
                + ('заголовки проверены' if ok else 'не найдены обязательные столбцы'))
        else:
            self.w('fileInfoLabel').setText('Файл не выбран')
        self.w('backButton').setVisible(st > 1)
        self.w('nextButton').setVisible(st == 1)
        self.w('nextButton').setEnabled(has_file and self._headers_ok())
        self.w('importButton').setVisible(st == 2)
        self.w('historyButton').setVisible(st == 3)
        if st == 2 and self.info:
            self._fill_check()
        if st == 3 and self.result:
            self._fill_result()

    def _fill_check(self):
        headers = self.info['headers']
        fill_table(self.w('columnsTable'), [
            [c, badge('найдена', 'ok') if c in headers else badge('не найдена', 'off')]
            for c in CHECKED_COLUMNS
        ])
        fill_table(self.w('previewTable'), [
            [i + 2, *(row[:5] + [''] * (5 - len(row[:5]))), badge('проверит сервер', 'ok')]
            for i, row in enumerate(self.info['preview'])
        ])

    def _fill_result(self):
        r = self.result
        errors = r['errors']
        fill_table(self.w('errorsTable'), [list(self._split_error(e)) for e in errors])
        self.w('totalValue').setText(str(self.info['rows'] if self.info else r['loaded'] + r['failed']))
        self.w('loadedValue').setText(str(r['loaded']))
        self.w('errorsValue').setText(str(len(errors)))
        self.w('batchValue').setText(f"#{r['batch_id']}")
        self.w('noteLabel2').setText('Ошибочные строки не блокируют остальные: успешные сохраняются в одной транзакции.')

    @staticmethod
    def _split_error(text: str) -> tuple[str, str]:
        match = re.match(r'Строка (\d+): (.*)', text)
        return (match.group(1), match.group(2)) if match else ('', text)

    def next_step(self):
        self.win.import_step = 2
        self.refresh()

    def prev_step(self):
        self.win.import_step = max(1, self.win.import_step - 1)
        self.refresh()

    # ---- шаг 2: импорт -----------------------------------------------------------------------

    def confirm_import(self):
        dlg = ConfirmDialog(self.win, 'Импортировать данные?',
                            'Будет создан пакет импорта и записи аудита. Строки с ошибками не загружаются.',
                            'Импортировать')

        def do():
            try:
                self.result = self.win.gw.import_csv(self.win.import_file)
            except ApiClientError as error:
                self.win.toast(str(error), 'err')
                return
            self.win.import_step = 3
            r = self.result
            self.win.toast(f"Импорт завершён: {r['loaded']} строк загружено, {len(r['errors'])} ошибок",
                           'ok' if not r['errors'] else 'info')
            self.win.reload()
            self.refresh()
        return self.open_dialog(dlg, do)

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
        self.win.import_file = None
        self.win.go('prices')
