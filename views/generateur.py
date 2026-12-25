import json
import os
import re
import threading
import time
from dataclasses import asdict, dataclass
from datetime import datetime, timedelta
from typing import List, Optional

import keyring
import paramiko
from PyQt5.QtCore import QObject, QRunnable, Qt, QThreadPool, pyqtSignal
from PyQt5.QtGui import QColor
from PyQt5.QtWidgets import (
    QCheckBox, QComboBox, QDialog, QDialogButtonBox, QFileDialog, QFormLayout, QGroupBox, QHBoxLayout, QLabel, QLineEdit,
    QMessageBox, QProgressBar, QTabWidget, QVBoxLayout, QWidget
)

from ui.widgets import add_row, append_log, button, field, make_table, save_text, text_view
from utils.theme_utils import set_state

KEYRING_SERVICE = "NetOpsKit"
FORM_WIDTH = 780  # Au-delà, les champs s'éloignent trop de leur libellé
DATE_FORMAT = "%Y-%m-%d %H:%M:%S"
# Type de planification -> affichage, durée d'une unité
FREQUENCIES = {
    "minutes": ("Toutes les {} minute(s)", timedelta(minutes=1)),
    "hourly": ("Toutes les {} heure(s)", timedelta(hours=1)),
    "daily": ("Tous les {} jour(s)", timedelta(days=1)),
    "weekly": ("Toutes les {} semaine(s)", timedelta(weeks=1)),
    "monthly": ("Tous les {} mois", timedelta(days=30)),
}
SCP_CONFIG = """
conf t
ip scp server enable
aaa new-model
aaa authentication login default local
aaa authorization exec default local
aaa authentication attempts login 3
"""


def parse_run_date(text):
    """Date saisie ou enregistrée ; lève ValueError si elle est invalide"""
    return datetime.strptime(text, DATE_FORMAT)


def split_ips(text):
    return [ip.strip() for ip in text.split(",") if ip.strip()]


@dataclass
class ScheduledTask:
    """Sauvegarde planifiée"""
    task_id: str
    task_type: str
    device_ips: List[str]
    schedule_type: str
    interval: int
    local_folder: str = ""
    username: str = ""
    password: str = ""
    enabled: bool = True
    last_run: Optional[str] = None
    next_run: Optional[str] = None


class ScheduleManager:
    def __init__(self, on_log, file_path=None):
        self.on_log = on_log
        self.file_path = file_path  # Sans fichier, les tâches ne durent que le temps de la session
        self.lock = threading.Lock()
        self.tasks = {}
        self.load()

    def add_task(self, task):
        self.tasks[task.task_id] = task
        self.save()
        if self.file_path:
            try:
                keyring.set_password(KEYRING_SERVICE, task.task_id, task.password)
            except Exception as e:  # Chaque système a ses propres erreurs
                self.on_log(f"[{task.task_id}] Mot de passe non conservé après la fermeture : {e}")

    def remove_task(self, task_id):
        del self.tasks[task_id]
        self.save()
        if self.file_path:
            try:
                keyring.delete_password(KEYRING_SERVICE, task_id)
            except Exception:
                pass  # Jamais enregistré, ou déjà retiré à la main

    def get_all_tasks(self):
        return list(self.tasks.values())

    def update_last_run(self, task):
        now = datetime.now()
        task.last_run = now.strftime(DATE_FORMAT)
        task.next_run = (now + task.interval * FREQUENCIES[task.schedule_type][1]).strftime(DATE_FORMAT)
        self.save()

    def load(self):
        """Recharge les tâches ; sans son mot de passe, une tâche est désactivée"""
        if not self.file_path or not os.path.exists(self.file_path):
            return
        try:
            with open(self.file_path, encoding="utf-8") as f:
                tasks = [ScheduledTask(**data) for data in json.load(f)]
            for task in tasks:
                parse_run_date(task.next_run)
                FREQUENCIES[task.schedule_type]
        except (OSError, ValueError, TypeError, KeyError) as e:
            self.on_log(f"Tâches planifiées illisibles, fichier gardé sous le nom {self.file_path}.illisible : {e}")
            try:
                os.replace(self.file_path, self.file_path + ".illisible")
            except OSError:
                self.file_path = None  # Ne pas l'écraser à la prochaine sauvegarde
            return
        for task in tasks:
            try:
                task.password = keyring.get_password(KEYRING_SERVICE, task.task_id) or ""
            except Exception:
                task.password = ""
            if not task.password and task.enabled:
                task.enabled = False
                self.on_log(f"[{task.task_id}] Tâche désactivée : mot de passe introuvable, modifiez la tâche pour le ressaisir")
            self.tasks[task.task_id] = task

    def save(self):
        if not self.file_path:
            return
        # Appelée par l'interface et par le planificateur
        with self.lock:
            tasks = [asdict(task) for task in self.get_all_tasks()]
            for task in tasks:
                del task["password"]  # Confié au coffre-fort du système
            try:
                with open(self.file_path + ".tmp", "w", encoding="utf-8") as f:
                    json.dump(tasks, f, ensure_ascii=False, indent=2)
                os.replace(self.file_path + ".tmp", self.file_path)
            except OSError as e:
                self.on_log(f"Tâches planifiées non enregistrées : {e}")

    def start_scheduler(self):
        def loop():
            while True:
                self.run_due_tasks()
                time.sleep(1)
        threading.Thread(target=loop, daemon=True).start()

    def run_due_tasks(self):
        """Exécute les tâches actives dont la date prévue est passée"""
        for task in self.get_all_tasks():
            if task.enabled and parse_run_date(task.next_run) <= datetime.now():
                self.update_last_run(task)
                for ip in task.device_ips:
                    worker = BackupWorker(ip, task.username, task.password, task.local_folder)
                    worker.signals.update_log.connect(self.on_log)
                    worker.run()  # Synchrone : on est déjà dans le thread du planificateur


