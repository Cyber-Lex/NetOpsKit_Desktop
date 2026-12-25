"""Envoi de commandes Stormshield par le port série"""
import time

import serial
from PyQt5.QtCore import QThread, pyqtSignal


class SerialWorker(QThread):
    status_update = pyqtSignal(str)
    command_complete = pyqtSignal(bool)

    def __init__(self, port, commands):
        super().__init__()
        self.port = port
        self.commands = commands

    def run(self):
        try:
            with serial.Serial(self.port, 9600, timeout=1) as link:
                self.status_update.emit("Connexion série établie")
                for command in self.commands:
                    shown = "CONFIG PASSWD=********" if command.startswith("CONFIG PASSWD=") else command
                    self.status_update.emit(f"Envoi: {shown}")
                    link.write((command + "\r\n").encode())
                    time.sleep(1)
                    if link.in_waiting:
                        self.status_update.emit(f"Réponse: {link.read(link.in_waiting).decode('utf-8', errors='ignore')}")
            self.command_complete.emit(True)
        except Exception as e:
            self.status_update.emit(f"Erreur: {e}")
            self.command_complete.emit(False)
