from PyQt5.QtCore import QLineF, QRectF, Qt
from PyQt5.QtGui import QColor, QIcon, QPainter, QPen
from PyQt5.QtWidgets import QHBoxLayout, QLabel, QPushButton, QWidget

from ui.dialogs import DragMixin
from utils.file_utils import get_resource_path


class WindowButton(QPushButton):
    """Réduire, agrandir ou fermer, dessinés au trait"""
    def __init__(self, kind, tooltip, slot):
        super().__init__()
        self.kind = kind
        self.setFixedSize(44, 40)
        self.setToolTip(tooltip)
        self.setAccessibleName(tooltip)
        self.clicked.connect(slot)

    def paintEvent(self, event):
        painter = QPainter(self)
        if self.isDown() or self.underMouse() or self.hasFocus():
            painter.fillRect(self.rect(), QColor("#a8382a" if self.kind == "close" else "#3b3f33"))
        painter.setPen(QPen(QColor("#ecebe0"), 1.4))
        painter.translate(self.width() / 2, self.height() / 2)
        if self.kind == "minimize":
            painter.drawLine(QLineF(-5, 0, 5, 0))
        elif self.kind == "close":
            painter.setRenderHint(QPainter.Antialiasing)
            painter.drawLines(QLineF(-5, -5, 5, 5), QLineF(5, -5, -5, 5))
        elif self.window().isMaximized():
            painter.drawRect(QRectF(-5, -2, 7, 7))
            painter.drawLines(QLineF(-2, -5, 5, -5), QLineF(5, -5, 5, 2))
        else:
            painter.drawRect(QRectF(-5, -5, 10, 10))


class TitleBar(DragMixin, QWidget):
    def __init__(self, window):
        super().__init__(window)
        self.setAttribute(Qt.WA_StyledBackground)
        self.setFixedHeight(40)
        layout = QHBoxLayout(self)
        layout.setContentsMargins(14, 0, 0, 0)
        layout.setSpacing(0)
        logo = QLabel()
        logo.setPixmap(QIcon(get_resource_path("resources/logo/logo_netops.png")).pixmap(24, 24))
        title = QLabel("NetOpsKit")
        title.setObjectName("appTitle")
        layout.addWidget(logo)
        layout.addSpacing(8)
        layout.addWidget(title)
        layout.addStretch()
        layout.addWidget(WindowButton("minimize", "Réduire", window.showMinimized))
        layout.addWidget(WindowButton("maximize", "Agrandir ou restaurer", self.toggle_maximize))
        layout.addWidget(WindowButton("close", "Fermer", window.close))

    def mouseDoubleClickEvent(self, event):
        if event.button() == Qt.LeftButton:
            self.toggle_maximize()

    def toggle_maximize(self):
        window = self.window()
        window.showNormal() if window.isMaximized() else window.showMaximized()
