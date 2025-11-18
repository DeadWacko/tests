import sys
from typing import Literal
from PyQt6.QtCore import Qt, QPropertyAnimation, QEasingCurve, pyqtProperty
from PyQt6.QtGui import QColor
from PyQt6.QtWidgets import QApplication, QWidget, QVBoxLayout, QLabel, QComboBox, QFrame


class StatusLED(QFrame):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setFixedSize(14, 14)

        self._color = QColor("#555555")

        # Анимация для busy (пульсация от цвета до белого)
        self.anim = QPropertyAnimation(self, b"color", self)
        self.anim.setDuration(700)
        self.anim.setLoopCount(-1)
        self.anim.setEasingCurve(QEasingCurve.Type.InOutSine)

    @pyqtProperty(QColor)
    def color(self):
        return self._color

    @color.setter
    def color(self, c: QColor):
        self._color = c
        self.update()

    def paintEvent(self, event):
        painter = self.rect()
        from PyQt6.QtGui import QPainter
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        p.setBrush(self._color)
        p.setPen(Qt.PenStyle.NoPen)
        p.drawEllipse(painter.adjusted(1, 1, -1, -1))

    def set_state(self, state: Literal["offline", "online", "busy", "error"]):
        colors = {
            "offline": "#555555",
            "online":  "#2ecc71",
            "busy":    "#f1c40f",
            "error":   "#e74c3c",
        }

        target = QColor(colors[state])

        self.anim.stop()

        if state == "busy":
            self.anim.setStartValue(target)
            self.anim.setEndValue(QColor("#ffffff"))
            self.anim.start()
        else:
            self.color = target


class Demo(QWidget):
    def __init__(self):
        super().__init__()
        self.setWindowTitle("Твой старый сексуальный индикатор — на PyQt6")
        self.resize(300, 150)

        layout = QVBoxLayout(self)
        self.led = StatusLED()
        layout.addWidget(self.led, alignment=Qt.AlignmentFlag.AlignCenter)

        combo = QComboBox()
        combo.addItems(["offline", "online", "busy", "error"])
        combo.currentTextChanged.connect(self.led.set_state)
        layout.addWidget(combo)


if __name__ == "__main__":
    app = QApplication(sys.argv)
    w = Demo()
    w.show()
    app.exec()