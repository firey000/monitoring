from __future__ import annotations

import json
from typing import Any

from PySide6.QtCore import QObject, QThread, Qt, QUrl, Signal, Slot
from PySide6.QtWidgets import (
    QComboBox,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPushButton,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from ..auth import User
from ..external_api import StoreSearchResult
from ..repository import Repository


class TwoGisSearchWorker(QThread):
    completed = Signal(object, str)

    def __init__(self, repository: Repository, query: str):
        super().__init__()
        self.repository = repository
        self.query = query

    def run(self) -> None:
        try:
            result = self.repository.search_stores(self.query)
            self.completed.emit(result, "")
        except Exception as error:
            self.completed.emit(None, str(error))


class ExternalStoresPage(QWidget):
    def __init__(self, repository: Repository, user: User):
        super().__init__()
        self.repository = repository
        self.user = user
        self.worker: TwoGisSearchWorker | None = None
        self.results: dict[str, dict[str, Any]] = {}

        root = QVBoxLayout(self)
        root.setContentsMargins(4, 4, 4, 4)
        title = QLabel("Поиск магазинов в 2ГИС")
        title.setObjectName("pageTitle")
        subtitle = QLabel(
            "Получение справочных данных о торговых точках через официальный "
            "API 2ГИС. Цены этим API не предоставляются."
        )
        subtitle.setObjectName("pageSubtitle")
        subtitle.setWordWrap(True)
        root.addWidget(title)
        root.addWidget(subtitle)

        search_row = QHBoxLayout()
        self.query = QLineEdit()
        self.query.setPlaceholderText(
            "Например: продуктовый магазин, Сыктывкар"
        )
        self.query.returnPressed.connect(self.search)
        self.search_button = QPushButton("Искать в 2ГИС")
        self.search_button.setObjectName("primaryButton")
        self.search_button.clicked.connect(self.search)
        search_row.addWidget(self.query, 1)
        search_row.addWidget(self.search_button)
        root.addLayout(search_row)

        self.status = QLabel(
            "Результаты кэшируются в PostgreSQL на 24 часа. "
            "Используйте название магазина и город в запросе."
        )
        self.status.setObjectName("hint")
        self.status.setWordWrap(True)
        root.addWidget(self.status)

        self.table = QTableWidget(0, 5)
        self.table.setHorizontalHeaderLabels(
            ["ID 2ГИС", "Название", "Адрес", "Широта", "Долгота"]
        )
        self.table.setColumnHidden(0, True)
        self.table.setAlternatingRowColors(True)
        self.table.setSelectionBehavior(QTableWidget.SelectionBehavior.SelectRows)
        self.table.setSelectionMode(QTableWidget.SelectionMode.SingleSelection)
        self.table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        self.table.verticalHeader().setVisible(False)
        self.table.horizontalHeader().setStretchLastSection(True)
        self.table.doubleClicked.connect(self.add_selected)
        root.addWidget(self.table, 1)

        actions = QHBoxLayout()
        self.district = QComboBox()
        self.district.setMinimumWidth(210)
        self.district.addItem("Выберите район…", None)
        for row in repository.districts():
            self.district.addItem(row["name"], row["district_id"])
        self.add_button = QPushButton("Добавить выбранный магазин")
        self.add_button.clicked.connect(self.add_selected)
        if not user.is_admin:
            self.add_button.hide()
            self.district.hide()
        actions.addWidget(self.district)
        actions.addWidget(self.add_button)
        actions.addStretch(1)
        root.addLayout(actions)

        attribution = QLabel(
            'Поиск: <a href="https://docs.2gis.com/en/api/search/places/reference/3.0/items">'
            "документация API 2ГИС</a>. Сведения карты и подписи принадлежат 2ГИС."
        )
        attribution.setOpenExternalLinks(True)
        attribution.setObjectName("hint")
        root.addWidget(attribution)

    def search(self) -> None:
        if self.worker is not None:
            return
        query = self.query.text().strip()
        if not query:
            QMessageBox.information(
                self, "Введите запрос", "Укажите магазин, категорию или город."
            )
            return
        self.search_button.setEnabled(False)
        self.status.setText("Отправлен GET-запрос в API 2ГИС…")
        self.worker = TwoGisSearchWorker(self.repository, query)
        self.worker.completed.connect(self._receive_result)
        self.worker.finished.connect(self._search_finished)
        self.worker.start()

    def _receive_result(
        self, result: StoreSearchResult | None, error: str
    ) -> None:
        self.table.setSortingEnabled(False)
        if error:
            self.results.clear()
            self.table.setRowCount(0)
            self.status.setText(error)
            return
        if result is None:
            self.status.setText("2ГИС вернул пустой ответ.")
            return

        self.results = {
            str(row["external_id"]): row for row in result.stores
        }
        self.table.setRowCount(len(result.stores))
        for index, row in enumerate(result.stores):
            external_id = str(row["external_id"])
            id_item = QTableWidgetItem(external_id)
            id_item.setData(Qt.ItemDataRole.UserRole, external_id)
            self.table.setItem(index, 0, id_item)
            self.table.setItem(index, 1, QTableWidgetItem(str(row["name"])))
            self.table.setItem(index, 2, QTableWidgetItem(str(row["address"])))
            self.table.setItem(
                index,
                3,
                QTableWidgetItem(
                    "" if row["latitude"] is None else str(row["latitude"])
                ),
            )
            self.table.setItem(
                index,
                4,
                QTableWidgetItem(
                    "" if row["longitude"] is None else str(row["longitude"])
                ),
            )
        self.table.setSortingEnabled(True)
        source = "Из кеша PostgreSQL" if result.from_cache else "Новые данные API"
        self.status.setText(
            f"{source}; найдено торговых точек: {len(result.stores)}. "
            "Данные поиска не содержат цен."
        )

    def _search_finished(self) -> None:
        self.search_button.setEnabled(True)
        self.worker = None

    def add_selected(self, *_args: Any) -> None:
        if not self.user.is_admin:
            return
        row_index = self.table.currentRow()
        if row_index < 0 or self.table.item(row_index, 0) is None:
            QMessageBox.information(
                self, "Выберите магазин", "Сначала выберите строку из результатов."
            )
            return
        district_id = self.district.currentData()
        if district_id is None:
            QMessageBox.information(
                self, "Выберите район", "Для добавления магазина укажите район."
            )
            return
        external_id = self.table.item(row_index, 0).data(Qt.ItemDataRole.UserRole)
        store = self.results.get(str(external_id))
        if store is None:
            return
        values = {
            "name": str(store["name"]),
            "address": str(store["address"]),
            "district_id": int(district_id),
            "source_id": self.repository.ensure_two_gis_source(),
            "latitude": store["latitude"],
            "longitude": store["longitude"],
            "external_id": str(store["external_id"]),
        }
        try:
            self.repository.save_store(self.user.user_id, values)
            self.status.setText(
                f'Магазин «{store["name"]}» добавлен в справочник.'
            )
        except Exception as error:
            QMessageBox.critical(
                self,
                "Не удалось добавить магазин",
                "Возможно, эта торговая точка уже есть в справочнике.\n\n"
                + str(error),
            )


class _MapBridge(QObject):
    coordinates_requested = Signal(int, float, float)

    @Slot(int, float, float)
    def saveCoordinates(self, store_id: int, latitude: float, longitude: float) -> None:
        self.coordinates_requested.emit(store_id, latitude, longitude)


class MapPage(QWidget):
    def __init__(self, repository: Repository, user: User):
        super().__init__()
        self.repository = repository
        self.user = user
        self.web_view: QWidget | None = None
        self.web_channel: Any | None = None
        self.map_bridge: _MapBridge | None = None
        self.web_engine_error: str | None = None
        root = QVBoxLayout(self)
        root.setContentsMargins(4, 4, 4, 4)
        title = QLabel("Карта магазинов")
        title.setObjectName("pageTitle")
        subtitle = QLabel(
            "Активные магазины с сохранёнными координатами. "
            "Картографические тайлы предоставляет OpenStreetMap."
        )
        subtitle.setObjectName("pageSubtitle")
        subtitle.setWordWrap(True)
        root.addWidget(title)
        if user.is_admin:
            hint = QLabel(
                "Чтобы исправить неточное положение, перетащите метку. "
                "Перед сохранением координат появится подтверждение."
            )
        else:
            hint = QLabel(
                "Метки используют координаты, сохранённые в справочнике магазинов."
            )
        hint.setObjectName("hint")
        hint.setWordWrap(True)
        root.addWidget(hint)

        controls = QHBoxLayout()
        self.district = QComboBox()
        self.district.addItem("Все районы", None)
        for row in repository.districts():
            self.district.addItem(row["name"], row["district_id"])
        self.district.currentIndexChanged.connect(self.refresh)
        reload_button = QPushButton("Обновить карту")
        reload_button.clicked.connect(self.refresh)
        controls.addWidget(QLabel("Район"))
        controls.addWidget(self.district, 1)
        controls.addWidget(reload_button)
        root.addLayout(controls)

        try:
            from PySide6.QtWebEngineWidgets import QWebEngineView

            self.web_view = QWebEngineView()
            if user.is_admin:
                from PySide6.QtWebChannel import QWebChannel

                self.web_channel = QWebChannel(self.web_view.page())
                self.map_bridge = _MapBridge()
                self.map_bridge.coordinates_requested.connect(self._save_coordinates)
                self.web_channel.registerObject("mapBridge", self.map_bridge)
                self.web_view.page().setWebChannel(self.web_channel)
            root.addWidget(self.web_view, 1)
        except (ImportError, OSError) as error:
            self.web_engine_error = str(error)
            message = QLabel(
                "Встроенная карта недоступна: Qt WebEngine или системный "
                "OpenGL не установлен. Установите зависимости PySide6 для "
                "Qt WebEngine и перезапустите приложение.\n\n"
                f"Сведения: {self.web_engine_error}"
            )
            message.setWordWrap(True)
            message.setObjectName("errorText")
            root.addWidget(message, 1)
        self.refresh()

    def refresh(self, *_args: Any) -> None:
        if self.web_view is None:
            return
        from PySide6.QtWebEngineWidgets import QWebEngineView

        if not isinstance(self.web_view, QWebEngineView):
            return
        district_id = self.district.currentData()
        stores = [
            row
            for row in self.repository.store_catalog()
            if row["is_active"]
            and row["latitude"] is not None
            and row["longitude"] is not None
            and (district_id is None or row["district_id"] == district_id)
        ]
        map_data = [
            {
                "name": row["name"],
                "address": row["address"],
                "store_id": int(row["store_id"]),
                "lat": float(row["latitude"]),
                "lon": float(row["longitude"]),
            }
            for row in stores
        ]
        html = _map_html(map_data, allow_move=self.user.is_admin)
        self.web_view.setHtml(html, QUrl("https://www.openstreetmap.org/"))

    def _save_coordinates(
        self, store_id: int, latitude: float, longitude: float
    ) -> None:
        if not self.user.is_admin:
            return
        store = next(
            (row for row in self.repository.store_catalog() if row["store_id"] == store_id),
            None,
        )
        if store is None:
            self.refresh()
            return
        answer = QMessageBox.question(
            self,
            "Сохранить новое положение?",
            f'Обновить координаты магазина «{store["name"]}»?\n'
            f"{latitude:.6f}, {longitude:.6f}",
        )
        if answer != QMessageBox.StandardButton.Yes:
            if self.web_view is not None:
                self.web_view.page().runJavaScript(
                    f"window.restoreMarker({store_id});"
                )
            return
        try:
            self.repository.update_store_coordinates(
                self.user.user_id, store_id, latitude, longitude
            )
            self.refresh()
        except Exception as error:
            QMessageBox.critical(
                self, "Не удалось обновить координаты", str(error)
            )
            self.refresh()


def _map_html(
    stores: list[dict[str, Any]], allow_move: bool = False
) -> str:
    payload = (
        json.dumps(stores, ensure_ascii=False, separators=(",", ":"))
        .replace("<", "\\u003c")
        .replace(">", "\\u003e")
        .replace("&", "\\u0026")
    )
    if stores:
        latitude = stores[0]["lat"]
        longitude = stores[0]["lon"]
        zoom = 16 if len(stores) == 1 else 9
    else:
        latitude, longitude, zoom = 61.6688, 50.8353, 7
    drag_option = "true" if allow_move else "false"
    return f"""<!doctype html>
<html lang="ru">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width, initial-scale=1">
  <link rel="stylesheet" href="https://unpkg.com/leaflet@1.9.4/dist/leaflet.css">
  <style>
    html, body, #map {{ width: 100%; height: 100%; margin: 0; }}
    .empty {{ position: absolute; z-index: 1000; top: 12px; left: 58px;
      background: white; padding: 8px 12px; border-radius: 6px;
      font: 14px 'Segoe UI', sans-serif; box-shadow: 0 1px 5px #777; }}
  </style>
</head>
<body>
  <div id="map"></div>
  <script src="https://unpkg.com/leaflet@1.9.4/dist/leaflet.js"></script>
  {"<script src='qrc:///qtwebchannel/qwebchannel.js'></script>" if allow_move else ""}
  <script>
    const stores = {payload};
    const allowMove = {drag_option};
    const map = L.map('map').setView([{latitude}, {longitude}], {zoom});
    L.tileLayer('https://{{s}}.tile.openstreetmap.org/{{z}}/{{x}}/{{y}}.png', {{
      maxZoom: 19,
      attribution: '&copy; <a href="https://www.openstreetmap.org/copyright">OpenStreetMap</a>'
    }}).addTo(map);
    const markers = {{}};
    let mapBridge = null;
    if (allowMove && window.qt && window.qt.webChannelTransport) {{
      new QWebChannel(qt.webChannelTransport, (channel) => {{
        mapBridge = channel.objects.mapBridge;
      }});
    }}
    stores.forEach((store) => {{
      const marker = L.marker([store.lat, store.lon], {{
        draggable: allowMove
      }}).addTo(map);
      markers[store.store_id] = marker;
      const popup = document.createElement('div');
      const name = document.createElement('strong');
      name.textContent = store.name;
      const address = document.createElement('div');
      address.textContent = store.address;
      const coordinates = document.createElement('small');
      coordinates.textContent = `${{Number(store.lat).toFixed(6)}}, ${{Number(store.lon).toFixed(6)}}`;
      popup.append(name, address, coordinates);
      marker.bindPopup(popup);
      if (allowMove) {{
        marker.on('dragend', () => {{
          const point = marker.getLatLng();
          if (mapBridge) {{
            mapBridge.saveCoordinates(store.store_id, point.lat, point.lng);
          }} else {{
            marker.setLatLng([store.lat, store.lon]);
          }}
        }});
      }}
    }});
    window.restoreMarker = (storeId) => {{
      const store = stores.find((item) => Number(item.store_id) === Number(storeId));
      const marker = markers[storeId];
      if (store && marker) marker.setLatLng([store.lat, store.lon]);
    }};
    if (stores.length === 0) {{
      const note = document.createElement('div');
      note.className = 'empty';
      note.textContent = 'В выбранном районе нет активных магазинов с координатами.';
      document.body.append(note);
    }} else if (stores.length > 1) {{
      map.fitBounds(L.latLngBounds(stores.map((store) => [store.lat, store.lon])), {{
        padding: [24, 24],
        maxZoom: 16
      }});
    }}
  </script>
</body>
</html>"""