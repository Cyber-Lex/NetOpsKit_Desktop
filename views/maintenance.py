from datetime import datetime

from PyQt5.QtCore import Qt, QThreadPool, pyqtSignal
from PyQt5.QtGui import QColor
from PyQt5.QtWidgets import (
    QCheckBox, QComboBox, QDialog, QDialogButtonBox, QFileDialog, QFormLayout, QGroupBox, QHBoxLayout, QLabel,
    QLineEdit, QMessageBox, QProgressBar, QTabWidget, QVBoxLayout, QWidget
)

from services.maintenance import BackupWorker, DATE_FORMAT, FREQUENCIES, ResetWorker, ScheduleManager, ScheduledTask, parse_run_date
from ui.widgets import add_row, append_log, button, field, make_table, save_text, text_view
from utils.theme_utils import set_state

FORM_WIDTH = 780  # Au-delà, les champs s'éloignent trop de leur libellé
SCP_CONFIG = """
conf t
ip scp server enable
aaa new-model
aaa authentication login default local
aaa authorization exec default local
aaa authentication attempts login 3
"""


def split_ips(text):
    return [ip.strip() for ip in text.split(",") if ip.strip()]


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


class MaintenanceWidget(QWidget):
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
