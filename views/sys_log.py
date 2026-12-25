import csv
import os
import re
import socket
import threading
import time
from collections import Counter, deque
from datetime import datetime

from PyQt5.QtCore import QObject, QSettings, Qt, QTimer, pyqtSignal
from PyQt5.QtGui import QBrush, QColor, QFont
from PyQt5.QtWidgets import (
    QApplication, QCheckBox, QComboBox, QFileDialog, QFormLayout, QGroupBox, QHBoxLayout, QLabel, QLineEdit, QMenu,
    QMessageBox, QSpinBox, QSplitter, QTableWidget, QTableWidgetItem, QTabWidget, QTreeWidget, QTreeWidgetItem, QVBoxLayout,
    QWidget
)

from ui.widgets import add_row, append_log, button, fill_interfaces, make_table, text_view
from utils.theme_utils import ACCENTS, set_state

MAX_ROWS = 10000
ALL_HOSTS = "Tous les équipements"
FACILITIES = ("kern", "user", "mail", "daemon", "auth", "syslog", "lpr", "news", "uucp", "cron", "authpriv", "ftp", "ntp",
              "security", "console", "solaris-cron", "local0", "local1", "local2", "local3", "local4", "local5", "local6", "local7")
# Nom, couleur du texte, couleur du fond ; le numéro est la position
SEVERITIES = (
    ("Emergency", "#ffffff", "#8f1d12"),
    ("Alert", "#ffffff", "#a32a1e"),
    ("Critical", "#ffffff", "#b3372a"),
    ("Error", "#ff8f80", None),
    ("Warning", "#f0b95a", None),
    ("Notice", "#8fd0ee", None),
    ("Informational", "#ecebe0", None),
    ("Debug", "#b1b3a2", None),
)
BRUSHES = [(QBrush(QColor(color)), QBrush(QColor(background)) if background else None) for _, color, background in SEVERITIES]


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


def export_table(table, rows):
    """Demande un fichier et y écrit des lignes, en CSV ou en texte tabulé selon l'extension"""
    path, _ = QFileDialog.getSaveFileName(table, "Exporter les logs", os.path.join(os.path.expanduser("~"), "syslog_export.txt"),
                                          "Fichiers texte (*.txt);;Fichiers CSV (*.csv);;Tous les fichiers (*)")
    if not path:
        return
    is_csv = path.lower().endswith(".csv")
    try:
        with open(path, "w", encoding="utf-8", newline="" if is_csv else None) as f:
            write = csv.writer(f, quoting=csv.QUOTE_ALL).writerow if is_csv else lambda cells: f.write("\t".join(cells) + "\n")
            write([table.horizontalHeaderItem(column).text() for column in range(table.columnCount())])
            for row in rows:
                write(table.row_texts(row))
    except OSError as e:
        QMessageBox.critical(table, "Erreur", f"Erreur lors de l'export: {e}")
    else:
        QMessageBox.information(table, "Export réussi", f"Les données ont été exportées vers {path}")


class LogTable(QTableWidget):
    """Affiche les derniers messages, de tous les équipements ou d'un seul"""
    def __init__(self, messages=None):
        super().__init__(0, 5)
        self.setHorizontalHeaderLabels(["Timestamp", "Source", "Facility", "Severity", "Message"])
        header = self.horizontalHeader()
        header.setStretchLastSection(True)
        for column, width in enumerate((160, 170, 100, 120)):
            self.setColumnWidth(column, width)
        self.verticalHeader().hide()
        self.setShowGrid(False)
        self.setAlternatingRowColors(True)
        self.setEditTriggers(self.NoEditTriggers)
        self.setSelectionBehavior(self.SelectRows)
        self.bold = QFont(self.font())
        self.bold.setBold(True)
        self.host = None
        self.messages = deque(maxlen=MAX_ROWS) if messages is None else messages
        self.show_host(None)

    def add_message(self, *message):
        self.messages.append(message)
        if self.host in (None, message[1].split(":")[0]):
            self.insert(message)

    def insert(self, message):
        scrollbar = self.verticalScrollBar()
        follow = scrollbar.value() >= scrollbar.maximum()  # Ne pas arracher l'utilisateur à sa lecture
        if self.rowCount() >= MAX_ROWS:
            self.removeRow(0)
        timestamp, source, facility, severity, text = message
        color, background = BRUSHES[severity]
        row = self.rowCount()
        self.insertRow(row)
        for column, value in enumerate((timestamp, source, facility_name(facility), SEVERITIES[severity][0], text)):
            item = QTableWidgetItem(value)
            item.setForeground(color)
            if background:
                item.setBackground(background)
                item.setFont(self.bold)
            self.setItem(row, column, item)
        if follow:
            self.scrollToBottom()

    def show_host(self, host):
        self.host = host
        self.setRowCount(0)
        self.setUpdatesEnabled(False)
        for message in self.messages:
            if host in (None, message[1].split(":")[0]):
                self.insert(message)
        self.setUpdatesEnabled(True)

    def clear_messages(self):
        self.messages.clear()
        self.setRowCount(0)

    def row_texts(self, row):
        return [self.item(row, column).text() for column in range(self.columnCount())]

    def contextMenuEvent(self, event):
        rows = sorted({index.row() for index in self.selectedIndexes()})
        menu = QMenu()
        copy = menu.addAction("Copier", lambda: QApplication.clipboard().setText(
            "".join("\t".join(self.row_texts(row)) + "\n" for row in rows)))
        menu.addAction("Effacer la vue", self.clear_messages)
        export = menu.addAction("Exporter la sélection...", lambda: export_table(self, rows))
        copy.setEnabled(bool(rows))
        export.setEnabled(bool(rows))
        menu.exec_(event.globalPos())


