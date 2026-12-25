import paramiko
from PyQt5.QtCore import QThread, pyqtSignal
from PyQt5.QtWidgets import QLabel, QLineEdit, QMessageBox

from views.device_connection import DeviceConnection
from worker.config_injection import ConfigInjector


class SSHConnectThread(QThread):
    """Connexion hors du thread de l'interface, qui se figeait jusqu'à 15 s"""
    connected = pyqtSignal(object)
    failed = pyqtSignal(str)

    def __init__(self, host, port, username, password):
        super().__init__()
        self.args = dict(hostname=host, port=port, username=username, password=password,
                         timeout=5, banner_timeout=5, auth_timeout=10)

    def run(self):
        client = paramiko.SSHClient()
        client.set_missing_host_key_policy(paramiko.AutoAddPolicy())
        try:
            client.connect(**self.args)
            self.connected.emit(client)
        except Exception as e:
            client.close()
            self.failed.emit(str(e))


class SSHConfigInjectionThread(ConfigInjector):
    def __init__(self, ssh_client, config):
        super().__init__(config)
        self.ssh_client = ssh_client
        self.shell = None

    def open(self):
        self.shell = self.ssh_client.invoke_shell(width=511)  # Une ligne plus large que l'écran reviendrait coupée
        self.shell.settimeout(30)

    def read(self):
        if self.shell.recv_ready():
            return self.shell.recv(65535).decode(errors="ignore")
        if self.shell.closed or self.shell.eof_received:
            raise ConnectionError("connexion SSH coupée par l'équipement")
        return ""

    def write(self, text):
        self.shell.sendall(text.encode())

    def close(self):
        if self.shell:
            self.shell.close()


class SSHConnection(DeviceConnection):
    TITLE = "Configuration de la connexion SSH"
    client = None

    def build_form(self, grid):
        self.host_line, self.port_line = QLineEdit(), QLineEdit("22")
        for i, (label, edit) in enumerate((("Adresse IP :", self.host_line), ("Port :", self.port_line),
                                           ("Identifiant :", self.username_line), ("Mot de passe :", self.password_line))):
            grid.addWidget(QLabel(label), i // 2, i % 2 * 2)
            grid.addWidget(edit, i // 2, i % 2 * 2 + 1)

    def is_connected(self):
        transport = self.client and self.client.get_transport()
        return bool(transport and transport.is_active())

    def make_injector(self, config):
        return SSHConfigInjectionThread(self.client, config)

    def open_connection(self):
        host = self.host_line.text()
        try:
            port = int(self.port_line.text())
        except ValueError:
            self.log("Erreur : Port invalide", "error")
            return
        self.log(f"Connexion SSH sur {host}:{port} avec l'identifiant '{self.username_line.text()}'...")
        self.set_busy(True)
        self.set_status(f"Connexion à {host}…")
        self.connect_thread = SSHConnectThread(host, port, self.username_line.text(), self.password_line.text())
        self.connect_thread.connected.connect(self.on_connected)
        self.connect_thread.failed.connect(self.on_failed)
        self.connect_thread.start()

    def on_connected(self, client):
        if self.client:
            self.client.close()
        self.client = client
        self.set_busy(False)
        self.set_status(f"Connecté à {self.connect_thread.args['hostname']}", "ok")
        self.log("Connexion SSH réussie", "success")

    def on_failed(self, error):
        self.set_busy(False)
        self.set_status("Session précédente conservée" if self.is_connected() else "Déconnecté")
        self.log(f"Erreur de connexion SSH : {error}", "error")
        QMessageBox.critical(self, "Erreur de connexion",
                             f"Impossible de se connecter à {self.connect_thread.args['hostname']}.\n\n{error}")

    def close_connection(self):
        self.client.close()
        self.client = None
        self.log("Déconnexion SSH réussie", "success")
        self.set_status("Déconnecté")
        self.set_busy(False)
