from __future__ import annotations

import csv
from datetime import date, datetime
from decimal import Decimal
from pathlib import Path
from typing import Any

from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QCloseEvent
from PySide6.QtWidgets import (
    QAbstractItemView,
    QCheckBox,
    QComboBox,
    QDateEdit,
    QDateTimeEdit,
    QDialog,
    QDoubleSpinBox,
    QFileDialog,
    QFormLayout,
    QFrame,
    QHBoxLayout,
    QHeaderView,
    QInputDialog,
    QLabel,
    QLineEdit,
    QMainWindow,
    QMessageBox,
    QPlainTextEdit,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QStackedWidget,
    QTableWidget,
    QTableWidgetItem,
    QTabWidget,
    QVBoxLayout,
    QWidget,
)

from ..auth import User
from ..repository import Repository
from .external_pages import ExternalStoresPage, MapPage
from .styles import APP_STYLE


def _combo_items(
    combo: QComboBox,
    rows: list[dict[str, Any]],
    label_key: str,
    id_key: str,
    include_all: bool = False,
) -> None:
    combo.clear()
    if include_all:
        combo.addItem("Все", None)
    for row in rows:
        combo.addItem(str(row[label_key]), row[id_key])


def _table(headers: list[str]) -> QTableWidget:
    table = QTableWidget(0, len(headers))
    table.setHorizontalHeaderLabels(headers)
    table.setAlternatingRowColors(True)
    table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
    table.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
    table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
    table.verticalHeader().setVisible(False)
    table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Stretch)
    table.setSortingEnabled(True)
    return table


def _set_cell(table: QTableWidget, row: int, column: int, value: Any) -> QTableWidgetItem:
    if value is None:
        text = "—"
    elif isinstance(value, Decimal):
        text = f"{value:,.2f}".replace(",", " ")
    elif isinstance(value, datetime):
        text = value.strftime("%d.%m.%Y %H:%M")
    elif isinstance(value, date):
        text = value.strftime("%d.%m.%Y")
    elif isinstance(value, bool):
        text = "Да" if value else "Нет"
    else:
        text = str(value)
    item = QTableWidgetItem(text)
    table.setItem(row, column, item)
    return item


def _selected_id(table: QTableWidget) -> int | None:
    row = table.currentRow()
    if row < 0 or table.item(row, 0) is None:
        return None
    value = table.item(row, 0).data(Qt.ItemDataRole.UserRole)
    return int(value) if value is not None else None


class MetricCard(QFrame):
    def __init__(self, title: str):
        super().__init__()
        self.setObjectName("metricCard")
        layout = QVBoxLayout(self)
        layout.setContentsMargins(18, 15, 18, 15)
        self.value = QLabel("—")
        self.value.setObjectName("metricValue")
        self.title = QLabel(title)
        self.title.setObjectName("metricTitle")
        layout.addWidget(self.value)
        layout.addWidget(self.title)


class DashboardPage(QWidget):
    def __init__(self, repository: Repository):
        super().__init__()
        self.repository = repository
        layout = QVBoxLayout(self)
        layout.setContentsMargins(4, 4, 4, 4)
        title = QLabel("Обзор")
        title.setObjectName("pageTitle")
        subtitle = QLabel("Состояние базы данных и основных разделов проекта")
        subtitle.setObjectName("pageSubtitle")
        layout.addWidget(title)
        layout.addWidget(subtitle)

        self.cards: dict[str, MetricCard] = {
            "products": MetricCard("Активные товары"),
            "stores": MetricCard("Активные магазины"),
            "observations": MetricCard("Наблюдения цен"),
            "imports": MetricCard("Пакеты импорта"),
            "districts": MetricCard("Районы"),
        }
        card_row = QHBoxLayout()
        card_row.setSpacing(12)
        for card in self.cards.values():
            card_row.addWidget(card, 1)
        layout.addLayout(card_row)

        surface = QFrame()
        surface.setObjectName("surface")
        surface_layout = QVBoxLayout(surface)
        heading = QLabel("Рабочий процесс")
        heading.setStyleSheet("font-size: 14pt; font-weight: 700;")
        message = QLabel(
            "Загрузите ценовые наблюдения из CSV, сравните цены в магазинах "
            "и сохраните параметры отчёта. Действия пользователей записываются "
            "в журнал аудита."
        )
        message.setWordWrap(True)
        message.setObjectName("pageSubtitle")
        surface_layout.addWidget(heading)
        surface_layout.addWidget(message)
        layout.addWidget(surface)
        layout.addStretch(1)

    def refresh(self) -> None:
        for key, value in self.repository.dashboard().items():
            self.cards[key].value.setText(f"{value:,}".replace(",", " "))


