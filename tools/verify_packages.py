#!/usr/bin/env python3
"""Inspect plugin package bytes and manifests without loading or executing native modules."""
from __future__ import annotations

import argparse
import hashlib
from pathlib import Path
import re
import stat
import struct
import tempfile
import time
import urllib.request
from urllib.parse import urlsplit
import zipfile
import zlib

from tools.catalog import ASSET_URL, MULTIPLATFORM, NATIVE_BUNDLE, BUNDLE_FORMATS, TARGET_MODULES, CatalogError, ROOT, load_catalog, parse_json, require

ARCHIVE_LIMIT = 128 * 1024 * 1024
EXPANDED_LIMIT = 384 * 1024 * 1024
MODULES = TARGET_MODULES
LEGACY_TARGETS = {"windows-x86_64-msvc", "android-arm64-v8a"}
POINTS = {"freeide.side-panels", "freeide.file-handlers", "freeide.icon-themes", "freeide.editor-extensions", "freeide.settings-pages"}
NOTICES = {"LICENSE", "LICENSE.txt", "LICENSE-Lib-PluginKit.txt"}
IDENTITY = re.compile(r"[a-z0-9][a-z0-9._-]{0,127}", re.ASCII)


def check_path(name):
    require(name and len(name.encode("utf-8")) <= 480 and "\\" not in name
            and not any(ord(c) < 32 or ord(c) == 127 or c in ':<>"|?*' for c in name), "unsafe archive path")
    parts = name.rstrip("/").split("/")
    require(len(parts) <= 24, "archive path exceeds nesting limit")
    for part in parts:
        stem = part.split(".", 1)[0].rstrip(" ").lower()
        reserved = stem in {"con", "prn", "aux", "nul", "conin$", "conout$", "clock$"}
        reserved |= bool(re.fullmatch(r"(?:com|lpt)[0-9¹²³]", stem))
        require(part not in ("", ".", "..") and not part.endswith((" ", "."))
                and len(part.encode("utf-8")) <= 255 and not reserved, "unsafe archive path component")


def preflight_zip(path):
    # Bound the directory before ZipFile allocates its complete member table.
    with path.open("rb") as source:
        require(source.read(4) == b"PK\x03\x04", "expected an ordinary ZIP32 .fpk")
        source.seek(max(0, path.stat().st_size - 65557))
        tail = source.read(65557)
    end = tail.rfind(b"PK\x05\x06")
    require(end >= 0 and len(tail) - end >= 22, "missing ZIP end record")
    fields = struct.unpack_from("<4s4H2IH", tail, end)
    _, disk, directory_disk, disk_count, count, size, offset, comment = fields
    require(disk == directory_disk == 0 and disk_count == count and 0 < count <= 8192
            and size <= 16 * 1024 * 1024 and len(tail) - end == 22 + comment
            and offset + size == path.stat().st_size - len(tail) + end,
            "unsupported ZIP layout or directory limits")
    require(end < 20 or tail[end - 20:end - 16] != b"PK\x06\x07", "ZIP64 is unsupported")


