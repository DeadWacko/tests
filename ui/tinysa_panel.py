# ui/tinysa_panel.py

from __future__ import annotations

from typing import Optional, Callable

from PyQt6 import QtWidgets, QtCore

from core import TinySADevice, TinySAConfig
from core.cnc_controller import list_cnc_ports
from widgets.status_led import StatusLed



class TinySaPanel(QtWidgets.QGroupBox):
    """
    Панель управления TinySA Ultra (пока без реального протокола).

    Сигналы:
      sig_info(str)                     — сообщения для логгера
      sig_connection_changed(bool)      — подключено / нет
      sig_config_changed(TinySAConfig)  — новая конфигурация
    """

    sig_info = QtCore.pyqtSignal(str)
    sig_connection_changed = QtCore.pyqtSignal(bool)
    sig_config_changed = QtCore.pyqtSignal(TinySAConfig)

    def __init__(self,
                 device_factory: Callable[[str], TinySADevice],
                 parent: Optional[QtWidgets.QWidget] = None):
        super().__init__("TinySA", parent)
        self._factory = device_factory
        self._dev: Optional[TinySADevice] = None
        self._current_port: str = ""

        self._build_ui()
        self._update_status()
        self._refresh_ports()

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
            "QDoubleSpinBox, QComboBox { font-size: 10px; } "
            "QPushButton { font-size: 10px; } "
        )

        layout = QtWidgets.QVBoxLayout(self)
        layout.setContentsMargins(6, 8, 6, 6)
        layout.setSpacing(4)

        # --- row: Port + refresh ---
        row_port = QtWidgets.QHBoxLayout()
        lbl_port = QtWidgets.QLabel("Port:")
        self.cmb_port = QtWidgets.QComboBox()
        self.btn_refresh = QtWidgets.QPushButton("⟳")
        self.btn_refresh.setFixedWidth(26)

        row_port.addWidget(lbl_port)
        row_port.addWidget(self.cmb_port, stretch=1)
        row_port.addWidget(self.btn_refresh)

        layout.addLayout(row_port)

        # --- верхняя строка: статус + кнопки + led ---
        row_top = QtWidgets.QHBoxLayout()
        self.btn_connect = QtWidgets.QPushButton("Connect")
        self.btn_disconnect = QtWidgets.QPushButton("Disconnect")
        self.btn_disconnect.setEnabled(False)

        self.lbl_status = QtWidgets.QLabel("offline")
        self.lbl_status.setAlignment(
            QtCore.Qt.AlignmentFlag.AlignRight | QtCore.Qt.AlignmentFlag.AlignVCenter
        )

        self.led_status = StatusLed(diameter=10)

        row_top.addWidget(self.btn_connect)
        row_top.addWidget(self.btn_disconnect)
        row_top.addWidget(self.lbl_status)
        row_top.addWidget(self.led_status)

        layout.addLayout(row_top)

        # --- частоты ---
        row_freq = QtWidgets.QHBoxLayout()
        lbl_start = QtWidgets.QLabel("Start, MHz:")
        self.spin_start = QtWidgets.QDoubleSpinBox()
        self.spin_start.setRange(0.001, 6000.0)
        self.spin_start.setDecimals(3)
        self.spin_start.setValue(30.0)

        lbl_stop = QtWidgets.QLabel("Stop, MHz:")
        self.spin_stop = QtWidgets.QDoubleSpinBox()
        self.spin_stop.setRange(0.001, 6000.0)
        self.spin_stop.setDecimals(3)
        self.spin_stop.setValue(1000.0)

        row_freq.addWidget(lbl_start)
        row_freq.addWidget(self.spin_start)
        row_freq.addWidget(lbl_stop)
        row_freq.addWidget(self.spin_stop)
        layout.addLayout(row_freq)

        # --- ref level ---
        row_ref = QtWidgets.QHBoxLayout()
        lbl_ref = QtWidgets.QLabel("Ref level, dB:")
        self.spin_ref = QtWidgets.QDoubleSpinBox()
        self.spin_ref.setRange(-120.0, 40.0)
        self.spin_ref.setDecimals(1)
        self.spin_ref.setValue(0.0)

        row_ref.addWidget(lbl_ref)
        row_ref.addWidget(self.spin_ref)
        layout.addLayout(row_ref)

        # --- RBW / VBW ---
        row_bw = QtWidgets.QHBoxLayout()
        lbl_rbw = QtWidgets.QLabel("RBW, kHz:")
        self.spin_rbw = QtWidgets.QDoubleSpinBox()
        self.spin_rbw.setRange(0.1, 1000.0)
        self.spin_rbw.setDecimals(1)
        self.spin_rbw.setValue(10.0)

        lbl_vbw = QtWidgets.QLabel("VBW, kHz:")
        self.spin_vbw = QtWidgets.QDoubleSpinBox()
        self.spin_vbw.setRange(0.1, 1000.0)
        self.spin_vbw.setDecimals(1)
        self.spin_vbw.setValue(10.0)

        row_bw.addWidget(lbl_rbw)
        row_bw.addWidget(self.spin_rbw)
        row_bw.addWidget(lbl_vbw)
        row_bw.addWidget(self.spin_vbw)
        layout.addLayout(row_bw)

        # --- detector / trace ---
        row_det = QtWidgets.QHBoxLayout()
        lbl_det = QtWidgets.QLabel("Detector:")
        self.cmb_detector = QtWidgets.QComboBox()
        self.cmb_detector.addItems(["peak", "avg", "rms"])

        lbl_trace = QtWidgets.QLabel("Trace:")
        self.cmb_trace = QtWidgets.QComboBox()
        self.cmb_trace.addItems(["clear", "maxhold", "average"])

        row_det.addWidget(lbl_det)
        row_det.addWidget(self.cmb_detector)
        row_det.addWidget(lbl_trace)
        row_det.addWidget(self.cmb_trace)
        layout.addLayout(row_det)

        # --- кнопка Apply ---
        self.btn_apply = QtWidgets.QPushButton("Apply")
        layout.addWidget(self.btn_apply)

        layout.addStretch()

        # connections
        self.btn_connect.clicked.connect(self._on_connect)
        self.btn_disconnect.clicked.connect(self._on_disconnect)
        self.btn_apply.clicked.connect(self._on_apply)
        self.btn_refresh.clicked.connect(self._refresh_ports)

    # --------------------------------------------------------
    # INTERNAL
    # --------------------------------------------------------

    def _update_status(self):
        if self._dev is not None and self._dev.is_connected():
            self.lbl_status.setText("online")
            self.lbl_status.setStyleSheet("color: #46d369; font-weight: bold;")
            self.btn_connect.setEnabled(False)
            self.btn_disconnect.setEnabled(True)
            self.led_status.set_on()
        else:
            self.lbl_status.setText("offline")
            self.lbl_status.setStyleSheet("color: #d9534f; font-weight: bold;")
            self.btn_connect.setEnabled(True)
            self.btn_disconnect.setEnabled(False)
            self.led_status.set_off()

    def _current_config(self) -> TinySAConfig:
        return TinySAConfig(
            start_freq_mhz=float(self.spin_start.value()),
            stop_freq_mhz=float(self.spin_stop.value()),
            ref_level_db=float(self.spin_ref.value()),
            rbw_khz=float(self.spin_rbw.value()),
            vbw_khz=float(self.spin_vbw.value()),
            detector=self.cmb_detector.currentText(),
            trace_mode=self.cmb_trace.currentText(),
        )

    def _refresh_ports(self):
        self.cmb_port.clear()
        try:
            ports = list_cnc_ports()  # пока используем общий список serial-портов
        except Exception as e:
            ports = []
            self.cmb_port.addItem("<error>")
            self.cmb_port.setEnabled(False)
            self.sig_info.emit(f"[TinySA] Не удалось получить список портов: {e}")
            return

        if not ports:
            self.cmb_port.addItem("<no ports>")
            self.cmb_port.setEnabled(False)
            self.sig_info.emit("[TinySA] Порты не найдены")
        else:
            self.cmb_port.setEnabled(True)
            self.cmb_port.addItems(ports)
            self.sig_info.emit(f"[TinySA] Ports: {', '.join(ports)}")

    # --------------------------------------------------------
    # SLOTS
    # --------------------------------------------------------

    def _on_connect(self):
        port = self.cmb_port.currentText().strip()
        if not port or port.startswith("<"):
            self.sig_info.emit("[TinySA] Выбери корректный порт")
            self.led_status.flash()
            return

        self._current_port = port

        if self._dev is None:
            self._dev = self._factory(port)
        try:
            self._dev.connect()
            self.sig_info.emit(f"[TinySA] Connected to {port} (stub)")
            self.sig_connection_changed.emit(True)
            self.led_status.set_on()
            self.led_status.flash()
        except Exception as e:
            self.sig_info.emit(f"[TinySA] Connect error: {e}")
            self.led_status.set_error()
        self._update_status()

    def _on_disconnect(self):
        if self._dev is None:
            return
        try:
            self._dev.disconnect()
            self.sig_info.emit(f"[TinySA] Disconnected from {self._current_port or '?'}")
            self.sig_connection_changed.emit(False)
            self.led_status.flash()
        except Exception as e:
            self.sig_info.emit(f"[TinySA] Disconnect error: {e}")
            self.led_status.set_error()
        self._update_status()

    def _on_apply(self):
        cfg = self._current_config()
        if self._dev is not None and self._dev.is_connected():
            try:
                self._dev.apply_config(cfg)
                self.sig_info.emit(
                    f"[TinySA] Apply config: {cfg.start_freq_mhz:.3f}-{cfg.stop_freq_mhz:.3f} MHz, "
                    f"ref={cfg.ref_level_db:.1f} dB, RBW={cfg.rbw_khz:.1f} kHz, "
                    f"VBW={cfg.vbw_khz:.1f} kHz, det={cfg.detector}, trace={cfg.trace_mode}"
                )
                self.led_status.flash()
            except Exception as e:
                self.sig_info.emit(f"[TinySA] Apply error: {e}")
                self.led_status.set_error()
        else:
            self.sig_info.emit("[TinySA] Apply config (offline, только UI)")
            self.led_status.flash()

        self.sig_config_changed.emit(cfg)
