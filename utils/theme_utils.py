import platform
from PyQt5.QtCore import Qt
from PyQt5.QtGui import QPalette, QColor, QFont, QTextCharFormat, QTextCursor
from PyQt5.QtWidgets import QSplitter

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


LOG_COLORS = {"error": "#ff8f80", "warning": "#f0b95a", "success": "#5fd08a", "command": "#6db8f2", "response": "#9fb0bf"}


def append_log(text_edit, message, level="info"):
    """Ajoute une ligne colorée selon son niveau, sans défiler si l'utilisateur relit plus haut"""
    scrollbar = text_edit.verticalScrollBar()
    follow = scrollbar.value() >= scrollbar.maximum() - 10
    text_format = QTextCharFormat()
    text_format.setForeground(QColor(LOG_COLORS.get(level, "#e6ecf1")))
    cursor = QTextCursor(text_edit.document())
    cursor.movePosition(QTextCursor.End)
    if not text_edit.document().isEmpty():
        cursor.insertBlock()
    cursor.insertText(message, text_format)
    if follow:
        scrollbar.setValue(scrollbar.maximum())


def side_by_side(form, result):
    """Formulaire à gauche, résultat à droite, séparation réglable à la souris"""
    splitter = QSplitter(Qt.Horizontal)
    splitter.setChildrenCollapsible(False)
    splitter.setHandleWidth(16)
    for widget, stretch in ((form, 3), (result, 2)):
        splitter.addWidget(widget)
        splitter.setStretchFactor(splitter.count() - 1, stretch)
    result.setMinimumWidth(280)
    splitter.setSizes([3000, 2000])
    return splitter