class PriceEditorDialog(QDialog):
    def __init__(
        self,
        repository: Repository,
        initial: dict[str, Any] | None = None,
    ):
        super().__init__()
        self.setWindowTitle("Ценовое наблюдение")
        self.setMinimumWidth(460)
        self.repository = repository
        self.initial = initial or {}

        layout = QVBoxLayout(self)
        form = QFormLayout()
        form.setSpacing(11)
        self.product_combo = QComboBox()
        products = repository.products()
        _combo_items(
            self.product_combo,
            products,
            "name",
            "product_id",
        )
        self.store_combo = QComboBox()
        _combo_items(self.store_combo, repository.stores(), "name", "store_id")
        self.period_combo = QComboBox()
        _combo_items(
            self.period_combo,
            repository.periods(),
            "label",
            "period_id",
        )
        self.source_combo = QComboBox()
        _combo_items(self.source_combo, repository.sources(), "name", "source_id")

        self.price_input = QDoubleSpinBox()
        self.price_input.setRange(0, 99_999_999)
        self.price_input.setDecimals(2)
        self.price_input.setSuffix(" ₽")

        self.observed_input = QDateTimeEdit()
        self.observed_input.setCalendarPopup(True)
        self.observed_input.setDisplayFormat("dd.MM.yyyy HH:mm")
        self.observed_input.setDateTime(datetime.now())

        form.addRow("Товар", self.product_combo)
        form.addRow("Магазин", self.store_combo)
        form.addRow("Период", self.period_combo)
        form.addRow("Источник", self.source_combo)
        form.addRow("Цена", self.price_input)
        form.addRow("Дата наблюдения", self.observed_input)
        layout.addLayout(form)

        self.promo_combo = QComboBox()
        self.promo_combo.addItem("Обычная цена", False)
        self.promo_combo.addItem("Акционная цена", True)
        form.addRow("Тип цены", self.promo_combo)

        buttons = QHBoxLayout()
        buttons.addStretch(1)
        cancel = QPushButton("Отмена")
        save = QPushButton("Сохранить")
        save.setObjectName("primaryButton")
        cancel.clicked.connect(self.reject)
        save.clicked.connect(self._accept_if_valid)
        buttons.addWidget(cancel)
        buttons.addWidget(save)
        layout.addLayout(buttons)

        self._restore_initial()

    def _restore_initial(self) -> None:
        fields = (
            ("product_combo", "product_id"),
            ("store_combo", "store_id"),
            ("period_combo", "period_id"),
            ("source_combo", "source_id"),
        )
        for combo_name, key in fields:
            value = self.initial.get(key)
            combo = getattr(self, combo_name)
            index = combo.findData(value)
            if index >= 0:
                combo.setCurrentIndex(index)
        if self.initial:
            self.price_input.setValue(float(self.initial["price_value"]))
            observed_at = self.initial["observed_at"]
            if isinstance(observed_at, datetime):
                self.observed_input.setDateTime(observed_at)
            promo_index = self.promo_combo.findData(
                bool(self.initial["is_promotional"])
            )
            if promo_index >= 0:
                self.promo_combo.setCurrentIndex(promo_index)

    def _accept_if_valid(self) -> None:
        if any(
            combo.currentData() is None
            for combo in (
                self.product_combo,
                self.store_combo,
                self.period_combo,
                self.source_combo,
            )
        ):
            QMessageBox.warning(
                self,
                "Не хватает данных",
                "Для добавления цены нужны товары, магазины, периоды и источники.",
            )
            return
        self.accept()

    def values(self) -> dict[str, Any]:
        observed_at = self.observed_input.dateTime().toPython()
        if observed_at.tzinfo is not None:
            observed_at = observed_at.replace(tzinfo=None)
        return {
            "product_id": self.product_combo.currentData(),
            "store_id": self.store_combo.currentData(),
            "period_id": self.period_combo.currentData(),
            "source_id": self.source_combo.currentData(),
            "price_value": Decimal(str(self.price_input.value())),
            "is_promotional": bool(self.promo_combo.currentData()),
            "observed_at": observed_at,
        }