def validate_manifest(manifest, plugin_id, version, artifacts, package_format=None, *, native=False):
    require(isinstance(manifest, dict), "plugin.json must be an object")
    artifacts = [artifacts] if isinstance(artifacts, dict) else artifacts
    unified = package_format == MULTIPLATFORM
    expected_schema = 2 if unified else 1
    require(type(manifest.get("schema_version")) is int and manifest["schema_version"] == expected_schema,
            "unsupported runtime schema or catalog format mismatch")
    for key, expected in (("id", plugin_id), ("version", version)):
        require(manifest.get(key) == expected, f"plugin.json {key} does not match catalog")
    module_paths = set()
    if unified:
        required = {"schema_version", "id", "version", "execution_modes", "extensions", "artifacts"}
        require(required <= set(manifest) <= required | {"settings"}, "schema 2 has missing or unknown root fields")
        require("settings" not in manifest or isinstance(manifest["settings"], list), "settings must be an array")
        configs = manifest["artifacts"]
        require(isinstance(configs, list) and 1 <= len(configs) <= 64, "invalid schema 2 artifacts")
        pairs = set()
        for config in configs:
            require(isinstance(config, dict) and set(config) == {"target", "cpp_abi", "module"},
                    "invalid schema 2 artifact fields")
            target, abi, module = config["target"], config["cpp_abi"], config["module"]
            require(isinstance(target, str) and target in MODULES, "unknown module target")
            require(isinstance(abi, str) and 1 <= len(abi.encode("utf-8")) <= 256
                    and all(32 <= ord(c) <= 126 for c in abi), "invalid module C++ ABI")
            require(isinstance(module, str), "invalid module path")
            check_path(module)
            parts = module.split("/")
            require(len(parts) >= 3 and parts[0] == "modules" and parts[-1] == MODULES[target],
                    "module path must be modules/<safe directories>/plugin.<target suffix>")
            require((target, abi) not in pairs, "ambiguous duplicate target/ABI")
            require(module.lower() not in {name.lower() for name in module_paths}, "duplicate or case-alias module path")
            pairs.add((target, abi))
            module_paths.add(module)
        selected = {(artifact["target"], artifact["cpp_abi"]) for artifact in artifacts}
        require(len(selected) == len(artifacts) and selected == pairs,
                "manifest configurations do not exactly match catalog")
    else:
        require(len(artifacts) == 1 and artifacts[0]["target"] in (MODULES if native else LEGACY_TARGETS), "invalid legacy configuration")
        for key in ("target", "cpp_abi"):
            require(manifest.get(key) == artifacts[0][key], f"plugin.json {key} does not match catalog")
        module_paths.add(MODULES[artifacts[0]["target"]])
    require(manifest.get("execution_modes") == ["in_process"], "catalog v1 supports in_process packages only")
    require("provides" not in manifest and "host_version" not in manifest and "dependencies" not in manifest,
            "runtime manifest contains unsupported contract/compatibility/dependency declarations")
    extensions = manifest.get("extensions")
    require(isinstance(extensions, list) and 1 <= len(extensions) <= 256, "invalid extension list")
    panel_ids = set()
    for extension in extensions:
        require(isinstance(extension, dict) and set(extension) <= {"point", "metadata"}
                and isinstance(extension.get("point"), str)
                and extension["point"] in POINTS, "unsupported extension declaration")
        metadata = extension.get("metadata", {})
        require(isinstance(metadata, dict), "extension metadata must be an object")
        if extension["point"] == "freeide.side-panels":
            panel_id, title = metadata.get("id"), metadata.get("title")
            require(isinstance(panel_id, str) and IDENTITY.fullmatch(panel_id), "invalid side panel id")
            require(panel_id not in panel_ids, "duplicate side panel id")
            panel_ids.add(panel_id)
            require(isinstance(title, str) and title.strip(" ") and len(title.encode("utf-8")) <= 128
                    and all(ord(c) >= 32 and ord(c) != 127 for c in title), "invalid side panel title")
            require(isinstance(metadata.get("side"), str) and metadata["side"] in {"left", "right"}, "invalid side panel side")
            icon = metadata.get("icon", "")
            require(isinstance(icon, str) and (not icon or IDENTITY.fullmatch(icon)), "invalid side panel icon")
        elif extension["point"] == "freeide.file-handlers":
            suffixes = metadata.get("suffixes")
            require(isinstance(suffixes, list) and 1 <= len(suffixes) <= 64
                    and all(isinstance(suffix, str) and 2 <= len(suffix) <= 64
                            and re.fullmatch(r"\.[A-Za-z0-9._-]+", suffix) for suffix in suffixes),
                    "invalid file handler suffixes")
            require(isinstance(metadata.get("icon", ""), str)
                    and metadata.get("icon", "") in {"", "text", "code", "image", "archive", "data"},
                    "invalid file handler icon")
    return module_paths


