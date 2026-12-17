# Developing sensor definitions

Use Python 3.12 and Git; publication also needs GitHub CLI.

## Build and test

Install `requirements.txt`. Check out the exact commit in `sources/librenms.json` into `.upstream`, including all paths listed there and `LICENSE.txt`: OS discovery/detection definitions, the discovery include tree, OS classes, supporting device/interfaces directories and MIBs. The build rejects incomplete checkouts and non-LibreNMS source repositories. Never execute upstream discovery code.

The official pack imports definitions exclusively from official LibreNMS. YAML uses `state_name` when present and otherwise the original `oid`, independently of the reading's `value` field. Missing numeric OIDs are resolved from qualified `value`/`oid` symbols using pinned PySMI/Lark syntax-tree parsing, including module imports. Only resolved numbers and provenance enter the pack; no MIB runtime, generated Python or discovery code runs in clients. Missing/ambiguous modules, dynamic identities and unsupported syntax are reported. MIB facts never supply severity; that still comes from explicit LibreNMS state tables.

```text
python -m pip install -r requirements.txt
python -m unittest discover -s tests -v
python tools/catalogue.py build --upstream .upstream --version 1.0.0 --output artifacts/first
python tools/catalogue.py build --upstream .upstream --version 1.0.0 --output artifacts/second
```

Compare the generated files byte for byte. CI repeats this on Windows, macOS and Linux. Review `coverage.json` for unsupported/conflicting mappings. Add regression fixtures for mapping changes and preserve exact source paths and authoritative severity provenance.

Coverage includes an input inventory with per-source status, extracted mapping counts, omission reasons and content hashes. All discovery include/OS PHP files are accounted for, including files with no static state marker. A source with no static marker is not a claim that indirect state discovery is impossible. The legacy state PHP directory is always inventoried regardless of its contents or filename. Referenced sources missing from the inventory fail the build.

## PHP compiler development

The structured PHP compiler uses pinned Tree-sitter bindings and never runs PHP or upstream calls. Its inputs for the official pack come exclusively from the pinned official LibreNMS checkout. Additional vendor repositories and custom discovery files are outside the official build inputs.

```text
python tools/php_compiler.py --upstream .upstream --output artifacts/php-analysis.json
```

This is an intermediate analysis report, not a publishable catalogue. It records candidate exact mappings, symbolic parameterised/conditional rules and omissions. Production builds use the same compiler, preserving supported rules in schema 2. Routes come from OS/group/RFC1628 metadata, shared includes, declared OS class inheritance and `LibreNMS\OS` traits, with no vendor filename registration. The legacy state directory is also analysed for unrouted files. Literal arrays, aliases, static loops, match defaults, switch cases and fluent Sensor/StateTranslation calls are supported within explicit syntax, step, nesting and value-size limits. Unknown calls remain symbolic; runtime labels and ambiguous tables are rejected.

LibreNMS is moving its state includes into OS classes, which declare states with `new Sensor([...])->withStates([...])`. The compiler reads the states from a literal, a `self::` constant or a same-class static method whose reachable returns all give one value. `static::` resolves only private methods, because a subclass can replace the others. An arrow function held in a variable is evaluated at each call. `LibrenmsConfig::getOsSetting()` is read from the OS detection YAML, with the source's default when only other systems set that key; any other setting stays unknown. Variables that a loop changes are unknown on later iterations and after it. So is any value passed to a call that might take it by reference; `PURE_FUNCTIONS` and `PURE_METHODS` list the calls that don't. A class's own methods replace those of a trait it uses, and traits with `as` or `insteadof` rules are reported.

A state sensor that can't be imported is always reported: one with no translations, translated on only some paths, with a runtime class or states, or built inside a closure. Only methods matching `STATE_MARKER` in `tools/php_analysis.py` are analysed, so unrelated changes to an OS class don't need review. The source inventory uses the same marker. If LibreNMS adds another way to declare states, extend the marker and the analyser together.

Do not flatten conditional rules into unconditional v1 mappings. Production output contains compatible v1 files and contextual files under `v2/`. Missing official definitions remain unresolved; the compiler does not invent meanings from device names or numeric values.

## Coverage review

