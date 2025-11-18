# core/models.py
from __future__ import annotations

from dataclasses import dataclass


@dataclass
class MapPoint:
    """Single measurement point on EMI map."""
    x: float
    y: float
    value_db: float
