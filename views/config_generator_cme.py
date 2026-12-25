import os
import re
from datetime import datetime

import jinja2
from PyQt5.QtCore import QRegExp, Qt
from PyQt5.QtGui import QRegExpValidator
from PyQt5.QtWidgets import (
    QComboBox, QFileDialog, QFormLayout, QGroupBox, QHBoxLayout, QLabel, QLineEdit, QMessageBox, QTabWidget, QVBoxLayout, QWidget
)

from ui.widgets import button, field, save_text, side_by_side, text_view

FIRMWARE_FILES = {
    "7970": ["apps70.9-2-1TH1-13.sbn", "term71.default.loads", "term70.default.loads", "SIP70.9-2-1S.loads",
             "jar70sip.9-2-1TH1-13.sbn", "dsp70.9-2-1TH1-13.sbn", "cvm70sip.9-2-1TH1-13.sbn", "cnu70.9-2-1TH1-13.sbn"],
    "7962": ["term62.default.loads", "term42.default.loads", "SIP42.9-4-2SR3-1S.loads",
             "jar42sip.9-4-2ES26.sbn", "dsp42.9-4-2ES26.sbn", "cvm42sip.9-4-2ES26.sbn",
             "cnu42.9-4-2ES26.sbn", "apps42.9-4-2ES26.sbn"],
    "7965": ["apps45.9-4-2ES26.sbn", "cnu45.9-4-2ES26.sbn", "cvm45sip.9-4-2ES26.sbn",
             "dsp45.9-4-2ES26.sbn", "jar45sip.9-4-2ES26.sbn", "SIP45.9-4-2SR3-1S.loads",
             "term45.default.loads", "term65.default.loads"],
    "8865": ["apps9.2-1SR1.sbn", "term9.2.default.loads", "SIP9.2-1SR1.loads",
             "jar9.2sip.9-2-1SR1.sbn", "dsp9.2-1SR1.sbn", "cvm9.2sip.9-2-1SR1.sbn",
             "cnu9.2-1SR1.sbn"]
}

# Onglet -> (libellé, nom, exemple, adresse IP ?)
FIELDS = {
    "Téléphonie": (
        ("Interface Loopback :", "loopback_interface", "Mettre IP attendu de la lauzette", True),
        ("Interface Source :", "source_address", "LoopBack", True),
        ("NTP Server :", "ntp_server", "LoopBack", True),
        ("Translation Numérotation :", "translation_value", "861105", False),
        ("Max DN :", "max_dn", "10", False),
        ("Max Pool :", "max_pool", "5", False),
        ("Numérotation commence par :", "numbering_start", "2000", False),
        ("Pool MAC Addresses :", "pool_mac_addresses", "ex:AA:BB:CC:DD:EE:FF,11:22:33:44:55:66", False),
    ),
    "Réseau": (
        ("DHCP Pool Name :", "dhcp_pool_name", "VOICE", False),
        ("DHCP Network :", "dhcp_network", "192.168.1.0 255.255.255.0", False),
        ("DHCP Default Router :", "dhcp_default_router", "192.168.1.254", True),
        ("DHCP Option 150 IP :", "dhcp_option150", "LoopBack", True),
        ("DHCP Option 42 IP :", "dhcp_option42", "LoopBack", True),
    ),
    "Dial Peer": (
        ("Dial Peer Sortant :", "dial_peer_sortant", "100", False),
        ("Dial Peer Entrant :", "dial_peer_entrant", "101", False),
        ("Destination Pattern :", "destination_pattern", "Mettre 8", False),
        ("SIP distant :", "session_target", "@IP de la Lauzette", False),
    ),
}
# Laissés vides, ces champs prennent la valeur donnée en exemple
DEFAULTS = {"max_dn": 10, "max_pool": 5, "numbering_start": 2000, "dial_peer_sortant": 100, "dial_peer_entrant": 101}
REQUIRED = {"loopback_interface": "Interface Loopback", "source_address": "Interface Source", "translation_value": "Translation Value",
            "dhcp_network": "DHCP Network", "dhcp_default_router": "DHCP Default Router", "session_target": "Session Target"}
