from __future__ import annotations

from typing import Optional

from PyQt6 import QtWidgets


class CardFrame(QtWidgets.QFrame):
    """
    Simple "card" container with title at the top and inner layout.
    Used to wrap plots / widgets into dashboard-like panels.
    """

    def __init__(self, title: str = "", parent: Optional[QtWidgets.QWidget] = None):
        super().__init__(parent)
        self.setObjectName("CardFrame")

        self._title_label = QtWidgets.QLabel(title)
        self._title_label.setObjectName("CardTitle")

        self._inner_widget = QtWidgets.QWidget()
        self._inner_layout = QtWidgets.QVBoxLayout(self._inner_widget)
        self._inner_layout.setContentsMargins(4, 4, 4, 4)
        self._inner_layout.setSpacing(2)

        layout = QtWidgets.QVBoxLayout(self)
        layout.setContentsMargins(6, 6, 6, 6)
        layout.setSpacing(4)
        layout.addWidget(self._title_label)
        layout.addWidget(self._inner_widget)

    def inner_layout(self) -> QtWidgets.QVBoxLayout:
        return self._inner_layout

    def setWidget(self, widget: QtWidgets.QWidget):
        """Put a single widget inside the card."""
        self.clear()
        # даём стрейч, чтобы виджет занимал всё доступное пространство
        self._inner_layout.addWidget(widget, stretch=1)

    def clear(self):
        while self._inner_layout.count():
            item = self._inner_layout.takeAt(0)
            w = item.widget()
            if w is not None:
                w.setParent(None)
