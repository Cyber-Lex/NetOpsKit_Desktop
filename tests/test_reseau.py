"""Transferts, sauvegardes et injections, avec de faux équipements. Lancer : python -m unittest discover tests"""
import io
import os
import pickle
import socket
import struct
import sys
import tempfile
import time
import unittest
from unittest import mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from PyQt5.QtCore import Qt, QTimer
from PyQt5.QtTest import QTest
from PyQt5.QtWidgets import QApplication, QMessageBox

from ui.modern_dialogs import ModernMessageBox
from views import generateur, maj, ssh_connection, sys_log
from views.config_generator_cme import CMEConfigWidget, cisco_mac
from views.supervision import MapUnpickler, SupervisionWidget
from views.switch import SwitchConfigWidget
from views.tftp_server import TFTPServer

app = QApplication.instance() or QApplication([])


class FakeShell:
    """Canal SSH qui répond à chaque commande selon une table"""
    def __init__(self, replies, prompt="R1#"):
        self.replies, self.prompt, self.sent, self.pending = replies, prompt, [], prompt.encode()

    def send(self, text):
        command = text.strip()
        self.sent.append(command)
        reply = next((r for start, r in self.replies.items() if command.startswith(start)), "")
        self.pending += f"{command}\r\n{reply}\r\n{self.prompt}".encode()

    def recv_ready(self):
        return bool(self.pending)

    def recv(self, size):
        data, self.pending = self.pending[:size], self.pending[size:]
        return data

    def settimeout(self, _):
        pass

    def close(self):
        pass


class TFTPTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = os.path.join(tmp.name, "root")
        self.server = TFTPServer("127.0.0.1", 0, self.root, timeout=0.3)
        self.server.start()
        self.addCleanup(self.server.stop)
        self.address = self.server.sock.getsockname()
        self.client = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        self.client.settimeout(3)
        self.addCleanup(self.client.close)

    def request(self, opcode, name, *options):
        fields = [name, "octet", *options]
        self.client.sendto(struct.pack("!H", opcode) + b"".join(f.encode() + b"\0" for f in fields), self.address)
        return self.client.recvfrom(9000)

    def write(self, name, content):
        with open(os.path.join(self.root, name), "wb") as f:
            f.write(content)

    def download(self, name, *options):
        packet, peer = self.request(1, name, *options)
        size, content, block = 512, b"", 1
        if packet[:2] == b"\0\6":
            fields = packet[2:].split(b"\0")
            size = int(dict(zip(fields[::2], fields[1::2])).get(b"blksize", 512))
            self.client.sendto(b"\0\4\0\0", peer)
            packet, peer = self.client.recvfrom(9000)
        while True:
            self.assertEqual(struct.unpack("!HH", packet[:4]), (3, block % 65536))
            content += packet[4:]
            self.client.sendto(b"\0\4" + packet[2:4], peer)
            if len(packet) - 4 < size:
                return content
            block += 1
            packet, peer = self.client.recvfrom(9000)

    def test_lecture_toutes_tailles(self):
        for size in (0, 1, 511, 512, 1024, 5000):  # Multiples exacts : dernier bloc vide obligatoire
            data = os.urandom(size)
            self.write("ios.bin", data)
            self.assertEqual(self.download("ios.bin"), data)
            self.assertEqual(self.download("/ios.bin", "blksize", "1024", "tsize", "0"), data)

    def test_plus_de_65535_blocs(self):
        data = bytes(8 * 65540)
        self.write("gros.bin", data)
        self.assertEqual(self.download("gros.bin", "blksize", "8"), data)

    def test_acces_hors_racine_refuse(self):
        os.makedirs(self.root + "_x")
        with open(self.root + "_x/secret", "w") as f:
            f.write("s")
        for name in ("../root_x/secret", "..\\root_x\\secret", "a/../../root_x/secret"):
            packet, _ = self.request(1, name)
            self.assertEqual(packet[:4], b"\0\5\0\2", name)

    def test_option_vide_ne_bloque_pas(self):
        self.write("f", b"ok")
        self.assertEqual(self.download("f", "", "", "blksize", ""), b"ok")

    def test_ecriture_et_pas_d_ecrasement(self):
        packet, peer = self.request(2, "conf.txt")
        self.assertEqual(packet, b"\0\4\0\0")
        for block, chunk in ((1, b"a" * 512), (2, b"fin")):
            self.client.sendto(struct.pack("!HH", 3, block) + chunk, peer)
            self.assertEqual(self.client.recvfrom(100)[0], struct.pack("!HH", 4, block))
        with open(os.path.join(self.root, "conf.txt"), "rb") as f:
            self.assertEqual(f.read(), b"a" * 512 + b"fin")
        self.assertEqual(self.request(2, "conf.txt")[0][:4], b"\0\5\0\6")

    def test_ecriture_abandonnee_ne_laisse_rien(self):
        self.request(2, "coupe.txt")
        deadline = time.time() + 5
        while os.listdir(self.root) and time.time() < deadline:
            time.sleep(0.05)
        self.assertEqual(os.listdir(self.root), [])

    def test_demande_repetee_et_reste_d_un_transfert_coupe(self):
        self.write("conf.txt.part", b"reste d'une session precedente" * 50)
        packet, peer = self.request(2, "conf.txt")
        self.assertEqual(self.request(2, "conf.txt"), (packet, peer))  # Seul le premier transfert répond
        self.client.sendto(b"\0\3\0\1fin", peer)
        while packet != b"\0\4\0\1":
            packet, _ = self.client.recvfrom(100)
            self.assertNotEqual(packet[:2], b"\0\5")
        with open(os.path.join(self.root, "conf.txt"), "rb") as f:
            self.assertEqual(f.read(), b"fin")

    def test_port_occupe_signale(self):
        with self.assertRaises(OSError):
            TFTPServer("127.0.0.1", self.address[1], self.root).start()


