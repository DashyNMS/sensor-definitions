# Sensor definitions design

The pack and shared Core reader implement the sharded protocol below. Desktop, its bundled MCP server and Mobile all use that reader. Each app supplies its own settings, storage and device context. [ROADMAP.md](ROADMAP.md) lists what's delivered and what's still undecided.

## Ownership and settings

The definitions repository owns data generation, provenance, validation and catalogue releases. Core owns matching, catalogue parsing, download validation, caching and change notifications. The app owns user controls and supplies an absolute path to its data folder. No UI framework belongs in the catalogue repository or Core reader.

Both apps have a **Settings → Sensor definitions** page:

| Control | Desktop | Mobile |
| --- | --- | --- |
| On or off | **Use sensor definitions** | **Sensor definitions** switch |
| Source | Official repository, or **Use a custom repository** | Official repository, or **Use my own repository** |
| Manual check, while on and with no unsaved changes | **Update definitions** | **Update now** |
| Shown | Source, status, catalogue version, last check and storage path | Source, status, catalogue version and last check |

Core's reader is off until an app turns it on. Both apps turn on the official source when no choice has been saved, so supported state readings get names once their definitions have downloaded. A saved choice always wins, including off, and a damaged preference file isn't overwritten. Desktop's demo mode leaves definitions off.

Changes to the switch or source are a draft until the user chooses **Save**. Changing a repository doesn't download anything while the feature is off. Both pages explain that turning it off removes the downloaded definitions.

The preference file sits beside the definitions directory, not inside it, so removing the definitions keeps the choice. It contains `enabled`, `useCustomRepository` and `customRepository`, and no API tokens or account identifiers. The custom repository address is kept while the feature is off, so it doesn't have to be entered again.

## Installation storage

Each app keeps the preference and downloads in its own per-user data folder, never in the app package or the current working directory:

| App | Data folder | Preference file |
| --- | --- | --- |
| Desktop on Windows | `%APPDATA%\DashyNMS` | `sensor-definitions.json` |
| Desktop on macOS | `~/Library/Application Support/DashyNMS/avalonia` | `sensor-definitions.json` |
| Desktop on Linux | `~/.config/DashyNMS/avalonia`, or under `XDG_CONFIG_HOME` | `sensor-definitions.json` |
| Mobile | Core's data folder inside the app's private storage, not a cache the system may clear | `installation-settings.json` |

Definitions go in `sensor-definitions/` in the same folder. Windows development builds use an `avalonia` subfolder, and Desktop's demo mode has its own folder, emptied each time it starts.

The original design put Desktop's files beside the app. Builds up to 2.0.0-preview.14 did that, which left stray files in `/Applications` on macOS and depended on the installation folder being writable. Desktop now copies an old preference into the data folder on first start, then removes the old files where it can. Old downloads aren't copied, because they download again.

A data folder may retain several sources:

```text
<data-folder>/<preference file>
<data-folder>/sensor-definitions/
  sources/<source-key>/index.json
  sources/<source-key>/checked.txt
  sources/<source-key>/objects/<compressed-shard-sha256>.gz
  sources/<source-key>/notices-<sha256>.txt
```

`source-key` is derived from the canonical repository/feed identity, never a user-controlled filesystem path. Keep definitions free of server names, device identifiers, readings, sign-in tokens and chat history. Desktop passes the paths of the definitions directory and preference file to its bundled MCP process, which opens them read-only and never keeps its own cache. Mobile's Intelligence lookups use a read-only store over the same files. Only the app downloads; read-only consumers reread the saved choice on each lookup, so turning definitions off applies to the next one.

The preference belongs to the installation, not the account. What sign-out does to it and the downloads differs by app:

| Action | Preference | Downloaded definitions |
| --- | --- | --- |
| Desktop: **Sign out** | Kept | Removed, then downloaded again if the feature is on |
| Mobile: **Sign out** | Kept | Kept |
| Mobile: **Sign out and forget everything** | Removed, so the next launch starts with the default | Removed |
| Turning definitions off in either app | Kept, as off | Removed |

Desktop's sign-out clears its data folder, so the app saves the preference first and writes it back afterwards. Losing the downloads costs one more download and no user choice. Mobile's ordinary sign-out doesn't clear its data folder, and the definitions hold no account data, so they stay.

