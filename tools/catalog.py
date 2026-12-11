#!/usr/bin/env python3
"""Validate catalog metadata and build the offline-first static market."""
from __future__ import annotations

import argparse
import html
import json
from pathlib import Path
import re
import shutil
import struct
import subprocess
from urllib.parse import urlsplit

from jsonschema import Draft202012Validator

ROOT = Path(__file__).resolve().parents[1]
MAX_JSON = 128 * 1024
MAX_ENTRIES = 2000
CATEGORIES = ("productivity", "editor", "language", "debugging", "themes", "tools", "examples")
VERSION = re.compile(r"(0|[1-9][0-9]{0,5})\.(0|[1-9][0-9]{0,5})\.(0|[1-9][0-9]{0,5})", re.ASCII)
# Downloads deliberately support only stable GitHub release asset URLs in schema v1.
MULTIPLATFORM = "multiplatform-fpk-v2"
NATIVE_BUNDLE = "pluginkit-bundle-v1"
BUNDLE_FORMATS = {MULTIPLATFORM, NATIVE_BUNDLE}
HOST_TARGETS = {"windows-x86_64-msvc", "android-arm64-v8a", "android-x86_64"}
TARGET_MODULES = {
    "windows-x86_64-msvc": "plugin.dll",
    "android-arm64-v8a": "plugin.so",
    "android-x86_64": "plugin.so",
    "macos-arm64": "plugin.dylib",
    "macos-x86_64": "plugin.dylib",
    "linux-x86_64-gnu": "plugin.so",
    "linux-aarch64-gnu": "plugin.so",
}
ASSET_URL = re.compile(r"https://github\.com/([A-Za-z0-9][A-Za-z0-9-]{0,38})/([A-Za-z0-9_][A-Za-z0-9_.-]{0,99})/releases/download/([A-Za-z0-9][A-Za-z0-9._-]{0,99})/([A-Za-z0-9][A-Za-z0-9._-]{0,159}\.(?:fpk|hpk))", re.ASCII)


class CatalogError(ValueError):
    pass


def require(condition, message):
    if not condition:
        raise CatalogError(message)


def _object(pairs):
    result = {}
    for key, value in pairs:
        require(key not in result, f"duplicate JSON key: {key}")
        result[key] = value
    return result


def parse_json(data: bytes, label="JSON", limit=MAX_JSON):
    require(len(data) <= limit, f"{label}: exceeds {limit} byte limit")
    # Bound nesting before handing input to the JSON parser. Strings are ignored.
    depth, quoted, escaped = 0, False, False
    for byte in data:
        if quoted:
            if escaped:
                escaped = False
            elif byte == 92:
                escaped = True
            elif byte == 34:
                quoted = False
        elif byte == 34:
            quoted = True
        elif byte in (91, 123):
            depth += 1
            require(depth <= 24, f"{label}: JSON nesting exceeds 24")
        elif byte in (93, 125):
            depth -= 1
    try:
        return json.loads(data.decode("utf-8"), object_pairs_hook=_object,
                          parse_constant=lambda value: (_ for _ in ()).throw(CatalogError(f"invalid JSON constant: {value}")))
    except (UnicodeError, json.JSONDecodeError, RecursionError) as error:
        raise CatalogError(f"{label}: invalid UTF-8 JSON: {error}") from error


def read_json(path, limit=MAX_JSON):
    require(not path.is_symlink() and path.is_file(), f"{path}: expected regular file")
    with path.open("rb") as source:
        return parse_json(source.read(limit + 1), str(path), limit)


def numeric_version(value):
    require(isinstance(value, str) and VERSION.fullmatch(value), f"invalid numeric version: {value!r}")
    return tuple(map(int, value.split(".")))


def validate_url(value):
    require(not any(ord(c) <= 32 or ord(c) == 127 for c in value), "URL contains control characters or whitespace")
    try:
        parts = urlsplit(value)
        require(parts.scheme == "https" and parts.hostname and not parts.username and not parts.password
                and parts.port in (None, 443) and not parts.fragment and "\\" not in value,
                f"expected absolute HTTPS URL without credentials/fragment: {value}")
        labels = parts.hostname.split(".")
        require(len(parts.hostname) <= 253 and len(labels) >= 2
                and all(re.fullmatch(r"[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?", label) for label in labels),
                f"invalid URL hostname: {value}")
    except ValueError as error:
        raise CatalogError(f"invalid URL: {value}") from error
    return parts._replace(netloc=parts.hostname.lower(), scheme="https").geturl()


