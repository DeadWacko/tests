from __future__ import annotations

import os
import shutil
import threading
import queue
import zipfile
import re
from datetime import datetime, timedelta
from pathlib import Path
from typing import Literal, List, Optional

from PyQt6.QtCore import QObject, pyqtSignal, QMutex, QMutexLocker
from PyQt6.QtGui import QPixmap
from PyQt6.QtWidgets import QApplication, QWidget

from .models import LogEntry, LogLevel


class LogService(QObject):
    signal_new_entry = pyqtSignal(LogEntry)
    signal_critical = pyqtSignal(str, str)  # сообщение + путь к скриншоту

    def __init__(self, base_dir: str = "logs"):
        super().__init__()
        self.base_dir = Path(base_dir)
        self.base_dir.mkdir(exist_ok=True)

        self.today_dir = self.base_dir / datetime.now().strftime("%Y-%m-%d")
        self.today_dir.mkdir(exist_ok=True)

        self.all_log = self.today_dir / "all.log"
        self.gui_log = self.today_dir / "gui.log"
        (self.today_dir / "critical_screenshots").mkdir(exist_ok=True)

        self._buffer: List[LogEntry] = []
        self._buffer_lock = QMutex()
        self._max_buffer = 5000

        self._emergency = queue.Queue(maxsize=100)

        self._writer_queue = queue.Queue()
        self._stop_event = threading.Event()
        self._writer_thread = threading.Thread(target=self._writer_loop, daemon=True)
        self._writer_thread.start()

        self.enable_auto_rotation(14, 100)

    def log(
        self,
        level: Literal["TRACE","DEBUG","INFO","SUCCESS","WARNING","ERROR","CRITICAL","ALERT"] | LogLevel,
        message: str,
        module: str = "unknown",
        context: Optional[dict] = None,
        exc_info: bool = False,
    ):
        if isinstance(level, str):
            try:
                level_obj = LogLevel[level.upper()]
            except KeyError:
                level_obj = LogLevel.INFO
        else:
            level_obj = level

        entry = LogEntry.create(level_obj, message, module, context)
        entry.thread = threading.current_thread().name
        entry.pid = os.getpid()

        # Crash-safe
        try:
            self._emergency.put_nowait(entry)
            if self._emergency.qsize() > 100:
                self._emergency.get_nowait()
        except queue.Full:
            pass

        with QMutexLocker(self._buffer_lock):
            self._buffer.append(entry)
            if len(self._buffer) > self._max_buffer:
                self._buffer.pop(0)

        self._writer_queue.put_nowait(entry)
        self.signal_new_entry.emit(entry)

        if level_obj in (LogLevel.CRITICAL, LogLevel.ALERT):
            screenshot_path = self._take_screenshot(
                f"{entry.level}_{entry.timestamp[11:].replace(':', '-')}"
            )
            self.signal_critical.emit(message, screenshot_path)

    def _take_screenshot(self, prefix: str) -> str:
        app = QApplication.instance()
        if not app:
            return ""

        screen = app.primaryScreen()
        if screen is None:
            return ""

        window = app.activeWindow()
        if window is not None:
            pixmap: QPixmap = window.grab()
        else:
            # 0 = entire desktop
            pixmap: QPixmap = screen.grabWindow(0)

        path = self.today_dir / "critical_screenshots" / f"{prefix}.png"
        pixmap.save(str(path), "PNG")
        return str(path)

    def _writer_loop(self):
        while not self._stop_event.is_set():
            try:
                entry = self._writer_queue.get(timeout=0.1)
            except queue.Empty:
                continue

            line = entry.to_json() + "\n"

            try:
                with open(self.all_log, "a", encoding="utf-8") as f:
                    f.write(line)
            except Exception:
                pass

            try:
                if LogLevel[entry.level].value >= LogLevel.INFO.value:
                    with open(self.gui_log, "a", encoding="utf-8") as f:
                        f.write(line)
            except Exception:
                pass

            if self._writer_queue.qsize() % 100 == 0:
                self._flush()

        self._flush()
        self._save_emergency()

    def _flush(self):
        try:
            if self.all_log.exists():
                with open(self.all_log, "a", encoding="utf-8") as f:
                    f.flush()
                    os.fsync(f.fileno())
        except Exception:
            pass

    def _save_emergency(self):
        backup = self.base_dir / "EMERGENCY_LAST_100.jsonl"
        try:
            with open(backup, "w", encoding="utf-8") as f:
                while not self._emergency.empty():
                    e = self._emergency.get_nowait()
                    f.write(e.to_json() + "\n")
        except Exception:
            pass

    def enable_auto_rotation(self, days: int = 14, max_size_mb: int = 100):
        self.rotation_days = days
        threading.Thread(target=self._rotation_worker, daemon=True).start()

    def _rotation_worker(self):
        while not self._stop_event.is_set():
            self._rotate_old_logs()
            threading.Event().wait(3600)

    def _rotate_old_logs(self):
        cutoff = datetime.now() - timedelta(days=self.rotation_days)
        for folder in self.base_dir.iterdir():
            if not folder.is_dir() or not re.match(r"\d{4}-\d{2}-\d{2}", folder.name):
                continue
            try:
                folder_date = datetime.strptime(folder.name, "%Y-%m-%d")
                if folder_date < cutoff:
                    zip_path = self.base_dir / f"session_{folder.name.replace('-', '')}.zip"
                    with zipfile.ZipFile(zip_path, "w", zipfile.ZIP_DEFLATED) as z:
                        for file in folder.rglob("*"):
                            if file.is_file():
                                z.write(file, file.relative_to(self.base_dir.parent))
                    shutil.rmtree(folder)
            except Exception:
                pass

    def anonymize_entry(self, entry: LogEntry) -> LogEntry:
        if not entry.context:
            return entry
        ctx = entry.context.copy()
        for k in ["x", "X", "y", "Y", "z", "Z", "freq", "frequency", "f"]:
            if k in ctx:
                ctx[k] = "***"
        entry.context = ctx
        return entry

    def export(
        self,
        destination: str,
        format: Literal["csv","json","html","log"] = "html",
        anonymize: bool = False,
        include_screenshots: bool = True
    ) -> str:
        cutoff = datetime.now() - timedelta(days=30)
        entries: List[LogEntry] = []

        for log_file in self.base_dir.rglob("*.log"):
            if "EMERGENCY" in log_file.name:
                continue
            try:
                with open(log_file, "r", encoding="utf-8") as f:
                    for line in f:
                        if not line.strip():
                            continue
                        entry = LogEntry.from_json(line.strip())
                        ts = datetime.strptime(entry.timestamp[:19], "%Y-%m-%dT%H:%M:%S")
                        if ts >= cutoff:
                            if anonymize:
                                entry = self.anonymize_entry(entry)
                            entries.append(entry)
            except Exception:
                continue

        entries.sort(key=lambda x: x.timestamp)
        path = Path(destination)
        path.parent.mkdir(parents=True, exist_ok=True)

        if format == "html":
            html = (
                f'<html><head><meta charset="utf-8">'
                f'<style>'
                f'body{{font-family:Consolas;background:#1e1e1e;color:#ddd}}'
                f'table{{width:100%;border-collapse:collapse}}'
                f'th,td{{padding:8px;border-bottom:1px solid #444}}'
                f'.CRITICAL{{color:#ff0066;font-weight:bold}}'
                f'.ALERT{{color:#ff00ff}}'
                f'</style></head><body>'
                f'<h1>EMI Scanner Log — {datetime.now():%Y-%m-%d %H:%M}</h1>'
                f'<table><tr>'
                f'<th>Время</th><th>Модуль</th><th>Уровень</th>'
                f'<th>Сообщение</th><th>Контекст</th></tr>'
            )
            for e in entries:
                ctx = ", ".join(f"{k}={v}" for k, v in (e.context or {}).items()) if e.context else ""
                html += (
                    f"<tr>"
                    f"<td>{e.timestamp[11:23]}</td>"
                    f"<td>{e.module}</td>"
                    f"<td class='{e.level}'>{e.level}</td>"
                    f"<td>{e.message}</td>"
                    f"<td>{ctx}</td>"
                    f"</tr>"
                )
            html += "</table></body></html>"
            with open(path, "w", encoding="utf-8") as f:
                f.write(html)

        # при необходимости можно добавить другие форматы
        return str(path)
