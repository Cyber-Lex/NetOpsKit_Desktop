"""Sauvegarde, réinitialisation et tâches planifiées des équipements"""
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
from PyQt5.QtCore import QObject, QRunnable, pyqtSignal


KEYRING_SERVICE = "NetOpsKit"
DATE_FORMAT = "%Y-%m-%d %H:%M:%S"
# Type de planification -> affichage, durée d'une unité
FREQUENCIES = {
    "minutes": ("Toutes les {} minute(s)", timedelta(minutes=1)),
    "hourly": ("Toutes les {} heure(s)", timedelta(hours=1)),
    "daily": ("Tous les {} jour(s)", timedelta(days=1)),
    "weekly": ("Toutes les {} semaine(s)", timedelta(weeks=1)),
    "monthly": ("Tous les {} mois", timedelta(days=30)),
}


def parse_run_date(text):
    """Date saisie ou enregistrée ; lève ValueError si elle est invalide"""
    return datetime.strptime(text, DATE_FORMAT)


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