App upgrades leave the data folder alone. Uninstalling Desktop on Windows asks whether to remove it, and a silent uninstall keeps it. On macOS and Linux, removing the app leaves it in place. Deleting the Mobile app removes its storage.

## Disabling and deletion

Disabling takes effect immediately for resolution and synchronisation. Cancel in-flight work, invalidate its generation token and wait for the writer lock before removing the definitions root, including all source caches, staged downloads and catalogue backups. Do not delete anything else in the data folder, including the preference file.

A completed download must recheck enabled state, selected source and generation while holding the commit lock. It must never recreate the folder after disable. Re-enabling starts a fresh sync. Failed deletion leaves the feature off and exposes a pending-cleanup error; do not report that files were removed when they remain.

Use path containment checks against the resolved definitions root for every deletion. Symlinks/reparse points must not redirect cleanup outside that root. Replacing an active catalogue during an update is normal synchronisation; the reader removes the whole cache only on explicit disable, never on expiry. An app clearing its data folder, as described above, is separate.

## Custom repositories

Accept a compatible catalogue repository, not an arbitrary MIB repository or executable importer. Initial scope is public HTTPS GitHub repository URLs such as `https://github.com/example-org/sensor-definitions`. Normalise owner/repository identity and reject malformed URLs, embedded credentials, query strings and traversal. Other Git hosts can use a future feed adapter with the same data contract. Private repository authentication is outside the current adapter and must not reuse a LibreNMS API token.

Official and custom sources obey identical size, schema, provenance and integrity checks. A custom source is authoritative only when selected; do not silently merge it with official mappings. Switching source cancels obsolete updates and changes the generation token. Use a previously validated cache for the selected source, or raw readings while its first catalogue downloads. Keep other source caches until the feature is disabled or the app clears its data folder. If the custom source fails, show the failure rather than quietly apply official definitions as if they came from the custom source.

Do not run code, PHP, shell scripts or MIB tooling downloaded from either source. Source import runs in the data repository's build process. Each catalogue release is independently versioned; end-user applications download the published data assets, not a Git checkout.

## Matching and interpretation

Version 1 matches state sensors using exact LibreNMS device `os`, exact sensor `sensor_type`, and a numeric OID prefix. All required selectors must be present and match. Normalise a leading dot on numeric OIDs; prefix comparison uses OID components, so `.1.2` cannot match `.1.20`. Match OS and sensor type as identifiers, not human-readable descriptions. Do not infer sensor identity from description text, IP addresses or vendor name alone.

Among candidates with the same exact identifiers, choose the longest matching OID prefix only if that leaves one definition. Equal-specificity conflicts are unresolved and fail catalogue validation when detectable. Never select whichever record happens to be first. Do not round a fractional reading to make it fit an enumeration. Integer values are encoded as canonical decimal strings in the catalogue to avoid JSON floating-point precision loss; Core only resolves values it can represent exactly from the API response.

Each resolved state has a label and an optional generic state: `ok`, `warning`, `critical` or `unknown`. `null` means no authoritative severity mapping is supplied, as can happen with a MIB-only enum. A label-only mapping must not turn an unknown state green or invent a threshold. These mappings describe sensor presentation; they do not create, recover or acknowledge LibreNMS alert records.

Schema 2 adds bounded sensor-type templates, a fixed OID suffix after a variable index, and source-derived device conditions for OS, hardware, version and sysObjectID. Predicates support equality, containment, presence and boolean groups. Missing metadata stays unknown, including through negation. The reader ranks matching OID prefix/suffix specificity and exact/template/any type selectors; equally ranked conflicting states remain ambiguous.

One verified match from the selected catalogue supplies the displayed label and authoritative generic state. Otherwise the raw reading remains visible with a structured unresolved reason. No server API enhancement or live discovery execution is required. Source revisions record provenance, not verified compatibility with every firmware version. Unsupported context expressions are reported and excluded.

## Import pipeline