class PricesPage(QWidget):
    def __init__(self, repository: Repository, user: User):
        super().__init__()
        self.repository = repository
        self.user = user
        root = QVBoxLayout(self)
        root.setContentsMargins(4, 4, 4, 4)
        title = QLabel("Ценовые наблюдения")
        title.setObjectName("pageTitle")
        subtitle = QLabel("История зафиксированных цен по товарам и торговым точкам")
        subtitle.setObjectName("pageSubtitle")
        root.addWidget(title)
        root.addWidget(subtitle)

        filters = QHBoxLayout()
        self.search = QLineEdit()
        self.search.setPlaceholderText("Поиск по товару, магазину или району")
        self.product_filter = QComboBox()
        self.product_filter.setMinimumWidth(170)
        self.district_filter = QComboBox()
        self.district_filter.setMinimumWidth(150)
        _combo_items(self.product_filter, repository.products(), "name", "product_id", True)
        _combo_items(
            self.district_filter, repository.districts(), "name", "district_id", True
        )
        apply_filters = QPushButton("Применить")
        apply_filters.clicked.connect(self.refresh)
        self.search.returnPressed.connect(self.refresh)
        filters.addWidget(self.search, 2)
        filters.addWidget(self.product_filter, 1)
        filters.addWidget(self.district_filter, 1)
        filters.addWidget(apply_filters)
        root.addLayout(filters)

        actions = QHBoxLayout()
        self.add_button = QPushButton("Добавить цену")
        self.add_button.setObjectName("primaryButton")
        self.edit_button = QPushButton("Изменить")
        self.delete_button = QPushButton("Удалить")
        self.refresh_button = QPushButton("Обновить")
        self.add_button.clicked.connect(self.add_price)
        self.edit_button.clicked.connect(self.edit_price)
        self.delete_button.clicked.connect(self.delete_price)
        self.refresh_button.clicked.connect(self.refresh)
        actions.addWidget(self.add_button)
        actions.addWidget(self.edit_button)
        if user.is_admin:
            actions.addWidget(self.delete_button)
        actions.addStretch(1)
        actions.addWidget(self.refresh_button)
        root.addLayout(actions)

        self.table = _table(
            ["ID", "Товар", "Магазин", "Район", "Период", "Цена", "Акция", "Наблюдение"]
        )
        self.table.setColumnHidden(0, True)
        self.table.doubleClicked.connect(self.edit_price)
        root.addWidget(self.table, 1)
        self.status = QLabel("")
        self.status.setObjectName("hint")
        root.addWidget(self.status)

        if not user.can_edit_prices:
            self.add_button.hide()
            self.edit_button.hide()
        self.refresh()

    def refresh(self) -> None:
        rows = self.repository.list_prices(
            search=self.search.text(),
            product_id=self.product_filter.currentData(),
            district_id=self.district_filter.currentData(),
        )
        self.table.setSortingEnabled(False)
        self.table.setRowCount(len(rows))
        for index, row in enumerate(rows):
            id_item = _set_cell(self.table, index, 0, row["price_id"])
            id_item.setData(Qt.ItemDataRole.UserRole, row["price_id"])
            _set_cell(self.table, index, 1, row["product_name"])
            _set_cell(self.table, index, 2, row["store_name"])
            _set_cell(self.table, index, 3, row["district_name"])
            _set_cell(self.table, index, 4, row["period_label"])
            _set_cell(self.table, index, 5, row["price_value"])
            _set_cell(self.table, index, 6, row["is_promotional"])
            _set_cell(self.table, index, 7, row["observed_at"])
        self.table.setSortingEnabled(True)
        self.status.setText(f"Показано записей: {len(rows)} (максимум 500)")

    def add_price(self) -> None:
        dialog = PriceEditorDialog(self.repository)
        if dialog.exec() != QDialog.DialogCode.Accepted:
            return
        try:
            self.repository.save_price(self.user.user_id, dialog.values())
            self.refresh()
            self.status.setText("Ценовое наблюдение сохранено.")
        except Exception as error:
            QMessageBox.critical(self, "Не удалось сохранить", str(error))

    def edit_price(self, *_args: Any) -> None:
        price_id = _selected_id(self.table)
        if price_id is None or not self.user.can_edit_prices:
            return
        initial = self.repository.price(price_id)
        if initial is None:
            self.refresh()
            return
        dialog = PriceEditorDialog(self.repository, initial)
        if dialog.exec() != QDialog.DialogCode.Accepted:
            return
        try:
            self.repository.save_price(
                self.user.user_id, dialog.values(), price_id=price_id
            )
            self.refresh()
            self.status.setText("Ценовое наблюдение обновлено.")
        except Exception as error:
            QMessageBox.critical(self, "Не удалось сохранить", str(error))

    def delete_price(self) -> None:
        price_id = _selected_id(self.table)
        if price_id is None or not self.user.is_admin:
            return
        answer = QMessageBox.question(
            self,
            "Удалить наблюдение?",
            "Запись будет удалена из истории цен. Действие останется в журнале аудита.",
        )
        if answer != QMessageBox.StandardButton.Yes:
            return
        try:
            self.repository.delete_price(self.user.user_id, price_id)
            self.refresh()
            self.status.setText("Наблюдение удалено.")
        except Exception as error:
            QMessageBox.critical(self, "Не удалось удалить", str(error))


class ImportPage(QWidget):
    def __init__(self, repository: Repository, user: User):
        super().__init__()
        self.repository = repository
        self.user = user
        self.selected_file: Path | None = None
        root = QVBoxLayout(self)
        root.setContentsMargins(4, 4, 4, 4)
        title = QLabel("Импорт и экспорт")
        title.setObjectName("pageTitle")
        subtitle = QLabel("Загрузка цен из CSV и выгрузка истории наблюдений")
        subtitle.setObjectName("pageSubtitle")
        root.addWidget(title)
        root.addWidget(subtitle)

        surface = QFrame()
        surface.setObjectName("surface")
        form = QFormLayout(surface)
        form.setContentsMargins(18, 18, 18, 18)
        form.setSpacing(12)
        self.source_combo = QComboBox()
        _combo_items(self.source_combo, repository.sources(), "name", "source_id")
        self.file_label = QLabel("Файл не выбран")
        self.file_label.setWordWrap(True)
        choose = QPushButton("Выбрать CSV…")
        choose.clicked.connect(self.choose_file)
        file_row = QHBoxLayout()
        file_row.addWidget(self.file_label, 1)
        file_row.addWidget(choose)
        form.addRow("Источник пакета импорта", self.source_combo)
        form.addRow("CSV-файл", file_row)
        root.addWidget(surface)

        buttons = QHBoxLayout()
        self.import_button = QPushButton("Проверить и импортировать")
        self.import_button.setObjectName("primaryButton")
        self.export_button = QPushButton("Экспортировать цены в CSV…")
        self.template_button = QPushButton("Сохранить шаблон CSV…")
        self.import_button.clicked.connect(self.import_file)
        self.export_button.clicked.connect(self.export_file)
        self.template_button.clicked.connect(self.save_template)
        buttons.addWidget(self.import_button)
        buttons.addWidget(self.export_button)
        buttons.addWidget(self.template_button)
        buttons.addStretch(1)
        root.addLayout(buttons)

        hint = QLabel(
            "Ожидаемые столбцы: product_id, store_id, period_id, source_id, "
            "price_value, observed_at, is_promotional. Разделитель — точка с "
            "запятой или запятая; десятичная запятая поддерживается."
        )
        hint.setWordWrap(True)
        hint.setObjectName("hint")
        root.addWidget(hint)

        self.log = QPlainTextEdit()
        self.log.setReadOnly(True)
        self.log.setPlaceholderText("Здесь появятся результат импорта и ошибки строк.")
        root.addWidget(self.log, 1)
        if not user.can_edit_prices:
            self.import_button.setEnabled(False)

    def choose_file(self) -> None:
        filename, _ = QFileDialog.getOpenFileName(
            self, "Выберите файл с ценами", "", "CSV (*.csv);;Все файлы (*)"
        )
        if filename:
            self.selected_file = Path(filename)
            self.file_label.setText(filename)
            self.log.setPlainText("Файл выбран. После импорта появится отчёт по строкам.")

    def import_file(self) -> None:
        if not self.user.can_edit_prices:
            return
        if self.selected_file is None:
            QMessageBox.information(self, "Выберите файл", "Сначала выберите CSV-файл.")
            return
        source_id = self.source_combo.currentData()
        if source_id is None:
            QMessageBox.warning(self, "Нет источников", "Добавьте активный источник данных.")
            return
        self.import_button.setEnabled(False)
        try:
            batch_id, loaded, failed, errors = self.repository.import_prices(
                self.user.user_id, int(source_id), self.selected_file
            )
            summary = (
                f"Пакет импорта №{batch_id}\n"
                f"Загружено строк: {loaded}\n"
                f"Ошибок: {failed}\n"
            )
            if errors:
                summary += "\n" + "\n".join(errors[:200])
                if len(errors) > 200:
                    summary += f"\n…и ещё {len(errors) - 200} ошибок."
            self.log.setPlainText(summary)
        except Exception as error:
            QMessageBox.critical(self, "Ошибка импорта", str(error))
        finally:
            self.import_button.setEnabled(self.user.can_edit_prices)

    def export_file(self) -> None:
        filename, _ = QFileDialog.getSaveFileName(
            self, "Сохранить экспорт цен", "price_observations.csv", "CSV (*.csv)"
        )
        if not filename:
            return
        if not filename.lower().endswith(".csv"):
            filename += ".csv"
        try:
            count = self.repository.export_prices(filename)
            self.log.setPlainText(
                f"Экспортировано строк: {count}\nФайл: {filename}"
            )
        except Exception as error:
            QMessageBox.critical(self, "Ошибка экспорта", str(error))

    def save_template(self) -> None:
        filename, _ = QFileDialog.getSaveFileName(
            self, "Сохранить шаблон", "prices_template.csv", "CSV (*.csv)"
        )
        if not filename:
            return
        if not filename.lower().endswith(".csv"):
            filename += ".csv"
        try:
            Path(filename).write_text(
                "product_id;store_id;period_id;source_id;price_value;"
                "observed_at;is_promotional\n",
                encoding="utf-8-sig",
            )
            self.log.setPlainText(f"Шаблон сохранён: {filename}")
        except OSError as error:
            QMessageBox.critical(self, "Не удалось сохранить шаблон", str(error))


