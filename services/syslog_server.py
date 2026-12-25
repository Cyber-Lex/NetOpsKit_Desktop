"""Serveur syslog"""
import os
import re
import socket
import threading
import time
from collections import Counter
from datetime import datetime

from PyQt5.QtCore import QObject, QSettings, pyqtSignal


FACILITIES = ("kern", "user", "mail", "daemon", "auth", "syslog", "lpr", "news", "uucp", "cron", "authpriv", "ftp", "ntp",
              "security", "console", "solaris-cron", "local0", "local1", "local2", "local3", "local4", "local5", "local6", "local7")


def facility_name(number):
    return FACILITIES[number] if number < len(FACILITIES) else f"unknown({number})"


def parse_syslog_message(message):
    """« <PRI>texte » -> (facility, sévérité, texte) ; local7/info sans priorité"""
    match = re.match(r"<(\d+)>(.*)", message, re.DOTALL)
    return (*divmod(int(match[1]), 8), match[2]) if match else (23, 6, message)


class ServerConfig:
    """Réglages conservés d'une session à l'autre"""
    def __init__(self):
        settings = QSettings("SyslogServer", "Config")
        self.host = settings.value("host", "0.0.0.0")
        self.port = settings.value("port", 514, type=int)
        self.auto_start = settings.value("auto_start", False, type=bool)
        self.save_logs = settings.value("save_logs", True, type=bool)
        self.log_directory = settings.value("log_directory", os.path.join(os.path.expanduser("~"), "syslog_logs"))

    def save(self):
        settings = QSettings("SyslogServer", "Config")
        for key, value in vars(self).items():
            settings.setValue(key, value)


class SyslogStats:
    def __init__(self):
        self.start_time = time.time()
        self.message_count = 0
        self.hosts, self.facilities, self.severities = Counter(), Counter(), Counter()

    def update(self, host, facility, severity):
        self.message_count += 1
        self.hosts[host] += 1
        self.facilities[facility] += 1
        self.severities[severity] += 1

    def uptime(self):
        return time.time() - self.start_time

    def rate(self):
        return self.message_count / max(1, self.uptime())


class SyslogServerSignals(QObject):
    new_message = pyqtSignal(str, str, int, int, str)  # date, source, facility, sévérité, message
    error = pyqtSignal(str)


class SyslogServer:
    def __init__(self, config):
        self.config = config
        self.running = False
        self.sock = None
        self.worker = None
        self.signals = SyslogServerSignals()
        self.stats = SyslogStats()

    def start(self):
        """Ouvre le port et écoute ; lève OSError si c'est impossible"""
        if self.config.save_logs:
            os.makedirs(self.config.log_directory, exist_ok=True)
        sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        try:
            sock.bind((self.config.host, self.config.port))
        except OSError:
            sock.close()
            raise
        sock.settimeout(0.5)
        self.sock = sock
        self.running = True
        self.stats = SyslogStats()
        self.worker = threading.Thread(target=self._receive_loop, daemon=True)
        self.worker.start()

    def stop(self):
        if self.running:
            self.running = False
            self.sock.close()
            self.worker.join(timeout=1)  # Sinon un redémarrage rapide laisserait deux threads

    def _receive_loop(self):
        files = {}  # hôte -> (date, fichier ouvert)
        while self.running:
            try:
                data, (host, port) = self.sock.recvfrom(8192)
                now = datetime.now()
                facility, severity, message = parse_syslog_message(data.decode("utf-8", errors="replace").strip())
                self.stats.update(host, facility, severity)
                self.signals.new_message.emit(f"{now:%Y-%m-%d %H:%M:%S}", f"{host}:{port}", facility, severity, message)
                if self.config.save_logs:
                    self._write(files, host, now, f"<{facility}.{severity}> {message}")
            except socket.timeout:
                continue
            except Exception as e:
                if self.running:  # Sinon le socket vient d'être fermé par stop()
                    self.signals.error.emit(f"Erreur de réception : {e}")
                    time.sleep(0.1)
        for _, log_file in files.values():
            log_file.close()

    def _write(self, files, host, now, line):
        """Un fichier par équipement et par jour"""
        day = f"{now:%Y-%m-%d}"
        if files.get(host, ("",))[0] != day:
            if host in files:
                files.pop(host)[1].close()
            os.makedirs(self.config.log_directory, exist_ok=True)
            files[host] = day, open(os.path.join(self.config.log_directory, f"{host}_{day}.log"), "a", encoding="utf-8")
        files[host][1].write(f"[{now:%Y-%m-%d %H:%M:%S}] {line}\n")
        files[host][1].flush()
