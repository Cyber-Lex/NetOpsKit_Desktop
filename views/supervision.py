import ipaddress
import logging
import os
import pickle
import random
import re
from collections import deque
from datetime import datetime

from PyQt5.QtCore import QLineF, QRectF, QSize, Qt, QThreadPool, QTimer
from PyQt5.QtGui import QColor, QIcon, QPainter, QPen, QPixmap
from PyQt5.QtWidgets import (
    QComboBox, QDialog, QFormLayout, QGraphicsItem, QGraphicsLineItem, QGraphicsScene, QGraphicsView, QGroupBox, QHBoxLayout,
    QInputDialog, QLabel, QLineEdit, QMenu, QMessageBox, QProgressBar, QPushButton, QTextEdit, QVBoxLayout,
    QWidget
)

from ui.dialogs import FramelessDialog
from ui.widgets import add_row, button, field, make_table
from utils.file_utils import get_data_path, get_resource_path
from worker.supervision_worker import PingWorker, ScanNetworkWorker

# Type d'équipement -> icône et couleur sur la carte
TYPES = {
    "PC": ("pc_icon.png", "#dcdccf"),
    "Routeur": ("routeur.png", "#f0953f"),
    "Switch": ("switch.png", "#8fbf5a"),
    "Switch L3": ("SW3.png", "#4fc0b0"),
    "Firewall": ("firewall.png", "#b8a0e2"),
    "Default": ("default_icon.png", "#8a8d7c"),
}
ONLINE, OFFLINE = "#8fd06c", "#ff8f80"


def setup_logger():
    logger = logging.getLogger("SupervisionApp")
    logger.setLevel(logging.INFO)
    logger.propagate = False  # Sinon chaque ligne sort deux fois dans la console
    os.makedirs("logs", exist_ok=True)
    for handler in (logging.StreamHandler(), logging.FileHandler(f"logs/app_{datetime.now():%Y-%m-%d}.log")):
        handler.setFormatter(logging.Formatter("%(asctime)s - %(levelname)s - %(message)s"))
        logger.addHandler(handler)
    return logger


logger = setup_logger()


def validate_ip(ip):
    try:
        ipaddress.ip_address(ip)
        return True
    except ValueError:
        return False


def validate_name(name):
    return name.strip() != "" and all(c.isalnum() or c in "-_ ." for c in name)


def type_icon(kind):
    return QIcon(get_resource_path(f"resources/map/{TYPES[kind][0]}"))


def set_font(painter, size, bold=False):
    font = painter.font()
    font.setPixelSize(size)
    font.setBold(bold)
    painter.setFont(font)


class MapUnpickler(pickle.Unpickler):
    """Carte = données simples : refuser tout objet, un .netmap piégé exécuterait du code"""
    def find_class(self, module, name):
        if name == "_unpickle_enum":  # line_style des anciennes cartes, inutilisé
            return lambda *_: None
        raise pickle.UnpicklingError(f"objet interdit dans une carte : {module}.{name}")


class StatusBlock(QGraphicsItem):
    """Nombre d'équipements actifs et inactifs, déplaçable sur la carte"""
    def __init__(self):
        super().__init__()
        self.active = self.inactive = 0
        self.setFlags(self.ItemIsMovable | self.ItemIsSelectable)

    def boundingRect(self):
        return QRectF(0, 0, 200, 112)

    def paint(self, painter, option, widget):
        painter.setBrush(QColor("#2c2f27"))
        painter.setPen(QPen(QColor(OFFLINE if self.inactive else "#474b3d"), 1))
        painter.drawRect(self.boundingRect().adjusted(1, 1, -1, -1))
        painter.setPen(QColor("#ecebe0"))
        set_font(painter, 14, True)
        painter.drawText(QRectF(14, 10, 172, 22), Qt.AlignVCenter, "Statut réseau")
        set_font(painter, 13)
        for y, label, count, color in ((36, "Actifs", self.active, ONLINE), (57, "Inactifs", self.inactive, OFFLINE)):
            painter.fillRect(QRectF(14, y + 6, 8, 8), QColor(color))
            painter.drawText(QRectF(30, y, 156, 20), Qt.AlignVCenter, label)
            painter.drawText(QRectF(30, y, 156, 20), Qt.AlignVCenter | Qt.AlignRight, str(count))
        set_font(painter, 11)
        painter.setPen(QColor("#b1b3a2"))
        painter.drawText(QRectF(14, 86, 172, 18), Qt.AlignRight, f"Màj : {datetime.now():%H:%M:%S}")


