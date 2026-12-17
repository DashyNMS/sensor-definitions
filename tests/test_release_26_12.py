"""Guard reviewed LibreNMS 26.12.1 changes against accidental reinterpretation."""
import json
from pathlib import Path
import shutil
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'tools'))
import catalogue
from coverage_gate import semantic_hash

DISCOVERY = 'resources/definitions/os_discovery'


class ReleaseReviewTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            shutil.copytree(ROOT / 'tests/fixtures/librenms-26.12.1' / DISCOVERY, root / DISCOVERY)
            cls.items = {item['id']: item for item in catalogue.import_yaml(root, [])}
        cls.baseline = json.loads((ROOT / 'sources/coverage-baseline.json').read_text())['definitions']

    def states(self, key):
        """The states of a definition, once its reviewed fingerprint is confirmed."""
        self.assertEqual(self.baseline[key], semantic_hash(self.items[key]))
        return [(row['value'], row['label'], row['genericState']) for row in self.items[key]['states']]

    def test_ray_modulation_directions_use_the_corrected_oids(self):
        for system, prefix in (('ray', '1.3.6.1.4.1.33555.1.2.1.'), ('ray3', '1.3.6.1.4.1.33555.4.2.1.')):
            for direction, column, old in (('rx', '7', '8'), ('tx', '8', '7')):
                with self.subTest(system=system, direction=direction):
                    name = f'{system}/{direction}ModulationIndex-{system}/{prefix}'
                    self.assertIn(('1', 'QPSK', 'ok'), self.states(name + column))
                    self.assertNotIn(name + old, self.items)
                    self.assertNotIn(name + old, self.baseline)
        ray3 = self.states('ray3/txModulationIndex-ray3/1.3.6.1.4.1.33555.4.2.1.8')
        self.assertEqual(('0', 'n/a', 'unknown'), ray3[0])
        self.assertIn(('7', 'QAM512', 'ok'), ray3)

    def test_changed_tables_match_upstream(self):
        rates = ['32-QAM', '64-QAM', '128-QAM', '256-QAM', '512-QAM', '1024-QAM', '256-QAM-HG', '512-QAM-HG', '1024-QAM-HG', '2048-QAM', '4096-QAM']
        self.assertEqual([('1', 'N/A', 'unknown'), ('2', 'QPSK', 'critical'), ('3', '16-QAM', 'warning'),
                          *((str(value), label, 'ok') for value, label in enumerate(rates, 4)),
                          ('15', 'Quarter-QPSK', 'critical'), ('16', 'Half-QPSK', 'critical')],
                         self.states('aviat-wtm/aviatModemCurModulationRx/1.3.6.1.4.1.2509.9.3.2.1.1.14'))
        self.assertEqual([('1', 'working', 'ok'), ('2', 'warning', 'warning'), ('3', 'failed', 'critical'), ('4', 'inactive', 'critical'), ('5', 'unknown', 'unknown')],
                         self.states('nios/ibServiceStatus/1.3.6.1.4.1.7779.3.1.1.2.1.9.1.2'))
        self.assertEqual([('1', 'up', 'ok'), ('2', 'down', 'critical'), ('3', 'unknown', 'unknown')],
                         self.states('zxa10/zxAnEnvFanOperStatus/1.3.6.1.4.1.3902.1082.10.10.2.4.11.1.5'))
        self.assertEqual([('1', 'online', 'ok'), ('2', 'offline', 'critical'), ('3', 'unknown', 'unknown')],
                         self.states('zxa10/zxAnEnvFanOnlineStatus/1.3.6.1.4.1.3902.1082.10.10.2.4.11.1.6'))

    def test_avtech_relays_moved_to_one_entry_each(self):
        prefix = 'avtech/relay/1.3.6.1.4.1.20916.1.'
        for oid in ('12.1.1.3.1', '11.1.1.6.1', '11.1.1.6.2'):
            self.assertEqual([('0', 'Open', 'ok'), ('1', 'Closed', 'ok')], self.states(prefix + oid))
        for oid in ('12.1.1.3', '11.1.1.6', '8.1.1.6'):
            self.assertNotIn(prefix + oid, self.items)
            self.assertNotIn(prefix + oid, self.baseline)

    def test_poe_status_is_no_longer_a_state_sensor(self):
        systems = {key.split('/')[0] for key in self.items}
        self.assertLessEqual({'routeros', 'swos', 'jetstream'}, systems)
        for keys in (self.items, self.baseline):
            self.assertEqual([], [key for key in keys if 'mtxrPOEStatus' in key or 'tpPoePowerStatus' in key])


if __name__ == '__main__':
    unittest.main()
