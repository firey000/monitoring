"""Модальные окна: товар, магазин, цена, роль, отчёт, регистрация и подтверждения.

Списки для выпадающих полей передаются в окно параметрами: диалоги не обращаются к данным сами.
"""

from ..timeutil import moscow_today

from PySide6.QtCore import QDate
from PySide6.QtWidgets import (
    QCheckBox, QComboBox, QDateEdit, QDialog, QDialogButtonBox, QFormLayout, QLabel, QLineEdit,
    QPushButton, QVBoxLayout,
)

ROLE_NAMES = {'administrator': 'Администратор', 'operator': 'Оператор',
              'analyst': 'Аналитик', 'viewer': 'Наблюдатель'}


def set_hint(label, text, err=True):
    label.setText(text)
    label.setStyleSheet(('color:#d64545;' if err else 'color:#17693a;') + 'font-size:12px;')


def mark_invalid(widget, bad):
    widget.setStyleSheet('border:1px solid #d64545; background:#fff5f5;' if bad else '')


def dialog_buttons(save_text='Сохранить'):
    bb = QDialogButtonBox(QDialogButtonBox.StandardButton.Cancel | QDialogButtonBox.StandardButton.Save)
    bb.button(QDialogButtonBox.StandardButton.Cancel).setText('Отмена')
    bb.button(QDialogButtonBox.StandardButton.Save).setText(save_text)
    return bb


class ProductDialog(QDialog):
    def __init__(self, parent, prod=None, categories=(), units=('шт.', 'кг', 'л', 'упак.')):
        super().__init__(parent)
        self.setWindowTitle('Изменение товара' if prod else 'Новый товар')
        self.setMinimumWidth(480)
        categories = list(categories) or ['Прочее']
        p = prod or {'name': '', 'cat': categories[0], 'unit': units[0]}
        form = QFormLayout()
        self.name = QLineEdit(p['name'])
        self.name.textChanged.connect(self.validate)
        self.name_h = QLabel()
        self.name_h.setObjectName('hint')
        self.cat = QComboBox()
        self.cat.addItems(categories)
        self.cat.setCurrentText(p['cat'])
        self.unit = QComboBox()
        self.unit.addItems(list(units))
        self.unit.setCurrentText(p['unit'])
        form.addRow('Название *', self.name)
        form.addRow('', self.name_h)
        form.addRow('Категория', self.cat)
        form.addRow('Единица', self.unit)
        self.bb = dialog_buttons()
        self.bb.accepted.connect(self.try_accept)
        self.bb.rejected.connect(self.reject)
        lay = QVBoxLayout(self)
        lay.addLayout(form)
        lay.addWidget(self.bb)
        self.validate()

    def validate(self):
        ok = 3 <= len(self.name.text().strip()) <= 120
        mark_invalid(self.name, not ok)
        set_hint(self.name_h, 'Ок' if ok else 'Название: от 3 до 120 символов', err=not ok)
        return ok

    def data(self):
        return {'name': self.name.text().strip(), 'cat': self.cat.currentText(), 'unit': self.unit.currentText()}

    def try_accept(self):
        if self.validate():
            self.accept()


