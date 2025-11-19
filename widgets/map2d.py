from __future__ import annotations

from dataclasses import dataclass, field
from typing import List, Optional, Sequence, Tuple
import time
from collections import deque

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
      * CNC position marker + fading trail (через set_current_position)
      * ROI прямоугольник + сигнал roiChanged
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
    statsUpdated = QtCore.pyqtSignal(float, float, float, int, int)
    # x_min, y_min, x_max, y_max
    roiChanged = QtCore.pyqtSignal(float, float, float, float)

    def __init__(
        self,
        parent: Optional[QtWidgets.QWidget] = None,
        config: Optional[Map2DConfig] = None,
    ):
        super().__init__(parent)
        self.config = config or Map2DConfig()

        # profiles (срезы X/Y по клику) включаются извне
        self._profiles_enabled: bool = False

        # grid & data
        self._x_axis: Optional[np.ndarray] = None
        self._y_axis: Optional[np.ndarray] = None
        self._z_values: Optional[np.ndarray] = None
        self._visited: Optional[np.ndarray] = None
        self._hover_mask: Optional[np.ndarray] = None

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
        self._route_progress_item: Optional[pg.PlotDataItem] = None
        self._route_points: List[Tuple[float, float]] = []

        # маркер текущей позиции (CNC / головка)
        self._current_pos_item: Optional[pg.ScatterPlotItem] = None

        # маркер максимума
        self._max_marker: Optional[pg.ScatterPlotItem] = None
        self._max_halo: Optional[pg.ScatterPlotItem] = None
        self._max_text: Optional[pg.TextItem] = None

        # crosshair
        self._crosshair_h: Optional[pg.InfiniteLine] = None
        self._crosshair_v: Optional[pg.InfiniteLine] = None

        self._status_label: QtWidgets.QLabel

        # ---- CNC animation / trail state ----
        self._cnc_pos_current: Optional[Tuple[float, float]] = None
        self._cnc_pos_target: Optional[Tuple[float, float]] = None

        # хвост траектории: deque[(x, y, t)]
        self._cnc_path = deque()
        self._cnc_path_max_age_s: float = 20.0

        self._cnc_anim_timer = QtCore.QTimer(self)
        self._cnc_anim_timer.setInterval(30)  # ~33 FPS
        self._cnc_anim_timer.timeout.connect(self._on_cnc_anim_step)

        self._cnc_path_item: Optional[pg.ScatterPlotItem] = None

        # ---- ROI ----
        self._roi: Optional[pg.ROI] = None

        self._init_ui()
        self._connect_signals()

        # отложенное обновление тяжёлой картинки, чтобы не лагало
        self._update_timer = QtCore.QTimer(self)
        self._update_timer.setSingleShot(True)
        self._update_timer.timeout.connect(self._update_image)
        self._pending_update = False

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

        # хвост траектории CNC
        self._cnc_path_item = pg.ScatterPlotItem(
            size=4,
            pen=None,
        )
        self._cnc_path_item.setZValue(5)
        self._plot.addItem(self._cnc_path_item)

        # ROI (пока без привязки к сетке, просто прямоугольник)
        self._roi = pg.RectROI(
            [0, 0], [10, 10],
            pen=pg.mkPen(0, 255, 0, 180, width=1),
            movable=True,
            resizable=True,
        )
        self._roi.setZValue(4)
        self._roi.sigRegionChanged.connect(self._on_roi_region_changed)
        self._plot.addItem(self._roi)
        # если хочешь скрывать по умолчанию — можно спрятать:
        # self._roi.setVisible(False)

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

        # обновляем трансформ и диапазоны
        self._update_grid_transform_and_ranges()

        self._update_image()
        self._update_visited_overlay()
        self._update_hover_overlay(None, None)

        # сброс траектории CNC
        self._cnc_path.clear()
        if self._cnc_path_item is not None:
            self._cnc_path_item.clear()
        self._cnc_pos_current = None
        self._cnc_pos_target = None

        # инициализация ROI по размеру карты
        if self._roi is not None and self._x_axis.size and self._y_axis.size:
            rect = QtCore.QRectF(
                float(self._x_axis[0]),
                float(self._y_axis[0]),
                float(self._x_axis[-1] - self._x_axis[0]),
                float(self._y_axis[-1] - self._y_axis[0]),
            )
            self._roi.setPos(rect.topLeft())
            self._roi.setSize(rect.size())
            self.roiChanged.emit(
                rect.left(),
                rect.top(),
                rect.right(),
                rect.bottom(),
            )

    def set_profiles_enabled(self, enabled: bool):
        """Включает/выключает показ окон профилей по клику."""
        self._profiles_enabled = bool(enabled)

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

        # тяжёлый пересчёт делаем отложенно, пачкой
        self._schedule_image_update(delay_ms=40)
        self._update_visited_overlay()

    def set_route(self, points: Sequence[Tuple[float, float]]):
        """
        Задать маршрут сканирования (змейка и т.п.).
        Рисуем:
          * базовую линию маршрута (бледная, пунктир)
          * поверх неё прогресс (яркая линия), управляется update_route_progress.
        """
        # сохраняем точки маршрута
        self._route_points = list(points)

        # убираем старый базовый маршрут
        if self._route_item is not None:
            self._plot.removeItem(self._route_item)
            self._route_item = None

        if not points:
            # нет точек — очищаем прогресс
            if self._route_progress_item is not None:
                self._route_progress_item.setData([], [])
            return

        xs = [p[0] for p in points]
        ys = [p[1] for p in points]

        # базовая линия маршрута
        pen = pg.mkPen(
            200, 140, 50, 120,
            width=1,
            style=QtCore.Qt.PenStyle.DashLine,
        )
        self._route_item = self._plot.plot(xs, ys, pen=pen)
        self._route_item.setZValue(3)

        # прогресс пока пустой, заполнится через update_route_progress
        if self._route_progress_item is not None:
            self._route_progress_item.setData([], [])

    def set_current_position(self, x: float, y: float):
        """
        Обновление позиции головки/станка — без анимации, просто маркер.
        Используется и сканером, и ручным джогом.
        """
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
        self._cnc_pos_current = None
        self._cnc_pos_target = None

    # публичные методы для ROI (если понадобятся из MainWindow позже)

    def set_roi_visible(self, visible: bool):
        if self._roi is not None:
            self._roi.setVisible(bool(visible))

    def set_roi_rect(self, rect: QtCore.QRectF):
        if self._roi is not None:
            self._roi.setPos(rect.topLeft())
            self._roi.setSize(rect.size())
            self.roiChanged.emit(
                rect.left(),
                rect.top(),
                rect.right(),
                rect.bottom(),
            )

    def get_roi_rect(self) -> Optional[QtCore.QRectF]:
        if self._roi is None:
            return None
        b = self._roi.parentBounds()
        return QtCore.QRectF(b)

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

    def _update_grid_transform_and_ranges(self):
        """
        Пересчитать трансформы для image/overlay и диапазоны осей
        по текущим self._x_axis / self._y_axis.
        """
        if self._x_axis is None or self._y_axis is None:
            return

        if self._x_axis.size > 1:
            dx = float(self._x_axis[1] - self._x_axis[0])
        else:
            dx = 1.0
        if self._y_axis.size > 1:
            dy = float(self._y_axis[1] - self._y_axis[0])
        else:
            dy = 1.0

        x0 = float(self._x_axis[0]) - dx / 2.0
        y0 = float(self._y_axis[0]) - dy / 2.0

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

    def _update_image(self):
        self._pending_update = False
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
    # CNC animation & trail
    # --------------------------------------------------------

    def _on_cnc_anim_step(self):
        now = time.time()

        if self._cnc_pos_current is None and self._cnc_pos_target is None:
            self._cnc_anim_timer.stop()
            return

        if self._cnc_pos_current is None:
            self._cnc_pos_current = self._cnc_pos_target

        cx, cy = self._cnc_pos_current
        tx, ty = self._cnc_pos_target if self._cnc_pos_target is not None else self._cnc_pos_current
        dx = tx - cx
        dy = ty - cy
        dist2 = dx * dx + dy * dy

        if dist2 < 1e-4:
            self._cnc_pos_current = (tx, ty)
        else:
            step = 0.3  # скорость "подползания"
            self._cnc_pos_current = (cx + dx * step, cy + dy * step)

        if self._current_pos_item is not None and self._cnc_pos_current is not None:
            px, py = self._cnc_pos_current
            self._current_pos_item.setData([px], [py])

        self._update_cnc_path_trail(now)

        if (
            self._cnc_pos_target is None
            and not self._cnc_path
        ):
            self._cnc_anim_timer.stop()

    def _update_cnc_path_trail(self, now: float):
        max_age = self._cnc_path_max_age_s

        while self._cnc_path and (now - self._cnc_path[0][2]) > max_age:
            self._cnc_path.popleft()

        if not self._cnc_path or self._cnc_path_item is None:
            self._cnc_path_item.clear()
            return

        spots = []
        for (x, y, t0) in self._cnc_path:
            age = now - t0
            rel = max(0.0, min(1.0, age / max_age))
            alpha = int(255 * (1.0 - rel) ** 1.5)
            if alpha <= 0:
                continue
            spots.append(
                {
                    "pos": (x, y),
                    "brush": pg.mkBrush(255, 200, 120, alpha),
                    "size": 4,
                }
            )

        if spots:
            self._cnc_path_item.setData(spots=spots)
        else:
            self._cnc_path_item.clear()

    # --------------------------------------------------------
    # RECENTER (используется при смене HOME CNC)
    # --------------------------------------------------------

    def recenter_to(self, x0: float, y0: float):
        """
        Сдвинуть ВСЮ карту так, чтобы точка (x0, y0) стала (0, 0).
        Используется, когда "дом" CNC меняется и мы хотим, чтобы
        весь ROI/маршрут/координаты жили в новой системе координат.
        """
        if self._x_axis is None or self._y_axis is None:
            return

        dx = -float(x0)
        dy = -float(y0)

        # 1) сдвигаем оси
        self._x_axis = self._x_axis + dx
        self._y_axis = self._y_axis + dy

        # пересчитываем трансформ и диапазоны
        self._update_grid_transform_and_ranges()

        # 2) сдвигаем ROI
        if self._roi is not None:
            b = self._roi.parentBounds()
            rect = QtCore.QRectF(b)
            rect = rect.translated(dx, dy)
            self._roi.setPos(rect.topLeft())
            self._roi.setSize(rect.size())
            self.roiChanged.emit(
                rect.left(),
                rect.top(),
                rect.right(),
                rect.bottom(),
            )

        # 3) сдвигаем текущую позицию маркера
        if self._current_pos_item is not None:
            xs, ys = self._current_pos_item.getData()
            if xs is not None and ys is not None and len(xs) > 0:
                xs = [float(v) + dx for v in xs]
                ys = [float(v) + dy for v in ys]
                self._current_pos_item.setData(xs, ys)

        if self._cnc_pos_current is not None:
            self._cnc_pos_current = (
                self._cnc_pos_current[0] + dx,
                self._cnc_pos_current[1] + dy,
            )
        if self._cnc_pos_target is not None:
            self._cnc_pos_target = (
                self._cnc_pos_target[0] + dx,
                self._cnc_pos_target[1] + dy,
            )

        # 4) сдвигаем хвост траектории
        if self._cnc_path:
            new_path = deque()
            for (x, y, t) in self._cnc_path:
                new_path.append((x + dx, y + dy, t))
            self._cnc_path = new_path
            self._update_cnc_path_trail(time.time())

        # 5) сдвигаем маршрут
        if self._route_points:
            self._route_points = [
                (px + dx, py + dy) for (px, py) in self._route_points
            ]
            if self._route_item is not None:
                xs = [p[0] for p in self._route_points]
                ys = [p[1] for p in self._route_points]
                self._route_item.setData(xs, ys)

            if self._route_progress_item is not None:
                xs_prog, ys_prog = self._route_progress_item.getData()
                if xs_prog is not None and ys_prog is not None and len(xs_prog) > 0:
                    n = len(xs_prog)
                    xs_new = [p[0] for p in self._route_points[:n]]
                    ys_new = [p[1] for p in self._route_points[:n]]
                    self._route_progress_item.setData(xs_new, ys_new)

        # 6) сдвигаем маркеры максимума
        if self._max_marker is not None:
            xs, ys = self._max_marker.getData()
            if xs is not None and ys is not None and len(xs) > 0:
                xs = [float(v) + dx for v in xs]
                ys = [float(v) + dy for v in ys]
                self._max_marker.setData(xs, ys)

        if self._max_halo is not None:
            xs, ys = self._max_halo.getData()
            if xs is not None and ys is not None and len(xs) > 0:
                xs = [float(v) + dx for v in xs]
                ys = [float(v) + dy for v in ys]
                self._max_halo.setData(xs, ys)

        if self._max_text is not None:
            pos = self._max_text.pos()
            self._max_text.setPos(pos.x() + dx, pos.y() + dy)

        # 7) сбрасываем крест и статус (чтобы не путать старыми координатами)
        if self._crosshair_h is not None:
            self._crosshair_h.setVisible(False)
        if self._crosshair_v is not None:
            self._crosshair_v.setVisible(False)

        self._status_label.setText(
            "x: -, y: -, value: - | Max: - | Avg: - | Std: -"
        )

    # --------------------------------------------------------
    # ROI handling
    # --------------------------------------------------------

    def _on_roi_region_changed(self):
        """Вызывается, когда пользователь двигает/масштабирует ROI мышкой."""
        if self._roi is None:
            return

        b = self._roi.parentBounds()  # QRectF в координатах карты
        rect = QtCore.QRectF(b)

        x_min = rect.left()
        y_min = rect.top()
        x_max = rect.right()
        y_max = rect.bottom()

        self.roiChanged.emit(x_min, y_min, x_max, y_max)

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

        # показывать профили только если функция включена
        if self._profiles_enabled:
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

    # --------------------------------------------------------
    # ROI & ROUTE CONTROL API (используется MainWindow)
    # --------------------------------------------------------

    def enable_roi(self, enabled: bool):
        """Показать/спрятать прямоугольник ROI."""
        if self._roi is not None:
            self._roi.setVisible(bool(enabled))

    def set_route_visible(self, visible: bool):
        """Показать/спрятать линию маршрута и прогресс."""
        vis = bool(visible)
        if self._route_item is not None:
            self._route_item.setVisible(vis)
        if self._route_progress_item is not None:
            self._route_progress_item.setVisible(vis)

    def update_route_progress(self, step_idx: int):
        """
        Подсветка уже пройденного участка маршрута.
        step_idx — номер точки в self._route_points (0..N-1).
        """
        if not self._route_points:
            if self._route_progress_item is not None:
                self._route_progress_item.setData([], [])
            return

        if self._route_progress_item is None:
            # создаём оверлей для прогресса при первом вызове
            self._route_progress_item = self._plot.plot(
                [], [],
                pen=pg.mkPen(255, 210, 120, width=2),
            )
            self._route_progress_item.setZValue(4)

        n = len(self._route_points)
        idx = max(0, min(step_idx, n - 1))

        xs = [p[0] for p in self._route_points[: idx + 1]]
        ys = [p[1] for p in self._route_points[: idx + 1]]
        self._route_progress_item.setData(xs, ys)

    def _schedule_image_update(self, delay_ms: int = 40):
        """
        Отложить тяжёлое обновление heatmap'а.
        Несколько вызовов подряд схлопываются в одно обновление.
        """
        if not self._pending_update:
            self._pending_update = True
            self._update_timer.start(delay_ms)
