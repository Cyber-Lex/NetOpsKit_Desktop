import time

import serial
from PyQt5.QtCore import QSettings, QThread, pyqtSignal
from PyQt5.QtWidgets import (
    QCheckBox, QComboBox, QFormLayout, QGroupBox, QHBoxLayout, QMessageBox, QVBoxLayout, QWidget
)

from ui.widgets import append_log, button, field, fill_serial_ports, save_text, side_by_side, text_view

# Rôle de chaque port physique : le premier est eth0, etc.
MODELS = {
    "SN210": ("out", "in", "dmz", "unused", "unused"),
    "SN310": ("out", "in", "dmz1", "dmz2", "unused", "unused", "unused", "unused"),
    "SN510": ("out", "in", "dmz1", "dmz2", "unused", "unused"),
    "SN710": ("out", "in", "dmz1", "dmz2", "dmz3", "dmz4", "unused", "unused"),
    "SN910": ("out", "in", "dmz1", "dmz2", "dmz3", "dmz4", "dmz5", "dmz6", "dmz7", "dmz8"),
}


class SerialWorker(QThread):
    status_update = pyqtSignal(str)
    command_complete = pyqtSignal(bool)

    def __init__(self, port, commands):
        super().__init__()
        self.port = port
        self.commands = commands

    def run(self):
        try:
            with serial.Serial(self.port, 9600, timeout=1) as link:
                self.status_update.emit("Connexion série établie")
                for command in self.commands:
                    shown = "CONFIG PASSWD=********" if command.startswith("CONFIG PASSWD=") else command
                    self.status_update.emit(f"Envoi: {shown}")
                    link.write((command + "\r\n").encode())
                    time.sleep(1)
                    if link.in_waiting:
                        self.status_update.emit(f"Réponse: {link.read(link.in_waiting).decode('utf-8', errors='ignore')}")
            self.command_complete.emit(True)
        except Exception as e:
            self.status_update.emit(f"Erreur: {e}")
            self.command_complete.emit(False)