class StoreDialog(QDialog):
    def __init__(self, parent, store=None, prefill=None, districts=()):
        super().__init__(parent)
        self.setWindowTitle('Изменение магазина' if store else 'Новый магазин')
        self.setMinimumWidth(560)
        s = store or prefill or {'name': '', 'addr': '', 'district': (districts[0] if districts else ''), 'lat': '', 'lon': '', 'src': 'вручную'}
        lay = QVBoxLayout(self)
        if s.get('src') == 'OpenStreetMap Nominatim':
            note = QLabel('Данные получены из OpenStreetMap Nominatim — проверьте и сохраните.')
            note.setObjectName('hint')
            lay.addWidget(note)
        form = QFormLayout()
        self.name = QLineEdit(s.get('name', ''))
        self.addr = QLineEdit(s.get('addr', ''))
        self.district = QComboBox()
        self.district.addItems(list(districts))
        self.district.setCurrentText(s.get('district', ''))
        self.lat = QLineEdit('' if s.get('lat') in (None, '') else str(s['lat']))
        self.lon = QLineEdit('' if s.get('lon') in (None, '') else str(s['lon']))
        self.msg = QLabel()
        self.msg.setObjectName('hint')
        for w in (self.name, self.addr, self.lat, self.lon):
            w.textChanged.connect(self.validate)
        form.addRow('Название *', self.name)
        form.addRow('Адрес *', self.addr)
        form.addRow('Район *', self.district)
        form.addRow('Широта (59–70)', self.lat)
        form.addRow('Долгота (45–66)', self.lon)
        lay.addLayout(form)
        lay.addWidget(self.msg)
        self.bb = dialog_buttons()
        self.bb.accepted.connect(self.try_accept)
        self.bb.rejected.connect(self.reject)
        lay.addWidget(self.bb)
        self.validate()

    def _num_ok(self, text, lo, hi):
        if not text.strip():
            return True
        try:
            return lo <= float(text.replace(',', '.')) <= hi
        except ValueError:
            return False

    def validate(self):
        ok = True
        ok &= len(self.name.text().strip()) >= 3
        ok &= len(self.addr.text().strip()) >= 5
        ok &= self._num_ok(self.lat.text(), 59, 70)
        ok &= self._num_ok(self.lon.text(), 45, 66)
        mark_invalid(self.lat, not self._num_ok(self.lat.text(), 59, 70))
        mark_invalid(self.lon, not self._num_ok(self.lon.text(), 45, 66))
        set_hint(self.msg, 'Ок' if ok else 'Проверьте название, адрес и координаты', err=not ok)
        self.bb.button(QDialogButtonBox.StandardButton.Save).setEnabled(ok)
        return ok

    def try_accept(self):
        if self.validate():
            self.accept()

    def data(self):
        def num(t):
            return float(t.replace(',', '.')) if t.strip() else None
        return {'name': self.name.text().strip(), 'addr': self.addr.text().strip(),
                'district': self.district.currentText(), 'lat': num(self.lat.text()), 'lon': num(self.lon.text())}


class PriceDialog(QDialog):
    def __init__(self, parent, price=None, products=(), stores=()):
        """products, stores — списки (id, название) для выпадающих полей. Период выбирается по дате."""
        super().__init__(parent)
        self.setWindowTitle('Изменение цены' if price else 'Новое наблюдение цены')
        self.setMinimumWidth(560)
        today = moscow_today().isoformat()
        p = price or {'product': products[0][0], 'store': stores[0][0],
                      'price': '', 'promo': False, 'date': f'{today} 12:00:00'}
        form = QFormLayout()
        self.product = QComboBox()
        for pid, name in products:
            self.product.addItem(name, pid)
        self.product.setCurrentIndex(self.product.findData(p['product']))
        self.store = QComboBox()
        for sid, name in stores:
            self.store.addItem(name, sid)
        self.store.setCurrentIndex(self.store.findData(p['store']))
        self.price = QLineEdit('' if p['price'] == '' else f"{p['price']:.2f}")
        self.price.textChanged.connect(self.validate)
        self.price_h = QLabel()
        self.price_h.setObjectName('hint')
        self.date = QDateEdit(QDate.fromString(p['date'][:10], 'yyyy-MM-dd'))
        self.date.setCalendarPopup(True)
        self.promo = QCheckBox('Акционная цена')
        self.promo.setChecked(p['promo'])
        form.addRow('Товар *', self.product)
        form.addRow('Магазин *', self.store)
        form.addRow('Цена, ₽ *', self.price)
        form.addRow('', self.price_h)
        form.addRow('Дата наблюдения *', self.date)
        form.addRow('', self.promo)
        note = QLabel('Дубликат (товар + магазин + период + дата) будет отвергнут сервером.')
        note.setObjectName('hint')
        self.bb = dialog_buttons()
        self.bb.accepted.connect(self.try_accept)
        self.bb.rejected.connect(self.reject)
        lay = QVBoxLayout(self)
        lay.addLayout(form)
        lay.addWidget(note)
        lay.addWidget(self.bb)
        self.validate()

    def validate(self):
        try:
            v = float(self.price.text().replace(',', '.'))
            ok = 0.01 <= v <= 100000
        except ValueError:
            ok = False
        mark_invalid(self.price, not ok)
        set_hint(self.price_h, 'Ок' if ok else 'Цена должна быть от 0,01 до 100 000', err=not ok)
        self.bb.button(QDialogButtonBox.StandardButton.Save).setEnabled(ok)
        return ok

    def try_accept(self):
        if self.validate():
            self.accept()

    def data(self):
        return {'product': self.product.currentData(), 'store': self.store.currentData(),
                'price': float(self.price.text().replace(',', '.')),
                'promo': self.promo.isChecked(), 'date': self.date.date().toString('yyyy-MM-dd') + ' 12:00:00'}


