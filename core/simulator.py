from __future__ import annotations

from typing import List, Optional, Tuple

import numpy as np
from PyQt6 import QtCore



class ScanSimulator(QtCore.QObject):
    """
    Simulates CNC scanning + spectrum analyzer.

    Generates:
      - EMI map point (peak of spectrum)
      - full spectrum for current XY
    """

    pointMeasured = QtCore.pyqtSignal(int, int, float, float, float)
    spectrumUpdated = QtCore.pyqtSignal(object, object)  # freqs, mags

    def __init__(self,
                 x_axis: np.ndarray,
                 y_axis: np.ndarray,
                 interval_ms: int = 80,
                 parent: Optional[QtCore.QObject] = None):
        super().__init__(parent)
        self._x = x_axis
        self._y = y_axis
        self._timer = QtCore.QTimer(self)
        self._timer.setInterval(interval_ms)
        self._timer.timeout.connect(self._on_step)

        self._path: List[Tuple[int, int]] = self._build_serpentine_path()
        self._idx: int = 0
        self._running = False

        # "sources" on board (0..1 coordinates)
        self._clock1_pos = (0.75, 0.30)  # CPU
        self._clock2_pos = (0.40, 0.70)  # PHY
        self._power_pos = (0.20, 0.15)  # DC-DC region

        self._base_level = 32.0  # dBµV

        # spectrum freqs (MHz)
        self._freqs = np.linspace(30.0, 1000.0, 1941)  # ~0.5 MHz step

    def _build_serpentine_path(self) -> List[Tuple[int, int]]:
        path: List[Tuple[int, int]] = []
        ny = self._y.size
        nx = self._x.size
        for iy in range(ny):
            xs = range(nx) if (iy % 2 == 0) else range(nx - 1, -1, -1)
            for ix in xs:
                path.append((ix, iy))
        return path

    def set_path(self, path_ij):
        """
        Установить пользовательский маршрут в виде списка (ix, iy).
        Используется, когда мы строим путь по ROI.
        """
        new_path = []
        nx = self._x.size
        ny = self._y.size
        for ix, iy in path_ij:
            ix = int(ix)
            iy = int(iy)
            if 0 <= ix < nx and 0 <= iy < ny:
                new_path.append((ix, iy))

        if new_path:
            self._path = new_path
            self._idx = 0
    def start(self):
        self._idx = 0
        self._running = True
        self._timer.start()

    def stop(self):
        self._running = False
        self._timer.stop()

    def is_running(self) -> bool:
        return self._running

    def set_speed(self, interval_ms: int):
        self._timer.setInterval(interval_ms)

    def _on_step(self):
        if not self._running:
            return
        if self._idx >= len(self._path):
            self.stop()
            return

        ix, iy = self._path[self._idx]
        self._idx += 1

        x = float(self._x[ix])
        y = float(self._y[iy])

        freqs, mags, value = self._simulate_spectrum(x, y)
        # сначала спектр (pipeline его обработает и запомнит value для карты)
        self.spectrumUpdated.emit(freqs, mags)
        # потом информация о точке
        self.pointMeasured.emit(ix, iy, x, y, value)

    def _spatial_factor(self,
                        x: float,
                        y: float,
                        pos: Tuple[float, float],
                        sigma_rel: float) -> float:
        """Gaussian spatial dependence around given relative position."""
        w = self._x[-1] - self._x[0]
        h = self._y[-1] - self._y[0]
        xr = (x - self._x[0]) / max(w, 1e-9)
        yr = (y - self._y[0]) / max(h, 1e-9)
        ex, ey = pos
        r2 = (xr - ex) ** 2 + (yr - ey) ** 2
        return float(np.exp(-r2 / (2 * sigma_rel ** 2)))

    def _simulate_spectrum(self, x: float, y: float) -> Tuple[np.ndarray, np.ndarray, float]:
        """
        Spectrum model:
          - base noise floor with slight slope
          - narrow clock harmonics (two clocks)
          - wide DC-DC comb
        """
        freqs = self._freqs

        # base floor
        slope = 0.008
        floor = self._base_level + slope * (freqs - freqs[0]) / (freqs[-1] - freqs[0]) * 10.0
        mags = floor.copy()

        # white noise
        mags += np.random.normal(0.0, 0.25, size=mags.shape)

        # ---- clock 1 ----
        f_clk1 = 50.0  # MHz
        sf1 = self._spatial_factor(x, y, self._clock1_pos, sigma_rel=0.10)
        if sf1 > 1e-3:
            base_amp1 = 25.0 * sf1
            sigma_line = 1.0
            for k in range(1, 25):
                fk = k * f_clk1
                if fk > freqs[-1]:
                    break
                harmonic_amp = base_amp1 / (k ** 0.7)
                line = harmonic_amp * np.exp(-(freqs - fk) ** 2 / (2 * sigma_line ** 2))
                mags += line

        # ---- clock 2 ----
        f_clk2 = 125.0
        sf2 = self._spatial_factor(x, y, self._clock2_pos, sigma_rel=0.12)
        if sf2 > 1e-3:
            base_amp2 = 20.0 * sf2
            sigma_line2 = 1.5
            for k in range(1, 15):
                fk = k * f_clk2
                if fk > freqs[-1]:
                    break
                harmonic_amp = base_amp2 / (k ** 0.8)
                line = harmonic_amp * np.exp(-(freqs - fk) ** 2 / (2 * sigma_line2 ** 2))
                mags += line

        # ---- DC-DC comb ----
        power_sf = self._spatial_factor(x, y, self._power_pos, sigma_rel=0.18)
        if power_sf > 1e-3:
            base_amp_p = 18.0 * power_sf
            f0 = 40.0
            sigma_wide = 5.0
            for k in range(1, 20):
                fk = k * f0
                if fk > freqs[-1]:
                    break
                amp = base_amp_p / (k ** 0.6)
                bump = amp * np.exp(-(freqs - fk) ** 2 / (2 * sigma_wide ** 2))
                mags += bump

            band_mask = (freqs >= 30.0) & (freqs <= 200.0)
            mags[band_mask] += 2.0 * power_sf

        # tiny ripple
        mags += 0.8 * np.sin(2 * np.pi * freqs / 140.0 + 0.7)

        value_db = float(np.max(mags))
        return freqs, mags, value_db

    # ---- probe режим для курсора ----
    def probe_spectrum(self, x: float, y: float) -> Tuple[np.ndarray, np.ndarray, float]:
        """
        Calculate spectrum at arbitrary XY without advancing scan or
        emitting a map point (used for cursor probe mode).
        """
        return self._simulate_spectrum(x, y)


