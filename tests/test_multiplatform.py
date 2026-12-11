"""Synthetic schema 2 packages only: no universal release is published here."""
from copy import deepcopy
import hashlib
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch
import zipfile

from tools import catalog
from tools import verify_packages as verifier
import test_catalog


def unified_release(release):
    release = deepcopy(release)
    release["format"] = catalog.MULTIPLATFORM
    package = release["artifacts"][0]
    for artifact in release["artifacts"]:
        artifact.update({key: package[key] for key in ("url", "sha256", "size")})
    return release


class UnifiedCatalogTests(unittest.TestCase):
    save = test_catalog.CatalogTests.save
    reject = test_catalog.CatalogTests.reject

    def setUp(self):
        test_catalog.CatalogTests.setUp(self)
        self.entry["releases"] = [unified_release(self.entry["releases"][0])]

    def test_unified_release_one_download_and_sorted_index(self):
        artifacts = self.entry["releases"][0]["artifacts"]
        artifacts.append(dict(artifacts[0], target="macos-arm64", cpp_abi="macos-test"))
        artifacts.append(dict(artifacts[0], cpp_abi="second-android-abi"))
        self.save()
        entries = [entry for entry in catalog.load_catalog(self.root) if entry["id"] == self.entry["id"]]
        rendered = catalog.render_page(entries)
        self.assertEqual(rendered.count('class="download"'), 1)
        self.assertIn("FreeIDE 0.1.0 cannot install", rendered)
        self.assertIn("second-android-abi", rendered)
        index = catalog.make_index(entries)
        self.assertEqual(index["plugins"][0]["releases"][0]["format"], catalog.MULTIPLATFORM)
        configs = index["plugins"][0]["releases"][0]["artifacts"]
        self.assertEqual(configs, sorted(configs, key=lambda a: (a["target"], a["cpp_abi"])))

    def test_unified_requires_identical_package_and_unique_configs(self):
        for field, value in (("url", "https://github.com/x/y/releases/download/v1/other.fpk"),
                             ("sha256", "0" * 64), ("size", 12), ("format", "unknown")):
            with self.subTest(field=field):
                original = deepcopy(self.entry)
                if field == "format":
                    self.reject(lambda e: e["releases"][0].update(format=value))
                else:
                    self.reject(lambda e: e["releases"][0]["artifacts"][1].update({field: value}))
                self.entry = original
        self.reject(lambda e: e["releases"][0]["artifacts"].append(deepcopy(e["releases"][0]["artifacts"][0])))

    def test_unified_does_not_allow_cross_release_reuse(self):
        release = deepcopy(self.entry["releases"][0])
        release["version"] = "0.2.0"
        self.reject(lambda e: e["releases"].append(release))

    def test_unified_artifact_limit_and_legacy_target_restriction(self):
        package = self.entry["releases"][0]["artifacts"][0]
        self.entry["releases"][0]["artifacts"] = [dict(package, cpp_abi=f"abi-{i}") for i in range(64)]
        self.save()
        entries = [entry for entry in catalog.load_catalog(self.root) if entry["id"] == self.entry["id"]]
        self.assertEqual(len(entries[0]["releases"][0]["artifacts"]), 64)
        self.reject(lambda e: e["releases"][0]["artifacts"].append(dict(package, cpp_abi="abi-64")))
        self.entry["releases"][0].pop("format")
        self.entry["releases"][0]["artifacts"] = [dict(package, target="macos-arm64")]
        self.save()
        with self.assertRaises(catalog.CatalogError):
            catalog.load_catalog(self.root)

    def test_unified_download_and_verification_happen_once(self):
        self.save()
        entries = [entry for entry in catalog.load_catalog(self.root) if entry["id"] == self.entry["id"]]
        with patch.object(verifier, "load_catalog", return_value=entries), \
             patch.object(verifier, "download") as download, \
             patch.object(verifier, "verify_package") as verify, \
             patch.object(sys, "argv", ["verify", "--download"]):
            verifier.main()
        self.assertEqual(download.call_count, 1)
        self.assertEqual(verify.call_count, 1)
        self.assertEqual(len(verify.call_args.args[3]), 2)
        self.assertEqual(verify.call_args.args[4], catalog.MULTIPLATFORM)


class UnifiedPackageTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.path = Path(self.temporary.name) / "unified.fpk"
        self.manifest = {
            "schema_version": 2, "id": "test.example", "version": "1.0.0",
            "execution_modes": ["in_process"],
            "extensions": [{"point": "freeide.icon-themes"}], "settings": [],
            "artifacts": [
                {"target": target, "cpp_abi": f"fixture-abi-{i}",
                 "module": f"modules/{target}/release/{module}"}
                for i, (target, module) in enumerate(catalog.TARGET_MODULES.items())
            ],
        }
        self.modules = {a["module"]: b"inert fixture, never load" for a in self.manifest["artifacts"]}
        self.write_archive()

    def write_archive(self, extra=()):
        with zipfile.ZipFile(self.path, "w", compression=zipfile.ZIP_DEFLATED) as archive:
            archive.writestr("plugin.json", json.dumps(self.manifest))
            for name, data in self.modules.items():
                archive.writestr(name, data)
            archive.writestr("resources/shared.txt", "shared resource")
            for name, data in extra:
                archive.writestr(name, data)
        self.artifacts = [dict(a, size=self.path.stat().st_size,
                               sha256=hashlib.sha256(self.path.read_bytes()).hexdigest())
                          for a in self.manifest["artifacts"]]
        for artifact in self.artifacts:
            artifact.pop("module")

    def verify(self):
        verifier.verify_package(self.path, "test.example", "1.0.0", self.artifacts, catalog.MULTIPLATFORM)

    def test_all_seven_targets_and_shared_resources(self):
        with patch("urllib.request.OpenerDirector.open", side_effect=AssertionError("network forbidden")):
            self.verify()

    def test_exact_root_schema_and_optional_settings(self):
        for field, value in (("target", "windows-x86_64-msvc"), ("cpp_abi", "test"),
                             ("author", "not runtime metadata"), ("settings", {}),
                             ("schema_version", True), ("execution_modes", ["worker_process"])):
            original = deepcopy(self.manifest)
            self.manifest[field] = value
            self.write_archive()
            with self.subTest(field=field), self.assertRaises(catalog.CatalogError):
                self.verify()
            self.manifest = original
        self.manifest.pop("settings")
        self.write_archive()
        self.verify()

    def test_missing_root_and_artifact_fields(self):
        original = deepcopy(self.manifest)
        for field in original:
            if field == "settings":
                continue
            self.manifest = deepcopy(original)
            self.manifest.pop(field)
            if field == "artifacts":
                # Keep catalog descriptors so the missing manifest field is tested.
                with zipfile.ZipFile(self.path, "w") as archive:
                    archive.writestr("plugin.json", json.dumps(self.manifest))
                    for name, data in self.modules.items():
                        archive.writestr(name, data)
                for artifact in self.artifacts:
                    artifact.update(size=self.path.stat().st_size,
                                    sha256=hashlib.sha256(self.path.read_bytes()).hexdigest())
            else:
                self.write_archive()
            with self.subTest(field=field), self.assertRaises(catalog.CatalogError):
                self.verify()

    def test_config_ambiguity_unknown_fields_abi_and_suffix(self):
        for change in (
            lambda m: m["artifacts"].append(deepcopy(m["artifacts"][0])),
            lambda m: m["artifacts"][0].update(module=m["artifacts"][1]["module"]),
            lambda m: m["artifacts"][0].update(extra="invalid"),
            lambda m: m["artifacts"][0].update(target="unknown"),
            lambda m: m["artifacts"][0].update(cpp_abi="x\n"),
            lambda m: m["artifacts"][0].update(module="modules/win/plugin.so"),
        ):
            original = deepcopy(self.manifest)
            change(self.manifest)
            self.write_archive()
            with self.assertRaises(catalog.CatalogError):
                self.verify()
            self.manifest = original

    def test_module_safe_path_rules(self):
        for module in ("plugin.dll", "modules/plugin.dll", "modules/../plugin.dll",
                       "modules//plugin.dll", "modules/CON/plugin.dll", "modules/a./plugin.dll",
                       "modules/a\\b/plugin.dll", "modules/C:evil/plugin.dll"):
            original = deepcopy(self.manifest)
            self.manifest["artifacts"][0]["module"] = module
            self.write_archive()
            with self.subTest(module=module), self.assertRaises(catalog.CatalogError):
                self.verify()
            self.manifest = original

    def test_missing_unlisted_and_empty_module(self):
        original = deepcopy(self.modules)
        first = next(iter(self.modules))
        for modules in ({k: v for k, v in original.items() if k != first},
                        dict(original, **{"modules/unlisted/plugin.so": b"inert"}),
                        dict(original, **{first: b""})):
            self.modules = modules
            self.write_archive()
            with self.assertRaises(catalog.CatalogError):
                self.verify()
        self.modules = original
        self.write_archive(extra=[("plugin.dll", b"unlisted legacy module")])
        with self.assertRaises(catalog.CatalogError):
            self.verify()

    def test_catalog_must_match_every_manifest_configuration(self):
        self.artifacts.pop()
        with self.assertRaises(catalog.CatalogError):
            self.verify()
        self.write_archive()
        self.artifacts[-1]["cpp_abi"] = "wrong-unselected-platform"
        with self.assertRaises(catalog.CatalogError):
            self.verify()
        self.write_archive()
        with self.assertRaises(catalog.CatalogError):
            verifier.verify_package(self.path, "test.example", "1.0.0", self.artifacts[0])

    def test_schema2_rejects_oversized_configuration_list(self):
        self.manifest["artifacts"] = [dict(self.manifest["artifacts"][0], cpp_abi=f"abi-{i}",
                                            module=f"modules/{i}/plugin.dll") for i in range(65)]
        self.write_archive()
        with self.assertRaises(catalog.CatalogError):
            self.verify()
