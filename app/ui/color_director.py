"""Color controls for the existing multi-source review workflow."""
from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QCheckBox, QComboBox, QDialog, QDialogButtonBox, QFormLayout,
    QHBoxLayout, QLabel, QPushButton, QSlider, QVBoxLayout,
)

from core.cinematic_effects import LOOKS
from core.color_matching import scope_indices

LABELS = {
    "temperature": "Temperatura",
    "tint": "Matiz verde / magenta",
    "exposure": "Exposição / brilho",
    "contrast": "Contraste",
    "saturation": "Saturação",
}


class ColorDirectorDialog(QDialog):
    def __init__(self, plan, index=0, parent=None):
        super().__init__(parent)
        self.plan = plan
        self.index = index
        self.setWindowTitle("Color Director • TakeDream")
        self.setMinimumWidth(470)
        root = QVBoxLayout(self)
        title = QLabel("Correção e equalização de cores")
        title.setStyleSheet("font-size:18px;font-weight:700")
        root.addWidget(title)
        hint = QLabel("Equilibre os takes antes de aplicar o estilo. A prévia é gerada "
                      "a partir dos vídeos originais após confirmar.")
        hint.setWordWrap(True)
        root.addWidget(hint)

        form = QFormLayout()
        root.addLayout(form)
        self.scope = QComboBox()
        for label, key in (
            ("Todos os takes", "all"),
            ("Mesma câmera identificada / mesmo arquivo", "source"),
            ("Mesmo bloco narrativo", "scene"),
            ("Somente take selecionado", "selected"),
        ):
            self.scope.addItem(label, key)
        form.addRow("Aplicar em", self.scope)
        self.count = QLabel()
        form.addRow("Takes afetados", self.count)
        self.match = QCheckBox("Equalizar automaticamente por ambiente semelhante")
        self.match.setChecked(True)
        form.addRow(self.match)
        self.look = QComboBox()
        self.look.addItem("Manter efeitos atuais", "keep")
        for key in ("natural", "monochrome", "warm", "cool", "soft", "grain"):
            self.look.addItem(LOOKS[key], key)
        form.addRow("Estilo de cor", self.look)
        self.sliders = {}
        for key, label in LABELS.items():
            row = QHBoxLayout()
            slider = QSlider(Qt.Orientation.Horizontal)
            slider.setRange(-100, 100)
            slider.setValue(0)
            value = QLabel("0")
            value.setMinimumWidth(40)
            slider.valueChanged.connect(lambda n, display=value: display.setText(f"{n:+d}" if n else "0"))
            row.addWidget(slider, 1)
            row.addWidget(value)
            self.sliders[key] = slider
            form.addRow(label, row)

        reset = QPushButton("Restaurar controles")
        reset.clicked.connect(self._reset)
        root.addWidget(reset)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        buttons.button(QDialogButtonBox.StandardButton.Ok).setText("Aplicar e gerar prévia")
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        root.addWidget(buttons)
        self.scope.currentIndexChanged.connect(self._scope_changed)
        self._scope_changed()

    def _reset(self):
        for slider in self.sliders.values():
            slider.setValue(0)
        self.look.setCurrentIndex(0)
        self.match.setChecked(True)

    def _scope_changed(self, *_):
        indices = scope_indices(self.plan, self.scope.currentData(), self.index)
        clips = [self.plan["clips"][i] for i in indices]
        self.count.setText(str(len(indices)))
        self.match.setChecked(all(c.get("color_match_enabled", True) for c in clips))
        for key, slider in self.sliders.items():
            values = {int((c.get("color_manual") or {}).get(key, 0)) for c in clips}
            slider.setValue(values.pop() if len(values) == 1 else 0)
        self.look.setCurrentIndex(0)

    def operation(self):
        return {
            "kind": "color", "scope": self.scope.currentData(), "index": self.index,
            "match": self.match.isChecked(), "look": self.look.currentData(),
            "controls": {key: slider.value() for key,slider in self.sliders.items()},
        }