`sources/coverage-baseline.json` fingerprints the active catalogue's selectors, labels and severity and records reviewed source omission reasons. Normal builds reject lost/changed mappings and newly unsupported source patterns. A supported new module can therefore publish automatically; a new language/runtime dependency needs a reusable importer extension or an explicit reviewed baseline change.

For investigation, add `--review-coverage` to a build. This writes diagnostics even when the gate needs review. Its output is marked `review-required` and the publisher refuses it. Inspect each source reason and semantic difference before editing the baseline; never update it blindly just to make CI pass. Preserve the prior active catalogue's fingerprints until a deliberate label/severity change is reviewed. The baseline contains public data fingerprints only, not customer readings.

### When a LibreNMS release fails the gate

1. Check out the release's commit into a separate directory, and make a temporary copy of this repository. Set the new revision and release in the copy's `sources/librenms.json`, leave its coverage baseline unchanged, and build there with `--review-coverage`.
2. Compare the build with the last release's as well as the baseline. The gate protects only the baseline's definitions, so others can disappear without failing it. For each lost definition, find where upstream now declares it. A deleted include has usually moved to `LibreNMS/OS/<OS>.php`, `LibreNMS/OS/Shared/`, `LibreNMS/OS/Traits/` or the OS's YAML.
3. If the mapping still exists, extend the importer for the construct, never for the vendor. Add the unmodified upstream source as a fixture and check the old fingerprints come back unchanged.
4. If it's gone, or its identity needs runtime data, it's a reviewed baseline change in its own pull request. Check that the OS still inherits the class: sharing an OS group isn't enough.
5. Build the currently pinned release too. Its baseline must pass unedited.

## Security checks

Install scanner tools separately from runtime requirements:

```text
python -m pip install -r requirements-security.txt
python tools/security_check.py
```

This audits both requirements files for known vulnerabilities, runs Bandit on `tools/` with a medium/high severity gate, and scans tracked files for potential secrets. Reports go to ignored `artifacts/security/`. CodeQL analyses Python and GitHub Actions on PRs, main pushes and weekly.

Dependabot checks pinned requirements and action SHAs weekly. Review subprocess findings in context: invoke fixed Git/GitHub CLI executables with validated argument arrays, never a shell or upstream script. Keep publication contents-write permission scoped to jobs that need it; detection/validation use read-only permissions. Do not enable workflow PR review/approval permissions. Keep credentials and customer details out of logs, fixtures and commits. See [SECURITY.md](../SECURITY.md) for private reporting.

## Publish

| Workflow | When |
| --- | --- |
| **CI** (`ci.yml`) | every pull request, and in every edge and nightly build |
| **Edge build** (`edge-build.yml`) | every commit to `main`: a tag and prerelease, `<LibreNMS release>-edge.<build>`, with the catalogue as one archive |
| **Nightly build** (`nightly-build.yml`) | 00:00 UTC (GitHub may start it late) if `main` changed since the last nightly, or by hand: the same, as `<LibreNMS release>-nightly.<build>` |
| **LibreNMS release** (`librenms-release.yml`) | daily, when LibreNMS has released; publishes and activates |
| **Release build** (`release-build.yml`) | by hand, for a catalogue-only correction |
| **CodeQL** (`codeql.yml`) | pull requests, `main` and weekly |

They share `catalogue.yml`, which tests and builds twice on each platform. Names match the other DashyNMS repositories, and `CI result` is the one check to look for before merging. Edge and nightly builds never reach the live feed, so no app uses them. Releases differ from the other repositories: they aren't started by pushing a tag, because a release's tag holds the data its build generates, and its version is LibreNMS's.

### Protection

Two rulesets, with nobody exempt:

- **`main`:** can't be force-pushed or deleted, and only takes linear history. Activation is a fast-forward, so it still works.
- **`v*` tags:** once pushed, can't be moved or deleted, because apps fetch published data from them. `-edge.N` and `-nightly.N` tags are left out. If a run pushes its tag and then fails to make the release, make the release from the tag, with the title, notes and files `tools/publish.py` gives it (`data/manifest.json` and `data/notices.txt`); don't replace the tag.

`CI result` isn't enforced, unlike in the other repositories. Activation pushes straight to `main`, and GitHub doesn't let its Actions app bypass a ruleset, so requiring the check or a pull request would block every automatic LibreNMS release. Merge only when it has passed.

### Release notes

