import html
import sys
import os
import select
import socket
import struct
import threading
import time
import logging
from datetime import datetime
from typing import Dict, Optional, Tuple, Any

from PyQt5.QtWidgets import (
    QWidget, QVBoxLayout, QHBoxLayout, QFormLayout, QLineEdit, 
    QPushButton, QTextEdit, QLabel, QFileDialog, QMessageBox,
    QGroupBox, QSpinBox, QComboBox, QProgressBar, QTableWidget,
    QTableWidgetItem, QHeaderView
)
from PyQt5.QtCore import Qt, QObject, pyqtSignal, QTimer
from PyQt5.QtGui import QBrush, QColor

# Tentative d'importation de netifaces pour obtenir les interfaces réseau
try:
    import netifaces
    NETIFACES_AVAILABLE = True
except ImportError:
    NETIFACES_AVAILABLE = False

# -------------------- CONFIGURATION DU LOGGING -------------------- #
logging.basicConfig(level=logging.INFO, format='%(asctime)s - %(name)s - %(levelname)s - %(message)s')
logger = logging.getLogger("TFTPServer")

# -------------------- CONSTANTES DU PROTOCOLE TFTP -------------------- #
OPCODE_RRQ = 1    # Read request
OPCODE_WRQ = 2    # Write request
OPCODE_DATA = 3   # Data packet
OPCODE_ACK = 4    # Acknowledgment
OPCODE_ERROR = 5  # Error
OPCODE_OACK = 6   # Option Acknowledgment (RFC2347)

# TFTP Error codes
ERROR_NOT_DEFINED = 0
ERROR_FILE_NOT_FOUND = 1
ERROR_ACCESS_VIOLATION = 2
ERROR_DISK_FULL = 3
ERROR_ILLEGAL_OPERATION = 4
ERROR_UNKNOWN_TRANSFER_ID = 5
ERROR_FILE_EXISTS = 6
ERROR_NO_SUCH_USER = 7

DEFAULT_BLKSIZE = 512  # RFC 1350 : taille imposée quand le client ne négocie rien
# Pour Windows, on limite la taille de bloc négociée à 1024 octets.
MAX_ALLOWED_BLKSIZE = 1024 if sys.platform.startswith('win') else 8192
MAX_RETRIES = 5
INACTIVE_TIMEOUT = 300  # secondes

class TFTPError(Exception):
    """Refus à signaler au client avec un code d'erreur TFTP"""
    def __init__(self, code, message):
        super().__init__(message)
        self.code = code

# -------------------- CLASSE DE SIGNALS -------------------- #
class TFTPServerSignals(QObject):
    log_message = pyqtSignal(str, str)     # niveau, message
    client_connected = pyqtSignal(str, dict)   # client_id, infos
    client_disconnected = pyqtSignal(str)
    transfer_started = pyqtSignal(str, dict)   # client_id, infos transfert
    transfer_completed = pyqtSignal(str, bool) # client_id, succès