Pin the official LibreNMS repository and exact commit. Extract YAML mappings and analyse PHP with a bounded Tree-sitter interpreter; never execute upstream PHP or unknown calls. Follow metadata, shared includes and declared OS inheritance without vendor registration. Resolve missing qualified numeric OIDs through pinned SMI syntax parsing and preserve provenance. Runtime translation labels, uncertain coercions and unsupported control flow remain explicit omissions. See [IMPORT-COVERAGE.md](IMPORT-COVERAGE.md) for supported constructs and boundaries.

Emit deterministic ordering, detect duplicate selectors/values, and validate each mapping against fixtures. Do not turn unsupported dynamic discovery logic into a guessed mapping. Produce a coverage report listing imported, unsupported and conflicting definitions. Reviewed corrections need their own provenance and regression fixture. No real customer network data goes into fixtures.

The draft example uses the documentation-only enterprise number 32473: [RFC 5612](https://www.rfc-editor.org/rfc/rfc5612). It must not appear in a production vendor catalogue.

## Versioning and update protocol

Separate `schemaVersion` from `catalogueVersion`. A schema-1 reader follows `feeds/v1/stable.json`. The contextual reader prefers `feeds/v2/stable.json`, falling back to v1 only when the v2 feed returns HTTP 404. Invalid feeds or other failures do not trigger a silent format downgrade. Use immutable tagged releases for catalogue assets; publish the channel pointer only after its referenced release is available and validated. A stable feed must not select a prerelease catalogue. The stable feed is the small OS index, not a monolithic catalogue. The catalogue version is in the index; OS data omits it so unchanged content can be reused across releases.

Abbreviated stable index:

```json
{
  "schemaVersion": 1,
  "catalogueVersion": "1.0.0",
  "notices": { "sha256": "<digest>", "downloadBytes": 35000 },
  "shards": [
    { "os": "ios", "sha256": "<compressed digest>", "downloadBytes": 1234, "expandedBytes": 12345, "definitions": 12 }
  ]
}
```

This abbreviated example uses placeholders; the index schema and generated manifests require full SHA-256 values. Readers construct shard and notice URLs from the selected repository and immutable version tag, so feeds cannot redirect downloads to arbitrary servers. The first implementation uses HTTPS and SHA-256, not signature verification. A checksum does not authenticate a compromised publisher; selecting a repository trusts that publisher. Signing/key rotation is a future extension and must not be claimed as implemented.

While enabled, Core fetches the index only if the last successful check was at least 24 hours ago, or when the user asks for an update. Desktop asks Core at startup and hourly. Mobile asks at launch and when it returns to the foreground, never from a background alert check. Both also ask after the user saves a change that leaves definitions on, and when they apply definitions to polled state sensors. Mobile applies them only in the foreground. Repaint existing sensor values after an atomic catalogue swap; do not restart the app or discard selections. No update check should delay startup or require LibreNMS sign-in. Network failures keep the selected source's last validated catalogue. The offline-cache fix additionally reloads validated disk shards after a failed stale-feed refresh and backs off automatic retries for 15 minutes across the fleet; manual updates bypass that backoff.

Fetch only shards for requested device OS identifiers. Store compressed objects by hash within their source directory and validate each before atomic promotion of the index/loaded set. Limits are 1 MiB for the index/notices, 512 KiB compressed and 2 MiB expanded per OS shard. The lookup LRU holds at most 16 systems / 4 MiB of source JSON; parsed-object overhead and visible resolved rows are additional memory. Eviction from this memory cache never deletes disk data. A mixed fleet is processed one OS group at a time so even a network with more systems than the LRU limit resolves all its sensors. Keep current data on failure; update status explains the failure. A failed periodic check never evicts the disk cache.

## Core and app integration

Core provides typed sensor OID/type fields, a catalogue reader/resolver and an installation store/updater. Expose resolution provenance and unresolved reasons without UI strings. The caller supplies storage, source settings, update permission and cancellation. Desktop and its bundled MCP server read the same files, so they use the same catalogue version.

Applying a change takes effect without a restart. Both apps show labels with the raw value still available (Desktop in the tooltip, Mobile beneath the name), retain raw values for graphs, and use only authoritative generic states for state colours. Turning the feature off restores current raw-value behaviour and clears in-memory resolved labels as well as files.

No changes are proposed here to SNMP polling, LibreNMS credentials, existing alert retrieval, app update scheduling or the 2.0.0 release pipeline.
