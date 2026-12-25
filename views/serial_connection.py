import serial
from PyQt5.QtCore import QEventLoop, QTimer
from PyQt5.QtWidgets import QComboBox, QLabel, QLineEdit, QMessageBox

from ui.widgets import button, fill_serial_ports
from views.device_connection import DeviceConnection
from worker.config_injection import ConfigInjector

LOGIN_PROMPTS = ("username", "login", "user:", "utilisateur", "password", "mot de passe")
LOGIN_ERRORS = ("failed", "incorrect", "invalid", "error", "échec", "erreur")


class ConfigInjectionThread(ConfigInjector):
    EOL = "\r"  # « \r\n » compterait pour deux validations et ferait revenir deux prompts

    def __init__(self, serial_connection, config):
        super().__init__(config)
        self.serial_connection = serial_connection

    def read(self):
        return self.serial_connection.read(self.serial_connection.in_waiting).decode(errors="ignore")

    def write(self, text):
        self.serial_connection.write(text.encode())


class SerialConnection(DeviceConnection):
    TITLE = "Configuration de la connexion"
    serial_connection = None

    def __init__(self):
        super().__init__()
        self.refresh_ports()

    def build_form(self, grid):
        self.port_combo, self.baudrate_line = QComboBox(), QLineEdit("9600")
        for row, (label, widget) in enumerate((("Port COM :", self.port_combo), ("Baudrate :", self.baudrate_line),
                                               ("Identifiant :", self.username_line), ("Mot de passe :", self.password_line))):
            grid.addWidget(QLabel(label), row, 0)
            grid.addWidget(widget, row, 1, 1, 2 if row else 1)
        grid.addWidget(button("Rafraîchir", self.refresh_ports), 0, 2)
        grid.setColumnStretch(1, 1)

    def refresh_ports(self):
        count = fill_serial_ports(self.port_combo)
        self.log(f"{count} ports COM détectés" if count else "Aucun port COM détecté", "info" if count else "error")

    def is_connected(self):
        return bool(self.serial_connection and self.serial_connection.is_open)

    def make_injector(self, config):
        return ConfigInjectionThread(self.serial_connection, config)

    def open_connection(self):
        self.set_busy(True)
        self.set_status("Connexion…")
        try:
            self.open_port()
        except Exception as e:  # pyserial laisse passer des erreurs propres à chaque système
            self.log(f"Erreur de connexion série : {e}", "error")
        self.set_busy(False)
        connected = self.is_connected()
        self.set_status("Connecté" if connected else "Déconnecté", "ok" if connected else "idle")

    def open_port(self):
        port = self.port_combo.currentData()
        if not port:
            raise ValueError("aucun port COM sélectionné")
        if not self.baudrate_line.text().isdigit():
            raise ValueError("baudrate invalide")
        username, password = self.username_line.text(), self.password_line.text()
        self.log(f"Connexion sur le port {port} à {self.baudrate_line.text()} bauds...")
        if self.serial_connection:
            self.serial_connection.close()
        self.serial_connection = serial.Serial(port, int(self.baudrate_line.text()), timeout=0.5)
        if hasattr(self.serial_connection, "set_buffer_size"):  # Windows uniquement
            self.serial_connection.set_buffer_size(rx_size=8192, tx_size=8192)
        self.log("Connexion série réussie", "success")

        prompt = self.receive(1000, "Prompt initial")
        if username and password:
            self.authenticate(username, password)
        elif any(word in prompt for word in LOGIN_PROMPTS):
            self.serial_connection.close()
            self.refuse("L'équipement demande un identifiant et un mot de passe, mais aucun n'a été fourni.")
        else:
            self.serial_connection.write(b"\r\n")  # Fait apparaître une éventuelle demande d'identifiant
            response = self.receive(500, "Réponse au test")
            if any(word + ":" in response for word in ("username", "login", "password", "utilisateur", "mot de passe")):
                self.refuse("L'équipement demande une authentification. Reconnectez-vous avec des identifiants.")
            else:
                self.log("Aucune authentification requise détectée", "success")

    def authenticate(self, username, password):
        self.log(f"Authentification avec l'identifiant : {username}")
        self.receive(500, "Prompt")
        self.serial_connection.write((username + "\r\n").encode())
        response = self.receive(500, "Réponse après identifiant")
        if any(word in response for word in LOGIN_ERRORS):
            self.refuse("Identifiant incorrect. L'authentification a échoué.")
            return
        # Certains équipements attendent le mot de passe sans afficher de prompt
        self.serial_connection.write((password + "\r\n").encode())
        response = self.receive(1000, "Réponse après authentification")
        if any(word in response for word in LOGIN_ERRORS + ("denied", "refusé", "bad password")):
            self.refuse("Mot de passe incorrect. L'authentification a échoué.")
        elif "username" in response or "login" in response:
            self.refuse("L'équipement redemande un identifiant, ce qui indique un échec d'authentification.")
        else:
            self.log("Authentification réussie", "success")

    def receive(self, delay, label):
        """Attend sans figer l'interface, puis renvoie le texte reçu en minuscules"""
        loop = QEventLoop()
        QTimer.singleShot(delay, loop.quit)
        loop.exec_()
        text = self.serial_connection.read(self.serial_connection.in_waiting).decode(errors="ignore")
        if text.strip():
            self.log(f"{label} : {text}", "response")
        return text.lower()

    def refuse(self, reason):
        self.log(reason, "error")
        QMessageBox.critical(self, "Authentification requise", reason)

    def close_connection(self):
        self.serial_connection.close()
        self.serial_connection = None
        self.log("Déconnexion série réussie", "success")
        self.set_status("Déconnecté")
        self.set_busy(False)
