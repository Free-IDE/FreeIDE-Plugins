"""Official hpk-created inert bundle; ZIP writing is confined to hostile mutations."""
from copy import deepcopy
import hashlib
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
import zipfile

from tools import catalog
from tools import verify_packages as verifier
from tools.native_bundle import upstream_preflight
import test_catalog
from test_multiplatform import unified_release

FIXTURE = Path(__file__).parent / "fixtures/native.hpk"


def descriptors(path=FIXTURE):
    return [dict(target=target, cpp_abi="fixture-abi", size=path.stat().st_size,
                 sha256=hashlib.sha256(path.read_bytes()).hexdigest())
            for target in ("android-arm64-v8a", "windows-x86_64-msvc")]


class NativeCatalogTests(unittest.TestCase):
    save = test_catalog.CatalogTests.save
    reject = test_catalog.CatalogTests.reject

    def setUp(self):
        test_catalog.CatalogTests.setUp(self)
        release = unified_release(self.entry["releases"][0])
        release.update(format=catalog.NATIVE_BUNDLE, compatibility={"min": "0.2.0", "max": "0.2.0"})
        for artifact in release["artifacts"]:
            artifact["url"] = artifact["url"].removesuffix(".fpk") + ".hpk"
        self.entry["releases"] = [release]

    def test_native_one_download_and_preserved_index_format(self):
        self.save()
        entries = [entry for entry in catalog.load_catalog(self.root) if entry["id"] == self.entry["id"]]
        page = catalog.render_page(entries)
        self.assertEqual(page.count('class="download"'), 1)
        self.assertIn("Download PluginKit native bundle", page)
        self.assertEqual(catalog.make_index(entries)["plugins"][0]["releases"][0]["format"], catalog.NATIVE_BUNDLE)

    def test_reject_native_duplicate_target_unsupported_host_or_different_bytes(self):
        for change in (
            lambda r: r["artifacts"].append(dict(r["artifacts"][0], cpp_abi="another")),
            lambda r: r["artifacts"][0].update(target="linux-aarch64-gnu"),
            lambda r: r["artifacts"][0].update(sha256="0" * 64),
        ):
            original = deepcopy(self.entry)
            self.reject(lambda e: change(e["releases"][0]))
            self.entry = original

    def test_new_historical_records_rejected_against_baseline(self):
        previous = [deepcopy(self.entry)]
        current = deepcopy(previous)
        release = deepcopy(current[0]["releases"][0])
        release.update(version="0.1.1", compatibility={"min": "0.1.0", "max": "0.1.0"})
        release.pop("format")
        current[0]["releases"].append(release)
        with self.assertRaises(catalog.CatalogError):
            catalog.compare_history(current, previous)
        catalog.compare_history(previous, previous)

    def test_native_cannot_claim_old_host(self):
        self.reject(lambda e: e["releases"][0].update(compatibility={"min": "0.1.0", "max": "0.2.0"}))

    def test_historical_format_cannot_claim_new_host(self):
        for format_ in (None, catalog.MULTIPLATFORM):
            original = deepcopy(self.entry)
            if format_:
                self.entry["releases"][0]["format"] = format_
            else:
                self.entry["releases"][0].pop("format")
            self.save()
            with self.assertRaises(catalog.CatalogError):
                catalog.load_catalog(self.root)
            self.entry = original


class NativePackageTests(unittest.TestCase):
    def verify(self, path=FIXTURE, artifacts=None):
        verifier.verify_package(path, "test.example", "1.0.0", artifacts or descriptors(path), catalog.NATIVE_BUNDLE)

    def test_official_fixture_offline_and_read_only(self):
        with patch("zipfile.ZipFile.extractall", side_effect=AssertionError("no extraction")), \
             patch("subprocess.run", side_effect=AssertionError("no subprocess")):
            self.verify()

    def test_native_identity_abi_target_and_format_mismatch(self):
        for key, value in (("target", "android-x86_64"), ("cpp_abi", "wrong")):
            artifacts = descriptors()
            artifacts[0][key] = value
            with self.subTest(key=key), self.assertRaises(catalog.CatalogError):
                self.verify(artifacts=artifacts)
        for version, format_ in (("1.0.1", catalog.NATIVE_BUNDLE), ("1.0.0", None), ("1.0.0", catalog.MULTIPLATFORM)):
            with self.assertRaises(catalog.CatalogError):
                verifier.verify_package(FIXTURE, "test.example", version, descriptors(), format_)
        with self.assertRaises(catalog.CatalogError):
            verifier.verify_package(Path(__file__).parent / "fixtures/tiny.fpk", "test.example", "1.0.0",
                                    descriptors(Path(__file__).parent / "fixtures/tiny.fpk"), catalog.NATIVE_BUNDLE)

    def test_hostile_payload_digest_missing_files_and_paths(self):
        with zipfile.ZipFile(FIXTURE) as archive:
            original = {info.filename: archive.read(info) for info in archive.infolist()}
        for name, replacement in (
            ("targets/windows-x86_64-msvc/plugin.dll", b"tampered inert bytes"),
            ("targets/android-arm64-v8a/plugin.json", None),
            ("targets/../evil", b"unsafe"),
            ("targets/linux-aarch64-gnu/plugin.so", b"unsupported"),
            ("bundle.json", b'{"schema_version":1,"schema_version":1}'),
        ):
            with self.subTest(name=name), tempfile.TemporaryDirectory() as temporary:
                path = Path(temporary) / "hostile.fpk"
                contents = dict(original)
                if replacement is None:
                    contents.pop(name)
                else:
                    contents[name] = replacement
                with zipfile.ZipFile(path, "w") as archive:
                    for filename, data in contents.items():
                        archive.writestr(filename, data)
                with self.assertRaises(catalog.CatalogError):
                    self.verify(path)

    def test_upstream_preflight_requires_explicit_official_tool(self):
        with self.assertRaises(catalog.CatalogError):
            upstream_preflight(FIXTURE, None)