def validate_icon(root, relative):
    path = root / relative
    require(not path.is_symlink() and path.is_file() and path.resolve().is_relative_to(root.resolve()),
            f"missing or unsafe icon: {relative}")
    require(path.stat().st_size <= 256 * 1024, f"icon exceeds 256 KiB: {relative}")
    data = path.read_bytes()
    require(len(data) >= 33 and data[:8] == b"\x89PNG\r\n\x1a\n" and data[12:16] == b"IHDR"
            and struct.unpack(">I", data[8:12])[0] == 13, f"icon must be a PNG: {relative}")
    width, height = struct.unpack(">II", data[16:24])
    require(1 <= width <= 512 and 1 <= height <= 512, f"icon dimensions must be 1..512: {relative}")


def validate_strings(value):
    if isinstance(value, str):
        require(all(ord(char) >= 32 and ord(char) != 127 and not 0xD800 <= ord(char) <= 0xDFFF for char in value),
                "metadata text contains controls or unpaired Unicode surrogates")
    elif isinstance(value, dict):
        for key, item in value.items():
            validate_strings(key)
            validate_strings(item)
    elif isinstance(value, list):
        for item in value:
            validate_strings(item)


def load_catalog(root=ROOT):
    root = Path(root)
    schema = read_json(root / "schema/catalog-entry.schema.json")
    Draft202012Validator.check_schema(schema)
    validator = Draft202012Validator(schema)
    directory = root / "catalog"
    require(directory.is_dir() and not directory.is_symlink(), "catalog directory is missing or unsafe")
    paths = sorted(directory.iterdir())
    require(0 < len(paths) <= MAX_ENTRIES, f"catalog must contain 1..{MAX_ENTRIES} files")
    entries, ids, urls, digests = [], set(), set(), set()
    for path in paths:
        require(path.suffix == ".json", f"unexpected catalog entry: {path.name}")
        entry = read_json(path)
        validate_strings(entry)
        errors = sorted(validator.iter_errors(entry), key=lambda error: str(list(error.absolute_path)))
        if errors:
            error = errors[0]
            raise CatalogError(f"{path.name}:{'/'.join(map(str, error.absolute_path))}: {error.message}")
        require(path.name == entry["id"] + ".json", f"filename must match plugin id: {path.name}")
        require(entry["id"] not in ids, f"duplicate plugin id: {entry['id']}")
        ids.add(entry["id"])
        for field in (entry["name"], entry["description"], entry["author"]["name"]):
            require(field == field.strip() and field.strip(), f"{path.name}: text must not be blank or padded")
        validate_url(entry["url"])
        validate_url(entry["author"]["url"])
        validate_icon(root, entry["icon"])
        versions = set()
        for release in entry["releases"]:
            version = release["version"]
            require(version not in versions, f"{entry['id']}: duplicate version {version}")
            versions.add(version)
            if release.get("format") == NATIVE_BUNDLE:
                require(numeric_version(release["compatibility"]["min"]) >= (0, 2, 0),
                        "native bundles require FreeIDE 0.2.0 or later")
            else:
                require(numeric_version(release["compatibility"]["max"]) < (0, 2, 0),
                        "historical FPK formats are unsupported by FreeIDE 0.2.0 and later")
            validate_url(release["release_url"])
            compat = release["compatibility"]
            require(numeric_version(compat["min"]) <= numeric_version(compat["max"]), "compatibility min exceeds max")
            dependencies = set()
            for dependency in release["dependencies"]:
                require(dependency["id"] != entry["id"], "a plugin cannot depend on itself")
                require(dependency["id"] not in dependencies, "duplicate dependency id")
                dependencies.add(dependency["id"])
                require(numeric_version(dependency["min"]) <= numeric_version(dependency["max"]), "dependency min exceeds max")
            unified = release.get("format") in BUNDLE_FORMATS
            targets, release_urls, release_digests = set(), set(), set()
            package = release["artifacts"][0]
            for artifact in release["artifacts"]:
                if release.get("format") == NATIVE_BUNDLE:
                    require(artifact["target"] in HOST_TARGETS, "native catalog target has no supported FreeIDE host")
                config = (artifact["target"], artifact["cpp_abi"]) if unified else artifact["target"]
                require(config not in targets, "duplicate artifact target/ABI in release")
                targets.add(config)
                if unified:
                    require(all(artifact[key] == package[key] for key in ("url", "sha256", "size")),
                            "multiplatform release must describe one identical package")
                url = validate_url(artifact["url"])
                match = ASSET_URL.fullmatch(url)
                require(match and all(part not in (".", "..") for part in match.groups()),
                        "artifact URL must be a direct github.com owner/repo/releases/download/tag/file.fpk or file.hpk URL")
                require(match.group(4).endswith(".hpk" if release.get("format") == NATIVE_BUNDLE else ".fpk"),
                        "native bundles require .hpk assets; historical formats require .fpk")
                require(url not in urls and (unified or url not in release_urls), f"duplicate artifact URL: {url}")
                require(artifact["sha256"] not in digests and (unified or artifact["sha256"] not in release_digests),
                        f"duplicate artifact SHA256: {artifact['sha256']}")
                release_urls.add(url)
                release_digests.add(artifact["sha256"])
            if release.get("format") == NATIVE_BUNDLE:
                require(len({a["target"] for a in release["artifacts"]}) == len(release["artifacts"]),
                        "native bundles have exactly one payload per target")
            urls.update(release_urls)
            digests.update(release_digests)
            release["artifacts"].sort(key=lambda item: (item["target"], item["cpp_abi"]))
        entry["releases"].sort(key=lambda item: numeric_version(item["version"]), reverse=True)
        entries.append(entry)
    return sorted(entries, key=lambda item: item["id"])


