Notes for the next catalogue. When a change alters what people see, add a line for it under a Breaking, New, Changed or Fixed heading.

## New

- **Server and UPS states:** Dell OpenManage, HP Insight and Network UPS Tools (NUT) states now have labels on Linux, Windows, VMware and NAS systems (#63).
- **Extreme and Avaya ERS:** fan and power supply states now have labels (#63).

## Changed

- **Aviat WTM:** receive modulation now shows QPSK as critical, 16-QAM as a warning and N/A as unknown (#64).
- **ZTE ZXA10:** a fan that is down or offline is now critical, and an unknown one shows as unknown (#64).
- **Infoblox NIOS:** service status labels are now lower case (#64).
- **Labels no longer included:** PoE status on MikroTik and TP-Link JetStream, Cisco states on Viptela, and Dell and HP server states on systems that aren't servers. LibreNMS 26.12 no longer creates these sensors (#64).
- **Avtech RoomAlert 32E:** relay states no longer have labels, because LibreNMS now works out their identity on the device (#64).

## Fixed

- **RACOM RAy and RAy3:** transmit and receive modulation are no longer swapped, and RAy3 shows the right rate for each value (#64).

- **Cisco states:** cellular, power supply, redundancy, stack and REP states keep their labels now that LibreNMS 26.12 defines them differently (#63).
- **UPS and Raspberry Pi states:** battery, output source and self-test states on 23 systems that use the standard UPS MIB, and Raspberry Pi codec states, keep their labels in LibreNMS 26.12 (#66).