class ComparisonPage(QWidget):
    def __init__(self, repository: Repository, user: User):
        super().__init__()
        self.repository = repository
        self.user = user
        self.last_rows: list[dict[str, Any]] = []
        root = QVBoxLayout(self)
        root.setContentsMargins(4, 4, 4, 4)
        title = QLabel("Сравнение цен")
        title.setObjectName("pageTitle")
        subtitle = QLabel("Минимальная, максимальная и средняя цена по магазинам")
        subtitle.setObjectName("pageSubtitle")
        root.addWidget(title)
        root.addWidget(subtitle)

        filters = QHBoxLayout()
        self.period_combo = QComboBox()
        self.product_combo = QComboBox()
        self.district_combo = QComboBox()
        _combo_items(self.period_combo, repository.periods(), "label", "period_id", True)
        _combo_items(self.product_combo, repository.products(), "name", "product_id", True)
        _combo_items(
            self.district_combo, repository.districts(), "name", "district_id", True
        )
        filters.addWidget(QLabel("Период"))
        filters.addWidget(self.period_combo, 2)
        filters.addWidget(QLabel("Товар"))
        filters.addWidget(self.product_combo, 2)
        filters.addWidget(QLabel("Район"))
        filters.addWidget(self.district_combo, 2)
        self.run_button = QPushButton("Сравнить")
        self.run_button.setObjectName("primaryButton")
        self.run_button.clicked.connect(self.refresh)
        filters.addWidget(self.run_button)
        root.addLayout(filters)

        actions = QHBoxLayout()
        self.save_button = QPushButton("Сохранить отчёт")
        self.export_button = QPushButton("Экспорт CSV…")
        self.save_button.clicked.connect(self.save_report)
        self.export_button.clicked.connect(self.export)
        actions.addWidget(self.save_button)
        actions.addWidget(self.export_button)
        actions.addStretch(1)
        root.addLayout(actions)

        self.table = _table(
            [
                "Товар",
                "Магазин",
                "Район",
                "Период",
                "Мин. цена",
                "Макс. цена",
                "Средняя",
                "Наблюдений",
            ]
        )
        root.addWidget(self.table, 1)
        self.status = QLabel("")
        self.status.setObjectName("hint")
        root.addWidget(self.status)
        self.refresh()

    def refresh(self) -> None:
        self.last_rows = self.repository.comparisons(
            self.period_combo.currentData(),
            self.product_combo.currentData(),
            self.district_combo.currentData(),
        )
        self.table.setSortingEnabled(False)
        self.table.setRowCount(len(self.last_rows))
        for index, row in enumerate(self.last_rows):
            _set_cell(self.table, index, 0, row["product_name"])
            _set_cell(self.table, index, 1, row["store_name"])
            _set_cell(self.table, index, 2, row["district_name"])
            _set_cell(self.table, index, 3, row["period_label"])
            _set_cell(self.table, index, 4, row["min_price"])
            _set_cell(self.table, index, 5, row["max_price"])
            _set_cell(self.table, index, 6, row["avg_price"])
            _set_cell(self.table, index, 7, row["observation_count"])
        self.table.setSortingEnabled(True)
        self.status.setText(f"Строк сравнения: {len(self.last_rows)}")

    def save_report(self) -> None:
        period_id = self.period_combo.currentData()
        if period_id is None:
            QMessageBox.information(
                self,
                "Выберите период",
                "Для сохранения отчёта выберите конкретный период.",
            )
            return
        name, accepted = QInputDialog.getText(
            self, "Сохранить отчёт", "Название отчёта:"
        )
        if not accepted or not name.strip():
            return
        try:
            report_id = self.repository.save_report(
                self.user.user_id,
                int(period_id),
                name.strip(),
                self.product_combo.currentData(),
                self.district_combo.currentData(),
            )
            QMessageBox.information(
                self, "Отчёт сохранён", f"Отчёт №{report_id} сохранён."
            )
        except Exception as error:
            QMessageBox.critical(self, "Не удалось сохранить отчёт", str(error))

    def export(self) -> None:
        if not self.last_rows:
            QMessageBox.information(self, "Нет данных", "Сначала выполните сравнение.")
            return
        filename, _ = QFileDialog.getSaveFileName(
            self, "Сохранить сравнение", "price_comparison.csv", "CSV (*.csv)"
        )
        if not filename:
            return
        if not filename.lower().endswith(".csv"):
            filename += ".csv"
        columns = [
            "product_name",
            "store_name",
            "district_name",
            "period_label",
            "min_price",
            "max_price",
            "avg_price",
            "observation_count",
        ]
        try:
            with Path(filename).open("w", encoding="utf-8-sig", newline="") as stream:
                writer = csv.DictWriter(stream, fieldnames=columns, delimiter=";")
                writer.writeheader()
                for row in self.last_rows:
                    writer.writerow(
                        {
                            key: (
                                f"{row[key]:.2f}"
                                if isinstance(row[key], Decimal)
                                else row[key]
                            )
                            for key in columns
                        }
                    )
            QMessageBox.information(
                self, "Экспорт готов", f"Сохранено строк: {len(self.last_rows)}."
            )
        except OSError as error:
            QMessageBox.critical(self, "Ошибка экспорта", str(error))