def compare_history(entries, previous):
    current = {entry["id"]: entry for entry in entries}
    published = {(entry["id"], release["version"]) for entry in previous for release in entry["releases"]}
    for entry in entries:
        for release in entry["releases"]:
            if (entry["id"], release["version"]) not in published:
                require(release.get("format") == NATIVE_BUNDLE,
                        "new catalog releases must use pluginkit-bundle-v1; historical FPK entries are read-only")
    for old in previous:
        require(isinstance(old, dict) and isinstance(old.get("id"), str)
                and isinstance(old.get("releases"), list), "invalid baseline catalog entry")
        require(old["id"] in current, f"cannot remove previously cataloged plugin: {old['id']}")
        versions = {release["version"]: release for release in current[old["id"]]["releases"]}
        for release in old["releases"]:
            require(release.get("version") in versions,
                    f"cannot remove published release: {old['id']} {release.get('version')}")
            # Freeze all release facts, including ranges/dependencies. Correcting a bad
            # publication requires an explicit policy change, never silent byte drift.
            expected = dict(release, artifacts=sorted(release["artifacts"], key=lambda a: (a["target"], a["cpp_abi"])))
            require(versions[release["version"]] == expected,
                    f"published release is immutable: {old['id']} {release['version']}; add a new version")


def validate_history(root, entries, base_ref):
    require(re.fullmatch(r"[0-9a-f]{40}", base_ref), "base-ref must be a full lowercase Git commit SHA")
    def git(*arguments):
        result = subprocess.run(["git", "-C", str(root), *arguments], capture_output=True, timeout=30, check=False)
        require(result.returncode == 0, f"cannot read baseline Git commit: {result.stderr.decode('utf-8', errors='replace')[:300]}")
        return result.stdout
    paths = git("ls-tree", "--name-only", "-r", base_ref, "--", "catalog/").decode("utf-8").splitlines()
    require(len(paths) <= MAX_ENTRIES, "baseline catalog entry count exceeds limit")
    previous = []
    for path in paths:
        require(re.fullmatch(r"catalog/[a-z0-9][a-z0-9._-]{0,127}\.json", path), "unsafe baseline catalog filename")
        # Inspect object size before reading, so prior metadata is bounded too.
        size = int(git("cat-file", "-s", f"{base_ref}:{path}"))
        require(size <= MAX_JSON, "baseline metadata exceeds size limit")
        previous.append(parse_json(git("show", f"{base_ref}:{path}"), path))
    compare_history(entries, previous)


def make_index(entries):
    return {
        "schema_version": 1,
        "runtime_support": {
            "installation": "local-fpk",
            "catalog_integration": False,
            "host_version_ranges_enforced": False,
            "dependencies_resolved": False,
            "execution": "in-process-native",
        },
        "plugins": entries,
    }


def escape(value):
    return html.escape(str(value), quote=True)


def link(url, label, **attrs):
    extra = "".join(f' {escape(key)}="{escape(value)}"' for key, value in attrs.items())
    return f'<a href="{escape(url)}"{extra}>{escape(label)}</a>'


