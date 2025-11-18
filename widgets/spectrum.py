from __future__ import annotations

from typing import Optional

import numpy as np
from PyQt6 import QtWidgets
import pyqtgraph as pg

from .cardframe import CardFrame


class SpectrumPanel(CardFrame):
    """
    Card with spectrum plot and peak indicator.
    """

    def __init__(self, parent: Optional[QtWidgets.QWidget] = None):
        super().__init__("CURRENT SPECTRUM", parent=parent)

        self._plot = pg.PlotWidget()
        self._plot.setBackground((18, 14, 6))
        self._plot.showGrid(x=True, y=True, alpha=0.25)
        self._plot.setLabel("bottom", "Frequency", units="MHz")
        self._plot.setLabel("left", "Level", units="dB")
        self._plot.getAxis("bottom").setPen(pg.mkPen(180, 140, 70))
        self._plot.getAxis("left").setPen(pg.mkPen(180, 140, 70))
        self._plot.getAxis("bottom").setTextPen(pg.mkPen(255, 220, 180))
        self._plot.getAxis("left").setTextPen(pg.mkPen(255, 220, 180))

        self.curve = self._plot.plot([], [],
                                     pen=pg.mkPen(0, 210, 255, 230, width=1.4))
        self._baseline_curve = self._plot.plot([], [], pen=None)
        self.fill_item = pg.FillBetweenItem(self.curve, self._baseline_curve,
                                            brush=pg.mkBrush(0, 190, 255, 40))
        self._plot.addItem(self.fill_item)

        self.peak_marker = pg.ScatterPlotItem(
            size=8,
            brush=pg.mkBrush(255, 140, 0, 230),
            pen=pg.mkPen(255, 255, 255, 230, width=1),
        )
        self._plot.addItem(self.peak_marker)

        self.info_label = QtWidgets.QLabel("Peak: -  at  -  MHz")
        self.info_label.setStyleSheet(
            "color: #ffebc5; font-family: Consolas; font-size: 10px;"
        )

        layout = self.inner_layout()
        layout.addWidget(self._plot, stretch=1)
        layout.addWidget(self.info_label, stretch=0)

    def update_spectrum(self, freqs: np.ndarray, mags: np.ndarray):
        freqs = np.asarray(freqs)
        mags = np.asarray(mags)

        self.curve.setData(freqs, mags)
        if freqs.size:
            self._baseline_curve.setData(freqs, np.full_like(freqs, mags.min() - 5.0))
        else:
            self._baseline_curve.setData([], [])

        if mags.size > 0:
            idx_peak = int(np.argmax(mags))
            f_peak = float(freqs[idx_peak])
            v_peak = float(mags[idx_peak])
            self.peak_marker.setData([f_peak], [v_peak])
            self.info_label.setText(f"Peak: {v_peak:.2f} dB  at  {f_peak:.1f} MHz")
        else:
            self.peak_marker.setData([], [])
            self.info_label.setText("Peak: -  at  -  MHz")
