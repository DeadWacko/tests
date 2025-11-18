from .models import LogEntry, LogLevel
from .logservice import LogService

from PyQt6.QtWidgets import (
    QWidget,
    QVBoxLayout,
    QHBoxLayout,
    QTextEdit,
    QPushButton,
    QComboBox,
    QLineEdit,
    QLabel,
    QFileDialog,
)
from PyQt6.QtCore import Qt
from PyQt6.QtGui import QTextCursor


class LogWidget(QWidget):
    def __init__(self, log_service: LogService):
        super().__init__()
        self.log = log_service
        self.log.signal_new_entry.connect(self.append_entry)
        self.log.signal_critical.connect(self.on_critical)

        layout = QVBoxLayout(self)

        filters = QHBoxLayout()
        self.search = QLineEdit()
        self.search.setPlaceholderText("Поиск (regex)...")
        filters.addWidget(QLabel("Search:"))
        filters.addWidget(self.search)
        layout.addLayout(filters)

        self.text = QTextEdit()
        self.text.setReadOnly(True)
        self.text.setStyleSheet(
            "font-family: Consolas; font-size: 10pt; "
            "background: #1e1e1e; color: #ddd;"
        )
        layout.addWidget(self.text)

        btns = QHBoxLayout()
        btn_copy = QPushButton("Copy")
        btn_export = QPushButton("Export HTML")
        btn_anonym = QPushButton("Anonymize & Export")
        btn_clear = QPushButton("Clear")

        btn_copy.clicked.connect(self.text.copy)
        btn_clear.clicked.connect(self.text.clear)
        btn_export.clicked.connect(self.export_normal)
        btn_anonym.clicked.connect(self.export_anonymized)

        btns.addWidget(btn_copy)
        btns.addWidget(btn_export)
        btns.addWidget(btn_anonym)
        btns.addWidget(btn_clear)
        layout.addLayout(btns)

        self.colors = {
            "TRACE": "#666666",
            "DEBUG": "#888888",
            "INFO": "#00aaff",
            "SUCCESS": "#00ff00",
            "WARNING": "#ffff00",
            "ERROR": "#ff6600",
            "CRITICAL": "#ff0066",
            "ALERT": "#ff00ff",
        }

    def append_entry(self, entry: LogEntry):
        color = self.colors.get(entry.level, "#ffffff")
        time = entry.timestamp[11:23]
        html = (
            f'<span style="color:{color};">'
            f"{time} │ {entry.module:9} │ {entry.level:8} │ {entry.message}"
            f"</span><br>"
        )
        self.text.append(html)
        self.text.moveCursor(QTextCursor.MoveOperation.End)

    def on_critical(self, msg: str, path: str):
        self.text.append(
            f'<span style="color:#ff0066; font-weight:bold;">'
            f"СКРИНШОТ: {path}</span><br>"
        )

    def export_normal(self):
        path, _ = QFileDialog.getSaveFileName(
            self,
            "Export",
            "emi_log.html",
            "HTML (*.html)",
        )
        if path:
            self.log.export(path, format="html")
            self.text.append(
                f"<span style='color:#00ff00'>Экспорт: {path}</span><br>"
            )

    def export_anonymized(self):
        path, _ = QFileDialog.getSaveFileName(
            self,
            "Anonymize & Export",
            "emi_anonymized.html",
            "HTML (*.html)",
        )
        if path:
            self.log.export(path, format="html", anonymize=True)
            self.text.append(
                f"<span style='color:#00ff00'>АНОНИМНЫЙ ОТЧЁТ: {path}</span><br>"
            )
