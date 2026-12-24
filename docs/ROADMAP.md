# Roadmap

What the sensor definitions project has delivered, and the decisions still open. [DESIGN.md](DESIGN.md) describes how each part works today.

## Delivered

- **Catalogue:** the importer builds definitions from official LibreNMS YAML and PHP sources without running them. Every source is accounted for in a coverage report, and losing or changing a mapping in the reviewed coverage baseline stops a build. See [import coverage](IMPORT-COVERAGE.md).
- **Schemas:** schema 1 holds exact mappings. Schema 2 adds conditions for hardware, version and sysObjectID. Both are published from the same source.
- **Publishing:** a daily check finds the latest stable LibreNMS release and builds it on Windows, macOS and Linux. If every check passes, it's published under an immutable tag and activated on the stable feeds automatically; a failed coverage gate waits for review. Apps pick it up without an update of their own.
- **Core reader:** matching, bounded downloads, a cache kept apart for each source, offline use, and clean-up when the feature is turned off.
- **Desktop, from 2.0.0:** settings, state names and colours, and read-only access for its bundled MCP server.
- **Mobile, from 2.0.0:** settings, state names and colours, and storage in the app's data folder. Intelligence lookups read the same definitions.

## Decided

| Question | Decision |
| --- | --- |
| On or off by default | On in both apps when no choice has been saved. Core's reader stays off until an app turns it on |
| Where files go | The app's data folder, not beside the installed app |
| Sign-out | Signing out keeps the choice. If definitions are on, Desktop downloads the files again and Mobile keeps them. Mobile's **Sign out and forget everything** removes both |
| Licensing | MIT for the original code and documentation; LibreNMS-derived data keeps its GPL-3.0-or-later terms. See [NOTICES.md](../NOTICES.md) |
| Mappings that vary by device | Schema 2 conditions, never flattened into schema 1 |

The [design](DESIGN.md#installation-storage) gives the reasons for the storage and sign-out choices.

## Still open

- **Signing:** manifests have checksums but no signature, so choosing a source means trusting its publisher. Signing needs a key and trust process for official and custom sources.
- **Other sources:** private repositories and Git hosts other than GitHub aren't supported.
- **Standalone MCP server:** it uses definitions only when the program that starts it supplies their location, as Desktop does. Who downloads them for a server running on its own is undecided.
- **Going back to an earlier catalogue:** activation refuses a lower version, and there's no agreed way to return the stable feeds to a known good release.
- **Unsupported mappings:** some LibreNMS states depend on live SNMP values or code the importer can't analyse safely. [Import coverage](IMPORT-COVERAGE.md#explicit-boundaries-and-release-gates) lists the boundaries.
