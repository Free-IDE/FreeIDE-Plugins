# FreeIDE Plugin Market

A standalone, pull-request maintained catalog of native [FreeIDE](https://github.com/Free-IDE/FreeIDE) plugins. It generates a searchable static website and `plugin-index.json` from reviewed metadata. Plugin binaries stay in their authors’ GitHub Releases.

[FreeIDE website](https://free-ide.github.io/FreeIDE-Website/) · [Plugin SDK & example](https://github.com/Free-IDE/Plugin-Example) · [Catalog source](https://github.com/Free-IDE/FreeIDE-Plugins)

The intended Pages URL is **https://free-ide.github.io/FreeIDE-Plugins/**. Creating this repository does not publish it. Pages deployment is manual, requires the repository’s Pages source to be set to GitHub Actions, and is restricted to `main`.

## What the current host supports

FreeIDE installs a **local `.hpk` file** through **Settings → Plugins → Install plugin**. Download the asset for your platform, verify its SHA256, then choose it in FreeIDE. The current host checks target, C++ ABI, and shared runtime identity. Native plugins run in the FreeIDE process with its permissions.

**FreeIDE 0.2.0 and later accept upstream PluginKit native bundles only**, identified here by explicit `format: "pluginkit-bundle-v1"`. The `.hpk` bundle contains `bundle.json` and independent directory-package payloads under `targets/<target>/`. Each payload has its own schema 1 `plugin.json`, module, and optional resources. There is no legacy runtime compatibility. Windows and Android are the supported hosts; Linux/macOS packaging identities do not enable those hosts.

Published FreeIDE 0.1.0 assets and their catalog facts remain immutable historical records. Catalog tooling can read historical schema 1 and experimental `multiplatform-fpk-v2` entries for display and historical byte inspection; these formats cannot declare compatibility with 0.2.0 or later. No historical assets are converted or relabeled.

The host does **not** consume this index, enforce FreeIDE min/max versions, resolve plugin dependencies, or provide one-click market installation. Compatibility ranges and dependencies in this catalog are author declarations for people and future clients. They do not add fields to the runtime manifest or promise compatibility. A matching SHA256 proves byte identity, not publisher trust or plugin safety. Package inspection does not prove activation or UI functionality.

## Local checks

Requires Python 3.12+ and Node.js 22+. Install Python dependencies once; validation, generation, and the normal test suite then run offline.

```sh
python3 -m venv .venv
. .venv/bin/activate
python -m pip install -r requirements.txt
python -m tools.catalog validate
python -m unittest discover -s tests -v
node tests/test_search.cjs
python -m tools.catalog build
python -m http.server 8000 --directory dist
```

Open http://localhost:8000. The generated HTML contains all cards and download links, so browsing works without JavaScript. Search, category, and platform filters use a small local script. There are no external fonts, analytics, API requests, or build-time network requests. `dist/` is generated and ignored by git; `dist/plugin-index.json` is the machine-readable output. Generation is deterministic and emits no changing timestamp.

Normal tests use inert historical `tests/fixtures/tiny.fpk` and official-hpk-created `tests/fixtures/native.hpk` containing text in place of native modules. They never download or execute plugin code. Tests cover schema rejection, duplicates, bounded JSON parsing, numeric version ordering, escaping, deterministic output, local links, actual search behavior, archive traversal/symlinks, checksums, CRC/decompression corruption, and runtime manifest mismatches.

## Verify published package bytes separately

Optional package verification reads the ZIP directory and member streams without extracting files or loading modules. It compares size/SHA256 and runtime id, version, target, ABI, in-process mode, and supported extension declarations. It bounds downloads, archive entries, expansion, manifest size, and paths. Native inspection reads the upstream bundle index, compares every target manifest and ABI against catalog descriptors, and verifies each target digest using upstream’s sorted UTF-8 relative path + NUL + lowercase file-SHA256 formula. It never extracts files. Native CLI verification additionally requires an explicit official `hpk` executable; `hpk bundle` validates and rebundles in a private temporary directory using upstream extraction and approval checks. No native plugin is loaded. This is a catalog preflight, not a host activation test.

Use already downloaded files, named exactly like their release assets:

```sh
python -m tools.verify_packages --local-dir /path/to/downloads
```

Or explicitly opt into HTTPS downloads from GitHub Releases:

```sh
python -m tools.verify_packages --download
python -m tools.verify_packages --download --plugin freeide.example.side-panel
# Native releases require the official upstream tool:
python -m tools.verify_packages --local-dir /path/to/downloads --hpk-tool /path/to/hpk
# Select a release explicitly when checking a plugin with historical records:
python -m tools.verify_packages --local-dir /path/to/downloads --plugin your.plugin --version 0.2.0 --hpk-tool /path/to/hpk
```

The downloader permits only direct `github.com/owner/repo/releases/download/tag/file.fpk` historical URLs or `tag/file.hpk` native URLs and redirects to GitHub’s release asset host. It bypasses environment proxy settings, uses no credentials, caps each package at 128 MiB, applies connection/read and overall download deadlines, and checks declared byte counts. Routine PR CI does not run it. The manual verification workflow is restricted to `main` and has read-only contents permission.

## Catalog contract

Each `catalog/<id>.json` follows [the catalog schema](schema/catalog-entry.schema.json), which is **separate from package `plugin.json`**. See [CONTRIBUTING.md](CONTRIBUTING.md) for metadata and review instructions.

Schema v1 deliberately supports a narrow version language: exactly three dot-separated nonnegative integers, each 0–999999, without leading zeroes. For example, `0.1.0` and `1.10.3` are valid; `v1.0.0`, prereleases, build suffixes, wildcards, and semver operators are not. Comparisons use integer tuples; there is no homemade semver range parser. Ranges use inclusive `min` and `max`. Expanding this language requires a schema revision and a maintained version library.

Catalog entries and the index remain schema v1. New releases use explicit `format: "pluginkit-bundle-v1"`: one native bundle described by 1–3 target descriptors with identical URL/hash/size and distinct targets. Supported catalog targets are `windows-x86_64-msvc`, `android-arm64-v8a`, and `android-x86_64`; each payload’s own `cpp_abi` must match. The page renders one download button. Add a new entry only after the real release URL, final SHA256, and byte size exist. Baseline history validation rejects new releases in historical formats while preserving existing records. Historical format descriptions follow. A release without `format` retains legacy behavior: one separate schema 1 FPK per target, accepting the two published targets `windows-x86_64-msvc` and `android-arm64-v8a`. An explicit release `format: "multiplatform-fpk-v2"` instead describes one schema 2 FPK through 1–64 artifact configurations. Each descriptor retains `target`, `cpp_abi`, `url`, `sha256`, and `size`; all descriptors must share identical URL/hash/size and have distinct `(target, cpp_abi)` pairs. There is no separate `package` object. The page renders one download button and lists the configurations; the index preserves the explicit format and configuration descriptors.

Schema 2 packaging additionally recognizes `android-x86_64`, `macos-arm64`, `macos-x86_64`, `linux-x86_64-gnu`, and `linux-aarch64-gnu`. These are packaging identities, not promises of available host builds. ABI identities are supplied by each SDK and must match the artifact manifest exactly. The controlled category and SPDX identifier lists are intentionally small; propose additions with evidence rather than inventing values or expressions. Dependencies may reference plugins outside the catalog; validation checks declaration shape and duplicate/self references but deliberately does not resolve a graph, infer install order, or assert availability.

`plugin-index.json` has top-level `schema_version`, explicit `runtime_support` capability flags, and a sorted `plugins` array preserving catalog metadata. Releases are sorted by descending numeric version and artifacts by target then ABI. Artifact URLs and SHA256 values must be globally unique except for identical package descriptors within a single explicitly marked schema 2 release. Reuse across versions or plugins is rejected. Plugin IDs and release versions must also be unique in their scopes. Unknown fields and duplicate JSON keys are rejected.

## Included native preview

[Vim 0.2.0 preview](https://github.com/Free-IDE/Plugin-Vim/releases/tag/v0.2.0-preview.1) is a published prerelease for Windows x64, using `pluginkit-bundle-v1` and the exact FreeIDE 0.2.0 declared range. Its `vim-0.2.0-windows-x86_64.hpk` asset is 91,473 bytes, SHA256 `3ce134b4bdcda3522806c8b636e43673a7eb25931c10c09e6b20f24ca996d052`. The public release API digest, downloaded bytes, read-only bundle inspection, and official `hpk bundle` preflight agree. This verifies package metadata and integrity; it does not certify host UI behavior. The Vim PNG is original catalog lettering, not imported plugin artwork.

## Included published historical example

[Side Panel Example 0.1.0](https://github.com/Free-IDE/Plugin-Example/releases/tag/v0.1.0) contributes **Left counter** and **Right counter**. Its package id is `freeide.example.side-panel`. “Side Panel Example” is the published release/catalog display name: the runtime manifest has no package display-name field. Catalog author attribution follows the owning Free-IDE organization; the source license is MIT. The local PNG is a catalog illustration, not an extracted plugin icon.

| Target | Release asset | Bytes | SHA256 |
| --- | --- | ---: | --- |
| Android arm64 | `side-panel-0.1.0-android-arm64.fpk` | 254587 | `4ae16fba836199fb2529cf2ba2a5a6a9e9cb6c364bef7dc4421b3040e587d595` |
| Windows x64 | `side-panel-0.1.0-windows-x64.fpk` | 26512 | `155a5080e6cb3979c5e2e7e90b9c0175c8555d499fbb9bd8e1fa6bbbf7b00806` |

The public release API’s digests match the local files inspected for this initial entry. Both archives passed the historical catalog verifier; no native code was executed. The SDK’s `freeide_version` is `0.1.0`, so the entry declares only the exact `0.1.0` range. This does not certify successful installation or UI operation in every host build. Build configuration, HuxerUI, NDK/STL, and shared runtime must still match.

The initial contract was checked against FreeIDE’s plugin API audit, host archive/parser code, and Lib-PluginKit pin `e33d3c2605a36565aea6474e2133b129ef48c77b`. Runtime manifests use `schema_version`, `id`, `version`, `target`, `execution_modes`, `cpp_abi`, and `extensions`; no runtime version-range or dependency enforcement is implied.

## CI and publishing

- `validate.yml`: pull requests, `main` pushes, or manual dispatch; metadata, offline tests, site generation, and a preview artifact. Read-only repository permissions; no release downloads.
- `verify-packages.yml`: manual, `main` only; optional published asset byte inspection. Read-only repository permissions.
- `pages.yml`: manual, `main` only; repeat offline checks, build, then deploy with the Pages environment. Only the deployment job has `pages: write` and `id-token: write`.

PR validation compares metadata against the base commit; `main` pushes compare against the previous commit. Previously published plugin IDs/releases cannot disappear or change their release facts, including asset URL/SHA256/size/ABI. Add a new version instead. Run this locally with `python -m tools.catalog validate --base-ref <full-40-character-sha>` when history exists. The initial empty repository has no baseline yet.

Actions are pinned to commit SHAs. No schedules, `pull_request_target`, secrets, package execution, or content-writing tokens are used. Configure Pages/environment review protection in GitHub before running publication. This local implementation does not create a remote, push, commit, or deploy.
