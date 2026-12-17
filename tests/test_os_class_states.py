"""Guard state sensors that LibreNMS declares in OS classes and traits."""
import json
from pathlib import Path
import shutil
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / 'tools'), str(ROOT / '.deps')]
import catalogue
from coverage_gate import semantic_hash
from php_compiler import compile_sources
import source_inventory

FIXTURES = ROOT / 'tests/fixtures/librenms-26.12.1'


def load(text):
    return catalogue.yaml.load(text, Loader=catalogue.UniqueLoader)


class OsClassStateTests(unittest.TestCase):
    def compile(self, detection, sources=None):
        """Compile the fixtures for one OS, with any extra synthetic sources."""
        sources = {'resources/definitions/os_detection/ups.yaml': 'os: ups\nrfc1628_compat: true\n', **(sources or {})}
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            shutil.copytree(FIXTURES / 'LibreNMS', root / 'LibreNMS')
            (root / 'LibreNMS/OS.php').write_text('<?php namespace LibreNMS; class OS {}')
            for path, text in {'resources/definitions/os_detection/example.yaml': detection, **sources}.items():
                (root / path).parent.mkdir(parents=True, exist_ok=True)
                (root / path).write_text(text)
            report = []
            mappings, rules = compile_sources(root, report, catalogue.definition, load)
            inventory = source_inventory.collect(root, mappings, report, load)
        return mappings, rules, report, {item['path']: item for item in inventory['sources']}

    def test_cisco_states_keep_their_reviewed_fingerprints(self):
        mappings, rules, report, inventory = self.compile('os: iosxe\ngroup: cisco\n')
        self.assertEqual([], report)
        self.assertEqual([], rules)
        baseline = json.loads((ROOT / 'sources/coverage-baseline.json').read_text())['definitions']
        found = {item['id']: semantic_hash(item) for item in mappings}
        reviewed = {key: value for key, value in found.items() if key in baseline}
        self.assertEqual({
            'c3gModemStatus', 'c3gGsmCurrentBand', 'c3gGsmPacketService', 'c3gGsmCurrentRoamingStatus', 'c3gGsmSimStatus',
            'cefcFRUPowerOperStatus', 'cRFStatusUnitState', 'cRFStatusPeerUnitState', 'cRFCfgRedundancyOperMode',
            'cswRingRedundant', 'cswSwitchRole', 'cswSwitchState', 'crepSegmentComplete',
        }, {key.split('/')[1] for key in reviewed})
        self.assertEqual({key: baseline[key] for key in reviewed}, reviewed)
        self.assertEqual({'LibreNMS/OS/Shared/Cisco.php'}, {ref['path'] for item in mappings for ref in item['sourceRefs']})
        self.assertEqual('imported', inventory['LibreNMS/OS/Shared/Cisco.php']['status'])

    def test_avtech_runtime_identities_are_reported_not_guessed(self):
        mappings, rules, report, inventory = self.compile('os: avtech\n')
        self.assertEqual([], mappings)
        self.assertEqual([], rules)
        self.assertEqual(['Runtime or unsupported OID identity', 'Runtime sensor class'], inventory['LibreNMS/OS/Avtech.php']['reasons'])

    def test_states_in_a_trait_follow_the_classes_that_use_it(self):
        example = '<?php namespace LibreNMS\\OS; use LibreNMS\\OS; use LibreNMS\\OS\\Traits\\HpInsightAgents; class Example extends OS { use HpInsightAgents; }'
        mappings, rules, report, _ = self.compile('os: example\n', {'LibreNMS/OS/Example.php': example})
        self.assertEqual([], report)
        self.assertEqual(['cpqDaPhyDrvSmartStatus', 'cpqDaPhyDrvStatus'], sorted(item['match']['sensorType'] for item in mappings))
        self.assertEqual({'LibreNMS/OS/Traits/HpInsightAgents.php'}, {ref['path'] for item in mappings for ref in item['sourceRefs']})

    def test_a_class_replaces_the_methods_of_a_trait_it_uses(self):
        row = "[['value' => 1, 'generic' => 0, 'descr' => '%s']]"
        trait = ("<?php namespace LibreNMS\\OS\\Traits; trait Shared { public function discoverShared() {"
                 " return (new Sensor(['sensor_class' => 'state', 'sensor_type' => 'shared', 'sensor_oid' => '.1.3.6.1.4.1.32473.1']))->withStates(self::table()); }"
                 " private static function table() { return " + row % 'Ready' + "; } }")
        header = '<?php namespace LibreNMS\\OS; class Example extends \\LibreNMS\\OS { use Traits\\Shared'
        for body, found, reasons in (
            ('; }', ['shared'], []),
            ('; public function discoverShared() { return null; } }', [], []),
            ('; private static function table() { return ' + row % 'Failed' + '; } }', [], ['Runtime or missing state translations']),
            (' { discoverShared as protected discoverOther; } }', [], ['Trait adaptations require scope analysis']),
        ):
            with self.subTest(body=body):
                mappings, rules, report, _ = self.compile('os: example\n', {'LibreNMS/OS/Example.php': header + body, 'LibreNMS/OS/Traits/Shared.php': trait})
                self.assertEqual(found, [item['match']['sensorType'] for item in mappings])
                self.assertEqual([], rules)
                self.assertEqual(reasons, [item['reason'] for item in report])

    def test_ups_states_follow_the_setting_in_the_os_definition(self):
        source = '<?php namespace LibreNMS\\OS; class %s extends \\LibreNMS\\OS { use Traits\\UpsMib; }'
        mappings, rules, report, _ = self.compile('os: example\n', {
            'LibreNMS/OS/Example.php': source % 'Example', 'LibreNMS/OS/Ups.php': source % 'Ups'})
        self.assertEqual([], report)
        self.assertEqual([], rules)
        self.assertEqual(['ups/upsBatteryStatusState/1.3.6.1.2.1.33.1.2.1.0', 'ups/upsOutputSourceState/1.3.6.1.2.1.33.1.4.1.0',
                          'ups/upsTestResult/1.3.6.1.2.1.33.1.7.3.0'], sorted(item['id'] for item in mappings))
        battery = next(item for item in mappings if 'Battery' in item['id'])
        self.assertEqual([('1', 'Unknown', 'unknown'), ('2', 'Normal', 'ok'), ('3', 'Low', 'critical'), ('4', 'Depleted', 'critical')],
                         [(row['value'], row['label'], row['genericState']) for row in battery['states']])

    def test_raspberry_pi_states_survive_the_arrow_function_that_builds_them(self):
        mappings, _, report, _ = self.compile('os: linux\n', {'LibreNMS/OS/Shared/Unix.php': '<?php namespace LibreNMS\\OS\\Shared; class Unix extends \\LibreNMS\\OS {}'})
        prefix = 'linux/raspberry_codec/1.3.6.1.4.1.8072.1.3.2.4.1.2.9.114.97.115.112.98.101.114.114.121.'
        self.assertEqual({prefix + str(line) for line in range(8, 14)}, {item['id'] for item in mappings})
        self.assertEqual({(('2', 'enabled', 'ok'), ('3', 'disabled', 'unknown'))},
                         {tuple((row['value'], row['label'], row['genericState']) for row in item['states']) for item in mappings})
        # The states of user-defined GPIO sensors come from the device.
        self.assertIn('Runtime sensor class', [item['reason'] for item in report])

    def test_missing_traits_are_reported_and_others_are_not_followed(self):
        example = '<?php namespace LibreNMS\\OS; use App\\Elsewhere; class Example extends \\LibreNMS\\OS { use Elsewhere; use Traits\\Missing; }'
        _, _, report, _ = self.compile('os: example\n', {'LibreNMS/OS/Example.php': example})
        self.assertEqual([{'path': 'LibreNMS/OS/Example.php', 'reason': 'OS trait source is unavailable'}], report)

    def test_a_state_source_the_compiler_never_reached_is_inventoried(self):
        _, _, _, inventory = self.compile('os: other\n')
        self.assertEqual('unsupported', inventory['LibreNMS/OS/Traits/HpInsightAgents.php']['status'])
        self.assertTrue(inventory['LibreNMS/OS/Traits/HpInsightAgents.php']['reasons'])


if __name__ == '__main__':
    unittest.main()