class MiseAJourTest(unittest.TestCase):
    def update(self, copy_reply, stop_on=None):
        shell = FakeShell({
            "show version": "Cisco IOS Software, Version 15.2(4)M3, RELEASE",
            "dir": "100000000 bytes free",
            "copy": copy_reply,
            "reload": "Proceed with reload? [confirm]",
        })
        client = mock.Mock()
        client.invoke_shell.return_value = shell
        worker = maj.IOSUpdateWorker("10.0.0.1", "u", "p", "p", "ios.bin", "10.0.0.2")
        if stop_on:
            worker.signals.update_log.connect(lambda text: stop_on in text and setattr(worker, "stopped", True))
        errors, done = [], []
        worker.signals.error.connect(errors.append)
        worker.signals.finished.connect(lambda: done.append(True))
        with mock.patch.object(maj.paramiko, "SSHClient", return_value=client), mock.patch.object(maj.time, "sleep"):
            worker.run()
        return shell.sent, errors, done

    def test_transfert_reussi_redemarre(self):
        sent, errors, done = self.update("[OK - 5000 bytes]\r\n5000 bytes copied in 1.2 secs")
        self.assertEqual((errors, done), ([], [True]))
        self.assertIn("boot system flash:/ios.bin", sent)
        self.assertIn("reload", sent)

    def test_transfert_echoue_ne_touche_a_rien(self):
        sent, errors, done = self.update("%Error opening tftp://10.0.0.2/ios.bin (Timed out)")
        self.assertEqual((len(errors), done), (1, []))
        for command in ("no boot system", "write memory", "reload"):
            self.assertNotIn(command, sent)


    def test_arret_en_fin_de_copie_n_annonce_pas_de_succes(self):
        for moment in ("Transfert TFTP terminé", "Commande: no boot system"):
            sent, errors, done = self.update("5000 bytes copied in 1.2 secs", moment)
            self.assertEqual((len(errors), done), (1, []), moment)
            self.assertNotIn("reload", sent)


