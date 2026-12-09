"""Карта магазинов на тайлах OpenStreetMap (Leaflet внутри Qt WebEngine).

Метки магазинов берутся из справочника. Клик по метке выбирает магазин. Правка координат
перетаскиванием доступна только администратору (режим включается флажком) и сохраняется через API
после подтверждения. Карточка магазина скрывается для ролей без доступа к разделу «Магазины».

Тайлы и библиотека Leaflet загружаются из сети; без интернета карта останется пустой, а список меток
и карточка магазина работают без неё.
"""
import json

from PySide6.QtCore import QUrl
from PySide6.QtWebEngineWidgets import QWebEngineView

from ..data import DB
from ..dialogs import ConfirmDialog
from .base import BasePage, fill_combo

MAP_HTML = """<!doctype html>
<html><head><meta charset="utf-8">
<link rel="stylesheet" href="https://unpkg.com/leaflet@1.9.4/dist/leaflet.css">
<script src="https://unpkg.com/leaflet@1.9.4/dist/leaflet.js"></script>
<style>html,body,#map{height:100%;margin:0;font-family:'Segoe UI',Arial,sans-serif}
.pin{width:14px;height:14px;border-radius:7px;border:2px solid #fff;box-shadow:0 0 3px rgba(0,0,0,.4)}
</style></head>
<body><div id="map"></div>
<script>
var map = L.map('map').setView([61.67, 50.83], 7);
L.tileLayer('https://tile.openstreetmap.org/{z}/{x}/{y}.png', {
  maxZoom: 19,
  attribution: '&copy; <a href="https://www.openstreetmap.org/copyright">OpenStreetMap</a> contributors'
}).addTo(map);
var layer = L.layerGroup().addTo(map);
var counter = 0, fitted = false;
// Связь с Python через заголовок страницы: 'pick:ID:N' или 'drag:ID:LAT:LON:N'.
function signal(text) { counter += 1; document.title = text + ':' + counter; }
function setStores(list, selected, draggable) {
  layer.clearLayers();
  var points = [];
  list.forEach(function (s) {
    if (s.lat === null || s.lon === null) { return; }
    var color = s.id === selected ? '#1f6feb' : (s.active ? '#d64545' : '#8a94a3');
    var icon = L.divIcon({className: '', html: '<div class="pin" style="background:' + color + '"></div>',
                          iconSize: [14, 14], iconAnchor: [7, 7]});
    var marker = L.marker([s.lat, s.lon], {icon: icon, draggable: draggable, title: s.name});
    marker.bindTooltip(s.name);
    marker.on('click', function () { signal('pick:' + s.id); });
    marker.on('dragend', function () {
      var p = marker.getLatLng();
      signal('drag:' + s.id + ':' + p.lat.toFixed(6) + ':' + p.lng.toFixed(6));
    });
    marker.addTo(layer);
    points.push([s.lat, s.lon]);
  });
  if (!fitted && points.length) { map.fitBounds(points, {padding: [30, 30]}); fitted = true; }
  if (points.length && selected !== null) {
    var sel = list.find(function (s) { return s.id === selected; });
    if (sel && sel.lat !== null && sel.lon !== null) { map.panTo([sel.lat, sel.lon]); }
  }
}
</script></body></html>"""


class StoreMapView(QWebEngineView):
    """Веб-представление карты. Сообщает о клике и перетаскивании метки через заголовок страницы."""

    def __init__(self, on_pick, on_drag):
        super().__init__()
        self._on_pick = on_pick
        self._on_drag = on_drag
        self._ready = False
        self._pending = None
        self.loadFinished.connect(self._loaded)
        self.titleChanged.connect(self._title)
        self.setHtml(MAP_HTML, QUrl('https://www.openstreetmap.org/'))

    def _loaded(self, ok):
        self._ready = ok
        if ok and self._pending is not None:
            self.page().runJavaScript(self._pending)
            self._pending = None

    def set_stores(self, stores, selected, draggable):
        payload = [{'id': s['id'], 'name': s['name'], 'lat': s['lat'], 'lon': s['lon'], 'active': s['active']}
                   for s in stores]
        script = f"setStores({json.dumps(payload, ensure_ascii=False)}, {json.dumps(selected)}, {json.dumps(draggable)});"
        if self._ready:
            self.page().runJavaScript(script)
        else:
            self._pending = script

    def _title(self, title: str):
        parts = title.split(':')
        if parts[0] == 'pick' and len(parts) >= 2:
            self._on_pick(int(parts[1]))
        elif parts[0] == 'drag' and len(parts) >= 4:
            self._on_drag(int(parts[1]), float(parts[2]), float(parts[3]))