def verify_package(path, plugin_id, version, artifacts, package_format=None):
    artifacts = [artifacts] if isinstance(artifacts, dict) else artifacts
    require(artifacts, "no package configurations")
    artifact = artifacts[0]
    require(all(all(a[key] == artifact[key] for key in ("size", "sha256")) for a in artifacts),
            "package configurations disagree on bytes")
    path = Path(path)
    require(path.is_file() and not path.is_symlink(), "package must be a regular file")
    require(path.stat().st_size == artifact["size"] <= ARCHIVE_LIMIT, "package size does not match catalog or exceeds limit")
    digest = hashlib.sha256()
    with path.open("rb") as source:
        for chunk in iter(lambda: source.read(64 * 1024), b""):
            digest.update(chunk)
    require(digest.hexdigest() == artifact["sha256"], "package SHA256 does not match catalog")
    if package_format == NATIVE_BUNDLE:
        from tools.native_bundle import inspect_bundle
        try:
            inspect_bundle(path, plugin_id, version, artifacts)
        except (zipfile.BadZipFile, RuntimeError, NotImplementedError, EOFError, UnicodeError, zlib.error) as error:
            raise CatalogError(f"invalid native bundle: {error}") from error
        return
    preflight_zip(path)
    try:
        with zipfile.ZipFile(path) as archive:
            names, total, manifest = set(), 0, None
            infos = archive.infolist()
            require(0 < len(infos) <= 8192, "archive entry limit exceeded")
            modules = set()
            for info in infos:
                require(info.orig_filename == info.filename, "NUL in archive path")
                check_path(info.filename)
                normalized = info.filename.rstrip("/").lower()
                require(normalized not in names, "duplicate or case-alias archive path")
                names.add(normalized)
                mode = stat.S_IFMT(info.external_attr >> 16)
                require(mode in (0, stat.S_IFREG, stat.S_IFDIR) and not info.flag_bits & 1,
                        "symlink, special file, or encrypted archive member")
                require(info.compress_type in (zipfile.ZIP_STORED, zipfile.ZIP_DEFLATED), "unsupported ZIP compression")
                is_resource = info.filename.startswith("resources/") or info.filename == "resources/"
                parts = info.filename.rstrip("/").split("/")
                module_directory = (package_format == MULTIPLATFORM and info.is_dir() and parts[0] == "modules")
                is_module = (package_format == MULTIPLATFORM and not info.is_dir() and len(parts) >= 3
                             and parts[0] == "modules" and parts[-1] in {"plugin.dll", "plugin.so", "plugin.dylib"}
                             or package_format != MULTIPLATFORM and info.filename in {"plugin.dll", "plugin.so", "plugin.dylib"})
                require(is_resource or module_directory or not info.is_dir() and (is_module or info.filename in NOTICES | {"plugin.json"}),
                        "unexpected archive entry")
                limit = 64 * 1024 if info.filename == "plugin.json" else 64 * 1024 * 1024 if is_module else ARCHIVE_LIMIT
                require(info.file_size <= limit, "archive member exceeds size limit")
                total += info.file_size
                require(total <= EXPANDED_LIMIT, "expanded archive exceeds 384 MiB")
                if is_module:
                    require(info.file_size > 0, "native module must not be empty")
                    modules.add(info.filename)
                # Read streams only; never extract or load a module. This also checks CRCs.
                count, chunks = 0, []
                with archive.open(info) as source:
                    while chunk := source.read(64 * 1024):
                        count += len(chunk)
                        require(count <= limit and count <= info.file_size, "expanded member exceeds declared size")
                        if info.filename == "plugin.json":
                            chunks.append(chunk)
                require(count == info.file_size, "expanded member size mismatch")
                if info.filename == "plugin.json":
                    manifest = parse_json(b"".join(chunks), "plugin.json", 64 * 1024)
            expected_modules = validate_manifest(manifest, plugin_id, version, artifacts, package_format)
            require(modules == expected_modules, "missing or unlisted platform-native module")
            if package_format == MULTIPLATFORM:
                for info in infos:
                    if info.is_dir() and info.filename.startswith("modules/"):
                        require(any(module.startswith(info.filename) for module in expected_modules),
                                "unlisted module directory")
    except (zipfile.BadZipFile, RuntimeError, NotImplementedError, EOFError, UnicodeError, zlib.error) as error:
        raise CatalogError(f"invalid .fpk: {error}") from error


