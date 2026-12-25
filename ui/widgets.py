"""Éléments d'interface partagés par les écrans"""
from PyQt5.QtCore import Qt
from PyQt5.QtGui import QColor, QTextCharFormat, QTextCursor
from PyQt5.QtWidgets import (
    QFileDialog, QHeaderView, QLineEdit, QMessageBox, QPushButton, QSplitter, QTableWidget, QTableWidgetItem, QTextEdit
)
from serial.tools import list_ports

try:
    import netifaces
except ImportError:
    netifaces = None

LOG_COLORS = {"error": "#ff8f80", "warning": "#f0b95a", "success": "#8fd06c", "command": "#d2b96a", "response": "#b1b3a2"}


def button(text, slot, kind=None, name=None):
    widget = QPushButton(text)
    widget.clicked.connect(lambda: slot())  # Sans l'argument « checked »
    if kind:
        widget.setProperty("kind", kind)
    if name:
        widget.setObjectName(name)
    return widget


def field(form, label, placeholder="", password=False, tooltip=""):
    """Ajoute une ligne de saisie à un formulaire"""
    edit = QLineEdit()
    edit.setPlaceholderText(placeholder)
    edit.setToolTip(tooltip)
    if password:
        edit.setEchoMode(QLineEdit.Password)
    form.addRow(label, edit)
    return edit


def text_view(placeholder="", name="logArea", max_lines=0):
    """Zone de texte en lecture seule ; au-delà de max_lines, Qt retire les plus anciennes"""
    view = QTextEdit()
    view.setReadOnly(True)
    view.setObjectName(name)
    view.setPlaceholderText(placeholder)
    view.document().setMaximumBlockCount(max_lines)
    return view


def append_log(view, message, level="info"):
    """Ajoute une ligne colorée selon son niveau, sans défiler si l'utilisateur relit plus haut"""
    scrollbar = view.verticalScrollBar()
    follow = scrollbar.value() >= scrollbar.maximum() - 10
    text_format = QTextCharFormat()
    text_format.setForeground(QColor(LOG_COLORS.get(level, "#ecebe0")))
    cursor = QTextCursor(view.document())
    cursor.movePosition(QTextCursor.End)
    if not view.document().isEmpty():
        cursor.insertBlock()
    cursor.insertText(message, text_format)
    if follow:
        scrollbar.setValue(scrollbar.maximum())


def make_table(headers, stretch):
    """Table en lecture seule ; les colonnes « stretch » se partagent la place restante"""
    table = QTableWidget(0, len(headers))
    table.setHorizontalHeaderLabels(headers)
    for column in range(len(headers)):
        mode = QHeaderView.Stretch if column in stretch else QHeaderView.ResizeToContents
        table.horizontalHeader().setSectionResizeMode(column, mode)
    table.verticalHeader().hide()
    table.setShowGrid(False)
    table.setAlternatingRowColors(True)
    table.setEditTriggers(QTableWidget.NoEditTriggers)
    table.setSelectionBehavior(QTableWidget.SelectRows)
    return table


def add_row(table, values, color=None):
    row = table.rowCount()
    table.insertRow(row)
    for column, value in enumerate(values):
        item = QTableWidgetItem(str(value))
        if color:
            item.setForeground(QColor(color))
        table.setItem(row, column, item)
    return row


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


def save_text(parent, text, default_name):
    """Demande où enregistrer un texte ; renvoie le chemin, ou None si rien n'est enregistré"""
    if not text:
        QMessageBox.warning(parent, "Avertissement", "Rien à enregistrer.")
        return None
    path, _ = QFileDialog.getSaveFileName(parent, "Enregistrer", default_name, "Fichiers texte (*.txt);;Tous les fichiers (*)")
    if not path:
        return None
    try:
        with open(path, "w", encoding="utf-8") as f:
            f.write(text)
    except OSError as e:
        QMessageBox.critical(parent, "Erreur", f"Impossible d'enregistrer : {e}")
        return None
    QMessageBox.information(parent, "Succès", f"Enregistré dans {path}")
    return path


def fill_serial_ports(combo):
    """Remplit une liste avec les ports série ; renvoie leur nombre"""
    combo.clear()
    for port in list_ports.comports():
        combo.addItem(f"{port.device} ({port.description})", port.device)
    return combo.count()


def fill_interfaces(combo, loopback=True):
    """Remplit une liste avec les adresses IPv4 de la machine"""
    combo.addItem("Toutes les interfaces (0.0.0.0)", "0.0.0.0")
    for interface in netifaces.interfaces() if netifaces else ():
        for address in netifaces.ifaddresses(interface).get(netifaces.AF_INET, ()):
            if loopback or not address["addr"].startswith("127."):
                combo.addItem(f"{interface} - {address['addr']}", address["addr"])
