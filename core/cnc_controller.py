# core/cnc_controller.py

from __future__ import annotations

import time
import re
from typing import Optional, Dict, Any, Callable


try:
    import serial
    import serial.tools.list_ports
except ImportError:
    serial = None  # type: ignore


class CNCController:
    """
    Простой GRBL-контроллер для CNC3018.

    Ожидается прошивка вида GRBL:
      - статус через '?'
      - команды G0/G1/G90/G91
    """

    def __init__(self, port: str, baudrate: int = 115200, timeout: float = 1.0):
        self.port = port
        self.baudrate = baudrate
        self.timeout = timeout
        self.ser: Optional["serial.Serial"] = None  # type: ignore

        # коллбеки для индикации TX/RX
        self._cb_tx: Optional[Callable[[], None]] = None
        self._cb_rx: Optional[Callable[[], None]] = None

    # --------------------------------------------------------
    # CONNECT / CLOSE
    # --------------------------------------------------------

    def connect(self):
        if serial is None:
            raise RuntimeError("pyserial is not installed")

        self.ser = serial.Serial(
            self.port,
            self.baudrate,
            timeout=self.timeout,
            dsrdtr=False,
            rtscts=False,
            write_timeout=2,
        )
        try:
            self.ser.dtr = False
            self.ser.rts = False
        except Exception:
            pass

        time.sleep(2.0)
        self.ser.reset_input_buffer()
        self.ser.reset_output_buffer()

    def close(self):
        if self.ser is not None:
            try:
                self.ser.close()
            except Exception:
                pass
            self.ser = None

    # --------------------------------------------------------
    # LOW-LEVEL SEND / STATUS
    # --------------------------------------------------------

    def _send_raw(self, cmd: str):
        if not self.ser or not self.ser.is_open:
            return
        line = (cmd.strip() + "\n").encode("ascii", errors="ignore")
        self.ser.write(line)
        self.ser.flush()

        # индикация передачи
        self._notify_tx()

    def _read_line(self) -> Optional[str]:
        if not self.ser or not self.ser.is_open:
            return None
        try:
            raw = self.ser.readline()
            if not raw:
                return None
            # индикация приёма
            self._notify_rx()
            return raw.decode("ascii", errors="ignore").strip()
        except Exception:
            return None

    def query_status(self) -> Optional[Dict[str, Any]]:
        """
        Запрос статуса через '?'.

        Возвращает:
          {
            "state": "idle"/"run"/...,
            "MPos": (x,y,z) или None,
            "WPos": (x,y,z) или None,
            "raw": "<последняя строка>"
          }
        """
        if not self.ser or not self.ser.is_open:
            return None

        try:
            self.ser.reset_input_buffer()
        except Exception:
            pass

        try:
            self.ser.write(b"?")
            self.ser.flush()
            self._notify_tx()
        except Exception:
            return None

        last = None
        t0 = time.time()
        while time.time() - t0 < 0.5:
            line = self._read_line()
            if not line:
                continue
            last = line
            if line.startswith("<") and line.endswith(">"):
                break

        if not last:
            return None

        try:
            m_state = re.match(r"<(\w+),", last)
            state = m_state.group(1).lower() if m_state else ""

            mpos = None
            wco = None

            m1 = re.search(r"MPos:([-0-9.,]+)", last)
            if m1:
                mpos = tuple(float(x) for x in m1.group(1).split(","))

            m2 = re.search(r"WCO:([-0-9.,]+)", last)
            if m2:
                wco = tuple(float(x) for x in m2.group(1).split(","))

            wpos = tuple(m - o for m, o in zip(mpos, wco)) if (mpos and wco) else mpos

            return {
                "state": state,
                "MPos": mpos,
                "WPos": wpos,
                "raw": last,
            }
        except Exception:
            return None

    def _wait_idle(self, timeout: float = 60.0) -> bool:
        t0 = time.time()
        while time.time() - t0 < timeout:
            st = self.query_status()
            if st and st.get("state", "").lower() == "idle":
                return True
            time.sleep(0.2)
        return False

    # --------------------------------------------------------
    # MOVES
    # --------------------------------------------------------

    def move_xy(self, x: float, y: float, feed: float = 800.0):
        if not self.ser or not self.ser.is_open:
            return
        self._wait_idle(5.0)
        self._send_raw("G90")
        self._send_raw(f"G1 X{x:.3f} Y{y:.3f} F{feed:.1f}")
        self._wait_idle(60.0)

    def move_z(self, z: float, feed: float = 300.0, timeout: float = 60.0):
        if not self.ser or not self.ser.is_open:
            return
        self._wait_idle(5.0)
        self._send_raw("G90")
        self._send_raw(f"G1 Z{z:.3f} F{feed:.1f}")
        self._wait_idle(timeout)

    def jog_relative(self, axis: str, dist: float, feed: float):
        """
        Простой неблокирующий джог.

        Никаких ожиданий idle, просто отправляем:
          G91
          G1 {axis}{dist} F{feed}
          G90

        GUI от этого не блокируется, статус и координаты подтягиваются
        обычным poll_status() по таймеру.
        """
        if not self.ser or not self.ser.is_open:
            return

        axis = axis.upper()
        if axis not in ("X", "Y", "Z"):
            return

        try:
            self._send_raw("G91")
            self._send_raw(f"G1 {axis}{dist:.3f} F{feed:.1f}")
            self._send_raw("G90")
        except Exception:
            # Тут можно будет добавить лог, но логика выше пусть не падает
            return


    def move_xy_async(self, x: float, y: float, feed: float = 800.0):
        """
        Асинхронное перемещение к (x, y) в мм.

        Просто отправляет G-код и сразу возвращается.
        Состояние движения контролируем снаружи через query_status().
        Ничего не ждём, GUI от этого не блокируется.
        """
        if not self.ser or not self.ser.is_open:
            return

        # Без _wait_idle — иначе опять повиснем в GUI-потоке.
        self._send_raw("G90")
        self._send_raw(f"G1 X{x:.3f} Y{y:.3f} F{feed:.1f}")

    # --------------------------------------------------------
    # IO callbacks (для GUI-индикаторов TX/RX)
    # --------------------------------------------------------

    def set_io_callbacks(
        self,
        on_tx: Optional[Callable[[], None]] = None,
        on_rx: Optional[Callable[[], None]] = None,
    ):
        """Задать коллбеки, вызываемые при передаче/приёме данных по порту."""
        self._cb_tx = on_tx
        self._cb_rx = on_rx

    def _notify_tx(self):
        cb = self._cb_tx
        if cb is not None:
            try:
                cb()
            except Exception:
                # индикация не должна ломать работу контроллера
                pass

    def _notify_rx(self):
        cb = self._cb_rx
        if cb is not None:
            try:
                cb()
            except Exception:
                pass

def list_cnc_ports() -> list[str]:
    """
    Утилита для поиска COM-портов, где может быть GRBL.

    Если pyserial не установлен – бросаем RuntimeError,
    чтобы UI мог показать нормальное сообщение.
    """
    if serial is None:
        raise RuntimeError("pyserial is not installed. Run: pip install pyserial")

    ports = []
    for p in serial.tools.list_ports.comports():
        ports.append(p.device)
    return ports
