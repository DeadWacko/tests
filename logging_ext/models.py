# logs/logservice/models.py
from __future__ import annotations

import uuid
import json
from dataclasses import dataclass, asdict
from datetime import datetime
from enum import Enum
from typing import Any, Dict, Optional


class LogLevel(Enum):
    TRACE = 0
    DEBUG = 1
    INFO = 2
    SUCCESS = 3
    WARNING = 4
    ERROR = 5
    CRITICAL = 6
    ALERT = 7

    def __str__(self):
        return self.name


@dataclass
class LogEntry:
    id: str
    timestamp: str
    level: str
    module: str
    message: str
    context: Dict[str, Any]
    thread: str
    pid: int

    @classmethod
    def create(
        cls,
        level: LogLevel | str,
        message: str,
        module: str = "unknown",
        context: Optional[dict] = None,
    ) -> "LogEntry":
        if isinstance(level, LogLevel):
            level_name = level.name
        else:
            level_name = level.upper()

        now = datetime.now()
        timestamp = now.strftime("%Y-%m-%dT%H:%M:%S") + f".{now.microsecond // 1000:03d}"

        return cls(
            id=str(uuid.uuid4()),
            timestamp=timestamp,
            level=level_name,
            module=module,
            message=str(message),
            context=context or {},
            thread="main",
            pid=0,
        )

    def to_json(self) -> str:
        data = asdict(self)
        return json.dumps(data, ensure_ascii=False)

    @classmethod
    def from_json(cls, line: str) -> "LogEntry":
        data = json.loads(line)
        return cls(**data)