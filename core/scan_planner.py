# core/scan_planner.py

from __future__ import annotations

from dataclasses import dataclass
from typing import List, Tuple

import numpy as np


@dataclass
class ScanGridParams:
    """
    Параметры сетки сканирования по прямоугольному ROI.

    Все координаты — в тех же единицах, что и карта (мм).
    dx, dy — шаги по X и Y.
    """
    x_min: float
    x_max: float
    y_min: float
    y_max: float
    dx: float
    dy: float

    def normalized(self) -> "ScanGridParams":
        """Приводим к порядку: min <= max, шаги > 0."""
        x0, x1 = sorted((self.x_min, self.x_max))
        y0, y1 = sorted((self.y_min, self.y_max))
        dx = abs(self.dx) if self.dx != 0 else 1.0
        dy = abs(self.dy) if self.dy != 0 else 1.0
        return ScanGridParams(x0, x1, y0, y1, dx, dy)


def generate_serpentine(params: ScanGridParams) -> tuple[
    np.ndarray, np.ndarray, List[Tuple[int, int]], List[Tuple[float, float]]
]:
    """
    Генерация серпантинного маршрута по прямоугольнику.

    Возвращает:
      xs         — массив уникальных X (len = Nx)
      ys         — массив уникальных Y (len = Ny)
      path_ij    — список индексов (ix, iy) обхода сетки змейкой
      path_xy    — список физических точек (x, y) в порядке обхода
    """
    p = params.normalized()

    # 1D сетки
    xs = np.arange(p.x_min, p.x_max + p.dx * 0.5, p.dx, dtype=float)
    ys = np.arange(p.y_min, p.y_max + p.dy * 0.5, p.dy, dtype=float)

    if xs.size == 0 or ys.size == 0:
        return xs, ys, [], []

    path_ij: List[Tuple[int, int]] = []
    path_xy: List[Tuple[float, float]] = []

    ny = ys.size
    nx = xs.size

    for iy in range(ny):
        # чётная строка: слева направо, нечётная: справа налево
        if iy % 2 == 0:
            xs_range = range(nx)
        else:
            xs_range = range(nx - 1, -1, -1)

        for ix in xs_range:
            path_ij.append((ix, iy))
            path_xy.append((float(xs[ix]), float(ys[iy])))

    return xs, ys, path_ij, path_xy
