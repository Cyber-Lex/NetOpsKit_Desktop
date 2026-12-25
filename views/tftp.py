import os
from datetime import datetime

from PyQt5.QtCore import QTimer
from PyQt5.QtWidgets import (
    QComboBox, QFileDialog, QFormLayout, QGroupBox, QHBoxLayout, QLabel, QLineEdit, QMessageBox, QProgressBar, QSpinBox,
    QVBoxLayout, QWidget
)

from services.tftp_server import TFTPServer
from ui.widgets import add_row, append_log, button, fill_interfaces, make_table, save_text, text_view
from utils.theme_utils import set_state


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
