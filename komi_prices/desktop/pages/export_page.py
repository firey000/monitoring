"""Мастер экспорта (пункты 1.6 и 3.8 SRS): четыре шага.

1. Набор и формат. Товары, магазины и журнал аудита выгружаются сразу в CSV.
2. Колонки наблюдений, период, разделитель, связанные сущности.
3. Предпросмотр первых строк по тем же фильтрам и колонкам.
4. Формирование: фоновое задание на сервере с индикатором прогресса, затем сохранение файла.

Файлы формирует сервер; клиент только задаёт параметры и опрашивает статус задания.
Пункт «Журнал аудита» в списке есть только у администратора.
"""
from pathlib import Path

from PySide6.QtCore import Qt, QTimer
from PySide6.QtWidgets import (QCheckBox, QComboBox, QFileDialog, QHBoxLayout, QLabel, QListWidget,
                               QListWidgetItem, QProgressBar, QPushButton, QTableWidget)

from ...api_client import ApiClientError
from ...export_formats import PRICE_COLUMNS, RELATED_TABLES
from ..period_range import PeriodRange
from .base import BasePage, fill_table

ENTITIES = {
    'Наблюдения цен': ('prices', 'prices.csv'),
    'Товары': ('products', 'products.csv'),
    'Магазины': ('stores', 'stores.csv'),
    'Журнал аудита': ('audit', 'audit.csv'),
}

# Подпись в списке формата -> (код формата сервера, расширение, фильтр диалога сохранения)
FORMATS = {
    'CSV': ('csv', 'csv', 'CSV (*.csv)'),
    'Excel (XLSX)': ('xlsx', 'xlsx', 'Excel (*.xlsx)'),
    'JSON': ('json', 'json', 'JSON (*.json)'),
    'PDF': ('pdf', 'pdf', 'PDF (*.pdf)'),
}
STEP_STYLE = {
    'on': 'background:#1f6feb; color:#ffffff; border-radius:4px; padding:8px; font-weight:600;',
    'done': 'background:#d8f3e1; color:#17693a; border-radius:4px; padding:8px;',
    'todo': 'background:#e3e8ef; color:#1f2933; border-radius:4px; padding:8px;',
}
PREVIEW_LIMIT = 20
POLL_MS = 400
RELATED_NAMES = ', '.join(caption.lower() for caption, _cols in RELATED_TABLES.values())


