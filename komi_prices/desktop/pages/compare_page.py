"""Сравнение цен: параметры, минимум/максимум/среднее, таблица магазинов и сохранение отчёта.

Расчёт выполняет сервер (rpc comparisons). Результат хранится в win.cmp, поэтому при возврате
на страницу сравнение остаётся на экране. Из раздела «Отчёты» параметры передаются в win.cmp_params.
"""
import csv
from pathlib import Path

from PySide6.QtWidgets import QFileDialog

from ...api_client import ApiClientError
from ..data import DB
from ..dialogs import ReportDialog
from .base import BasePage, fill_combo, fill_table


def _district_id(name):
    return next((d['id'] for d in DB['districts'] if d['name'] == name), None)


class ComparePage(BasePage):
    ui_file = 'compare_page.ui'

    def setup(self):
        self.w('compareButton').clicked.connect(lambda *_: self.run())
        self.w('saveReportButton').clicked.connect(lambda *_: self.save_report_dialog())
        self.w('exportCsvButton').clicked.connect(lambda *_: self.export_csv())

    def _fill(self):
        fill_combo(self.w('productCombo'),
                   [(p['name'], p['id']) for p in DB['products'] if p['active']])
        fill_combo(self.w('periodCombo'), [(p['name'], p['id']) for p in DB['periods']])
        fill_combo(self.w('districtCombo'), [(d['name'], d['name']) for d in DB['districts']],
                   all_label='Все районы')

    def refresh(self):
        self._fill()
        params = self.win.cmp_params
        if params:
            self.win.cmp_params = None
            self._select(params['prod'], params['per'], params['dist'])
            self.run()
            return
        c = self.win.cmp
        if c:
            self._select(c['prod'], c['per'], c['dist'])
        self._show(c)

    def _select(self, prod, per, dist):
        for combo, value in (('productCombo', prod), ('periodCombo', per), ('districtCombo', dist or None)):
            index = self.w(combo).findData(value)
            if index >= 0:
                self.w(combo).setCurrentIndex(index)

    def run(self):
        prod = self.w('productCombo').currentData()
        per = self.w('periodCombo').currentData()
        dist = self.w('districtCombo').currentData() or ''
        if not prod or not per:
            self.win.toast('Выберите товар и период', 'err')
            return
        try:
            rows = self.win.gw.comparisons(per, prod, _district_id(dist) if dist else None)
        except ApiClientError as error:
            self.win.toast(str(error), 'err')
            return
        if not rows:
            self.win.cmp = None
            self._show(None, 'Нет данных по выбранным параметрам. Попробуйте другой период или район.')
            self.win.toast('Данных не найдено', 'err')
            return
        self.win.cmp = {
            'prod': prod, 'per': per, 'dist': dist, 'rows': rows,
            'min': min(r['min'] for r in rows), 'max': max(r['max'] for r in rows),
            'avg': sum(r['avg'] for r in rows) / len(rows), 'n': sum(r['n'] for r in rows),
        }
        self._show(self.win.cmp)
        self.win.toast('Сравнение выполнено', 'ok')

    def _show(self, c, message='Задайте параметры и нажмите «Сравнить».'):
        placeholder = self.w('placeholderLabel')
        box = self.w('resultsBox')
        if not c:
            placeholder.setText(message)
            placeholder.show()
            box.hide()
            return
        placeholder.hide()
        box.show()
        self.w('kpiMinValue').setText(f"{c['min']:.2f} ₽")
        self.w('kpiMaxValue').setText(f"{c['max']:.2f} ₽")
        self.w('kpiAvgValue').setText(f"{c['avg']:.2f} ₽")
        self.w('kpiCountValue').setText(str(c['n']))
        fill_table(self.w('resultsTable'),
                   [[r['store'], r['district'], f"{r['avg']:.2f} ₽"] for r in c['rows']])
        self.w('infoLabel').setText(f"Товар: {c['rows'][0]['product_name']} · {c['rows'][0]['period_name']}")

    def export_csv(self):
        c = self.win.cmp
        if not c:
            self.win.toast('Сначала выполните сравнение', 'err')
            return
        path, _ = QFileDialog.getSaveFileName(self, 'Сохранить сравнение', 'compare.csv', 'CSV (*.csv)')
        if not path:
            return
        with Path(path).open('w', encoding='utf-8-sig', newline='') as stream:
            writer = csv.writer(stream, delimiter=';')
            writer.writerow(['Магазин', 'Район', 'Минимум', 'Максимум', 'Среднее', 'Наблюдений'])
            for r in c['rows']:
                writer.writerow([r['store'], r['district'], r['min'], r['max'], f"{r['avg']:.2f}", r['n']])
        self.win.toast(f'Сохранено: {Path(path).name}', 'ok')

    def save_report_dialog(self):
        c = self.win.cmp
        if not c:
            self.win.toast('Сначала выполните сравнение', 'err')
            return
        pn = c['rows'][0]['product_name']
        pd = c['rows'][0]['period_name']
        dlg = ReportDialog(self.win, f'{pn}: {pd}')
        gw = self.win.gw

        def save():
            name = dlg.name.text().strip() or 'Без названия'
            if self.win.act(lambda: gw.save_report(name, c['per'], c['prod'], _district_id(c['dist']) if c['dist'] else None),
                            'Отчёт сохранён'):
                self.win.go('reports')
        return self.open_dialog(dlg, save)
