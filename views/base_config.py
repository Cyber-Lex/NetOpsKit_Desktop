from datetime import datetime

import jinja2
from PyQt5.QtCore import QSettings
from PyQt5.QtWidgets import (
    QApplication, QCheckBox, QComboBox, QFormLayout, QGroupBox, QHBoxLayout, QLabel, QMessageBox, QTabWidget, QTextEdit,
    QVBoxLayout, QWidget
)

from ui.widgets import button, field, save_text, side_by_side, text_view

TEMPLATE = jinja2.Template("""
enable
clock set {{ current_time }}

conf t
hostname {{ hostname }}
enable secret {{ enable_secret }}
username {{ username }} privilege 15 secret {{ user_secret }}
{% if disable_cdp %}
no cdp run
{% endif %}
{% if disable_domain_lookup %}
no ip domain-lookup
{% endif %}
{% if disable_http %}
no ip http server
no ip http secure-server
ip scp server enable
{% endif %}

line con 0
 login local
 logging synchronous

line vty 0 4
 transport input ssh
 transport output ssh
 login local
 exec-timeout 5 0
 crypto key generate rsa label {{ rsa_label }} modulus {{ rsa_size }}
 ip ssh version {{ ssh_version }}

line vty 5 15
 transport input none
 transport output none
 exec-timeout 0 1


banner motd ^
{{ banner_text }}
^
""")


class BaseConfigWidget(QWidget):
    def __init__(self):
        super().__init__()
        self.settings = QSettings("NetTools", "ConfigGenerator")
        tabs = QTabWidget()

        basic = QWidget()
        basic_layout = QVBoxLayout(basic)
        device = QGroupBox("EAR")
        form = QFormLayout(device)
        self.hostname_line = field(form, "Hostname :")
        self.enable_secret_line = field(form, "Enable Secret :", password=True)
        basic_layout.addWidget(device)
        account = QGroupBox("Authentification")
        form = QFormLayout(account)
        self.username_line = field(form, "Username :")
        self.user_secret_line = field(form, "User Secret :", password=True)
        self.rsa_label_line = field(form, "RSA Label :")
        basic_layout.addWidget(account)
        basic_layout.addStretch()
        tabs.addTab(basic, "Base")

        advanced = QWidget()
        advanced_layout = QVBoxLayout(advanced)
        security = QGroupBox("Sécurité")
        form = QFormLayout(security)
        self.ssh_version_combo = QComboBox()
        self.ssh_version_combo.addItems(["2", "1 2"])
        form.addRow("Version SSH :", self.ssh_version_combo)
        self.disable_cdp = QCheckBox("Désactiver CDP")
        self.disable_http = QCheckBox("Désactiver les serveurs HTTP/HTTPS")
        self.disable_domain_lookup = QCheckBox("Désactiver la recherche de domaine")
        for check in (self.disable_cdp, self.disable_http, self.disable_domain_lookup):
            form.addRow("", check)
        advanced_layout.addWidget(security)
        banner = QGroupBox("Bannière MOTD")
        self.banner_text = QTextEdit()
        self.banner_text.setPlaceholderText("Saisissez votre bannière MOTD personnalisée...")
        QVBoxLayout(banner).addWidget(self.banner_text)
        advanced_layout.addWidget(banner)
        tabs.addTab(advanced, "Avancée")

        left = QWidget()
        left_layout = QVBoxLayout(left)
        left_layout.setContentsMargins(0, 0, 0, 0)
        left_layout.addWidget(tabs)
        actions = QHBoxLayout()
        actions.addWidget(button("Générer la configuration", self.generate_config, name="generateButton"))
        actions.addStretch()
        left_layout.addLayout(actions)

        result = QGroupBox("Configuration générée")
        result_layout = QVBoxLayout(result)
        self.result_text = text_view("La configuration générée s'affichera ici.")
        result_layout.addWidget(self.result_text)
        actions = QHBoxLayout()
        actions.addWidget(button("Sauvegarder", self.save_config))
        actions.addWidget(button("Copier", self.copy_to_clipboard))
        actions.addWidget(button("Effacer", self.clear_config, "danger"))
        actions.addStretch()
        result_layout.addLayout(actions)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(4, 8, 4, 4)
        layout.addWidget(side_by_side(left, result), 1)
        self.status_bar = QLabel("Prêt")
        layout.addWidget(self.status_bar)

        # Réglages conservés d'une session à l'autre, jamais les secrets
        self.saved_lines = {"last_hostname": self.hostname_line, "last_username": self.username_line, "last_rsa_label": self.rsa_label_line}
        self.saved_checks = {"last_disable_cdp": self.disable_cdp, "last_disable_http": self.disable_http,
                             "last_disable_domain_lookup": self.disable_domain_lookup}
        for key, line in self.saved_lines.items():
            line.setText(self.settings.value(key, ""))
        for key, check in self.saved_checks.items():
            check.setChecked(self.settings.value(key, True, type=bool))
        self.ssh_version_combo.setCurrentText(self.settings.value("last_ssh_version", "2"))
        self.banner_text.setPlainText(self.settings.value("last_banner_text", ""))

    def save_current_settings(self):
        for key, line in self.saved_lines.items():
            self.settings.setValue(key, line.text())
        for key, check in self.saved_checks.items():
            self.settings.setValue(key, check.isChecked())
        self.settings.setValue("last_ssh_version", self.ssh_version_combo.currentText())
        self.settings.setValue("last_banner_text", self.banner_text.toPlainText())

    def generate_config(self):
        for label, line in (("Hostname", self.hostname_line), ("Enable Secret", self.enable_secret_line),
                            ("Username", self.username_line), ("User Secret", self.user_secret_line),
                            ("RSA Label", self.rsa_label_line)):
            if not line.text().strip():
                QMessageBox.warning(self, "Erreur", f"Le champ {label} est obligatoire.")
                line.setFocus()
                return
        self.result_text.setPlainText(TEMPLATE.render(
            current_time=datetime.now().strftime("%H:%M:%S %b %d %Y"),
            hostname=self.hostname_line.text(),
            enable_secret=self.enable_secret_line.text(),
            username=self.username_line.text(),
            user_secret=self.user_secret_line.text(),
            rsa_label=self.rsa_label_line.text(),
            rsa_size=2048,
            ssh_version=self.ssh_version_combo.currentText(),
            disable_cdp=self.disable_cdp.isChecked(),
            disable_http=self.disable_http.isChecked(),
            disable_domain_lookup=self.disable_domain_lookup.isChecked(),
            banner_text=self.banner_text.toPlainText(),
        ))
        self.status_bar.setText("Configuration générée avec succès.")

    def save_config(self):
        hostname = self.hostname_line.text().strip()
        path = save_text(self, self.result_text.toPlainText(), f"{hostname}_config.txt" if hostname else "config.txt")
        if path:
            self.status_bar.setText(f"Configuration sauvegardée dans {path}")

    def copy_to_clipboard(self):
        text = self.result_text.toPlainText()
        if text:
            QApplication.clipboard().setText(text)
        self.status_bar.setText("Configuration copiée dans le presse-papiers." if text else "Aucune configuration à copier.")

    def clear_config(self):
        for widget in (self.hostname_line, self.enable_secret_line, self.username_line, self.user_secret_line,
                       self.rsa_label_line, self.result_text):
            widget.clear()
        self.status_bar.setText("Tous les champs ont été effacés.")
