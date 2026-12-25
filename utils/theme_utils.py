import platform
from PyQt5.QtGui import QColor, QFont, QIcon, QPalette, QPixmap

from utils.file_utils import get_resource_path

# Une couleur par outil, comme les cordons d'une baie de brassage (console : le bleu clair des câbles Cisco)
ACCENTS = {
    "SSH": "#dcdccf",
    "Console": "#8fd0ee",
    "Base": "#d2b96a",
    "Switch": "#8fbf5a",
    "CME": "#f0953f",
    "Stormshield": "#7aa7ec",
    "Maintenance": "#b8a0e2",
    "Mise à jour": "#4fc0b0",
    "TFTP": "#cb9068",
    "Syslog": "#ead94c",
    "Supervision": "#e48bb3",
}

ACCENT_STYLE = """
QGroupBox::title, QLabel[role="heading"] { color: %(accent)s; }
QTabBar::tab:selected { border-bottom-color: %(accent)s; }
#generateButton:enabled, #connectButton:enabled, #injectConfigButton:enabled, #executeBackupButton:enabled,
QPushButton[kind="primary"]:enabled { background: %(accent)s; border-color: %(accent)s; }
#generateButton:enabled:hover, #connectButton:enabled:hover, #injectConfigButton:enabled:hover,
#executeBackupButton:enabled:hover, QPushButton[kind="primary"]:enabled:hover { background: %(hover)s; }
#generateButton:focus, #connectButton:focus, #injectConfigButton:focus, #executeBackupButton:focus,
QPushButton[kind="primary"]:focus { border-color: #ffffff; }
QLineEdit:focus, QTextEdit:focus, QComboBox:focus, QSpinBox:focus, QPushButton[kind="danger"]:focus,
QCheckBox::indicator:focus { border-color: %(accent)s; }
QCheckBox::indicator:checked { background: %(accent)s; border-color: %(accent)s; }
QProgressBar::chunk { background: %(accent)s; }
"""

PORT_SVG = """<svg xmlns="http://www.w3.org/2000/svg" width="64" height="64" viewBox="0 0 16 16">
<path fill="%s" d="M1.5 2h13v9.5H11V14H5v-2.5H1.5z"/><path stroke="#1a1c17" stroke-width="1.1" d="M4.7 2v3.6M6.9 2v3.6M9.1 2v3.6M11.3 2v3.6"/></svg>"""


def accent_style(tool):
    """Règles à poser sur l'écran d'un outil pour lui donner sa couleur"""
    return ACCENT_STYLE % {"accent": ACCENTS[tool], "hover": QColor(ACCENTS[tool]).lighter(115).name()}


def port_icon(tool):
    """Prise RJ45 à la couleur de l'outil"""
    pixmap = QPixmap()
    pixmap.loadFromData((PORT_SVG % ACCENTS[tool]).encode(), "SVG")
    return QIcon(pixmap)


def apply_dark_theme(app):
    """Palette sombre et feuille de style de l'application"""
    app.setStyle("Fusion")
    system = platform.system()
    if system == "Windows":  # Ailleurs, la police système convient déjà
        app.setFont(QFont("Segoe UI", 10))
    # Citer une police absente coûte 60 ms au démarrage
    title, mono = {"Windows": ("Bahnschrift", "Consolas"), "Darwin": ("DIN Alternate", "Menlo")}.get(
        system, ("sans-serif", "monospace"))

    palette = QPalette()
    for color, roles in (
        ("#23251f", (QPalette.Window, QPalette.Button, QPalette.AlternateBase)),
        ("#1a1c17", (QPalette.Base,)),
        ("#ecebe0", (QPalette.WindowText, QPalette.Text, QPalette.ButtonText, QPalette.HighlightedText)),
        ("#b1b3a2", (QPalette.PlaceholderText,)),
        ("#59603f", (QPalette.Highlight,)),
    ):
        for role in roles:
            palette.setColor(role, QColor(color))
    app.setPalette(palette)

    with open(get_resource_path("resources/style.qss"), encoding="utf-8") as f:
        style = f.read()
    icons = get_resource_path("resources/icons").replace("\\", "/")
    for token, value in (("url(icons/", f"url({icons}/"), ("TITLE_FONT", f'"{title}"'), ("MONO_FONT", f'"{mono}"')):
        style = style.replace(token, value)
    app.setStyleSheet(style)


def set_state(widget, state):
    """Applique l'apparence d'un état : « ok », « error », « idle » ou « warning »"""
    widget.setProperty("state", state)
    widget.style().unpolish(widget)
    widget.style().polish(widget)
