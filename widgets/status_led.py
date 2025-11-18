# widgets/status_led.py

from __future__ import annotations

from typing import Optional

from PyQt6 import QtWidgets, QtGui, QtCore


class StatusLed(QtWidgets.QWidget):
    """
    Простой светодиод-индикатор состояния.

    Состояния:
      - off   : серый, тусклый
      - on    : зелёный (или установленный цвет)
      - error : красный
      - flash(): краткая вспышка активности (TX/RX)
    """

    def __init__(self, diameter: int = 12, parent: Optional[QtWidgets.QWidget] = None):
        super().__init__(parent)
        self._diameter = diameter

        self.setFixedSize(diameter + 4, diameter + 4)

        self._color_off = QtGui.QColor(70, 70, 70)
        self._color_on = QtGui.QColor(0, 210, 120)
        self._color_error = QtGui.QColor(255, 80, 80)

        self._state = "off"  # "off" | "on" | "error"
        self._pulse_level = 0.0  # 0..1

        self._pulse_timer = QtCore.QTimer(self)
        self._pulse_timer.setInterval(60)
        self._pulse_timer.timeout.connect(self._on_pulse_step)

    # --------------------------------------------------------
    # PUBLIC API
    # --------------------------------------------------------

    def set_on(self, color: Optional[QtGui.QColor] = None):
        if color is not None:
            self._color_on = QtGui.QColor(color)
        self._state = "on"
        self.update()

    def set_off(self):
        self._state = "off"
        self.update()

    def set_error(self):
        self._state = "error"
        self.update()

    def flash(self):
        """
        Краткая вспышка активности.
        """
        self._pulse_level = 1.0
        if not self._pulse_timer.isActive():
            self._pulse_timer.start()
        self.update()

    # --------------------------------------------------------
    # INTERNAL
    # --------------------------------------------------------

    def _on_pulse_step(self):
        # Экспоненциальный спад яркости
        self._pulse_level *= 0.55
        if self._pulse_level < 0.05:
            self._pulse_level = 0.0
            self._pulse_timer.stop()
        self.update()

    # --------------------------------------------------------
    # PAINT
    # --------------------------------------------------------

    def paintEvent(self, event: QtGui.QPaintEvent):
        painter = QtGui.QPainter(self)
        painter.setRenderHint(QtGui.QPainter.RenderHint.Antialiasing, True)

        # фон
        painter.fillRect(self.rect(), QtCore.Qt.GlobalColor.transparent)

        # базовый цвет по состоянию
        if self._state == "on":
            base = self._color_on
        elif self._state == "error":
            base = self._color_error
        else:
            base = self._color_off

        # немного приглушаем "off"
        if self._state == "off":
            base = base.darker(140)

        # учитываем вспышку: чем больше pulse_level, тем светлее
        if self._pulse_level > 0.0:
            factor = 100 + int(80 * self._pulse_level)
            base = base.lighter(factor)

        # внешняя "тень"
        r = self._diameter
        cx = self.width() // 2
        cy = self.height() // 2
        shadow_color = QtGui.QColor(0, 0, 0, 180)
        painter.setPen(QtCore.Qt.PenStyle.NoPen)
        painter.setBrush(shadow_color)
        painter.drawEllipse(cx - r // 2, cy - r // 2 + 1, r, r)

        # основной круг
        grad = QtGui.QRadialGradient(
            QtCore.QPointF(cx - r * 0.15, cy - r * 0.15),
            r * 0.7,
        )
        light = QtGui.QColor(base)
        light.setAlpha(255)
        dark = QtGui.QColor(base.darker(150))
        dark.setAlpha(220)

        grad.setColorAt(0.0, light)
        grad.setColorAt(0.6, base)
        grad.setColorAt(1.0, dark)

        painter.setBrush(QtGui.QBrush(grad))
        painter.setPen(QtGui.QPen(QtGui.QColor(10, 10, 10), 1))
        painter.drawEllipse(cx - r // 2, cy - r // 2, r, r)
