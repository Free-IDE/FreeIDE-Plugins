"""Read-only catalog preflight for upstream PluginKit bundles; never extract payloads."""
import hashlib
from pathlib import Path
import re
import stat
import subprocess
import tempfile
import zipfile

from tools.catalog import CatalogError, HOST_TARGETS, parse_json, require


def inspect_bundle(path, plugin_id, version, artifacts):
    # Import lazily: the historical verifier dispatches here after byte/hash checks.
    from tools.verify_packages import check_path, preflight_zip, validate_manifest, EXPANDED_LIMIT

    preflight_zip(path)
    with zipfile.ZipFile(path) as archive:
        files, names, total = {}, set(), 0
        infos = archive.infolist()
        require(0 < len(infos) <= 8192, "archive entry limit exceeded")
        for info in infos:
            require(info.orig_filename == info.filename, "NUL in archive path")
            check_path(info.filename)
            folded = info.filename.rstrip("/").lower()
            require(folded not in names, "duplicate or case-alias archive path")
            names.add(folded)
            mode = stat.S_IFMT(info.external_attr >> 16)
            require(mode in (0, stat.S_IFREG, stat.S_IFDIR) and not info.flag_bits & 1,
                    "symlink, special file, or encrypted archive member")
            require(info.compress_type in (zipfile.ZIP_STORED, zipfile.ZIP_DEFLATED), "unsupported ZIP compression")
            parts = info.filename.rstrip("/").split("/")
            is_index = info.filename == "bundle.json"
            require(is_index or parts == ["targets"] and info.is_dir()
                    or len(parts) >= 2 and parts[0] == "targets" and parts[1] in HOST_TARGETS,
                    "unexpected native bundle entry or unsupported host target")
            if info.is_dir():
                require(info.file_size == 0, "nonempty directory entry")
                continue
            relative = "/".join(parts[2:]) if not is_index else "bundle.json"
            module = "plugin.dll" if len(parts) > 1 and parts[1].startswith("windows-") else "plugin.so"
            require(is_index or relative in {"plugin.json", module} or relative.startswith("resources/"),
                    "unexpected native payload entry")
            limit = 64 * 1024 if is_index or relative == "plugin.json" else 64 * 1024 * 1024
            require(info.file_size <= limit, "archive member exceeds size limit")
            total += info.file_size
            require(total <= EXPANDED_LIMIT, "expanded archive exceeds 384 MiB")
            digest, count, chunks = hashlib.sha256(), 0, []
            with archive.open(info) as source:
                while chunk := source.read(64 * 1024):
                    count += len(chunk)
                    require(count <= limit and count <= info.file_size, "expanded member exceeds declared size")
                    digest.update(chunk)
                    if is_index or relative == "plugin.json":
                        chunks.append(chunk)
            require(count == info.file_size, "expanded member size mismatch")
            files[info.filename] = (digest.hexdigest(), b"".join(chunks), count)
        require("bundle.json" in files, "missing native bundle.json")
        index = parse_json(files["bundle.json"][1], "bundle.json", 64 * 1024)
        require(isinstance(index, dict) and set(index) == {"schema_version", "id", "version", "targets"}
                and type(index["schema_version"]) is int and index["schema_version"] == 1,
                "invalid bundle index schema")
        require(index["id"] == plugin_id and index["version"] == version, "bundle identity does not match catalog")
        targets = index["targets"]
        require(isinstance(targets, dict) and 1 <= len(targets) <= len(HOST_TARGETS)
                and all(target in HOST_TARGETS and isinstance(digest, str) and re.fullmatch(r"[a-f0-9]{64}", digest)
                        for target, digest in targets.items()), "invalid bundle targets or digests")
        descriptors = {a["target"]: a for a in artifacts}
        require(len(descriptors) == len(artifacts) and set(descriptors) == set(targets),
                "bundle targets do not exactly match catalog")
        for target, expected in targets.items():
            prefix = f"targets/{target}/"
            payload = {name[len(prefix):]: value for name, value in files.items() if name.startswith(prefix)}
            module = "plugin.dll" if target.startswith("windows-") else "plugin.so"
            require("plugin.json" in payload and module in payload and payload[module][2] > 0,
                    "missing manifest or nonempty native module")
            if any(name.startswith("resources/") for name in payload):
                require("resources/huxerui/resources.bin" in payload, "missing HuxerUI resource index")
            manifest = parse_json(payload["plugin.json"][1], "plugin.json", 64 * 1024)
            validate_manifest(manifest, plugin_id, version, descriptors[target], native=True)
            # Upstream manager.cpp ReadPackage: sorted UTF-8 relative path, NUL,
            # then the lowercase ASCII SHA256 of each exact file's bytes.
            digest = hashlib.sha256()
            for name in sorted(payload, key=lambda item: item.encode("utf-8")):
                digest.update(name.encode("utf-8") + b"\0" + payload[name][0].encode("ascii"))
            require(digest.hexdigest() == expected, "native target digest does not match bundle.json")
        require(all(name == "bundle.json" or name.split("/")[1] in targets for name in files),
                "unlisted native target payload")
        for info in infos:
            parts = info.filename.rstrip("/").split("/")
            if len(parts) >= 2 and parts[0] == "targets":
                require(parts[1] in targets, "unlisted native target directory")
                if info.is_dir() and len(parts) > 2:
                    relative = "/".join(parts[2:])
                    require(relative == "resources" or relative.startswith("resources/"),
                            "unexpected native payload directory")


def upstream_preflight(path, hpk_tool):
    """Let upstream extract/validate/rebundle privately; no custom extraction or loading."""
    require(hpk_tool is not None, "native verification requires --hpk-tool pointing to the official hpk executable")
    tool = Path(hpk_tool).resolve()
    require(tool.is_file(), "hpk tool must be a regular executable file")
    with tempfile.TemporaryDirectory(prefix="freeide-hpk-preflight-") as temporary:
        try:
            result = subprocess.run([str(tool), "bundle", str(Path(path).resolve()), "--output",
                                     str(Path(temporary) / "validated.hpk")],
                                    stdout=subprocess.DEVNULL, stderr=subprocess.PIPE,
                                    timeout=120, check=False)
        except subprocess.TimeoutExpired as error:
            raise CatalogError("official hpk preflight timed out") from error
        require(result.returncode == 0,
                "official hpk bundle preflight failed: " + result.stderr.decode("utf-8", errors="replace")[:1000])
        require((Path(temporary) / "validated.hpk").is_file(), "official hpk did not produce a validated bundle")
