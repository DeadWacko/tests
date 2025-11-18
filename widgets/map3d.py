from __future__ import annotations

from typing import Optional

import numpy as np
from PyQt6 import QtGui, QtWidgets
import pyqtgraph as pg
import pyqtgraph.opengl as gl


class Map3DWidget(gl.GLViewWidget):
    """
    3D surface representation of the map using GLSurfacePlotItem.

    Поддерживает:
      - цветную поверхность по карте
      - wireframe-оверлей
      - маркер зонда (probe) при наведении мышки на 2D карту
    """

    def __init__(self, parent: Optional[QtWidgets.QWidget] = None):
        super().__init__(parent=parent)
        self.setBackgroundColor(QtGui.QColor(6, 6, 8))
        self.opts["distance"] = 80
        self.setCameraPosition(elevation=35, azimuth=45)

        grid = gl.GLGridItem()
        grid.setSize(60, 60)
        grid.setSpacing(10, 10)
        grid.translate(0, 0, -0.2)
        self.addItem(grid)

        self._surface: Optional[gl.GLSurfacePlotItem] = None
        self._wire: Optional[gl.GLSurfacePlotItem] = None
        self._have_data = False
        self._wire_visible = True

        # внутреннее состояние сетки
        self._x_axis: Optional[np.ndarray] = None
        self._y_axis: Optional[np.ndarray] = None
        self._x_centered: Optional[np.ndarray] = None
        self._y_centered: Optional[np.ndarray] = None
        self._Z_plot: Optional[np.ndarray] = None
        self._center_x: float = 0.0
        self._center_y: float = 0.0

        # маркер зонда
        self._probe_scatter: Optional[gl.GLScatterPlotItem] = None

    # ------------------------------------------------------------------
    # Обновление 3D-карты
    # ------------------------------------------------------------------

    def update_from_map(
        self,
        x_axis: Optional[np.ndarray],
        y_axis: Optional[np.ndarray],
        z_values: Optional[np.ndarray],
        visited: Optional[np.ndarray],
        colormap_name: str = "inferno",
    ):
        if x_axis is None or y_axis is None or z_values is None:
            return

        Z = np.array(z_values, dtype=float)
        if visited is not None:
            mask_unmeasured = visited == 0
            Z = Z.copy()
            Z[mask_unmeasured] = np.nan

        finite = np.isfinite(Z)
        if not finite.any():
            return

        z_min = float(np.nanmin(Z[finite]))
        z_max = float(np.nanmax(Z[finite]))
        span = max(z_max - z_min, 1e-6)

        Z_norm = (Z - z_min) / span
        Z_norm[~finite] = 0.0

        height_scale = 10.0
        Z_plot = (Z_norm * height_scale).astype(np.float32)

        x = np.array(x_axis, dtype=np.float32)
        y = np.array(y_axis, dtype=np.float32)
        nx, ny = x.size, y.size

        # GLSurfacePlotItem ожидает Z размером (nx, ny)
        if Z_plot.shape == (ny, nx):
            Z_plot = Z_plot.T
            Z_norm = Z_norm.T
        elif Z_plot.shape != (nx, ny):
            Z_plot = np.resize(Z_plot, (nx, ny))
            Z_norm = np.resize(Z_norm, (nx, ny))

        cmap = pg.colormap.get(colormap_name)
        lut = cmap.getLookupTable(nPts=256, alpha=True)
        color_idx = np.clip((Z_norm * 255).astype(np.uint8), 0, 255)
        colors = lut[color_idx] / 255.0  # RGBA в [0..1]

        # центрируем координаты в 0
        center_x = (x[0] + x[-1]) / 2.0
        center_y = (y[0] + y[-1]) / 2.0
        x_centered = x - center_x
        y_centered = y - center_y

        # сохраняем состояние сетки для зонда
        self._x_axis = x
        self._y_axis = y
        self._x_centered = x_centered
        self._y_centered = y_centered
        self._Z_plot = Z_plot
        self._center_x = float(center_x)
        self._center_y = float(center_y)

        # поверхность
        if self._surface is None:
            self._surface = gl.GLSurfacePlotItem(smooth=True)
            self._surface.setGLOptions("opaque")
            self.addItem(self._surface)

        self._surface.setData(
            x=x_centered,
            y=y_centered,
            z=Z_plot,
            colors=colors,
        )

        # wireframe overlay
        if self._wire is None:
            self._wire = gl.GLSurfacePlotItem(
                smooth=False,
                drawFaces=False,
                drawEdges=True,
            )
            self._wire.setGLOptions("additive")
            self.addItem(self._wire)

        self._wire.setData(
            x=x_centered,
            y=y_centered,
            z=Z_plot,
        )
        self._wire.setVisible(self._wire_visible)

        if not self._have_data:
            self._have_data = True
            max_span = max(abs(x_centered).max(), abs(y_centered).max())
            self.opts["distance"] = max(40.0, float(max_span) * 2.5)

    def set_wireframe_visible(self, visible: bool):
        self._wire_visible = bool(visible)
        if self._wire is not None:
            self._wire.setVisible(self._wire_visible)

    # ------------------------------------------------------------------
    # Маркер зонда (probe) для курсора 2D-карты
    # ------------------------------------------------------------------

    def set_probe_marker(self, x_mm: float, y_mm: float):
        """
        Поставить точку на 3D-поверхности в ближайшей точке к (x_mm, y_mm)
        из 2D-карты.
        """
        if (
            self._x_centered is None
            or self._y_centered is None
            or self._Z_plot is None
        ):
            return

        # переводим координаты из 2D-карты в центрированные, как в 3D
        xc = x_mm - self._center_x
        yc = y_mm - self._center_y

        ix = int(np.argmin(np.abs(self._x_centered - xc)))
        iy = int(np.argmin(np.abs(self._y_centered - yc)))

        ix = int(np.clip(ix, 0, self._x_centered.size - 1))
        iy = int(np.clip(iy, 0, self._y_centered.size - 1))

        X = float(self._x_centered[ix])
        Y = float(self._y_centered[iy])
        Z = float(self._Z_plot[ix, iy])

        if self._probe_scatter is None:
            self._probe_scatter = gl.GLScatterPlotItem(
                pos=np.array([[X, Y, Z]], dtype=float),
                size=8,
                color=(1.0, 1.0, 0.0, 1.0),  # жёлтый
            )
            self.addItem(self._probe_scatter)
        else:
            pos = np.array([[X, Y, Z]], dtype=float)
            self._probe_scatter.setData(pos=pos)

    def clear_probe_marker(self):
        """Убрать маркер зонда."""
        if self._probe_scatter is not None:
            # пустой набор точек
            self._probe_scatter.setData(pos=np.empty((0, 3), dtype=float))
