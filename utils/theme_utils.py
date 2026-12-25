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

# Dessin de chaque outil sur une grille de 24 : (surface teintée, traits)
# Le combiné et la clé viennent de Feather Icons (licence MIT)
ICONS = {
    "SSH": ("M4 4h16a2 2 0 0 1 2 2v12a2 2 0 0 1-2 2H4a2 2 0 0 1-2-2V6a2 2 0 0 1 2-2z", "M6.5 9l3 3-3 3M12.5 15.5h5"),
    "Console": ("M4 6h16a2 2 0 0 1 2 2.5l-1.8 8a2 2 0 0 1-2 1.5H5.8a2 2 0 0 1-2-1.5L2 8.5A2 2 0 0 1 4 6z",
                "M7 10.5h.01M12 10.5h.01M17 10.5h.01M9.5 14h.01M14.5 14h.01"),
    "Base": ("M5 2h9l6 6v12a2 2 0 0 1-2 2H6a2 2 0 0 1-2-2V3a1 1 0 0 1 1-1z", "M14 2v6h6M8 13h8M8 17h5"),
    "Switch": ("M3 13h18a1 1 0 0 1 1 1v6a1 1 0 0 1-1 1H3a1 1 0 0 1-1-1v-6a1 1 0 0 1 1-1z",
               "M6 17h.01M10 17h.01M14 17h.01M18 17h.01M3 6h18M6 3L3 6l3 3M18 3l3 3-3 3"),
    "CME": ("M22 16.92v3a2 2 0 0 1-2.18 2 19.79 19.79 0 0 1-8.63-3.07 19.5 19.5 0 0 1-6-6 19.79 19.79 0 0 1-3.07-8.67"
            "A2 2 0 0 1 4.11 2h3a2 2 0 0 1 2 1.72 12.84 12.84 0 0 0 .7 2.81 2 2 0 0 1-.45 2.11L8.09 9.91a16 16 0 0 0 6 6"
            "l1.27-1.27a2 2 0 0 1 2.11-.45 12.84 12.84 0 0 0 2.81.7A2 2 0 0 1 22 16.92z", ""),
    "Stormshield": ("M12 2l8 3v7c0 5-3.5 8.3-8 10-4.5-1.7-8-5-8-10V5z", "M4.5 9h15M5.5 15h13M12 9v6M8.5 4v5M15.5 4v5"),
    "Maintenance": ("M14.7 6.3a1 1 0 0 0 0 1.4l1.6 1.6a1 1 0 0 0 1.4 0l3.77-3.77a6 6 0 0 1-7.94 7.94l-6.91 6.91"
                    "a2.12 2.12 0 0 1-3-3l6.91-6.91a6 6 0 0 1 7.94-7.94l-3.76 3.76z", ""),
    "Mise à jour": ("M7 5h10a2 2 0 0 1 2 2v10a2 2 0 0 1-2 2H7a2 2 0 0 1-2-2V7a2 2 0 0 1 2-2z",
                    "M12 15.5V9M9 11.5l3-3 3 3M9 5V2M15 5V2M9 22v-3M15 22v-3M5 9H2M5 15H2M22 9h-3M22 15h-3"),
    "TFTP": ("M4 4h5l2.5 3H20a2 2 0 0 1 2 2v9a2 2 0 0 1-2 2H4a2 2 0 0 1-2-2V6a2 2 0 0 1 2-2z",
             "M9 17v-6M7 13l2-2 2 2M15 11v6M13 15l2 2 2-2"),
    "Syslog": ("M4 3h16a2 2 0 0 1 2 2v14a2 2 0 0 1-2 2H4a2 2 0 0 1-2-2V5a2 2 0 0 1 2-2z",
               "M6.5 8h.01M6.5 12h.01M6.5 16h.01M10.5 8h7M10.5 12h7M10.5 16h4"),
    "Supervision": ("M9 2h6v6H9zM2 16h6v6H2zM16 16h6v6h-6z", "M12 8v4M5 16v-4h14v4"),
}

ICON_SVG = """<svg xmlns="http://www.w3.org/2000/svg" width="128" height="128" viewBox="0 0 24 24">
<g fill="none" stroke="{0}" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round">
<path fill="{0}" fill-opacity="0.22" d="{1}"/><path d="{2}"/></g></svg>"""


def accent_style(tool):
    """Règles à poser sur l'écran d'un outil pour lui donner sa couleur"""
    return ACCENT_STYLE % {"accent": ACCENTS[tool], "hover": QColor(ACCENTS[tool]).lighter(115).name()}


def tool_icon(tool):
    """Icône de l'outil, à sa couleur"""
    pixmap = QPixmap()
    pixmap.loadFromData(ICON_SVG.format(ACCENTS[tool], *ICONS[tool]).encode(), "SVG")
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
