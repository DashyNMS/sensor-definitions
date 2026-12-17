# LibreNMS 26.12.1 OS class fixtures

From official LibreNMS commit `ad283f803a2ac7eae28718d11a00c4555b25d289`, retaining LibreNMS's GPL-3.0-or-later licence. See the repository's NOTICES.md.

- `LibreNMS/OS/Shared/Cisco.php` is an excerpt: unmodified lines 1-102 (header, imports and class declaration) and 1545-1780 (`discoverCiscoStateSensors()`, `ciscoEntityName()` and `ciscoStates()`).
- `LibreNMS/OS/Avtech.php`, `LibreNMS/OS/Linux.php`, `LibreNMS/OS/Traits/HpInsightAgents.php` and `LibreNMS/OS/Traits/UpsMib.php` are unmodified copies.

LibreNMS 26.12 deleted `includes/discovery/sensors/state/cisco.inc.php` and moved its tables into the Cisco class. The 13 reviewed mappings must keep the fingerprints they had in 26.11.0.

The RoomAlert 32E relay (`avtech/relay/1.3.6.1.4.1.20916.1.8.1.1.6`) is a reviewed omission. Its OID is whichever walked key matches a regular expression, and it is only discovered after a product check that can query the device. Neither can be established from the source alone.

The UPS-MIB and Raspberry Pi codec states moved from `rfc1628.inc.php` and `linux.inc.php` into `UpsMib.php` and `Linux.php` with the same identities and tables. UPS states apply only where the OS definition sets `rfc1628_compat`.