class ConnectionLine(QGraphicsLineItem):
    def __init__(self, start, end):
        super().__init__()
        self.start, self.end = start, end
        self.setZValue(-1)
        self.refresh()

    def refresh(self):
        """Suit les deux équipements ; verte s'ils répondent tous les deux"""
        self.setLine(QLineF(self.start.sceneBoundingRect().center(), self.end.sceneBoundingRect().center()))
        pen = QPen(QColor(ONLINE if self.start.reachable and self.end.reachable else OFFLINE), 3, Qt.CustomDashLine, Qt.RoundCap)
        pen.setDashPattern([8, 4])
        self.setPen(pen)


class EquipmentItem(QGraphicsItem):
    WIDTH, HEIGHT = 150, 150

    def __init__(self, board, name, ip, kind, eq_id=None):
        super().__init__()
        self.board = board
        self.name, self.ip = name, ip
        self.id = eq_id or str(id(self))
        self.reachable = False
        self.ping_history = deque(maxlen=1000)
        self.notes = ""
        self.custom_color = None  # Présent dans d'anciennes cartes
        self.setFlags(self.ItemIsMovable | self.ItemIsSelectable | self.ItemSendsGeometryChanges)
        self.setCacheMode(self.DeviceCoordinateCache)
        self.set_kind(kind)

    def set_kind(self, kind):
        self.kind = kind
        # Mise à l'échelle une seule fois, en double résolution pour les écrans denses
        self.pixmap = QPixmap(get_resource_path(f"resources/map/{TYPES[kind][0]}")).scaled(
            260, 148, Qt.KeepAspectRatio, Qt.SmoothTransformation)
        self.pixmap.setDevicePixelRatio(2)
        self.update()

    def boundingRect(self):
        return QRectF(-2, -2, self.WIDTH + 4, self.HEIGHT + 4)

    def paint(self, painter, option, widget):
        painter.setRenderHint(QPainter.SmoothPixmapTransform)
        rect = QRectF(0, 0, self.WIDTH, self.HEIGHT)
        color = QColor(TYPES[self.kind][1])
        painter.setBrush(self.custom_color.darker(220) if self.custom_color else QColor("#2c2f27"))
        painter.setPen(QPen(QColor("#ffffff"), 2) if self.isSelected() else QPen(QColor("#474b3d"), 1))
        painter.drawRect(rect)
        painter.fillRect(QRectF(0, 0, self.WIDTH, 5), color)
        painter.drawPixmap(int(self.WIDTH / 2 - self.pixmap.width() / 4), 12, self.pixmap)

        set_font(painter, 13, True)
        painter.setPen(QColor("#ecebe0"))
        name = painter.fontMetrics().elidedText(self.name, Qt.ElideRight, self.WIDTH - 12)
        painter.drawText(QRectF(6, 88, self.WIDTH - 12, 20), Qt.AlignCenter, name)
        set_font(painter, 12)
        painter.setPen(QColor("#c9cabb"))
        painter.drawText(QRectF(6, 107, self.WIDTH - 12, 18), Qt.AlignCenter, self.ip)
        painter.setPen(QColor(ONLINE if self.reachable else OFFLINE))
        painter.drawText(QRectF(6, 126, self.WIDTH - 12, 18), Qt.AlignCenter, "●  En ligne" if self.reachable else "●  Hors ligne")

    def update_status(self, reachable, latency):
        self.ping_history.append((datetime.now(), reachable, latency))
        if reachable != self.reachable:
            self.reachable = reachable
            self.setOpacity(1.0)
            self.update()

    def itemChange(self, change, value):
        if change == self.ItemPositionHasChanged and self.scene():
            self.board.refresh_lines(self)
        return super().itemChange(change, value)

    def mousePressEvent(self, event):
        if event.modifiers() & Qt.ControlModifier:
            self.board.connect_equipment(self)
        else:
            super().mousePressEvent(event)

    def mouseReleaseEvent(self, event):
        super().mouseReleaseEvent(event)
        self.board.auto_save()  # Pas dans itemChange, appelé à chaque pixel parcouru

    def mouseDoubleClickEvent(self, event):
        self.show_details()

    def contextMenuEvent(self, event):
        menu = QMenu()
        menu.addAction("Afficher les détails", self.show_details)
        menu.addAction("Historique", self.show_history)
        menu.addSeparator()
        menu.addAction("Renommer", self.rename)
        menu.addAction("Changer l'icône", self.change_kind)
        menu.addSeparator()
        menu.addAction("Supprimer", self.confirm_removal)
        menu.exec_(event.screenPos())

    def show_history(self):
        if not self.ping_history:
            QMessageBox.information(self.board, "Historique", "Aucun historique disponible.")
            return
        dialog = QDialog(self.board)
        dialog.setWindowTitle(f"Historique - {self.name}")
        dialog.resize(600, 400)
        table = make_table(["Heure", "Statut", "Latence (ms)"], (0, 1, 2))
        for timestamp, reachable, latency in self.ping_history:
            row = add_row(table, (f"{timestamp:%H:%M:%S}", "En ligne" if reachable else "Hors ligne", f"{latency:.2f}" if reachable else ""))
            table.item(row, 1).setForeground(QColor(ONLINE if reachable else OFFLINE))
        layout = QVBoxLayout(dialog)
        layout.addWidget(table)
        layout.addWidget(button("Fermer", dialog.accept))
        dialog.exec_()
        dialog.deleteLater()

    def rename(self):
        name, accepted = QInputDialog.getText(self.board, "Renommer", "Nouveau nom :", text=self.name)
        if accepted and name.strip():
            self.name = name.strip()
            self.update()
            self.board.auto_save()

    def change_kind(self):
        kinds = list(TYPES)
        kind, accepted = QInputDialog.getItem(self.board, "Changer l'icône", "Choisir :", kinds, kinds.index(self.kind), False)
        if accepted:
            self.set_kind(kind)
            self.board.auto_save()

    def confirm_removal(self):
        if QMessageBox.question(self.board, "Confirmer", f"Supprimer « {self.name} » ?",
                                QMessageBox.Yes | QMessageBox.No, QMessageBox.No) == QMessageBox.Yes:
            self.board.remove_equipment(self)

    def show_details(self):
        dialog = QDialog(self.board)
        dialog.setWindowTitle(f"Détails - {self.name}")
        dialog.resize(500, 400)
        layout = QVBoxLayout(dialog)
        info = QGroupBox("Informations")
        form = QFormLayout(info)
        name_edit, ip_edit = field(form, "Nom :"), field(form, "IP :")
        name_edit.setText(self.name)
        ip_edit.setText(self.ip)
        form.addRow("Statut :", QLabel("En ligne" if self.reachable else "Hors ligne"))
        layout.addWidget(info)
        notes = QGroupBox("Notes")
        notes_edit = QTextEdit()
        notes_edit.setPlainText(self.notes)
        QVBoxLayout(notes).addWidget(notes_edit)
        layout.addWidget(notes)

        def save():
            if not validate_name(name_edit.text()) or not validate_ip(ip_edit.text().strip()):
                QMessageBox.warning(dialog, "Erreur", "Nom ou IP invalide !")
                return
            self.name, self.ip, self.notes = name_edit.text().strip(), ip_edit.text().strip(), notes_edit.toPlainText()
            self.update()
            self.board.auto_save()
            dialog.accept()

        actions = QHBoxLayout()
        actions.addWidget(button("Sauvegarder", save, "primary"))
        actions.addWidget(button("Fermer", dialog.reject))
        layout.addLayout(actions)
        dialog.exec_()
        dialog.deleteLater()