class HostLogWidget(QWidget):
    """Un onglet par équipement ouvert ; les autres ne gardent que leurs messages"""
    def __init__(self, config):
        super().__init__()
        self.config = config
        self.hosts = {}  # hôte -> derniers messages
        self.open_tables = {}  # hôte -> table affichée
        layout = QVBoxLayout(self)
        toolbar = QHBoxLayout()
        self.search = QLineEdit()
        self.search.setPlaceholderText("Rechercher un hôte...")
        self.search.textChanged.connect(self.filter_hosts)
        toolbar.addWidget(self.search, 1)
        toolbar.addWidget(button("Fermer les onglets", self.close_all))
        toolbar.addWidget(button("Dossier de sauvegarde", self.choose_folder))
        layout.addLayout(toolbar)
        self.folder_label = QLabel(f"Dossier de sauvegarde : {config.log_directory}")
        self.folder_label.setProperty("role", "hint")
        layout.addWidget(self.folder_label)
        splitter = QSplitter(Qt.Horizontal)
        splitter.setChildrenCollapsible(False)
        self.tree = QTreeWidget()
        self.tree.setHeaderLabels(["Hôtes"])
        self.tree.itemClicked.connect(self.open_host)
        self.tabs = QTabWidget()
        self.tabs.setTabsClosable(True)
        self.tabs.tabCloseRequested.connect(self.close_tab)
        splitter.addWidget(self.tree)
        splitter.addWidget(self.tabs)
        splitter.setSizes([250, 750])
        layout.addWidget(splitter, 1)

    def choose_folder(self):
        folder = QFileDialog.getExistingDirectory(self, "Sélectionner le dossier de sauvegarde des logs", self.config.log_directory)
        if folder:
            self.config.log_directory = folder
            self.config.save()
            self.folder_label.setText(f"Dossier de sauvegarde : {folder}")

    def add_message(self, host, message):
        if host not in self.hosts:
            self.hosts[host] = deque(maxlen=MAX_ROWS)
            self.add_to_tree(host)
        if host in self.open_tables:
            self.open_tables[host].add_message(*message)
        else:
            self.hosts[host].append(message)

    def add_to_tree(self, host):
        """Range l'équipement sous son réseau"""
        label = f"Réseau {host.rpartition('.')[0]}.0/24"
        network = next(iter(self.tree.findItems(label, Qt.MatchExactly)), None)
        if network is None:
            network = QTreeWidgetItem(self.tree, [label])
            network.setExpanded(True)
        QTreeWidgetItem(network, [host])
        network.sortChildren(0, Qt.AscendingOrder)
        self.filter_hosts(self.search.text())

    def filter_hosts(self, text):
        for i in range(self.tree.topLevelItemCount()):
            network = self.tree.topLevelItem(i)
            hosts = [network.child(j) for j in range(network.childCount())]
            for host in hosts:
                host.setHidden(text not in host.text(0))
            network.setHidden(all(host.isHidden() for host in hosts))

    def open_host(self, item):
        host = item.text(0)
        if host not in self.hosts:  # Ligne d'un réseau
            return
        if host not in self.open_tables:
            self.open_tables[host] = LogTable(self.hosts[host])
            self.tabs.addTab(self.open_tables[host], host)
            self.mark(host, True)
        self.tabs.setCurrentWidget(self.open_tables[host])

    def close_tab(self, index):
        host = self.tabs.tabText(index)
        self.tabs.removeTab(index)
        self.open_tables.pop(host).deleteLater()
        self.mark(host, False)

    def close_all(self):
        while self.tabs.count():
            self.close_tab(0)

    def mark(self, host, opened):
        for item in self.tree.findItems(host, Qt.MatchExactly | Qt.MatchRecursive):
            item.setForeground(0, QBrush(QColor(ACCENTS["Syslog"])) if opened else QBrush())

    def clear_messages(self):
        for messages in self.hosts.values():
            messages.clear()
        for table in self.open_tables.values():
            table.clear_messages()


