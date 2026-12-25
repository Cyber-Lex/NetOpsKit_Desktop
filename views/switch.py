import re

import jinja2
from PyQt5.QtCore import Qt
from PyQt5.QtWidgets import (
    QApplication, QCheckBox, QComboBox, QFormLayout, QGroupBox, QHBoxLayout, QInputDialog, QLabel, QLineEdit, QListWidget,
    QMessageBox, QTabWidget, QTextEdit, QVBoxLayout, QWidget
)

from ui.widgets import button, field, save_text, side_by_side, text_view
from utils.theme_utils import set_state

# Préfixe des ports, modèle, nombres de ports proposés, précision affichée après « ports »
CATALYST = (
    ("Fa0/", "2960", "24 48", ""),
    ("Gi0/", "2960G", "24", " SFP"),
    ("Gi1/0/", "2960S", "24 48", ""),
    ("Gi1/0/", "2960-X", "24 48", ""),
    ("Gi1/0/", "2960-XR", "24 48", ", Layer 3"),
    ("Gi0/", "2960-L", "24 48", ""),
    ("Fa0/", "2960-Plus", "24 48", ""),
    ("Fa0/", "3560", "24 48", ""),
    ("Gi0/", "3560E", "24 48", ""),
    ("Gi0/", "3560G", "24", " SFP"),
    ("Gi0/", "3560X", "24 48", ", Layer 3"),
    ("Gi0/", "3560-CX", "8 12", ", Layer 3"),
    ("Gi1/0/", "3650", "24 48", ", Layer 3"),
    ("Gi1/0/", "3750", "24 48", ", Layer 3"),
    ("Gi1/0/", "3750-E", "24 48", ", Layer 3"),
    ("Gi1/0/", "3750-X", "24 48", ", Layer 3"),
    ("Gi1/0/", "3850", "24 48", ", Layer 3"),
    ("Gi1/1/", "3850", "24", " SFP, Layer 3"),
    ("Gi1/1/", "4500", "24 48", ", Layer 3"),
    ("Te1/1/", "4500-X", "16 24 32 40", " SFP+, Layer 3"),
    ("Te1/1/", "4900M", "8", " SFP+, Layer 3"),
    ("Gi1/1/", "4948", "48", ", Layer 3"),
    ("Gi1/1/", "4948E", "48", ", Layer 3"),
    ("Gi1/1/", "6500", "24 48", ", Layer 3"),
    ("SFP1/1/", "6500", "24", " SFP, Layer 3"),
    ("Gi1/1/", "6800", "24 48", ", Layer 3"),
    ("Te1/1/", "6800", "24", " SFP+, Layer 3"),
    ("Gi1/0/", "9200", "24 48", ""),
    ("SFP1/0/", "9200", "24", " SFP"),
    ("Gi1/0/", "9200L", "24 48", ""),
    ("Gi1/0/", "9300", "24 48", ", Layer 3"),
    ("SFP1/0/", "9300", "24", " SFP, Layer 3"),
    ("Gi1/0/", "9300L", "24 48", ", Layer 3"),
    ("Gi1/0/", "9300X", "24 48", ", Layer 3"),
    ("Gi1/0/", "9400", "24 48", ", Layer 3"),
    ("SFP1/0/", "9400", "24", " SFP, Layer 3"),
    ("Te1/0/", "9500", "16 24 40", " SFP+, Layer 3"),
    ("Hu1/0/", "9500", "24", " QSFP, Layer 3"),
    ("Gi1/0/", "9600", "24 48", ", Layer 3"),
    ("Te1/0/", "9600", "24", " SFP+, Layer 3"),
    ("Gi1/0/", "C9200L-24T-4G", "24", ""),
    ("Gi1/0/", "C9200L-48T-4G", "48", ""),
    ("Gi1/0/", "C9300-24T", "24", ""),
    ("Gi1/0/", "C9300-48T", "48", ""),
    ("Te1/0/", "C9400-LC-24XS", "24", " SFP+"),
    ("Gi1/0/", "C9400-LC-48UX", "48", " MultiGig"),
    ("Te1/0/", "C9500-16X", "16", " SFP+"),
    ("Te1/0/", "C9500-24Y4C", "24", " SFP28"),
    ("Hu1/0/", "C9500-32C", "32", " QSFP"),
    ("Hu1/0/", "C9600-LC-24C", "24", " QSFP"),
    ("Te1/0/", "C9600-LC-48YL", "48", " SFP+"),
    ("Gi0/", "2960C-8TC-L", "8", ""),
    ("Gi0/", "2960C-12PC-L", "12", ""),
    ("Gi0/", "2960C-8PC-L", "8", ""),
    ("Gi0/", "2960C-12TC-L", "12", ""),
    ("Gi0/", "1000", "8 16 24 48", ""),
    ("Gi1/0/", "2960XR", "24 48", ""),
    ("Gi0/", "3560CX", "8 12", ""),
    ("Gi1/0/", "3650-24TD", "24", ""),
    ("Gi1/0/", "3650-48TD", "48", ""),
    ("Gi1/0/", "3850-24T", "24", ""),
    ("Gi1/0/", "3850-48T", "48", ""),
    ("Te1/1/", "4500X-16", "16", ""),
    ("Te1/1/", "4500X-32", "32", ""),
    ("Te1/0/", "9500-40X", "40", ""),
    ("Te1/0/", "9500-24Y4C", "24", " SFP28"),
    ("Te1/0/", "9600-48Y", "48", ""),
)
MODELS_PORTS = {
    f"Cisco Catalyst {model} ({count} ports{detail})": [f"{prefix}{i}" for i in range(1, int(count) + 1)]
    for prefix, model, counts, detail in CATALYST for count in counts.split()
}
DEFAULT_VLANS = {"10": "ADMIN", "20": "PROD", "30": "VOICE"}