class RoleDialog(QDialog):
    def __init__(self, parent, user):
        super().__init__(parent)
        self.setWindowTitle(f'Роль пользователя: {user["login"]}')
        lay = QVBoxLayout(self)
        form = QFormLayout()
        self.role = QComboBox()
        for k, v in ROLE_NAMES.items():
            self.role.addItem(v, k)
        self.role.setCurrentIndex(self.role.findData(user['role']))
        form.addRow('Роль', self.role)
        lay.addLayout(form)
        self._user = user
        hint = QLabel('Смена роли вступает в силу при следующем входе пользователя.')
        hint.setObjectName('hint')
        lay.addWidget(hint)
        bb = dialog_buttons()
        bb.accepted.connect(self.accept)
        bb.rejected.connect(self.reject)
        lay.addWidget(bb)

    def data(self):
        return {'login': self._user['login'], 'role': self.role.currentData()}


class ConfirmDialog(QDialog):
    def __init__(self, parent, title, text, ok_text='Подтвердить', danger=False):
        super().__init__(parent)
        self.setWindowTitle(title)
        self.setMinimumWidth(420)
        lay = QVBoxLayout(self)
        lbl = QLabel(text)
        lbl.setWordWrap(True)
        lay.addWidget(lbl)
        bb = QDialogButtonBox(QDialogButtonBox.StandardButton.Cancel)
        bb.button(QDialogButtonBox.StandardButton.Cancel).setText('Отмена')
        ok = QPushButton(ok_text)
        ok.setObjectName('danger' if danger else 'primary')
        bb.addButton(ok, QDialogButtonBox.ButtonRole.AcceptRole)
        bb.accepted.connect(self.accept)
        bb.rejected.connect(self.reject)
        lay.addWidget(bb)


class ReportDialog(QDialog):
    def __init__(self, parent, default_name):
        super().__init__(parent)
        self.setWindowTitle('Сохранить отчёт')
        self.setMinimumWidth(420)
        lay = QVBoxLayout(self)
        form = QFormLayout()
        self.name = QLineEdit(default_name)
        form.addRow('Название *', self.name)
        lay.addLayout(form)
        note = QLabel('Сохраняются параметры сравнения, а не копия таблицы.')
        note.setObjectName('hint')
        lay.addWidget(note)
        bb = dialog_buttons()
        bb.accepted.connect(self.accept)
        bb.rejected.connect(self.reject)
        lay.addWidget(bb)


class RegisterDialog(QDialog):
    def __init__(self, parent):
        super().__init__(parent)
        self.setWindowTitle('Регистрация')
        self.setMinimumWidth(420)
        lay = QVBoxLayout(self)
        form = QFormLayout()
        self.login = QLineEdit()
        self.password = QLineEdit()
        self.password.setEchoMode(QLineEdit.EchoMode.Password)
        form.addRow('Логин *', self.login)
        form.addRow('Пароль *', self.password)
        lay.addLayout(form)
        note = QLabel('Пароль не менее 8 символов, хранится в виде Argon2-хеша.\n'
                      'Новый аккаунт получает роль «Наблюдатель» (viewer).')
        note.setObjectName('hint')
        lay.addWidget(note)
        bb = dialog_buttons()
        bb.accepted.connect(self.try_accept)
        bb.rejected.connect(self.reject)
        lay.addWidget(bb)

    def data(self):
        return {'login': self.login.text().strip(), 'password': self.password.text()}

    def try_accept(self):
        if len(self.login.text().strip()) < 3:
            self.login.setFocus()
            return
        if len(self.password.text()) < 8:
            self.password.setFocus()
            return
        self.accept()