class ReportsPage(QWidget):
    def __init__(self, repository: Repository, user: User):
        super().__init__()
        self.repository = repository
        self.user = user
        root = QVBoxLayout(self)
        root.setContentsMargins(4, 4, 4, 4)
        title = QLabel("Мои отчёты")
        title.setObjectName("pageTitle")
        subtitle = QLabel("Сохранённые параметры сравнений цен")
        subtitle.setObjectName("pageSubtitle")
        root.addWidget(title)
        root.addWidget(subtitle)
        refresh = QPushButton("Обновить")
        refresh.clicked.connect(self.refresh)
        root.addWidget(refresh, 0, Qt.AlignmentFlag.AlignRight)
        self.table = _table(["Название", "Тип", "Период", "Создан"])
        root.addWidget(self.table, 1)
        self.refresh()

    def refresh(self) -> None:
        rows = self.repository.reports(self.user.user_id)
        self.table.setRowCount(len(rows))
        for index, row in enumerate(rows):
            _set_cell(self.table, index, 0, row["name"])
            _set_cell(self.table, index, 1, row["report_type"])
            _set_cell(self.table, index, 2, row["period_label"])
            _set_cell(self.table, index, 3, row["created_at"])


class AuditPage(QWidget):
    def __init__(self, repository: Repository):
        super().__init__()
        self.repository = repository
        root = QVBoxLayout(self)
        root.setContentsMargins(4, 4, 4, 4)
        title = QLabel("Журнал аудита")
        title.setObjectName("pageTitle")
        subtitle = QLabel("Входы и основные операции пользователей")
        subtitle.setObjectName("pageSubtitle")
        root.addWidget(title)
        root.addWidget(subtitle)
        refresh = QPushButton("Обновить")
        refresh.clicked.connect(self.refresh)
        root.addWidget(refresh, 0, Qt.AlignmentFlag.AlignRight)
        self.table = _table(["Дата", "Пользователь", "Сущность", "ID", "Действие"])
        root.addWidget(self.table, 1)
        self.refresh()

    def refresh(self) -> None:
        rows = self.repository.recent_audit()
        self.table.setRowCount(len(rows))
        for index, row in enumerate(rows):
            _set_cell(self.table, index, 0, row["created_at"])
            _set_cell(self.table, index, 1, row["login"])
            _set_cell(self.table, index, 2, row["entity_name"])
            _set_cell(self.table, index, 3, row["entity_id"])
            _set_cell(self.table, index, 4, row["action_type"])


