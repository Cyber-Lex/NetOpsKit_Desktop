import os

from PyQt5.QtWidgets import (
    QFileDialog, QFormLayout, QGroupBox, QHBoxLayout, QLabel, QLineEdit, QMessageBox, QProgressBar, QVBoxLayout, QWidget
)

from services.ios_update import IOSUpdateWorker
from ui.widgets import append_log, button, field, side_by_side, text_view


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
