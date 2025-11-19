# ui/cnc_panel.py

from __future__ import annotations

from typing import Callable, Optional

from PyQt6 import QtWidgets, QtCore

from core.cnc_controller import CNCController, list_cnc_ports
from widgets.status_led import StatusLed


class CncPanel(QtWidgets.QGroupBox):
    """
    Панель подключения и статуса CNC.

    Сигналы:
      sig_info(str)           — текстовая инфа (для логгера)
      sig_status(x,y,z:float) — текущая координата стола (рабочая, с учётом home-offset)
    """

    sig_info = QtCore.pyqtSignal(str)
    sig_status = QtCore.pyqtSignal(float, float, float)

    def __init__(self,
                 controller_factory: Callable[[str], CNCController],
                 parent: Optional[QtWidgets.QWidget] = None):
        super().__init__("CNC", parent)
        self._factory = controller_factory
        self._ctrl: Optional[CNCController] = None

        self._build_ui()

        self._poll_timer = QtCore.QTimer(self)
        self._poll_timer.setInterval(500)
        self._poll_timer.timeout.connect(self._poll_status)

    # --------------------------------------------------------
    # UI
    # --------------------------------------------------------

    def _build_ui(self):
        self.setStyleSheet(
            "QGroupBox { color: #ffde9a; border: 1px solid #e6a326; "
            "border-radius: 4px; margin-top: 6px; } "
            "QGroupBox::title { subcontrol-origin: margin; left: 6px; "
            "padding: 0 2px; } "
            "QLabel { color: #ffebc5; font-size: 10px; } "
            "QComboBox, QLineEdit, QDoubleSpinBox { font-size: 10px; } "
            "QPushButton { font-size: 10px; } "
        )

        layout = QtWidgets.QVBoxLayout(self)
        layout.setContentsMargins(6, 8, 6, 6)
        layout.setSpacing(4)

        # --- row: порт + TX/RX + refresh ---
        row_port = QtWidgets.QHBoxLayout()
        lbl_port = QtWidgets.QLabel("Port:")
        self.cmb_port = QtWidgets.QComboBox()
        self.btn_refresh = QtWidgets.QPushButton("⟳")
        self.btn_refresh.setFixedWidth(26)

        # мини-LEDы TX/RX
        self.led_tx = StatusLed(diameter=8)
        self.led_rx = StatusLed(diameter=8)

        row_port.addWidget(lbl_port)
        row_port.addWidget(self.cmb_port, stretch=1)

        lbl_tx = QtWidgets.QLabel("TX")
        lbl_tx.setStyleSheet("color: #ffebc5; font-size: 9px;")
        lbl_rx = QtWidgets.QLabel("RX")
        lbl_rx.setStyleSheet("color: #ffebc5; font-size: 9px;")

        row_port.addWidget(lbl_tx)
        row_port.addWidget(self.led_tx)
        row_port.addWidget(lbl_rx)
        row_port.addWidget(self.led_rx)

        row_port.addWidget(self.btn_refresh)
        layout.addLayout(row_port)

        # --- row: connect / disconnect + статус + led ---
        row_conn = QtWidgets.QHBoxLayout()
        self.btn_connect = QtWidgets.QPushButton("Connect")
        self.btn_disconnect = QtWidgets.QPushButton("Disconnect")
        self.btn_disconnect.setEnabled(False)

        self.lbl_small_status = QtWidgets.QLabel("offline")
        self.lbl_small_status.setAlignment(
            QtCore.Qt.AlignmentFlag.AlignRight | QtCore.Qt.AlignmentFlag.AlignVCenter
        )

        self.led_status = StatusLed(diameter=10)

        row_conn.addWidget(self.btn_connect)
        row_conn.addWidget(self.btn_disconnect)
        row_conn.addWidget(self.lbl_small_status)
        row_conn.addWidget(self.led_status)
        layout.addLayout(row_conn)

        # --- позиция ---
        self.lbl_pos = QtWidgets.QLabel("Pos: X=0.000 Y=0.000 Z=0.000")
        layout.addWidget(self.lbl_pos)

        # --- feed + шаги ---
        row_feed = QtWidgets.QHBoxLayout()
        lbl_feed = QtWidgets.QLabel("Feed:")
        self.feed_spin = QtWidgets.QDoubleSpinBox()
        self.feed_spin.setRange(10.0, 10000.0)
        self.feed_spin.setDecimals(1)
        self.feed_spin.setValue(800.0)

        row_feed.addWidget(lbl_feed)
        row_feed.addWidget(self.feed_spin)
        layout.addLayout(row_feed)

        row_step = QtWidgets.QHBoxLayout()
        lbl_xy_step = QtWidgets.QLabel("XY step:")
        self.xy_step_spin = QtWidgets.QDoubleSpinBox()
        self.xy_step_spin.setRange(0.01, 100.0)
        self.xy_step_spin.setDecimals(2)
        self.xy_step_spin.setValue(1.0)

        lbl_z_step = QtWidgets.QLabel("Z step:")
        self.z_step_spin = QtWidgets.QDoubleSpinBox()
        self.z_step_spin.setRange(0.01, 50.0)
        self.z_step_spin.setDecimals(2)
        self.z_step_spin.setValue(0.5)

        row_step.addWidget(lbl_xy_step)
        row_step.addWidget(self.xy_step_spin)
        row_step.addWidget(lbl_z_step)
        row_step.addWidget(self.z_step_spin)
        layout.addLayout(row_step)

        # --- jog grid ---
        jog_grid = QtWidgets.QGridLayout()
        jog_grid.setHorizontalSpacing(2)
        jog_grid.setVerticalSpacing(2)

        self.btn_y_plus = QtWidgets.QPushButton("Y+")
        self.btn_y_minus = QtWidgets.QPushButton("Y-")
        self.btn_x_plus = QtWidgets.QPushButton("X+")
        self.btn_x_minus = QtWidgets.QPushButton("X-")
        self.btn_z_plus = QtWidgets.QPushButton("Z+")
        self.btn_z_minus = QtWidgets.QPushButton("Z-")

        for b in [
            self.btn_y_plus, self.btn_y_minus,
            self.btn_x_plus, self.btn_x_minus,
            self.btn_z_plus, self.btn_z_minus,
        ]:
            b.setMinimumWidth(40)

        jog_grid.addWidget(self.btn_y_plus, 0, 1)
        jog_grid.addWidget(self.btn_x_minus, 1, 0)
        jog_grid.addWidget(self.btn_x_plus, 1, 2)
        jog_grid.addWidget(self.btn_y_minus, 2, 1)
        jog_grid.addWidget(self.btn_z_plus, 0, 3)
        jog_grid.addWidget(self.btn_z_minus, 2, 3)

        layout.addLayout(jog_grid)

        # --- Home row ---
        row_home = QtWidgets.QHBoxLayout()
        self.btn_set_home = QtWidgets.QPushButton("Set Home Here")
        self.btn_go_home = QtWidgets.QPushButton("Go Home")
        row_home.addWidget(self.btn_set_home)
        row_home.addWidget(self.btn_go_home)
        layout.addLayout(row_home)

        # --- Probe settings (для будущего ScanEngine) ---
        row_probe1 = QtWidgets.QHBoxLayout()
        lbl_z_up = QtWidgets.QLabel("Z up:")
        self.z_up_spin = QtWidgets.QDoubleSpinBox()
        self.z_up_spin.setRange(-100.0, 100.0)
        self.z_up_spin.setDecimals(2)
        self.z_up_spin.setValue(10.0)
        self.z_up_spin.setSuffix(" mm")

        lbl_z_down = QtWidgets.QLabel("Z down:")
        self.z_down_spin = QtWidgets.QDoubleSpinBox()
        self.z_down_spin.setRange(-100.0, 100.0)
        self.z_down_spin.setDecimals(2)
        self.z_down_spin.setValue(1.0)
        self.z_down_spin.setSuffix(" mm")

        row_probe1.addWidget(lbl_z_up)
        row_probe1.addWidget(self.z_up_spin)
        row_probe1.addWidget(lbl_z_down)
        row_probe1.addWidget(self.z_down_spin)
        layout.addLayout(row_probe1)

        row_probe2 = QtWidgets.QHBoxLayout()
        lbl_settle = QtWidgets.QLabel("Settle:")
        self.settle_spin = QtWidgets.QDoubleSpinBox()
        self.settle_spin.setRange(0.0, 5000.0)
        self.settle_spin.setDecimals(0)
        self.settle_spin.setValue(200.0)
        self.settle_spin.setSuffix(" ms")

        row_probe2.addWidget(lbl_settle)
        row_probe2.addWidget(self.settle_spin)
        layout.addLayout(row_probe2)

        layout.addStretch()

        # connections
        self.btn_refresh.clicked.connect(self._refresh_ports)
        self.btn_connect.clicked.connect(self._connect)
        self.btn_disconnect.clicked.connect(self._disconnect)

        self.btn_x_plus.clicked.connect(lambda: self._jog("X", +self.xy_step_spin.value()))
        self.btn_x_minus.clicked.connect(lambda: self._jog("X", -self.xy_step_spin.value()))
        self.btn_y_plus.clicked.connect(lambda: self._jog("Y", +self.xy_step_spin.value()))
        self.btn_y_minus.clicked.connect(lambda: self._jog("Y", -self.xy_step_spin.value()))
        self.btn_z_plus.clicked.connect(lambda: self._jog("Z", +self.z_step_spin.value()))
        self.btn_z_minus.clicked.connect(lambda: self._jog("Z", -self.z_step_spin.value()))

        self.btn_set_home.clicked.connect(self._set_home)
        self.btn_go_home.clicked.connect(self._go_home)

        self._set_status_offline()
        self._refresh_ports()

    # --------------------------------------------------------
    # INTERNAL
    # --------------------------------------------------------

    def _set_status_online(self):
        self.lbl_small_status.setText("online")
        self.lbl_small_status.setStyleSheet("color: #46d369; font-weight: bold;")
        self.led_status.set_on()

    def _set_status_offline(self):
        self.lbl_small_status.setText("offline")
        self.lbl_small_status.setStyleSheet("color: #d9534f; font-weight: bold;")
        self.led_status.set_off()

    def _refresh_ports(self):
        self.cmb_port.clear()
        try:
            ports = list_cnc_ports()
        except Exception as e:
            ports = []
            self.cmb_port.addItem("<error>")
            self.cmb_port.setEnabled(False)
            self.sig_info.emit(f"[CNC] Не удалось получить список портов: {e}")
            return

        if not ports:
            self.cmb_port.addItem("<no ports>")
            self.cmb_port.setEnabled(False)
            self.sig_info.emit("[CNC] Порты не найдены")
        else:
            self.cmb_port.setEnabled(True)
            self.cmb_port.addItems(ports)
            self.sig_info.emit(f"[CNC] Ports: {', '.join(ports)}")

    def _connect(self):
        if self._ctrl is not None:
            return

        port = self.cmb_port.currentText().strip()
        if not port or port.startswith("<"):
            self.sig_info.emit("[CNC] Выбери корректный порт")
            self.led_status.flash()
            return

        try:
            self._ctrl = self._factory(port)
            self._ctrl.connect()
            # привязываем индикаторы TX/RX
            try:
                self._ctrl.set_io_callbacks(
                    on_tx=lambda: self.led_tx.flash(),
                    on_rx=lambda: self.led_rx.flash(),
                )
            except Exception:
                self.sig_info.emit("[CNC] Controller has no set_io_callbacks()")
        except Exception as e:
            self._ctrl = None
            self.sig_info.emit(f"[CNC] Ошибка подключения: {e}")
            self._set_status_offline()
            self.btn_connect.setEnabled(True)
            self.btn_disconnect.setEnabled(False)
            self._poll_timer.stop()
            self.led_status.set_error()
            return

        self._set_status_online()
        self.btn_connect.setEnabled(False)
        self.btn_disconnect.setEnabled(True)
        self.sig_info.emit(f"[CNC] Подключено к {port}")
        self._poll_timer.start()
        self.led_status.flash()

    def _disconnect(self):
        if self._ctrl is not None:
            try:
                self._ctrl.close()
            except Exception:
                pass
            self._ctrl = None

        self._set_status_offline()
        self.btn_connect.setEnabled(True)
        self.btn_disconnect.setEnabled(False)
        self.sig_info.emit("[CNC] Отключено")
        self._poll_timer.stop()
        self.led_status.flash()
        self.led_tx.set_off()
        self.led_rx.set_off()

    def _poll_status(self):
        if self._ctrl is None:
            return
        try:
            st = self._ctrl.query_status()
            if not st:
                return
            pos = st.get("WPos") or st.get("MPos") or (0.0, 0.0, 0.0)
            x, y, z = pos
            self.lbl_pos.setText(f"Pos: X={x:.3f} Y={y:.3f} Z={z:.3f}")
            self.sig_status.emit(float(x), float(y), float(z))
        except Exception as e:
            self.sig_info.emit(f"[CNC] poll error: {e}")
            self.led_status.set_error()

    def _jog(self, axis: str, dist: float):
        if self._ctrl is None:
            self.sig_info.emit("[CNC] Not connected")
            self.led_status.flash()
            return
        feed = float(self.feed_spin.value())
        try:
            self._ctrl.jog_relative(axis, dist, feed)
            self.sig_info.emit(f"[CNC] Jog {axis}{dist:+.3f} at F{feed:.1f}")
            self.led_status.flash()
        except Exception as e:
            self.sig_info.emit(f"[CNC] Jog error: {e}")
            self.led_status.set_error()

    def _set_home(self):
        if self._ctrl is None:
            self.sig_info.emit("[CNC] Not connected")
            self.led_status.flash()
            return
        ok = self._ctrl.set_home_here()
        if ok:
            self.sig_info.emit("[CNC] Home set to current position")
            self.led_status.flash()
        else:
            self.sig_info.emit("[CNC] Failed to set home")
            self.led_status.set_error()

    def _go_home(self):
        if self._ctrl is None:
            self.sig_info.emit("[CNC] Not connected")
            self.led_status.flash()
            return
        self.sig_info.emit("[CNC] Going home")
        try:
            self._ctrl.go_home(
                feed_xy=float(self.feed_spin.value()),
                feed_z=300.0,
            )
            self.led_status.flash()
        except Exception as e:
            self.sig_info.emit(f"[CNC] Go home error: {e}")
            self.led_status.set_error()

    # --------------------------------------------------------
    # PUBLIC API
    # --------------------------------------------------------

    def is_connected(self) -> bool:
        """
        Простой флаг: подключен ли сейчас контроллер CNC.
        """
        return self._ctrl is not None

    def move_to_xy(self, x: float, y: float) -> bool:
        """
        Абсолютное перемещение в точку (x, y) в миллиметрах в ЛОГИЧЕСКИХ координатах.

        Использует тот же feed, что и JOG.
        Неблокирующее: использует move_xy_async().
        """
        if self._ctrl is None:
            self.sig_info.emit("[CNC] Not connected")
            self.led_status.flash()
            return False

        feed = float(self.feed_spin.value())
        try:
            self.sig_info.emit(
                f"[CNC] Move to X={x:.3f} Y={y:.3f} at F{feed:.1f}"
            )
            self._ctrl.move_xy_async(x, y, feed)
            self.led_status.flash()
            return True
        except Exception as e:
            self.sig_info.emit(f"[CNC] Move error: {e}")
            self.led_status.set_error()
            return False

    def get_probe_z_up(self) -> float:
        """Высота Z_up (мм), куда поднимаем зонд между точками сканирования."""
        return float(self.z_up_spin.value())

    def get_probe_z_down(self) -> float:
        """Рабочая высота Z_down (мм) над платой в точке измерения."""
        return float(self.z_down_spin.value())

    def get_probe_settle_ms(self) -> int:
        """Время ожидания (мс) после опускания зонда перед измерением."""
        return int(self.settle_spin.value())
