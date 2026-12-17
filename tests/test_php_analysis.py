import sys
from pathlib import Path
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))
sys.path.insert(0, str(ROOT / ".deps"))
from php_analysis import Analyser, LimitExceeded, OidChoices, Template, Unknown, parent_class


class PhpAnalysisTests(unittest.TestCase):
    def test_aliased_device_metadata_keeps_its_hardware_guard(self):
        source = b"""<?php
$hardware=$this->getDevice()->hardware;
if ($hardware === 'Example') {
 $n='example'; $s=[['value'=>1,'generic'=>0,'descr'=>'Ready']];
 create_state_index($n,$s);
 discover_sensor(null,SensorType::State,$device,'.1.3.6.1.4.1.32473.1',0,$n,'State');
}
"""
        facts, problems = Analyser(context={'os': 'example'}).analyse(source)
        self.assertEqual([], problems)
        self.assertEqual([{'field': 'hardware', 'op': 'equals', 'value': 'Example'}], facts[0]['conditions'])

    def test_unmodelled_device_fields_do_not_select_a_false_default(self):
        source = b"""<?php
if ($device['unsupported']) { $n='first'; } else { $n='wrong-default'; }
$s=[['value'=>1,'generic'=>0,'descr'=>'Ready']]; create_state_index($n,$s);
discover_sensor(null,SensorType::State,$device,'.1.3.6.1.4.1.32473.1',0,$n,'State');
"""
        facts, problems = Analyser().analyse(source)
        self.assertFalse(any(fact['sensorType'] == 'wrong-default' and not fact['conditions'] for fact in facts))

    def test_parent_class_resolution_uses_namespace_and_import_aliases(self):
        self.assertEqual(['LibreNMS\\OS'], parent_class(b'<?php namespace LibreNMS\\OS; use LibreNMS\\OS as BaseOS; class Example extends BaseOS {}'))
        self.assertEqual(['LibreNMS\\OS\\Shared\\Example'], parent_class(b'<?php namespace LibreNMS\\OS; class Example extends Shared\\Example {}'))

    def test_nested_tables_destructuring_and_unknown_snmp_rows(self):
        source = b"""<?php
$tables = [['exampleFan', '.1.3.6.1.4.1.32473.1.', [['value'=>1,'generic'=>0,'descr'=>'Ready']]]];
foreach ($tables as $table) {
 [$name, $oid, $states] = $table;
 $rows = snmpwalk_cache_oid($device, 'example', [], 'EXAMPLE-MIB');
 if (!empty($rows)) {
  create_state_index($name, $states);
  foreach ($rows as $index => $row) { discover_sensor(null, SensorType::State, $device, $oid . $index, $index, $name, 'Fan'); }
 }
}
"""
        facts, problems = Analyser().analyse(source)
        self.assertEqual(1, len(facts))
        self.assertEqual("exampleFan", facts[0]["sensorType"])
        self.assertIsInstance(facts[0]["oid"], Template)
        self.assertEqual(0, facts[0]["states"][0]["generic"])
        self.assertEqual([], problems)

    def test_match_defaults_and_aliases_are_selected_from_static_name(self):
        source = b"""<?php
$name = 'exampleFan';
$states = match ($name) {
 'other', 'unused' => [['value'=>1,'generic'=>2,'descr'=>'Failed']],
 default => [['value'=>1,'generic'=>0,'descr'=>'Ready']],
};
create_state_index($name,$states);
discover_sensor(null,SensorType::State,$device,'.1.3.6.1.4.1.32473.1.0',0,$name,'Fan');
"""
        facts, problems = Analyser().analyse(source)
        self.assertEqual("Ready", facts[0]["states"][0]["descr"])
        self.assertEqual([], problems)

    def test_modern_fluent_sensor_registration_is_extracted(self):
        source = b"""<?php
app('sensor-discovery')->discover(new Sensor([
 'sensor_class'=>'state','sensor_type'=>'exampleState','sensor_oid'=>'.1.3.6.1.4.1.32473.1.0'
]))->withStateTranslations('exampleState', [StateTranslation::define('Ready',1,Severity::Ok),StateTranslation::define('Failed',2,Severity::Error)]);
"""
        facts, problems = Analyser().analyse(source)
        self.assertEqual(1, len(facts))
        self.assertEqual([0, 2], [row["generic"] for row in facts[0]["states"]])
        self.assertEqual([], problems)

    def test_unknown_calls_and_dynamic_labels_are_not_executed_or_guessed(self):
        source = b"""<?php
$name='example'; $states=[['value'=>1,'generic'=>0,'descr'=>system('never execute')]];
create_state_index($name,$states); discover_sensor(null,SensorType::State,$device,'.1.3.6.1.4.1.32473.1',0,$name,'State');
"""
        facts, problems = Analyser().analyse(source)
        self.assertEqual([], facts)
        self.assertTrue(problems)

    def test_resource_limits_and_invalid_php_fail_closed(self):
        with self.assertRaises(LimitExceeded):
            Analyser().analyse(b" " * (2 * 1024 * 1024 + 1))
        with self.assertRaises(ValueError):
            Analyser().analyse(b"<?php $states = [;")

    def test_bounded_for_switch_and_fallthrough(self):
        source = b"""<?php
for ($i=0; $i<3; $i++) {
 switch ($i) {
  case '0': $name='first'; break;
  case 1:
  case 2: $name='later'; break;
  default: $name='wrong';
 }
 $states=[['value'=>010,'generic'=>0,'descr'=>'Ready']];
 create_state_index($name,$states);
 discover_sensor(null,SensorType::State,$device,'.1.3.6.1.4.1.32473.1',0,$name,'State');
}
"""
        facts, problems = Analyser().analyse(source)
        self.assertEqual(['first', 'later', 'later'], [fact['sensorType'] for fact in facts])
        self.assertEqual(8, facts[0]['states'][0]['value'])
        self.assertEqual([], problems)

    def test_unbounded_for_and_runtime_switch_fail_closed(self):
        with self.assertRaises(LimitExceeded):
            Analyser().analyse(b'<?php for($i=0;true;$i++) { $x=1; }')
        facts, problems = Analyser().analyse(b'<?php switch(snmp_get()) { case 1: $x=1; break; }')
        self.assertEqual([], facts)
        self.assertEqual('Runtime switch selector', problems[0]['reason'])

    def test_exponential_values_are_bounded_before_memory_growth(self):
        with self.assertRaises(LimitExceeded):
            Analyser().analyse(b'<?php $s="x"; for($i=0;$i<100;$i++) { $s=$s.$s; }')

    def test_conditional_state_assignments_are_not_joined_as_one_table(self):
        source = b"""<?php $n='example';
if (snmp_get()) { $s=[['value'=>1,'generic'=>0,'descr'=>'Ready']]; }
else { $s=[['value'=>1,'generic'=>2,'descr'=>'Failed']]; }
create_state_index($n,$s);
discover_sensor(null,SensorType::State,$device,'.1.3.6.1.4.1.32473.1',0,$n,'State');
"""
        facts, problems = Analyser().analyse(source)
        self.assertEqual([], facts)
        self.assertEqual('Runtime or missing state translations', problems[0]['reason'])

    def test_array_aliases_and_registered_states_keep_value_semantics(self):
        source = b"""<?php $n='example';
$s=[['value'=>1,'generic'=>0,'descr'=>'Ready']]; $copy=$s;
$copy[0]['descr']='Changed copy'; create_state_index($n,$s);
$s[0]['descr']='Changed after registration';
discover_sensor(null,SensorType::State,$device,'.1.3.6.1.4.1.32473.1',0,$n,'State');
"""
        facts, problems = Analyser().analyse(source)
        self.assertEqual('Ready', facts[0]['states'][0]['descr'])
        self.assertEqual([], problems)

    def test_early_returns_keep_the_remaining_hardware_condition(self):
        source = b"""<?php
if ($device['hardware'] === 'Excluded') { return; }
$n='example'; $s=[['value'=>1,'generic'=>0,'descr'=>'Ready']];
create_state_index($n,$s);
discover_sensor(null,SensorType::State,$device,'.1.3.6.1.4.1.32473.1',0,$n,'State');
"""
        facts, problems = Analyser(context={'os': 'example'}).analyse(source)
        self.assertEqual([], problems)
        self.assertEqual([{'not': {'field': 'hardware', 'op': 'equals', 'value': 'Excluded'}}], facts[0]['conditions'])

    def test_foreach_break_cannot_emit_unreachable_later_entries(self):
        source = b"""<?php
foreach (['first','unreachable'] as $n) {
 $s=[['value'=>1,'generic'=>0,'descr'=>'Ready']]; create_state_index($n,$s);
 discover_sensor(null,SensorType::State,$device,'.1.3.6.1.4.1.32473.1',0,$n,'State');
 break;
}
"""
        facts, problems = Analyser().analyse(source)
        self.assertEqual(['first'], [fact['sensorType'] for fact in facts])
        self.assertEqual('Loop control flow requires scope analysis', problems[0]['reason'])

    def test_skipped_unsupported_statements_cannot_leave_stale_state_tables(self):
        source = b"""<?php $n='example';
$s=[['value'=>1,'generic'=>0,'descr'=>'Ready']]; create_state_index($n,$s);
while (unknown()) { $s=[['value'=>1,'generic'=>2,'descr'=>'Failed']]; create_state_index($n,$s); }
discover_sensor(null,SensorType::State,$device,'.1.3.6.1.4.1.32473.1',0,$n,'State');
"""
        facts, problems = Analyser().analyse(source)
        self.assertEqual([], facts)
        self.assertTrue(any('while_statement' in item['reason'] for item in problems))

    def test_php_truth_and_uncertain_numeric_coercion_do_not_choose_wrong_states(self):
        source = b"""<?php $n='example';
if ('0') { $s=[['value'=>1,'generic'=>2,'descr'=>'Wrong']]; }
else { $s=[['value'=>1,'generic'=>0,'descr'=>'Ready']]; }
create_state_index($n,$s); discover_sensor(null,SensorType::State,$device,'.1.3.6.1.4.1.32473.1',0,$n,'State');
"""
        facts, problems = Analyser().analyse(source)
        self.assertEqual('Ready', facts[0]['states'][0]['descr'])
        self.assertEqual([], problems)
        facts, problems = Analyser().analyse(source.replace(b"if ('0')", b"if ('01' == '1')"))
        self.assertEqual([], facts)
        self.assertTrue(problems)

    def test_unknown_match_only_expands_numeric_oid_alternatives(self):
        source = b"""<?php $n='example';
$oid=match(unknown()) { 'a'=>'.1.3.6.1.4.1.32473.1', 'b'=>'.1.3.6.1.4.1.32473.2', default=>null };
$s=[['value'=>1,'generic'=>0,'descr'=>'Ready']]; create_state_index($n,$s);
discover_sensor(null,SensorType::State,$device,$oid . '.' . $index,0,$n,'State');
"""
        facts, problems = Analyser().analyse(source)
        self.assertIsInstance(facts[0]['oid'].parts[0], OidChoices)
        self.assertEqual([], problems)

    def states_of(self, body, members=''):
        """Analyse one synthetic OS class method."""
        source = '<?php class Example { ' + members + ' protected function discover() { ' + body + ' } }'
        facts, problems = Analyser().analyse(source.encode())
        return [(fact['sensorType'], [row['descr'] for row in fact['states']]) for fact in facts], [item['reason'] for item in problems]

    SENSOR = "new Sensor(['sensor_class' => %s, 'sensor_type' => %s, 'sensor_oid' => '.1.3.6.1.4.1.32473.1'])"
    READY = "[['value' => 1, 'generic' => 0, 'descr' => 'Ready']]"

    def test_with_states_reads_literals_constants_and_private_static_tables(self):
        members = ("private const array TABLE = " + self.READY + ";"
                   "private static function table(string $name): array { $ready = " + self.READY + ";"
                   " return match ($name) { 'example' => $ready, default => [] }; }")
        for states in (self.READY, 'self::TABLE', "self::table('example')", "static::table('example')"):
            for sensor_class in ("'state'", 'SensorType::State->value'):
                with self.subTest(states=states, sensor_class=sensor_class):
                    sensor = self.SENSOR % (sensor_class, "'example'")
                    self.assertEqual(([('example', ['Ready'])], []), self.states_of('$sensors->push(' + sensor + '->withStates(' + states + '));', members))

    def test_with_states_on_a_variable_or_one_conditional_branch(self):
        sensor = self.SENSOR % ("'state'", "'example'")
        self.assertEqual(([('example', ['Ready'])], []), self.states_of('$s = ' + sensor + '; $s->withStates(' + self.READY + ');'))
        self.assertEqual(([('example', ['Ready'])], []),
                         self.states_of('$s = ' + sensor + '; return $runtime ? $s->withStates(' + self.READY + ') : null;'))

    def test_with_states_from_runtime_data_fails_closed(self):
        sensor = self.SENSOR % ("'state'", "'example'")
        for states in ('$runtime', "array_map($f, $rows)", "[['value' => 1, 'generic' => 0, 'descr' => $row['label']]]",
                       'self::table($runtime)', 'self::missing()', 'self::open()', 'self::loop()'):
            with self.subTest(states=states):
                members = ("private static function table($name) { return match ($name) { 'a' => " + self.READY + ", default => [] }; }"
                           "public static function open() { if (snmp_get()) { return []; } return " + self.READY + "; }"
                           "private static function loop() { return self::loop(); }")
                self.assertEqual(([], ['Runtime or missing state translations']), self.states_of(sensor + '->withStates(' + states + ');', members))

    def test_an_overridable_static_method_is_not_resolved(self):
        sensor = self.SENSOR % ("'state'", "'example'")
        members = 'protected static function table() { return ' + self.READY + '; }'
        self.assertEqual(([], ['Runtime or missing state translations']), self.states_of(sensor + '->withStates(static::table());', members))

    def test_state_sensors_that_cannot_be_imported_are_always_reported(self):
        states = '->withStates(' + self.READY + ')'
        literal = self.SENSOR % ("'state'", "'example'")
        for body, reason in (
            (literal + ';', 'State sensor without static translations'),
            ("app('sensor-discovery')->discover(" + literal + ');', 'State sensor without static translations'),
            ((self.SENSOR % ('$type->value', "'example'")) + states + ';', 'Runtime sensor class'),
            ('$make()' + states + ';', 'State translations on a runtime sensor'),
            ("(new Sensor(['sensor_class' => 'state', 'sensor_type' => 'a', ...$runtime]))" + states + ';', 'State translations on a runtime sensor'),
            ('array_map(fn ($row) => ' + literal + states + ', $rows);', 'State translations inside a closure'),
        ):
            with self.subTest(reason=reason, body=body):
                self.assertEqual(([], [reason]), self.states_of(body))

    def test_other_sensor_classes_do_not_become_states(self):
        self.assertEqual(([], []), self.states_of((self.SENSOR % ("'count'", "'example'")) + '->withStates(' + self.READY + '); SensorType::State;'))

    def test_values_changed_by_a_loop_are_not_reused(self):
        sensor = self.SENSOR % ("'state'", "'example'")
        body = '$states = ' + self.READY + "; foreach ($rows as $row) { $states[] = ['value' => 2, 'generic' => 0, 'descr' => $row]; } "
        self.assertEqual(([], ['Runtime or missing state translations']), self.states_of(body + sensor + '->withStates($states);'))
        body = "$name = 'first'; foreach (['a', 'b'] as $item) { " + (self.SENSOR % ("'state'", '$name')) + '->withStates(' + self.READY + "); $name = 'second'; }"
        facts, problems = self.states_of(body)
        self.assertEqual('first', facts[0][0])
        self.assertIsInstance(facts[1][0], Unknown)

    def test_skipped_and_keyed_destructuring_keep_their_positions(self):
        body = ("foreach ([['unused', 'example', " + self.READY + "]] as [, $name, $states]) { " + (self.SENSOR % ("'state'", '$name')) + '->withStates($states); }'
                " foreach ([['n' => 'keyed', 's' => " + self.READY + "]] as ['s' => $states, 'n' => $name]) { " + (self.SENSOR % ("'state'", '$name')) + '->withStates($states); }')
        self.assertEqual(([('example', ['Ready']), ('keyed', ['Ready'])], []), self.states_of(body))

    def test_methods_that_cannot_declare_states_are_not_sensor_omissions(self):
        members = 'public function discoverVlans() { while (unknown()) { } }'
        sensor = self.SENSOR % ("'state'", "'example'")
        self.assertEqual(([('example', ['Ready'])], []), self.states_of(sensor + '->withStates(' + self.READY + ');', members))

    def test_a_table_passed_by_possible_reference_is_not_reused(self):
        sensor = self.SENSOR % ("'state'", "'example'")
        for change in ("array_walk($states, function (&$row) { $row['descr'] = 'Failed'; });", 'sort($states);', '$this->other($states);',
                       '$other = &$states;', '$states += $runtime;', '$rows->each(function () use (&$states) { $states = []; });',
                       '$runtime ? sort($states) : null;'):
            with self.subTest(change=change):
                body = '$states = ' + self.READY + '; ' + change
                self.assertEqual(([], ['Runtime or missing state translations']), self.states_of(body + sensor + '->withStates($states);'))
                members = 'private static function table() { ' + body + ' return $states; }'
                self.assertEqual(([], ['Runtime or missing state translations']), self.states_of(sensor + '->withStates(self::table());', members))
        body = '$states = ' + self.READY + '; $n = count($states); '
        self.assertEqual(([('example', ['Ready'])], []), self.states_of(body + sensor + '->withStates($states);'))

    def test_unkeyed_and_unpacked_rows_follow_the_highest_numeric_key(self):
        sensor = self.SENSOR % ("'state'", "'example'")
        failed, ready = "['value' => 2, 'generic' => 2, 'descr' => 'Failed']", self.READY[1:-1]
        for states in ('[0 => ' + failed + ', ...[' + ready + ']]', '[5 => ' + failed + ', ' + ready + ']'):
            with self.subTest(states=states):
                self.assertEqual(([('example', ['Failed', 'Ready'])], []), self.states_of(sensor + '->withStates(' + states + ');'))

    def test_loop_bindings_replace_the_value_from_before_the_loop(self):
        sensor = (self.SENSOR % ("'state'", '$name')) + '->withStates(' + self.READY + ');'
        for binding in ('$name', '$name => $x', '$x => $name', '[$name]'):
            with self.subTest(binding=binding):
                facts, _ = self.states_of("$name = 'before'; foreach (['after'] as " + binding + ') {} ' + sensor)
                self.assertIsInstance(facts[0][0], Unknown)
        self.assertEqual('before', self.states_of("$name = 'before'; foreach ([] as $name) {} " + sensor)[0][0][0])

    def test_a_sensor_translated_on_only_some_paths_is_reported(self):
        body = '$s = ' + self.SENSOR % ("'state'", "'example'") + '; '
        states = '$s->withStates(' + self.READY + ')'
        for paths in ('if ($runtime) { return $s; } return ' + states + ';', 'if ($runtime) { ' + states + '; } $sensors->push($s);',
                      'return $runtime ? ' + states + ' : $s;', '$runtime ? ' + states + ' : null; return $s;'):
            with self.subTest(paths=paths):
                facts, problems = self.states_of(body + paths)
                self.assertEqual([('example', ['Ready'])], facts)
                self.assertEqual(['State sensor without static translations'], problems)
        self.assertEqual([], self.states_of(body + 'if ($runtime) { ' + states + '; } else { ' + states + '; } return $s;')[1])

    def test_os_settings_come_only_from_the_os_definitions(self):
        sensor = self.SENSOR % ("'state'", "'example'") + '->withStates(' + self.READY + ');'
        source = "<?php class Example { function discover() { if (! LibrenmsConfig::getOsSetting(%s, '%s', false)) { return; } " + sensor + ' } }'
        def found(key, own, name='$this->getName()'):
            facts, problems = Analyser(context={'os': 'example'}, settings=(own, frozenset({'known'}))).analyse((source % (name, key)).encode())
            return [fact['conditions'] for fact in facts], problems
        self.assertEqual(([[]], []), found('known', {'known': True}))
        self.assertEqual(([], []), found('known', {'known': False}))
        self.assertEqual(([], []), found('known', {}))
        # Nothing here says what these are, so the rule keeps an unsupported condition.
        for arguments in (('elsewhere', {}), ('known', {'known': [True]}), ('known', {'known': True}, '$this->other()')):
            with self.subTest(arguments=arguments):
                conditions, _ = found(*arguments)
                self.assertIn('unsupported', repr(conditions))

    def test_sensors_built_by_an_arrow_function_use_the_arguments_of_each_call(self):
        make = "$make = fn (SensorType $type, string $name, array $extra = []) => new Sensor(['sensor_class' => $type->value, 'sensor_type' => $prefix . $name, 'sensor_oid' => '.1.3.6.1.4.1.32473.1', ...$extra]); "
        states = '->withStates(' + self.READY + ')'
        body = "$prefix = 'my-'; " + make + "$prefix = 'later-'; $name = 'b'; "
        self.assertEqual(([('my-a', ['Ready']), ('my-b', ['Ready'])], []),
                         self.states_of(body + "$make(SensorType::State, 'a')" + states + '; $make(SensorType::State, $name, [])' + states + '; $make(SensorType::Count, $name);'))
        self.assertEqual(([('my-a', ['Ready'])], ['State sensor without static translations']),
                         self.states_of(body + "$make(SensorType::State, 'a')" + states + '; $make(SensorType::State, $name);'))
        for call in ("$make(name: 'a', type: SensorType::State)", "$make(...$runtime)", '$make(SensorType::State)'):
            with self.subTest(call=call):
                self.assertEqual(([], ['State translations on a runtime sensor']), self.states_of(body + call + states + ';'))
        self.assertEqual(([], ['State translations on a runtime sensor']),
                         self.states_of(body + "if ($runtime) { $make = $other; } $make(SensorType::State, 'a')" + states + ';'))

    def test_an_arrow_function_that_a_call_may_replace_is_not_used(self):
        body = "$make = fn () => " + self.SENSOR % ("'state'", "'example'") + '; %s $make()->withStates(' + self.READY + ');'
        self.assertEqual(([('example', ['Ready'])], []), self.states_of(body % ''))
        self.assertEqual(([], ['State translations on a runtime sensor']), self.states_of(body % 'replace($make);'))

    def test_each_sensor_built_in_a_loop_needs_its_own_states(self):
        for build in ("new Sensor(['sensor_class' => 'state', 'sensor_type' => $n, 'sensor_oid' => '.1.3.6.1.4.1.32473.1'])", '$make($n)'):
            with self.subTest(build=build):
                body = ("$make = fn ($n) => new Sensor(['sensor_class' => 'state', 'sensor_type' => $n, 'sensor_oid' => '.1.3.6.1.4.1.32473.1']);"
                        " foreach (['a', 'b'] as $n) { $s = " + build + "; if ($n === 'a') { $s->withStates(" + self.READY + '); } }')
                self.assertEqual(([('a', ['Ready'])], ['State sensor without static translations']), self.states_of(body))