# -------------------- CLASSE DU SERVEUR TFTP -------------------- #
class TFTPServer:
    def __init__(self, interface='0.0.0.0', port=69, root_dir='./tftp_root', timeout=5.0):
        self.interface = interface
        self.port = port
        self.root_dir = os.path.realpath(root_dir)
        self.timeout = timeout
        self.clients: Dict[str, Dict[str, Any]] = {}
        self.transfers: Dict[str, Dict[str, Any]] = {}
        self.lock = threading.Lock()
        self.running = False
        self.sock: Optional[socket.socket] = None
        self.signals = TFTPServerSignals()
        os.makedirs(self.root_dir, exist_ok=True)

    def start(self):
        """Ouvre le port (lève OSError s'il est indisponible) puis écoute dans un thread"""
        sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        try:
            sock.bind((self.interface, self.port))
        except OSError:
            sock.close()
            raise
        self.sock = sock
        self.running = True
        threading.Thread(target=self._serve, daemon=True).start()
        logger.info(f"Serveur TFTP démarré sur {self.interface}:{self.port}")

    def _serve(self):
        while self.running:
            try:
                ready, _, _ = select.select([self.sock], [], [], 0.5)
                if ready:
                    data, client_addr = self.sock.recvfrom(2048)
                    threading.Thread(target=self.handle_client, args=(data, client_addr), daemon=True).start()
            except (OSError, ValueError) as e:
                if self.running:
                    # Windows remonte ici l'erreur ICMP d'un client déjà parti : continuer
                    logger.error(f"Erreur de réception TFTP : {e}")
                    time.sleep(0.1)

    def stop(self):
        """Arrête le serveur TFTP ; les transferts en cours s'interrompent"""
        self.running = False
        if self.sock:
            self.sock.close()
        logger.info("Serveur TFTP arrêté")

    def handle_client(self, data: bytes, client_addr: Tuple[str, int]):
        """Traite une demande de lecture ou d'écriture, sur un port dédié au transfert"""
        client_id = f"{client_addr[0]}:{client_addr[1]}"
        opcode = int.from_bytes(data[:2], 'big')
        recorded = success = False
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
            try:
                sock.bind((self.interface, 0))
                if opcode not in (OPCODE_RRQ, OPCODE_WRQ):
                    raise TFTPError(ERROR_ILLEGAL_OPERATION, "Illegal TFTP operation")
                filename, options = self.parse_tftp_request(data[2:])
                direction = 'download' if opcode == OPCODE_RRQ else 'upload'
                self.signals.log_message.emit("INFO", f"{client_id} : demande de {'lecture' if opcode == OPCODE_RRQ else 'écriture'} de {filename}")
                filepath = self.resolve_path(filename)
                self.record_transfer(client_id, filename, direction, int(options.get('tsize', 0)))
                recorded = True
                if opcode == OPCODE_RRQ:
                    self.send_file(sock, client_addr, filepath, options)
                else:
                    self.receive_file(sock, client_addr, filepath, options)
                success = True
            except Exception as e:
                logger.error(f"Transfert TFTP {client_id} : {e}")
                self.signals.log_message.emit("ERROR", f"{client_id} : {e}")
                code = e.code if isinstance(e, TFTPError) else ERROR_NOT_DEFINED
                try:
                    sock.sendto(struct.pack('!HH', OPCODE_ERROR, code) + str(e).encode('utf-8') + b'\x00', client_addr)
                except OSError:
                    pass  # Le client est déjà parti
        if recorded:
            with self.lock:
                self.transfers[client_id]['completed'] = True
            self.signals.transfer_completed.emit(client_id, success)

    def parse_tftp_request(self, data: bytes) -> Tuple[str, Dict[str, str]]:
        """Extrait le nom de fichier et les options supportées, ramenées à des valeurs sûres"""
        parts = data.split(b'\x00')
        if len(parts) < 3 or not parts[0]:
            raise TFTPError(ERROR_ILLEGAL_OPERATION, "Invalid TFTP request")
        options = {}
        for key, value in zip(parts[2:-1:2], parts[3:-1:2]):
            key = key.decode('utf-8', errors='replace').lower()
            if not value.isdigit():
                continue
            number = int(value)
            if key == 'blksize' and number >= 8:
                options[key] = str(min(number, MAX_ALLOWED_BLKSIZE))
            elif key == 'timeout' and 1 <= number <= 255:
                options[key] = str(number)
            elif key == 'tsize':
                options[key] = str(number)
        return parts[0].decode('utf-8'), options

    def resolve_path(self, filename: str) -> str:
        """Chemin réel du fichier demandé, refusé s'il sort du répertoire racine"""
        path = os.path.realpath(os.path.join(self.root_dir, filename.replace('\\', '/').lstrip('/')))
        try:
            inside = os.path.commonpath([self.root_dir, path]) == self.root_dir
        except ValueError:  # Autre lecteur sous Windows
            inside = False
        if not inside:
            raise TFTPError(ERROR_ACCESS_VIOLATION, "Access violation")
        return path

    def _exchange(self, sock, client_addr, packet: bytes, opcode: int, block: int) -> bytes:
        """Envoie un paquet jusqu'à recevoir la réponse attendue, et renvoie ses données"""
        for _ in range(MAX_RETRIES):
            sock.sendto(packet, client_addr)
            deadline = time.monotonic() + self.timeout
            while self.running:
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    break
                sock.settimeout(remaining)
                try:
                    response, addr = sock.recvfrom(MAX_ALLOWED_BLKSIZE + 4)
                except socket.timeout:
                    break
                if addr != client_addr or len(response) < 4:
                    continue
                received_opcode, received_block = struct.unpack('!HH', response[:4])
                if received_opcode == OPCODE_ERROR:
                    reason = response[4:].split(b'\x00')[0].decode('utf-8', errors='replace')
                    raise ConnectionError(f"transfert refusé par le client ({reason})")
                # Un doublon est ignoré : y répondre doublerait tous les paquets suivants
                if (received_opcode, received_block) == (opcode, block):
                    return response[4:]
            if not self.running:
                raise ConnectionError("serveur arrêté")
        raise ConnectionError("le client ne répond plus")

    @staticmethod
    def _oack(options: Dict[str, str]) -> bytes:
        return struct.pack('!H', OPCODE_OACK) + b''.join(
            f"{key}\x00{value}\x00".encode() for key, value in options.items())

    def send_file(self, sock, client_addr, filepath: str, options: Dict[str, str]):
        if not os.path.isfile(filepath):
            raise TFTPError(ERROR_FILE_NOT_FOUND, "File not found")
        client_id = f"{client_addr[0]}:{client_addr[1]}"
        size = os.path.getsize(filepath)
        with self.lock:
            self.transfers[client_id]['file_size'] = size
        if 'tsize' in options:
            options['tsize'] = str(size)
        if options:
            self._exchange(sock, client_addr, self._oack(options), OPCODE_ACK, 0)
        blksize = int(options.get('blksize', DEFAULT_BLKSIZE))
        block, sent = 1, 0
        with open(filepath, 'rb') as f:
            while True:
                chunk = f.read(blksize)
                self._exchange(sock, client_addr, struct.pack('!HH', OPCODE_DATA, block) + chunk, OPCODE_ACK, block)
                sent += len(chunk)
                self._update_transfer_progress(client_id, sent)
                # Un bloc incomplet, même vide, marque la fin du fichier
                if len(chunk) < blksize:
                    return
                block = (block + 1) % 65536

    def receive_file(self, sock, client_addr, filepath: str, options: Dict[str, str]):
        # Le TFTP n'a pas d'authentification : ne jamais écraser un fichier existant
        if os.path.exists(filepath):
            raise TFTPError(ERROR_FILE_EXISTS, "File already exists")
        client_id = f"{client_addr[0]}:{client_addr[1]}"
        partial = filepath + ".part"
        try:
            f = open(partial, 'xb')
        except FileExistsError:
            raise TFTPError(ERROR_FILE_EXISTS, "Upload already in progress")
        except OSError as e:
            raise TFTPError(ERROR_ACCESS_VIOLATION, f"Cannot create file ({e.strerror})")
        blksize = int(options.get('blksize', DEFAULT_BLKSIZE))
        reply = self._oack(options) if options else struct.pack('!HH', OPCODE_ACK, 0)
        block, received = 1, 0
        try:
            with f:
                while True:
                    chunk = self._exchange(sock, client_addr, reply, OPCODE_DATA, block)
                    f.write(chunk)
                    received += len(chunk)
                    self._update_transfer_progress(client_id, received)
                    reply = struct.pack('!HH', OPCODE_ACK, block)
                    if len(chunk) < blksize:
                        break
                    block = (block + 1) % 65536
            os.replace(partial, filepath)
        finally:
            if os.path.exists(partial):
                os.remove(partial)
        # shortcut: dernier ACK envoyé une seule fois, le renvoyer si des clients signalent une fausse erreur
        sock.sendto(reply, client_addr)

    def _update_transfer_progress(self, client_id: str, done: int) -> None:
        with self.lock:
            transfer = self.transfers[client_id]
            transfer['progress'] = done
            self.clients[client_id]['last_seen'] = datetime.now()
            elapsed = time.time() - transfer['start_time']
            if elapsed > 0 and done:
                transfer['remaining_time'] = max(0, transfer['file_size'] - done) * elapsed / done

    def record_transfer(self, client_id: str, filename: str, direction: str, file_size: int):
        """Enregistre un nouveau transfert"""
        client = {'last_seen': datetime.now(), 'files_transferred': [filename]}
        transfer = {
            'filename': filename,
            'direction': direction,
            'file_size': file_size,
            'start_time': time.time(),
            'progress': 0,
            'completed': False,
            'remaining_time': -1
        }
        with self.lock:
            self.clients[client_id] = client
            self.transfers[client_id] = transfer
        self.signals.client_connected.emit(client_id, client)
        self.signals.transfer_started.emit(client_id, transfer)

    def get_status(self) -> Dict[str, Any]:
        """Clients et transferts récents ; oublie les clients inactifs"""
        with self.lock:
            now = datetime.now()
            expired = [client_id for client_id, client in self.clients.items()
                       if (now - client['last_seen']).total_seconds() > INACTIVE_TIMEOUT]
            for client_id in expired:
                del self.clients[client_id]
                self.transfers.pop(client_id, None)
            status = {'clients': dict(self.clients), 'transfers': dict(self.transfers)}
        for client_id in expired:
            self.signals.client_disconnected.emit(client_id)
        return status

