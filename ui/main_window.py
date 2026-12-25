from PyQt5.QtCore import QSize, Qt
from PyQt5.QtWidgets import QApplication, QMessageBox, QScrollArea, QStackedWidget, QTabWidget, QVBoxLayout, QWidget

from ui.titlebar import TitleBar
from ui.widgets import button
from utils.file_utils import get_data_path
from utils.theme_utils import ACCENTS, accent_style, port_icon
from views.config_base import BaseConfigWidget
from views.config_generator_cme import CMEConfigWidget
from views.generateur import GenerateurConfigWidget
from views.home_page import HomePage
from views.maj import UpdateTab
from views.serial_connection import SerialConnection
from views.ssh_connection import SSHConnection
from views.stormshield import StormshieldConfigWidget
from views.supervision import SupervisionWidget
from views.switch import SwitchConfigWidget
from views.sys_log import SyslogServerGUI
from views.tftp_server import TFTPServerWidget


class MainWindow(QWidget):
    def __init__(self):
        super().__init__()
        self.setObjectName("mainWindow")
        self.setWindowFlag(Qt.FramelessWindowHint)
        self.setAttribute(Qt.WA_StyledBackground)
        self.setMinimumSize(960, 640)

        self.tools = {
            "Base": BaseConfigWidget(),
            "Switch": SwitchConfigWidget(),
            "CME": CMEConfigWidget(),
            "Stormshield": StormshieldConfigWidget(),
            "Maintenance": GenerateurConfigWidget(get_data_path("scheduled_tasks.json")),
            "Mise à jour": UpdateTab(),
            "TFTP": TFTPServerWidget(),
            "Syslog": SyslogServerGUI(),
            "Supervision": SupervisionWidget(),
            "SSH": SSHConnection(),
            "Console": SerialConnection(),
        }
        self.home = HomePage(self.open_tool)
        self.tabs = QTabWidget()
        self.tabs.setObjectName("toolTabs")
        self.tabs.setIconSize(QSize(13, 13))  # Les neuf onglets tiennent dans la largeur minimale
        self.tabs.setCornerWidget(button("‹  Accueil", self.show_home, "back"), Qt.TopLeftCorner)
        self.pages = QStackedWidget()
        self.pages.addWidget(self.home)
        self.pages.addWidget(self.tabs)
        for name, tool in self.tools.items():
            tool.setStyleSheet(accent_style(name))
            if name in ("SSH", "Console"):
                tool.home_button.clicked.connect(self.show_home)
                self.pages.addWidget(tool)
                continue
            # Défiler plutôt qu'écraser les champs quand la fenêtre est petite
            scroll = QScrollArea()
            scroll.setWidgetResizable(True)
            tool.setObjectName("scrollPage")
            scroll.setWidget(tool)
            self.tabs.addTab(scroll, port_icon(name), name)
        self.tabs.currentChanged.connect(self.color_tab)
        self.color_tab()

        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)
        layout.addWidget(TitleBar(self))
        content = QVBoxLayout()
        content.setContentsMargins(12, 6, 12, 12)
        content.addWidget(self.pages)
        layout.addLayout(content)
        # Sans cadre système, la taille normale doit elle aussi laisser la barre des tâches visible
        self.setGeometry(QApplication.desktop().availableGeometry())

    def color_tab(self):
        self.tabs.tabBar().setStyleSheet(
            "QTabBar::tab:selected { border-bottom-color: %s; }" % ACCENTS[self.tabs.tabText(self.tabs.currentIndex())])

    def show_home(self):
        self.pages.setCurrentWidget(self.home)

    def open_tool(self, name):
        tool = self.tools[name]
        if name in ("SSH", "Console"):
            self.pages.setCurrentWidget(tool)
        else:
            self.tabs.setCurrentIndex([self.tabs.tabText(i) for i in range(self.tabs.count())].index(name))
            self.pages.setCurrentWidget(self.tabs)

    def closeEvent(self, event):
        if QMessageBox.question(self, "Confirmation de fermeture", "Êtes-vous sûr de vouloir quitter l'application ?") != QMessageBox.Yes:
            event.ignore()
            return
        # Les onglets ne reçoivent pas closeEvent quand la fenêtre principale se ferme
        self.tools["Base"].save_current_settings()
        self.tools["Stormshield"].save_current_settings()
        self.tools["Supervision"].auto_save()
        for name in ("TFTP", "Syslog"):
            if self.tools[name].server:
                self.tools[name].server.stop()