class WorkerSignals(QObject):
    finished = pyqtSignal(str)
    update_log = pyqtSignal(str)
    progress_update = pyqtSignal(str, str, int)  # IP, message, pourcentage


class SSHWorker(QRunnable):
    """Ouvre une session SSH et y exécute work(), qui renvoie le message de réussite"""
    def __init__(self, remote_ip, username, password):
        super().__init__()
        self.remote_ip = remote_ip
        self.username = username
        self.password = password
        self.signals = WorkerSignals()

    def log(self, message):
        self.signals.update_log.emit(f"[{self.remote_ip}] {message}")

    def receive(self, channel, label="Réponse reçue"):
        if not channel.recv_ready():
            return ""
        output = channel.recv(9999).decode("utf-8", errors="ignore")
        self.log(f"{label}:\n{output}")
        return output

    def send(self, channel, command, delay):
        self.log(f"Envoi de la commande: {command.strip()}")
        channel.send(command)
        time.sleep(delay)
        return self.receive(channel)

    def run(self):
        ssh = paramiko.SSHClient()
        try:
            ssh.set_missing_host_key_policy(paramiko.AutoAddPolicy())
            self.log("Tentative de connexion...")
            ssh.connect(self.remote_ip, username=self.username, password=self.password, timeout=10)
            self.log("Connecté")
            channel = ssh.invoke_shell()
            time.sleep(1)
            self.receive(channel, "État initial")
            message = self.work(channel)
        except Exception as e:
            self.log(f"Erreur : {e}")
            message = f"Erreur pour {self.remote_ip} : {e}"
        finally:
            ssh.close()
        self.signals.finished.emit(message)


