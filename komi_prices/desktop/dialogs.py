"""Модальные окна: товар, магазин, цена, роль, отчёт, регистрация и подтверждения.

Списки для выпадающих полей передаются в окно параметрами: диалоги не обращаются к данным сами.
"""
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
    def __init__(self, parent, price=None, products=(), stores=(), periods=()):
        """products, stores, periods — списки (id, название) для выпадающих полей."""
        super().__init__(parent)
        self.setWindowTitle('Изменение цены' if price else 'Новое наблюдение цены')
        self.setMinimumWidth(560)
        p = price or {'product': products[0][0], 'store': stores[0][0],
                      'period': periods[0][0], 'price': '', 'promo': False, 'date': '2026-10-30 12:00:00'}
        form = QFormLayout()
        self.product = QComboBox()
        for pid, name in products:
            self.product.addItem(name, pid)
        self.product.setCurrentIndex(self.product.findData(p['product']))
        self.store = QComboBox()
        for sid, name in stores:
            self.store.addItem(name, sid)
        self.store.setCurrentIndex(self.store.findData(p['store']))
        self.period = QComboBox()
        for pid, name in periods:
            self.period.addItem(name, pid)
        self.period.setCurrentIndex(self.period.findData(p['period']))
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
        form.addRow('Период *', self.period)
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
                'period': self.period.currentData(), 'price': float(self.price.text().replace(',', '.')),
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
