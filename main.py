import sys

from PyQt5.QtCore import Qt
from PyQt5.QtGui import QIcon
from PyQt5.QtWidgets import QApplication, QMessageBox

from ui.dialogs import replace_system_dialogs
from ui.main_window import MainWindow
from utils.file_utils import get_resource_path
from utils.theme_utils import apply_dark_theme


def main():
    # Sans effet si définis après la création de l'application
    QApplication.setAttribute(Qt.AA_EnableHighDpiScaling)
    QApplication.setAttribute(Qt.AA_UseHighDpiPixmaps)
    app = QApplication(sys.argv)
    app.setApplicationName("NetOpsKit")
    app.setOrganizationName("Varez Network")
    replace_system_dialogs()
    try:
        apply_dark_theme(app)
        app.setWindowIcon(QIcon(get_resource_path("resources/logo/logo_netops.png")))
        window = MainWindow()
        window.showMaximized()
    except Exception as e:
        QMessageBox.critical(None, "Erreur de démarrage", f"Impossible de démarrer l'application : {e}")
        return 1
    return app.exec_()


if __name__ == "__main__":
    sys.exit(main())
