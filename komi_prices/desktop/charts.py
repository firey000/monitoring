"""Столбчатая диаграмма на QPainter, без внешних библиотек (пункт 4.6 SRS: графики)."""
from PySide6.QtCore import QRectF, Qt
from PySide6.QtGui import QColor, QFont, QPainter, QPen
from PySide6.QtWidgets import QSizePolicy, QWidget


class BarChart(QWidget):
    """Группы столбцов по дням. series — список рядов (например, импорты и ошибки API)."""

    def __init__(self, parent=None, titles=(), colors=()):
        super().__init__(parent)
        self.titles = list(titles)
        self.colors = [QColor(c) for c in colors]
        self.labels: list[str] = []
        self.series: list[list[int]] = []
        self.setMinimumHeight(190)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self.setObjectName('barChart')

    def set_data(self, labels, series) -> None:
        self.labels = list(labels)
        self.series = [list(values) for values in series]
        self.update()

    def paintEvent(self, _event) -> None:
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.fillRect(self.rect(), QColor('#ffffff'))
        width, height = self.width(), self.height()
        small = QFont(painter.font())
        small.setPointSize(max(8, small.pointSize() - 1))
        painter.setFont(small)
        left, top, bottom = 40.0, 30.0, 26.0
        area = QRectF(left, top, max(10.0, width - left - 12), max(10.0, height - top - bottom))

        # легенда
        x = left
        for title, color in zip(self.titles, self.colors):
            painter.fillRect(QRectF(x, 9, 10, 10), color)
            painter.setPen(QPen(QColor('#1f2933')))
            painter.drawText(QRectF(x + 14, 4, 220, 20), Qt.AlignmentFlag.AlignLeft, title)
            x += 150

        if not self.labels or not self.series:
            painter.drawText(area, Qt.AlignmentFlag.AlignCenter, 'Нет данных')
            painter.end()
            return

        # Верхняя граница кратна 4: подписи делений целые и не повторяются (иначе при малых значениях round() даёт «1, 1, 0, 0»).
        peak = 4 * -(-max([v for row in self.series for v in row] + [1]) // 4)
        painter.setPen(QPen(QColor('#d9dee6')))
        for step in range(5):
            y = area.bottom() - area.height() * step / 4
            painter.drawLine(area.left(), y, area.right(), y)
            painter.setPen(QPen(QColor('#6b7785')))
            painter.drawText(QRectF(0, y - 9, left - 6, 18),
                             Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter,
                             str(round(peak * step / 4)))
            painter.setPen(QPen(QColor('#d9dee6')))

        group = area.width() / len(self.labels)
        bar_width = group * 0.7 / max(1, len(self.series))
        for index, label in enumerate(self.labels):
            group_left = area.left() + index * group + group * 0.15
            for series_index, row in enumerate(self.series):
                value = row[index] if index < len(row) else 0
                bar_height = area.height() * value / peak
                color = self.colors[series_index] if series_index < len(self.colors) else QColor('#2f6fb3')
                painter.fillRect(
                    QRectF(group_left + series_index * bar_width, area.bottom() - bar_height,
                           bar_width, bar_height),
                    color,
                )
            painter.setPen(QPen(QColor('#6b7785')))
            painter.drawText(QRectF(area.left() + index * group, area.bottom() + 4, group, 18),
                             Qt.AlignmentFlag.AlignCenter, label)
            painter.setPen(QPen(QColor('#d9dee6')))
        painter.end()
