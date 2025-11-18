# core/tinysa.py

from __future__ import annotations

from dataclasses import dataclass
from typing import Optional



@dataclass
class TinySAConfig:
    """Простая конфигурация TinySA (пока без жёсткой привязки к протоколу)."""
    start_freq_mhz: float = 30.0
    stop_freq_mhz: float = 1000.0
    ref_level_db: float = 0.0
    rbw_khz: float = 10.0
    vbw_khz: float = 10.0
    detector: str = "peak"      # peak / avg / rms
    trace_mode: str = "clear"   # clear / maxhold / average


class TinySADevice:
    """
    Заглушка для TinySA Ultra.

    Сейчас:
      - только хранит состояние "подключен / не подключен"
      - хранит конфиг
    Потом сюда подвезём реальный протокол (по аналогии с твоим старым проектом).
    """

    def __init__(self, config: Optional[TinySAConfig] = None):
        self._connected: bool = False
        self._config: TinySAConfig = config or TinySAConfig()

    # --------------------------------------------------------
    # БАЗОВОЕ API
    # --------------------------------------------------------

    def connect(self):
        """Пока просто помечаем как 'подключено'."""
        # Здесь позже появится реальный код: поиск устройства, открытие порта, инициализация.
        self._connected = True

    def disconnect(self):
        """Разрыв связи."""
        # Здесь потом закрытие порта / сессии.
        self._connected = False

    def is_connected(self) -> bool:
        return self._connected

    def get_config(self) -> TinySAConfig:
        return self._config

    def apply_config(self, cfg: TinySAConfig):
        """
        Применить новый конфиг.

        Пока только сохраняем в память.
        Когда появится реальное устройство — здесь будем слать команды на TinySA.
        """
        self._config = cfg