class SafeRedirects(urllib.request.HTTPRedirectHandler):
    max_redirections = 5
    max_repeats = 2

    def redirect_request(self, request, fp, code, msg, headers, newurl):
        parts = urlsplit(newurl)
        require(parts.scheme == "https" and parts.hostname in {"github.com", "release-assets.githubusercontent.com"}
                and not parts.username and not parts.password and parts.port in (None, 443), "download redirect leaves allowed GitHub asset hosts")
        return super().redirect_request(request, fp, code, msg, headers, newurl)


def download(artifact, destination):
    require(ASSET_URL.fullmatch(artifact["url"]), "download URL is not an allowed GitHub release asset")
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}), SafeRedirects())
    request = urllib.request.Request(artifact["url"], headers={"User-Agent": "FreeIDE-catalog-verifier/1", "Accept-Encoding": "identity"})
    deadline, size = time.monotonic() + 90, 0
    with opener.open(request, timeout=20) as response, destination.open("xb") as output:
        length = response.headers.get("Content-Length")
        if length:
            require(int(length) == artifact["size"], "download Content-Length does not match catalog")
        while chunk := response.read(64 * 1024):
            size += len(chunk)
            require(size <= artifact["size"] and size <= ARCHIVE_LIMIT, "download exceeds declared size")
            require(time.monotonic() <= deadline, "download deadline exceeded")
            output.write(chunk)
    require(size == artifact["size"], "download size mismatch")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    source = parser.add_mutually_exclusive_group(required=True)
    source.add_argument("--local-dir", type=Path, help="read published asset filenames from this directory (offline)")
    source.add_argument("--download", action="store_true", help="opt in to bounded HTTPS release downloads")
    parser.add_argument("--plugin", help="verify one catalog id")
    parser.add_argument("--version", help="verify only this published release version")
    parser.add_argument("--hpk-tool", type=Path, help="official hpk executable required for native bundle preflight")
    args = parser.parse_args()
    try:
        entries = load_catalog()
        if args.plugin:
            entries = [entry for entry in entries if entry["id"] == args.plugin]
            require(entries, f"unknown plugin id: {args.plugin}")
        count = 0
        with tempfile.TemporaryDirectory(prefix="freeide-fpk-check-") as temporary:
            for entry in entries:
                for release in entry["releases"]:
                    if args.version and release["version"] != args.version:
                        continue
                    if release.get("format") == NATIVE_BUNDLE:
                        require(args.hpk_tool is not None, "native verification requires --hpk-tool")
                    groups = ([release["artifacts"]] if release.get("format") in BUNDLE_FORMATS
                              else [[artifact] for artifact in release["artifacts"]])
                    for artifacts in groups:
                        artifact = artifacts[0]
                        filename = ASSET_URL.fullmatch(artifact["url"]).group(4)
                        path = args.local_dir / filename if args.local_dir else Path(temporary) / f"{count}{Path(filename).suffix}"
                        if args.download:
                            download(artifact, path)
                        verify_package(path, entry["id"], release["version"], artifacts, release.get("format"))
                        if release.get("format") == NATIVE_BUNDLE:
                            from tools.native_bundle import upstream_preflight
                            upstream_preflight(path, args.hpk_tool)
                        print(f"verified {entry['id']} {release['version']} ({len(artifacts)} configuration(s))")
                        count += 1
        require(count > 0, "no matching published releases")
        print(f"Verified {count} package(s); no native code was loaded or executed.")
    except (ValueError, OSError, CatalogError) as error:
        parser.exit(1, f"verify: {error}\n")


if __name__ == "__main__":
    main()