class ScanResultsDialog(FramelessDialog):
    def __init__(self, board, devices):
        super().__init__(board, "Résultats du scan réseau")
        self.board = board
        self.setMinimumSize(820, 520)
        count = QLabel(f"Appareils découverts : {len(devices)}")
        count.setProperty("role", "hint")
        self.body.addWidget(count)
        search = QLineEdit()
        search.setPlaceholderText("Rechercher par IP ou par nom")
        search.textChanged.connect(self.filter_table)
        self.body.addWidget(search)

        self.table = make_table(["IP", "Nom", "Type", "Action"], (1,))
        for column, width in ((0, 180), (2, 180), (3, 150)):
            self.table.horizontalHeader().setSectionResizeMode(column, self.table.horizontalHeader().Fixed)
            self.table.setColumnWidth(column, width)
        self.table.verticalHeader().setDefaultSectionSize(46)
        icons = {kind: type_icon(kind) for kind in TYPES}
        for ip, hostname in devices.items():
            row = add_row(self.table, (ip, hostname))
            self.table.item(row, 1).setToolTip(hostname)
            kinds = QComboBox()
            kinds.setIconSize(QSize(22, 22))
            for kind, icon in icons.items():
                kinds.addItem(icon, kind)
            self.table.setCellWidget(row, 2, kinds)
            self.table.setCellWidget(row, 3, button("Ajouter", lambda row=row: self.add_device(row)))
        self.body.addWidget(self.table)
        self.body.addWidget(button("Fermer", self.reject), 0, Qt.AlignRight)
        # Sinon Entrée dans la recherche déclenche un bouton
        for widget in self.findChildren(QPushButton):
            widget.setAutoDefault(False)

    def filter_table(self, text):
        for row in range(self.table.rowCount()):
            self.table.setRowHidden(row, not any(text.lower() in self.table.item(row, column).text().lower() for column in (0, 1)))

    def add_device(self, row):
        ip, hostname = (self.table.item(row, column).text() for column in (0, 1))
        if self.board.add_selected_device(ip, hostname, self.table.cellWidget(row, 2).currentText()):
            self.table.cellWidget(row, 3).setEnabled(False)
            self.table.cellWidget(row, 3).setText("Ajouté")