# -------------------- INTERFACE GRAPHIQUE – TFTP SERVER WIDGET (APPLICATION) -------------------- #
class TFTPServerWidget(QWidget):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.server = None
        self.initUI()
        self.connectSignals()
        self.populateInterfaces()

        default_root = os.path.abspath("./tftp_root")
        self.root_dir_edit.setText(default_root)

        self.timer = QTimer(self)
        self.timer.timeout.connect(self.refreshStatus)
        self.timer.start(500)

    def initUI(self):
        main_layout = QVBoxLayout(self)

        # Groupe de configuration
        config_group = QGroupBox("Configuration du serveur TFTP")
        config_layout = QFormLayout()

        # Répertoire racine
        root_layout = QHBoxLayout()
        self.root_dir_edit = QLineEdit()
        self.root_dir_edit.setReadOnly(True)
        self.root_dir_edit.setPlaceholderText("Sélectionner le répertoire racine pour les fichiers TFTP")
        self.browse_button = QPushButton("Parcourir...")
        root_layout.addWidget(self.root_dir_edit)
        root_layout.addWidget(self.browse_button)
        config_layout.addRow("Répertoire racine:", root_layout)

        # Port
        self.port_spin = QSpinBox()
        self.port_spin.setRange(1, 65535)
        self.port_spin.setValue(69)
        self.port_spin.setToolTip("Port standard TFTP: 69 (requiert admin) ou utilisez un port > 1024.")
        config_layout.addRow("Port:", self.port_spin)

        # Interface réseau
        self.interface_combo = QComboBox()
        self.interface_combo.setToolTip("Sélectionnez l'interface réseau à utiliser")
        config_layout.addRow("Interface réseau:", self.interface_combo)

        # Adresse IP locale
        self.ip_label = QLabel("0.0.0.0")
        self.ip_label.setStyleSheet("font-weight: bold;")
        config_layout.addRow("Adresse IP locale:", self.ip_label)

        # Statut du serveur
        self.status_label = QLabel("Arrêté")
        self.status_label.setStyleSheet("color: red; font-weight: bold;")
        config_layout.addRow("Statut:", self.status_label)

        config_group.setLayout(config_layout)
        main_layout.addWidget(config_group)

        # Boutons démarrer/arrêter
        buttons_layout = QHBoxLayout()
        self.start_button = QPushButton("Démarrer le serveur")
        self.stop_button = QPushButton("Arrêter le serveur")
        self.stop_button.setEnabled(False)
        buttons_layout.addWidget(self.start_button)
        buttons_layout.addWidget(self.stop_button)
        main_layout.addLayout(buttons_layout)

        # Appliquer des styles aux boutons
        self.applyButtonStyle(self.start_button, "#4CAF50", "#45a049", "#3e8e41")
        self.applyButtonStyle(self.stop_button, "#F44336", "#e57373", "#d32f2f")
        self.applyButtonStyle(self.browse_button, "#607D8B", "#78909C", "#455A64")
        self.clear_log_button = QPushButton("Effacer le journal")
        self.save_log_button = QPushButton("Enregistrer le journal")
        self.applyButtonStyle(self.clear_log_button, "#9E9E9E", "#BDBDBD", "#757575")
        self.applyButtonStyle(self.save_log_button, "#9E9E9E", "#BDBDBD", "#757575")

        # Table des clients connectés
        clients_group = QGroupBox("Clients connectés")
        clients_layout = QVBoxLayout()
        self.clients_table = QTableWidget(0, 3)
        self.clients_table.setHorizontalHeaderLabels(["Adresse IP", "Dernière activité", "Fichiers"])
        self.clients_table.horizontalHeader().setSectionResizeMode(0, QHeaderView.Stretch)
        self.clients_table.horizontalHeader().setSectionResizeMode(1, QHeaderView.ResizeToContents)
        self.clients_table.horizontalHeader().setSectionResizeMode(2, QHeaderView.Stretch)
        self.clients_table.setAlternatingRowColors(True)
        clients_layout.addWidget(self.clients_table)
        clients_group.setLayout(clients_layout)
        main_layout.addWidget(clients_group)

        # Table des transferts actifs
        transfers_group = QGroupBox("Transferts actifs")
        transfers_layout = QVBoxLayout()
        self.transfers_table = QTableWidget(0, 6)
        self.transfers_table.setHorizontalHeaderLabels(["Fichier", "Client", "Progression", "Statut", "Type", "Temps restant"])
        self.transfers_table.horizontalHeader().setSectionResizeMode(0, QHeaderView.Stretch)
        self.transfers_table.horizontalHeader().setSectionResizeMode(1, QHeaderView.ResizeToContents)
        self.transfers_table.horizontalHeader().setSectionResizeMode(2, QHeaderView.Stretch)
        self.transfers_table.horizontalHeader().setSectionResizeMode(3, QHeaderView.ResizeToContents)
        self.transfers_table.horizontalHeader().setSectionResizeMode(4, QHeaderView.ResizeToContents)
        self.transfers_table.horizontalHeader().setSectionResizeMode(5, QHeaderView.ResizeToContents)
        self.transfers_table.setAlternatingRowColors(True)
        transfers_layout.addWidget(self.transfers_table)
        transfers_group.setLayout(transfers_layout)
        main_layout.addWidget(transfers_group)

        # Journal du serveur
        log_group = QGroupBox("Journal du serveur TFTP")
        log_layout = QVBoxLayout()
        self.log_text = QTextEdit()
        self.log_text.setReadOnly(True)
        self.log_text.setLineWrapMode(QTextEdit.WidgetWidth)
        log_layout.addWidget(self.log_text)
        log_buttons_layout = QHBoxLayout()
        log_buttons_layout.addWidget(self.clear_log_button)
        log_buttons_layout.addWidget(self.save_log_button)
        log_layout.addLayout(log_buttons_layout)
        log_group.setLayout(log_layout)
        main_layout.addWidget(log_group)

    def applyButtonStyle(self, button, base_color, hover_color, pressed_color):
        style = f"""
            QPushButton {{
                background-color: {base_color};
                color: white;
                font-weight: bold;
                border: none;
                padding: 8px 16px;
                border-radius: 4px;
            }}
            QPushButton:hover {{
                background-color: {hover_color};
            }}
            QPushButton:pressed {{
                background-color: {pressed_color};
                padding-left: 12px;
                padding-top: 12px;
            }}
        """
        button.setStyleSheet(style)
        from PyQt5.QtWidgets import QGraphicsDropShadowEffect
        shadow = QGraphicsDropShadowEffect(button)
        shadow.setBlurRadius(10)
        shadow.setOffset(3, 3)
        button.setGraphicsEffect(shadow)

    def connectSignals(self):
        self.browse_button.clicked.connect(self.browseRootDir)
        self.start_button.clicked.connect(self.startServer)
        self.stop_button.clicked.connect(self.stopServer)
        self.clear_log_button.clicked.connect(self.clearLog)
        self.save_log_button.clicked.connect(self.saveLog)
        self.interface_combo.currentIndexChanged.connect(self.onInterfaceChanged)

    def populateInterfaces(self):
        self.interface_combo.clear()
        if NETIFACES_AVAILABLE:
            for iface in netifaces.interfaces():
                addrs = netifaces.ifaddresses(iface)
                if netifaces.AF_INET in addrs:
                    for addr in addrs[netifaces.AF_INET]:
                        ip = addr.get('addr', None)
                        if ip and not ip.startswith("127."):
                            self.interface_combo.addItem(f"{iface} - {ip}", ip)
            self.interface_combo.insertItem(0, "Toutes les interfaces (0.0.0.0)", "0.0.0.0")
        else:
            self.interface_combo.addItem("Toutes les interfaces (0.0.0.0)", "0.0.0.0")
            try:
                local_ip = socket.gethostbyname(socket.gethostname())
            except Exception:
                local_ip = "127.0.0.1"
            self.interface_combo.addItem(f"Interface locale ({local_ip})", local_ip)
        current_ip = self.interface_combo.itemData(self.interface_combo.currentIndex())
        self.ip_label.setText(current_ip if current_ip else "0.0.0.0")

    def browseRootDir(self):
        directory = QFileDialog.getExistingDirectory(self, "Sélectionner le répertoire racine TFTP",
                                                     self.root_dir_edit.text() or os.path.expanduser("~"))
        if directory:
            self.root_dir_edit.setText(directory)

    def startServer(self):
        root_dir = self.root_dir_edit.text()
        if not root_dir:
            QMessageBox.warning(self, "Erreur", "Veuillez sélectionner un répertoire racine")
            return
        port = self.port_spin.value()
        interface = self.interface_combo.currentData()
        try:
            self.server = TFTPServer(interface=interface, port=port, root_dir=root_dir, timeout=5)
            self.server.signals.log_message.connect(self.onServerLog)
            self.server.signals.client_connected.connect(self.onClientConnected)
            self.server.signals.client_disconnected.connect(self.onClientDisconnected)
            self.server.signals.transfer_started.connect(self.onTransferStarted)
            self.server.signals.transfer_completed.connect(self.onTransferCompleted)
            self.server.start()
            
            self.status_label.setText("En cours d'exécution")
            self.status_label.setStyleSheet("color: green; font-weight: bold;")
            self.start_button.setEnabled(False)
            self.stop_button.setEnabled(True)
            self.port_spin.setEnabled(False)
            self.browse_button.setEnabled(False)
            self.interface_combo.setEnabled(False)
            self.addLogMessage(f"Serveur TFTP démarré sur {interface}:{port}")
        except Exception as e:
            QMessageBox.critical(self, "Erreur", f"Erreur lors du démarrage: {e}")
            self.addLogMessage(f"Erreur lors du démarrage du serveur: {e}", error=True)

    def stopServer(self):
        if self.server:
            self.server.stop()
            self.status_label.setText("Arrêté")
            self.status_label.setStyleSheet("color: red; font-weight: bold;")
            self.start_button.setEnabled(True)
            self.stop_button.setEnabled(False)
            self.port_spin.setEnabled(True)
            self.browse_button.setEnabled(True)
            self.interface_combo.setEnabled(True)
            self.addLogMessage("Serveur TFTP arrêté")

    def onInterfaceChanged(self, index):
        ip = self.interface_combo.itemData(index)
        if ip:
            self.ip_label.setText(ip)
        else:
            self.ip_label.setText("0.0.0.0")

    def onServerLog(self, level, message):
        self.addLogMessage(message, level)

    def addLogMessage(self, message, level="INFO", error=False):
        timestamp = datetime.now().strftime("[%Y-%m-%d %H:%M:%S] ")
        if error or level == "ERROR":
            fmt = "<span style='color:red;font-weight:bold;'>"
        elif level == "WARNING":
            fmt = "<span style='color:orange;'>"
        elif level == "DEBUG":
            fmt = "<span style='color:gray;'>"
        else:
            fmt = "<span>"
        self.log_text.append(fmt + timestamp + html.escape(message) + "</span>")

    def clearLog(self):
        self.log_text.clear()
        self.addLogMessage("Journal effacé.")

    def saveLog(self):
        log_file, _ = QFileDialog.getSaveFileName(self, "Enregistrer le journal",
                                                  os.path.join(os.path.expanduser("~"), "tftp_server_log.txt"),
                                                  "Fichiers texte (*.txt);;Tous les fichiers (*)")
        if log_file:
            try:
                with open(log_file, 'w', encoding='utf-8') as f:
                    f.write(self.log_text.toPlainText())
                self.addLogMessage(f"Journal enregistré dans {log_file}")
            except Exception as e:
                self.addLogMessage(f"Erreur lors de l'enregistrement du journal: {e}", error=True)

    def refreshStatus(self):
        if self.server and self.server.running:
            status = self.server.get_status()
            self.updateClientsTable(status.get('clients', {}))
            self.updateTransfersTable(status.get('transfers', {}))

    def updateClientsTable(self, clients):
        self.clients_table.setRowCount(0)
        current_time = time.time()
        for client_id, info in clients.items():
            last_seen = info.get('last_seen')
            if last_seen:
                last_ts = time.mktime(last_seen.timetuple())
                if current_time - last_ts < 300:
                    row = self.clients_table.rowCount()
                    self.clients_table.insertRow(row)
                    self.clients_table.setItem(row, 0, QTableWidgetItem(client_id))
                    activity = last_seen.strftime("%H:%M:%S\n%Y-%m-%d")
                    self.clients_table.setItem(row, 1, QTableWidgetItem(activity))
                    files = info.get('files_transferred', [])
                    self.clients_table.setItem(row, 2, QTableWidgetItem(", ".join(files)))

    def updateTransfersTable(self, transfers):
        self.transfers_table.setRowCount(0)
        for client_id, transfer in transfers.items():
            if not transfer.get('completed', False):
                row = self.transfers_table.rowCount()
                self.transfers_table.insertRow(row)
                filename = transfer.get('filename', "Inconnu")
                self.transfers_table.setItem(row, 0, QTableWidgetItem(filename))
                self.transfers_table.setItem(row, 1, QTableWidgetItem(client_id))
                progress_bar = QProgressBar()
                progress_bar.setRange(0, 100)
                total = transfer.get('file_size', 0)
                current = transfer.get('progress', 0)
                percent = min(100, int(current * 100 / total)) if total else 0
                progress_bar.setValue(percent)
                progress_bar.setFormat(f"{percent}% ({self.format_size(current)}/{self.format_size(total)})")
                progress_bar.setAlignment(Qt.AlignCenter)
                self.transfers_table.setCellWidget(row, 2, progress_bar)
                status_text = "En cours" if not transfer.get('completed', False) else "Terminé"
                status_item = QTableWidgetItem(status_text)
                if status_text == "En cours":
                    status_item.setForeground(QBrush(QColor("blue")))
                else:
                    status_item.setForeground(QBrush(QColor("green")))
                self.transfers_table.setItem(row, 3, status_item)
                typ = "Téléchargement" if transfer.get('direction', '') == 'download' else "Upload"
                self.transfers_table.setItem(row, 4, QTableWidgetItem(typ))
                remaining = transfer.get('remaining_time', -1)
                if remaining < 0:
                    remaining_text = "Calcul en cours"
                else:
                    hrs, rem = divmod(int(remaining), 3600)
                    mins, secs = divmod(rem, 60)
                    remaining_text = f"{hrs:02d}:{mins:02d}:{secs:02d}"
                self.transfers_table.setItem(row, 5, QTableWidgetItem(remaining_text))

    def format_size(self, size_bytes):
        if size_bytes < 1024:
            return f"{size_bytes} o"
        elif size_bytes < 1024 * 1024:
            return f"{size_bytes/1024:.1f} Ko"
        elif size_bytes < 1024 * 1024 * 1024:
            return f"{size_bytes/(1024*1024):.1f} Mo"
        else:
            return f"{size_bytes/(1024*1024*1024):.1f} Go"

    # Slots pour les signaux
    def onClientConnected(self, client_id, info):
        self.addLogMessage(f"Client connecté: {client_id}")
        self.refreshStatus()

    def onClientDisconnected(self, client_id):
        self.addLogMessage(f"Client déconnecté: {client_id}")
        self.refreshStatus()

    def onTransferStarted(self, client_id, transfer_info):
        self.addLogMessage(f"Démarrage du transfert: {transfer_info.get('filename', 'Inconnu')} avec {client_id}")
        self.refreshStatus()

    def onTransferCompleted(self, client_id, success):
        stat = "réussi" if success else "échoué"
        self.addLogMessage(f"Transfert {stat} pour {client_id}")
        self.refreshStatus()

    def get_tftp_server_info(self):
        """Retourne les informations de configuration du serveur TFTP"""
        return {
            'ip_address': self.ip_label.text().strip(),
            'port': int(self.port_spin.value()),
            'root_dir': self.root_dir_edit.text().strip(),
            'running': self.server.running if self.server else False
        }


