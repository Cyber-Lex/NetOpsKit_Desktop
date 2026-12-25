import os
import select
import socket
import struct
import sys
import threading
import time
from datetime import datetime
from typing import Any, Dict, Optional, Tuple

from PyQt5.QtCore import QObject, QTimer, pyqtSignal
from PyQt5.QtWidgets import (
    QComboBox, QFileDialog, QFormLayout, QGroupBox, QHBoxLayout, QLabel, QLineEdit, QMessageBox, QProgressBar, QSpinBox,
    QVBoxLayout, QWidget
)

from ui.widgets import add_row, append_log, button, fill_interfaces, make_table, save_text, text_view
from utils.theme_utils import set_state

# Protocole TFTP (RFC 1350, options RFC 2347)
OPCODE_RRQ, OPCODE_WRQ, OPCODE_DATA, OPCODE_ACK, OPCODE_ERROR, OPCODE_OACK = range(1, 7)
ERROR_NOT_DEFINED, ERROR_FILE_NOT_FOUND, ERROR_ACCESS_VIOLATION = range(3)
ERROR_ILLEGAL_OPERATION, ERROR_FILE_EXISTS = 4, 6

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


class TFTPServerSignals(QObject):
    log_message = pyqtSignal(str, str)  # niveau, message


class TFTPServer:
    def __init__(self, interface='0.0.0.0', port=69, root_dir='./tftp_root', timeout=5.0):
        self.interface = interface
        self.port = port
        self.root_dir = os.path.realpath(root_dir)
        self.timeout = timeout
        self.transfers: Dict[str, Dict[str, Any]] = {}
        self.uploads: Dict[str, Tuple[str, int]] = {}  # fichier en cours d'écriture -> client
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
                    self.signals.log_message.emit("error", f"Erreur de réception : {e}")
                    time.sleep(0.1)

    def stop(self):
        """Arrête le serveur TFTP ; les transferts en cours s'interrompent"""
        self.running = False
        if self.sock:
            self.sock.close()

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
                self.signals.log_message.emit("info", f"{client_id} : demande de {'lecture' if opcode == OPCODE_RRQ else 'écriture'} de {filename}")
                filepath = self.resolve_path(filename)
                if opcode == OPCODE_WRQ and self.uploads.get(filepath) == client_addr:
                    return  # Demande répétée : le transfert en cours renverra son accusé
                self.record_transfer(client_id, filename, direction, int(options.get('tsize', 0)))
                recorded = True
                if opcode == OPCODE_RRQ:
                    self.send_file(sock, client_addr, filepath, options)
                else:
                    self.receive_file(sock, client_addr, filepath, options)
                success = True
            except Exception as e:
                self.signals.log_message.emit("error", f"{client_id} : {e}")
                code = e.code if isinstance(e, TFTPError) else ERROR_NOT_DEFINED
                try:
                    sock.sendto(struct.pack('!HH', OPCODE_ERROR, code) + str(e).encode('utf-8') + b'\x00', client_addr)
                except OSError:
                    pass  # Le client est déjà parti
        if recorded:
            with self.lock:
                self.transfers[client_id]['completed'] = True
            self.signals.log_message.emit("success" if success else "error", f"Transfert {'réussi' if success else 'échoué'} pour {client_id}")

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
        with self.lock:
            if filepath in self.uploads:
                raise TFTPError(ERROR_FILE_EXISTS, "Upload already in progress")
            self.uploads[filepath] = client_addr
        try:
            f = open(partial, 'wb')  # Un reste d'un transfert coupé par la fermeture est repris à zéro
        except OSError as e:
            del self.uploads[filepath]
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
            del self.uploads[filepath]
        # shortcut: dernier ACK envoyé une seule fois, le renvoyer si des clients signalent une fausse erreur
        sock.sendto(reply, client_addr)

    def _update_transfer_progress(self, client_id: str, done: int) -> None:
        with self.lock:
            transfer = self.transfers[client_id]
            transfer['progress'] = done
            transfer['last_seen'] = time.time()
            elapsed = time.time() - transfer['start_time']
            if elapsed > 0 and done:
                transfer['remaining_time'] = max(0, transfer['file_size'] - done) * elapsed / done

    def record_transfer(self, client_id: str, filename: str, direction: str, file_size: int):
        now = time.time()
        with self.lock:
            self.transfers[client_id] = {
                'filename': filename, 'direction': direction, 'file_size': file_size, 'start_time': now, 'last_seen': now,
                'progress': 0, 'completed': False, 'remaining_time': None,
            }

    def get_transfers(self) -> Dict[str, Dict[str, Any]]:
        """Transferts récents ; oublie les clients inactifs"""
        with self.lock:
            limit = time.time() - INACTIVE_TIMEOUT
            expired = [client_id for client_id, transfer in self.transfers.items() if transfer['last_seen'] < limit]
            for client_id in expired:
                del self.transfers[client_id]
            transfers = {client_id: dict(transfer) for client_id, transfer in self.transfers.items()}
        for client_id in expired:
            self.signals.log_message.emit("info", f"Client déconnecté: {client_id}")
        return transfers


def format_size(size):
    for unit in ("o", "Ko", "Mo"):
        if size < 1024:
            return f"{size} o" if unit == "o" else f"{size:.1f} {unit}"
        size /= 1024
    return f"{size:.1f} Go"


def format_duration(seconds):
    if seconds is None:
        return "Calcul en cours"
    minutes, seconds = divmod(int(seconds), 60)
    return f"{minutes // 60:02d}:{minutes % 60:02d}:{seconds:02d}"


