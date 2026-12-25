from PyQt5.QtCore import QRect, QSize, Qt
from PyQt5.QtGui import QIcon, QPixmap
from PyQt5.QtWidgets import QFrame, QGridLayout, QHBoxLayout, QLabel, QSizePolicy, QToolButton, QVBoxLayout, QWidget

from utils.file_utils import get_resource_path
from utils.theme_utils import ACCENTS, tool_icon

ROWS = (
    ("Se connecter", ("SSH", "Console")),
    ("Générer une configuration", ("Base", "Switch", "CME", "Stormshield")),
    ("Exploiter le réseau", ("Maintenance", "Mise à jour", "TFTP", "Syslog", "Supervision")),
)


class HomePage(QWidget):
    """Logo centré au-dessus du tableau des outils"""
    def __init__(self, open_tool):
        super().__init__()
        logo = QLabel()
        # Le blason seul : l'image a de larges marges transparentes
        logo.setPixmap(QIcon(QPixmap(get_resource_path("resources/logo/logo_netops.png")).copy(QRect(104, 67, 294, 361))).pixmap(150, 150))
        title = QLabel("NetOpsKit")
        title.setObjectName("homeTitle")

        panel = QFrame()
        panel.setObjectName("patchPanel")
        panel.setFixedWidth(880)
        grid = QGridLayout(panel)
        grid.setContentsMargins(24, 20, 24, 20)
        grid.setVerticalSpacing(10)
        grid.setColumnStretch(1, 1)
        for row, (label, tools) in enumerate(ROWS):
            grid.addWidget(QLabel(label), row, 0)
            line = QHBoxLayout()  # Les outils d'une rangée se partagent toute la largeur
            line.setSpacing(10)
            for name in tools:
                tile = QToolButton()
                tile.setText(name)
                tile.setIcon(tool_icon(name))
                tile.setIconSize(QSize(38, 38))
                tile.setToolButtonStyle(Qt.ToolButtonTextUnderIcon)
                tile.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Fixed)
                tile.setFixedHeight(90)
                tile.setFocusPolicy(Qt.StrongFocus)
                tile.setStyleSheet("QToolButton:hover, QToolButton:focus { border-color: %s; }" % ACCENTS[name])
                tile.clicked.connect(lambda _, name=name: open_tool(name))
                line.addWidget(tile)
            grid.addLayout(line, row, 1)

        layout = QVBoxLayout(self)
        layout.setSpacing(0)
        layout.addStretch(2)
        layout.addWidget(logo, 0, Qt.AlignHCenter)
        layout.addWidget(title, 0, Qt.AlignHCenter)
        layout.addSpacing(20)
        layout.addWidget(panel, 0, Qt.AlignHCenter)
        layout.addStretch(3)