class CatalogEditorDialog(QDialog):
    def __init__(
        self,
        repository: Repository,
        kind: str,
        initial: dict[str, Any] | None = None,
    ):
        super().__init__()
        self.repository = repository
        self.kind = kind
        self.initial = initial or {}
        titles = {
            "product": "Товар",
            "store": "Магазин",
            "district": "Район",
        }
        self.setWindowTitle(titles[kind])
        self.setMinimumWidth(470)
        root = QVBoxLayout(self)
        form = QFormLayout()
        form.setSpacing(10)
        self.fields: dict[str, QWidget] = {}

        def text_field(key: str, label: str) -> QLineEdit:
            field = QLineEdit()
            field.setText(str(self.initial.get(key) or ""))
            self.fields[key] = field
            form.addRow(label, field)
            return field

        if kind == "product":
            text_field("name", "Название")
            text_field("category", "Категория")
            unit = QComboBox()
            unit.addItems(["шт.", "кг", "л", "упак."])
            if self.initial.get("unit"):
                unit.setCurrentText(self.initial["unit"])
            self.fields["unit"] = unit
            form.addRow("Единица измерения", unit)
            text_field("rosstat_code", "Код Росстата")
        elif kind == "district":
            text_field("name", "Название")
            district_type = QComboBox()
            district_type.addItems(
                ["городской округ", "муниципальный район", "район"]
            )
            if self.initial.get("district_type"):
                district_type.setCurrentText(self.initial["district_type"])
            self.fields["district_type"] = district_type
            form.addRow("Тип территории", district_type)
            text_field("code", "Код")
        else:
            text_field("name", "Название магазина")
            text_field("address", "Адрес")
            district = QComboBox()
            _combo_items(district, repository.districts(), "name", "district_id")
            self.fields["district_id"] = district
            form.addRow("Район", district)
            source = QComboBox()
            _combo_items(source, repository.sources(), "name", "source_id")
            self.fields["source_id"] = source
            form.addRow("Источник", source)

            self.has_coordinates = QCheckBox("Указать координаты для карты")
            self.has_coordinates.setChecked(
                self.initial.get("latitude") is not None
                and self.initial.get("longitude") is not None
            )
            self.latitude = QDoubleSpinBox()
            self.latitude.setRange(-90, 90)
            self.latitude.setDecimals(6)
            self.longitude = QDoubleSpinBox()
            self.longitude.setRange(-180, 180)
            self.longitude.setDecimals(6)
            if self.initial.get("latitude") is not None:
                self.latitude.setValue(float(self.initial["latitude"]))
            if self.initial.get("longitude") is not None:
                self.longitude.setValue(float(self.initial["longitude"]))
            self.fields["latitude"] = self.latitude
            self.fields["longitude"] = self.longitude
            self.has_coordinates.toggled.connect(self._toggle_coordinates)
            form.addRow("", self.has_coordinates)
            form.addRow("Широта", self.latitude)
            form.addRow("Долгота", self.longitude)
            text_field("external_id", "ID во внешнем источнике")

        root.addLayout(form)
        buttons = QHBoxLayout()
        buttons.addStretch(1)
        cancel = QPushButton("Отмена")
        save = QPushButton("Сохранить")
        save.setObjectName("primaryButton")
        cancel.clicked.connect(self.reject)
        save.clicked.connect(self._validate)
        buttons.addWidget(cancel)
        buttons.addWidget(save)
        root.addLayout(buttons)

        if kind == "store":
            district_id = self.initial.get("district_id")
            source_id = self.initial.get("source_id")
            for key, value in (("district_id", district_id), ("source_id", source_id)):
                combo = self.fields[key]
                if isinstance(combo, QComboBox) and value is not None:
                    index = combo.findData(value)
                    if index >= 0:
                        combo.setCurrentIndex(index)
            self._toggle_coordinates(self.has_coordinates.isChecked())

    def _toggle_coordinates(self, checked: bool) -> None:
        self.latitude.setEnabled(checked)
        self.longitude.setEnabled(checked)

    def _validate(self) -> None:
        required = ["name"]
        if self.kind == "product":
            required.extend(["category"])
        if self.kind == "store":
            required.extend(["address"])
        if any(not str(self.fields[key].text()).strip() for key in required):
            QMessageBox.warning(self, "Проверьте поля", "Заполните все обязательные поля.")
            return
        if self.kind == "store":
            if (
                self.fields["district_id"].currentData() is None
                or self.fields["source_id"].currentData() is None
            ):
                QMessageBox.warning(
                    self, "Проверьте поля", "Выберите район и источник данных."
                )
                return
        self.accept()

    def values(self) -> dict[str, Any]:
        if self.kind == "product":
            return {
                "name": self.fields["name"].text().strip(),
                "category": self.fields["category"].text().strip(),
                "unit": self.fields["unit"].currentText(),
                "rosstat_code": self.fields["rosstat_code"].text().strip(),
            }
        if self.kind == "district":
            return {
                "name": self.fields["name"].text().strip(),
                "district_type": self.fields["district_type"].currentText(),
                "code": self.fields["code"].text().strip(),
            }
        has_coordinates = self.has_coordinates.isChecked()
        return {
            "name": self.fields["name"].text().strip(),
            "address": self.fields["address"].text().strip(),
            "district_id": self.fields["district_id"].currentData(),
            "source_id": self.fields["source_id"].currentData(),
            "latitude": self.latitude.value() if has_coordinates else None,
            "longitude": self.longitude.value() if has_coordinates else None,
            "external_id": self.fields["external_id"].text().strip(),
        }