class ResetWorker(SSHWorker):
    def __init__(self, remote_ip, username, password, device_type):
        super().__init__(remote_ip, username, password)
        self.device_type = device_type  # « Routeur », « Switch » ou « Stormshield »

    def work(self, channel):
        if self.device_type == "Stormshield":
            self.reset_stormshield(channel)
        else:
            self.reset_cisco(channel)
        return f"Réinitialisation réussie pour {self.remote_ip}"

    def confirm_reload(self, channel, output):
        if "proceed with reload" not in output.lower() and "[confirm]" not in output:
            return False
        self.log("Confirmation du redémarrage...")
        channel.send("\n")
        time.sleep(1)
        return True

    def reset_cisco(self, channel):
        router = self.device_type == "Routeur"
        if not router:
            output = self.send(channel, "delete vlan.dat\n", 2)
            if "delete filename" in output.lower() or "[vlan.dat]?" in output:
                output = self.send(channel, "\n", 3)
            if "delete flash:" in output.lower() or "[confirm]" in output:
                self.send(channel, "\n", 5)
        self.log("Suppression de la configuration de démarrage...")
        output = self.send(channel, "erase startup-config\n", 2)
        if "confirm" in output.lower():
            self.send(channel, "y\n" if router and "[confirm]" not in output else "\n", 5)
        self.log("Lancement du redémarrage...")
        output = self.send(channel, "reload\n", 2)
        if "save" in output.lower() or "system configuration has been modified" in output.lower():
            output = self.send(channel, "n\n", 3)
        confirmed = self.confirm_reload(channel, output)
        if router:  # La demande de confirmation peut arriver en retard
            time.sleep(2)
            confirmed = self.confirm_reload(channel, self.receive(channel)) or confirmed
        if not confirmed:
            raise RuntimeError("l'équipement n'a pas demandé la confirmation du redémarrage, vérifiez son état")
        self.log("Redémarrage en cours...")

    def reset_stormshield(self, channel):
        for command, timeout, task in (("cleanfw -c -s -l\n", 180, "Nettoyage du firewall"),
                                       ("defaultconfig -L -r -f -p -c\n", 300, "Restauration de la configuration")):
            self.signals.progress_update.emit(self.remote_ip, task, 0)
            output = self.send_and_wait(channel, command, timeout, task).lower()
            if "confirm" in output or "[y/n]" in output:
                self.send_and_wait(channel, "y\n", timeout, f"Confirmation : {task.lower()}")
        self.signals.progress_update.emit(self.remote_ip, "Finalisation de la restauration", 95)
        time.sleep(12)
        self.log("Restauration terminée avec succès !")
        self.signals.progress_update.emit(self.remote_ip, "Restauration terminée", 100)

    def send_and_wait(self, channel, command, timeout, task):
        """Envoie une commande longue et attend un prompt, une question ou un mot de fin"""
        self.log(f"Envoi de la commande: {command.strip()}")
        channel.send(command)
        output = ""
        start = reported = time.time()
        while time.time() - start < timeout:
            time.sleep(0.5)
            output += self.receive(channel)
            if any(word in output.lower() for word in ("#", ">", "confirm", "[y/n]", "done", "completed", "finished")):
                self.signals.progress_update.emit(self.remote_ip, f"{task} terminé", 100)
                return output
            if time.time() - reported >= 2:
                reported = time.time()
                self.signals.progress_update.emit(self.remote_ip, f"{task} en cours...", min(int((reported - start) / timeout * 100), 99))
        self.log(f"Délai d'attente dépassé pour la commande: {command.strip()}")
        return output


class BackupWorker(SSHWorker):
    def __init__(self, remote_ip, username, password, local_folder):
        super().__init__(remote_ip, username, password)
        self.local_folder = local_folder

    def read_running_config(self, channel, timeout=30):
        """Lit « show running-config » jusqu'au prompt : une lecture unique tronque les grosses configs"""
        channel.send("show running-config\n")
        output = ""
        deadline = time.time() + timeout
        while time.time() < deadline:
            if channel.recv_ready():
                output += channel.recv(65535).decode("utf-8", errors="ignore")
                deadline = time.time() + timeout  # Tant que des données arrivent, on continue
            # « end » (« : end » sur ASA) puis le prompt terminent une running-config
            elif re.search(r"^(?:: )?end\s+\S+[>#]\s*$", output, re.MULTILINE):
                return output
            # NX-OS n'écrit pas « end » : prompt revenu, puis plus rien pendant 5 s
            elif time.time() > deadline - timeout + 5 and re.search(r"\n\S+[>#]\s*$", output):
                if re.search(r"show running-config\s+%", output):
                    raise RuntimeError("commande refusée par l'équipement, sauvegarde annulée")
                return output
            else:
                time.sleep(0.1)
        raise RuntimeError("configuration reçue incomplète, sauvegarde annulée")

    def work(self, channel):
        output = self.send(channel, "show running-config | include hostname\n", 2)
        match = re.search(r"^\s*hostname[ \t]+(\S+)", output, re.IGNORECASE | re.MULTILINE)
        hostname = match[1] if match else "equipement"
        self.log(f"Hostname détecté: {hostname}")
        now = datetime.now()
        # L'IP distingue deux équipements de même nom ; le nom vient de l'équipement, il ne doit pas former un chemin
        filename = re.sub(r"[^\w.-]", "-", f"{hostname}_{self.remote_ip}_{now:%d_%m_%Y}") + ".txt"
        folder = os.path.join(self.local_folder, f"{now:%d-%m-%Y}")
        os.makedirs(folder, exist_ok=True)
        path = os.path.join(folder, filename)
        self.send(channel, "terminal length 0\n", 1)
        config = self.read_running_config(channel)
        with open(path + ".tmp", "w", encoding="utf-8") as f:
            f.write(config)
        os.replace(path + ".tmp", path)
        self.log(f"Configuration sauvegardée dans: {path}")
        return f"Backup réussi pour {self.remote_ip} :\n{path}"


