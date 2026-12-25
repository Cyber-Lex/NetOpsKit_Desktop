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

from services import ios_update, maintenance, syslog_server
from services.tftp_server import TFTPServer
from ui.dialogs import MessageBox
from views import ssh_connection
from views.cme_config import CMEConfigWidget, cisco_mac
from views.maintenance import MaintenanceWidget
from views.supervision import MapUnpickler, SupervisionWidget
from views.switch_config import SwitchConfigWidget
from views.syslog import LogTable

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
        worker = ios_update.IOSUpdateWorker("10.0.0.1", "u", "p", "p", "ios.bin", "10.0.0.2")
        if stop_on:
            worker.signals.update_log.connect(lambda text: stop_on in text and setattr(worker, "stopped", True))
        errors, done = [], []
        worker.signals.error.connect(errors.append)
        worker.signals.finished.connect(lambda: done.append(True))
        with mock.patch.object(ios_update.paramiko, "SSHClient", return_value=client), mock.patch.object(ios_update.time, "sleep"):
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
        worker = maintenance.BackupWorker(ip, "u", "p", folder)
        messages = []
        worker.signals.finished.connect(messages.append)
        with mock.patch.object(maintenance.paramiko, "SSHClient", return_value=client), \
                mock.patch.object(maintenance.time, "sleep"), \
                mock.patch.object(maintenance.time, "time", side_effect=iter(range(100000))):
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
        widget = MaintenanceWidget()
        with mock.patch.object(widget.threadpool, "start"), mock.patch.object(QMessageBox, "warning"), \
                mock.patch.object(QMessageBox, "information") as summary:
            self.assertFalse(widget.backups_running())
            widget.start_backups(["10.0.0.1"], "u", "p", "d")
            self.assertTrue(widget.backups_running())
            widget.on_backup_finished("ok")
            self.assertFalse(widget.backups_running())
            self.assertTrue(summary.called)


class ReinitialisationTest(unittest.TestCase):
    def reset(self, device_type, replies):
        shell = FakeShell(replies)
        client = mock.Mock()
        client.invoke_shell.return_value = shell
        worker = maintenance.ResetWorker("10.0.0.1", "u", "p", device_type)
        messages = []
        worker.signals.finished.connect(messages.append)
        with mock.patch.object(maintenance.paramiko, "SSHClient", return_value=client), mock.patch.object(maintenance.time, "sleep"):
            worker.run()
        client.close.assert_called_once()
        return shell.sent, messages[0]

    def test_reussite_annoncee_seulement_si_le_redemarrage_est_confirme(self):
        replies = {"erase": "Continue? [confirm]", "reload": "Proceed with reload? [confirm]"}
        sent, message = self.reset("Switch", replies)
        self.assertEqual(sent, ["delete vlan.dat", "erase startup-config", "", "reload", ""])
        self.assertTrue(message.startswith("Réinitialisation réussie"))
        self.assertTrue(self.reset("Routeur", {"reload": "% refusé"})[1].startswith("Erreur"))


class ConnexionSSHTest(unittest.TestCase):
    def test_connexion_en_cours_bloque_l_injection(self):
        widget = ssh_connection.SSHConnection()
        widget.host_line.setText("10.0.0.1")
        with mock.patch.object(ssh_connection.SSHConnectThread, "start"):
            widget.open_connection()
        self.assertFalse(widget.inject_config_button.isEnabled() or widget.disconnect_button.isEnabled())
        widget.on_connected(mock.Mock())
        self.assertTrue(widget.inject_config_button.isEnabled() and widget.disconnect_button.isEnabled())

    def test_entree_repond_non_si_demande(self):
        def press_enter():
            QTest.keyClick(app.activeModalWidget(), Qt.Key_Return)
        for default, answer in ((QMessageBox.No, QMessageBox.No), (None, QMessageBox.Yes)):
            QTimer.singleShot(200, press_enter)
            self.assertEqual(MessageBox.question(None, "t", "?", None, default), answer)