class AccessDialog(QDialog):
    """Ограничение входа по IP и устройствам, имя пользователя (SRS 4.1 и 4.2 REC)."""

    def __init__(self, parent, settings):
        super().__init__(parent)
        import ipaddress
        from PySide6.QtWidgets import QPlainTextEdit, QCheckBox as _Check, QGroupBox
        self._ipaddress = ipaddress
        self.setWindowTitle(f'Доступ пользователя: {settings["login"]}')
        self.setMinimumWidth(560)
        lay = QVBoxLayout(self)
        form = QFormLayout()
        self.full_name = QLineEdit(settings.get('full_name') or '')
        self.full_name.setMaxLength(150)
        form.addRow('Имя', self.full_name)
        lay.addLayout(form)

        ip_box = QGroupBox('Разрешённые IP-адреса и сети')
        ip_lay = QVBoxLayout(ip_box)
        self.ip_edit = QPlainTextEdit('\n'.join(settings.get('ip_rules') or []))
        self.ip_edit.setPlaceholderText('Например: 192.168.1.0/24, 10.0.0.5\nКаждый адрес или сеть — с новой строки')
        self.ip_edit.setFixedHeight(80)
        ip_lay.addWidget(self.ip_edit)
        self.ip_hint = QLabel('')
        ip_lay.addWidget(self.ip_hint)
        lay.addWidget(ip_box)

        dev_box = QGroupBox('Устройства, с которых разрешён вход')
        dev_lay = QVBoxLayout(dev_box)
        self._device_checks = []
        devices = settings.get('devices') or []
        if not devices:
            dev_lay.addWidget(QLabel('Пользователь ещё не входил ни с одного устройства.'))
        for d in devices:
            text = f'{d["device_id"][:12]}…  IP {d.get("last_ip") or "—"}  (последний вход {str(d.get("last_seen") or "")[:16].replace("T", " ")})'
            check = _Check(text)
            check.setChecked(bool(d.get('allowed')))
            check.setProperty('device_id', d['device_id'])
            dev_lay.addWidget(check)
            self._device_checks.append(check)
        lay.addWidget(dev_box)

        hint = QLabel('Пустой список IP — вход с любого адреса. Если отмечено хотя бы одно устройство, '
                      'вход возможен только с отмеченных. Изменения действуют со следующего входа.')
        hint.setObjectName('hint')
        hint.setWordWrap(True)
        lay.addWidget(hint)
        self.bb = dialog_buttons()
        self.bb.accepted.connect(self.accept)
        self.bb.rejected.connect(self.reject)
        lay.addWidget(self.bb)
        self.ip_edit.textChanged.connect(self.validate)
        self.full_name.textChanged.connect(self.validate)
        self.validate()

    def _ip_lines(self):
        raw = self.ip_edit.toPlainText().replace(',', '\n')
        return [line.strip() for line in raw.splitlines() if line.strip()]

    def validate(self):
        bad = []
        for item in self._ip_lines():
            try:
                self._ipaddress.ip_network(item, strict=False)
            except ValueError:
                bad.append(item)
        mark_invalid(self.ip_edit, bool(bad))
        ok = not bad and bool(self.full_name.text().strip())
        if bad:
            set_hint(self.ip_hint, 'Не адрес и не сеть: ' + ', '.join(bad[:3]))
        else:
            set_hint(self.ip_hint, '', err=False)
        mark_invalid(self.full_name, not self.full_name.text().strip())
        self.bb.button(QDialogButtonBox.StandardButton.Save).setEnabled(ok)
        return ok

    def data(self):
        return {
            'full_name': self.full_name.text().strip(),
            'ip_rules': self._ip_lines(),
            'device_rules': [c.property('device_id') for c in self._device_checks if c.isChecked()],
        }