class StatsWidget(QWidget):
    def __init__(self, reset):
        super().__init__()
        layout = QVBoxLayout(self)
        totals = QHBoxLayout()
        self.values = []
        for title in ("Temps de fonctionnement", "Messages reçus", "Débit"):
            column = QVBoxLayout()
            caption, value = QLabel(title), QLabel("0")
            caption.setProperty("role", "hint")
            value.setProperty("role", "value")
            column.addWidget(caption)
            column.addWidget(value)
            totals.addLayout(column)
            totals.addSpacing(40)
            self.values.append(value)
        totals.addStretch()
        layout.addLayout(totals)
        tabs = QTabWidget()
        self.tables = [make_table([title, "Messages"], (0,)) for title in ("Hôte", "Facility", "Sévérité")]
        for table, title in zip(self.tables, ("Top Hôtes", "Par Facility", "Par Sévérité")):
            tabs.addTab(table, title)
        layout.addWidget(tabs, 1)
        layout.addWidget(button("Réinitialiser les statistiques", reset, "danger"), 0, Qt.AlignLeft)

    def show_stats(self, stats):
        uptime = stats.uptime()
        size, unit = next((size, unit) for size, unit in ((3600, "heures"), (60, "minutes"), (1, "secondes")) if uptime >= size or size == 1)
        for label, text in zip(self.values, (f"{uptime / size:.1f} {unit}", f"{stats.message_count:,}".replace(",", " "), f"{stats.rate():.2f} / s")):
            label.setText(text)
        # dict() copie d'un bloc : le thread de réception écrit pendant ce temps
        hosts, facilities, severities = (Counter(dict(counter)).most_common() for counter in (stats.hosts, stats.facilities, stats.severities))
        for table, rows in zip(self.tables, (
            hosts[:10],
            [(f"{facility_name(number)} ({number})", count) for number, count in facilities],
            [(f"{SEVERITIES[number][0]} ({number})", count) for number, count in severities],
        )):
            table.setRowCount(0)
            for row in rows:
                add_row(table, row)
        for row, (number, _) in enumerate(severities):
            if number <= 3:
                self.tables[2].item(row, 0).setForeground(QColor(SEVERITIES[3][1]))


