"""Injection de configurations, face à un routeur simulé. Lancer : python -m unittest discover tests"""
import os
import sys
import tempfile
import unittest
from unittest import mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path[:0] = [ROOT, os.path.join(ROOT, "tests")]

from PyQt5.QtWidgets import QApplication

from faux_routeur import FauxRouteur, longue_config
from views.config_base import BaseConfigWidget
from views.serial_connection import ConfigInjectionThread
from views.ssh_connection import SSHConfigInjectionThread
from worker.config_injection import ConfigInjector, read_config_file, split_config

app = QApplication.instance() or QApplication([])


def inject(router, config, ssh=True, stop_at=None):
    if ssh:
        client = mock.Mock()
        client.invoke_shell.return_value = router
        thread = SSHConfigInjectionThread(client, config)
    else:
        thread = ConfigInjectionThread(router, config)
    results = []
    thread.injection_complete.connect(lambda ok, message: results.append((ok, message)))
    if stop_at:
        thread.progress_update.connect(lambda sent, _: sent == stop_at and thread.stop())
    thread.run()
    assert len(results) == 1, results
    return results[0]


class InjectionTest(unittest.TestCase):
    def test_longue_config_arrive_entiere_et_dans_l_ordre(self):
        config = longue_config(150)
        for ssh in (True, False):
            router = FauxRouteur(slow={"hostname": 0.8})  # Plus lent que l'ancien délai
            ok, message = inject(router, config, ssh)
            self.assertTrue(ok, message)
            self.assertEqual(router.lost, 0)
            self.assertEqual(router.config, [line.strip() for line in config.splitlines()[2:]])
            self.assertEqual(router.mode, "#")

    def test_configure_terminal_ajoute_seulement_si_besoin(self):
        for mode, config, expected in (("#", "vlan 10", ["conf", "vlan 10", "end"]),
                                       ("(config)#", "vlan 10", ["vlan 10", "end"]),
                                       ("(config)#", "conf t\nvlan 10\nend", ["end", "conf t", "vlan 10", "end"])):
            router = FauxRouteur(mode)
            self.assertTrue(inject(router, config)[0])
            sent = [c for c in router.received if not c.startswith("terminal")]
            self.assertEqual([c.replace("configure terminal", "conf") for c in sent], expected)

    def test_banniere_gardee_telle_quelle(self):
        router = FauxRouteur()
        ok, message = inject(router, "conf t\nbanner motd ^\n\n! Acces reserve #\nR1#\n^\nvlan 10", ssh=False)
        self.assertTrue(ok, message)
        self.assertEqual(router.config, ["\n! Acces reserve #\nR1#\n^", "vlan 10"])

    def test_commandes_refusees_avec_leur_ligne(self):
        ok, message = inject(FauxRouteur(), "conf t\nvlan 10\nrefuse moi\nvlan 20")
        self.assertFalse(ok)
        self.assertIn("1 commande(s) refusée(s)", message)
        self.assertIn("ligne 3 : refuse moi", message)

    def test_questions(self):
        key = "crypto key generate rsa label X modulus 2048"
        for answer, expected in (("", "yes"), ("\nno", "no")):
            router = FauxRouteur()
            ok, message = inject(router, f"conf t\n{key}\n{key}{answer}\nvlan 10")
            self.assertTrue(ok, message)
            self.assertIn(f"réponse:{expected}", router.received)
            self.assertNotIn("no", router.config)
            self.assertEqual(router.config[-1], "vlan 10")

    def test_reload_jamais_confirme(self):
        router = FauxRouteur()
        ok, message = inject(router, "conf t\nvlan 10\nend\nreload\nconf t\nvlan 20", ssh=False)
        self.assertFalse(ok)
        self.assertIn("ligne 4", message)
        self.assertNotIn("réponse:", router.received)
        self.assertNotIn("vlan 20", router.config)

    def test_routeur_neuf(self):
        router = FauxRouteur(question="Would you like to enter the initial configuration dialog? [yes/no]: ")
        with mock.patch.object(ConfigInjector, "PROMPT_TIMEOUT", 1):
            ok, message = inject(router, "vlan 10", ssh=False)
        self.assertTrue(ok, message)

    def test_equipement_muet_ou_mode_non_privilegie(self):
        router = FauxRouteur(slow={"": 60})
        with mock.patch.object(ConfigInjector, "PROMPT_TIMEOUT", 0.2):
            ok, message = inject(router, "vlan 10")
        self.assertFalse(ok)
        self.assertIn("prompt", message)
        router = FauxRouteur(">")
        ok, message = inject(router, "conf t\nvlan 10")
        self.assertFalse(ok)
        self.assertIn("mode privilégié", message)
        self.assertEqual(router.config, [])

    def test_silence_connexion_coupee_et_arret(self):
        with mock.patch.object(ConfigInjector, "SILENCE", 0.5):
            ok, message = inject(FauxRouteur(slow={"vlan 20": 60}), "conf t\nvlan 10\nvlan 20\nvlan 30")
        self.assertFalse(ok)
        self.assertIn("ligne 3", message)

        router = FauxRouteur()
        handle = router.handle
        router.handle = lambda line: (router.close(), "")[1] if line == "vlan 20" else handle(line)
        ok, message = inject(router, "conf t\nvlan 10\nvlan 20")
        self.assertFalse(ok)
        self.assertIn("coupée", message)

        router = FauxRouteur()
        ok, message = inject(router, "conf t\nvlan 10\nvlan 20", stop_at=2)
        self.assertEqual((ok, router.config), (False, ["vlan 10"]))
        self.assertIn("interrompue", message)

    def test_decoupage(self):
        blocks = split_config("Building configuration...\n!\nbanner login ^C\nA\n^C\nbanner motd #court#\n"
                              " certificate self-signed 01\n  3082 0A0B\n  quit\nend")
        self.assertEqual([(n, len(lines)) for n, lines in blocks], [(3, 3), (6, 1), (7, 3), (10, 1)])
        self.assertEqual(len(split_config("banner motd ^Chez nous\nfin^\nend")), 2)
        with self.assertRaisesRegex(ValueError, "ligne 2"):
            split_config("conf t\nbanner motd ^\nsans fin")

    def test_lecture_utf8_et_windows(self):
        with tempfile.TemporaryDirectory() as folder:
            path = os.path.join(folder, "c.txt")
            for encoding in ("utf-8", "utf-8-sig", "cp1252"):
                with open(path, "w", encoding=encoding) as f:
                    f.write("description été")
                self.assertEqual(read_config_file(path), "description été")

    def test_config_de_base_generee_s_injecte(self):
        widget = BaseConfigWidget()
        for name in ("hostname", "enable_secret", "username", "user_secret", "rsa_label"):
            getattr(widget, name + "_line").setText("X1")
        widget.disable_http.setChecked(True)
        with mock.patch("views.config_base.QMessageBox"):
            widget.generate_config()
        config = widget.result_text.toPlainText()
        self.assertIn("modulus 2048", config)
        self.assertIn("ip scp server enable", config)
        router = FauxRouteur()
        ok, message = inject(router, config, ssh=False)
        self.assertTrue(ok, message)
        self.assertEqual(router.hostname, "X1")