TEMPLATE = jinja2.Template("""enable
conf t
hostname {{ hostname }}
{% for vlan in vlans %}
vlan {{ vlan.id }}
name {{ vlan.name }}
{% endfor %}
{% if not cdp %}
no cdp run
{% endif %}
{% if lldp %}
lldp run
{% endif %}
{% if logging %}
logging buffered 16384
logging console informational
{% endif %}
{% if dhcp_snooping %}
ip dhcp snooping
{% for vlan in vlans %}
ip dhcp snooping vlan {{ vlan.id }}
{% endfor %}
{% endif %}
{% if arp_inspection %}
{% for vlan in vlans %}
ip arp inspection vlan {{ vlan.id }}
{% endfor %}
{% endif %}
{% if access_ports_with_vlans %}
{% for port_data in access_ports_with_vlans %}
interface {{ port_data.port }}
 description ACCESS PORT - VLAN {{ port_data.vlan }}
 switchport mode access
 switchport access vlan {{ port_data.vlan }}
{% if port_security %}
 switchport port-security
 switchport port-security mac-address sticky
 switchport port-security violation shutdown
{% endif %}
{% endfor %}
{% endif %}
{% if trunk_ports %}
{% for port in trunk_ports %}
interface {{ port }}
 description TRUNK PORT
 switchport mode trunk
 switchport trunk allowed vlan all
{% if dhcp_snooping %}
 ip dhcp snooping trust
{% endif %}
{% if arp_inspection %}
 ip arp inspection trust
{% endif %}
{% endfor %}
{% endif %}
{% if vlan666_ports %}
{% for port in vlan666_ports %}
interface {{ port }}
 description DISABLED PORT - VLAN 666
 switchport mode access
 switchport access vlan 666
 shutdown
{% endfor %}
{% endif %}
{% if layer3_enabled %}
{{ sdm_command }}
write memory
reload
ip routing
{% endif %}

""")


def is_layer3(model):
    return "Layer 3" in model or "2960-X " in model


def natural_key(port):
    return [int(part) if part.isdigit() else part.lower() for part in re.split(r"(\d+)", port)]