class PasswordDialog(QDialog):
    """Сброс пароля администратором: новый пароль и повтор (SRS 4.2 REC)."""

    def __init__(self, parent, login):
        super().__init__(parent)
        self.setWindowTitle(f'Сброс пароля: {login}')
        self.setMinimumWidth(420)
        lay = QVBoxLayout(self)
        form = QFormLayout()
        self.password = QLineEdit()
        self.password.setEchoMode(QLineEdit.EchoMode.Password)
        self.repeat = QLineEdit()
        self.repeat.setEchoMode(QLineEdit.EchoMode.Password)
        form.addRow('Новый пароль', self.password)
        form.addRow('Повторите пароль', self.repeat)
        lay.addLayout(form)
        self.hint = QLabel('')
        lay.addWidget(self.hint)
        note = QLabel('После сброса все действующие сеансы пользователя завершатся. Передайте пароль пользователю лично.')
        note.setObjectName('hint')
        note.setWordWrap(True)
        lay.addWidget(note)
        self.bb = dialog_buttons('Сбросить пароль')
        self.bb.accepted.connect(self.accept)
        self.bb.rejected.connect(self.reject)
        lay.addWidget(self.bb)
        self.password.textChanged.connect(self.validate)
        self.repeat.textChanged.connect(self.validate)
        self.validate()

    def validate(self):
        p, r = self.password.text(), self.repeat.text()
        if p and len(p) < 8:
            text = 'Пароль должен содержать не менее 8 символов.'
        elif r and p != r:
            text = 'Пароли не совпадают.'
        else:
            text = ''
        mark_invalid(self.password, bool(p) and len(p) < 8)
        mark_invalid(self.repeat, bool(r) and p != r)
        set_hint(self.hint, text)
        ok = len(p) >= 8 and p == r
        self.bb.button(QDialogButtonBox.StandardButton.Save).setEnabled(ok)
        return ok

    def data(self):
        return self.password.text()


class DistrictDialog(QDialog):
    """Создание и изменение района (SRS 4.3 REC: CRUD из интерфейса)."""

    def __init__(self, parent, district=None):
        super().__init__(parent)
        self.setWindowTitle('Изменение района' if district else 'Новый район')
        self.setMinimumWidth(420)
        d = district or {'name': '', 'type': ''}
        lay = QVBoxLayout(self)
        form = QFormLayout()
        self.name = QLineEdit(d.get('name') or '')
        self.name.setMaxLength(120)
        self.type = QLineEdit(d.get('type') or '')
        self.type.setMaxLength(50)
        self.type.setPlaceholderText('например: городской округ, муниципальный район')
        self.name_h = QLabel()
        self.name_h.setObjectName('hint')
        form.addRow('Название *', self.name)
        form.addRow('', self.name_h)
        form.addRow('Тип *', self.type)
        lay.addLayout(form)
        self.bb = dialog_buttons()
        self.bb.accepted.connect(self.try_accept)
        self.bb.rejected.connect(self.reject)
        lay.addWidget(self.bb)
        self.name.textChanged.connect(self.validate)
        self.type.textChanged.connect(self.validate)
        self.validate()

    def validate(self):
        ok_name = 2 <= len(self.name.text().strip()) <= 120
        ok_type = bool(self.type.text().strip())
        mark_invalid(self.name, not ok_name)
        mark_invalid(self.type, not ok_type)
        set_hint(self.name_h, 'Ок' if ok_name else 'Название: от 2 до 120 символов', err=not ok_name)
        return ok_name and ok_type

    def data(self):
        return {'name': self.name.text().strip(), 'district_type': self.type.text().strip()}

    def try_accept(self):
        if self.validate():
            self.accept()