`docs/releases/next.md` is the notes for whatever catalogue comes next, because its version is LibreNMS's to choose. Nothing else is written by hand.

- **In the pull request that makes the change:** if it alters what people see (a label, a status, coverage, a schema, how data is fetched), add or update its line under `## Breaking`, `## New`, `## Changed` or `## Fixed`: `- **What it's about:** what's different now, in plain words (#NN).` Other headings fail CI. `ci`, `test`, `docs`, `chore` and dependency updates have no line.
- Say what's true of the next catalogue as a whole: edit a line rather than adding another that undoes it. A breaking change says what readers have to do.
- **Nightly:** a copy of the notes, with a link to what changed since the last one. **Edge:** the link only.
- **A release:** the notes above the generated summary. Activating it moves them to `docs/releases/<version>.md`, and leaves in `next.md` only what was added after it was published. A release with no changes of ours has only the summary. After a manual correction, rename it in the pull request that promotes the feed. Never edit a released version's file.

The **LibreNMS release** workflow detects the latest official stable release daily at 08:23 UTC or by manual dispatch. It resolves the tag to a commit, tests and builds twice on all three platforms, then publishes the matching version. The data tag retains its exact source lock. Feed activation is automatic, refuses downgrades/conflicting manifests and uses a normal fast-forward push. If activation fails after publication, the next run retries it. Versions are never overwritten.

The manual **Release build** workflow publishes separate catalogue versions from the current pinned input. Promote its released manifest to `feeds/v1/stable.json` through a reviewed PR after checks pass.

For a catalogue-only correction to LibreNMS 26.10.2, use `26.10.2+catalogue.1` and increase the correction number for later fixes. This keeps the upstream release identity and every published tag immutable, without reserving a future LibreNMS patch version. Readers must support correction versions before promoting one. Automated detection will not replace a correction with its uncorrected base release; a newer LibreNMS release still supersedes it.

Tags contain `data/manifest.json`, `data/os/<OS>.json.gz`, `data/coverage.json`, `data/notices.txt` and corresponding schema-2 files under `data/v2/`. Only the compatible manifest and notices are release attachments. Manual corrections promote both manifests to `feeds/v1/stable.json` and `feeds/v2/stable.json` in one reviewed PR; upstream automation commits both together. Clients construct tagged raw GitHub URLs; unchanged OS content retains its hash across versions.

## Layout and standards

- `tools/`: importer, validation, release detection, publication and activation.
- `schemas/`: contracts; `examples/`: synthetic fixtures; `tests/`: regression tests.
- `sources/`: pinned input/provenance; `feeds/`: active index; `docs/`: design and development.
- `.upstream/`, `.deps/`, `artifacts/`: ignored local inputs, dependencies and output.

Follow [CONTRIBUTING.md](../CONTRIBUTING.md) and [CLAUDE.md](../CLAUDE.md): one issue per PR, squash-merge, `type(scope): lower-case user-visible result`, `Closes #NN` for completed work or `Refs #NN` for partial work first in the PR body, no issue numbers or attribution in titles. Original code/documentation is MIT; derived data retains its upstream notices under [NOTICES.md](../NOTICES.md).

## Commits, pull requests and issues

Dependabot uses `build(deps): ...` for every ecosystem. Authenticated Dependabot may use generated capitalisation and exceed 72 characters.

Use `type(scope): what changes, as the user would notice it`, with a lower-case description, no final full stop and a complete subject under about 72 characters. Types are `feat`, `fix`, `perf`, `refactor`, `docs`, `test`, `build`, `ci`, `chore` and `revert`. Scopes are `definitions`, `import`, `schema`, `updates`, `docs`, `security` and `deps`. Separate two scopes with a comma, or omit the scope when there is no single area. Add a new scope here in the same PR.

Work on a branch into `main`, with one issue per PR, then squash-merge. Issue titles describe the result the fixing PR delivers; epics end with `(epic)`. Keep issue numbers out of titles. Begin a PR body with `Closes #NN` when resolving an issue, followed by behaviour, provenance and validation. Mark breaking changes with `!` and explain consumer migration. Commits, PRs and release notes carry no AI attribution or `Co-Authored-By` lines.

## Repository standards

See [Repository standards](REPOSITORY-STANDARDS.md) for security gates, shared
policy ownership, contribution files and the procedure for updating copied helpers.