class ExportPage(BasePage):
    ui_file = 'export_page.ui'

    def setup(self):
        self.step = 1
        self.job_id = None
        self.job = None           # последний ответ сервера по заданию
        self.running = False
        self.timer = QTimer(self)
        self.timer.setInterval(POLL_MS)
        self.timer.timeout.connect(self.poll_job)

        self._build_step1()
        self._build_step2()
        self._build_step3()
        self._build_step4()

        self.w('backButton').clicked.connect(lambda *_: self.prev_step())
        self.w('nextButton').clicked.connect(lambda *_: self.next_step())
        self.w('startButton').clicked.connect(lambda *_: self.start_job())
        self.w('saveResultButton').clicked.connect(lambda *_: self.save_result())
        self.w('restartButton').clicked.connect(lambda *_: self.restart())
        self.entityCombo.currentIndexChanged.connect(lambda _i: self._sync_buttons())
        self.formatCombo.currentIndexChanged.connect(lambda _i: self._sync_controls())
        self.relatedCheck.toggled.connect(lambda _b: self._sync_controls())
        self._sync_buttons()

    # ---- построение шагов -------------------------------------------------------------------

    def _page_layout(self, name):
        return self.w(name).layout()

    def _build_step1(self):
        layout = self._page_layout('step1Page')
        self.entityCombo = QComboBox()
        self.formatCombo = QComboBox()
        for label in FORMATS:
            self.formatCombo.addItem(label)
        row = QHBoxLayout()
        row.addWidget(QLabel('Что экспортировать:'))
        row.addWidget(self.entityCombo)
        row.addSpacing(16)
        row.addWidget(QLabel('Формат наблюдений:'))
        row.addWidget(self.formatCombo)
        row.addStretch(1)
        layout.addLayout(row)
        self.entityHint = QLabel('')
        self.entityHint.setStyleSheet('color:#6b7785;font-size:12px;')
        layout.addWidget(self.entityHint)
        layout.addStretch(1)

    def _build_step2(self):
        layout = self._page_layout('step2Page')
        self.period = PeriodRange('Все периоды')
        row = QHBoxLayout()
        row.addWidget(QLabel('Период:'))
        row.addWidget(self.period, 1)
        layout.addLayout(row)

        self.columnsList = QListWidget()
        self.columnsList.setMaximumHeight(170)
        for name in PRICE_COLUMNS:
            item = QListWidgetItem(name)
            item.setFlags(item.flags() | Qt.ItemFlag.ItemIsUserCheckable)
            item.setCheckState(Qt.CheckState.Checked)
            self.columnsList.addItem(item)
        layout.addWidget(QLabel('Колонки наблюдений:'))
        layout.addWidget(self.columnsList)

        row = QHBoxLayout()
        self.separatorCombo = QComboBox()
        self.separatorCombo.addItems([';', ','])
        row.addWidget(QLabel('Разделитель (CSV):'))
        row.addWidget(self.separatorCombo)
        # Кодировка CSV (SRS 4.7 REC): UTF-8 с BOM открывается в Excel; Windows-1251 — для старых систем
        self.encodingCombo = QComboBox()
        self.encodingCombo.addItem('UTF-8 с BOM (Excel)', 'utf-8-sig')
        self.encodingCombo.addItem('Windows-1251', 'cp1251')
        self.encodingCombo.setToolTip('Windows-1251: символы коми, которых нет в этой кодировке, заменяются на «?»')
        row.addSpacing(12)
        row.addWidget(QLabel('Кодировка (CSV):'))
        row.addWidget(self.encodingCombo)
        row.addSpacing(12)
        schedule_btn = QPushButton('Автовыгрузка по расписанию…')
        schedule_btn.setObjectName('scheduleButton')
        schedule_btn.clicked.connect(lambda *_: self.open_schedules())
        row.addWidget(schedule_btn)
        row.addStretch(1)
        layout.addLayout(row)

        self.relatedCheck = QCheckBox(f'Добавить связанные сущности: {RELATED_NAMES}')
        self.relatedCheck.setToolTip('CSV — ZIP-архив с файлом на каждую таблицу; '
                                     'XLSX — отдельные листы; JSON — отдельные ключи; PDF — отдельные таблицы.')
        layout.addWidget(self.relatedCheck)
        layout.addStretch(1)

    def _build_step3(self):
        layout = self._page_layout('step3Page')
        self.previewInfo = QLabel('')
        self.previewInfo.setWordWrap(True)
        self.previewTable = QTableWidget()
        layout.addWidget(self.previewInfo)
        layout.addWidget(self.previewTable, 1)

    def _build_step4(self):
        layout = self._page_layout('step4Page')
        self.progressBar = QProgressBar()
        self.progressBar.setRange(0, 100)
        self.progressBar.setValue(0)
        self.statusLabel = QLabel('Задание ещё не создано. Нажмите «Сформировать».')
        self.statusLabel.setWordWrap(True)
        layout.addWidget(self.progressBar)
        layout.addWidget(self.statusLabel)
        layout.addStretch(1)

    # ---- состояние шагов и кнопок --------------------------------------------------------------

    def _selected_columns(self):
        return [self.columnsList.item(i).text() for i in range(self.columnsList.count())
                if self.columnsList.item(i).checkState() == Qt.CheckState.Checked]

    def _is_prices(self) -> bool:
        return self.entityCombo.currentText() == 'Наблюдения цен'

    def _format(self):
        return FORMATS[self.formatCombo.currentText()]

    def open_schedules(self):
        from ..schedule_dialog import ExportScheduleDialog
        ExportScheduleDialog(self.win).exec()

    def _sync_controls(self):
        fmt = self._format()[0]
        self.separatorCombo.setEnabled(fmt == 'csv')
        self.encodingCombo.setEnabled(fmt == 'csv')
        self.separatorCombo.setToolTip('Для CSV с связанными сущностями разделитель применяется ко всем файлам архива.'
                                       if fmt == 'csv' else 'Разделитель нужен только для CSV.')

    def _sync_buttons(self):
        prices = self._is_prices()
        self.formatCombo.setEnabled(prices)
        self.entityHint.setText(
            '' if prices else 'Выгрузка в CSV сразу: сервер формирует файл, фильтры и мастер не нужны.')
        self._show_step()

    def _show_step(self):
        n = self.step
        self.w('stepStack').setCurrentIndex(n - 1)
        for i, name in enumerate(('step1Label', 'step2Label', 'step3Label', 'step4Label'), start=1):
            kind = 'on' if i == n else ('done' if i < n else 'todo')
            self.w(name).setStyleSheet(STEP_STYLE[kind])
        job_finished = self.job is not None and self.job.get('status') in ('done', 'failed')
        in_result = n == 4
        self.w('backButton').setVisible(n > 1 and not self.running and not in_result)
        self.w('nextButton').setVisible(n < 4)
        self.w('nextButton').setText('Скачать CSV' if n == 1 and not self._is_prices() else 'Далее')
        self.w('startButton').setVisible(in_result and self.job_id is None)
        self.w('saveResultButton').setVisible(in_result and self.job is not None and self.job.get('status') == 'done')
        self.w('restartButton').setVisible(in_result and job_finished)
        self.w('noteLabel').setVisible(n != 4)

    def refresh(self):
        # Список наборов зависит от роли: журнал аудита показывается только администратору.
        ent = self.entityCombo
        current = ent.currentText()
        ent.blockSignals(True)
        ent.clear()
        ent.addItems([name for name in ENTITIES if name != 'Журнал аудита'])
        if self.win.can('audit'):
            ent.addItem('Журнал аудита')
        ent.setCurrentIndex(max(ent.findText(current), 0))
        ent.blockSignals(False)
        self._sync_controls()
        self._sync_buttons()

    # ---- навигация ---------------------------------------------------------------------------

    def next_step(self):
        if self.step == 1:
            if not self._is_prices():
                self.do_direct_export()
                return
            self.step = 2
        elif self.step == 2:
            if not self._selected_columns():
                self.win.toast('Выберите хотя бы одну колонку', 'err')
                return
            self.step = 3
            self.load_preview()
        elif self.step == 3:
            self.step = 4
        self._sync_buttons()

    def prev_step(self):
        if self.running:
            return
        self.step = max(1, self.step - 1)
        self._sync_buttons()

    def _filters(self) -> dict:
        date_from, date_to = self.period.range()
        return {'date_from': date_from, 'date_to': date_to}

    # ---- шаг 3: предпросмотр ----------------------------------------------------------------

    def load_preview(self):
        columns = self._selected_columns()
        try:
            rows = self.win.gw.export_preview(self._filters(), ','.join(columns), PREVIEW_LIMIT)
        except ApiClientError as error:
            self.win.report_error(error)
            rows = []
        fill_table(self.previewTable, [[row.get(c, '') for c in columns] for row in rows])
        self.previewTable.setColumnCount(len(columns))
        self.previewTable.setHorizontalHeaderLabels(columns)
        text = (f'Показаны первые {len(rows)} строк по выбранному периоду и колонкам. '
                'Полная выгрузка формируется на шаге 4.')
        if self.relatedCheck.isChecked():
            text += f' Связанные сущности будут добавлены: {RELATED_NAMES}.'
        if not rows:
            text = 'По выбранному периоду наблюдений нет. Измените период на шаге 2.'
        self.previewInfo.setText(text)

    # ---- шаг 4: фоновое задание --------------------------------------------------------------

    def start_job(self):
        fmt, ext, _filter = self._format()
        delimiter = self.separatorCombo.currentText() or ';'
        try:
            response = self.win.gw.start_export_job(
                fmt, ','.join(self._selected_columns()), self._filters(),
                self.relatedCheck.isChecked(), delimiter, self.encodingCombo.currentData() or 'utf-8-sig',
            )
        except ApiClientError as error:
            self.win.report_error(error)
            return
        self.job_id = response['job_id']
        self.job = {'status': 'queued', 'progress': 0}
        self.running = True
        self.progressBar.setValue(0)
        self.statusLabel.setText('Задание поставлено в очередь на сервере…')
        self._show_step()
        self.timer.start()
        self.poll_job()

    def poll_job(self):
        if self.job_id is None:
            self.timer.stop()
            return
        try:
            job = self.win.gw.export_job_status(self.job_id)
        except ApiClientError as error:
            self.timer.stop()
            self.running = False
            self.statusLabel.setText(f'Не удалось получить статус: {error}')
            self._show_step()
            return
        self.job = job
        self.progressBar.setValue(int(job.get('progress') or 0))
        status = job.get('status')
        if status == 'queued':
            self.statusLabel.setText('В очереди…')
        elif status == 'running':
            self.statusLabel.setText(f"Формируется… {job.get('progress', 0)}%")
        elif status == 'done':
            self.timer.stop()
            self.running = False
            self.progressBar.setValue(100)
            self.statusLabel.setText(
                f"Готово. Строк наблюдений: {job.get('row_count', 0)}. Файл: {job.get('file_name', '')}. "
                'Нажмите «Сохранить файл».')
            self.win.toast('Выгрузка готова', 'ok')
        elif status == 'failed':
            self.timer.stop()
            self.running = False
            self.statusLabel.setText(f"Выгрузка не выполнена: {job.get('error_message') or 'причина не указана'}")
            self.win.toast('Выгрузка не выполнена', 'err')
        self._show_step()

    def save_result(self):
        if not self.job or self.job.get('status') != 'done':
            return
        name = self.job.get('file_name') or 'price_observations.csv'
        suffix = Path(name).suffix.lstrip('.')
        dialog_filter = next((f for _l, (_c, e, f) in FORMATS.items() if e == suffix), 'Все файлы (*)')
        if suffix == 'csv' and self.relatedCheck.isChecked():
            dialog_filter = 'ZIP (*.zip)'
        path, _ = QFileDialog.getSaveFileName(self, 'Сохранить выгрузку', name, dialog_filter)
        if not path:
            return
        try:
            self.win.gw.download_export_job(self.job_id, path)
        except (ApiClientError, OSError) as error:
            self.win.report_error(error)
            return
        self.win.toast(f'Файл сохранён: {Path(path).name}', 'ok')

    def restart(self):
        self.timer.stop()
        self.job_id = None
        self.job = None
        self.running = False
        self.progressBar.setValue(0)
        self.statusLabel.setText('Задание ещё не создано. Нажмите «Сформировать».')
        self.step = 1
        self._sync_buttons()

    # ---- прямая выгрузка товаров, магазинов и журнала ----------------------------------------

    def do_direct_export(self):
        entity = self.entityCombo.currentText()
        dataset, default_name = ENTITIES[entity]
        path, _ = QFileDialog.getSaveFileName(self, 'Сохранить CSV', default_name, 'CSV (*.csv)')
        if not path:
            return
        try:
            self.win.gw.export_dataset(dataset, path)
        except (ApiClientError, OSError) as error:
            self.win.report_error(error)
            return
        self.win.toast(f'Файл сохранён: {Path(path).name}', 'ok')
