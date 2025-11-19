from __future__ import annotations

from typing import List, Optional, Tuple

import numpy as np
from PyQt6 import QtCore, QtGui, QtWidgets

from core import (
    MeasurementSettings,
    CalibrationProfile,
    MeasurementPipeline,
    ScanSimulator,
    TinySADevice,
    TinySAConfig,
)
from core.scan_planner import ScanGridParams, generate_serpentine
from core.cnc_controller import CNCController

from ui.cnc_panel import CncPanel
from ui.tinysa_panel import TinySaPanel

from logging_ext.log_widget import LogWidget
from logging_ext.logservice import LogService

from widgets import (
    CardFrame,
    Map2DConfig,
    Map2DWidget,
    Map3DWidget,
    SpectrumPanel,
)


class MainWindow(QtWidgets.QMainWindow):
    def __init__(self):
        super().__init__()
        self.setWindowTitle("EMI Scanner — 2D / 3D / Spectrum DEMO")
        self.resize(1500, 900)

        # --- внутреннее состояние ---
        self._scan_step_idx: int = 0  # счётчик измеренных точек симулятора
        self._cursor_x: float = float("nan")
        self._cursor_y: float = float("nan")

        # Режим "Move CNC to cursor"
        self._move_to_cursor_mode: bool = False

        # текущий ROI (x_min, y_min, x_max, y_max)
        self._roi_rect: Optional[Tuple[float, float, float, float]] = None

        # последние спектры
        self._last_freqs: Optional[np.ndarray] = None
        self._last_raw_mags: Optional[np.ndarray] = None
        self._last_map_value: float = float("nan")

        # ---- логгер ----
        self.log_service = LogService()
        self.log_widget = LogWidget(self.log_service)
        self.log_service.log("INFO", "EMI Scanner UI initialized", module="main")

        # ---- 2D MAP ----
        self.map_config = Map2DConfig(
            colormap="plasma",
            dynamic_range_db=35.0,
            smooth=True,
            smooth_sigma=1.0,
            show_isocontours=False,
            invert_y=False,
            unit="dB",
        )
        self.map_widget = Map2DWidget(config=self.map_config)

        # сигналы от карты
        self.map_widget.pointHovered.connect(self.on_cursor_hover)
        self.map_widget.statsUpdated.connect(self.on_stats_updated)
        self.map_widget.roiChanged.connect(self.on_roi_changed)
        self.map_widget.pointClicked.connect(self.on_map_clicked)

        self.map_card = CardFrame("EMI MAP 2D")
        self.map_card.setWidget(self.map_widget)

        # по умолчанию профили выключены
        self.map_widget.set_profiles_enabled(False)



        # ---- Measurement pipeline ----
        self.measurement_settings = MeasurementSettings(
            map_freq_min=30.0,
            map_freq_max=1000.0,
            smoothing_window=3,
            apply_calibration=False,
            use_background=False,
        )
        self.calibration_profile = CalibrationProfile.empty()
        self.pipeline = MeasurementPipeline(
            self.measurement_settings, self.calibration_profile
        )

        # ---- CNC + TinySA панели (левая колонка) ----
        self.cnc_panel = CncPanel(
            controller_factory=lambda port: CNCController(port),
            parent=self,
        )

        self.tinysa_panel = TinySaPanel(
            device_factory=lambda port: TinySADevice(),
            parent=self,
        )

        # сигналы CNC
        self.cnc_panel.sig_info.connect(self.on_cnc_info)
        self.cnc_panel.sig_status.connect(self.on_cnc_status)

        # сигналы TinySA
        self.tinysa_panel.sig_info.connect(self.on_tinysa_info)
        self.tinysa_panel.sig_connection_changed.connect(
            self.on_tinysa_connection_changed
        )
        self.tinysa_panel.sig_config_changed.connect(self.on_tinysa_config_changed)

        # левый CONTROL
        self._build_control_panel()

        # ---- STATUS + LOG (правая колонка) ----
        self._build_side_panel()

        # ---- 3D вид ----
        self.map3d_widget = Map3DWidget()
        self.map3d_card = CardFrame("3D FIELD VIEW")
        self.map3d_card.setWidget(self.map3d_widget)

        # ---- Spectrum panel (верхняя центральная зона) ----
        self.spectrum_panel = SpectrumPanel()

        # ---------- layout: слева CONTROL, по центру карты, справа STATUS+LOG ----------

        # top: только CURRENT SPECTRUM
        top_widget = QtWidgets.QWidget()
        top_layout = QtWidgets.QHBoxLayout(top_widget)
        top_layout.setContentsMargins(0, 0, 0, 0)
        top_layout.setSpacing(6)
        top_layout.addWidget(self.spectrum_panel, stretch=1)

        # bottom: 2D MAP + 3D
        bottom_split = QtWidgets.QSplitter(QtCore.Qt.Orientation.Horizontal)
        bottom_split.addWidget(self.map_card)
        bottom_split.addWidget(self.map3d_card)
        bottom_split.setStretchFactor(0, 3)
        bottom_split.setStretchFactor(1, 1)

        middle_widget = QtWidgets.QWidget()
        middle_layout = QtWidgets.QVBoxLayout(middle_widget)
        middle_layout.setContentsMargins(0, 0, 0, 0)
        middle_layout.setSpacing(6)
        middle_layout.addWidget(top_widget, stretch=2)
        middle_layout.addWidget(bottom_split, stretch=2)

        central = QtWidgets.QWidget()
        h_layout = QtWidgets.QHBoxLayout(central)
        h_layout.setContentsMargins(4, 4, 4, 4)
        h_layout.setSpacing(6)

        h_layout.addWidget(self.control_card, stretch=1)
        h_layout.addWidget(middle_widget, stretch=4)
        h_layout.addWidget(self.status_card, stretch=1)

        self.setCentralWidget(central)

        # ---- GRID / ROUTE / SIMULATOR ----
        x_axis = np.arange(0, 32, 2, dtype=float)
        y_axis = np.arange(0, 33, 3, dtype=float)
        self.map_widget.setup_grid(x_axis, y_axis)

        route_points: List[Tuple[float, float]] = []
        for iy, y in enumerate(y_axis):
            xs = x_axis if (iy % 2 == 0) else x_axis[::-1]
            for x in xs:
                route_points.append((float(x), float(y)))
        self.map_widget.set_route(route_points)

        self.simulator = ScanSimulator(x_axis, y_axis, interval_ms=60, parent=self)
        self.simulator.pointMeasured.connect(self.on_point_measured)
        self.simulator.spectrumUpdated.connect(self.on_spectrum_updated)

        # ---- Toolbar ----
        self._build_toolbar()

    # --------------------------------------------------------
    # UI BUILDING
    # --------------------------------------------------------

    def _build_toolbar(self):
        tb = QtWidgets.QToolBar("Controls", self)
        tb.setMovable(False)
        tb.setIconSize(QtCore.QSize(20, 20))
        self.addToolBar(QtCore.Qt.ToolBarArea.TopToolBarArea, tb)

        # start / stop
        self.act_start = QtGui.QAction("Старт сканирования", self)
        self.act_start.triggered.connect(self.start_scan)
        tb.addAction(self.act_start)

        self.act_stop = QtGui.QAction("Стоп", self)
        self.act_stop.triggered.connect(self.stop_scan)
        tb.addAction(self.act_stop)

        tb.addSeparator()

        # scan status pill
        self.scan_status = QtWidgets.QLabel("STOP")
        self.scan_status.setAlignment(QtCore.Qt.AlignmentFlag.AlignCenter)
        self.scan_status.setFixedWidth(60)
        self._set_scan_status_style("stop")
        tb.addWidget(self.scan_status)

        tb.addSeparator()

        # speed slider (интервал таймера симулятора)
        lbl_speed = QtWidgets.QLabel("Скорость: ")
        lbl_speed.setStyleSheet("color: #ffebc5;")
        tb.addWidget(lbl_speed)

        self.speed_slider = QtWidgets.QSlider(QtCore.Qt.Orientation.Horizontal)
        self.speed_slider.setMinimum(10)
        self.speed_slider.setMaximum(200)
        self.speed_slider.setValue(60)
        self.speed_slider.setFixedWidth(150)
        self.speed_slider.valueChanged.connect(self.on_speed_changed)
        tb.addWidget(self.speed_slider)

        tb.addSeparator()

        # dynamic range
        lbl_dr = QtWidgets.QLabel("Dyn range, dB: ")
        lbl_dr.setStyleSheet("color: #ffebc5;")
        tb.addWidget(lbl_dr)

        self.dr_spin = QtWidgets.QSpinBox()
        self.dr_spin.setRange(10, 80)
        self.dr_spin.setValue(int(self.map_config.dynamic_range_db))
        self.dr_spin.valueChanged.connect(
            lambda v: self.map_widget.set_dynamic_range(float(v))
        )
        tb.addWidget(self.dr_spin)

        tb.addSeparator()

        # colormap
        lbl_cm = QtWidgets.QLabel("Colormap: ")
        lbl_cm.setStyleSheet("color: #ffebc5;")
        tb.addWidget(lbl_cm)

        self.cm_combo = QtWidgets.QComboBox()
        self.cm_combo.addItems(["inferno", "viridis", "plasma", "turbo"])
        self.cm_combo.setCurrentText(self.map_config.colormap)
        self.cm_combo.currentTextChanged.connect(self.on_colormap_changed)
        tb.addWidget(self.cm_combo)

        tb.addSeparator()

        # wireframe 3D
        self.chk_wire = QtWidgets.QCheckBox("Wireframe 3D")
        self.chk_wire.setChecked(True)
        self.chk_wire.setStyleSheet("color: #ffebc5;")
        self.chk_wire.toggled.connect(
            lambda v: self.map3d_widget.set_wireframe_visible(v)
        )
        tb.addWidget(self.chk_wire)

        tb.addSeparator()

        # Show route
        self.chk_route = QtWidgets.QCheckBox("Show route")
        self.chk_route.setChecked(True)
        self.chk_route.setStyleSheet("color: #ffebc5;")
        self.chk_route.toggled.connect(
            lambda v: self.map_widget.set_route_visible(v)
        )
        tb.addWidget(self.chk_route)

        tb.addSeparator()

        # ROI toggle
        self.chk_roi = QtWidgets.QCheckBox("ROI")
        self.chk_roi.setChecked(False)
        self.chk_roi.setStyleSheet("color: #ffebc5;")
        self.chk_roi.toggled.connect(self.on_roi_toggled)
        tb.addWidget(self.chk_roi)

        # Profiles (X/Y slices) toggle
        self.chk_profiles = QtWidgets.QCheckBox("Profiles")
        self.chk_profiles.setChecked(False)
        self.chk_profiles.setStyleSheet("color: #ffebc5;")
        self.chk_profiles.toggled.connect(self.on_profiles_toggled)
        tb.addWidget(self.chk_profiles)


        # Apply ROI → Route
        self.btn_apply_roi = QtWidgets.QToolButton()
        self.btn_apply_roi.setText("Apply ROI")
        self.btn_apply_roi.setToolTip("Построить маршрут по текущему ROI")
        self.btn_apply_roi.clicked.connect(self.on_apply_roi_to_route)
        tb.addWidget(self.btn_apply_roi)

        tb.addSeparator()



        # шаги по X/Y
        lbl_step = QtWidgets.QLabel("Step X/Y (мм): ")
        lbl_step.setStyleSheet("color: #ffebc5;")
        tb.addWidget(lbl_step)

        self.step_x_spin = QtWidgets.QDoubleSpinBox()
        self.step_x_spin.setRange(0.1, 100.0)
        self.step_x_spin.setDecimals(2)
        self.step_x_spin.setValue(2.0)
        tb.addWidget(self.step_x_spin)

        self.step_y_spin = QtWidgets.QDoubleSpinBox()
        self.step_y_spin.setRange(0.1, 100.0)
        self.step_y_spin.setDecimals(2)
        self.step_y_spin.setValue(3.0)
        tb.addWidget(self.step_y_spin)

        tb.addSeparator()

        # fixed range
        lbl_fixed = QtWidgets.QLabel("Fixed min/max: ")
        lbl_fixed.setStyleSheet("color: #ffebc5;")
        tb.addWidget(lbl_fixed)

        self.min_spin = QtWidgets.QDoubleSpinBox()
        self.min_spin.setRange(-100, 200)
        self.min_spin.setValue(0)
        tb.addWidget(self.min_spin)

        self.max_spin = QtWidgets.QDoubleSpinBox()
        self.max_spin.setRange(-100, 200)
        self.max_spin.setValue(60)
        tb.addWidget(self.max_spin)

        act_apply_fixed = QtGui.QAction("Apply", self)
        act_apply_fixed.triggered.connect(
            lambda: self.map_widget.set_fixed_range(
                self.min_spin.value(), self.max_spin.value()
            )
        )
        tb.addAction(act_apply_fixed)

    def _set_scan_status_style(self, status: str):
        if status == "run":
            self.scan_status.setText("RUN")
            self.scan_status.setStyleSheet(
                "QLabel { border-radius: 10px; padding: 2px 6px;"
                "background-color: #155c22; color: #caffd0;"
                "font-weight: bold; font-size: 10px; }"
            )
        elif status == "stop":
            self.scan_status.setText("STOP")
            self.scan_status.setStyleSheet(
                "QLabel { border-radius: 10px; padding: 2px 6px;"
                "background-color: #5c1d1d; color: #ffd0d0;"
                "font-weight: bold; font-size: 10px; }"
            )
        else:  # pause / idle
            self.scan_status.setText(status.upper())
            self.scan_status.setStyleSheet(
                "QLabel { border-radius: 10px; padding: 2px 6px;"
                "background-color: #5c5315; color: #fff7c8;"
                "font-weight: bold; font-size: 10px; }"
            )

    def _build_side_panel(self):
        self.status_card = CardFrame("EMI MAP STATUS")
        frame = self.status_card

        layout = frame.inner_layout()
        layout.setContentsMargins(8, 8, 8, 8)
        layout.setSpacing(6)

        title = QtWidgets.QLabel("GLOBAL STATS")
        title.setStyleSheet(
            "color: #ffde9a; font-size: 11px; font-weight: bold;"
            "letter-spacing: 1px;"
        )
        layout.addWidget(title)

        # big peak label
        self.lbl_peak_big = QtWidgets.QLabel("-- dB")
        self.lbl_peak_big.setAlignment(QtCore.Qt.AlignmentFlag.AlignCenter)
        self.lbl_peak_big.setStyleSheet(
            "color: #00ff88; font-size: 20px; font-weight: bold;"
        )
        layout.addWidget(self.lbl_peak_big)

        grid = QtWidgets.QGridLayout()
        grid.setHorizontalSpacing(4)
        grid.setVerticalSpacing(2)

        self.lbl_peak = QtWidgets.QLabel("Peak:")
        self.lbl_peak_val = QtWidgets.QLabel("--")
        self.lbl_avg = QtWidgets.QLabel("Average:")
        self.lbl_avg_val = QtWidgets.QLabel("--")
        self.lbl_std = QtWidgets.QLabel("Std dev:")
        self.lbl_std_val = QtWidgets.QLabel("--")

        for w in [
            self.lbl_peak,
            self.lbl_avg,
            self.lbl_std,
            self.lbl_peak_val,
            self.lbl_avg_val,
            self.lbl_std_val,
        ]:
            w.setStyleSheet("color: #ffebc5; font-size: 11px;")

        grid.addWidget(self.lbl_peak, 0, 0)
        grid.addWidget(
            self.lbl_peak_val,
            0,
            1,
            alignment=QtCore.Qt.AlignmentFlag.AlignRight,
        )
        grid.addWidget(self.lbl_avg, 1, 0)
        grid.addWidget(
            self.lbl_avg_val,
            1,
            1,
            alignment=QtCore.Qt.AlignmentFlag.AlignRight,
        )
        grid.addWidget(self.lbl_std, 2, 0)
        grid.addWidget(
            self.lbl_std_val,
            2,
            1,
            alignment=QtCore.Qt.AlignmentFlag.AlignRight,
        )

        layout.addLayout(grid)

        layout.addSpacing(8)

        self.lbl_cov = QtWidgets.QLabel("Coverage:")
        self.lbl_cov_val = QtWidgets.QLabel("0.0 % (0/0)")
        self.lbl_cov.setStyleSheet("color: #ffebc5; font-size: 11px;")
        self.lbl_cov_val.setStyleSheet("color: #ffebc5; font-size: 11px;")

        cov_layout = QtWidgets.QHBoxLayout()
        cov_layout.addWidget(self.lbl_cov)
        cov_layout.addStretch()
        cov_layout.addWidget(self.lbl_cov_val)
        layout.addLayout(cov_layout)

        self.cov_progress = QtWidgets.QProgressBar()
        self.cov_progress.setRange(0, 1000)
        self.cov_progress.setValue(0)
        self.cov_progress.setTextVisible(False)
        self.cov_progress.setFixedHeight(10)
        self.cov_progress.setStyleSheet(
            """
            QProgressBar {
                background-color: #2b1a06;
                border-radius: 4px;
            }
            QProgressBar::chunk {
                background-color: #ffb23a;
                border-radius: 4px;
            }
            """
        )
        layout.addWidget(self.cov_progress)

        layout.addSpacing(10)

        sep = QtWidgets.QFrame()
        sep.setFrameShape(QtWidgets.QFrame.Shape.HLine)
        sep.setStyleSheet("color: #444;")
        layout.addWidget(sep)

        cursor_title = QtWidgets.QLabel("CURSOR")
        cursor_title.setStyleSheet(
            "color: #ffde9a; font-size: 11px; font-weight: bold;"
        )
        layout.addWidget(cursor_title)

        self.lbl_cursor_xy = QtWidgets.QLabel("X: -,  Y: - (мм)")
        self.lbl_cursor_val = QtWidgets.QLabel("Value: -")
        self.lbl_cursor_xy.setStyleSheet("color: #ffebc5; font-size: 11px;")
        self.lbl_cursor_val.setStyleSheet("color: #ffebc5; font-size: 11px;")
        layout.addWidget(self.lbl_cursor_xy)
        layout.addWidget(self.lbl_cursor_val)

        layout.addSpacing(10)

        sep2 = QtWidgets.QFrame()
        sep2.setFrameShape(QtWidgets.QFrame.Shape.HLine)
        sep2.setStyleSheet("color: #444;")
        layout.addWidget(sep2)

        log_title = QtWidgets.QLabel("LOG")
        log_title.setStyleSheet(
            "color: #ffde9a; font-size: 11px; font-weight: bold;"
        )
        layout.addWidget(log_title)

        self.log_widget.setMinimumHeight(180)
        layout.addWidget(self.log_widget, stretch=1)

    def _build_control_panel(self):
        """
        Левая колонка: уже созданные cnc_panel и tinysa_panel.
        """
        self.control_card = CardFrame("CONTROL PANEL")
        frame = self.control_card

        layout = frame.inner_layout()
        layout.setContentsMargins(8, 8, 8, 8)
        layout.setSpacing(8)

        title_cnc = QtWidgets.QLabel("CNC CONTROL")
        title_cnc.setStyleSheet("color: #bbb; font-weight: bold;")
        layout.addWidget(title_cnc)

        layout.addWidget(self.cnc_panel)

        self.btn_move_to_cursor = QtWidgets.QToolButton()
        self.btn_move_to_cursor.setText("Move CNC to cursor")
        self.btn_move_to_cursor.setCheckable(True)
        self.btn_move_to_cursor.setToolTip(
            "Режим: клик по 2D-карте двигает CNC в ближайшую точку сетки"
        )
        self.btn_move_to_cursor.setStyleSheet(
            "QToolButton {"
            "  color: #ffebc5;"
            "  background-color: #333333;"
            "  border: 1px solid #555555;"
            "  border-radius: 3px;"
            "  padding: 3px 6px;"
            "}"
            "QToolButton:checked {"
            "  background-color: #e68a00;"
            "  color: #1b1b1b;"
            "  border: 1px solid #ffcc66;"
            "}"
        )

        self.btn_move_to_cursor.toggled.connect(self.on_move_to_cursor_toggled)
        layout.addWidget(self.btn_move_to_cursor)

        sep = QtWidgets.QFrame()
        sep.setFrameShape(QtWidgets.QFrame.Shape.HLine)
        sep.setStyleSheet("color: #444;")
        layout.addWidget(sep)

        title_tsa = QtWidgets.QLabel("TinySA ULTRA")
        title_tsa.setStyleSheet(
            "color: #ffde9a; font-size: 11px; font-weight: bold;"
        )
        layout.addWidget(title_tsa)
        layout.addWidget(self.tinysa_panel)

        layout.addStretch()

    # --------------------------------------------------------
    # SLOTS / LOGIC
    # --------------------------------------------------------

    def start_scan(self):
        self.map_widget.reset_values()
        self._set_scan_status_style("run")
        self.log_service.log("INFO", "Scan started", module="scan")

        self._scan_step_idx = 0
        self.simulator.start()

    def stop_scan(self):
        if self.simulator.is_running():
            self.log_service.log("INFO", "Scan stopped", module="scan")
        self.simulator.stop()
        self._set_scan_status_style("stop")

    def on_speed_changed(self, value: int):
        self.simulator.set_speed(int(value))
        self.log_service.log("DEBUG", f"Speed set to {value} ms", module="ui")

    def on_colormap_changed(self, name: str):
        self.map_widget.set_colormap(name)
        x_axis, y_axis, z_vals, visited = self.map_widget.get_grid_data()
        if z_vals is not None:
            self.map3d_widget.update_from_map(
                x_axis, y_axis, z_vals, visited, colormap_name=name
            )
        self.log_service.log("DEBUG", f"Colormap changed to {name}", module="ui")

    def on_point_measured(self, ix: int, iy: int, x: float, y: float, value_db: float):
        # значение для карты – из pipeline, если оно есть; иначе fallback на value_db
        map_val = self._last_map_value
        if not np.isfinite(map_val):
            map_val = float(value_db)

        self.map_widget.set_value_by_index(ix, iy, map_val)
        self.map_widget.set_current_position(x, y)

        self._scan_step_idx += 1
        try:
            self.map_widget.update_route_progress(self._scan_step_idx)
        except AttributeError:
            pass

        # 3D обновляем не на каждом шаге, а, например, раз в 5 точек
        if self._scan_step_idx % 5 == 0 or not self.simulator.is_running():
            x_axis, y_axis, z_vals, visited = self.map_widget.get_grid_data()
            if z_vals is not None:
                self.map3d_widget.update_from_map(
                    x_axis,
                    y_axis,
                    z_vals,
                    visited,
                    colormap_name=self.map_config.colormap,
                )

        self.log_service.log(
            "TRACE",
            f"Measured point ix={ix}, iy={iy}, x={x:.2f}, y={y:.2f}, value={map_val:.2f} dB",
            module="scan",
        )

    def on_spectrum_updated(self, freqs, mags):
        self._last_freqs = np.asarray(freqs, dtype=float)
        self._last_raw_mags = np.asarray(mags, dtype=float)

        processed, map_val = self.pipeline.process(
            self._last_freqs, self._last_raw_mags
        )
        self._last_map_value = map_val

        self.spectrum_panel.update_spectrum(self._last_freqs, processed)

    def on_cursor_hover(self, x: float, y: float, v: float):
        if np.isfinite(v):
            self._cursor_x = float(x)
            self._cursor_y = float(y)

            self.lbl_cursor_xy.setText(f"X: {x:.2f} мм,  Y: {y:.2f} мм")
            self.lbl_cursor_val.setText(f"Value: {v:.2f} {self.map_config.unit}")

            self.map3d_widget.set_probe_marker(x, y)

            if not self.simulator.is_running():
                freqs, mags, _ = self.simulator.probe_spectrum(x, y)
                self.spectrum_panel.update_spectrum(freqs, mags)
                self.log_service.log(
                    "TRACE",
                    f"Probe at x={x:.2f}, y={y:.2f}, value={v:.2f}",
                    module="probe",
                )
        else:
            self._cursor_x = float("nan")
            self._cursor_y = float("nan")

            self.lbl_cursor_xy.setText("X: -,  Y: - (мм)")
            self.lbl_cursor_val.setText("Value: -")
            self.map3d_widget.clear_probe_marker()

    def on_stats_updated(
        self, peak: float, avg: float, std: float, measured: int, total: int
    ):
        if np.isfinite(peak):
            self.lbl_peak_big.setText(f"{peak:.2f} {self.map_config.unit}")
            self.lbl_peak_val.setText(f"{peak:.2f}")
            self.lbl_avg_val.setText(f"{avg:.2f}")
            self.lbl_std_val.setText(f"{std:.2f}")
        else:
            self.lbl_peak_big.setText("-- dB")
            self.lbl_peak_val.setText("--")
            self.lbl_avg_val.setText("--")
            self.lbl_std_val.setText("--")

        cov = 0.0 if total == 0 else measured * 100.0 / total
        self.lbl_cov_val.setText(f"{cov:.1f} %  ({measured}/{total})")
        self.cov_progress.setValue(int(cov * 10))

    # --------------------------------------------------------
    # ROI / ROUTE
    # --------------------------------------------------------

    def on_roi_toggled(self, checked: bool):
        self.map_widget.enable_roi(checked)
        if checked:
            self.log_service.log("DEBUG", "ROI enabled", module="ui")
        else:
            self.log_service.log("DEBUG", "ROI disabled", module="ui")

    def on_profiles_toggled(self, checked: bool):
        # профили не должны работать в режиме Move-to-cursor
        effective = checked and (not self._move_to_cursor_mode)
        self.map_widget.set_profiles_enabled(effective)

        state_str = "enabled" if effective else "disabled"
        self.log_service.log(
            "DEBUG",
            f"Profiles {state_str} (button={checked}, move_to_cursor={self._move_to_cursor_mode})",
            module="ui",
        )


    def on_roi_changed(self, x_min: float, y_min: float, x_max: float, y_max: float):
        self._roi_rect = (x_min, y_min, x_max, y_max)
        self.log_service.log(
            "TRACE",
            f"ROI changed: x=[{x_min:.2f}; {x_max:.2f}], y=[{y_min:.2f}; {y_max:.2f}]",
            module="roi",
        )

    def on_apply_roi_to_route(self):
        if self._roi_rect is None:
            self.log_service.log("WARN", "Cannot apply ROI: ROI is not set", module="roi")
            return

        x_min, y_min, x_max, y_max = self._roi_rect
        x0, x1 = sorted((x_min, x_max))
        y0, y1 = sorted((y_min, y_max))

        dx = float(self.step_x_spin.value())
        dy = float(self.step_y_spin.value())

        params = ScanGridParams(
            x_min=x0,
            x_max=x1,
            y_min=y0,
            y_max=y1,
            dx=dx,
            dy=dy,
        )

        xs, ys, path_ij, path_xy = generate_serpentine(params)
        if not path_xy:
            self.log_service.log(
                "WARN",
                "Cannot build route: empty grid for given ROI/steps",
                module="roi",
            )
            return

        self.map_widget.setup_grid(xs, ys)
        self.map_widget.set_route(path_xy)
        self.map_widget.set_route_visible(self.chk_route.isChecked())
        self._scan_step_idx = 0

        was_running = self.simulator.is_running()
        if was_running:
            self.simulator.stop()

        interval_ms = int(self.speed_slider.value())
        self.simulator = ScanSimulator(xs, ys, interval_ms=interval_ms, parent=self)
        self.simulator.pointMeasured.connect(self.on_point_measured)
        self.simulator.spectrumUpdated.connect(self.on_spectrum_updated)
        self.simulator.set_path(path_ij)

        self.log_service.log(
            "INFO",
            f"ROI route built: {len(path_xy)} points, grid {xs.size}x{ys.size}",
            module="roi",
        )

        if was_running:
            self.simulator.start()

    # --------------------------------------------------------
    # CNC / TinySA взаимодействие
    # --------------------------------------------------------

    def on_cnc_info(self, text: str):
        self.log_service.log("INFO", text, module="cnc")

    def on_cnc_status(self, x: float, y: float, z: float):
        try:
            self.map_widget.set_current_position(x, y)
        except Exception:
            pass

    def on_tinysa_info(self, text: str):
        self.log_service.log("INFO", text, module="tinysa")

    def on_tinysa_connection_changed(self, connected: bool):
        state = "connected" if connected else "disconnected"
        self.log_service.log("DEBUG", f"TinySA {state}", module="tinysa")

    def on_tinysa_config_changed(self, cfg: TinySAConfig):
        self.log_service.log(
            "DEBUG",
            (
                f"TinySA config updated: "
                f"{cfg.start_freq_mhz:.3f}-{cfg.stop_freq_mhz:.3f} MHz, "
                f"ref={cfg.ref_level_db:.1f} dB, RBW={cfg.rbw_khz:.1f} kHz, "
                f"VBW={cfg.vbw_khz:.1f} kHz, det={cfg.detector}, trace={cfg.trace_mode}"
            ),
            module="tinysa",
        )

    # --------------------------------------------------------
    # Move CNC to cursor
    # --------------------------------------------------------

    def on_move_to_cursor_toggled(self, checked: bool):
        self._move_to_cursor_mode = checked

        # профили не работают, когда включён Move-to-cursor
        if hasattr(self, "chk_profiles"):
            effective = self.chk_profiles.isChecked() and (not self._move_to_cursor_mode)
            self.map_widget.set_profiles_enabled(effective)

        if checked:
            self.log_service.log(
                "INFO",
                "Move-to-cursor ON: кликай по 2D карте, CNC поедет в ближайшую точку сетки.",
                module="ui",
            )
        else:
            self.log_service.log("INFO", "Move-to-cursor OFF.", module="ui")

    def on_map_clicked(self, x: float, y: float, v: float):
        self._cursor_x = float(x)
        self._cursor_y = float(y)

        if not self._move_to_cursor_mode:
            return

        if not self.cnc_panel.is_connected():
            self.log_service.log(
                "WARN",
                "Move-to-cursor: CNC не подключен.",
                module="ui",
            )
            return

        x_axis, y_axis, _, _ = self.map_widget.get_grid_data()
        if x_axis is None or y_axis is None:
            self.log_service.log(
                "WARN",
                "Move-to-cursor: сетка карты не инициализирована.",
                module="ui",
            )
            return

        x_arr = np.asarray(x_axis, dtype=float)
        y_arr = np.asarray(y_axis, dtype=float)

        x_snap = float(x_arr[np.argmin(np.abs(x_arr - x))])
        y_snap = float(y_arr[np.argmin(np.abs(y_arr - y))])

        self.log_service.log(
            "INFO",
            f"Move-to-cursor: click=({x:.2f}, {y:.2f}) мм → snap=({x_snap:.2f}, {y_snap:.2f}) мм",
            module="ui",
        )

        ok = self.cnc_panel.move_to_xy(x_snap, y_snap)
        if not ok:
            self.log_service.log(
                "WARN",
                "Move-to-cursor: перемещение не удалось.",
                module="ui",
            )
