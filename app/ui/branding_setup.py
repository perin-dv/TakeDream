from pathlib import Path

from PySide6.QtWidgets import (QComboBox, QDialog, QDialogButtonBox, QFileDialog,
                               QFormLayout, QGroupBox, QHBoxLayout, QLabel,
                               QMessageBox, QPushButton, QSpinBox, QVBoxLayout)
from core.branding_director import normalize_branding


class BrandingSetupDialog(QDialog):
    def __init__(self, settings=None, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Identidade visual • Branding")
        self.resize(520, 380)
        self.settings = {}
        self.paths = {}
        self.controls = {}
        root = QVBoxLayout(self)
        hint = QLabel("Opcional: escolha uma logo PNG para a abertura, outra para o final, ou ambas. A IA reserva os segundos dentro da duração total e seleciona um fundo adequado. Entrada e saída suaves; câmera lenta quando o FPS permitir.")
        hint.setWordWrap(True)
        root.addWidget(hint)
        for slot, title, default, preferred in (("intro","Abertura",3,"details"),("outro","Encerramento",4,"couple")):
            item = (settings or {}).get(slot) or {}
            self.paths[slot] = item.get("logo_path") or ""
            group = QGroupBox(title)
            form = QFormLayout(group)
            row = QHBoxLayout()
            name = QLabel(Path(self.paths[slot]).name if self.paths[slot] else "Sem logo")
            name.setWordWrap(True)
            choose = QPushButton("Escolher PNG")
            clear = QPushButton("Remover")
            choose.clicked.connect(lambda checked=False, s=slot, n=name: self._choose(s,n))
            clear.clicked.connect(lambda checked=False, s=slot, n=name: self._clear(s,n))
            row.addWidget(name,1)
            row.addWidget(choose)
            row.addWidget(clear)
            form.addRow("Logo",row)
            seconds = QSpinBox()
            seconds.setRange(2,6)
            seconds.setSuffix(" s")
            seconds.setValue(int(item.get("seconds",default)))
            form.addRow("Duração",seconds)
            preference = QComboBox()
            for label, value in (("Detalhes / decoração","details"),("Casal","couple"),("Misto","mixed")):
                preference.addItem(label,value)
            preference.setCurrentIndex(max(0,preference.findData(item.get("preference",preferred))))
            form.addRow("Fundo automático",preference)
            self.controls[slot] = (seconds,preference)
            root.addWidget(group)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        buttons.accepted.connect(self._save)
        buttons.rejected.connect(self.reject)
        root.addWidget(buttons)

    def _choose(self, slot, label):
        path,_ = QFileDialog.getOpenFileName(self,"Selecionar logo", "", "PNG (*.png)")
        if path:
            self.paths[slot] = path
            label.setText(Path(path).name)

    def _clear(self, slot, label):
        self.paths[slot] = ""
        label.setText("Sem logo")

    def _save(self):
        try:
            self.settings = normalize_branding({slot:{"logo_path":self.paths[slot],
                              "seconds":seconds.value(),"preference":preference.currentData()}
                              for slot,(seconds,preference) in self.controls.items()})
        except ValueError as error:
            QMessageBox.warning(self,"Branding",str(error))
            return
        self.accept()