class SupervisionWidget(QWidget):
    def __init__(self):
        super().__init__()
        self.equipment_items = {}
        self.connection_lines = {}
        self.connection_start = None
        self.discovered_devices = {}
        self.network_scan_worker = None
        self.auto_save_path = None  # Reste vide si le dossier de données est inaccessible
        self.threadpool = QThreadPool()
        self.threadpool.setMaxThreadCount(20)

        layout = QVBoxLayout(self)
        controls = QHBoxLayout()
        self.name_edit, self.ip_edit = QLineEdit(), QLineEdit()
        self.name_edit.setPlaceholderText("Nom de l'équipement")
        self.ip_edit.setPlaceholderText("IP (ou sous-réseau)")
        self.kind_combo = QComboBox()
        self.kind_combo.setIconSize(QSize(20, 20))
        for kind in TYPES:
            self.kind_combo.addItem(type_icon(kind), kind)
        self.scan_button = button("Scanner le réseau", self.start_network_discovery, "primary")
        for widget in (self.name_edit, self.ip_edit, self.kind_combo, button("Ajouter", self.add_equipment), self.scan_button):
            controls.addWidget(widget)
        layout.addLayout(controls)

        progress = QHBoxLayout()
        self.progress_bar = QProgressBar()
        self.progress_bar.setValue(0)
        self.progress_bar.setFormat("Prêt")
        self.cancel_scan_button = button("Annuler le scan", self.cancel_network_scan, "danger")
        self.cancel_scan_button.hide()
        progress.addWidget(self.progress_bar, 1)
        progress.addWidget(self.cancel_scan_button)
        layout.addLayout(progress)

        self.scene = QGraphicsScene(0, 0, 800, 600)
        self.view = QGraphicsView(self.scene)
        self.view.setRenderHint(QPainter.Antialiasing)
        layout.addWidget(self.view)
        self.status_block = StatusBlock()
        self.status_block.setPos(580, 10)
        self.scene.addItem(self.status_block)

        self.setup_timers()
        self.setup_auto_save()

    def setup_timers(self):
        for period, action in ((30000, self.refresh_status), (60000, self.auto_save), (600, self.blink)):
            timer = QTimer(self)
            timer.timeout.connect(action)
            timer.start(period)

    def setup_auto_save(self):
        try:
            self.auto_save_path = get_data_path("autosave.netmap")
            if os.path.exists(self.auto_save_path) and not self.load_map(self.auto_save_path):
                # Sinon la prochaine sauvegarde automatique écraserait la carte illisible
                os.replace(self.auto_save_path, self.auto_save_path + ".illisible")
                logger.error(f"Carte illisible conservée dans {self.auto_save_path}.illisible")
        except OSError as e:
            self.auto_save_path = None
            logger.error(f"Carte non sauvegardée automatiquement : {e}")

    def blink(self):
        """Fait clignoter les équipements qui ne répondent pas, seulement quand la carte est visible"""
        if self.isVisible():
            for equipment in self.equipment_items.values():
                if not equipment.reachable and equipment.ping_history:
                    equipment.setOpacity(1.0 if equipment.opacity() < 1 else 0.55)

    def place_equipment(self, name, ip, kind, x=None, y=None, eq_id=None):
        """Pose un équipement sur la carte, à un endroit libre au hasard sans position donnée"""
        equipment = EquipmentItem(self, name, ip, kind, eq_id)
        rect = self.scene.sceneRect()
        equipment.setPos(random.randint(50, int(rect.width()) - equipment.WIDTH - 50) if x is None else x,
                         random.randint(50, int(rect.height()) - equipment.HEIGHT - 50) if y is None else y)
        self.scene.addItem(equipment)
        self.equipment_items[equipment.id] = equipment
        return equipment

    def register(self, equipment):
        self.update_status_text()
        self.ping_equipment(equipment)
        self.auto_save()
        logger.info(f"Équipement ajouté : {equipment.name} ({equipment.ip})")

    def add_equipment(self):
        name, ip = self.name_edit.text().strip(), self.ip_edit.text().strip()
        if not validate_name(name) or not validate_ip(ip):
            QMessageBox.critical(self, "Erreur", "IP invalide." if validate_name(name) else "Nom invalide.")
            return
        center = self.scene.sceneRect().center()
        self.register(self.place_equipment(name, ip, self.kind_combo.currentText(),
                                           center.x() - EquipmentItem.WIDTH / 2, center.y() - EquipmentItem.HEIGHT / 2))
        self.name_edit.clear()
        self.ip_edit.clear()
        self.kind_combo.setCurrentText("Default")

    def add_selected_device(self, ip, hostname, kind):
        """Ajoute un appareil trouvé par le scan ; renvoie False s'il n'a pas été ajouté"""
        if any(equipment.ip == ip for equipment in self.equipment_items.values()):
            QMessageBox.warning(self, "Attention", f"L'IP {ip} est déjà présente sur la carte")
            return False
        try:
            self.register(self.place_equipment(f"Device_{ip}" if hostname == "Inconnu" else hostname, ip, kind))
            return True
        except Exception as e:
            logger.error(f"Erreur ajout équipement: {e}")
            QMessageBox.critical(self, "Erreur", f"Impossible d'ajouter l'équipement: {e}")
            return False

    def remove_equipment(self, equipment):
        for line_id, line in list(self.connection_lines.items()):
            if equipment in (line.start, line.end):
                self.scene.removeItem(line)
                del self.connection_lines[line_id]
        if self.connection_start is equipment:
            self.connection_start = None
        self.scene.removeItem(equipment)
        del self.equipment_items[equipment.id]
        QTimer.singleShot(0, lambda: equipment)  # Le garder en vie : la demande vient souvent de son propre menu
        self.update_status_text()
        self.auto_save()
        logger.info(f"Équipement supprimé : {equipment.name}")

    def connect_equipment(self, equipment):
        """Ctrl + clic sur deux équipements les relie ; deux fois sur le même annule"""
        start, self.connection_start = self.connection_start, None
        if start is None:
            self.connection_start = equipment
            equipment.setOpacity(0.7)
            return
        start.setOpacity(1.0)
        if start is not equipment:
            self.add_line(start, equipment)
            self.auto_save()

    def add_line(self, start, end, line_id=None):
        line = ConnectionLine(start, end)
        self.scene.addItem(line)
        self.connection_lines[line_id or str(id(line))] = line

    def refresh_lines(self, equipment):
        for line in self.connection_lines.values():
            if equipment in (line.start, line.end):
                line.refresh()

    def ping_equipment(self, equipment):
        worker = PingWorker(equipment)
        worker.signals.finished.connect(self.on_ping_finished)
        self.threadpool.start(worker)

    def on_ping_finished(self, equipment, reachable, latency):
        equipment.update_status(reachable, latency)
        self.update_status_text()
        self.refresh_lines(equipment)

    def refresh_status(self):
        for equipment in self.equipment_items.values():
            self.ping_equipment(equipment)

    def update_status_text(self):
        self.status_block.active = sum(equipment.reachable for equipment in self.equipment_items.values())
        self.status_block.inactive = len(self.equipment_items) - self.status_block.active
        self.status_block.update()
        if self.scan_button.isEnabled():
            self.progress_bar.setFormat(f"Màj: {datetime.now():%H:%M:%S}")

    def start_network_discovery(self):
        subnet = self.ip_edit.text().strip() or "192.168.1.0/24"
        # Préfixe court accepté : « 192.168.1 » équivaut à 192.168.1.0/24
        if "/" not in subnet and subnet.rstrip(".").count(".") == 2:
            subnet = subnet.rstrip(".") + ".0/24"
        try:
            ipaddress.IPv4Network(subnet, strict=False)
        except ValueError:
            QMessageBox.warning(self, "Erreur", f"Réseau invalide : {subnet}\nExemples : 192.168.1.0/24 ou 192.168.1")
            return
        self.discovered_devices = {}
        self.network_scan_worker = ScanNetworkWorker(subnet)
        self.network_scan_worker.signals.device_found.connect(self.on_device_discovered)
        self.network_scan_worker.signals.progress.connect(self.on_scan_progress)
        self.network_scan_worker.signals.finished.connect(self.on_scan_finished)
        self.show_scanning(True, "Scan en cours...")
        self.threadpool.start(self.network_scan_worker)
        logger.info(f"Scan réseau lancé : {subnet}")

    def show_scanning(self, scanning, text):
        self.progress_bar.setValue(0)
        self.progress_bar.setFormat(text)
        self.cancel_scan_button.setVisible(scanning)
        self.scan_button.setEnabled(not scanning)

    def on_device_discovered(self, ip, hostname):
        logger.info(f"Appareil découvert: {ip}")
        self.discovered_devices[ip] = hostname

    def on_scan_progress(self, current, total):
        self.progress_bar.setValue(current * 100 // total)
        self.progress_bar.setFormat(f"Scan: {current}/{total} (%p%)")

    def on_scan_finished(self):
        self.show_scanning(False, "Scan terminé")
        logger.info(f"Scan terminé. {len(self.discovered_devices)} appareils découverts.")
        self.show_scan_results(self.discovered_devices)

    def show_scan_results(self, devices):
        dialog = ScanResultsDialog(self, devices)
        dialog.exec_()
        dialog.deleteLater()

    def cancel_network_scan(self):
        self.network_scan_worker.stop()
        # Le worker émet encore après stop() : ne plus rien recevoir de lui
        signals = self.network_scan_worker.signals
        for signal in (signals.device_found, signals.progress, signals.finished):
            signal.disconnect()
        self.show_scanning(False, "Scan annulé")
        logger.info("Scan annulé")

    def auto_save(self):
        if self.auto_save_path:
            self.save_map(self.auto_save_path)

    def save_map(self, path):
        data = {
            "equipment": {eq_id: {
                "name": equipment.name,
                "ip": equipment.ip,
                "icon_path": get_resource_path(f"resources/map/{TYPES[equipment.kind][0]}"),
                "pos_x": equipment.pos().x(),
                "pos_y": equipment.pos().y(),
                "notes": equipment.notes,
                "custom_color": equipment.custom_color.name() if equipment.custom_color else None,
            } for eq_id, equipment in self.equipment_items.items()},
            "connections": {line_id: {"start_item_id": line.start.id, "end_item_id": line.end.id}
                            for line_id, line in self.connection_lines.items()},
        }
        try:
            # Un arrêt pendant l'écriture ne doit pas détruire la carte précédente
            with open(path + ".tmp", "wb") as f:
                pickle.dump(data, f)
            os.replace(path + ".tmp", path)
        except OSError as e:
            logger.error(f"Erreur sauvegarde: {e}")

    def load_map(self, path):
        """Ajoute les équipements d'une carte enregistrée ; renvoie False si elle est illisible"""
        kinds = {icon: kind for kind, (icon, _) in TYPES.items()}
        try:
            with open(path, "rb") as f:
                data = MapUnpickler(f).load()
            for eq_id, saved in data["equipment"].items():
                kind = kinds.get(re.split(r"[\\/]", saved["icon_path"])[-1], "Default")  # Chemin d'une autre machine possible
                equipment = self.place_equipment(saved["name"], saved["ip"], kind, saved["pos_x"], saved["pos_y"], eq_id)
                equipment.notes = saved.get("notes", "")
                if saved.get("custom_color"):
                    equipment.custom_color = QColor(saved["custom_color"])
            for line_id, saved in data.get("connections", {}).items():
                start, end = (self.equipment_items.get(saved[key]) for key in ("start_item_id", "end_item_id"))
                if start and end:
                    self.add_line(start, end, line_id)
        except Exception as e:  # Un fichier abîmé peut lever n'importe quoi
            logger.error(f"Erreur chargement: {e}")
            return False
        self.update_status_text()
        self.refresh_status()
        logger.info(f"Carte chargée: {path}")
        return True

    def keyPressEvent(self, event):
        if event.key() == Qt.Key_F5:
            self.refresh_status()
        elif event.key() == Qt.Key_Delete:
            selected = [item for item in self.scene.selectedItems() if isinstance(item, EquipmentItem)]
            if selected and QMessageBox.question(self, "Supprimer", f"Supprimer {len(selected)} équipement(s) ?",
                                                 QMessageBox.Yes | QMessageBox.No, QMessageBox.No) == QMessageBox.Yes:
                for item in selected:
                    self.remove_equipment(item)
        super().keyPressEvent(event)
