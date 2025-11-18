# emi_scanner/core/measurement.py

from __future__ import annotations

from dataclasses import dataclass
from typing import Optional, Tuple

import numpy as np


@dataclass
class MeasurementSettings:
    """Measurement & processing parameters."""
    map_freq_min: float = 30.0      # MHz
    map_freq_max: float = 1000.0    # MHz
    smoothing_window: int = 1       # points for moving average along frequency
    apply_calibration: bool = False
    use_background: bool = False


@dataclass
class CalibrationProfile:
    """
    Simple calibration profile:
      freqs: частоты в MHz
      antenna_factor_db: AF(f), дБ
      cable_loss_db: потери кабеля, дБ
    """
    freqs: np.ndarray
    antenna_factor_db: np.ndarray
    cable_loss_db: np.ndarray

    @classmethod
    def empty(cls) -> "CalibrationProfile":
        return cls(
            freqs=np.array([], dtype=float),
            antenna_factor_db=np.array([], dtype=float),
            cable_loss_db=np.array([], dtype=float),
        )

    def is_empty(self) -> bool:
        return self.freqs.size == 0

    def apply(self, freqs: np.ndarray, mags_db: np.ndarray) -> np.ndarray:
        """
        Применяет AF и потери кабеля:
          L_dBuV = L_dB + AF(f) - CableLoss(f)

        Пока считаем, что вход уже в dB, и просто добавляем поправки.
        """
        if self.is_empty():
            return mags_db

        freqs = np.asarray(freqs, dtype=float)
        mags_db = np.asarray(mags_db, dtype=float)

        af = np.interp(
            freqs,
            self.freqs,
            self.antenna_factor_db,
            left=self.antenna_factor_db[0],
            right=self.antenna_factor_db[-1],
        )
        loss = np.interp(
            freqs,
            self.freqs,
            self.cable_loss_db,
            left=self.cable_loss_db[0],
            right=self.cable_loss_db[-1],
        )
        return mags_db + af - loss


class MeasurementPipeline:
    """
    Обработка спектра перед отображением и картой:
      - калибровка (AF + кабель)
      - вычитание фона
      - сглаживание по частоте
      - вычисление одного значения для 2D карты
    """

    def __init__(self,
                 settings: MeasurementSettings,
                 calibration: Optional[CalibrationProfile] = None):
        self.settings = settings
        self.calibration = calibration or CalibrationProfile.empty()

        self._bg_freqs: Optional[np.ndarray] = None
        self._bg_mags: Optional[np.ndarray] = None

    def set_settings(self, settings: MeasurementSettings):
        self.settings = settings

    def set_calibration(self, profile: CalibrationProfile):
        self.calibration = profile

    def clear_background(self):
        self._bg_freqs = None
        self._bg_mags = None

    def set_background(self, freqs: np.ndarray, mags: np.ndarray):
        """Запомнить текущий спектр как фон (до DUT)."""
        self._bg_freqs = np.asarray(freqs, dtype=float)
        self._bg_mags = np.asarray(mags, dtype=float)

    def _apply_background(self, freqs: np.ndarray, mags: np.ndarray) -> np.ndarray:
        if (not self.settings.use_background or
                self._bg_freqs is None or
                self._bg_mags is None):
            return mags

        bg = np.interp(
            freqs,
            self._bg_freqs,
            self._bg_mags,
            left=self._bg_mags[0],
            right=self._bg_mags[-1],
        )
        return mags - bg

    def _smooth(self, mags: np.ndarray) -> np.ndarray:
        w = int(self.settings.smoothing_window)
        if w <= 1:
            return mags
        kernel = np.ones(w, dtype=float) / float(w)
        return np.convolve(mags, kernel, mode="same")

    def process(self,
                freqs: np.ndarray,
                mags_raw: np.ndarray) -> Tuple[np.ndarray, float]:
        """
        freqs, mags_raw -> (mags_processed, value_for_map).
        """
        freqs = np.asarray(freqs, dtype=float)
        mags = np.asarray(mags_raw, dtype=float)

        # Калибровка
        if self.settings.apply_calibration:
            mags = self.calibration.apply(freqs, mags)

        # Вычитание фона
        mags = self._apply_background(freqs, mags)

        # Сглаживание вдоль частоты
        mags = self._smooth(mags)

        # Значение для карты (максимум в полосе)
        fmin = min(self.settings.map_freq_min, self.settings.map_freq_max)
        fmax = max(self.settings.map_freq_min, self.settings.map_freq_max)
        band_mask = (freqs >= fmin) & (freqs <= fmax)
        if band_mask.any():
            map_val = float(np.nanmax(mags[band_mask]))
        else:
            map_val = float(np.nanmax(mags))

        return mags, map_val