class MapPage(BasePage):
    ui_file = 'map_page.ui'

    def setup(self):
        self.w('dragCheck').toggled.connect(self._toggle_drag)
        self.w('districtCombo').currentIndexChanged.connect(lambda _i: self._on_district())
        self.w('pricesButton').clicked.connect(lambda *_: self.win.go('prices'))
        self.w('compareButton').clicked.connect(lambda *_: self.win.go('compare'))
        self.w('storeCardButton').clicked.connect(lambda *_: self.win.go('stores'))
        self.map = StoreMapView(self.on_pick, self.on_drag)
        self.w('mapContainer').layout().insertWidget(0, self.map, 1)

    def refresh(self):
        win = self.win
        adm = win.can_action('catalog.edit')
        fill_combo(self.w('districtCombo'), [(d['name'], d['name']) for d in DB['districts']],
                   all_label='Все районы')
        dist = self.w('districtCombo')
        dist.blockSignals(True)
        dist.setCurrentIndex(max(dist.findData(win.map_district or None), 0))
        dist.blockSignals(False)
        drag = self.w('dragCheck')
        drag.setVisible(adm)
        drag.blockSignals(True)
        drag.setChecked(adm and win.drag_mode)
        drag.blockSignals(False)
        stores = [s for s in DB['stores'] if not win.map_district or s['district'] == win.map_district]
        self.map.set_stores(stores, win.sel_store, adm and win.drag_mode)
        self._refresh_side()

    def _refresh_side(self):
        s = next((x for x in DB['stores'] if x['id'] == self.win.sel_store), None)
        has = s is not None
        self.w('emptyLabel').setVisible(not has)
        for name in ('nameLabel', 'addrLabel', 'infoLabel', 'pricesButton', 'compareButton'):
            self.w(name).setVisible(has)
        self.w('storeCardButton').setVisible(has and self.win.can_action('catalog.edit'))
        if has:
            n = sum(1 for p in DB['prices'] if p['store'] == s['id'])
            self.w('nameLabel').setText(s['name'])
            self.w('addrLabel').setText(s['addr'])
            self.w('infoLabel').setText(f"Район: {s['district']}\nИсточник: {s['src']}\n"
                                        f"Координаты: {s['lat']}, {s['lon']}\nНаблюдений цен: {n}")

    def _on_district(self):
        self.win.map_district = self.w('districtCombo').currentData() or ''
        self.refresh()

    def _toggle_drag(self, on):
        self.win.drag_mode = on
        if on:
            self.win.toast('Режим правки включён: после перетаскивания метки откроется подтверждение', 'info')
        self.refresh()

    def on_pick(self, sid):
        self.win.sel_store = sid
        self._refresh_side()
        self.map.set_stores(
            [s for s in DB['stores'] if not self.win.map_district or s['district'] == self.win.map_district],
            sid, self.win.can_action('catalog.edit') and self.win.drag_mode)

    def on_drag(self, sid, lat, lon):
        """Администратор переместил метку: подтверждение перед сохранением координат."""
        store = next((s for s in DB['stores'] if s['id'] == sid), None)
        if store is None or not self.win.can_action('catalog.edit'):
            self.refresh()
            return
        dlg = ConfirmDialog(self.win, 'Сохранить новые координаты?',
                            f'{store["name"]}: {lat:.6f}, {lon:.6f}. Изменение попадёт в журнал аудита.',
                            'Сохранить')
        gw = self.win.gw

        def save():
            self.win.act(lambda: gw.update_store_coordinates(sid, lat, lon), 'Координаты сохранены')

        def cancel():
            self.refresh()
        self.open_dialog(dlg, save)
        dlg.rejected.connect(cancel)
