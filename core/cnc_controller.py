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
    Простой GRBL-контроллер для CNC3018 с:

      - асинхронными движениями XY/Z (для GUI)
      - блокирующими движениями (для фоновых задач, если понадобится)
      - логическим HOME (Set Home Here / Go Home)
      - callback-ами для TX/RX-индикаторов
    """

    def __init__(self, port: str, baudrate: int = 115200, timeout: float = 1.0):
        self.port = port
        self.baudrate = baudrate
        self.timeout = timeout
        self.ser: Optional["serial.Serial"] = None  # type: ignore

        # callbacks for RS-232 LEDs
        self._cb_tx: Optional[Callable[[], None]] = None
        self._cb_rx: Optional[Callable[[], None]] = None

        # логический HOME (смещение рабочей системы координат, в мм)
        # Логика:
        #   - после set_home_here() текущая WPos становится (0,0,0)
        #   - все move_xy(_async) / move_z(_async) принимают координаты в этой логической системе
        self._home_offset = (0.0, 0.0, 0.0)

    # --------------------------------------------------------
    # CALLBACKS (TX/RX)
    # --------------------------------------------------------

    def set_io_callbacks(
        self,
        on_tx: Optional[Callable[[], None]] = None,
        on_rx: Optional[Callable[[], None]] = None,
    ):
        """Задать коллбеки, которые будут вызываться при TX/RX по UART."""
        self._cb_tx = on_tx
        self._cb_rx = on_rx

    def _notify_tx(self):
        cb = self._cb_tx
        if cb is not None:
            try:
                cb()
            except Exception:
                # индикация не должна ломать контроллер
                pass

    def _notify_rx(self):
        cb = self._cb_rx
        if cb is not None:
            try:
                cb()
            except Exception:
                pass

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

        # GRBL при открытии порта делает reset — даём ему очнуться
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
    # LOW-LEVEL I/O
    # --------------------------------------------------------

    def _send_raw(self, cmd: str):
        """
        Отправить строку G-кода / команды в GRBL без ожидания ответа.
        Добавляет '\n' автоматически.
        """
        if not self.ser or not self.ser.is_open:
            return
        line = (cmd.strip() + "\n").encode("ascii", errors="ignore")
        self.ser.write(line)
        self.ser.flush()
        self._notify_tx()

    def _read_line(self) -> Optional[str]:
        """Прочитать одну строку из UART (с декодированием ASCII)."""
        if not self.ser or not self.ser.is_open:
            return None
        try:
            raw = self.ser.readline()
            if not raw:
                return None
            self._notify_rx()
            return raw.decode("ascii", errors="ignore").strip()
        except Exception:
            return None

    # --------------------------------------------------------
    # STATUS
    # --------------------------------------------------------

    def query_status(self) -> Optional[Dict[str, Any]]:
        """
        Запрос статуса GRBL через '?'.

        Возвращает словарь:
          {
            "state": "idle"/"run"/...,
            "MPos": (x,y,z) или None  — машинные координаты (как есть),
            "WPos": (x,y,z) или None  — рабочие координаты С УЧЁТОМ home_offset,
            "raw":  "<...>"           — сырая строка статуса
          }
        """
        if not self.ser or not self.ser.is_open:
            return None

        # очищаем мусор перед запросом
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

            # wpos_real — "сырые" рабочие координаты из GRBL
            wpos_real = tuple(m - o for m, o in zip(mpos, wco)) if (mpos and wco) else mpos

            # логические координаты для GUI: real - home_offset
            if wpos_real:
                wpos = (
                    wpos_real[0] - self._home_offset[0],
                    wpos_real[1] - self._home_offset[1],
                    wpos_real[2] - self._home_offset[2],
                )
            else:
                wpos = None

            return {
                "state": state,
                "MPos": mpos,
                "WPos": wpos,
                "raw": last,
            }

        except Exception:
            return None

    def _wait_idle(self, timeout: float = 60.0) -> bool:
        """
        Дождаться состояния idle, используя query_status().

        ВАЖНО: вызывать ТОЛЬКО не из GUI-потока, т.к. метод блокирующий.
        """
        t0 = time.time()
        while time.time() - t0 < timeout:
            st = self.query_status()
            if st and st.get("state", "").lower() == "idle":
                return True
            time.sleep(0.2)
        return False

    # --------------------------------------------------------
    # HOME / OFFSETS
    # --------------------------------------------------------

    def set_home_here(self) -> bool:
        """
        Запомнить текущую точку как (0,0,0) в ЛОГИЧЕСКИХ координатах.

        home_offset хранит реальные координаты логического нуля.
        """
        st = self.query_status()
        if not st:
            return False

        # текущие логические координаты
        wpos = st.get("WPos") or (0.0, 0.0, 0.0)

        # реальные координаты = логические + уже существующий offset
        real = (
            wpos[0] + self._home_offset[0],
            wpos[1] + self._home_offset[1],
            wpos[2] + self._home_offset[2],
        )

        # теперь эта реальная точка считается (0,0,0)
        self._home_offset = real
        return True

    def go_home(self, feed_xy: float = 800.0, feed_z: float = 300.0):
        """
        Вернуться в логический (0,0) по XY, поднявшись по Z.

        Неблокирующая версия: просто отправляет движения по Z и по XY.
        GRBL сам отработает их по очереди через свой планировщик.
        """
        if not self.ser or not self.ser.is_open:
            return

        # 1) подняться на безопасную высоту в логических координатах
        self.move_z_async(10.0, feed_z)

        # 2) поехать в (0,0) по XY
        self.move_xy_async(0.0, 0.0, feed_xy)

    # --------------------------------------------------------
    # MOVES (SYNC & ASYNC)
    # --------------------------------------------------------

    def move_xy(self, x: float, y: float, feed: float = 800.0):
        """
        Блокирующее движение в точку (x, y) в ЛОГИЧЕСКИХ координатах.

        Не вызывать из GUI-потока — только из фоновых задач/воркеров.
        """
        if not self.ser or not self.ser.is_open:
            return

        # применяем home_offset → получаем координату в реальной рабочей системе
        x2 = x + self._home_offset[0]
        y2 = y + self._home_offset[1]

        self._wait_idle(5.0)
        self._send_raw("G90")
        self._send_raw(f"G1 X{x2:.3f} Y{y2:.3f} F{feed:.1f}")
        self._wait_idle(60.0)

    def move_xy_async(self, x: float, y: float, feed: float = 800.0):
        """
        Неблокирующее движение в точку (x, y) в ЛОГИЧЕСКИХ координатах.

        Просто отправляет G-коды, а завершение движения отслеживается
        снаружи по query_status().
        """
        if not self.ser or not self.ser.is_open:
            return

        x2 = x + self._home_offset[0]
        y2 = y + self._home_offset[1]

        self._send_raw("G90")
        self._send_raw(f"G1 X{x2:.3f} Y{y2:.3f} F{feed:.1f}")

    def move_z(self, z: float, feed: float = 300.0):
        """
        Блокирующее перемещение по Z в ЛОГИЧЕСКИХ координатах.
        """
        if not self.ser or not self.ser.is_open:
            return

        z2 = z + self._home_offset[2]

        self._wait_idle(5.0)
        self._send_raw("G90")
        self._send_raw(f"G1 Z{z2:.3f} F{feed:.1f}")
        self._wait_idle(60.0)

    def move_z_async(self, z: float, feed: float = 300.0):
        """
        Неблокирующее перемещение по Z в ЛОГИЧЕСКИХ координатах.
        """
        if not self.ser or not self.ser.is_open:
            return

        z2 = z + self._home_offset[2]

        self._send_raw("G90")
        self._send_raw(f"G1 Z{z2:.3f} F{feed:.1f}")

    # --------------------------------------------------------
    # JOG
    # --------------------------------------------------------

    def jog_relative(self, axis: str, dist: float, feed: float):
        """
        Неблокирующий джог в относительных координатах.

        Использует:
          G91
          G1 {axis}{dist} F{feed}
          G90

        Никаких ожиданий idle, просто отправка G-кодов.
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
            # индикация ошибок и логика выше пусть не падают
            return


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
