<?php

/**
 * Cisco.php
 *
 * Base Cisco OS for Cisco based devices
 *
 * This program is free software: you can redistribute it and/or modify
 * it under the terms of the GNU General Public License as published by
 * the Free Software Foundation, either version 3 of the License, or
 * (at your option) any later version.
 *
 * This program is distributed in the hope that it will be useful,
 * but WITHOUT ANY WARRANTY; without even the implied warranty of
 * MERCHANTABILITY or FITNESS FOR A PARTICULAR PURPOSE.See the
 * GNU General Public License for more details.
 *
 * You should have received a copy of the GNU General Public License
 * along with this program.  If not, see <https://www.gnu.org/licenses/>.
 *
 * @link       https://www.librenms.org
 *
 * @copyright  2018 Jose Augusto Cardoso
 * @copyright  2025 Peca Nesovanovic
 * @copyright  2025 Tony Murray
 * @author     Peca Nesovanovic <peca.nesovanovic@sattrakt.com>
 * @author     Tony Murray <murraytony@gmail.com>
 */

namespace LibreNMS\OS\Shared;

use App\Facades\LibrenmsConfig;
use App\Facades\PortCache;
use App\Models\BgpPeer;
use App\Models\BgpPeerCbgp;
use App\Models\Component;
use App\Models\Device;
use App\Models\EntPhysical;
use App\Models\MacAccounting;
use App\Models\Mempool;
use App\Models\PortsFdb;
use App\Models\PortsNac;
use App\Models\PortVlan;
use App\Models\Processor;
use App\Models\Qos;
use App\Models\Sensor;
use App\Models\Sla;
use App\Models\Storage;
use App\Models\Transceiver;
use App\Models\Vlan;
use App\Models\Vrf;
use Illuminate\Support\Arr;
use Illuminate\Support\Collection;
use Illuminate\Support\Facades\Log;
use LibreNMS\Discovery\DiscoversSensors;
use LibreNMS\Enum\SensorType;
use LibreNMS\Interfaces\Discovery\BgpAddressFamilyDiscovery;
use LibreNMS\Interfaces\Discovery\MacAccountingDiscovery;
use LibreNMS\Interfaces\Discovery\MempoolsDiscovery;
use LibreNMS\Interfaces\Discovery\OSDiscovery;
use LibreNMS\Interfaces\Discovery\ProcessorDiscovery;
use LibreNMS\Interfaces\Discovery\QosDiscovery;
use LibreNMS\Interfaces\Discovery\SlaDiscovery;
use LibreNMS\Interfaces\Discovery\StorageDiscovery;
use LibreNMS\Interfaces\Discovery\StpInstanceDiscovery;
use LibreNMS\Interfaces\Discovery\TransceiverDiscovery;
use LibreNMS\Interfaces\Discovery\VlanDiscovery;
use LibreNMS\Interfaces\Discovery\VlanPortDiscovery;
use LibreNMS\Interfaces\Polling\MacAccountingPolling;
use LibreNMS\Interfaces\Polling\NacPolling;
use LibreNMS\Interfaces\Polling\QosPolling;
use LibreNMS\Interfaces\Polling\SlaPolling;
use LibreNMS\OS;
use LibreNMS\OS\Traits\CiscoCdpMib;
use LibreNMS\OS\Traits\CiscoEntitySensorMib;
use LibreNMS\OS\Traits\YamlOSDiscovery;
use LibreNMS\RRD\RrdDefinition;
use LibreNMS\Util\Bgp;
use LibreNMS\Util\IP;
use LibreNMS\Util\Mac;
use LibreNMS\Util\Oid;
use LibreNMS\Util\StringHelpers;
use SnmpQuery;

