"""Пути приложения для режима из исходников и для собранного exe (PyInstaller).

В исходниках: всё лежит в папке проекта.
В exe: .env и папка logs/ — рядом с exe, а ресурсы (ui/*.ui) распакованы во временную папку _MEIPASS.
"""
from __future__ import annotations

import sys
from pathlib import Path


def is_frozen() -> bool:
    return bool(getattr(sys, "frozen", False))


def project_root() -> Path:
    """Папка, где лежат .env и logs/."""
    if is_frozen():
        return Path(sys.executable).resolve().parent
    return Path(__file__).resolve().parents[1]


def resource_root() -> Path:
    """Папка, откуда читаются файлы интерфейса (.ui) и другие ресурсы пакета."""
    if is_frozen():
        return Path(getattr(sys, "_MEIPASS", Path(sys.executable).resolve().parent))
    return Path(__file__).resolve().parents[1]
