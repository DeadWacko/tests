from __future__ import annotations

from dataclasses import dataclass, field
from typing import List, Optional, Sequence, Tuple

import numpy as np
from scipy.ndimage import gaussian_filter

from PyQt6 import QtCore, QtGui, QtWidgets
import pyqtgraph as pg
from pyqtgraph.exporters import ImageExporter


@dataclass
class Map2DConfig:
    """Configuration for 2D map rendering."""
    colormap: str = "inferno"
    dynamic_range_db: float = 40.0
    fixed_vmin: Optional[float] = None
    fixed_vmax: Optional[float] = None
    smooth: bool = True
    smooth_sigma: float = 0.8
    show_isocontours: bool = False
    iso_levels_db: List[float] = field(default_factory=lambda: [-3, -6, -10])
    invert_y: bool = False
    unit: str = "dB"


class Map2DWidget(QtWidgets.QWidget):
    """
    2D EMI map widget.

    Features:
      * dark background, smooth heatmap
      * X/Y grid in mm
      * "not measured" overlay
      * hovered cell highlight
      * scan route + current head position
      * crosshair
      * max marker + halo + label
      * stats & status bar
      * optional iso-contours
      * background image
      * CSV/PNG export
      * profiles via click
    """

    pointHovered = QtCore.pyqtSignal(float, float, float)
    pointClicked = QtCore.pyqtSignal(float, float, float)
    statsUpdated = QtCore.pyqtSignal(float, float, float, int, int)  # peak, avg, std, measured, total
    roiChanged = QtCore.pyqtSignal(float, float, float, float)  # x_min, y_min, x_max, y_max
    def __init__(self,
                 parent: Optional[QtWidgets.QWidget] = None,
                 config: Optional[Map2DConfig] = None):
        super().__init__(parent)
        self.config = config or Map2DConfig()

        # grid & data
        self._x_axis: Optional[np.ndarray] = None
        self._y_axis: Optional[np.ndarray] = None
        self._z_values: Optional[np.ndarray] = None
        self._visited: Optional[np.ndarray] = None
        self._hover_mask: Optional[np.ndarray] = None

        # маршрут
        self._route_points_xy: List[Tuple[float, float]] = []
        self._route_past_item: Optional[pg.PlotDataItem] = None
        self._route_future_item: Optional[pg.PlotDataItem] = None
        self._show_route: bool = True

        # ROI
        self._roi: Optional[pg.ROI] = None
        self._roi_enabled: bool = False

        # graphics
        self._graphics: pg.GraphicsLayoutWidget
        self._plot: pg.PlotItem
        self._bg_item: Optional[pg.ImageItem] = None
        self._image_item: pg.ImageItem
        self._visited_item: pg.ImageItem
        self._hover_item: pg.ImageItem
        self._lut_item: pg.HistogramLUTItem
        self._iso_items: List[pg.IsocurveItem] = []
        self._route_item: Optional[pg.PlotDataItem] = None
        self._current_pos_item: Optional[pg.ScatterPlotItem] = None
        self._max_marker: Optional[pg.ScatterPlotItem] = None
        self._max_halo: Optional[pg.ScatterPlotItem] = None
        self._max_text: Optional[pg.TextItem] = None
        self._crosshair_h: Optional[pg.InfiniteLine] = None
        self._crosshair_v: Optional[pg.InfiniteLine] = None
        self._status_label: QtWidgets.QLabel

        self._init_ui()
        self._connect_signals()

    # --------------------------------------------------------
    # UI
    # --------------------------------------------------------

    def _init_ui(self):
        main_layout = QtWidgets.QVBoxLayout(self)
        main_layout.setContentsMargins(0, 0, 0, 0)
        main_layout.setSpacing(0)

        self._graphics = pg.GraphicsLayoutWidget()
        self._graphics.setBackground((18, 14, 6))

        self._plot = self._graphics.addPlot(row=0, col=0)
        self._plot.setAspectLocked(True)
        self._plot.showGrid(x=True, y=True, alpha=0.15)
        self._plot.setMenuEnabled(False)
        self._plot.setLabel("bottom", "X", units="mm")
        self._plot.setLabel("left", "Y", units="mm")
        self._plot.getAxis("bottom").setPen(pg.mkPen(180, 140, 70))
        self._plot.getAxis("left").setPen(pg.mkPen(180, 140, 70))
        self._plot.getAxis("bottom").setTextPen(pg.mkPen(255, 220, 180))
        self._plot.getAxis("left").setTextPen(pg.mkPen(255, 220, 180))

        if self.config.invert_y:
            self._plot.getViewBox().invertY(True)

        # 2D heatmap
        self._image_item = pg.ImageItem()
        opts = dict(axisOrder="row-major")
        if self.config.smooth:
            opts["autoDownsample"] = True
        self._image_item.setOpts(**opts)
        self._plot.addItem(self._image_item)

        # "not measured" overlay
        self._visited_item = pg.ImageItem()
        self._visited_item.setOpts(axisOrder="row-major")
        lut = np.zeros((2, 4), dtype=np.ubyte)
        lut[0] = [0, 0, 0, 0]
        lut[1] = [30, 30, 30, 140]
        self._visited_item.setLookupTable(lut)
        self._visited_item.setLevels((0, 1))
        self._visited_item.setZValue(3)
        self._plot.addItem(self._visited_item)

        # hover overlay
        self._hover_item = pg.ImageItem()
        self._hover_item.setOpts(axisOrder="row-major")
        lut_h = np.zeros((2, 4), dtype=np.ubyte)
        lut_h[0] = [0, 0, 0, 0]
        lut_h[1] = [255, 255, 255, 60]
        self._hover_item.setLookupTable(lut_h)
        self._hover_item.setLevels((0, 1))
        self._hover_item.setZValue(6)
        self._plot.addItem(self._hover_item)

        # LUT control
        self._lut_item = pg.HistogramLUTItem()
        self._set_colormap(self.config.colormap)
        self._lut_item.setImageItem(self._image_item)
        self._graphics.addItem(self._lut_item, row=0, col=1)

        # crosshair
        self._crosshair_h = pg.InfiniteLine(
            angle=0,
            movable=False,
            pen=pg.mkPen(255, 240, 200, 90, width=1),
        )
        self._crosshair_v = pg.InfiniteLine(
            angle=90,
            movable=False,
            pen=pg.mkPen(255, 240, 200, 90, width=1),
        )
        self._crosshair_h.setVisible(False)
        self._crosshair_v.setVisible(False)
        self._crosshair_h.setZValue(7)
        self._crosshair_v.setZValue(7)
        self._plot.addItem(self._crosshair_h)
        self._plot.addItem(self._crosshair_v)

        # status bar
        self._status_label = QtWidgets.QLabel(
            "x: -, y: -, value: - | Max: - | Avg: - | Std: -"
        )
        self._status_label.setAlignment(
            QtCore.Qt.AlignmentFlag.AlignLeft | QtCore.Qt.AlignmentFlag.AlignVCenter
        )
        self._status_label.setStyleSheet(
            "color: #ffebc5; font-family: Consolas, monospace; font-size: 11px;"
        )

        main_layout.addWidget(self._graphics)
        main_layout.addWidget(self._status_label)

    def _set_colormap(self, name: str):
        try:
            cmap = pg.colormap.get(name)
        except Exception:
            cmap = pg.colormap.get("inferno")
        self._image_item.setLookupTable(cmap.getLookupTable())

    def _connect_signals(self):
        self._mouse_proxy = pg.SignalProxy(
            self._graphics.scene().sigMouseMoved,
            rateLimit=60,
            slot=self._on_mouse_moved,
        )
        self._graphics.scene().sigMouseClicked.connect(self._on_mouse_clicked)

    # --------------------------------------------------------
    # PUBLIC API
    # --------------------------------------------------------

    def setup_grid(self, x_axis: np.ndarray, y_axis: np.ndarray):
        self._x_axis = np.array(x_axis, dtype=float)
        self._y_axis = np.array(y_axis, dtype=float)
        self._z_values = np.full(
            (self._y_axis.size, self._x_axis.size), np.nan, dtype=float
        )
        self._visited = np.zeros_like(self._z_values, dtype=np.uint8)
        self._hover_mask = np.zeros_like(self._z_values, dtype=np.uint8)

        if self._x_axis.size > 1:
            dx = self._x_axis[1] - self._x_axis[0]
        else:
            dx = 1.0
        if self._y_axis.size > 1:
            dy = self._y_axis[1] - self._y_axis[0]
        else:
            dy = 1.0

        x0 = self._x_axis[0] - dx / 2.0
        y0 = self._y_axis[0] - dy / 2.0

        tr = QtGui.QTransform()
        tr.translate(x0, y0)
        tr.scale(dx, dy)
        self._image_item.setTransform(tr)
        self._visited_item.setTransform(tr)
        self._hover_item.setTransform(tr)

        if self._bg_item is not None:
            self._bg_item.setTransform(tr)

        self._plot.setXRange(self._x_axis[0], self._x_axis[-1], padding=0.05)
        self._plot.setYRange(self._y_axis[0], self._y_axis[-1], padding=0.05)

        self._update_image()
        self._update_visited_overlay()
        self._update_hover_overlay(None, None)

    def reset_values(self):
        if self._z_values is not None:
            self._z_values.fill(np.nan)
        if self._visited is not None:
            self._visited.fill(0)
        if self._hover_mask is not None:
            self._hover_mask.fill(0)
        self._update_image()
        self._update_visited_overlay()
        self._update_hover_overlay(None, None)

    def set_value_by_index(self, ix: int, iy: int, value_db: float):
        if self._z_values is None or self._visited is None:
            return
        if iy < 0 or iy >= self._z_values.shape[0]:
            return
        if ix < 0 or ix >= self._z_values.shape[1]:
            return
        self._z_values[iy, ix] = float(value_db)
        self._visited[iy, ix] = 1
        self._update_image()
        self._update_visited_overlay()

    def set_route(self, points: Sequence[Tuple[float, float]]):
        """Задать маршрут как список (x, y) в координатах карты."""
        # убрать старые линии
        if self._route_past_item is not None:
            self._plot.removeItem(self._route_past_item)
            self._route_past_item = None
        if self._route_future_item is not None:
            self._plot.removeItem(self._route_future_item)
            self._route_future_item = None

        self._route_points_xy = list(points)
        if not self._route_points_xy:
            return

        xs = [p[0] for p in self._route_points_xy]
        ys = [p[1] for p in self._route_points_xy]

        # будущее (ещё не пройденный) маршрут — тусклый, пунктир
        pen_future = pg.mkPen(
            200, 140, 50, width=1, style=QtCore.Qt.PenStyle.DashLine
        )
        self._route_future_item = self._plot.plot(xs, ys, pen=pen_future)
        self._route_future_item.setZValue(2)

        # пройденный — яркий, сплошной; пока пустой
        pen_past = pg.mkPen(255, 200, 70, width=2)
        self._route_past_item = self._plot.plot([], [], pen=pen_past)
        self._route_past_item.setZValue(4)

        self._update_route_visibility()

    def update_route_progress(self, step_index: int):
        """
        step_index – индекс текущей точки маршрута (0..len-1).
        Всё до неё считаем «пройденным», остальное – «будущим».
        """
        if not self._route_points_xy:
            return

        n = len(self._route_points_xy)
        idx = int(np.clip(step_index, 0, n - 1))

        past = self._route_points_xy[: idx + 1]
        future = self._route_points_xy[idx:]

        if self._route_past_item is not None:
            xs = [p[0] for p in past]
            ys = [p[1] for p in past]
            self._route_past_item.setData(xs, ys)

        if self._route_future_item is not None:
            xs = [p[0] for p in future]
            ys = [p[1] for p in future]
            self._route_future_item.setData(xs, ys)
    def set_route_visible(self, visible: bool):
        self._show_route = bool(visible)
        self._update_route_visibility()

    def _update_route_visibility(self):
        for item in (self._route_past_item, self._route_future_item):
            if item is not None:
                item.setVisible(self._show_route)

    def enable_roi(self, enabled: bool):
        """Включить/выключить прямоугольник ROI на карте."""
        self._roi_enabled = bool(enabled)

        if not self._roi_enabled:
            if self._roi is not None:
                self._plot.removeItem(self._roi)
                self._roi = None
            return

        if self._x_axis is None or self._y_axis is None:
            return

        x0, x1 = float(self._x_axis[0]), float(self._x_axis[-1])
        y0, y1 = float(self._y_axis[0]), float(self._y_axis[-1])

        pos = (x0, y0)
        size = (x1 - x0, y1 - y0)

        if self._roi is None:
            self._roi = pg.RectROI(
                pos,
                size,
                pen=pg.mkPen(255, 255, 255, 120),
                hoverPen=pg.mkPen(255, 200, 60, 200),
            )
            self._roi.addScaleHandle((1, 1), (0, 0))
            self._roi.addScaleHandle((0, 0), (1, 1))
            self._roi.sigRegionChanged.connect(self._on_roi_changed)
            self._plot.addItem(self._roi)
        else:
            self._roi.setPos(pos)
            self._roi.setSize(size)

        self._on_roi_changed()

    def _on_roi_changed(self):
        if not self._roi_enabled or self._roi is None:
            return
        pos = self._roi.pos()
        size = self._roi.size()
        x_min = float(pos.x())
        y_min = float(pos.y())
        x_max = x_min + float(size.x())
        y_max = y_min + float(size.y())
        self.roiChanged.emit(x_min, y_min, x_max, y_max)

    def get_roi_rect(self):
        """Вернуть (x_min, y_min, x_max, y_max) или None, если ROI нет."""
        if not self._roi_enabled or self._roi is None:
            return None
        pos = self._roi.pos()
        size = self._roi.size()
        x_min = float(pos.x())
        y_min = float(pos.y())
        x_max = x_min + float(size.x())
        y_max = y_min + float(size.y())
        return x_min, y_min, x_max, y_max


    def set_current_position(self, x: float, y: float):
        if self._current_pos_item is None:
            self._current_pos_item = pg.ScatterPlotItem(
                size=10,
                brush=pg.mkBrush(255, 220, 80, 230),
                pen=pg.mkPen(10, 10, 10, 255, width=2),
            )
            self._current_pos_item.setZValue(9)
            self._plot.addItem(self._current_pos_item)
        self._current_pos_item.setData([x], [y])

    def clear_current_position(self):
        if self._current_pos_item is not None:
            self._plot.removeItem(self._current_pos_item)
            self._current_pos_item = None

    def set_colormap(self, name: str):
        self.config.colormap = name
        self._set_colormap(name)
        self._update_image()

    def set_dynamic_range(self, dynamic_range_db: float):
        self.config.dynamic_range_db = dynamic_range_db
        self._update_image()

    def set_fixed_range(self, vmin: Optional[float], vmax: Optional[float]):
        self.config.fixed_vmin = vmin
        self.config.fixed_vmax = vmax
        self._update_image()

    def set_background_image(
        self,
        filename: str,
        opacity: float = 0.6,
        scale: Tuple[float, float] = (1.0, 1.0),
        offset: Tuple[float, float] = (0.0, 0.0),
    ):
        qimg = QtGui.QImage(filename)
        if qimg.isNull():
            return
        qimg = qimg.convertToFormat(QtGui.QImage.Format.Format_RGBA8888)
        w, h = qimg.width(), qimg.height()
        ptr = qimg.bits()
        ptr.setsize(h * w * 4)
        arr = np.frombuffer(ptr, np.uint8).reshape(h, w, 4)
        arr = np.flipud(arr)

        if self._bg_item is None:
            self._bg_item = pg.ImageItem(axisOrder="row-major")
            self._bg_item.setZValue(-10)
            self._plot.addItem(self._bg_item)

        self._bg_item.setImage(arr)
        self._bg_item.setOpacity(opacity)

        tr = QtGui.QTransform()
        tr.translate(offset[0], offset[1])
        tr.scale(scale[0], scale[1])
        self._bg_item.setTransform(tr)

    def export_image(self, filename: str):
        exporter = ImageExporter(self._plot)
        exporter.export(filename)

    def export_csv(self, filename: str):
        if self._x_axis is None or self._y_axis is None or self._z_values is None:
            return
        x = self._x_axis
        y = self._y_axis
        z = self._z_values
        header = np.concatenate(([np.nan], x))
        rows = [np.concatenate(([yi], row)) for yi, row in zip(y, z)]
        data = np.vstack([header, np.array(rows)])
        np.savetxt(filename, data, delimiter=";", fmt="%.6f")

    def get_grid_data(self):
        """Return (x_axis, y_axis, z_values, visited) copies for external use."""
        if self._x_axis is None or self._y_axis is None or self._z_values is None:
            return None, None, None, None
        x = self._x_axis.copy()
        y = self._y_axis.copy()
        z = self._z_values.copy()
        v = self._visited.copy() if self._visited is not None else None
        return x, y, z, v

    # --------------------------------------------------------
    # INTERNAL UPDATE
    # --------------------------------------------------------

    def _update_image(self):
        if self._z_values is None:
            self._image_item.clear()
            return

        z = self._z_values
        finite = np.isfinite(z)
        total = int(z.size)

        if not finite.any():
            self._image_item.clear()
            if self._max_marker is not None:
                self._max_marker.setData([], [])
            if self._max_halo is not None:
                self._max_halo.setData([], [])
            if self._max_text is not None:
                self._max_text.setText("")
            for it in self._iso_items:
                it.setParentItem(None)
            self._iso_items = []
            self._status_label.setText(
                "x: -, y: -, value: - | Max: - | Avg: - | Std: -"
            )
            self.statsUpdated.emit(float("nan"), float("nan"),
                                   float("nan"), 0, total)
            return

        if self.config.fixed_vmax is not None:
            vmax = float(self.config.fixed_vmax)
        else:
            vmax = float(np.nanmax(z[finite]))
        if self.config.fixed_vmin is not None:
            vmin = float(self.config.fixed_vmin)
        else:
            vmin = vmax - self.config.dynamic_range_db

        z_disp = z.copy()
        z_disp[~finite] = vmin
        if self.config.smooth_sigma > 0:
            z_disp = gaussian_filter(z_disp, sigma=self.config.smooth_sigma)

        self._image_item.setImage(z_disp, autoLevels=False)
        self._image_item.setLevels((vmin, vmax))
        self._lut_item.setLevels(vmin, vmax)

        # max marker
        iy_max, ix_max = np.unravel_index(np.nanargmax(z), z.shape)
        if self._x_axis is not None and self._y_axis is not None:
            x_max = float(self._x_axis[ix_max])
            y_max = float(self._y_axis[iy_max])

            if self._max_halo is None:
                self._max_halo = pg.ScatterPlotItem(
                    size=26,
                    brush=pg.mkBrush(255, 220, 0, 45),
                    pen=pg.mkPen(255, 220, 0, 160, width=2),
                )
                self._max_halo.setZValue(8)
                self._plot.addItem(self._max_halo)
            self._max_halo.setData([x_max], [y_max])

            if self._max_marker is None:
                self._max_marker = pg.ScatterPlotItem(
                    size=12,
                    brush=pg.mkBrush(255, 80, 80, 250),
                    pen=pg.mkPen(255, 255, 255, 255, width=2),
                )
                self._max_marker.setZValue(9)
                self._plot.addItem(self._max_marker)
            self._max_marker.setData([x_max], [y_max])

            if self._max_text is None:
                self._max_text = pg.TextItem(
                    color=(255, 245, 220),
                    anchor=(0, 1),
                    border=pg.mkPen(0, 0, 0, 120),
                    fill=pg.mkBrush(0, 0, 0, 180),
                )
                self._max_text.setZValue(10)
                self._plot.addItem(self._max_text)
            self._max_text.setText(f"{vmax:.1f} {self.config.unit}")
            self._max_text.setPos(x_max, y_max)

        # iso-contours (only when full coverage)
        for it in self._iso_items:
            it.setParentItem(None)
        self._iso_items = []
        if (
            self.config.show_isocontours
            and self._visited is not None
            and np.all(self._visited == 1)
        ):
            data_for_iso = z_disp.copy()
            for level_db in self.config.iso_levels_db:
                level = vmax + level_db
                if level >= vmin:
                    iso = pg.IsocurveItem(
                        data=data_for_iso,
                        level=level,
                        pen=pg.mkPen("w", width=1, alpha=180),
                    )
                    iso.setParentItem(self._image_item)
                    self._iso_items.append(iso)

        finite_vals = z[finite]
        avg = float(np.nanmean(finite_vals))
        std = float(np.nanstd(finite_vals))
        measured = int(finite.sum())

        self._status_label.setText(
            f"x: -, y: -, value: - | Max: {vmax:.2f} | "
            f"Avg: {avg:.2f} | Std: {std:.2f}"
        )
        self.statsUpdated.emit(vmax, avg, std, measured, total)

    def _update_visited_overlay(self):
        if self._visited is None:
            self._visited_item.clear()
            return
        mask = (self._visited == 0).astype(np.uint8)
        self._visited_item.setImage(mask, autoLevels=False)

    def _update_hover_overlay(self, ix: Optional[int], iy: Optional[int]):
        if self._hover_mask is None:
            self._hover_item.clear()
            return
        self._hover_mask.fill(0)
        if ix is not None and iy is not None:
            if 0 <= iy < self._hover_mask.shape[0] and 0 <= ix < self._hover_mask.shape[1]:
                self._hover_mask[iy, ix] = 1
        self._hover_item.setImage(self._hover_mask, autoLevels=False)

    # --------------------------------------------------------
    # MOUSE & CONTEXT MENU
    # --------------------------------------------------------

    def _map_scene_to_xy(self, scene_pos: QtCore.QPointF) -> Tuple[float, float]:
        p = self._plot.vb.mapSceneToView(scene_pos)
        return p.x(), p.y()

    def _on_mouse_moved(self, evt):
        if self._x_axis is None or self._y_axis is None or self._z_values is None:
            return

        scene_pos = evt[0]
        rect = self._plot.vb.sceneBoundingRect()
        if not rect.contains(scene_pos):
            self._crosshair_h.setVisible(False)
            self._crosshair_v.setVisible(False)
            self._update_hover_overlay(None, None)
            return

        x, y = self._map_scene_to_xy(scene_pos)
        self._crosshair_h.setPos(y)
        self._crosshair_v.setPos(x)
        self._crosshair_h.setVisible(True)
        self._crosshair_v.setVisible(True)

        ix = iy = None
        if self._x_axis[0] <= x <= self._x_axis[-1] and self._y_axis[0] <= y <= self._y_axis[-1]:
            ix = int(np.searchsorted(self._x_axis, x) - 1)
            iy = int(np.searchsorted(self._y_axis, y) - 1)
            ix = int(np.clip(ix, 0, len(self._x_axis) - 1))
            iy = int(np.clip(iy, 0, len(self._y_axis) - 1))
        self._update_hover_overlay(ix, iy)

        v = self._interpolate_value(x, y)
        finite = np.isfinite(self._z_values)
        if finite.any():
            vmax = float(np.nanmax(self._z_values[finite]))
            avg = float(np.nanmean(self._z_values[finite]))
            std = float(np.nanstd(self._z_values[finite]))
        else:
            vmax = avg = std = float("nan")

        if v is not None:
            self._status_label.setText(
                f"x: {x:.2f} мм, y: {y:.2f} мм, value: {v:.2f} {self.config.unit} | "
                f"Max: {vmax:.2f} | Avg: {avg:.2f} | Std: {std:.2f}"
            )
            self.pointHovered.emit(x, y, v)
        else:
            self._status_label.setText(
                f"x: {x:.2f} мм, y: {y:.2f} мм, value: - | "
                f"Max: {vmax:.2f} | Avg: {avg:.2f} | Std: {std:.2f}"
            )
            self.pointHovered.emit(x, y, float("nan"))

    def _on_mouse_clicked(self, mouse_event):
        if mouse_event.button() != QtCore.Qt.MouseButton.LeftButton:
            return
        if self._x_axis is None or self._y_axis is None or self._z_values is None:
            return

        scene_pos = mouse_event.scenePos()
        rect = self._plot.vb.sceneBoundingRect()
        if not rect.contains(scene_pos):
            return

        x, y = self._map_scene_to_xy(scene_pos)
        v = self._interpolate_value(x, y)
        if v is None:
            v = float("nan")
        self.pointClicked.emit(x, y, v)
        self._show_profile_window(x, y)

    def _interpolate_value(self, x: float, y: float) -> Optional[float]:
        if self._x_axis is None or self._y_axis is None or self._z_values is None:
            return None

        x_axis = self._x_axis
        y_axis = self._y_axis
        z = self._z_values

        if x < x_axis[0] or x > x_axis[-1]:
            return None
        if y < y_axis[0] or y > y_axis[-1]:
            return None

        ix = int(np.searchsorted(x_axis, x) - 1)
        iy = int(np.searchsorted(y_axis, y) - 1)
        ix = int(np.clip(ix, 0, len(x_axis) - 2))
        iy = int(np.clip(iy, 0, len(y_axis) - 2))

        x1, x2 = x_axis[ix], x_axis[ix + 1]
        y1, y2 = y_axis[iy], y_axis[iy + 1]

        q11 = z[iy, ix]
        q21 = z[iy, ix + 1]
        q12 = z[iy + 1, ix]
        q22 = z[iy + 1, ix + 1]

        if any(np.isnan([q11, q21, q12, q22])):
            return None
        if x2 == x1 or y2 == y1:
            return float(q11)

        tx = (x - x1) / (x2 - x1)
        ty = (y - y1) / (y2 - y1)

        v_top = q11 * (1 - tx) + q21 * tx
        v_bottom = q12 * (1 - tx) + q22 * tx
        v = v_top * (1 - ty) + v_bottom * ty
        return float(v)

    def _show_profile_window(self, x: float, y: float):
        if self._x_axis is None or self._y_axis is None or self._z_values is None:
            return

        ix = int(np.argmin(np.abs(self._x_axis - x)))
        iy = int(np.argmin(np.abs(self._y_axis - y)))

        dlg = QtWidgets.QDialog(self)
        dlg.setWindowTitle(f"Профили через ({x:.2f}, {y:.2f})")
        dlg.resize(900, 400)

        layout = QtWidgets.QHBoxLayout(dlg)

        plot_x = pg.PlotWidget(title="Срез по X")
        plot_x.showGrid(x=True, y=True, alpha=0.2)
        plot_x.setLabel("bottom", "X", units="mm")
        plot_x.setLabel("left", self.config.unit)
        row = self._z_values[iy, :]
        plot_x.plot(self._x_axis, row, pen="r")
        layout.addWidget(plot_x)

        plot_y = pg.PlotWidget(title="Срез по Y")
        plot_y.showGrid(x=True, y=True, alpha=0.2)
        plot_y.setLabel("bottom", "Y", units="mm")
        plot_y.setLabel("left", self.config.unit)
        col = self._z_values[:, ix]
        plot_y.plot(self._y_axis, col, pen="b")
        layout.addWidget(plot_y)

        dlg.setLayout(layout)
        dlg.exec()

    def contextMenuEvent(self, event: QtGui.QContextMenuEvent):
        menu = QtWidgets.QMenu(self)

        act_save_img = menu.addAction("Сохранить картинку...")
        act_save_csv = menu.addAction("Экспортировать CSV...")
        menu.addSeparator()
        act_bg = menu.addAction("Загрузить фон...")
        menu.addSeparator()
        act_cm_inferno = menu.addAction("Colormap: inferno")
        act_cm_viridis = menu.addAction("Colormap: viridis")
        act_cm_plasma = menu.addAction("Colormap: plasma")
        act_cm_turbo = menu.addAction("Colormap: turbo")

        action = menu.exec(event.globalPos())
        if action is None:
            return

        if action == act_save_img:
            fname, _ = QtWidgets.QFileDialog.getSaveFileName(
                self,
                "Сохранить картинку",
                "",
                "PNG (*.png);;JPEG (*.jpg *.jpeg);;Все файлы (*)",
            )
            if fname:
                self.export_image(fname)
        elif action == act_save_csv:
            fname, _ = QtWidgets.QFileDialog.getSaveFileName(
                self,
                "Экспорт CSV",
                "",
                "CSV (*.csv);;Все файлы (*)",
            )
            if fname:
                self.export_csv(fname)
        elif action == act_bg:
            fname, _ = QtWidgets.QFileDialog.getOpenFileName(
                self,
                "Загрузить фон",
                "",
                "Изображения (*.png *.jpg *.jpeg);;Все файлы (*)",
            )
            if fname:
                self.set_background_image(fname)
        elif action == act_cm_inferno:
            self.set_colormap("inferno")
        elif action == act_cm_viridis:
            self.set_colormap("viridis")
        elif action == act_cm_plasma:
            self.set_colormap("plasma")
        elif action == act_cm_turbo:
            self.set_colormap("turbo")