class PlanificationTest(unittest.TestCase):
    def test_premiere_execution_respectee(self):
        manager = maintenance.ScheduleManager(print)
        past, future = "2020-01-01 00:00:00", "2999-01-01 00:00:00"
        for name, enabled, date in (("due", True, past), ("future", True, future), ("off", False, past)):
            manager.add_task(maintenance.ScheduledTask(name, "backup", ["10.0.0.1"], "daily", 1, "d", "u", "p", enabled, None, date))
        with mock.patch.object(maintenance, "BackupWorker") as worker:
            manager.run_due_tasks()
            manager.run_due_tasks()  # Déjà faite : pas avant demain
        self.assertEqual(worker.call_count, 1)
        self.assertIsNone(manager.tasks["future"].last_run)

    def test_taches_conservees_mot_de_passe_au_coffre(self):
        vault = {}
        keyring = mock.Mock(set_password=lambda s, u, p: vault.update({u: p}), get_password=lambda s, u: vault.get(u),
                            delete_password=lambda s, u: vault.pop(u))
        with tempfile.TemporaryDirectory() as folder, mock.patch.object(maintenance, "keyring", keyring):
            path = os.path.join(folder, "taches.json")
            manager = maintenance.ScheduleManager(print, path)
            for name in ("a", "b"):
                manager.add_task(maintenance.ScheduledTask(name, "backup", ["10.0.0.1"], "daily", 1, "d", "u", "s3cret", True, None, "2999-01-01 00:00:00"))
            with open(path, encoding="utf-8") as f:
                self.assertNotIn("s3cret", f.read())
            manager.remove_task("b")
            self.assertEqual(vault, {"a": "s3cret"})
            task, = maintenance.ScheduleManager(print, path).get_all_tasks()
            self.assertEqual((task.password, task.enabled, task.device_ips), ("s3cret", True, ["10.0.0.1"]))
            vault.clear()  # Coffre vidé : ne pas se connecter sans mot de passe
            logs = []
            task, = maintenance.ScheduleManager(logs.append, path).get_all_tasks()
            self.assertFalse(task.enabled)
            self.assertEqual(len(logs), 1)

    def test_fichier_illisible_conserve(self):
        with tempfile.TemporaryDirectory() as folder:
            path = os.path.join(folder, "taches.json")
            with open(path, "w") as f:
                f.write("{abîmé")
            manager = maintenance.ScheduleManager(lambda message: None, path)
            manager.save()
            self.assertEqual(manager.get_all_tasks(), [])
            with open(path + ".illisible") as f:
                self.assertEqual(f.read(), "{abîmé")


class SyslogTest(unittest.TestCase):
    def test_message_multiligne(self):
        self.assertEqual(syslog_server.parse_syslog_message("<189>a\nb"), (23, 5, "a\nb"))

    def test_filtre_ne_perd_pas_les_messages(self):
        table = LogTable()
        for host in ("10.0.0.1", "10.0.0.2", "10.0.0.1"):
            table.add_message("t", f"{host}:514", 23, 6, "m")
        counts = []
        for host in ("10.0.0.1", "10.0.0.2", None):
            table.show_host(host)
            counts.append(table.rowCount())
        self.assertEqual(counts, [2, 1, 3])

    def test_reception_reelle_et_redemarrage(self):
        with tempfile.TemporaryDirectory() as folder:
            config = mock.Mock(host="127.0.0.1", port=0, save_logs=True, log_directory=folder)
            server = syslog_server.SyslogServer(config)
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

    def test_ports_du_modele_choisi(self):
        widget = SwitchConfigWidget()
        for model, count, last in (("Cisco Catalyst 1000 (8 ports)", 8, "Gi0/8"), ("Cisco Catalyst 9300 (48 ports, Layer 3)", 48, "Gi1/0/48")):
            widget.model_combo.setCurrentText(model)
            self.assertEqual((widget.ports_list.count(), widget.ports_list.item(count - 1).text()), (count, last))

    def test_carte_relue_a_l_identique(self):
        def content(board):
            return ([(e.id, e.name, e.ip, e.kind, e.notes, e.pos().x()) for e in board.equipment_items.values()],
                    [(line.start.id, line.end.id) for line in board.connection_lines.values()])
        with tempfile.TemporaryDirectory() as folder, mock.patch.object(SupervisionWidget, "setup_auto_save"), \
                mock.patch.object(SupervisionWidget, "ping_equipment"):
            path = os.path.join(folder, "carte.netmap")
            board, copy = SupervisionWidget(), SupervisionWidget()
            router = board.place_equipment("R1", "10.0.0.1", "Routeur", 10, 20)
            router.notes = "baie 3"
            board.add_line(router, board.place_equipment("SW1", "10.0.0.2", "Switch L3", 300, 20))
            board.save_map(path)
            self.assertTrue(copy.load_map(path))
            self.assertEqual(content(copy), content(board))
            board.remove_equipment(router)
            self.assertEqual((len(board.equipment_items), board.connection_lines), (1, {}))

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
            widget.edits[field].setText(value)
        with mock.patch.object(QMessageBox, "critical") as critical, mock.patch.object(QMessageBox, "warning") as warning:
            widget.generate_config()
        self.assertFalse(critical.called or warning.called, (critical.call_args, warning.call_args))
        config = widget.result_text.toPlainText()
        for line in ("bind all source-interface Loopback10", "id mac aabb.ccdd.eeff",
                     r"rule 1 /^2\(....\)/ /861105\1/", r"rule 1 /^861105\(....\)/ /2\1/"):
            self.assertIn(line, config)


if __name__ == "__main__":
    unittest.main()