class TaskDialog(QDialog):
    """Ajout d'une tâche, ou modification de celle qui est fournie"""
    def __init__(self, parent, task=None):
        super().__init__(parent)
        self.task = task
        self.setWindowTitle(f"Modifier la tâche: {task.task_id}" if task else "Ajouter une tâche planifiée")
        self.setMinimumWidth(450)
        form = QFormLayout(self)
        self.id_edit = field(form, "ID de la tâche :")
        self.id_edit.setReadOnly(bool(task))
        self.devices_edit = field(form, "Équipements :", "ex: 192.168.1.1, 10.0.0.1")
        self.username_edit = field(form, "Utilisateur :")
        self.password_edit = field(form, "Mot de passe :", password=True)
        self.folder_edit = folder_field(form, "Dossier sauvegarde :")
        self.frequency_combo = QComboBox()
        for key, (label, _) in FREQUENCIES.items():
            self.frequency_combo.addItem(label.format("X").replace("(s)", "s"), key)
        form.addRow("Fréquence :", self.frequency_combo)
        self.interval_edit = field(form, "Intervalle :")
        self.date_edit = field(form, "Prochaine exécution :" if task else "Première exécution :")
        self.enabled_check = QCheckBox("Activer la tâche")
        form.addRow("", self.enabled_check)
        now = datetime.now()
        shown = task or ScheduledTask(f"Task_{now:%Y%m%d_%H%M%S}", "backup", [], "minutes", 1, next_run=now.strftime(DATE_FORMAT))
        self.id_edit.setText(shown.task_id)
        self.devices_edit.setText(", ".join(shown.device_ips))
        self.username_edit.setText(shown.username)
        self.password_edit.setText(shown.password)
        self.folder_edit.setText(shown.local_folder)
        self.frequency_combo.setCurrentIndex(self.frequency_combo.findData(shown.schedule_type))
        self.interval_edit.setText(str(shown.interval))
        self.date_edit.setText(shown.next_run)
        self.enabled_check.setChecked(shown.enabled)
        buttons = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        buttons.accepted.connect(self.validate)
        buttons.rejected.connect(self.reject)
        form.addRow(buttons)

    def validate(self):
        """Laisse la saisie ouverte tant qu'elle est invalide"""
        task_id, ips, folder = self.id_edit.text().strip(), split_ips(self.devices_edit.text()), self.folder_edit.text().strip()
        date, interval = self.date_edit.text().strip(), self.interval_edit.text().strip()
        error = ""
        try:
            parse_run_date(date)
        except ValueError:
            error = "Date attendue sous la forme 2026-01-31 22:00:00."
        if not task_id or not ips:
            error = "ID et au moins une IP sont requis."
        elif not folder:
            error = "Un dossier est requis pour la sauvegarde."
        if error:
            QMessageBox.warning(self, "Erreur", error)
            return
        self.task = ScheduledTask(task_id, "backup", ips, self.frequency_combo.currentData(),
                                  max(1, int(interval)) if interval.isdigit() else 1, folder, self.username_edit.text().strip(),
                                  self.password_edit.text().strip(), self.enabled_check.isChecked(),
                                  self.task and self.task.last_run, date)
        self.accept()


