import time
import paramiko
from PyQt5.QtWidgets import (
    QWidget, QVBoxLayout, QLineEdit, QPushButton, QTextEdit, QMessageBox, QHBoxLayout, QProgressBar, 
    QLabel, QGroupBox, QGridLayout, QFileDialog
)
from PyQt5.QtCore import Qt, QThread, pyqtSignal

from utils.theme_utils import append_log, set_state
from worker.config_injection import ConfigInjector, read_config_file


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


class SSHConnection(QWidget):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.client = None
        self.injection_thread = None
        self.connect_thread = None
        self.parent = parent
        self.setWindowTitle("Injecteur de Configuration SSH")
        
        # Main layout for the entire widget
        self.main_layout = QVBoxLayout(self)
        
        # Create the back button at the top
        # Pour éviter la duplication, on s'assure que cette propriété est publique
        # et qu'elle est accessible par HomePage
        self.backToHomeButton = QPushButton("‹  Accueil")
        self.backToHomeButton.setObjectName("backToHomeFromSSHButton")  
        self.backToHomeButton.setProperty("kind", "back")
        self.main_layout.addWidget(self.backToHomeButton, 0, Qt.AlignLeft)
        
        # Connect back button to parent's show_home method if available
        # IMPORTANT: HomePage va prendre le contrôle de ce bouton, donc on ne connecte rien ici
        # pour éviter les connexions en double
        
        # Create a container for the SSH widget content
        self.ssh_widget = QWidget()
        self.main_layout.addWidget(self.ssh_widget)
        
        # Initialize the UI
        self.initUI()

    def initUI(self):
        main_layout = QVBoxLayout(self.ssh_widget)
        
        # Partie supérieure - Configuration
        config_group = QGroupBox("Configuration de la connexion SSH")
        config_layout = QGridLayout()
        
        # Ligne 1 - Host et port
        host_label = QLabel("Adresse IP :")
        self.host_line = QLineEdit()
        self.host_line.setObjectName("hostField")
        
        port_label = QLabel("Port :")
        self.port_line = QLineEdit()
        self.port_line.setObjectName("portField")
        self.port_line.setText("22")
        
        config_layout.addWidget(host_label, 0, 0)
        config_layout.addWidget(self.host_line, 0, 1)
        config_layout.addWidget(port_label, 0, 2)
        config_layout.addWidget(self.port_line, 0, 3)
        
        # Ligne 2 - Identifiants
        username_label = QLabel("Identifiant :")
        self.username_line = QLineEdit()
        self.username_line.setObjectName("usernameField")
        
        password_label = QLabel("Mot de passe :")
        self.password_line = QLineEdit()
        self.password_line.setObjectName("passwordField")
        self.password_line.setEchoMode(QLineEdit.Password)
        
        config_layout.addWidget(username_label, 1, 0)
        config_layout.addWidget(self.username_line, 1, 1)
        config_layout.addWidget(password_label, 1, 2)
        config_layout.addWidget(self.password_line, 1, 3)
        
        config_group.setLayout(config_layout)
        main_layout.addWidget(config_group)
        
        # Boutons d'action - IMPORTANT: s'assurer que ces objets soient accessibles
        # tout en restant uniques dans l'interface
        action_layout = QHBoxLayout()
        
        self.connect_button = QPushButton("Se connecter")
        self.connect_button.setObjectName("connectButton")
        self.connect_button.clicked.connect(self.ssh_connect)
        
        self.disconnect_button = QPushButton("Se déconnecter")
        self.disconnect_button.setObjectName("disconnectButton")
        self.disconnect_button.clicked.connect(self.disconnect)
        
        self.stop_injection_button = QPushButton("Arrêter l'injection")
        self.stop_injection_button.setObjectName("stopInjectionButton")
        self.stop_injection_button.clicked.connect(self.stop_injection)
        self.stop_injection_button.setEnabled(False)
        
        # Mettre tous les boutons de la même taille
        action_layout.addWidget(self.connect_button)
        action_layout.addWidget(self.disconnect_button)
        action_layout.addWidget(self.stop_injection_button)
        
        main_layout.addLayout(action_layout)
        
        # Barre de progression
        self.progress_row = QWidget()  # Visible seulement une fois une injection lancée
        self.progress_row.hide()
        progress_layout = QHBoxLayout(self.progress_row)
        progress_layout.setContentsMargins(0, 0, 0, 0)
        progress_label = QLabel("Progression :")
        self.progress_bar = QProgressBar()
        self.progress_bar.setMinimum(0)
        self.progress_bar.setMaximum(100)
        self.progress_bar.setValue(0)
        
        progress_layout.addWidget(progress_label)
        progress_layout.addWidget(self.progress_bar)
        
        main_layout.addWidget(self.progress_row)
        
        # Zone de logs
        log_group = QGroupBox("Journal des opérations")
        log_layout = QVBoxLayout()
        
        self.log_text = QTextEdit()
        self.log_text.setReadOnly(True)
        self.log_text.setObjectName("logArea")
        self.log_text.setMinimumHeight(200)
        self.log_text.setPlaceholderText("1. Connectez-vous à l'équipement.\n2. Choisissez le fichier de configuration à injecter.\n3. Suivez ici chaque commande et les réponses de l'équipement.")
        
        log_layout.addWidget(self.log_text)
        log_group.setLayout(log_layout)
        
        main_layout.addWidget(log_group)
        
        # Le bouton d'injection de config doit être accessible par HomePage
        # Assurez-vous qu'il n'est créé qu'une seule fois
        self.inject_config_button = QPushButton("Injecter la config")
        self.inject_config_button.setObjectName("injectConfigButton")
        self.inject_config_button.clicked.connect(self.open_file_dialog)
        action_layout.insertWidget(1, self.inject_config_button)
        action_layout.addStretch()
        
        # Status label aussi accessible par HomePage
        self.status_label = QLabel()
        action_layout.addWidget(self.status_label)
        self.set_status("Déconnecté")
        self.set_connecting(False)
        self.status_label.setObjectName("sshStatusLabel")
        

    def log(self, message, msg_type="info"):
        """Ajoute un message au journal"""
        append_log(self.log_text, f"[{time.strftime('%H:%M:%S')}] {message}", msg_type)

    def ssh_connect(self):
        host = self.host_line.text()
        try:
            port = int(self.port_line.text())
        except ValueError:
            self.log("Erreur : Port invalide", "error")
            return
            
        username = self.username_line.text()
        password = self.password_line.text()
        
        self.log(f"Connexion SSH sur {host}:{port} avec l'identifiant '{username}'...")
        
        self.set_connecting(True)
        self.set_status(f"Connexion à {host}…")
        self.connect_thread = SSHConnectThread(host, port, username, password)
        self.connect_thread.connected.connect(self.on_ssh_connected)
        self.connect_thread.failed.connect(self.on_ssh_failed)
        self.connect_thread.start()

    def set_status(self, text, state="idle"):
        self.status_label.setText(f"●  {text}")
        set_state(self.status_label, state)

    def set_connecting(self, connecting):
        """Pendant une connexion, une injection sur l'ancienne session serait coupée au milieu"""
        self.connect_button.setEnabled(not connecting)
        for button in (self.disconnect_button, self.inject_config_button):
            button.setEnabled(not connecting and self.client is not None)

    def on_ssh_connected(self, client):
        if self.client:
            self.client.close()
        self.client = client
        self.set_connecting(False)
        self.set_status(f"Connecté à {self.connect_thread.args['hostname']}", "ok")
        self.log("Connexion SSH réussie", "success")

    def on_ssh_failed(self, error):
        self.set_connecting(False)
        self.set_status("Session précédente conservée" if self.client else "Déconnecté")
        self.log(f"Erreur de connexion SSH : {error}", "error")
        QMessageBox.critical(self, "Erreur de connexion",
                             f"Impossible de se connecter à {self.connect_thread.args['hostname']}.\n\n{error}")

    def disconnect(self):
        if self.injection_thread and self.injection_thread.isRunning():
            self.stop_injection()
            
        if self.client:
            try:
                self.client.close()
                self.log("Déconnexion SSH réussie", "success")
                self.client = None
                self.set_status("Déconnecté")
                self.set_connecting(False)
            except Exception as e:
                self.log(f"Erreur lors de la déconnexion SSH : {str(e)}", "error")
        else:
            self.log("Aucune connexion SSH active", "error")

    def inject_configuration(self, config):
        if not self.client:
            QMessageBox.critical(self, "Erreur", "Veuillez d'abord vous connecter.")
            return
            
        # Vérifier si une injection est déjà en cours
        if self.injection_thread and self.injection_thread.isRunning():
            QMessageBox.warning(self, "Injection en cours", "Une injection est déjà en cours. Veuillez attendre qu'elle se termine.")
            return
        
        # Vérification et prétraitement des commandes Cisco
        try:
            # Vérifier si le contenu ressemble à une configuration Cisco
            lines = config.splitlines()
            cisco_commands = ["interface", "router", "ip route", "line", "hostname", 
                             "enable", "configure terminal", "end", "exit", "vlan"]
            
            # Vérifier si des commandes Cisco sont présentes
            has_cisco_commands = any(any(cmd in line for cmd in cisco_commands) for line in lines if line.strip())
            
            if not has_cisco_commands:
                # Si aucune commande Cisco n'est détectée, demander confirmation
                reply = QMessageBox.question(
                    self, "Confirmation de configuration",
                    "Aucune commande Cisco typique n'a été détectée dans la configuration.\n\n"
                    "Êtes-vous sûr de vouloir injecter cette configuration?",
                    QMessageBox.Yes | QMessageBox.No, QMessageBox.No
                )
                if reply != QMessageBox.Yes:  # Échap compris
                    return
            
        except Exception as e:
            self.log(f"Erreur lors de l'analyse de la configuration: {str(e)}", "error")
            # On continue quand même, ce n'est qu'une vérification préventive
            
        self.log("Démarrage de l'injection de configuration Cisco...", "info")
        
        # Réinitialiser la barre de progression
        self.progress_bar.setValue(0)
        self.progress_row.show()
        
        try:
            # Vérifier si la connexion SSH est toujours active
            transport = self.client.get_transport()
            if transport is None or not transport.is_active():
                self.client = None
                self.set_status("Déconnecté")
                self.set_connecting(False)
                QMessageBox.critical(self, "Connexion perdue", "La connexion SSH a été perdue. Reconnectez-vous, puis relancez l'injection.")
                return
            
            # Créer et configurer le thread d'injection
            self.injection_thread = SSHConfigInjectionThread(self.client, config)
            self.injection_thread.line_injected.connect(self.on_line_injected)
            self.injection_thread.injection_complete.connect(self.on_injection_complete)
            self.injection_thread.progress_update.connect(self.on_progress_update)
            
            # Désactiver les boutons pendant l'injection
            self.set_connecting(True)
            self.stop_injection_button.setEnabled(True)
            
            # Démarrer le thread
            self.injection_thread.start()
            
        except Exception as e:
            self.log(f"Erreur lors de la préparation de l'injection: {str(e)}", "error")
            QMessageBox.critical(self, "Erreur d'injection", f"Erreur lors de la préparation de l'injection: {str(e)}")
            self.progress_bar.setValue(0)
            self.set_connecting(False)

    def on_line_injected(self, msg_type, message):
        # Limiter le nombre de messages dans la fenêtre de log pour éviter de ralentir l'UI
        if self.log_text.document().lineCount() > 1000:
            cursor = self.log_text.textCursor()
            cursor.movePosition(cursor.Start)
            cursor.movePosition(cursor.Down, cursor.KeepAnchor, 100)  # Supprimer les 100 premières lignes
            cursor.removeSelectedText()
            
        self.log(message, msg_type)
        
    def on_injection_complete(self, success, message):
        # Réactiver les boutons
        self.set_connecting(False)
        self.stop_injection_button.setEnabled(False)
        
        # Ajouter le message final
        if success:
            self.log(message, "success")
            QMessageBox.information(self, "Injection terminée", message)
        else:
            self.log(message, "error")
            QMessageBox.warning(self, "Erreur d'injection", message)

    def on_progress_update(self, current, total):
        # Mettre à jour la barre de progression
        previous, progress_pct = self.progress_bar.value(), current * 100 // total
        self.progress_bar.setValue(progress_pct)
        
        # Afficher la progression de manière optimisée (seulement tous les 5%)
        if progress_pct // 5 > previous // 5:  # Afficher tous les ~5% ou à la fin
            self.log(f"Progression: {current}/{total} commandes ({progress_pct}%)", "info")

    def stop_injection(self):
        if self.injection_thread and self.injection_thread.isRunning():
            self.log("Arrêt de l'injection en cours...", "info")
            self.injection_thread.stop()
            # Le thread finit sa commande puis émet injection_complete, qui réactive les boutons
            self.stop_injection_button.setEnabled(False)

    def open_file_dialog(self):
        """Open file dialog to select configuration file and inject it"""
        file_name, _ = QFileDialog.getOpenFileName(
            self, 
            "Sélectionner un fichier de configuration", 
            "", 
            "Fichiers texte (*.txt);;Fichiers de configuration (*.cfg);;Tous les fichiers (*.*)"
        )
        
        if file_name:
            try:
                config = read_config_file(file_name)
                # Inject the configuration
                self.inject_configuration(config)  # Le résultat est annoncé par on_injection_complete
            except Exception as e:
                QMessageBox.warning(self, "Erreur", f"Erreur lors de l'injection : {e}")

    def getBackButton(self):
        """Returns the back button if it exists"""
        if hasattr(self, 'backToHomeButton'):
            return self.backToHomeButton
        return None

    # Modifier cette méthode pour s'assurer qu'elle remplace bien l'ancienne connexion
    def set_home_callback(self, callback):
        """Set the callback for the back button"""
        if hasattr(self, 'backToHomeButton'):
            try:
                # Tentative de déconnexion sécurisée
                self.backToHomeButton.clicked.disconnect()
            except (TypeError, RuntimeError):
                # Pas de connexions existantes ou autre erreur de déconnexion
                pass
            # Ajouter la nouvelle connexion
            self.backToHomeButton.clicked.connect(callback)