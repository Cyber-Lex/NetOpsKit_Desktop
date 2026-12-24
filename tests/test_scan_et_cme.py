"""Non-régression des 10 bugs de la revue V1.2. Lancer : python -m unittest discover tests"""
import os
import pickle
import sys
import tempfile
import threading
import time
import unittest
from unittest import mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from PyQt5.QtCore import Qt
from PyQt5.QtTest import QTest
from PyQt5.QtWidgets import QApplication, QLineEdit, QMessageBox

from views.config_generator_cme import CMEConfigWidget
from views.supervision import SupervisionWidget
from worker import supervision_worker
from worker.supervision_worker import ScanNetworkWorker

app = QApplication.instance() or QApplication([])


def wait_until(condition, timeout=5):
    end = time.time() + timeout
    while not condition() and time.time() < end:
        app.processEvents()
        time.sleep(0.005)
    return condition()


class SupervisionTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.map_path = os.path.join(tmp.name, "autosave.netmap")

        # Ne jamais toucher à la vraie carte, ni au réseau, ni ouvrir de boîte modale
        def fake_auto_save(widget):
            widget.auto_save_path = self.map_path

        for target, name, new in (
            (SupervisionWidget, "setup_auto_save", fake_auto_save),
            (SupervisionWidget, "setup_timers", lambda widget: None),
            (SupervisionWidget, "ping_equipment", lambda widget, equipment: None),
        ):
            self.patch(target, name, new)
        self.warning = self.patch(QMessageBox, "warning", mock.Mock())
        self.critical = self.patch(QMessageBox, "critical", mock.Mock())
        self.widget = SupervisionWidget()
        self.addCleanup(self.widget.threadpool.waitForDone)

    def patch(self, target, name, new):
        patcher = mock.patch.object(target, name, new)
        self.addCleanup(patcher.stop)
        return patcher.start()

    def dialog(self, devices):
        dialog = self.widget.ModernScanResultsDialog(self.widget, devices)
        self.addCleanup(dialog.deleteLater)
        return dialog

    def scanned_ips(self, text):
        ips = []
        self.patch(self.widget, "show_scan_results_dialog", mock.Mock())
        self.patch(supervision_worker, "ping", lambda ip, timeout: (ips.append(ip), (False, 0))[1])
        self.widget.ip_edit.setText(text)
        self.widget.start_network_discovery()
        wait_until(self.widget.scan_button.isEnabled)
        return ips

    def test_01_ajout_sauvegarde_immediatement(self):
        self.assertTrue(self.widget.add_selected_device("10.0.0.1", "srv", "PC"))
        with open(self.map_path, "rb") as f:
            saved = pickle.load(f)
        self.assertEqual([e["ip"] for e in saved["equipment"].values()], ["10.0.0.1"])

    def test_02_scan_annule_ignore(self):
        release = threading.Event()
        self.addCleanup(release.set)
        started = threading.Event()

        def slow_ping(ip, timeout):
            started.set()
            release.wait(5)
            return True, 1

        self.patch(supervision_worker, "ping", slow_ping)
        self.patch(supervision_worker.socket, "gethostbyaddr", mock.Mock(side_effect=OSError))
        show = self.patch(self.widget, "show_scan_results_dialog", mock.Mock())
        self.widget.ip_edit.setText("10.0.0.0/30")
        self.widget.start_network_discovery()
        self.assertTrue(started.wait(5))
        self.widget.cancel_network_scan()
        release.set()
        self.widget.threadpool.waitForDone()
        app.processEvents()
        show.assert_not_called()

    def test_02_signaux_deja_en_file_ignores(self):
        self.patch(supervision_worker, "ping", lambda ip, timeout: (True, 1))
        self.patch(supervision_worker.socket, "gethostbyaddr", mock.Mock(side_effect=OSError))
        show = self.patch(self.widget, "show_scan_results_dialog", mock.Mock())
        self.widget.ip_edit.setText("10.0.0.0/30")
        self.widget.start_network_discovery()
        # Le worker a fini, ses signaux attendent dans la file de l'interface
        self.widget.threadpool.waitForDone()
        self.widget.cancel_network_scan()
        app.processEvents()
        show.assert_not_called()
        self.assertEqual(self.widget.discovered_devices, {})

    def test_03_entree_ne_ferme_pas_la_recherche(self):
        dialog = self.dialog({"10.0.0.1": "srv|"})
        dialog.show()
        QTest.keyClick(dialog.findChild(QLineEdit), Qt.Key_Return)
        self.assertTrue(dialog.isVisible())

    def test_04_prefixe_court(self):
        for text in ("192.168.1", "192.168.1."):
            with self.subTest(text):
                ips = self.scanned_ips(text)
                self.assertEqual(len(ips), 254)
                self.assertIn("192.168.1.254", ips)

    def test_04_autres_saisies(self):
        self.assertEqual(self.scanned_ips("10.0.0.5"), ["10.0.0.5"])
        self.assertEqual(sorted(self.scanned_ips("10.0.0.0/30")), ["10.0.0.1", "10.0.0.2"])
        self.warning.assert_not_called()
        self.assertEqual(self.scanned_ips("192.168.300"), [])
        self.warning.assert_called_once()

    def test_05_recherche_par_ip(self):
        dialog = self.dialog({"10.0.0.1": "a|", "10.0.0.2": "b|"})
        dialog.filter_table("10.0.0.1")
        self.assertEqual([dialog.table.isRowHidden(r) for r in (0, 1)], [False, True])

    def test_06_ajoute_seulement_si_reussi(self):
        dialog = self.dialog({"10.0.0.1": "a|", "10.0.0.2": "b|"})
        self.widget.add_selected_device("10.0.0.1", "a", "PC")
        dialog.add_device(0)  # doublon
        self.assertTrue(dialog.table.cellWidget(0, 3).isEnabled())
        with mock.patch("views.supervision.EquipmentItem", side_effect=RuntimeError("boum")):
            dialog.add_device(1)
        self.assertTrue(dialog.table.cellWidget(1, 3).isEnabled())
        self.critical.assert_called_once()
        dialog.add_device(1)
        self.assertEqual(dialog.table.cellWidget(1, 3).text(), "✓ Ajouté")

    def test_07_noms_distincts_sans_dns(self):
        for ip in ("10.0.0.1", "10.0.1.1"):
            self.widget.add_selected_device(ip, "Inconnu", "PC")
        self.assertEqual([e.name for e in self.widget.equipment_items.values()],
                         ["Device_10.0.0.1", "Device_10.0.1.1"])

    def test_08_fin_de_scan_sans_erreur(self):
        self.widget.discovered_devices = {"10.0.0.1": "a|"}
        self.patch(self.widget, "show_scan_results_dialog",
                   lambda devices: self.widget.on_scan_dialog_closed(mock.Mock()))
        with self.assertLogs("SupervisionApp", "INFO") as logs:
            self.widget.on_scan_finished()
        self.assertIn("1 appareils découverts", logs.output[-1])


class WorkerTest(unittest.TestCase):
    def test_09_progression_suit_les_pings(self):
        done, seen = [], []

        def slow_ping(ip, timeout):
            time.sleep(0.01)
            done.append(ip)
            return False, 0

        worker = ScanNetworkWorker("10.0.0.0/24")
        worker.signals.progress.connect(lambda current, total: seen.append((current, total, len(done))))
        with mock.patch.object(supervision_worker, "ping", slow_ping):
            worker.run()
        self.assertEqual(seen[-1][:2], (254, 254))
        for current, _, finished in seen:
            self.assertLessEqual(current, finished)


class CMETest(unittest.TestCase):
    def test_10_max_pool_vide_vaut_la_valeur_suggeree(self):
        widget = CMEConfigWidget()
        widget.getDataFromUI()
        self.assertEqual(widget.config_data.telephony["max_pool"], 5)
        self.assertEqual(widget.max_pool_edit.placeholderText(), "5")


if __name__ == "__main__":
    unittest.main()