def folder_field(form, label, placeholder=""):
    """Champ de dossier avec son bouton Parcourir"""
    edit = QLineEdit()
    edit.setPlaceholderText(placeholder)

    def browse():
        folder = QFileDialog.getExistingDirectory(edit, "Sélectionnez le répertoire de sauvegarde")
        if folder:
            edit.setText(folder)

    row = QHBoxLayout()
    row.addWidget(edit)
    row.addWidget(button("Parcourir...", browse))
    form.addRow(label, row)
    return edit


class GenerateurConfigWidget(QWidget):
    scheduler_log = pyqtSignal(str)  # Émis depuis le thread du planificateur

    def __init__(self, tasks_file=None):
        super().__init__()
        self.threadpool = QThreadPool()
        self.threadpool.setMaxThreadCount(5)
        self.reset_results = []
        self.reset_rows = {}
        self.backup_results = []
        self.backup_total = 0
        # En file d'attente : le chargement écrit dans un journal qui n'existe pas encore
        self.scheduler_log.connect(self.log, Qt.QueuedConnection)
        self.schedule_manager = ScheduleManager(self.scheduler_log.emit, tasks_file)
        self.tabs = QTabWidget()
        self.tabs.addTab(self.build_reset_tab(), "Réinitialisation")
        self.tabs.addTab(self.build_backup_tab(), "Sauvegarde")
        self.tabs.addTab(self.build_schedule_tab(), "Planifications")
        self.tabs.addTab(self.build_log_tab(), "Journaux")
        self.tabs.currentChanged.connect(self.refresh_scheduled_tasks)  # Dates mises à jour par le planificateur
        QVBoxLayout(self).addWidget(self.tabs)
        self.schedule_manager.start_scheduler()

    def build_reset_tab(self):
        tab = QWidget()
        tab.setMaximumWidth(FORM_WIDTH)
        layout = QVBoxLayout(tab)
        group = QGroupBox("Équipements à réinitialiser")
        form = QFormLayout(group)
        self.reset_ip_edit = field(form, "Adresses IP (virgule séparée) :", "ex: 192.168.1.1, 10.1.1.1")
        self.reset_username_edit = field(form, "Nom d'utilisateur :")
        self.reset_password_edit = field(form, "Mot de passe :", password=True)
        self.device_type_combo = QComboBox()
        self.device_type_combo.addItems(["Routeur", "Switch", "Stormshield"])
        form.addRow("Type d'équipement :", self.device_type_combo)
        self.reset_confirm_checkbox = QCheckBox("Confirmer la réinitialisation (action irréversible)")
        form.addRow("Confirmation :", self.reset_confirm_checkbox)
        layout.addWidget(group)
        layout.addWidget(button("Exécuter la réinitialisation via SSH", self.reset_config_ssh, name="resetExecuteButton"), 0, Qt.AlignLeft)
        self.reset_progress_bar = QProgressBar()
        self.reset_progress_bar.setValue(0)
        layout.addWidget(self.reset_progress_bar)
        self.stormshield_group = QGroupBox("Progression des restaurations Stormshield")
        self.stormshield_form = QFormLayout(self.stormshield_group)
        self.stormshield_group.hide()
        layout.addWidget(self.stormshield_group)
        layout.addStretch()
        return tab

    def reset_config_ssh(self):
        ips, device_type = split_ips(self.reset_ip_edit.text()), self.device_type_combo.currentText()
        username, password = self.reset_username_edit.text().strip(), self.reset_password_edit.text().strip()
        if not ips or not username or not password:
            QMessageBox.warning(self, "Erreur", "Tous les champs doivent être renseignés.")
            return
        if not self.reset_confirm_checkbox.isChecked():
            QMessageBox.warning(self, "Confirmation", "Veuillez confirmer la réinitialisation.")
            return
        while self.stormshield_form.rowCount():
            self.stormshield_form.removeRow(0)
        self.reset_rows = {}
        self.stormshield_group.setVisible(device_type == "Stormshield")
        self.start_log("=== DÉBUT DE LA RÉINITIALISATION ===")
        self.reset_progress_bar.setMaximum(len(ips))
        self.reset_progress_bar.setValue(0)
        self.reset_results = []
        for ip in ips:
            worker = ResetWorker(ip, username, password, device_type)
            worker.signals.finished.connect(self.on_reset_finished)
            worker.signals.update_log.connect(self.log)
            if device_type == "Stormshield":
                progress, status = QProgressBar(), QLabel("En attente de démarrage...")
                progress.setValue(0)
                self.stormshield_form.addRow(ip, progress)
                self.stormshield_form.addRow("", status)
                self.reset_rows[ip] = progress, status
                worker.signals.progress_update.connect(self.update_stormshield_progress)
            self.threadpool.start(worker)

    def update_stormshield_progress(self, ip, message, percent):
        if ip in self.reset_rows:
            progress, status = self.reset_rows[ip]
            progress.setValue(percent)
            status.setText(message)
            set_state(status, "ok" if percent == 100 else "idle")

    def on_reset_finished(self, message):
        self.reset_results.append(message)
        self.reset_progress_bar.setValue(len(self.reset_results))
        if len(self.reset_results) == self.reset_progress_bar.maximum():
            self.log("=== FIN DE LA RÉINITIALISATION ===")
            QMessageBox.information(self, "Réinitialisations terminées", "\n".join(self.reset_results))

    def build_backup_tab(self):
        tab = QWidget()
        tab.setMaximumWidth(FORM_WIDTH)
        layout = QVBoxLayout(tab)
        group = QGroupBox("Équipements à sauvegarder")
        form = QFormLayout(group)
        self.backup_ip_edit = field(form, "Adresses IP (virgule séparée) :", "ex: 192.168.1.1, 10.1.1.1")
        self.backup_username_edit = field(form, "Nom d'utilisateur :")
        self.backup_password_edit = field(form, "Mot de passe :", password=True)
        self.backup_folder_edit = folder_field(form, "Répertoire local :", "Chemin du dossier de sauvegarde local")
        layout.addWidget(group)
        actions = QHBoxLayout()
        actions.addWidget(button("Exécuter la sauvegarde via SCP", self.backup_config_scp, name="executeBackupButton"))
        actions.addWidget(button("Générer configuration SCP", self.save_scp_config))
        actions.addStretch()
        layout.addLayout(actions)
        hint = QLabel("Attention : SCP doit être activé")
        hint.setProperty("role", "hint")
        layout.addWidget(hint)
        self.backup_progress_bar = QProgressBar()
        self.backup_progress_bar.setValue(0)
        layout.addWidget(self.backup_progress_bar)
        layout.addStretch()
        return tab

    def backup_config_scp(self):
        ips, folder = split_ips(self.backup_ip_edit.text()), self.backup_folder_edit.text().strip()
        username, password = self.backup_username_edit.text().strip(), self.backup_password_edit.text().strip()
        if not ips or not username or not password or not folder:
            QMessageBox.warning(self, "Erreur", "Tous les champs doivent être renseignés.")
        elif not self.backups_running():
            self.start_backups(ips, username, password, folder)

    def backups_running(self):
        """Une seule série à la fois : deux séries mélangeraient leurs bilans"""
        running = len(self.backup_results) < self.backup_total
        if running:
            QMessageBox.warning(self, "Sauvegarde en cours", "Attendez la fin de la sauvegarde en cours.")
        return running

    def start_backups(self, ips, username, password, folder):
        self.start_log("=== DÉBUT DE LA SAUVEGARDE ===")
        self.backup_progress_bar.setMaximum(len(ips))
        self.backup_progress_bar.setValue(0)
        self.backup_results = []
        self.backup_total = len(ips)
        for ip in ips:
            worker = BackupWorker(ip, username, password, folder)
            worker.signals.finished.connect(self.on_backup_finished)
            worker.signals.update_log.connect(self.log)
            self.threadpool.start(worker)

    def on_backup_finished(self, message):
        self.backup_results.append(message)
        self.backup_progress_bar.setValue(len(self.backup_results))
        if len(self.backup_results) == self.backup_total:
            self.log("=== FIN DE LA SAUVEGARDE ===")
            QMessageBox.information(self, "Sauvegardes terminées", "\n".join(self.backup_results))

    def save_scp_config(self):
        save_text(self, SCP_CONFIG, "")
        QMessageBox.information(self, "Configuration SCP", SCP_CONFIG)

    def build_schedule_tab(self):
        tab = QWidget()
        layout = QVBoxLayout(tab)
        heading = QLabel("Tâches planifiées")
        heading.setProperty("role", "heading")
        layout.addWidget(heading)
        self.tasks_table = make_table(
            ["ID", "Type", "Équipements", "Fréquence", "Prochaine exécution", "Dernière exécution", "État"], (2,))
        layout.addWidget(self.tasks_table)
        actions = QHBoxLayout()
        for label, action, kind in (("Ajouter tâche", self.edit_task, "primary"),
                                    ("Modifier tâche", lambda: self.with_task(self.edit_task), None),
                                    ("Supprimer tâche", lambda: self.with_task(self.delete_task), "danger"),
                                    ("Activer/Désactiver", lambda: self.with_task(self.toggle_task), None),
                                    ("Exécuter maintenant", lambda: self.with_task(self.run_task), None)):
            actions.addWidget(button(label, action, kind))
        actions.addStretch()
        layout.addLayout(actions)
        self.refresh_scheduled_tasks()
        return tab

    def refresh_scheduled_tasks(self):
        self.tasks_table.setRowCount(0)
        for task in self.schedule_manager.get_all_tasks():
            devices = ", ".join(task.device_ips[:3]) + (f"... ({len(task.device_ips)})" if len(task.device_ips) > 3 else "")
            row = add_row(self.tasks_table, (task.task_id, "Sauvegarde", devices, FREQUENCIES[task.schedule_type][0].format(task.interval),
                                             task.next_run, task.last_run or "Jamais", "Activé" if task.enabled else "Désactivé"))
            self.tasks_table.item(row, 6).setForeground(QColor("#8fd06c" if task.enabled else "#b1b3a2"))

    def with_task(self, action):
        """Applique une action à la tâche sélectionnée, puis actualise la liste"""
        row = self.tasks_table.currentRow()
        if row < 0 or not self.tasks_table.selectedItems():
            QMessageBox.warning(self, "Erreur", "Sélectionnez d'abord une tâche.")
            return
        action(self.schedule_manager.tasks[self.tasks_table.item(row, 0).text()])
        self.refresh_scheduled_tasks()

    def edit_task(self, task=None):
        dialog = TaskDialog(self, task)
        if dialog.exec_() == QDialog.Accepted:
            self.schedule_manager.add_task(dialog.task)
            self.refresh_scheduled_tasks()
        dialog.deleteLater()

    def delete_task(self, task):
        if QMessageBox.question(self, "Confirmation", f"Supprimer la tâche {task.task_id} ?",
                                QMessageBox.Yes | QMessageBox.No, QMessageBox.No) == QMessageBox.Yes:
            self.schedule_manager.remove_task(task.task_id)

    def toggle_task(self, task):
        task.enabled = not task.enabled
        self.schedule_manager.save()

    def run_task(self, task):
        if (QMessageBox.question(self, "Confirmation", f"Exécuter la tâche {task.task_id} maintenant ?",
                                 QMessageBox.Yes | QMessageBox.No) == QMessageBox.Yes and not self.backups_running()):
            self.start_backups(task.device_ips, task.username, task.password, task.local_folder)
            self.schedule_manager.update_last_run(task)

    def build_log_tab(self):
        tab = QWidget()
        layout = QVBoxLayout(tab)
        self.log_text = text_view("Le détail des réinitialisations et des sauvegardes s'affichera ici.", max_lines=1000)
        self.log_text.setLineWrapMode(self.log_text.NoWrap)
        layout.addWidget(self.log_text)
        actions = QHBoxLayout()
        actions.addWidget(button("Effacer les journaux", self.log_text.clear))
        actions.addWidget(button("Enregistrer les journaux", lambda: save_text(self, self.log_text.toPlainText(), "")))
        actions.addStretch()
        layout.addLayout(actions)
        return tab

    def start_log(self, title):
        self.tabs.setCurrentIndex(self.tabs.count() - 1)
        self.log_text.clear()
        self.log(title)

    def log(self, message):
        append_log(self.log_text, message, "error" if "Erreur" in message else "info")
