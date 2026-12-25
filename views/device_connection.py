"""Écran de connexion et d'injection, commun à SSH et à la console"""
import time

from PyQt5.QtCore import Qt
from PyQt5.QtWidgets import (
    QFileDialog, QGridLayout, QGroupBox, QHBoxLayout, QLabel, QLineEdit, QMessageBox, QProgressBar, QVBoxLayout, QWidget
)

from ui.widgets import append_log, button, text_view
from utils.theme_utils import set_state
from services.config_injection import read_config_file

CISCO_WORDS = ("interface", "router", "ip route", "line", "hostname", "enable", "configure terminal", "end", "exit", "vlan")


class DeviceConnection(QWidget):
    """Les classes filles fournissent build_form(), is_connected(), open_connection(), close_connection() et make_injector()"""
    TITLE = ""

    def __init__(self):
        super().__init__()
        self.injection_thread = None
        layout = QVBoxLayout(self)
        self.home_button = button("‹  Accueil", lambda: None, "back")
        layout.addWidget(self.home_button, 0, Qt.AlignLeft)

        group = QGroupBox(self.TITLE)
        grid = QGridLayout(group)
        self.username_line, self.password_line = QLineEdit(), QLineEdit()
        self.password_line.setEchoMode(QLineEdit.Password)
        self.build_form(grid)
        layout.addWidget(group)

        actions = QHBoxLayout()
        self.connect_button = button("Se connecter", self.open_connection, name="connectButton")
        self.inject_config_button = button("Injecter la config", self.choose_file, name="injectConfigButton")
        self.disconnect_button = button("Se déconnecter", self.close_connection, "danger")
        self.stop_injection_button = button("Arrêter l'injection", self.stop_injection, "danger")
        self.stop_injection_button.setEnabled(False)
        for widget in (self.connect_button, self.inject_config_button, self.disconnect_button, self.stop_injection_button):
            actions.addWidget(widget)
        actions.addStretch()
        self.status_label = QLabel()
        actions.addWidget(self.status_label)
        layout.addLayout(actions)

        self.progress_bar = QProgressBar()
        self.progress_bar.hide()  # Visible seulement une fois une injection lancée
        layout.addWidget(self.progress_bar)

        log_group = QGroupBox("Journal des opérations")
        self.log_text = text_view("1. Connectez-vous à l'équipement.\n2. Choisissez le fichier de configuration à injecter.\n"
                                  "3. Suivez ici chaque commande et les réponses de l'équipement.", max_lines=1000)
        self.log_text.setMinimumHeight(200)
        QVBoxLayout(log_group).addWidget(self.log_text)
        layout.addWidget(log_group, 1)
        self.set_status("Déconnecté")
        self.set_busy(False)

    def log(self, message, level="info"):
        append_log(self.log_text, f"[{time.strftime('%H:%M:%S')}] {message}", level)

    def set_status(self, text, state="idle"):
        self.status_label.setText(f"●  {text}")
        set_state(self.status_label, state)

    def set_busy(self, busy):
        """Pendant une connexion ou une injection, bloquer ce qui utiliserait la même liaison"""
        self.connect_button.setEnabled(not busy)
        for widget in (self.disconnect_button, self.inject_config_button):
            widget.setEnabled(not busy and self.is_connected())

    def choose_file(self):
        path, _ = QFileDialog.getOpenFileName(self, "Sélectionner un fichier de configuration", "",
                                              "Fichiers texte (*.txt);;Fichiers de configuration (*.cfg);;Tous les fichiers (*.*)")
        if not path:
            return
        try:
            config = read_config_file(path)
        except OSError as e:
            QMessageBox.critical(self, "Erreur de lecture", f"Impossible de lire le fichier : {e}")
            return
        self.log(f"Fichier de configuration chargé : {path}")
        self.inject_configuration(config)

    def inject_configuration(self, config):
        if not self.is_connected():
            self.set_status("Déconnecté")
            self.set_busy(False)
            QMessageBox.critical(self, "Connexion perdue", "L'équipement n'est plus connecté. Reconnectez-vous, puis relancez l'injection.")
            return
        if not any(word in config for word in CISCO_WORDS) and QMessageBox.question(
                self, "Confirmation de configuration",
                "Aucune commande Cisco typique n'a été détectée dans la configuration.\n\n"
                "Êtes-vous sûr de vouloir injecter cette configuration ?",
                QMessageBox.Yes | QMessageBox.No, QMessageBox.No) != QMessageBox.Yes:  # Échap compris
            return
        self.log("Démarrage de l'injection de configuration...")
        self.set_status("Injection en cours…")
        self.progress_bar.setValue(0)
        self.progress_bar.show()
        self.injection_thread = self.make_injector(config)
        self.injection_thread.line_injected.connect(lambda level, message: self.log(message, level))
        self.injection_thread.injection_complete.connect(self.on_injection_complete)
        self.injection_thread.progress_update.connect(self.on_progress_update)
        self.set_busy(True)
        self.stop_injection_button.setEnabled(True)
        self.injection_thread.start()

    def on_injection_complete(self, success, message):
        self.set_busy(False)
        self.stop_injection_button.setEnabled(False)
        self.set_status("Injection terminée" if success else "Injection en erreur", "ok" if success else "error")
        self.log(message, "success" if success else "error")
        if success:
            QMessageBox.information(self, "Injection terminée", message)
        else:
            QMessageBox.warning(self, "Erreur d'injection", message)

    def on_progress_update(self, current, total):
        previous, percent = self.progress_bar.value(), current * 100 // total
        self.progress_bar.setValue(percent)
        if percent // 5 > previous // 5:
            self.log(f"Progression : {current}/{total} commandes ({percent}%)")

    def stop_injection(self):
        self.log("Arrêt de l'injection en cours...")
        self.injection_thread.stop()
        # Le thread finit sa commande puis émet injection_complete, qui réactive les boutons
        self.stop_injection_button.setEnabled(False)
