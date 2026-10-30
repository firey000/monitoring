APP_STYLE = """
QWidget {
    color: #17233b;
    font-family: "Segoe UI", "Noto Sans", sans-serif;
    font-size: 10pt;
}
QMainWindow, QDialog {
    background: #f4f7fb;
}
QLabel#pageTitle {
    color: #11264a;
    font-size: 22pt;
    font-weight: 700;
}
QLabel#pageSubtitle {
    color: #64748b;
    font-size: 10pt;
}
QLabel#userBadge {
    background: #e4efff;
    color: #174b88;
    border-radius: 14px;
    padding: 7px 12px;
    font-weight: 600;
}
QFrame#sidebar {
    background: #10264a;
    border: 0;
}
QLabel#brandTitle {
    color: #ffffff;
    font-size: 14pt;
    font-weight: 700;
}
QLabel#brandSubtitle {
    color: #aec3e4;
    font-size: 9pt;
}
QPushButton#navButton {
    color: #dce8fa;
    background: transparent;
    border: 0;
    border-radius: 8px;
    padding: 11px 13px;
    text-align: left;
    font-weight: 600;
}
QPushButton#navButton:hover {
    background: #203d6a;
    color: #ffffff;
}
QPushButton#navButton:checked {
    background: #2e66a8;
    color: #ffffff;
}
QPushButton {
    background: #ffffff;
    border: 1px solid #cbd5e1;
    border-radius: 7px;
    color: #1e3a5f;
    padding: 8px 13px;
    font-weight: 600;
}
QPushButton:hover {
    background: #edf4ff;
    border-color: #91b4e2;
}
QPushButton:disabled {
    color: #94a3b8;
    background: #eef2f7;
}
QPushButton#primaryButton {
    color: #ffffff;
    background: #2368b2;
    border: 1px solid #2368b2;
}
QPushButton#primaryButton:hover {
    background: #1c5592;
}
QLineEdit, QComboBox, QDateEdit, QDateTimeEdit, QDoubleSpinBox {
    background: #ffffff;
    border: 1px solid #cbd5e1;
    border-radius: 6px;
    padding: 7px 9px;
    min-height: 20px;
}
QLineEdit:focus, QComboBox:focus, QDateEdit:focus,
QDateTimeEdit:focus, QDoubleSpinBox:focus {
    border: 1px solid #3682cc;
}
QTableWidget {
    background: #ffffff;
    alternate-background-color: #f7faff;
    border: 1px solid #dbe3ef;
    border-radius: 8px;
    gridline-color: #e8edf4;
    selection-background-color: #dcecff;
    selection-color: #15345a;
}
QHeaderView::section {
    background: #edf3fa;
    color: #39516f;
    border: 0;
    border-bottom: 1px solid #d4deea;
    padding: 9px 7px;
    font-weight: 700;
}
QFrame#metricCard, QFrame#surface {
    background: #ffffff;
    border: 1px solid #e0e7f0;
    border-radius: 10px;
}
QLabel#metricValue {
    color: #123b6d;
    font-size: 25pt;
    font-weight: 700;
}
QLabel#metricTitle {
    color: #64748b;
    font-size: 9pt;
    font-weight: 600;
}
QLabel#hint {
    color: #64748b;
}
QLabel#errorText {
    color: #b42318;
}
QPlainTextEdit {
    background: #ffffff;
    border: 1px solid #d6e0ec;
    border-radius: 7px;
    padding: 8px;
}
"""