class Cisco extends OS implements
    BgpAddressFamilyDiscovery,
    OSDiscovery,
    SlaDiscovery,
    StpInstanceDiscovery,
    ProcessorDiscovery,
    QosDiscovery,
    MacAccountingDiscovery,
    MacAccountingPolling,
    MempoolsDiscovery,
    NacPolling,
    QosPolling,
    SlaPolling,
    StorageDiscovery,
    TransceiverDiscovery,
    VlanDiscovery,
    VlanPortDiscovery
{
    /**
     * @return Collection<int, Sensor>
     */
    #[DiscoversSensors('cisco-state', SensorType::State)]
    protected function discoverCiscoStateSensors(): Collection
    {
        $sensors = new Collection;
        $stack = ['CISCO-STACKWISE-MIB::cswGlobals', 'CISCO-STACKWISE-MIB::cswSwitchRole', 'CISCO-STACKWISE-MIB::cswSwitchState', 'CISCO-STACKWISE-MIB::cswStackPortOperStatus'];
        // some 15.x switches report stacking when they are not stacked
        $skipStack = SnmpQuery::enumStrings()->get('CISCO-STACKWISE-MIB::cswRingRedundant.0')->throwIfConnectionError()->value() == 'false'
            && count(SnmpQuery::walk('CISCO-STACKWISE-MIB::cswSwitchRole')->throwIfConnectionError()->values()) <= 1;
        $switchRole = 0;
        $switchState = 0;

        foreach ([
            // oid, numeric oid, state name, description (a column or text)
            ['CISCO-WAN-3G-MIB::c3gModemStatus', '.1.3.6.1.4.1.9.9.661.1.3.1.1.6', 'c3gModemStatus', 'Modem status'],
            ['CISCO-WAN-3G-MIB::c3gGsmCurrentBand', '.1.3.6.1.4.1.9.9.661.1.3.4.1.1.3', 'c3gGsmCurrentBand', 'Current band'],
            ['CISCO-WAN-3G-MIB::c3gGsmPacketService', '.1.3.6.1.4.1.9.9.661.1.3.2.1.5', 'c3gGsmPacketService', 'Packet service'],
            ['CISCO-WAN-3G-MIB::c3gGsmCurrentRoamingStatus', '.1.3.6.1.4.1.9.9.661.1.3.2.1.6', 'c3gGsmCurrentRoamingStatus', 'Roaming status'],
            ['CISCO-WAN-3G-MIB::c3gGsmSimStatus', '.1.3.6.1.4.1.9.9.661.1.3.5.1.1.2', 'c3gGsmSimStatus', 'SIM status'],
            ['CISCO-ENVMON-MIB::ciscoEnvMonVoltageStatusTable', '.1.3.6.1.4.1.9.9.13.1.2.1.7', 'ciscoEnvMonVoltageState', 'ciscoEnvMonVoltageStatusDescr'],
            ['CISCO-ENVMON-MIB::ciscoEnvMonTemperatureStatusTable', '.1.3.6.1.4.1.9.9.13.1.3.1.6', 'ciscoEnvMonTemperatureState', 'ciscoEnvMonTemperatureStatusDescr'],
            ['CISCO-ENVMON-MIB::ciscoEnvMonFanStatusTable', '.1.3.6.1.4.1.9.9.13.1.4.1.3', 'ciscoEnvMonFanState', 'ciscoEnvMonFanStatusDescr'],
            ['CISCO-ENVMON-MIB::ciscoEnvMonSupplyStatusTable', '.1.3.6.1.4.1.9.9.13.1.5.1.3', 'ciscoEnvMonSupplyState', 'ciscoEnvMonSupplyStatusDescr'],
            ['CISCO-ENTITY-FRU-CONTROL-MIB::cefcFRUPowerStatusTable', '.1.3.6.1.4.1.9.9.117.1.1.2.1.2', 'cefcFRUPowerOperStatus', 'Sensor Name'],
            ['CISCO-RF-MIB::cRFStatusUnitState', '.1.3.6.1.4.1.9.9.176.1.1.2', 'cRFStatusUnitState', 'VSS Device State'],
            ['CISCO-RF-MIB::cRFStatusPeerUnitState', '.1.3.6.1.4.1.9.9.176.1.1.4', 'cRFStatusPeerUnitState', 'VSS Peer State'],
            ['CISCO-RF-MIB::cRFCfgRedundancyOperMode', '.1.3.6.1.4.1.9.9.176.1.2.16', 'cRFCfgRedundancyOperMode', 'VSS Mode'],
            ['CISCO-STACKWISE-MIB::cswGlobals', '.1.3.6.1.4.1.9.9.500.1.1.3', 'cswRingRedundant', 'Stack Ring - Redundant'],
            ['CISCO-STACKWISE-MIB::cswSwitchRole', '.1.3.6.1.4.1.9.9.500.1.2.1.1.3', 'cswSwitchRole', 'Stack Role - Switch#'],
            ['CISCO-STACKWISE-MIB::cswSwitchState', '.1.3.6.1.4.1.9.9.500.1.2.1.1.6', 'cswSwitchState', 'Stack State - Switch#'],
            ['CISCO-STACKWISE-MIB::cswStackPortOperStatus', '.1.3.6.1.4.1.9.9.500.1.2.2.1.1', 'cswStackPortOperStatus', 'Stack Port Status - '],
            ['CISCO-RESILIENT-ETHERNET-PROTOCOL-MIB::crepSegmentComplete', '.1.3.6.1.4.1.9.9.601.1.3.1.1.4', 'crepSegmentComplete', 'REP State - Segment '],
        ] as [$oid, $numOid, $state, $descr]) {
            if ($skipStack && in_array($oid, $stack)) {
                continue;
            }

            $data = SnmpQuery::hideMib()->walk($oid)->throwIfConnectionError()->valuesByIndex();
            if (empty($data)) {
                continue;
            }

            // a single switch, skip this table and the stacking tables
            if (($data[0][$state] ?? null) == 'nonRedundant' || ($data[0]['cswMaxSwitchNum'] ?? null) == '1') {
                $skipStack = true;
                continue;
            }

            // StackWise Virtual always reports false for cswRingRedundant, it has no meaning there
            if (($data[0]['cswRingRedundant'] ?? null) == 2 && SnmpQuery::get('ENTITY-MIB::entPhysicalName.1')->throwIfConnectionError()->value() == 'Virtual Stack') {
                continue;
            }

            foreach ($data as $index => $entry) {
                if ($state === 'ciscoEnvMonTemperatureState' && empty($entry[$descr])) {
                    continue;
                }

                $group = null;
                $name = match ($state) {
                    'cRFStatusUnitState', 'cRFStatusPeerUnitState', 'cRFCfgRedundancyOperMode', 'cswRingRedundant' => $descr,
                    'cswSwitchRole' => $descr . ++$switchRole,
                    'cswSwitchState' => $descr . ++$switchState,
                    // stack ports may not be in the ports table, fall back to the device's own name
                    'cswStackPortOperStatus' => $descr . (PortCache::getByIfIndex($index, $this->getDeviceId())?->ifDescr ?: SnmpQuery::get("IF-MIB::ifDescr.$index")->value()),
                    'cefcFRUPowerOperStatus' => $this->ciscoEntityName($index),
                    'c3gModemStatus', 'c3gGsmCurrentBand', 'c3gGsmPacketService', 'c3gGsmCurrentRoamingStatus', 'c3gGsmSimStatus' => $descr,
                    'crepSegmentComplete' => $descr . $index,
                    default => ucwords($entry[$descr] ?? 'State'),
                };
                if (str_starts_with($state, 'c3g')) {
                    $group = $this->ciscoEntityName($index);
                }

                $sensors->push(new Sensor([
                    'sensor_class' => 'state',
                    'sensor_oid' => "$numOid.$index",
                    'sensor_index' => $index,
                    'sensor_type' => $state,
                    'sensor_descr' => trim($name),
                    'sensor_current' => $entry[$state] ?? null,
                    'entPhysicalIndex' => $index,
                    'group' => $group,
                ])->withStates(self::ciscoStates($state)));
            }
        }

        return $sensors;
    }

    private function ciscoEntityName(int|string $index): string
    {
        return (string) (SnmpQuery::cache()->walk('ENTITY-MIB::entPhysicalName')->pluck()[$index] ?? '');
    }

    /**
     * @return list<array{value: int, generic: int, descr: string}>
     */
    private static function ciscoStates(string $state): array
    {
        return match ($state) {
            'cRFStatusUnitState','cRFStatusPeerUnitState' => [
                ['value' => 1, 'generic' => 3, 'descr' => 'notKnown'],
                ['value' => 2, 'generic' => 0, 'descr' => 'disabled'],
                ['value' => 3, 'generic' => 1, 'descr' => 'initialization'],
                ['value' => 4, 'generic' => 1, 'descr' => 'negotiation'],
                ['value' => 5, 'generic' => 1, 'descr' => 'standbyCold'],
                ['value' => 6, 'generic' => 1, 'descr' => 'standbyColdConfig'],
                ['value' => 7, 'generic' => 1, 'descr' => 'standbyColdFileSys'],
                ['value' => 8, 'generic' => 1, 'descr' => 'standbyColdBulk'],
                ['value' => 9, 'generic' => 0, 'descr' => 'standbyHot'],
                ['value' => 10, 'generic' => 1, 'descr' => 'activeFast'],
                ['value' => 11, 'generic' => 1, 'descr' => 'activeDrain'],
                ['value' => 12, 'generic' => 1, 'descr' => 'activePreconfig'],
                ['value' => 13, 'generic' => 1, 'descr' => 'activePostconfig'],
                ['value' => 14, 'generic' => 0, 'descr' => 'active'],
                ['value' => 15, 'generic' => 1, 'descr' => 'activeExtraload'],
                ['value' => 16, 'generic' => 1, 'descr' => 'activeHandback'],
            ],
            'cRFCfgRedundancyOperMode' => [
                ['value' => 1, 'generic' => 0, 'descr' => 'nonRedundant'],
                ['value' => 2, 'generic' => 0, 'descr' => 'staticLoadShareNonRedundant'],
                ['value' => 3, 'generic' => 0, 'descr' => 'dynamicLoadShareNonRedundant'],
                ['value' => 4, 'generic' => 0, 'descr' => 'staticLoadShareRedundant'],
                ['value' => 5, 'generic' => 0, 'descr' => 'dynamicLoadShareRedundant'],
                ['value' => 6, 'generic' => 0, 'descr' => 'coldStandbyRedundant'],
                ['value' => 7, 'generic' => 0, 'descr' => 'warmStandbyRedundant'],
                ['value' => 8, 'generic' => 0, 'descr' => 'hotStandbyRedundant'],
            ],
            'cswRingRedundant' => [
                ['value' => 1, 'generic' => 0, 'descr' => 'true'],
                ['value' => 2, 'generic' => 2, 'descr' => 'false'],
            ],
            'cswSwitchRole' => [
                ['value' => 1, 'generic' => 0, 'descr' => 'master'],
                ['value' => 2, 'generic' => 0, 'descr' => 'member'],
                ['value' => 3, 'generic' => 0, 'descr' => 'notMember'],
                ['value' => 4, 'generic' => 0, 'descr' => 'standby'],
            ],
            'cswSwitchState' => [
                ['value' => 1, 'generic' => 1, 'descr' => 'waiting'],
                ['value' => 2, 'generic' => 1, 'descr' => 'progressing'],
                ['value' => 3, 'generic' => 1, 'descr' => 'added'],
                ['value' => 4, 'generic' => 0, 'descr' => 'ready'],
                ['value' => 5, 'generic' => 2, 'descr' => 'sdmMismatch'],
                ['value' => 6, 'generic' => 2, 'descr' => 'verMismatch'],
                ['value' => 7, 'generic' => 2, 'descr' => 'featureMismatch'],
                ['value' => 8, 'generic' => 2, 'descr' => 'newMasterInit'],
                ['value' => 9, 'generic' => 1, 'descr' => 'provisioned'],
                ['value' => 10, 'generic' => 2, 'descr' => 'invalid'],
                ['value' => 11, 'generic' => 1, 'descr' => 'removed'],
            ],
            'cefcFRUPowerOperStatus' => [
                ['value' => 1, 'generic' => 2, 'descr' => 'off (other)'],
                ['value' => 2, 'generic' => 0, 'descr' => 'on'],
                ['value' => 3, 'generic' => 1, 'descr' => 'off (admin)'],
                ['value' => 4, 'generic' => 2, 'descr' => 'off (denied)'],
                ['value' => 5, 'generic' => 2, 'descr' => 'off (environmental)'],
                ['value' => 6, 'generic' => 2, 'descr' => 'off (temperature)'],
                ['value' => 7, 'generic' => 2, 'descr' => 'off (fan)'],
                ['value' => 8, 'generic' => 2, 'descr' => 'failed'],
                ['value' => 9, 'generic' => 1, 'descr' => 'on (fan failed)'],
                ['value' => 10, 'generic' => 2, 'descr' => 'off (cooling)'],
                ['value' => 11, 'generic' => 2, 'descr' => 'off (connector rating)'],
                ['value' => 12, 'generic' => 1, 'descr' => 'on (no inline power)'],
            ],
            'c3gModemStatus' => [
                ['value' => 1, 'generic' => 3, 'descr' => 'unknown'],
                ['value' => 2, 'generic' => 2, 'descr' => 'offline'],
                ['value' => 3, 'generic' => 0, 'descr' => 'online'],
                ['value' => 4, 'generic' => 1, 'descr' => 'low power mode'],
            ],
            'c3gGsmCurrentBand' => [
                ['value' => 1, 'generic' => 3, 'descr' => 'unknown'],
                ['value' => 2, 'generic' => 2, 'descr' => 'invalid'],
                ['value' => 3, 'generic' => 3, 'descr' => 'none'],
                ['value' => 4, 'generic' => 0, 'descr' => 'gsm850'],
                ['value' => 5, 'generic' => 0, 'descr' => 'gsm900'],
                ['value' => 6, 'generic' => 0, 'descr' => 'gsm1800'],
                ['value' => 7, 'generic' => 0, 'descr' => 'gsm1900'],
                ['value' => 8, 'generic' => 0, 'descr' => 'wcdma800'],
                ['value' => 9, 'generic' => 0, 'descr' => 'wcdma850'],
                ['value' => 10, 'generic' => 0, 'descr' => 'wcdma1900'],
                ['value' => 11, 'generic' => 0, 'descr' => 'wcdma2100'],
                ['value' => 12, 'generic' => 0, 'descr' => 'lte band'],
            ],
            'c3gGsmPacketService' => [
                ['value' => 1, 'generic' => 3, 'descr' => 'unknown'],
                ['value' => 2, 'generic' => 1, 'descr' => 'none'],
                ['value' => 3, 'generic' => 0, 'descr' => 'gprs'],
                ['value' => 4, 'generic' => 0, 'descr' => 'edge'],
                ['value' => 5, 'generic' => 0, 'descr' => 'umts wcdma'],
                ['value' => 6, 'generic' => 0, 'descr' => 'hsdpa'],
                ['value' => 7, 'generic' => 0, 'descr' => 'hsupa'],
                ['value' => 8, 'generic' => 0, 'descr' => 'hspa'],
                ['value' => 9, 'generic' => 0, 'descr' => 'hspa plus'],
                ['value' => 10, 'generic' => 0, 'descr' => 'lte'],
            ],
            'c3gGsmCurrentRoamingStatus' => [
                ['value' => 1, 'generic' => 3, 'descr' => 'unknown'],
                ['value' => 2, 'generic' => 0, 'descr' => 'roaming'],
                ['value' => 3, 'generic' => 0, 'descr' => 'home'],
            ],
            'c3gGsmSimStatus' => [
                ['value' => 1, 'generic' => 3, 'descr' => 'unknown'],
                ['value' => 2, 'generic' => 0, 'descr' => 'ok'],
                ['value' => 3, 'generic' => 0, 'descr' => 'not inserted'],
                ['value' => 4, 'generic' => 1, 'descr' => 'removed'],
                ['value' => 5, 'generic' => 2, 'descr' => 'initFailure'],
                ['value' => 6, 'generic' => 2, 'descr' => 'generalFailure'],
                ['value' => 7, 'generic' => 2, 'descr' => 'locked'],
                ['value' => 8, 'generic' => 2, 'descr' => 'chv1Blocked'],
                ['value' => 9, 'generic' => 2, 'descr' => 'chv2Blocked'],
                ['value' => 10, 'generic' => 2, 'descr' => 'chv1Rejected'],
                ['value' => 11, 'generic' => 2, 'descr' => 'wcchv2Rejecteddma2100'],
                ['value' => 12, 'generic' => 2, 'descr' => 'mepLocked'],
                ['value' => 13, 'generic' => 2, 'descr' => 'networkRejected'],
            ],
            'crepSegmentComplete' => [
                ['value' => 0, 'generic' => 3, 'descr' => 'unknown'],
                ['value' => 1, 'generic' => 0, 'descr' => 'complete'],
                ['value' => 2, 'generic' => 2, 'descr' => 'incomplete'],
            ],
            default => [
                ['value' => 1, 'generic' => 0, 'descr' => 'normal'],
                ['value' => 2, 'generic' => 1, 'descr' => 'warning'],
                ['value' => 3, 'generic' => 2, 'descr' => 'critical'],
                ['value' => 4, 'generic' => 3, 'descr' => 'shutdown'],
                ['value' => 5, 'generic' => 3, 'descr' => 'notPresent'],
                ['value' => 6, 'generic' => 2, 'descr' => 'notFunctioning'],
            ],
        };
    }
}