IP_PATTERN = QRegExp(r"((25[0-5]|2[0-4]\d|[01]?\d?\d)\.){3}(25[0-5]|2[0-4]\d|[01]?\d?\d)")

TEMPLATE = jinja2.Template("""
enable
configure terminal

interface loopback 10
ip address {{ loopback_interface }} 255.255.255.255
description LOOP_VOIP


ip dhcp pool {{ dhcp_pool_name }}
  network {{ dhcp_network }}
  default-router {{ dhcp_default_router }}
  option 150 ip {{ dhcp_option150 }}
  option 42 ip {{ dhcp_option42 }}


voice service voip
  allow-connections sip to sip
  sip
    bind all source-interface Loopback10
    registrar server expires max 600 min 60
    rtp-port range 16384 16390

voice register global
  mode cme
  source-address {{ source_address }} port 5060
  max-dn {{ max_dn }}
  max-pool {{ max_pool }}
  date-format D/M/Y
  timezone 21
  time-format 24
  ntp {{ ntp_server }} mode directedbroadcast
  no auto-reg
  tftp-path flash:
  create profile

{% for number in numbers %}
voice register dn {{ loop.index }}
  number {{ number }}
  label {{ number }}
  name {{ number }}
{% endfor %}

{% for pool in pools %}
voice register pool {{ loop.index }}
  id mac {{ pool.mac }}
  type {{ phone_type }}{% if pool.number is not none %}
  number {{ pool.number }}{% endif %}
{% endfor %}

voice translation-rule 1
  rule 1 /^2\\(....\\)/ /{{ translation_value }}\\1/
voice translation-rule 2
  rule 1 /^{{ translation_value }}\\(....\\)/ /2\\1/
voice translation-profile SORTANT
  translate calling 1
voice translation-profile ENTRANT
  translate called 2
voice class codec 1
  codec preference 1 g711alaw
  codec preference 2 g711ulaw
  codec preference 3 g729r8

dial-peer voice {{ dial_peer_sortant }} voip
  description SORTANT
  translation-profile outgoing SORTANT
  destination-pattern {{ destination_pattern }}.........
  session protocol sipv2
  session target ipv4:{{ session_target }}
  voice-class codec 1
  no vad

dial-peer voice {{ dial_peer_entrant }} voip
  description ENTRANT
  translation-profile incoming ENTRANT
  incoming called-number .
  no vad

archive tar /xtract tftp://{{ tftp_server_ip }}/{{ firmware_files[0] }} flash:/Firmware/{{ phone_type }}/SIP/
{% for file in firmware_files %}
tftp-server flash:/Firmware/{{ phone_type }}/SIP/{{ file }} alias {{ file }}
{% endfor %}
""")


def cisco_mac(mac):
    """AA:BB:CC:DD:EE:FF -> aabb.ccdd.eeff, le format attendu par « id mac »"""
    digits = re.sub(r"[:.\-]", "", mac).lower()
    return ".".join(digits[i:i + 4] for i in range(0, 12, 4)) if re.fullmatch(r"[0-9a-f]{12}", digits) else mac