class CatalogPage(QWidget):
    def __init__(self, repository: Repository, user: User):
        super().__init__()
        self.repository = repository
        self.user = user
        self.records: dict[str, list[dict[str, Any]]] = {}
        self.tables: dict[str, QTableWidget] = {}
        self.tabs = QTabWidget()
        root = QVBoxLayout(self)
        root.setContentsMargins(4, 4, 4, 4)
        title = QLabel("Справочники")
        title.setObjectName("pageTitle")
        subtitle = QLabel("Товары, магазины и территории системы")
        subtitle.setObjectName("pageSubtitle")
        root.addWidget(title)
        root.addWidget(subtitle)

        for key, label, headers in (
            ("product", "Товары", ["ID", "Название", "Категория", "Ед.", "Код", "Статус"]),
            (
                "store",
                "Магазины",
                ["ID", "Название", "Адрес", "Район", "Источник", "Координаты", "Статус"],
            ),
            ("district", "Районы", ["ID", "Название", "Тип", "Код"]),
        ):
            tab = QWidget()
            tab_layout = QVBoxLayout(tab)
            buttons = QHBoxLayout()
            add = QPushButton("Добавить")
            add.setObjectName("primaryButton")
            edit = QPushButton("Изменить")
            deactivate = QPushButton("Отключить")
            reload = QPushButton("Обновить")
            add.clicked.connect(lambda _checked=False, kind=key: self.add(kind))
            edit.clicked.connect(lambda _checked=False, kind=key: self.edit(kind))
            deactivate.clicked.connect(
                lambda _checked=False, kind=key: self.toggle_active(kind)
            )
            reload.clicked.connect(self.refresh)
            if not user.is_admin:
                add.hide()
                edit.hide()
                deactivate.hide()
            if key == "district":
                deactivate.hide()
            buttons.addWidget(add)
            buttons.addWidget(edit)
            buttons.addWidget(deactivate)
            buttons.addStretch(1)
            buttons.addWidget(reload)
            tab_layout.addLayout(buttons)
            table = _table(headers)
            table.setColumnHidden(0, True)
            self.tables[key] = table
            tab_layout.addWidget(table, 1)
            self.tabs.addTab(tab, label)
        root.addWidget(self.tabs, 1)
        self.refresh()

    def refresh(self) -> None:
        self.records = {
            "product": self.repository.product_catalog(),
            "store": self.repository.store_catalog(),
            "district": self.repository.district_catalog(),
        }
        for kind, rows in self.records.items():
            table = self.tables[kind]
            table.setSortingEnabled(False)
            table.setRowCount(len(rows))
            for index, row in enumerate(rows):
                identifier = row[
                    {"product": "product_id", "store": "store_id", "district": "district_id"}[
                        kind
                    ]
                ]
                id_item = _set_cell(table, index, 0, identifier)
                id_item.setData(Qt.ItemDataRole.UserRole, identifier)
                if kind == "product":
                    values = [
                        row["name"],
                        row["category"],
                        row["unit"],
                        row["rosstat_code"],
                        "Активен" if row["is_active"] else "Отключён",
                    ]
                elif kind == "store":
                    coordinates = (
                        f'{row["latitude"]}, {row["longitude"]}'
                        if row["latitude"] is not None and row["longitude"] is not None
                        else "Не указаны"
                    )
                    values = [
                        row["name"],
                        row["address"],
                        row["district_name"],
                        row["source_name"],
                        coordinates,
                        "Активен" if row["is_active"] else "Отключён",
                    ]
                else:
                    values = [
                        row["name"],
                        row["district_type"],
                        row["code"],
                    ]
                for column, value in enumerate(values, start=1):
                    _set_cell(table, index, column, value)
            table.setSortingEnabled(True)

    def _current_kind(self) -> str:
        return ("product", "store", "district")[self.tabs.currentIndex()]

    def add(self, kind: str) -> None:
        if not self.user.is_admin:
            return
        dialog = CatalogEditorDialog(self.repository, kind)
        if dialog.exec() != QDialog.DialogCode.Accepted:
            return
        self._save(kind, dialog.values())

    def edit(self, kind: str) -> None:
        if not self.user.is_admin:
            return
        table = self.tables[kind]
        identifier = _selected_id(table)
        if identifier is None:
            QMessageBox.information(self, "Выберите запись", "Сначала выберите строку.")
            return
        key = {"product": "product_id", "store": "store_id", "district": "district_id"}[
            kind
        ]
        initial = next(
            (row for row in self.records[kind] if row[key] == identifier), None
        )
        if initial is None:
            return
        dialog = CatalogEditorDialog(self.repository, kind, initial)
        if dialog.exec() != QDialog.DialogCode.Accepted:
            return
        self._save(kind, dialog.values(), identifier)

    def _save(
        self, kind: str, values: dict[str, Any], identifier: int | None = None
    ) -> None:
        try:
            if kind == "product":
                self.repository.save_product(self.user.user_id, values, identifier)
            elif kind == "store":
                self.repository.save_store(self.user.user_id, values, identifier)
            else:
                self.repository.save_district(self.user.user_id, values, identifier)
            self.refresh()
        except Exception as error:
            QMessageBox.critical(self, "Не удалось сохранить", str(error))

    def toggle_active(self, kind: str) -> None:
        if not self.user.is_admin or kind == "district":
            return
        table = self.tables[kind]
        identifier = _selected_id(table)
        if identifier is None:
            QMessageBox.information(self, "Выберите запись", "Сначала выберите строку.")
            return
        row = next(
            (
                item
                for item in self.records[kind]
                if item[{"product": "product_id", "store": "store_id"}[kind]]
                == identifier
            ),
            None,
        )
        if row is None:
            return
        active = not row["is_active"]
        action = "включить" if active else "отключить"
        answer = QMessageBox.question(
            self,
            "Изменить статус",
            f"Вы действительно хотите {action} запись «{row['name']}»?",
        )
        if answer != QMessageBox.StandardButton.Yes:
            return
        try:
            if kind == "product":
                self.repository.set_product_active(
                    self.user.user_id, identifier, active
                )
            else:
                self.repository.set_store_active(self.user.user_id, identifier, active)
            self.refresh()
        except Exception as error:
            QMessageBox.critical(self, "Не удалось изменить статус", str(error))


