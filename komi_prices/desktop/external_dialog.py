"""Настройки внешних API (SRS 4.4 REC): адрес, ключ, контакт, таймаут, повторы, включение, проверка подключения.

Ключ не отображается: поле пустое, рядом показано, откуда взят ключ (база, .env или не задан).
Проверка подключения работает с сохранёнными настройками, поэтому перед ней значения сохраняются.
"""
from PySide6.QtWidgets import (QCheckBox, QComboBox, QDialog, QFormLayout, QHBoxLayout, QLabel, QLineEdit,
                               QPushButton, QSpinBox, QVBoxLayout)

from .dialogs import dialog_buttons, mark_invalid, set_hint


class ExternalServicesDialog(QDialog):
    def __init__(self, win):
        super().__init__(win)
        self.win = win
        self.gw = win.gw
        self.setWindowTitle('Внешние API')
        self.setMinimumWidth(620)
        self.items = {}
        self._current = None
        lay = QVBoxLayout(self)
        top = QHBoxLayout()
        top.addWidget(QLabel('Сервис:'))
        self.service = QComboBox()
        self.service.currentIndexChanged.connect(self._load)
        top.addWidget(self.service, 1)
        lay.addLayout(top)

        form = QFormLayout()
        self.base_url = QLineEdit()
        self.base_url.setPlaceholderText('пусто — адрес по умолчанию')
        self.key = QLineEdit()
        self.key.setEchoMode(QLineEdit.EchoMode.Password)
        self.key_info = QLabel('')
        self.key_info.setObjectName('hint')
        self.clear_key = QCheckBox('Удалить сохранённый ключ')
        self.contact = QLineEdit()
        self.contact.setPlaceholderText('для Nominatim — e-mail в User-Agent')
        self.timeout = QSpinBox()
        self.timeout.setRange(1, 120)
        self.timeout.setSuffix(' с')
        self.retries = QSpinBox()
        self.retries.setRange(0, 5)
        self.enabled = QCheckBox('Сервис включён')
        form.addRow('Адрес', self.base_url)
        form.addRow('Ключ', self.key)
        form.addRow('', self.key_info)
        form.addRow('', self.clear_key)
        form.addRow('Контакт', self.contact)
        form.addRow('Таймаут', self.timeout)
        form.addRow('Повторы при сбое', self.retries)
        form.addRow('', self.enabled)
        lay.addLayout(form)

        self.result = QLabel('')
        self.result.setWordWrap(True)
        lay.addWidget(self.result)
        hint = QLabel('Повторы выполняются только при сетевых сбоях, таймауте и ответах 5xx/429. '
                      'Ошибка ключа (403) повторяется не будет.')
        hint.setObjectName('hint')
        hint.setWordWrap(True)
        lay.addWidget(hint)

        row = QHBoxLayout()
        test = QPushButton('Проверить подключение')
        test.clicked.connect(lambda *_: self.check())
        row.addWidget(test)
        row.addStretch()
        lay.addLayout(row)
        bb = dialog_buttons('Сохранить')
        bb.accepted.connect(self.save)
        bb.rejected.connect(self.reject)
        lay.addWidget(bb)
        self._reload_items()

    def _reload_items(self):
        try:
            rows = self.gw.external_services()
        except Exception as error:
            self.win.report_error(error)
            rows = []
        self.items = {r['service_code']: r for r in rows}
        self.service.blockSignals(True)
        self.service.clear()
        for r in rows:
            self.service.addItem(r['title'], r['service_code'])
        self.service.blockSignals(False)
        self._load()

    def _load(self):
        code = self.service.currentData()
        self._current = code
        r = self.items.get(code)
        if not r:
            return
        self.base_url.setText(r['base_url'])
        self.base_url.setPlaceholderText(f"по умолчанию: {r['effective_url']}")
        self.key.clear()
        self.key.setPlaceholderText('введите новый ключ, чтобы заменить' if r['key_set'] else 'ключ не задан')
        self.key_info.setText(f"Ключ: {'задан' if r['key_set'] else 'не задан'}, источник: {r['key_source']}")
        self.clear_key.setChecked(False)
        self.clear_key.setVisible(r['key_source'] == 'база')
        self.contact.setText(r['contact'])
        self.timeout.setValue(r['timeout_seconds'])
        self.retries.setValue(r['retry_count'])
        self.enabled.setChecked(bool(r['enabled']))
        self.result.setText('')
        self.key_info.setVisible(True)

    def values(self):
        key = self.key.text().strip()
        if key:
            api_key = key
        elif self.clear_key.isChecked():
            api_key = ''
        else:
            api_key = None  # не менять
        return {
            'base_url': self.base_url.text().strip(),
            'api_key': api_key,
            'contact': self.contact.text().strip(),
            'timeout_seconds': self.timeout.value(),
            'retry_count': self.retries.value(),
            'enabled': self.enabled.isChecked(),
        }

    def save(self) -> bool:
        code = self._current
        values = self.values()
        ok = self.win.act(lambda: self.gw.save_external_service(code, values), 'Настройки API сохранены')
        if ok:
            self._reload_items()
        return bool(ok)

    def check(self):
        """Сохраняет значения и выполняет тестовый запрос к сервису (SRS 4.4 REC)."""
        if not self.save():
            return
        code = self._current
        try:
            outcome = self.gw.test_external_service(code)
        except Exception as error:
            self.win.report_error(error)
            return
        if outcome.get('ok'):
            set_hint(self.result, f"Подключение работает: {outcome.get('ms')} мс, ответ {outcome.get('status')}.", err=False)
        else:
            set_hint(self.result, f"Не работает: {outcome.get('message')} (HTTP {outcome.get('status') or '—'}, {outcome.get('ms')} мс)")
        mark_invalid(self.base_url, False)
