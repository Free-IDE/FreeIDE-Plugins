# Add or update a plugin

Publish your source and native `.hpk` assets in your own public GitHub repository first, then submit metadata here by pull request. The catalog hosts metadata and icons, not native binaries. Read the [runtime limitations](README.md#what-the-current-host-supports) before making compatibility claims.

1. Build with the FreeIDE SDK matching the host’s target, configuration, C++ ABI, HuxerUI/shared runtime, and Android NDK/STL where applicable. Use the SDK’s upstream `hpk pack` / `hpk bundle` pipeline. New releases must be `pluginkit-bundle-v1` bundles; custom legacy FPK writers are unsupported. Test installation, activation, contributed UI, disable/remove, and updates in the actual host; document failures and untested items.
2. Publish immutable versioned `.hpk` release assets. Record their exact byte sizes and SHA256 values from the final bytes. Avoid mutable `latest` download URLs. Do not silently replace bytes at an existing catalog URL; use a new version and release URL.
3. Add `catalog/<runtime-id>.json`. Copy the included entry as a structural starting point, then replace every identity, URL, hash, ABI, and compatibility declaration with your own facts. Keep old release records when adding a version.
4. Add an owned/permitted PNG icon under `icons/`. Maximum 256 KiB, dimensions 1–512 each; SVG/remote icons are unsupported. The website loads no remote images. Describe third-party icon attribution in the PR if applicable.
5. Run all [local checks](README.md#local-checks). Run the local-file package verifier with `--hpk-tool /path/to/official/hpk` for native bundles and include its output. Submit a metadata PR, explain what changed, and provide actual host test results.

## Metadata fields

| Field | Meaning |
| --- | --- |
| `schema_version` | Catalog schema, currently `1`; unrelated to runtime schema evolution. |
| `id` | Exact package `plugin.json` id; lowercase ASCII letters/digits plus `.`, `_`, `-`; first character is alphanumeric; 128 characters maximum. Filename must be `<id>.json`. |
| `name` | Human display name, up to 128 characters. The current runtime has no package name field. |
| `description` | Single-line plain text, 1–1000 characters; no markup required. |
| `author` | `name` and public HTTPS `url` for the responsible author/team. |
| `category` | `productivity`, `editor`, `language`, `debugging`, `themes`, `tools`, or `examples`. |
| `url` | Public HTTPS source/documentation URL. |
| `icon` | Repository-local `icons/<filename>.png`. |
| `licenses` | One or more supported SPDX license identifiers. No free-form expressions; propose schema additions for other licenses. |
| `releases[].version` | Exact runtime version and numeric `MAJOR.MINOR.PATCH`; see the restricted version rules below. |
| `releases[].release_url` | Human-facing HTTPS release page. |
| `releases[].compatibility` | Inclusive `min`/`max` FreeIDE versions, declared by the author. Not enforced by the host. Prefer an exact known SDK/host version until broader support is tested. |
| `releases[].dependencies` | Required plugin declarations with `id`, inclusive `min`, `max`; use `[]` for none. No automatic resolving, installation, or runtime enforcement. |
| `releases[].format` | Required for new native releases: `pluginkit-bundle-v1`. Historical formats remain read-only records and cannot claim FreeIDE 0.2.0+ compatibility. |
| `releases[].artifacts` | One descriptor per native bundle target, with its payload’s exact `cpp_abi`; all descriptors share the final `.hpk` release `url`, lowercase 64-digit `sha256`, and compressed byte `size`. Windows x64 and Android arm64/x64 are supported hosts. |

All objects reject unknown properties. JSON duplicate keys, padded/blank text, duplicate versions, artifact targets, dependency IDs, self dependencies, duplicate artifact URLs/SHA256 across the whole catalog, unsafe icons, invalid ranges, and malformed URLs fail validation. Each metadata file is capped at 128 KiB, JSON nesting at 24, catalog entries at 2000, releases per plugin at 64, dependencies per release at 32, and artifact compressed size at 128 MiB.

Version strings are exactly three integers, each 0–999999, without leading zeroes. `1.10.0` sorts after `1.9.9`. No prerelease/build suffixes, `v` prefixes, `^`, `~`, inequalities, wildcard ranges, or semver expressions are accepted in schema v1. Both range endpoints are required. These rules avoid pretending that a small custom parser implements all of semver.

A dependency can name a plugin outside this catalog. Validation checks declaration structure/ranges only: it does not prove the dependency exists, select a satisfying release, detect dependency cycles, or promise installability. The website exposes these declarations with their unenforced status.

Artifact URLs are currently limited to `https://github.com/<owner>/<repo>/releases/download/<tag>/<file>.hpk` for native releases (`.fpk` is historical only), with simple ASCII path segments. Other release hosts, platforms, license identifiers, or version syntax require a reviewed schema change. General author/source/release-page links must be absolute HTTPS without credentials, fragments, or nonstandard ports.

## What reviewers verify

Review source ownership, license/icon rights, useful descriptions/categories, exact manifest identity/target/ABI, and release provenance. SHA256 checks byte identity; neither inclusion nor the verifier certifies native plugin behavior or safety. Never execute contributor-supplied binaries in catalog CI. Use the manual download verifier only after metadata review on `main`; normal PR CI uses the inert tiny fixture and does not fetch plugin packages.

The generated static site escapes all contributor text, uses local CSS/JS/images, has a restrictive content security policy, and includes direct download links. Do not add install deep links or an “installed/compatible” claim unless a future host API actually supports it and this contract is updated with evidence.

CI also compares existing releases against the PR base commit (or prior `main` commit on pushes). Existing plugin IDs, release versions, and all release facts are immutable: changing a hash, URL, byte count, ABI, compatibility range, or dependency on an already recorded version fails. Add a new release version. If a serious historical correction/removal is necessary, propose an explicit policy change for maintainer review instead of silently rewriting it.

Generated output is not committed. CI builds `dist/` and attaches a preview artifact. Maintainers may publish through the manual Pages workflow after reviewing the validated result; submitting a PR does not deploy the market.
