"""Настройка горячих клавиш (пункт 3.5 SRS: настраиваемые горячие клавиши)."""
from PySide6.QtGui import QKeySequence
from PySide6.QtWidgets import (
    QDialog, QDialogButtonBox, QFormLayout, QKeySequenceEdit, QLabel, QPushButton,
    QVBoxLayout,
)


class HotkeysDialog(QDialog):
    def __init__(self, parent, actions, bindings, defaults):
        """actions: [(key, подпись, по умолчанию)]; bindings: текущие значения."""
        super().__init__(parent)
        self.setWindowTitle('Горячие клавиши')
        self.setMinimumWidth(460)
        self.defaults = dict(defaults)
        self.editors: dict[str, QKeySequenceEdit] = {}
        layout = QVBoxLayout(self)
        layout.addWidget(QLabel('Измените сочетания и нажмите «Сохранить». '
                                'Одно сочетание нельзя назначить двум действиям.'))
        form = QFormLayout()
        for key, label, _default in actions:
            editor = QKeySequenceEdit(QKeySequence(bindings.get(key, self.defaults[key])))
            editor.keySequenceChanged.connect(lambda _seq: self._check())
            self.editors[key] = editor
            form.addRow(label, editor)
        layout.addLayout(form)
        self.warning = QLabel('')
        self.warning.setStyleSheet('color:#b03a2e;')
        layout.addWidget(self.warning)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Cancel)
        self.save_button = QPushButton('Сохранить')
        self.save_button.setDefault(True)
        self.save_button.clicked.connect(self.accept)
        reset = QPushButton('Вернуть по умолчанию')
        reset.clicked.connect(self.reset_defaults)
        buttons.addButton(self.save_button, QDialogButtonBox.ButtonRole.AcceptRole)
        buttons.addButton(reset, QDialogButtonBox.ButtonRole.ResetRole)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)
        self._check()

    def values(self) -> dict[str, str]:
        return {key: editor.keySequence().toString(QKeySequence.SequenceFormat.PortableText)
                for key, editor in self.editors.items()}

    def duplicates(self) -> list[str]:
        seen: dict[str, str] = {}
        clashes = []
        for key, seq in self.values().items():
            if not seq:
                continue
            if seq in seen:
                clashes.append(seq)
            seen[seq] = key
        return clashes

    def reset_defaults(self) -> None:
        for key, editor in self.editors.items():
            editor.setKeySequence(QKeySequence(self.defaults[key]))

    def _check(self) -> None:
        clashes = self.duplicates()
        self.warning.setText(f'Сочетание уже назначено: {", ".join(sorted(set(clashes)))}' if clashes else '')
        self.save_button.setEnabled(not clashes)
