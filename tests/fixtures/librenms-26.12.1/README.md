# LibreNMS 26.12.1 review fixtures

From official LibreNMS commit `ad283f803a2ac7eae28718d11a00c4555b25d289`, retaining LibreNMS's GPL-3.0-or-later licence. See the repository's NOTICES.md.

- `LibreNMS/OS/Shared/Cisco.php` is an excerpt: unmodified lines 1-102 (header, imports and class declaration) and 1545-1780 (`discoverCiscoStateSensors()`, `ciscoEntityName()` and `ciscoStates()`).
- `LibreNMS/OS/Avtech.php`, `LibreNMS/OS/Linux.php`, `LibreNMS/OS/Traits/HpInsightAgents.php` and `LibreNMS/OS/Traits/UpsMib.php` are unmodified copies.

LibreNMS 26.12 deleted `includes/discovery/sensors/state/cisco.inc.php` and moved its tables into the Cisco class. The 13 reviewed mappings must keep the fingerprints they had in 26.11.0.

The RoomAlert 32E relay (`avtech/relay/1.3.6.1.4.1.20916.1.8.1.1.6`) is a reviewed omission. Its OID is whichever walked key matches a regular expression, and it is only discovered after a product check that can query the device. Neither can be established from the source alone.

The UPS-MIB and Raspberry Pi codec states moved from `rfc1628.inc.php` and `linux.inc.php` into `UpsMib.php` and `Linux.php` with the same identities and tables. UPS states apply only where the OS definition sets `rfc1628_compat`.

## Reviewed baseline changes

`resources/definitions/os_discovery/` holds unmodified copies of the YAML files behind these changes:

- **`ray`, `ray3`:** the transmit and receive modulation OIDs were the wrong way round. `RAY-MIB` and `RAY3-MIB` put receive at `ifRadio.7` and transmit at `ifRadio.8`. Four fingerprints move to the corrected OIDs. The `ray3` values also shift down by one, because LibreNMS now follows the text that live devices report rather than the MIB's enumeration.
- **`aviat-wtm`:** N/A is now unknown, QPSK critical and 16-QAM a warning. The 512-QAM and 1024-QAM HG names are corrected, and two QPSK rates are new.
- **`nios`:** service labels are lower case. Severities are unchanged.
- **`zxa10`:** a fan that is down or offline is now critical, and unknown is now unknown rather than critical.
- **`avtech`:** the 12S and 32S relay tables became one entry per relay. Their two fingerprints are replaced by three. The 32E relay is the omission described above.
- **`routeros`, `swos`, `jetstream`:** PoE status is PoE data in LibreNMS now, not a state sensor. Three fingerprints are removed.

The 13 `viptela` fingerprints are also removed. Its states came from the deleted Cisco group include, and `LibreNMS/OS/Viptela.php` extends `OS` rather than the shared Cisco class, so LibreNMS no longer creates those sensors.

## Reviewed source omissions

All are under `LibreNMS/OS/`:

- **`Apc.php`:** contact severities and cooling unit states are read from the device.
- **`Avtech.php`:** the 32E relay's OID and the RoomAlert MAX sensor classes are chosen at runtime.
- **`Linux.php`:** user-defined GPIO sensors get their class and states from the device.
- **`RittalCmcIiiPu.php`:** the sensor class and labels come from the device.
- **`Traits/SafHpiSensors.php`:** the state table is chosen by a category read from the device. These states weren't in the catalogue before.
- **`Traits/ServerHardware.php`:** only chooses between the Dell, HP and Supermicro traits, which are analysed themselves.
- **`Traits/LegacySensorDiscovery.php`, `Traits/LegacySensorPolling.php`:** run the remaining PHP includes, which are analysed themselves. Polling declares no states.
