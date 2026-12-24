from PyQt5.QtCore import QObject, QRunnable, pyqtSignal
import subprocess
import platform
import time
import logging
import socket
import ipaddress
from concurrent.futures import ThreadPoolExecutor, as_completed

logger = logging.getLogger("SupervisionApp")

def ping(ip, timeout=2):
    """Fonction de ping optimisée avec cache de résultats"""
    try:
        start_time = time.perf_counter()
        
        # Préparer la commande de ping en fonction du système d'exploitation
        if platform.system().lower() == "windows":
            # Utiliser -n pour le nombre de pings, -w pour le timeout (en ms)
            cmd = ["ping", "-n", "1", "-w", str(int(timeout * 1000)), ip]
            # Ajouter creationflags pour éviter d'ouvrir la fenêtre de commande
            result = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=timeout + 1, creationflags=subprocess.CREATE_NO_WINDOW)
        else:
            # -W est en millisecondes sous macOS, en secondes sous Linux
            wait = str(int(timeout * 1000)) if platform.system() == "Darwin" else str(timeout)
            cmd = ["ping", "-c", "1", "-W", wait, ip]
            result = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=timeout + 1)
        
        latency = (time.perf_counter() - start_time) * 1000
        success = result.returncode == 0
        # Windows renvoie 0 pour « Impossible de joindre l'hôte » ; seule une vraie réponse IPv4 a un TTL
        if success and platform.system() == "Windows" and ":" not in ip:
            success = b"TTL=" in result.stdout.upper()
        
        # Log détaillé en cas d'échec
        if not success and logger.isEnabledFor(logging.DEBUG):
            logger.debug(f"Ping échec pour {ip}: {result.stdout}")
            
        return success, latency
    except subprocess.TimeoutExpired:
        logger.debug(f"Timeout du ping pour l'IP {ip}")
        return False, 0
    except Exception as e:
        logger.debug(f"Erreur lors du ping de l'IP {ip}: {e}")
        return False, 0

class PingWorkerSignals(QObject):
    finished = pyqtSignal(object, bool, float)

class PingWorker(QRunnable):
    def __init__(self, equipment_item, timeout=1):
        super().__init__()
        self.equipment_item = equipment_item
        self.timeout = timeout
        self.signals = PingWorkerSignals()

    def run(self):
        status, latency = ping(self.equipment_item.ip, self.timeout)
        self.signals.finished.emit(self.equipment_item, status, latency)

class ScanNetworkWorkerSignals(QObject):
    progress = pyqtSignal(int, int)
    device_found = pyqtSignal(str, str)
    finished = pyqtSignal()

class ScanNetworkWorker(QRunnable):
    def __init__(self, network_range):
        super().__init__()
        self.network_range = network_range
        self.signals = ScanNetworkWorkerSignals()
        self.is_running = True

    def run(self):
        try:
            network = ipaddress.IPv4Network(self.network_range, strict=False)
            total_ips = list(network.hosts())
            
            # Limiter le nombre d'IPs scannées si le réseau est trop grand
            if len(total_ips) > 1024:
                logger.warning(f"Le réseau {self.network_range} est trop grand. Limitation à 1024 adresses.")
                total_ips = total_ips[:1024]
            
            futures_dict = {}
            with ThreadPoolExecutor(max_workers=100) as executor:
                for ip in total_ips:
                    futures_dict[executor.submit(self.scan_ip, str(ip))] = str(ip)
                
                # Traiter les résultats
                for completed, future in enumerate(as_completed(futures_dict), 1):
                    if not self.is_running:
                        break
                    
                    ip = futures_dict[future]
                    try:
                        info = future.result()
                        if info:
                            self.signals.device_found.emit(ip, info)
                    except Exception as e:
                        logger.warning(f"Erreur scan {ip}: {e}")
                    self.signals.progress.emit(completed, len(total_ips))
                
            self.signals.finished.emit()
        except Exception as e:
            logger.error(f"Erreur scan réseau: {e}")
            self.signals.finished.emit()
    
    def scan_ip(self, ip, timeout=0.5):
        if not self.is_running:
            return None
        status, latency = ping(ip, timeout)
        if not status:
            return None
        try:
            hostname = socket.gethostbyaddr(ip)[0]
        except Exception:
            hostname = "Inconnu"
        return hostname

    def stop(self):
        self.is_running = False