class UserManagementPage(QWidget):
    def __init__(self, repository: Repository, user: User):
        super().__init__()
        self.repository = repository
        self.user = user
        root = QVBoxLayout(self)
        root.setContentsMargins(4, 4, 4, 4)
        title = QLabel("Управление пользователями")
        title.setObjectName("pageTitle")
        subtitle = QLabel("Просмотр учётных записей и блокировка доступа")
        subtitle.setObjectName("pageSubtitle")
        root.addWidget(title)
        root.addWidget(subtitle)
        actions = QHBoxLayout()
        self.toggle_button = QPushButton("Заблокировать / разблокировать")
        self.toggle_button.clicked.connect(self.toggle_selected)
        reload = QPushButton("Обновить")
        reload.clicked.connect(self.refresh)
        actions.addWidget(self.toggle_button)
        actions.addStretch(1)
        actions.addWidget(reload)
        root.addLayout(actions)
        self.table = _table(["Логин", "Имя", "Роли", "Статус", "Создан"])
        root.addWidget(self.table, 1)
        self.records: list[dict[str, Any]] = []
        self.refresh()

    def refresh(self) -> None:
        self.records = self.repository.users()
        self.table.setRowCount(len(self.records))
        for index, row in enumerate(self.records):
            id_item = _set_cell(self.table, index, 0, row["login"])
            id_item.setData(Qt.ItemDataRole.UserRole, row["user_id"])
            _set_cell(self.table, index, 1, row["full_name"])
            _set_cell(self.table, index, 2, row["roles"])
            _set_cell(
                self.table,
                index,
                3,
                "Активен" if row["is_active"] else "Заблокирован",
            )
            _set_cell(self.table, index, 4, row["created_at"])

    def toggle_selected(self) -> None:
        target_id = _selected_id(self.table)
        if target_id is None:
            QMessageBox.information(self, "Выберите пользователя", "Выберите строку.")
            return
        row = next(
            (record for record in self.records if record["user_id"] == target_id), None
        )
        if row is None:
            return
        active = not row["is_active"]
        action = "разблокировать" if active else "заблокировать"
        answer = QMessageBox.question(
            self, "Подтвердите действие", f'{action.capitalize()} «{row["login"]}»?'
        )
        if answer != QMessageBox.StandardButton.Yes:
            return
        try:
            self.repository.set_user_active(self.user.user_id, target_id, active)
            self.refresh()
        except Exception as error:
            QMessageBox.critical(self, "Операция не выполнена", str(error))


class MainWindow(QMainWindow):
    logout_requested = Signal()
    shutdown_requested = Signal()

    def __init__(self, repository: Repository, user: User):
        super().__init__()
        self.repository = repository
        self.user = user
        self.logging_out = False
        self.setWindowTitle("Мониторинг цен Коми")
        self.setMinimumSize(1024, 768)
        self.resize(1360, 860)
        self.setStyleSheet(APP_STYLE)

        shell = QWidget()
        shell_layout = QHBoxLayout(shell)
        shell_layout.setContentsMargins(0, 0, 0, 0)
        shell_layout.setSpacing(0)

        sidebar = QFrame()
        sidebar.setObjectName("sidebar")
        sidebar.setFixedWidth(235)
        side_layout = QVBoxLayout(sidebar)
        side_layout.setContentsMargins(15, 22, 15, 18)
        side_layout.setSpacing(8)
        brand = QLabel("МОНИТОРИНГ\nЦЕН КОМИ")
        brand.setObjectName("brandTitle")
        side_layout.addWidget(brand)
        tagline = QLabel("Учёт ценовых наблюдений")
        tagline.setObjectName("brandSubtitle")
        side_layout.addWidget(tagline)
        side_layout.addSpacing(22)

        self.stack = QStackedWidget()
        self.nav_buttons: list[QPushButton] = []
        self.pages: list[QWidget] = []
        entries: list[tuple[str, QWidget]] = [
            ("Обзор", DashboardPage(repository)),
            ("Справочники", CatalogPage(repository, user)),
            ("Ценовые наблюдения", PricesPage(repository, user)),
            ("Сравнение цен", ComparisonPage(repository, user)),
            ("Карта магазинов", MapPage(repository, user)),
            ("Поиск в 2ГИС", ExternalStoresPage(repository, user)),
            ("Мои отчёты", ReportsPage(repository, user)),
        ]
        if user.can_edit_prices:
            entries.append(("Импорт и экспорт", ImportPage(repository, user)))
        if user.is_admin:
            entries.append(("Пользователи", UserManagementPage(repository, user)))
            entries.append(("Журнал аудита", AuditPage(repository)))

        for label, page in entries:
            button = QPushButton(label)
            button.setObjectName("navButton")
            button.setCheckable(True)
            button.clicked.connect(
                lambda checked=False, target=page: self._select_page(target)
            )
            side_layout.addWidget(button)
            self.nav_buttons.append(button)
            self.pages.append(page)
            self.stack.addWidget(page)
        side_layout.addStretch(1)
        role_text = ", ".join(sorted(user.roles)) or "роль не назначена"
        footer = QLabel(f"{user.login}\n{role_text}")
        footer.setObjectName("brandSubtitle")
        footer.setWordWrap(True)
        side_layout.addWidget(footer)

        content = QWidget()
        content_layout = QVBoxLayout(content)
        content_layout.setContentsMargins(25, 20, 25, 24)
        content_layout.setSpacing(14)
        topbar = QHBoxLayout()
        topbar.addStretch(1)
        identity = QLabel(user.full_name)
        identity.setObjectName("userBadge")
        topbar.addWidget(identity)
        logout = QPushButton("Выйти")
        logout.clicked.connect(self.logout_requested.emit)
        topbar.addWidget(logout)
        content_layout.addLayout(topbar)

        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        scroll.setWidget(self.stack)
        content_layout.addWidget(scroll, 1)

        shell_layout.addWidget(sidebar)
        shell_layout.addWidget(content, 1)
        self.setCentralWidget(shell)

        if self.nav_buttons:
            self.nav_buttons[0].setChecked(True)
        self.pages[0].refresh()

    def _select_page(self, page: QWidget) -> None:
        self.stack.setCurrentWidget(page)
        for button, candidate in zip(self.nav_buttons, self.pages):
            button.setChecked(candidate is page)
        refresh = getattr(page, "refresh", None)
        if callable(refresh):
            try:
                refresh()
            except Exception as error:
                QMessageBox.critical(self, "Не удалось обновить данные", str(error))

    def closeEvent(self, event: QCloseEvent) -> None:
        if not self.logging_out:
            self.shutdown_requested.emit()
        event.accept()