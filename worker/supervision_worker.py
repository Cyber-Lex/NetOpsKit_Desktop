import ipaddress
import logging
import platform
import socket
import subprocess
import time
from concurrent.futures import ThreadPoolExecutor, as_completed

from PyQt5.QtCore import QObject, QRunnable, pyqtSignal

logger = logging.getLogger("SupervisionApp")
SYSTEM = platform.system()


def ping(ip, timeout=2):
    """Un ping ; renvoie (réponse reçue, latence en ms)"""
    milliseconds = str(int(timeout * 1000))
    if SYSTEM == "Windows":
        command, options = ["ping", "-n", "1", "-w", milliseconds, ip], {"creationflags": subprocess.CREATE_NO_WINDOW}
    else:
        # -W est en millisecondes sous macOS, en secondes sous Linux
        command, options = ["ping", "-c", "1", "-W", milliseconds if SYSTEM == "Darwin" else str(timeout), ip], {}
    start = time.perf_counter()
    try:
        result = subprocess.run(command, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, timeout=timeout + 1, **options)
    except (OSError, subprocess.SubprocessError) as e:
        logger.debug(f"Ping de {ip} impossible : {e}")
        return False, 0
    latency = (time.perf_counter() - start) * 1000
    # Windows renvoie 0 pour « Impossible de joindre l'hôte » ; seule une vraie réponse IPv4 a un TTL
    reached = SYSTEM != "Windows" or ":" in ip or b"TTL=" in result.stdout.upper()
    return result.returncode == 0 and reached, latency


class PingWorkerSignals(QObject):
    finished = pyqtSignal(object, bool, float)


class PingWorker(QRunnable):
    def __init__(self, equipment):
        super().__init__()
        self.equipment = equipment
        self.signals = PingWorkerSignals()

    def run(self):
        self.signals.finished.emit(self.equipment, *ping(self.equipment.ip, 1))


class ScanNetworkWorkerSignals(QObject):
    progress = pyqtSignal(int, int)
    device_found = pyqtSignal(str, str)
    finished = pyqtSignal()


class ScanNetworkWorker(QRunnable):
    MAX_ADDRESSES = 1024

    def __init__(self, network_range):
        super().__init__()
        self.network_range = network_range
        self.signals = ScanNetworkWorkerSignals()
        self.is_running = True

    def run(self):
        try:
            addresses = list(ipaddress.IPv4Network(self.network_range, strict=False).hosts())
            if len(addresses) > self.MAX_ADDRESSES:
                logger.warning(f"Le réseau {self.network_range} est trop grand. Limitation à {self.MAX_ADDRESSES} adresses.")
                addresses = addresses[:self.MAX_ADDRESSES]
            with ThreadPoolExecutor(max_workers=100) as executor:
                futures = {executor.submit(self.scan_ip, str(ip)): str(ip) for ip in addresses}
                for completed, future in enumerate(as_completed(futures), 1):
                    if not self.is_running:
                        break
                    if future.result():
                        self.signals.device_found.emit(futures[future], future.result())
                    self.signals.progress.emit(completed, len(addresses))
        except Exception as e:
            logger.error(f"Erreur scan réseau: {e}")
        self.signals.finished.emit()

    def scan_ip(self, ip):
        """Nom de l'équipement s'il répond, sinon None"""
        if not self.is_running or not ping(ip, 0.5)[0]:
            return None
        try:
            return socket.gethostbyaddr(ip)[0]
        except (OSError, UnicodeError):
            return "Inconnu"

    def stop(self):
        self.is_running = False