class SwitchConfigWidget(QWidget):
    def __init__(self):
        super().__init__()
        self.selected_access_ports = []  # {"port", "vlan"}
        self.selected_trunk_ports = []
        self.selected_vlan666_ports = []

        tabs = QTabWidget()
        tabs.addTab(self.build_base_tab(), "Base")
        tabs.addTab(self.build_ports_tab(), "Ports")
        tabs.addTab(self.build_advanced_tab(), "Avancée")
        left = QWidget()
        left_layout = QVBoxLayout(left)
        left_layout.setContentsMargins(0, 0, 0, 0)
        left_layout.addWidget(tabs)
        left_layout.addWidget(button("Générer la configuration Switch", self.generate_config, name="generateButton"), 0, Qt.AlignLeft)

        result = QGroupBox("Configuration générée")
        result_layout = QVBoxLayout(result)
        self.result_text = text_view("La configuration générée s'affichera ici.")
        result_layout.addWidget(self.result_text)
        actions = QHBoxLayout()
        actions.addWidget(button("Sauvegarder", self.save_config))
        actions.addWidget(button("Copier", self.copy_to_clipboard))
        actions.addWidget(button("Effacer", self.result_text.clear, "danger"))
        actions.addStretch()
        result_layout.addLayout(actions)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(4, 8, 4, 4)
        layout.addWidget(side_by_side(left, result))

        self.model_combo.currentTextChanged.connect(self.update_model)
        self.update_model(self.model_combo.currentText())

    def build_base_tab(self):
        tab = QWidget()
        layout = QVBoxLayout(tab)
        switch = QGroupBox("Configuration du switch")
        form = QFormLayout(switch)
        self.model_combo = QComboBox()
        self.model_combo.addItems(sorted(MODELS_PORTS))
        self.model_combo.setMaxVisibleItems(15)
        form.addRow("Modèle de switch :", self.model_combo)
        self.hostname_edit = field(form, "Hostname :", "Entrez le hostname du switch")
        layout.addWidget(switch)

        vlans = QGroupBox("Configuration des VLANs")
        vlans_layout = QVBoxLayout(vlans)
        form = QFormLayout()
        self.vlans_edit = QTextEdit()
        self.vlans_edit.setPlaceholderText("Exemple:\n10:ADMIN\n20:VOICE\n30:PROD")
        self.vlans_edit.setToolTip("Un VLAN par ligne, au format ID:Name")
        self.vlans_edit.setMaximumHeight(150)
        form.addRow("VLANs (ID:Name) :", self.vlans_edit)
        vlans_layout.addLayout(form)
        actions = QHBoxLayout()
        actions.addWidget(button("Ajouter VLANs par défaut", self.add_default_vlans))
        actions.addWidget(button("Effacer les VLANs", self.vlans_edit.clear, "danger"))
        actions.addStretch()
        vlans_layout.addLayout(actions)
        layout.addWidget(vlans)
        layout.addStretch()
        return tab

    def build_ports_tab(self):
        tab = QWidget()
        layout = QHBoxLayout(tab)
        available = QVBoxLayout()
        available.addWidget(QLabel("Ports disponibles :"))
        self.ports_list = QListWidget()
        self.ports_list.setSelectionMode(QListWidget.MultiSelection)
        self.ports_list.setMinimumHeight(200)
        available.addWidget(self.ports_list)
        row = QHBoxLayout()
        row.addWidget(button("Tous", self.ports_list.selectAll))
        row.addWidget(button("Aucun", self.ports_list.clearSelection))
        available.addLayout(row)
        row = QHBoxLayout()
        self.filter_edit = QLineEdit()
        self.filter_edit.setPlaceholderText("1-10 ou Gi1/0/1")
        self.filter_edit.returnPressed.connect(self.select_ports)
        row.addWidget(self.filter_edit)
        row.addWidget(button("Filtrer", self.select_ports))
        available.addLayout(row)
        layout.addLayout(available, 1)

        assignment = QVBoxLayout()
        assign = QGroupBox("Assigner les ports sélectionnés")
        assign_layout = QVBoxLayout(assign)
        assigned = QGroupBox("Ports assignés")
        assigned_layout = QVBoxLayout(assigned)
        self.port_displays = {}
        for kind, action, label in (("access", "Assigner en mode Access", "Ports Access :"),
                                    ("trunk", "Assigner en mode Trunk", "Ports Trunk :"),
                                    ("vlan666", "Assigner au VLAN 666", "Ports VLAN 666 :")):
            assign_layout.addWidget(button(action, lambda kind=kind: self.assign_ports(kind)))
            assigned_layout.addWidget(QLabel(label))
            row = QHBoxLayout()
            self.port_displays[kind] = QLineEdit()
            self.port_displays[kind].setReadOnly(True)
            row.addWidget(self.port_displays[kind])
            row.addWidget(button("Retirer", lambda kind=kind: self.release_ports(self.selected_ports(), kind)))
            assigned_layout.addLayout(row)
        assignment.addWidget(assign)
        assignment.addWidget(assigned)
        assignment.addWidget(button("Supprimer tout", self.clear_ports, "danger"), 0, Qt.AlignLeft)
        assignment.addStretch()
        layout.addLayout(assignment, 1)
        return tab

    def build_advanced_tab(self):
        tab = QWidget()
        layout = QVBoxLayout(tab)

        def group(title, *checks):
            box = QGroupBox(title)
            box_layout = QVBoxLayout(box)
            for check in checks:
                box_layout.addWidget(check)
            layout.addWidget(box)
            return box_layout

        self.dhcp_snooping_check = QCheckBox("Activer DHCP Snooping")
        self.arp_inspection_check = QCheckBox("Activer ARP Inspection")
        self.port_security_check = QCheckBox("Activer Port Security sur les ports Access")
        group("Sécurité", self.dhcp_snooping_check, self.arp_inspection_check, self.port_security_check)
        self.layer3_check = QCheckBox("Activer Layer 3 (ip routing)")
        self.layer3_check.clicked.connect(self.explain_layer3)
        self.layer3_indicator = QLabel()
        info = QLabel("Cette option active le routage entre VLANs et les fonctionnalités Layer 3.\nDisponible uniquement sur les modèles compatibles.")
        info.setProperty("role", "hint")
        group("Fonctionnalités Layer 3", self.layer3_check, self.layer3_indicator, info)
        self.cdp_check = QCheckBox("Activer CDP")
        self.lldp_check = QCheckBox("Activer LLDP")
        self.logging_check = QCheckBox("Activer Logging")
        self.cdp_check.setChecked(True)
        self.logging_check.setChecked(True)
        group("Options diverses", self.cdp_check, self.lldp_check, self.logging_check)
        layout.addStretch()
        return tab

    def update_model(self, model):
        """Les ports et la compatibilité Layer 3 dépendent du modèle"""
        self.ports_list.clear()
        self.ports_list.addItems(MODELS_PORTS[model])
        compatible = is_layer3(model)
        self.layer3_indicator.setText("Modèle compatible" if compatible else "Modèle non compatible")
        set_state(self.layer3_indicator, "ok" if compatible else "idle")
        self.layer3_check.setEnabled(compatible)
        if not compatible and self.layer3_check.isChecked():
            self.layer3_check.setChecked(False)
            self.result_text.clear()
            QMessageBox.warning(self, "Modèle incompatible",
                                f"Le modèle '{model}' n'est pas compatible Layer 3.\nLa configuration Layer 3 a été désactivée.")

    def explain_layer3(self, checked):
        if checked:
            QMessageBox.information(self, "Configuration Layer 3",
                                    "La configuration Layer 3 sera générée.\n\n"
                                    "NOTE: Cette configuration nécessitera un redémarrage du switch.\n"
                                    "Les commandes sdm prefer et reload seront exécutées avant l'activation du routage IP.")

    def select_ports(self):
        """Sélectionne une plage (« 1-10 ») ou les ports contenant le texte saisi"""
        text = self.filter_edit.text().strip().lower()
        if not text:
            return
        bounds = re.fullmatch(r"(\d+)\s*-\s*(\d+)", text)
        found = False
        for i in range(self.ports_list.count()):
            item = self.ports_list.item(i)
            if bounds:
                selected = int(bounds[1]) <= int(re.search(r"\d+$", item.text())[0]) <= int(bounds[2])
            else:
                selected = text in item.text().lower()
            item.setSelected(selected)
            found |= selected
        if not found:
            QMessageBox.information(self, "Filtre", "Aucun port ne correspond à ce filtre.")

    def selected_ports(self):
        return [item.text() for item in self.ports_list.selectedItems()]

    def assign_ports(self, kind):
        ports = self.selected_ports()
        if not ports:
            return
        if kind == "access":
            choices = [f"{vlan['id']} - {vlan['name']}" for vlan in self.parse_vlans() if vlan["id"] != "666"]
            if not choices:
                QMessageBox.warning(self, "Erreur", "Aucun VLAN disponible. Veuillez créer des VLANs d'abord.")
                return
            choice, accepted = QInputDialog.getItem(self, "Sélection du VLAN", "VLAN des ports Access sélectionnés :", choices, 0, False)
            if not accepted:
                return
        self.release_ports(ports)
        if kind == "access":
            self.selected_access_ports += [{"port": port, "vlan": choice.split(" - ")[0]} for port in ports]
            self.selected_access_ports.sort(key=lambda entry: natural_key(entry["port"]))
        else:
            assigned = self.selected_trunk_ports if kind == "trunk" else self.selected_vlan666_ports
            assigned += ports
            assigned.sort(key=natural_key)
        self.show_ports()

    def release_ports(self, ports, kind=None):
        """Retire des ports d'une affectation, ou de toutes : un port n'a qu'un rôle"""
        if kind in (None, "access"):
            self.selected_access_ports = [entry for entry in self.selected_access_ports if entry["port"] not in ports]
        if kind in (None, "trunk"):
            self.selected_trunk_ports = [port for port in self.selected_trunk_ports if port not in ports]
        if kind in (None, "vlan666"):
            self.selected_vlan666_ports = [port for port in self.selected_vlan666_ports if port not in ports]
        self.show_ports()

    def clear_ports(self):
        self.ports_list.clearSelection()
        self.selected_access_ports, self.selected_trunk_ports, self.selected_vlan666_ports = [], [], []
        self.show_ports()

    def show_ports(self):
        self.port_displays["access"].setText(", ".join(f"{entry['port']} (VLAN {entry['vlan']})" for entry in self.selected_access_ports))
        self.port_displays["trunk"].setText(", ".join(self.selected_trunk_ports))
        self.port_displays["vlan666"].setText(", ".join(self.selected_vlan666_ports))

    def add_default_vlans(self):
        text = self.vlans_edit.toPlainText().strip()
        known = {line.split(":")[0].strip() for line in text.splitlines()}
        missing = [f"{number}:{name}" for number, name in DEFAULT_VLANS.items() if number not in known]
        self.vlans_edit.setPlainText("\n".join(([text] if text else []) + missing))

    def parse_vlans(self):
        vlans = []
        for line in self.vlans_edit.toPlainText().splitlines():
            number, separator, name = (part.strip() for part in line.partition(":"))
            if separator and number.isdigit() and 1 <= int(number) <= 4094:
                vlans.append({"id": number, "name": name})
        if not any(vlan["id"] == "666" for vlan in vlans):
            vlans.append({"id": "666", "name": "POUBELLE"})
        return vlans

    def generate_config(self):
        model, hostname = self.model_combo.currentText(), self.hostname_edit.text().strip()
        if not hostname:
            QMessageBox.warning(self, "Erreur", "Veuillez définir un hostname pour le switch")
            return
        routing = any(family in model for family in ("3560", "3750", "3850", "4500", "6500", "9300", "9500"))
        self.result_text.setPlainText(TEMPLATE.render(
            hostname=hostname,
            vlans=self.parse_vlans(),
            access_ports_with_vlans=sorted(self.selected_access_ports, key=lambda entry: natural_key(entry["port"])),
            trunk_ports=sorted(self.selected_trunk_ports, key=natural_key),
            vlan666_ports=sorted(self.selected_vlan666_ports, key=natural_key),
            cdp=self.cdp_check.isChecked(),
            lldp=self.lldp_check.isChecked(),
            logging=self.logging_check.isChecked(),
            dhcp_snooping=self.dhcp_snooping_check.isChecked(),
            arp_inspection=self.arp_inspection_check.isChecked(),
            port_security=self.port_security_check.isChecked(),
            layer3_enabled=self.layer3_check.isChecked(),
            sdm_command="sdm prefer routing" if routing else "sdm prefer lanbase-routing",
        ))

    def save_config(self):
        save_text(self, self.result_text.toPlainText(), f"{self.hostname_edit.text().strip() or 'switch'}_config.txt")

    def copy_to_clipboard(self):
        text = self.result_text.toPlainText()
        if text:
            QApplication.clipboard().setText(text)
            QMessageBox.information(self, "Copié", "Configuration copiée dans le presse-papiers.")