class SauvegardeTest(unittest.TestCase):
    def backup(self, config, folder, ip="10.0.0.1", hostname="R1", prompt="R1#"):
        shell = FakeShell({"show running-config | include": f"hostname {hostname}", "show running-config": config}, prompt)
        recv = shell.recv
        shell.recv = lambda size: recv(min(size, 1000))  # Le réseau livre par petits morceaux
        client = mock.Mock()
        client.invoke_shell.return_value = shell
        worker = generateur.BackupWorker(ip, "u", "p", folder)
        messages = []
        worker.signals.finished.connect(messages.append)
        with mock.patch.object(generateur.paramiko, "SSHClient", return_value=client), \
                mock.patch.object(generateur.time, "sleep"), \
                mock.patch.object(generateur.time, "time", side_effect=iter(range(100000))):
            worker.run()
        files = [os.path.join(d, f) for d, _, names in os.walk(folder) for f in names]
        return messages, files

    def test_config_longue_complete_et_deuxieme_sauvegarde(self):
        config = "interface Vlan1\r\n description fin de ligne\r\n" * 1500 + "end"
        with tempfile.TemporaryDirectory() as folder:
            for _ in range(2):
                messages, files = self.backup(config, folder)
                self.assertTrue(messages[0].startswith("Backup réussi"), messages)
                self.assertEqual(len(files), 1)
            with open(files[0], encoding="utf-8") as f:
                self.assertEqual(f.read().count("interface Vlan1"), 1500)

    def test_config_incomplete_refusee(self):
        with tempfile.TemporaryDirectory() as folder:
            for config, prompt in (("interface Vlan1", ""), ("% Permission denied", "R1#")):
                messages, files = self.backup(config, folder, prompt=prompt)
                self.assertTrue(messages[0].startswith("Erreur"), messages)
                self.assertEqual(files, [])

    def test_nexus_et_asa(self):
        for config in ("interface mgmt0", "names\r\n: end"):
            with tempfile.TemporaryDirectory() as folder:
                messages, files = self.backup(config, folder, prompt="nexus#")
                self.assertTrue(messages[0].startswith("Backup réussi"), messages)

    def test_meme_nom_ou_nom_piege(self):
        with tempfile.TemporaryDirectory() as folder:
            for ip in ("10.0.0.1", "10.0.0.2"):
                files = self.backup("end", folder, ip, "../../x")[1]
            self.assertEqual(len(files), 2)

    def test_une_seule_serie_a_la_fois(self):
        widget = generateur.GenerateurConfigWidget()
        with mock.patch.object(widget.threadpool, "start"), mock.patch.object(QMessageBox, "warning"), \
                mock.patch.object(QMessageBox, "information") as summary:
            self.assertFalse(widget.backups_running())
            widget.start_backups(["10.0.0.1"], "u", "p", "d")
            self.assertTrue(widget.backups_running())
            widget.on_backup_finished("ok")
            self.assertFalse(widget.backups_running())
            self.assertTrue(summary.called)


class InjectionTest(unittest.TestCase):
    def inject(self, prompt="R1#"):
        shell = FakeShell({"hostnam ": "% Invalid input detected at '^' marker."}, prompt)
        client = mock.Mock()
        client.invoke_shell.return_value = shell
        thread = ssh_connection.SSHConfigInjectionThread(client, "hostnam X\n!commentaire\ndescription a#b")
        results = []
        thread.injection_complete.connect(lambda ok, message: results.append((ok, message)))
        with mock.patch.object(ssh_connection.time, "sleep"):
            thread.run()
        return shell.sent, results

    def test_commande_refusee_signalee(self):
        sent, results = self.inject()
        self.assertEqual(sent, ["terminal length 0", "hostnam X", "description a#b"])
        self.assertFalse(results[0][0])
        self.assertIn("1 commande(s) refusée(s)", results[0][1])

    def test_connexion_en_cours_bloque_l_injection(self):
        widget = ssh_connection.SSHConnection()
        widget.host_line.setText("10.0.0.1")
        with mock.patch.object(ssh_connection.SSHConnectThread, "start"):
            widget.ssh_connect()
        self.assertFalse(widget.inject_config_button.isEnabled() or widget.disconnect_button.isEnabled())
        widget.on_ssh_connected(mock.Mock())
        self.assertTrue(widget.inject_config_button.isEnabled() and widget.disconnect_button.isEnabled())

    def test_entree_repond_non_si_demande(self):
        def press_enter():
            QTest.keyClick(app.activeModalWidget(), Qt.Key_Return)
        for default, answer in ((QMessageBox.No, QMessageBox.No), (None, QMessageBox.Yes)):
            QTimer.singleShot(200, press_enter)
            self.assertEqual(ModernMessageBox.question(None, "t", "?", None, default), answer)

    def test_equipement_muet_au_depart(self):
        with mock.patch.object(FakeShell, "recv_ready", return_value=False), \
                mock.patch.object(ssh_connection.SSHConfigInjectionThread, "read_until_prompt", return_value=""):
            self.assertTrue(self.inject()[1][0][0])