class StormshieldConfigWidget(QWidget):
    def __init__(self):
        super().__init__()
        self.settings = QSettings("NetOpsKit", "Stormshield")
        form = QWidget()
        layout = QVBoxLayout(form)
        layout.setContentsMargins(0, 0, 0, 0)

        basic = QGroupBox("Configuration de base")
        basic_form = QFormLayout(basic)
        self.model_combo = QComboBox()
        self.model_combo.addItems(MODELS)
        self.model_combo.currentTextChanged.connect(self.show_interfaces)
        basic_form.addRow("Modèle :", self.model_combo)
        self.hostname_edit = field(basic_form, "Nom du firewall :", tooltip="Nom qui sera assigné au firewall")
        self.password_edit = field(basic_form, "Mot de passe admin :", password=True, tooltip="Mot de passe administrateur")
        self.use_dhcp = QCheckBox("Utiliser DHCP pour OUT")
        basic_form.addRow("", self.use_dhcp)
        self.ip_out_edit = field(basic_form, "Adresse IP OUT :", tooltip="Format: 192.168.1.1/24")
        self.gateway_edit = field(basic_form, "Passerelle par défaut :")
        self.dns1_edit = field(basic_form, "DNS Primaire :")
        self.dns2_edit = field(basic_form, "DNS Secondaire :")
        for edit in (self.ip_out_edit, self.gateway_edit, self.dns1_edit, self.dns2_edit):
            self.use_dhcp.toggled.connect(edit.setDisabled)
        layout.addWidget(basic)

        interfaces = QGroupBox("Configuration des interfaces")
        self.interface_combo = QComboBox()
        QFormLayout(interfaces).addRow("Interface :", self.interface_combo)
        layout.addWidget(interfaces)

        link = QGroupBox("Connexion série")
        row = QHBoxLayout()
        self.com_port_combo = QComboBox()
        row.addWidget(self.com_port_combo, 1)
        row.addWidget(button("Rafraîchir", self.refresh_com_ports))
        QFormLayout(link).addRow("Port COM :", row)
        layout.addWidget(link)

        actions = QHBoxLayout()
        self.preview_btn = button("Prévisualiser", self.preview_config)
        self.execute_btn = button("Exécuter", self.execute_config, "primary")
        for widget in (self.preview_btn, self.execute_btn, button("Sauvegarder", self.save_config)):
            actions.addWidget(widget)
        actions.addStretch()
        layout.addLayout(actions)
        layout.addStretch()

        console_group = QGroupBox("Console")
        self.console = text_view("Les commandes et les réponses du firewall s'afficheront ici.")
        QVBoxLayout(console_group).addWidget(self.console)
        QVBoxLayout(self).addWidget(side_by_side(form, console_group))

        self.saved_lines = {"hostname": self.hostname_edit, "ip_out": self.ip_out_edit, "gateway": self.gateway_edit,
                            "dns1": self.dns1_edit, "dns2": self.dns2_edit}
        for key, edit in self.saved_lines.items():
            edit.setText(self.settings.value(key, ""))
        self.model_combo.setCurrentText(self.settings.value("model", ""))  # Sans effet si le modèle est inconnu
        self.use_dhcp.setChecked(self.settings.value("use_dhcp", False, type=bool))
        self.show_interfaces(self.model_combo.currentText())
        self.refresh_com_ports()

    def save_current_settings(self):
        for key, edit in self.saved_lines.items():
            self.settings.setValue(key, edit.text())
        self.settings.setValue("model", self.model_combo.currentText())
        self.settings.setValue("use_dhcp", self.use_dhcp.isChecked())

    def show_interfaces(self, model):
        self.interface_combo.clear()
        for port, role in enumerate(MODELS[model]):
            self.interface_combo.addItem(f"eth{port} ({role} - Port {port})", f"eth{port}")

    def refresh_com_ports(self):
        count = fill_serial_ports(self.com_port_combo)
        self.log(f"{count} ports COM détectés" if count else "Aucun port COM détecté")

    def log(self, text):
        append_log(self.console, text)

    def validate_inputs(self):
        required = [("Nom du firewall", self.hostname_edit), ("Mot de passe admin", self.password_edit)]
        if not self.use_dhcp.isChecked():
            required += [("Adresse IP OUT", self.ip_out_edit), ("Passerelle par défaut", self.gateway_edit)]
        missing = "\n- ".join(label for label, edit in required if not edit.text().strip())
        if missing:
            QMessageBox.warning(self, "Champs manquants", f"Veuillez remplir les champs suivants :\n- {missing}")
        return not missing

    def generate_commands(self):
        out = f"eth{MODELS[self.model_combo.currentText()].index('out')}"
        commands = [f"CONFIG HOSTNAME={self.hostname_edit.text()}", f"CONFIG PASSWD={self.password_edit.text()}"]
        if self.use_dhcp.isChecked():
            commands.append(f"CONFIG INTERFACE {out} DHCP=1")
        else:
            commands += [f"CONFIG INTERFACE {out} ADDRESS={self.ip_out_edit.text()}", f"CONFIG ROUTE GATEWAY={self.gateway_edit.text()}"]
            for name, edit in (("PRIMARY", self.dns1_edit), ("SECONDARY", self.dns2_edit)):
                if edit.text():
                    commands.append(f"CONFIG DNS {name}={edit.text()}")
        return commands + ["CONFIG ACTIVATE=1"]

    def preview_config(self):
        if self.validate_inputs():
            self.console.clear()
            self.log("\n".join(["--- Commandes qui seront exécutées ---"] + self.generate_commands()))

    def execute_config(self):
        if not self.validate_inputs():
            return
        port = self.com_port_combo.currentData()
        if not port:
            QMessageBox.warning(self, "Port COM manquant", "Veuillez sélectionner un port COM.")
            return
        if QMessageBox.question(self, "Confirmation", f"Êtes-vous sûr de vouloir exécuter la configuration sur le port {port} ?",
                                QMessageBox.Yes | QMessageBox.No) != QMessageBox.Yes:
            return
        self.console.clear()
        self.log(f"Exécution de la configuration sur le port {port}...")
        self.worker = SerialWorker(port, self.generate_commands())
        self.worker.status_update.connect(self.log)
        self.worker.command_complete.connect(self.handle_completion)
        self.set_running(True)
        self.worker.start()

    def set_running(self, running):
        self.execute_btn.setEnabled(not running)
        self.preview_btn.setEnabled(not running)

    def handle_completion(self, success):
        self.set_running(False)
        if success:
            self.log("Configuration terminée avec succès !")
            QMessageBox.information(self, "Succès", "Configuration terminée avec succès !")
        else:
            self.log("Erreur lors de la configuration !")
            QMessageBox.warning(self, "Erreur", "Erreur lors de la configuration. Veuillez vérifier la console.")

    def save_config(self):
        if self.validate_inputs():
            path = save_text(self, "\n".join(self.generate_commands()), f"{self.hostname_edit.text()}_config.txt")
            if path:
                self.log(f"Configuration sauvegardée dans {path}")