class TFTPServerWidget(QWidget):
    def __init__(self):
        super().__init__()
        self.server = None
        self.shown_clients = self.shown_transfers = []
        layout = QVBoxLayout(self)

        config = QGroupBox("Configuration du serveur TFTP")
        form = QFormLayout(config)
        row = QHBoxLayout()
        self.root_dir_edit = QLineEdit(os.path.abspath("tftp_root"))
        self.root_dir_edit.setReadOnly(True)
        self.browse_button = button("Parcourir...", self.browse_root)
        row.addWidget(self.root_dir_edit)
        row.addWidget(self.browse_button)
        form.addRow("Répertoire racine :", row)
        self.port_spin = QSpinBox()
        self.port_spin.setRange(1, 65535)
        self.port_spin.setValue(69)
        self.port_spin.setToolTip("Port standard TFTP: 69 (requiert admin) ou utilisez un port > 1024.")
        form.addRow("Port :", self.port_spin)
        self.interface_combo = QComboBox()
        self.interface_combo.setToolTip("Sélectionnez l'interface réseau à utiliser")
        fill_interfaces(self.interface_combo, loopback=False)
        form.addRow("Interface réseau :", self.interface_combo)
        self.status_label = QLabel()
        form.addRow("Statut :", self.status_label)
        layout.addWidget(config)

        actions = QHBoxLayout()
        self.start_button = button("Démarrer le serveur", self.start_server, "primary")
        self.stop_button = button("Arrêter le serveur", self.stop_server, "danger")
        actions.addWidget(self.start_button)
        actions.addWidget(self.stop_button)
        actions.addStretch()
        layout.addLayout(actions)

        self.clients_table = make_table(["Adresse IP", "Dernière activité", "Fichiers"], (0, 2))
        self.transfers_table = make_table(["Fichier", "Client", "Progression", "Type", "Temps restant"], (0, 2))
        self.log_text = text_view(max_lines=1000)
        for title, widget in (("Clients connectés", self.clients_table), ("Transferts actifs", self.transfers_table),
                              ("Journal du serveur TFTP", self.log_text)):
            group = QGroupBox(title)
            QVBoxLayout(group).addWidget(widget)
            layout.addWidget(group)
        actions = QHBoxLayout()
        actions.addWidget(button("Effacer le journal", self.log_text.clear))
        actions.addWidget(button("Enregistrer le journal", lambda: save_text(
            self, self.log_text.toPlainText(), os.path.join(os.path.expanduser("~"), "tftp_server_log.txt"))))
        actions.addStretch()
        layout.addLayout(actions)
        self.show_running(False)

        self.timer = QTimer(self)
        self.timer.timeout.connect(self.refresh_status)
        self.timer.start(500)

    def log(self, message, level="info"):
        append_log(self.log_text, f"[{datetime.now():%Y-%m-%d %H:%M:%S}] {message}", level)

    def browse_root(self):
        folder = QFileDialog.getExistingDirectory(self, "Sélectionner le répertoire racine TFTP", self.root_dir_edit.text())
        if folder:
            self.root_dir_edit.setText(folder)

    def start_server(self):
        interface, port = self.interface_combo.currentData(), self.port_spin.value()
        try:
            server = TFTPServer(interface, port, self.root_dir_edit.text())
            server.signals.log_message.connect(lambda level, message: self.log(message, level))
            server.start()
        except OSError as e:
            self.log(f"Erreur lors du démarrage du serveur: {e}", "error")
            QMessageBox.critical(self, "Erreur", f"Erreur lors du démarrage: {e}")
            return
        self.server = server
        self.show_running(True)
        self.log(f"Serveur TFTP démarré sur {interface}:{port}")

    def stop_server(self):
        self.server.stop()
        self.show_running(False)
        self.log("Serveur TFTP arrêté")

    def show_running(self, running):
        self.status_label.setText("En cours d'exécution" if running else "Arrêté")
        set_state(self.status_label, "ok" if running else "idle")
        self.stop_button.setEnabled(running)
        for widget in (self.start_button, self.port_spin, self.browse_button, self.interface_combo):
            widget.setEnabled(not running)

    def refresh_status(self):
        """Ne touche aux tables que si leur contenu a changé et que l'écran est visible"""
        if not self.server or not self.isVisible():
            return
        transfers = self.server.get_transfers()
        clients = [(client_id, f"{datetime.fromtimestamp(transfer['last_seen']):%H:%M:%S}", transfer['filename'])
                   for client_id, transfer in transfers.items()]
        if clients != self.shown_clients:
            self.shown_clients = clients
            self.clients_table.setRowCount(0)
            for client in clients:
                add_row(self.clients_table, client)

        active = {client_id: transfer for client_id, transfer in transfers.items() if not transfer['completed']}
        if list(active) != self.shown_transfers:
            self.shown_transfers = list(active)
            self.transfers_table.setRowCount(0)
            for client_id, transfer in active.items():
                kind = "Téléchargement" if transfer['direction'] == 'download' else "Upload"
                row = add_row(self.transfers_table, (transfer['filename'], client_id, "", kind, ""))
                self.transfers_table.setCellWidget(row, 2, QProgressBar())
        for row, transfer in enumerate(active.values()):
            done, total = transfer['progress'], transfer['file_size']
            progress = self.transfers_table.cellWidget(row, 2)
            progress.setValue(min(100, done * 100 // total) if total else 0)
            progress.setFormat(f"%p% ({format_size(done)}/{format_size(total)})")
            self.transfers_table.item(row, 4).setText(format_duration(transfer['remaining_time']))
