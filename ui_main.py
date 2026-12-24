from PyQt5.QtWidgets import (
    QMainWindow, QTabWidget
)
from PyQt5.QtGui import QIcon
from utils.file_utils import get_resource_path

# Import des widgets personnalisés
from views.home_page import HomePage
from views.config_generator_cme import CMEConfigWidget
from views.config_base import BaseConfigWidget
from views.switch import SwitchConfigWidget
from views.generateur import GenerateurConfigWidget
from views.supervision import SupervisionWidget
from views.tftp_server import TFTPServerWidget
from views.maj import UpdateTab
from views.sys_log import SyslogServerGUI  
from views.stormshield import StormshieldConfigWidget


class ConfigGeneratorWindow(QMainWindow):
    def __init__(self):
        super().__init__()
        self.home_page = HomePage()
        self.setCentralWidget(self.home_page)
        self.setWindowIcon(QIcon(get_resource_path("resources/logo/logo_netops.png")))
        self.initTabs()
        self.home_page.backToHomeFromConfigButton.clicked.connect(self.home_page.show_home)
        self.home_page.show_home()

    def initTabs(self):
        self.configTabs = QTabWidget()
        self.configTabs.setObjectName("configTabs")

        # Création des différents widgets
        self.baseTab = BaseConfigWidget()
        self.switchTab = SwitchConfigWidget()
        self.cmeTab = CMEConfigWidget()
        self.generateurTab = GenerateurConfigWidget()
        self.supervisionTab = SupervisionWidget()
        self.tftpTab = TFTPServerWidget()
        self.maj = UpdateTab()
        self.syslog = SyslogServerGUI()
        self.stormshield = StormshieldConfigWidget()

        # Ajout des onglets avec des labels (et emojis pour un style moderne)
        self.configTabs.addTab(self.baseTab, "🌈 Base")
        self.configTabs.addTab(self.switchTab, "🔌 Switch")
        self.configTabs.addTab(self.cmeTab, "📞 CME")
        self.configTabs.addTab(self.generateurTab, "🔨 Maintenance")
        self.configTabs.addTab(self.maj, "🚧 Mise à Jours")    
        self.configTabs.addTab(self.tftpTab, "💾 TFTP")
        self.configTabs.addTab(self.syslog, "📊 SysLog")
        self.configTabs.addTab(self.stormshield, "🔒 Stormshield")
        self.configTabs.addTab(self.supervisionTab, "👁️ Supervision")


        self.home_page.generationPage.layout().addWidget(self.configTabs)

    def shutdown(self):
        """Les onglets ne reçoivent pas closeEvent quand la fenêtre principale se ferme"""
        self.baseTab.save_current_settings()
        self.stormshield.save_current_settings()
        self.supervisionTab.auto_save()
        for server in (self.tftpTab.server, self.syslog.server):
            if server:
                server.stop()
