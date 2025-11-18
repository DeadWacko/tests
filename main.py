from __future__ import annotations

import sys
from pathlib import Path

from PyQt6 import QtWidgets, QtGui

# гарантируем, что корень проекта в sys.path
BASE_DIR = Path(__file__).resolve().parent
if str(BASE_DIR) not in sys.path:
    sys.path.insert(0, str(BASE_DIR))

from ui import MainWindow  # noqa: E402


def main():
    app = QtWidgets.QApplication(sys.argv)

    # тёплая тёмная тема
    app.setStyle("Fusion")
    palette = app.palette()
    palette.setColor(QtGui.QPalette.ColorRole.Window, QtGui.QColor(14, 10, 3))
    palette.setColor(QtGui.QPalette.ColorRole.Base, QtGui.QColor(18, 12, 4))
    palette.setColor(QtGui.QPalette.ColorRole.AlternateBase, QtGui.QColor(24, 16, 6))
    palette.setColor(QtGui.QPalette.ColorRole.Button, QtGui.QColor(28, 18, 6))
    palette.setColor(QtGui.QPalette.ColorRole.Text, QtGui.QColor(255, 230, 190))
    palette.setColor(
        QtGui.QPalette.ColorRole.WindowText, QtGui.QColor(255, 230, 190)
    )
    palette.setColor(
        QtGui.QPalette.ColorRole.ButtonText, QtGui.QColor(255, 230, 190)
    )
    palette.setColor(
        QtGui.QPalette.ColorRole.Highlight, QtGui.QColor(250, 170, 40)
    )
    palette.setColor(
        QtGui.QPalette.ColorRole.HighlightedText, QtGui.QColor(0, 0, 0)
    )
    app.setPalette(palette)

    # глобальный стиль для карточек и тулбара
    app.setStyleSheet(
        """
        #CardFrame {
            background-color: #1d1404;
            border: 1px solid #e6a326;
            border-radius: 5px;
        }
        #CardTitle {
            color: #ffde9a;
            font-size: 11px;
            font-weight: bold;
            padding-left: 2px;
        }
        QToolBar {
            background-color: #21160a;
            spacing: 6px;
        }
        QToolButton {
            color: #ffebc5;
        }
        QToolButton:hover {
            background-color: #3a2610;
        }
        QMenu {
            background-color: #1b1206;
            color: #ffebc5;
        }
        QMenu::item:selected {
            background-color: #3a2610;
        }
        """
    )

    win = MainWindow()
    win.show()

    sys.exit(app.exec())


if __name__ == "__main__":
    main()
