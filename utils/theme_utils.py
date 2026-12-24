import platform
from PyQt5.QtGui import QPalette, QColor, QFont

from utils.file_utils import get_resource_path


def apply_dark_theme(app):
    """Palette sombre et feuille de style de l'application"""
    app.setStyle("Fusion")
    if platform.system() == "Windows":  # Ailleurs, la police système convient déjà
        app.setFont(QFont("Segoe UI", 10))

    palette = QPalette()
    for color, roles in (
        ("#18212b", (QPalette.Window, QPalette.Button, QPalette.AlternateBase)),
        ("#131b23", (QPalette.Base,)),
        ("#e6ecf1", (QPalette.WindowText, QPalette.Text, QPalette.ButtonText)),
        ("#9fb0bf", (QPalette.PlaceholderText,)),
        ("#2574b8", (QPalette.Highlight,)),
        ("#ffffff", (QPalette.HighlightedText,)),
    ):
        for role in roles:
            palette.setColor(role, QColor(color))
    app.setPalette(palette)

    with open(get_resource_path("resources/style.qss"), encoding="utf-8") as f:
        icons = get_resource_path("resources/icons").replace("\\", "/")
        app.setStyleSheet(f.read().replace("url(icons/", f"url({icons}/"))


def set_state(widget, state):
    """Applique l'apparence d'un état : « ok », « error », « idle » ou « warning »"""
    widget.setProperty("state", state)
    widget.style().unpolish(widget)
    widget.style().polish(widget)