class CMEConfigWidget(QWidget):
    def __init__(self):
        super().__init__()
        self.edits = {}
        self.tabs = QTabWidget()
        for title, fields in FIELDS.items():
            tab = QWidget()
            form = QFormLayout(tab)
            for label, name, example, is_ip in fields:
                self.edits[name] = field(form, label, example)
                if is_ip:
                    self.edits[name].setValidator(QRegExpValidator(IP_PATTERN, self))
            self.tabs.addTab(tab, title)
        self.tabs.addTab(self.build_firmware_tab(), "Firmware")

        left = QWidget()
        left_layout = QVBoxLayout(left)
        left_layout.setContentsMargins(0, 0, 0, 0)
        left_layout.addWidget(self.tabs)
        actions = QHBoxLayout()
        actions.addWidget(button("Générer la configuration CME", self.generate_config, name="generateButton"))
        actions.addWidget(button("Effacer", self.clear_form, "danger"))
        self.status = QLabel()
        self.status.setProperty("role", "hint")
        actions.addWidget(self.status)
        actions.addStretch()
        left_layout.addLayout(actions)

        result = QGroupBox("Configuration générée")
        result_layout = QVBoxLayout(result)
        self.result_text = text_view("La configuration générée s'affichera ici.")
        result_layout.addWidget(self.result_text)
        result_layout.addWidget(button("Sauvegarder", self.save_config), 0, Qt.AlignLeft)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(4, 8, 4, 4)
        layout.addWidget(side_by_side(left, result))
        self.show_firmware_files()

    def build_firmware_tab(self):
        tab = QWidget()
        form = QFormLayout(tab)
        self.phone_combo = QComboBox()
        self.phone_combo.addItems(FIRMWARE_FILES)
        self.phone_combo.currentTextChanged.connect(self.show_firmware_files)
        form.addRow("Type de Téléphone CISCO :", self.phone_combo)
        self.edits["tftp_server_ip"] = field(form, "TFTP Server IP :", "192.168.1.1")
        self.edits["tftp_server_ip"].setValidator(QRegExpValidator(IP_PATTERN, self))
        row = QHBoxLayout()
        self.firmware_path_edit = QLineEdit()
        self.firmware_path_edit.setReadOnly(True)
        self.firmware_path_edit.setPlaceholderText("Aucun firmware externe sélectionné")
        row.addWidget(self.firmware_path_edit)
        row.addWidget(button("Parcourir...", self.browse_firmware))
        form.addRow("Firmware externe :", row)
        self.firmware_files_edit = text_view()
        form.addRow("Fichiers firmware requis :", self.firmware_files_edit)
        return tab

    def browse_firmware(self):
        path, _ = QFileDialog.getOpenFileName(self, "Sélectionner un firmware externe", "", "Fichiers TAR (*.tar);;Tous les fichiers (*)")
        if path:
            self.firmware_path_edit.setText(path)
            self.show_firmware_files()

    def firmware_files(self):
        external = os.path.basename(self.firmware_path_edit.text())
        return ([external] if external else []) + FIRMWARE_FILES[self.phone_combo.currentText()]

    def show_firmware_files(self):
        self.firmware_files_edit.setPlainText("\n".join(self.firmware_files()))

    def values(self):
        """Valeurs du formulaire, prêtes pour le modèle"""
        values = {name: edit.text() for name, edit in self.edits.items()}
        for name, default in DEFAULTS.items():
            values[name] = int(values[name]) if re.fullmatch(r"\s*\d+\s*", values[name]) else default
        macs = [cisco_mac(mac.strip()) for mac in values["pool_mac_addresses"].split(",") if mac.strip()]
        numbers = [values["numbering_start"] + i for i in range(values["max_dn"])]
        values.update(
            numbers=numbers,
            pools=[{"mac": macs[i] if i < len(macs) else "", "number": numbers[i] if i < len(numbers) else None}
                   for i in range(values["max_pool"])],
            phone_type=self.phone_combo.currentText(),
            firmware_files=self.firmware_files(),
        )
        return values

    def generate_config(self):
        values = self.values()
        missing = [label for name, label in REQUIRED.items() if not values[name]]
        if missing:
            QMessageBox.warning(self, "Champs incomplets", "Champs obligatoires manquants :\n" + "\n".join(missing))
            return
        self.result_text.setPlainText(TEMPLATE.render(values))
        self.status.setText("Configuration générée avec succès")

    def clear_form(self):
        for edit in (*self.edits.values(), self.firmware_path_edit, self.result_text):
            edit.clear()
        self.show_firmware_files()
        self.status.setText("Formulaire effacé")

    def save_config(self):
        save_text(self, self.result_text.toPlainText(), f"cme_config_{datetime.now():%Y%m%d_%H%M%S}.txt")