def render_card(entry):
    latest = entry["releases"][0]
    releases = []
    for release in entry["releases"]:
        compatibility = release["compatibility"]
        downloads = []
        for artifact in release["artifacts"]:
            downloads.append(f'''<li>{link(artifact['url'], 'Download ' + artifact['target'], **{'class': 'download'})}
<small>{artifact['size']:,} bytes · ABI <code>{escape(artifact['cpp_abi'])}</code></small>
<small>SHA256 <code class="hash">{artifact['sha256']}</code></small></li>''')
        if release.get("format") == MULTIPLATFORM:
            package = release["artifacts"][0]
            configs = "".join(f'<li>{escape(a["target"])} · ABI <code>{escape(a["cpp_abi"])}</code></li>'
                              for a in release["artifacts"])
            downloads = [f'''<li>{link(package['url'], 'Download multiplatform FPK', **{'class': 'download'})}
<small>{package['size']:,} bytes · schema 2</small>
<small>SHA256 <code class="hash">{package['sha256']}</code></small>
<p>Historical experimental schema 2 format; FreeIDE 0.1.0 cannot install this format, and FreeIDE 0.2.0 and later require PluginKit native bundles. Listed targets describe packaging configurations, not enabled host platforms.</p><ul>{configs}</ul></li>''']
        if release.get("format") == NATIVE_BUNDLE:
            package = release["artifacts"][0]
            configs = "".join(f'<li>{escape(a["target"])} · ABI <code>{escape(a["cpp_abi"])}</code></li>' for a in release["artifacts"])
            downloads = [f'<li>{link(package["url"], "Download PluginKit native bundle", **{"class": "download"})}<small>{package["size"]:,} bytes · pluginkit-bundle-v1</small><small>SHA256 <code class="hash">{package["sha256"]}</code></small><ul>{configs}</ul></li>']
        else:
            downloads.insert(0, "<li><strong>Historical FPK format; unsupported by FreeIDE 0.2.0 and later.</strong></li>")
        dependencies = ", ".join(f"{item['id']} {item['min']}–{item['max']}" for item in release["dependencies"]) or "None declared"
        releases.append(f'''<details {'open' if release is latest else ''}><summary>Version {escape(release['version'])}</summary>
<p>Declared FreeIDE range: {compatibility['min']}–{compatibility['max']} (inclusive).</p>
<p>Dependencies: {escape(dependencies)}. These declarations are not enforced or installed by FreeIDE.</p>
<p>{link(release['release_url'], 'Release notes')}</p><ul class="downloads">{''.join(downloads)}</ul></details>''')
    search = " ".join([entry["id"], entry["name"], entry["description"], entry["author"]["name"], entry["category"]])
    targets = " ".join(sorted({a["target"] for r in entry["releases"] for a in r["artifacts"]}))
    return f'''<article class="plugin" data-search="{escape(search.lower())}" data-category="{entry['category']}" data-targets="{targets}">
<div class="plugin-heading"><img src="{escape(entry['icon'])}" width="56" height="56" alt="" loading="lazy">
<div><h2>{escape(entry['name'])}</h2><span class="badge">{entry['category']}</span> <span class="version">v{latest['version']}</span></div></div>
<p>{escape(entry['description'])}</p><p class="identity"><code>{escape(entry['id'])}</code></p>
<p>By {link(entry['author']['url'], entry['author']['name'])} · {escape(', '.join(entry['licenses']))}</p>
<p>{link(entry['url'], 'Source & documentation')}</p>{''.join(releases)}</article>'''


