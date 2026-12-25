import os
import re
import time

import paramiko
from PyQt5.QtCore import QObject, QThread, pyqtSignal
from PyQt5.QtWidgets import (
    QFileDialog, QFormLayout, QGroupBox, QHBoxLayout, QLabel, QLineEdit, QMessageBox, QProgressBar, QVBoxLayout, QWidget
)

from ui.widgets import append_log, button, field, side_by_side, text_view

FLASH_LOCATIONS = ("flash:", "bootflash:", "disk0:", "usb0:", "slot0:")
USUAL_IMAGE_SIZE = 50  # Mo
VERSION_PATTERNS = (
    r"Version\s+(\S+),",  # « Version 15.2(4)M3, »
    r"Version\s+(\S+)\s+\[",  # « Version 16.6.1 [ »
    r"IOS.*Version\s+(\S+)",  # IOS XE
)


class UpdateSignals(QObject):
    update_log = pyqtSignal(str)
    progress = pyqtSignal(int)
    finished = pyqtSignal()
    error = pyqtSignal(str)
    ios_version_detected = pyqtSignal(str)


class IOSUpdateWorker(QThread):
    """Détecte la version IOS ; avec un nom d'image, la copie par TFTP puis redémarre l'équipement"""
    def __init__(self, remote_ip, username, password, enable_password, ios_filename="", tftp_server_ip=""):
        super().__init__()
        self.remote_ip = remote_ip
        self.username = username
        self.password = password
        self.enable_password = enable_password
        self.ios_filename = ios_filename
        self.tftp_server_ip = tftp_server_ip
        self.signals = UpdateSignals()
        self.ssh = None
        self.shell = None
        self.stopped = False

    def log(self, message):
        self.signals.update_log.emit(f"[{self.remote_ip}] {message}")

    def stop(self):
        self.stopped = True
        self.log("Arrêt demandé par l'utilisateur")
        if self.ssh:
            self.ssh.close()

    def run(self):
        try:
            self.update()
            self.signals.progress.emit(100)
            self.signals.finished.emit()
        except Exception as e:
            self.signals.error.emit(str(e))
        finally:
            if self.ssh:
                self.ssh.close()

    def update(self):
        self.connect_ssh()
        self.signals.progress.emit(10)
        version = self.detect_ios_version()
        self.signals.ios_version_detected.emit(version)
        flash = self.detect_flash_location()
        if not self.ios_filename:
            return
        self.signals.progress.emit(20)
        self.check_available_space(flash)
        self.signals.progress.emit(30)
        for command in ("configure terminal", "ip tftp blocksize 8192", "exit"):
            self.send(command)
        # Sans image complète, changer le boot puis redémarrer rendrait l'équipement inutilisable
        self.copy_image(flash)
        self.signals.progress.emit(85)
        try:
            self.boot_new_image(flash)
        except Exception as e:
            raise RuntimeError(f"Mise à jour non terminée : {e}. Vérifiez « boot system » sur l'équipement avant de le redémarrer.") from e
        self.log(f"Mise à jour de {version} vers {self.ios_filename} terminée. L'équipement redémarre...")

    def connect_ssh(self):
        self.log("Connexion SSH...")
        self.ssh = paramiko.SSHClient()
        self.ssh.set_missing_host_key_policy(paramiko.AutoAddPolicy())
        self.ssh.connect(self.remote_ip, username=self.username, password=self.password, timeout=10)
        self.shell = self.ssh.invoke_shell()
        self.shell.settimeout(30)
        time.sleep(2)
        if ">" in self.read_output():
            self.log("Passage en mode privilégié...")
            self.shell.send("enable\n")
            time.sleep(1)
            if "Password" in self.read_output():
                self.shell.send(f"{self.enable_password}\n")
                time.sleep(2)
                self.read_output()
        self.log("Connecté avec succès")

    def detect_ios_version(self):
        self.send("terminal length 0")  # Désactiver la pagination
        output = self.send("show version | include Version")
        for pattern in VERSION_PATTERNS:
            match = re.search(pattern, output, re.IGNORECASE)
            if match:
                self.log(f"Version IOS détectée: {match[1]}")
                return match[1]
        raise RuntimeError("Impossible de détecter la version IOS")

    def detect_flash_location(self):
        for location in FLASH_LOCATIONS:
            output = self.send(f"dir {location}", 2)
            if "No such device" not in output and "Error" not in output:
                self.log(f"Emplacement flash détecté: {location}")
                return location
        self.log("Aucun emplacement flash détecté automatiquement. Utilisation de: flash:")
        return "flash:"

    def check_available_space(self, flash):
        match = re.search(r"(\d+) bytes free", self.send(f"dir {flash}", 2))
        if not match:
            self.log("Impossible de déterminer l'espace disponible, poursuite de l'opération...")
            return
        free = int(match[1]) / 1024 / 1024
        # Simple estimation : l'image peut être plus petite, et une copie incomplète arrête tout sans risque
        warning = "" if free >= USUAL_IMAGE_SIZE else f"ATTENTION, moins que les {USUAL_IMAGE_SIZE} Mo d'une image courante : "
        self.log(f"{warning}{free:.1f} Mo disponibles sur {flash}")

    def copy_image(self, flash):
        """Copie l'image par TFTP ; lève une exception si la copie n'est pas complète"""
        self.signals.progress.emit(40)
        command = f"copy tftp://{self.tftp_server_ip}/{self.ios_filename} {flash}"
        output = self.send(command)
        for question, answer in (("Address or name of remote host", self.tftp_server_ip),
                                 ("Source filename", self.ios_filename),
                                 ("Destination filename", self.ios_filename)):
            if question in output:
                output = self.send(answer)
        if "already existing" in output.lower() and "confirm" in output.lower():
            self.log("Fichier existant détecté. Confirmation d'écrasement...")
            output = self.send("")
        self.log("Téléchargement en cours. Ce processus peut prendre plusieurs minutes...")
        self.signals.progress.emit(45)

        start = reported = time.time()
        tail = ""  # Un message peut être coupé entre deux lectures : on cherche dans la fin du flux
        while not self.stopped:
            output = output or self.read_output()
            tail = (tail + output)[-2000:]
            if "bytes copied" in tail:
                self.log("Transfert TFTP terminé avec succès")
                break
            if "Error" in tail or "failed" in tail.lower() or "timed out" in tail.lower():
                raise RuntimeError(f"Erreur durant le transfert TFTP: {tail.strip()}")
            match = re.search(r"(\d+)/(\d+) bytes", output)
            if match:
                self.signals.progress.emit(min(80, 45 + int(match[1]) * 35 // int(match[2])))
            output = ""
            time.sleep(0.5)
            if time.time() - reported > 60:
                reported = time.time()
                self.log(f"Transfert en cours depuis {int((reported - start) / 60)} minutes...")
            if time.time() - start > 1800:
                raise RuntimeError("Le transfert TFTP a pris trop de temps (30 minutes)")
        if self.stopped:
            raise RuntimeError("Mise à jour interrompue. La configuration de démarrage n'a pas été modifiée.")

    def boot_new_image(self, flash):
        for command in ("configure terminal", "no boot system", f"boot system {flash}/{self.ios_filename}", "exit"):
            self.send(command)
        self.send("write memory", 3)
        self.signals.progress.emit(95)
        output = self.send("reload", 2).lower()
        if "save" in output and "system configuration has been modified" in output:
            output = self.send("n", 3).lower()
        if "proceed with reload" in output or "[confirm]" in output:
            self.log("Confirmation du redémarrage...")
            output = self.send("").lower()
            if "[confirm]" in output or "y/n" in output:
                self.send("")

    def send(self, command, delay=1):
        """Envoie une commande et renvoie la réponse ; lève une exception si la connexion est perdue"""
        if self.stopped:
            raise ConnectionError("arrêt demandé")
        try:
            self.shell.send(command + "\n")
            time.sleep(delay)
            output = self.read_output()
        except Exception as e:
            raise ConnectionError(f"commande « {command} » non envoyée : {e}") from e
        self.log(f"Commande: {command}\n{output}".rstrip())
        return output

    def read_output(self):
        output = ""
        while self.shell.recv_ready():
            output += self.shell.recv(4096).decode("utf-8", errors="ignore")
            time.sleep(0.1)
        return output


class UpdateTab(QWidget):
    def __init__(self):
        super().__init__()
        self.worker = None
        self.version = None
        form = QWidget()
        layout = QVBoxLayout(form)
        layout.setContentsMargins(0, 0, 0, 0)
        connection = QGroupBox("Paramètres de connexion")
        connection_form = QFormLayout(connection)
        self.ip_input = field(connection_form, "Adresse IP de l'équipement :")
        self.username_input = field(connection_form, "Nom d'utilisateur :")
        self.password_input = field(connection_form, "Mot de passe :", password=True)
        self.enable_input = field(connection_form, "Mot de passe enable :", password=True)
        layout.addWidget(connection)
        tftp = QGroupBox("Paramètres TFTP")
        tftp_form = QFormLayout(tftp)
        self.tftp_input = field(tftp_form, "Adresse IP du serveur TFTP :")
        row = QHBoxLayout()
        self.image_input = QLineEdit()
        row.addWidget(self.image_input)
        row.addWidget(button("Parcourir", self.browse_image))
        tftp_form.addRow("Fichier IOS :", row)
        layout.addWidget(tftp)
        self.ip_input.setText("192.168.1.1")
        self.username_input.setText("admin")
        self.tftp_input.setText("192.168.1.100")
        self.version_label = QLabel("Version IOS actuelle : non détectée")
        self.version_label.setProperty("role", "heading")
        layout.addWidget(self.version_label)
        self.progress_bar = QProgressBar()
        self.progress_bar.setValue(0)
        layout.addWidget(self.progress_bar)
        actions = QHBoxLayout()
        self.connect_button = button("Se connecter", self.connect_to_device, name="connectButton")
        self.update_button = button("Procéder à la mise à jour", self.start_update, "primary")
        self.stop_button = button("Arrêter", self.stop_process, "danger")
        for widget in (self.connect_button, self.update_button, self.stop_button):
            actions.addWidget(widget)
        actions.addStretch()
        layout.addLayout(actions)
        layout.addStretch()
        log_group = QGroupBox("Journal d'opérations")
        self.log_text = text_view("1. Connectez-vous à l'équipement pour vérifier sa version IOS.\n"
                                  "2. Indiquez le serveur TFTP et la nouvelle image IOS.\n"
                                  "3. Cliquez sur « Procéder à la mise à jour ».", max_lines=5000)
        QVBoxLayout(log_group).addWidget(self.log_text)
        QVBoxLayout(self).addWidget(side_by_side(form, log_group))
        self.set_busy(False)

    def log(self, message, level="info"):
        append_log(self.log_text, message, level)

    def set_busy(self, busy):
        self.connect_button.setEnabled(not busy)
        self.update_button.setEnabled(not busy and self.version is not None)
        self.stop_button.setEnabled(busy)

    def browse_image(self):
        path, _ = QFileDialog.getOpenFileName(self, "Sélectionner le fichier IOS", "", "Fichiers IOS (*.bin *.image);;Tous les fichiers (*)")
        if path:
            self.image_input.setText(os.path.basename(path))

    def run_worker(self, title, on_finished, *image):
        password = self.password_input.text()
        self.worker = IOSUpdateWorker(self.ip_input.text(), self.username_input.text(), password, self.enable_input.text() or password, *image)
        self.worker.signals.update_log.connect(self.log)
        self.worker.signals.progress.connect(self.progress_bar.setValue)
        self.worker.signals.finished.connect(on_finished)
        self.worker.signals.error.connect(self.on_error)
        self.worker.signals.ios_version_detected.connect(self.show_version)
        self.progress_bar.setValue(0)
        self.log(f"--- {title} ---")
        self.set_busy(True)
        self.worker.start()

    def connect_to_device(self):
        if not self.ip_input.text() or not self.username_input.text() or not self.password_input.text():
            QMessageBox.warning(self, "Champs manquants", "Veuillez remplir tous les champs de connexion.")
            return
        self.run_worker("CONNEXION À L'ÉQUIPEMENT", self.on_connected)

    def show_version(self, version):
        self.version = version
        self.version_label.setText(f"Version IOS actuelle : {version}")

    def on_connected(self):
        self.set_busy(False)
        self.log("Connexion réussie. Indiquez le serveur TFTP et la nouvelle image, puis lancez la mise à jour.", "success")

    def start_update(self):
        ip, server, image = self.ip_input.text(), self.tftp_input.text(), self.image_input.text()
        if not server or not image:
            QMessageBox.warning(self, "Champs manquants", "Veuillez remplir l'adresse du serveur TFTP et le nom du fichier IOS.")
            return
        for title, question in (
            ("Confirmation de mise à jour", f"Voulez-vous procéder à la mise à jour de l'équipement {ip} ?\n\n"
                                            f"Version actuelle : {self.version}\nNouvelle version : {image}"),
            ("Serveur TFTP", f"Veuillez activer votre serveur TFTP à l'adresse {server} et assurez-vous que le fichier {image} "
                             "est accessible.\n\nÊtes-vous prêt à continuer ?"),
        ):
            if QMessageBox.question(self, title, question, QMessageBox.Yes | QMessageBox.No) != QMessageBox.Yes:
                return
        self.run_worker("DÉMARRAGE DE LA MISE À JOUR", self.on_updated, image, server)

    def stop_process(self):
        self.stop_button.setEnabled(False)
        self.worker.stop()

    def on_updated(self):
        self.version = None  # L'équipement redémarre : se reconnecter avant toute autre mise à jour
        self.set_busy(False)
        message = (f"La mise à jour de l'équipement {self.ip_input.text()} est terminée. Il redémarre avec {self.image_input.text()} : "
                   "patientez quelques minutes avant de vous reconnecter.")
        self.log(message, "success")
        QMessageBox.information(self, "Mise à jour terminée", message)

    def on_error(self, message):
        self.set_busy(False)
        self.log(f"ERREUR: {message}", "error")
        QMessageBox.critical(self, "Erreur", message)
