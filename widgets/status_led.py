from __future__ import annotations

from typing import Optional

from PyQt6 import QtWidgets, QtGui, QtCore


class StatusLed(QtWidgets.QWidget):
    """
    Лабораторный LED-индикатор с мягким "маковским" поведением.

    Состояния:
      - off   : тусклый серый
      - on    : мягкий лабораторный зелёный
      - error : тёплый красный с "дыханием"
      - flash(): краткий пик яркости поверх текущего состояния
    """

    def __init__(self, diameter: int = 16, parent: Optional[QtWidgets.QWidget] = None):
        super().__init__(parent)
        self._diameter = diameter
        # чуть больше рамка, чтобы влез halo
        self.setFixedSize(diameter + 10, diameter + 10)

        # базовые цвета
        self._color_off = QtGui.QColor(90, 90, 90)
        self._color_on = QtGui.QColor(0, 200, 120)       # мягкий lab-green
        self._color_error = QtGui.QColor(235, 80, 80)    # тёплый красный

        # состояние
        self._state = "off"   # "off" | "on" | "error"

        # вспышка активности (0..1)
        self._pulse_level = 0.0
        self._pulse_timer = QtCore.QTimer(self)
        self._pulse_timer.setInterval(55)
        self._pulse_timer.timeout.connect(self._on_pulse_step)

        # дыхание для error
        self._breath_phase = 0.0      # 0..2π
        self._breath_timer = QtCore.QTimer(self)
        self._breath_timer.setInterval(60)
        self._breath_timer.timeout.connect(self._on_breath_step)

    # --------------------------------------------------------
    # PUBLIC API
    # --------------------------------------------------------

    def set_on(self, color: Optional[QtGui.QColor] = None):
        if color is not None:
            self._color_on = QtGui.QColor(color)
        self._state = "on"
        self._stop_breath()
        self.update()

    def set_off(self):
        self._state = "off"
        self._stop_breath()
        self.update()

    def set_error(self):
        self._state = "error"
        self._start_breath()
        self.update()

    def flash(self):
        """
        Краткая вспышка активности (например, TX/RX).
        Наложена поверх текущего состояния.
        """
        self._pulse_level = 1.0
        if not self._pulse_timer.isActive():
            self._pulse_timer.start()
        self.update()

    # --------------------------------------------------------
    # INTERNAL: breathing / pulse
    # --------------------------------------------------------

    def _start_breath(self):
        self._breath_phase = 0.0
        if not self._breath_timer.isActive():
            self._breath_timer.start()

    def _stop_breath(self):
        if self._breath_timer.isActive():
            self._breath_timer.stop()
        self._breath_phase = 0.0

    def _on_breath_step(self):
        # период ~1.4s, шаг таймера 60ms
        self._breath_phase += 2.0 * 3.14159265 * 0.06 / 1.4
        if self._breath_phase > 2.0 * 3.14159265:
            self._breath_phase -= 2.0 * 3.14159265
        self.update()

    def _on_pulse_step(self):
        # экспоненциальный спад яркости вспышки
        self._pulse_level *= 0.45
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

        rect = self.rect()
        painter.fillRect(rect, QtCore.Qt.GlobalColor.transparent)

        # базовый цвет по состоянию
        if self._state == "on":
            base = QtGui.QColor(self._color_on)
        elif self._state == "error":
            base = QtGui.QColor(self._color_error)
        else:
            base = QtGui.QColor(self._color_off)

        # "дыхание" только в error-режиме
        if self._state == "error":
            # sin от 0..1 -> 60..120% яркости
            breath = 0.5 * (1.0 + QtCore.qSin(self._breath_phase))
            factor = 60 + int(60 * breath)  # 60..120 %
            base = base.lighter(factor)
        elif self._state == "off":
            base = base.darker(140)

        # вспышка поверх
        if self._pulse_level > 0.0:
            factor = 100 + int(100 * self._pulse_level)  # до 200 %
            base = base.lighter(factor)

        cx = rect.center().x()
        cy = rect.center().y()
        r = self._diameter

        # ---- внешнее мягкое свечение (halo) ----
        halo_radius = int(r * 1.6)
        halo_color = QtGui.QColor(base)
        # в on/error поярче свечение, в off чуть заметное
        halo_color.setAlpha(90 if self._state != "off" else 35)
        painter.setPen(QtCore.Qt.PenStyle.NoPen)
        painter.setBrush(halo_color)
        painter.drawEllipse(
            cx - halo_radius // 2,
            cy - halo_radius // 2,
            halo_radius,
            halo_radius,
        )

        # ---- тень под диодом ----
        shadow_color = QtGui.QColor(0, 0, 0, 200)
        painter.setBrush(shadow_color)
        painter.drawEllipse(
            cx - r // 2,
            cy - r // 2 + 1,
            r,
            r,
        )

        # ---- основное "стекло" ----
        grad = QtGui.QRadialGradient(
            QtCore.QPointF(cx - r * 0.18, cy - r * 0.22),
            r * 0.8,
        )
        core = QtGui.QColor(base)
        core.setAlpha(255)
        mid = QtGui.QColor(base.lighter(130))
        mid.setAlpha(235)
        edge = QtGui.QColor(base.darker(160))
        edge.setAlpha(240)

        grad.setColorAt(0.0, core)
        grad.setColorAt(0.4, mid)
        grad.setColorAt(1.0, edge)

        painter.setBrush(QtGui.QBrush(grad))
        painter.setPen(QtGui.QPen(QtGui.QColor(15, 15, 15), 1))
        painter.drawEllipse(
            cx - r // 2,
            cy - r // 2,
            r,
            r,
        )

        # ---- верхний блик ----
        highlight_rect = QtCore.QRectF(
            cx - r * 0.40,
            cy - r * 0.60,
            r * 0.8,
            r * 0.55,
        )
        highlight_color = QtGui.QColor(255, 255, 255,
                                       110 if self._state != "off" else 55)
        painter.setBrush(highlight_color)
        painter.setPen(QtCore.Qt.PenStyle.NoPen)
        painter.drawEllipse(highlight_rect)