def render_page(entries):
    cards = "\n".join(render_card(entry) for entry in entries)
    categories = "".join(f'<option value="{item}">{item.title()}</option>' for item in CATEGORIES)
    targets = "".join(f'<option value="{target}">{target}</option>' for target in sorted(TARGET_MODULES))
    return f'''<!doctype html>
<html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<meta name="description" content="Discover native FreeIDE plugins. Browse releases, compatibility declarations, and verified package hashes.">
<meta http-equiv="Content-Security-Policy" content="default-src 'none'; script-src 'self'; style-src 'self'; img-src 'self'; base-uri 'none'; form-action 'none'; connect-src 'none'; object-src 'none'">
<title>FreeIDE Plugin Market</title><link rel="icon" href="icons/side-panel.png" type="image/png"><link rel="stylesheet" href="style.css"><script src="app.js" defer></script></head>
<body><header><nav aria-label="Main navigation"><a class="brand" href="https://free-ide.github.io/FreeIDE-Website/">FreeIDE</a>
<div><a href="https://free-ide.github.io/FreeIDE-Website/">Home</a><a href="https://github.com/Free-IDE/Plugin-Example">Documentation</a><a href="./" aria-current="page">Plugins</a><a href="https://github.com/Free-IDE/FreeIDE">GitHub</a></div></nav></header>
<main><section class="hero"><p class="eyebrow">NATIVE EXTENSIONS · COMMUNITY CATALOG</p><h1>Make FreeIDE your own.</h1>
<p class="lead">Discover plugins built with the FreeIDE SDK. Choose your platform, check the ABI, and install a local package.</p>
<div class="hero-links"><a href="https://github.com/Free-IDE/Plugin-Example">Build a plugin ↗</a><a href="https://github.com/Free-IDE/FreeIDE-Plugins/blob/main/CONTRIBUTING.md">Submit a plugin ↗</a><a href="plugin-index.json">JSON index ↗</a></div></section>
<aside class="notice" aria-label="Installation and compatibility"><strong>Install a local .hpk</strong><p>Download the matching platform asset, compare its SHA256, then open FreeIDE → Settings → Plugins → Install plugin. FreeIDE 0.2.0 and later accept PluginKit native bundles only and check target, C++ ABI, and shared runtime identity. Older FPK entries below are historical downloads.</p><p>Version ranges and dependencies here are author declarations. The host does not enforce these ranges, resolve dependencies, or consume this catalog. Native plugins run inside the host process with its permissions. Catalog inclusion and matching hashes do not certify plugin safety or functionality.</p></aside>
<section aria-label="Browse plugins"><div class="filters"><label>Search plugins<input id="search" type="search" placeholder="Name, author, description, or ID" maxlength="200"></label>
<label>Category<select id="category"><option value="">All categories</option>{categories}</select></label>
<label>Platform configuration<select id="target"><option value="">All platforms</option>{targets}</select></label></div>
<p id="result-count" role="status" aria-live="polite">{len(entries)} plugin{'s' if len(entries) != 1 else ''}</p>
<noscript><p>All plugins are shown below. Search and filters require JavaScript; downloads work without it.</p></noscript>
<p id="empty" hidden>No plugins match your search. Try another name or filter.</p><div class="grid">{cards}</div></section>
</main><footer><p>FreeIDE · An open community catalog. Packages are hosted by their authors.</p><a href="https://github.com/Free-IDE/FreeIDE-Plugins">Catalog source</a><a href="https://github.com/Free-IDE">Organization</a></footer></body></html>'''


def build(root=ROOT, output=None):
    root = Path(root)
    entries = load_catalog(root)
    output = Path(output or root / "dist")
    require(not output.is_symlink() and output.resolve() != root.resolve()
            and not root.resolve().is_relative_to(output.resolve()), "unsafe output directory")
    output.mkdir(parents=True, exist_ok=True)
    (output / "icons").mkdir(exist_ok=True)
    (output / "schema").mkdir(exist_ok=True)
    for entry in entries:
        shutil.copyfile(root / entry["icon"], output / entry["icon"])
    for name in ("app.js", "style.css"):
        shutil.copyfile(root / "web" / name, output / name)
    shutil.copyfile(root / "schema/catalog-entry.schema.json", output / "schema/catalog-entry.schema.json")
    (output / "plugin-index.json").write_text(json.dumps(make_index(entries), ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    (output / "index.html").write_text(render_page(entries) + "\n", encoding="utf-8")
    (output / ".nojekyll").write_text("", encoding="utf-8")
    return entries


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("command", choices=("validate", "build"))
    parser.add_argument("--root", type=Path, default=ROOT)
    parser.add_argument("--output", type=Path)
    parser.add_argument("--base-ref", help="full Git SHA whose existing releases must remain immutable")
    args = parser.parse_args()
    try:
        entries = build(args.root, args.output) if args.command == "build" else load_catalog(args.root)
        if args.base_ref:
            validate_history(args.root, entries, args.base_ref)
        print(f"{args.command}: {len(entries)} plugin(s), {sum(len(e['releases']) for e in entries)} release(s)")
    except (CatalogError, OSError, ValueError) as error:
        parser.exit(1, f"catalog: {error}\n")


if __name__ == "__main__":
    main()
