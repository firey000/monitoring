"""Фоновые запросы к API с индикатором прогресса (SRS 3.4 REC).

Длинные операции (предпросмотр и импорт CSV) выполняются в пуле потоков, окно остаётся отзывчивым,
а модальный индикатор показывает, что операция идёт. Результат или ошибка возвращаются в поток интерфейса.
"""
from __future__ import annotations

from typing import Any, Callable

from PySide6.QtCore import QObject, QRunnable, Qt, QThreadPool, Signal
from PySide6.QtWidgets import QProgressDialog


class _Signals(QObject):
    done = Signal(object)
    failed = Signal(object)


class _Task(QRunnable):
    def __init__(self, fn: Callable[[], Any], signals: _Signals):
        super().__init__()
        self.fn = fn
        self.signals = signals

    def run(self):
        try:
            result = self.fn()
        except Exception as error:  # передаём ошибку в поток интерфейса
            self.signals.failed.emit(error)
        else:
            self.signals.done.emit(result)


_live: set[_Signals] = set()  # удерживаем объекты сигналов до завершения задачи


def run_with_progress(parent, title: str, fn: Callable[[], Any],
                      on_done: Callable[[Any], None], on_failed: Callable[[Exception], None]) -> None:
    """Запускает fn в фоне и показывает модальный индикатор с текстом title."""
    progress = QProgressDialog(title, None, 0, 0, parent)
    progress.setWindowTitle('Выполняется операция')
    progress.setWindowModality(Qt.WindowModality.ApplicationModal)
    progress.setMinimumDuration(0)
    progress.setCancelButton(None)
    progress.setMinimumWidth(360)
    progress.show()

    signals = _Signals()
    _live.add(signals)

    def finish():
        progress.close()
        _live.discard(signals)

    def ok(result):
        finish()
        on_done(result)

    def bad(error):
        finish()
        on_failed(error)

    signals.done.connect(ok, Qt.ConnectionType.QueuedConnection)
    signals.failed.connect(bad, Qt.ConnectionType.QueuedConnection)
    QThreadPool.globalInstance().start(_Task(fn, signals))
