from PyQt5.QtCore import QSize, Qt
from PyQt5.QtGui import QIcon
from PyQt5.QtWidgets import QFrame, QGridLayout, QHBoxLayout, QLabel, QToolButton, QVBoxLayout, QWidget

from utils.file_utils import get_resource_path
from utils.theme_utils import ACCENTS, port_icon

ROWS = (
    ("Se connecter", ("SSH", "Console")),
    ("Générer une configuration", ("Base", "Switch", "CME", "Stormshield")),
    ("Exploiter le réseau", ("Maintenance", "Mise à jour", "TFTP", "Syslog", "Supervision")),
)


class HomePage(QWidget):
    """Panneau de brassage : une prise de couleur par outil"""
    def __init__(self, open_tool):
        super().__init__()
        header = QHBoxLayout()
        logo = QLabel()
        logo.setPixmap(QIcon(get_resource_path("resources/logo/logo_netops.png")).pixmap(132, 132))
        title = QLabel("NetOpsKit")
        title.setObjectName("homeTitle")
        header.addWidget(logo)
        header.addSpacing(18)
        header.addWidget(title)
        header.addStretch()

        panel = QFrame()
        panel.setObjectName("patchPanel")
        grid = QGridLayout(panel)
        grid.setContentsMargins(26, 20, 26, 20)
        grid.setHorizontalSpacing(8)
        grid.setVerticalSpacing(14)
        for row, (label, tools) in enumerate(ROWS):
            grid.addWidget(QLabel(label), row, 0)
            for column, name in enumerate(tools, 1):
                port = QToolButton()
                port.setText(name)
                port.setIcon(port_icon(name))
                port.setIconSize(QSize(46, 46))
                port.setToolButtonStyle(Qt.ToolButtonTextUnderIcon)
                port.setFixedSize(118, 92)
                port.setFocusPolicy(Qt.StrongFocus)
                port.setStyleSheet("QToolButton:hover, QToolButton:focus { border-color: %s; }" % ACCENTS[name])
                port.clicked.connect(lambda _, name=name: open_tool(name))
                grid.addWidget(port, row, column)

        column = QVBoxLayout()
        column.addStretch(2)
        column.addLayout(header)
        column.addSpacing(18)
        column.addWidget(panel)
        column.addStretch(3)
        layout = QHBoxLayout(self)
        layout.addStretch()
        layout.addLayout(column)
        layout.addStretch()