class SyslogServerGUI(QWidget):
    def __init__(self):
        super().__init__()
        self.config = ServerConfig()
        self.server = SyslogServer(self.config)
        self.server.signals.new_message.connect(self.on_message)
        self.server.signals.error.connect(lambda text: self.log(text, "error"))
        self.host_logs = HostLogWidget(self.config)
        self.stats_widget = StatsWidget(self.reset_stats)
        self.tabs = QTabWidget()
        self.tabs.addTab(self.build_config_tab(), "Configuration")
        self.tabs.addTab(self.build_logs_tab(), "Logs")
        self.tabs.addTab(self.stats_widget, "Statistiques")
        self.tabs.addTab(self.host_logs, "Logs par hôte")
        QVBoxLayout(self).addWidget(self.tabs)
        self.timer = QTimer(self)
        self.timer.timeout.connect(self.refresh_stats)
        self.timer.start(1000)
        if self.config.auto_start:
            QTimer.singleShot(500, self.start_server)

    def build_config_tab(self):
        tab = QWidget()
        layout = QVBoxLayout(tab)
        control = QGroupBox("Contrôle du serveur")
        row = QHBoxLayout(control)
        self.start_button = button("Démarrer", self.start_server, name="connectButton")
        self.stop_button = button("Arrêter", self.stop_server, "danger")
        self.stop_button.setEnabled(False)
        self.status_label, self.traffic_label = QLabel("Arrêté"), QLabel()
        set_state(self.status_label, "idle")
        for widget in (self.start_button, self.stop_button, self.status_label, self.traffic_label):
            row.addWidget(widget)
            row.addSpacing(8)
        row.addStretch()
        layout.addWidget(control)

        network = QGroupBox("Configuration réseau")
        form = QFormLayout(network)
        self.host_combo = QComboBox()
        fill_interfaces(self.host_combo)
        self.host_combo.setCurrentIndex(max(0, self.host_combo.findData(self.config.host)))
        form.addRow("Interface :", self.host_combo)
        self.port_spin = QSpinBox()
        self.port_spin.setRange(1, 65535)
        self.port_spin.setValue(self.config.port)
        form.addRow("Port :", self.port_spin)
        self.auto_start_check = QCheckBox("Démarrage automatique")
        self.auto_start_check.setChecked(self.config.auto_start)
        self.save_logs_check = QCheckBox("Sauvegarder les logs")
        self.save_logs_check.setChecked(self.config.save_logs)
        for check in (self.auto_start_check, self.save_logs_check):
            check.toggled.connect(self.save_config)
            form.addRow("", check)
        layout.addWidget(network)

        log_group = QGroupBox("Log d'application")
        self.log_text = text_view(max_lines=1000)
        QVBoxLayout(log_group).addWidget(self.log_text)
        layout.addWidget(log_group, 1)
        return tab

    def build_logs_tab(self):
        tab = QWidget()
        layout = QVBoxLayout(tab)
        self.log_table = LogTable()
        controls = QHBoxLayout()
        controls.addWidget(QLabel("Filtrer par équipement :"))
        self.host_filter = QComboBox()
        self.host_filter.addItem(ALL_HOSTS)
        self.host_filter.setMinimumWidth(200)
        self.host_filter.currentTextChanged.connect(lambda host: self.log_table.show_host(None if host == ALL_HOSTS else host))
        controls.addWidget(self.host_filter)
        controls.addStretch()
        controls.addWidget(button("Effacer les logs", self.clear_logs, "danger"))
        controls.addWidget(button("Exporter les logs", lambda: export_table(self.log_table, range(self.log_table.rowCount()))))
        layout.addLayout(controls)
        layout.addWidget(self.log_table)
        legend = QHBoxLayout()
        for number, (name, color, background) in enumerate(SEVERITIES):
            label = QLabel(f"{number} {name}")
            label.setStyleSheet(f"color: {color}; background: {background or 'transparent'}; padding: 3px 6px;")
            legend.addWidget(label)
        legend.addStretch()
        layout.addLayout(legend)
        return tab

    def log(self, text, level="info"):
        append_log(self.log_text, f"[{datetime.now():%Y-%m-%d %H:%M:%S}] {text}", level)

    def save_config(self):
        self.config.host = self.host_combo.currentData()
        self.config.port = self.port_spin.value()
        self.config.auto_start = self.auto_start_check.isChecked()
        self.config.save_logs = self.save_logs_check.isChecked()
        self.config.save()

    def start_server(self):
        if self.server.running:
            return
        self.save_config()
        try:
            self.server.start()
        except OSError as e:
            self.log(f"Erreur au démarrage: {e}", "error")
            QMessageBox.critical(self, "Erreur de démarrage", str(e))
            return
        self.show_running(True)

    def stop_server(self):
        self.server.stop()
        self.show_running(False)

    def show_running(self, running):
        self.start_button.setEnabled(not running)
        self.stop_button.setEnabled(running)
        text = f"En écoute sur {self.config.host}:{self.config.port}" if running else "Arrêté"
        self.status_label.setText(text)
        set_state(self.status_label, "ok" if running else "idle")
        self.log(f"Serveur SYSLOG : {text[0].lower()}{text[1:]}")

    def on_message(self, *message):
        host = message[1].split(":")[0]
        if host not in self.host_logs.hosts:
            self.host_filter.addItem(host)
        self.log_table.add_message(*message)
        self.host_logs.add_message(host, message)

    def refresh_stats(self):
        if self.server.running and self.isVisible():
            stats = self.server.stats
            self.traffic_label.setText(f"{stats.message_count} messages, {stats.rate():.2f}/s")
            if self.stats_widget.isVisible():
                self.stats_widget.show_stats(stats)

    def reset_stats(self):
        if QMessageBox.question(self, "Réinitialiser les statistiques", "Êtes-vous sûr de vouloir réinitialiser toutes les statistiques ?",
                                QMessageBox.Yes | QMessageBox.No) == QMessageBox.Yes:
            self.server.stats = SyslogStats()
            self.stats_widget.show_stats(self.server.stats)
            self.log("Statistiques réinitialisées")

    def clear_logs(self):
        if QMessageBox.question(self, "Effacer les logs", "Êtes-vous sûr de vouloir effacer tous les logs ?",
                                QMessageBox.Yes | QMessageBox.No) == QMessageBox.Yes:
            self.log_table.clear_messages()
            self.host_logs.clear_messages()
            self.log("Tous les logs ont été effacés")