class SyslogTest(unittest.TestCase):
    def test_message_multiligne(self):
        self.assertEqual(sys_log.SyslogParser.parse_syslog_message("<189>a\nb"), (23, 5, "a\nb"))

    def test_filtre_ne_perd_pas_les_messages(self):
        table = sys_log.EnhancedLogTable()
        for host in ("10.0.0.1", "10.0.0.2", "10.0.0.1"):
            table.addMessage("t", f"{host}:514", 23, 6, "m")
        counts = []
        for host in ("10.0.0.1", "10.0.0.2", None):
            table.setFilterHost(host)
            counts.append(table.rowCount())
        self.assertEqual(counts, [2, 1, 3])

    def test_reception_reelle_et_redemarrage(self):
        with tempfile.TemporaryDirectory() as folder:
            config = mock.Mock(host="127.0.0.1", port=0, buffer_size=8192, save_logs=True,
                               log_directory=folder, filters={"enabled": False})
            server = sys_log.SyslogServer(config)
            received = []
            server.signals.new_message.connect(lambda *message: received.append(message[-1]))
            for _ in range(2):
                server.start()
                with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as client:
                    for _ in range(3):
                        client.sendto("<134>é".encode(), server.sock.getsockname())
                expected = len(received) + 3
                deadline = time.time() + 5
                while len(received) < expected and time.time() < deadline:
                    app.processEvents()
                    time.sleep(0.01)
                server.stop()
            self.assertEqual(received, ["é"] * 6)
            with open(os.path.join(folder, os.listdir(folder)[0]), encoding="utf-8") as f:
                self.assertEqual(len(f.readlines()), 6)


class ConfigurationTest(unittest.TestCase):
    def test_adresse_mac_cisco(self):
        for mac in ("AA:BB:CC:DD:EE:FF", "aa-bb-cc-dd-ee-ff", "aabb.ccdd.eeff"):
            self.assertEqual(cisco_mac(mac), "aabb.ccdd.eeff")
        self.assertEqual(cisco_mac(""), "")

    def test_confiance_dhcp_sur_les_trunks_seulement(self):
        widget = SwitchConfigWidget()
        widget.hostname_edit.setText("SW1")
        widget.selected_access_ports = [{"port": "Gi0/1", "vlan": "10"}]
        widget.selected_trunk_ports = ["Gi0/24"]
        widget.dhcp_snooping_check.setChecked(True)
        widget.arp_inspection_check.setChecked(True)
        widget.generate_config()
        access, trunk = widget.result_text.toPlainText().split("interface Gi0/24")
        self.assertNotIn("trust", access)
        self.assertIn("ip dhcp snooping trust", trunk)
        self.assertIn("ip arp inspection trust", trunk)

    def test_dossier_de_donnees_inaccessible(self):
        with mock.patch("views.supervision.os.makedirs", side_effect=PermissionError):
            widget = SupervisionWidget()
        widget.auto_save()

    def test_carte_piegee_refusee(self):
        class Piege:
            def __reduce__(self):
                return os.system, ("false",)
        with self.assertRaises(pickle.UnpicklingError):
            MapUnpickler(io.BytesIO(pickle.dumps({"equipment": Piege()}))).load()

    def test_generation_cme_sans_firmware_externe(self):
        widget = CMEConfigWidget()
        for field, value in (("loopback_interface", "10.0.0.1"), ("source_address", "10.0.0.1"),
                             ("translation_value", "861105"), ("dhcp_network", "10.1.0.0 255.255.0.0"),
                             ("dhcp_default_router", "10.1.0.254"), ("session_target", "10.9.9.9"),
                             ("pool_mac_addresses", "AA:BB:CC:DD:EE:FF")):
            getattr(widget, field + "_edit").setText(value)
        with mock.patch.object(QMessageBox, "critical") as critical, mock.patch.object(QMessageBox, "warning") as warning:
            widget.generateConfig()
        self.assertFalse(critical.called or warning.called, (critical.call_args, warning.call_args))
        config = widget.result_text.toPlainText()
        for line in ("bind all source-interface Loopback10", "id mac aabb.ccdd.eeff",
                     r"rule 1 /^2\(....\)/ /861105\1/", r"rule 1 /^861105\(....\)/ /2\1/"):
            self.assertIn(line, config)


if __name__ == "__main__":
    unittest.main()
