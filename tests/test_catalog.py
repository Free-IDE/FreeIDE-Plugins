from copy import deepcopy
import hashlib
from html.parser import HTMLParser
import json
from pathlib import Path
import shutil
import struct
import tempfile
import unittest
from unittest.mock import patch
import zipfile

from tools import catalog
from tools import verify_packages as verifier

ROOT = Path(__file__).resolve().parents[1]
FIXTURE = ROOT / "tests/fixtures/tiny.fpk"


class CatalogTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.root = Path(self.temporary.name) / "repo"
        self.root.mkdir()
        for directory in ("schema", "catalog", "icons", "web"):
            shutil.copytree(ROOT / directory, self.root / directory)
        self.path = self.root / "catalog/freeide.example.side-panel.json"
        self.entry = json.loads(self.path.read_text())

    def save(self):
        self.path.write_text(json.dumps(self.entry), encoding="utf-8")

    def reject(self, mutate):
        mutate(self.entry)
        self.save()
        with self.assertRaises(catalog.CatalogError):
            catalog.load_catalog(self.root)

    def test_real_metadata(self):
        entries = catalog.load_catalog(self.root)
        self.assertEqual(entries[0]["id"], "freeide.example.side-panel")
        self.assertEqual(len(entries[0]["releases"][0]["artifacts"]), 2)
        self.assertFalse(catalog.make_index(entries)["runtime_support"]["dependencies_resolved"])

    def test_schema_rejects_unknown_field_and_boolean_size(self):
        for mutate in (
            lambda e: e.update(host_version="0.1.0"),
            lambda e: e["releases"][0]["artifacts"][0].update(size=True),
            lambda e: e.update(licenses=["Made-up-license"]),
            lambda e: e.update(category="unknown"),
        ):
            with self.subTest(mutate=mutate):
                original = deepcopy(self.entry)
                self.reject(mutate)
                self.entry = original

    def test_duplicate_versions_targets_urls_hashes(self):
        mutations = (
            lambda e: e["releases"].append(deepcopy(e["releases"][0])),
            lambda e: e["releases"][0]["artifacts"][1].update(target=e["releases"][0]["artifacts"][0]["target"]),
            lambda e: e["releases"][0]["artifacts"][1].update(url=e["releases"][0]["artifacts"][0]["url"]),
            lambda e: e["releases"][0]["artifacts"][1].update(sha256=e["releases"][0]["artifacts"][0]["sha256"]),
        )
        for mutate in mutations:
            with self.subTest(mutate=mutate):
                original = deepcopy(self.entry)
                self.reject(mutate)
                self.entry = original

    def test_duplicate_urls_and_hashes_across_plugins(self):
        for field in ("url", "sha256"):
            with self.subTest(field=field):
                second = deepcopy(self.entry)
                second["id"] = "test.second"
                if field == "url":
                    for artifact in second["releases"][0]["artifacts"]:
                        artifact["sha256"] = hashlib.sha256(artifact["sha256"].encode()).hexdigest()
                else:
                    for artifact in second["releases"][0]["artifacts"]:
                        artifact["url"] = artifact["url"].replace("side-panel-", "second-")
                other = self.root / "catalog/test.second.json"
                other.write_text(json.dumps(second))
                with self.assertRaises(catalog.CatalogError):
                    catalog.load_catalog(self.root)
                other.unlink()

    def test_history_preserves_release_facts_and_allows_new_versions(self):
        current = catalog.load_catalog(self.root)
        previous = deepcopy(current)
        catalog.compare_history(current, previous)
        newest = deepcopy(current[0]["releases"][0])
        newest["version"] = "0.2.0"
        newest["format"] = catalog.NATIVE_BUNDLE
        current[0]["releases"].insert(0, newest)
        catalog.compare_history(current, previous)
        for field, value in (("sha256", "0" * 64), ("url", "https://github.com/x/y/releases/download/v1/other.fpk")):
            with self.subTest(field=field):
                changed = deepcopy(current)
                changed[0]["releases"][1]["artifacts"][0][field] = value
                with self.assertRaises(catalog.CatalogError):
                    catalog.compare_history(changed, previous)
        with self.assertRaises(catalog.CatalogError):
            catalog.compare_history([], previous)
        with self.assertRaises(catalog.CatalogError):
            catalog.compare_history([dict(current[0], releases=[])], previous)

    def test_git_baseline_reader_without_commits_or_remote_writes(self):
        entries = catalog.load_catalog(self.root)
        with patch("tools.catalog.subprocess.run") as run:
            run.return_value.returncode = 0
            run.return_value.stderr = b""
            encoded = json.dumps(entries[0]).encode()
            run.side_effect = [
                __import__("subprocess").CompletedProcess([], 0, b"catalog/freeide.example.side-panel.json\n", b""),
                __import__("subprocess").CompletedProcess([], 0, str(len(encoded)).encode(), b""),
                __import__("subprocess").CompletedProcess([], 0, encoded, b""),
            ]
            catalog.validate_history(self.root, entries, "a" * 40)
            self.assertEqual(run.call_count, 3)
        with self.assertRaises(catalog.CatalogError):
            catalog.validate_history(self.root, entries, "--malicious")

    def test_surrogate_and_newline_metadata_rejected(self):
        for text in ("name\ud800", "trailing\n"):
            original = deepcopy(self.entry)
            self.reject(lambda entry: entry.update(name=text))
            self.entry = original

    def test_wrong_filename_duplicate_id(self):
        other = self.root / "catalog/duplicate.json"
        other.write_text(json.dumps(self.entry))
        with self.assertRaises(catalog.CatalogError):
            catalog.load_catalog(self.root)

    def test_numeric_versions_reject_ranges_leading_zero_prerelease(self):
        for value in ("01.2.3", "1.2", "1.2.3-beta", "^1.2.3", "1000000.0.0", "1.2.3\n"):
            with self.subTest(value=value), self.assertRaises(catalog.CatalogError):
                catalog.numeric_version(value)
        self.assertGreater(catalog.numeric_version("1.10.0"), catalog.numeric_version("1.9.9"))

    def test_reversed_compatibility_and_dependency_ranges(self):
        self.reject(lambda e: e["releases"][0].update(compatibility={"min": "2.0.0", "max": "1.0.0"}))
        self.entry["releases"][0]["compatibility"] = {"min": "0.1.0", "max": "0.1.0"}
        self.reject(lambda e: e["releases"][0].update(dependencies=[{"id": "other.plugin", "min": "2.0.0", "max": "1.0.0"}]))

    def test_duplicate_and_self_dependency(self):
        dep = {"id": "other.plugin", "min": "1.0.0", "max": "1.0.0"}
        self.reject(lambda e: e["releases"][0].update(dependencies=[dep, dep]))
        self.reject(lambda e: e["releases"][0].update(dependencies=[dict(dep, id=e["id"])]))

    def test_url_rejections(self):
        for value in ("javascript:alert(1)", "http://example.com", "https://a:b@example.com", "https://example.com/#fragment", "https://example.com:444", "https://example.com/\nx", "https://example.com/\\x"):
            with self.subTest(value=value), self.assertRaises(catalog.CatalogError):
                catalog.validate_url(value)
        self.reject(lambda e: e["releases"][0]["artifacts"][0].update(url="https://example.com/plugin.fpk"))

    def test_json_limits_duplicates_utf8_and_nesting(self):
        for data in (b'{"a":1,"a":2}', b'{"x":NaN}', b'\xff', b'[' * 25 + b'0' + b']' * 25, b' ' * (catalog.MAX_JSON + 1)):
            with self.subTest(data=data[:30]), self.assertRaises(catalog.CatalogError):
                catalog.parse_json(data)
        self.assertEqual(catalog.parse_json(b'{"literal":"[\\\"{"}'), {"literal": '["{'})

    def test_icon_path_and_file_limits(self):
        self.reject(lambda e: e.update(icon="../unsafe.png"))
        self.entry["icon"] = "icons/side-panel.png"
        (self.root / self.entry["icon"]).write_bytes(b"not a png")
        self.save()
        with self.assertRaises(catalog.CatalogError):
            catalog.load_catalog(self.root)

    def test_metadata_symlink_rejected(self):
        original = self.path.read_text()
        self.path.unlink()
        outside = Path(self.temporary.name) / "outside.json"
        outside.write_text(original)
        self.path.symlink_to(outside)
        with self.assertRaises(catalog.CatalogError):
            catalog.load_catalog(self.root)

    def test_build_offline_deterministic_escaped_and_links_exist(self):
        self.entry["name"] = '<img src=x onerror="alert(1)">'
        self.save()
        out = Path(self.temporary.name) / "output"
        with patch("urllib.request.OpenerDirector.open", side_effect=AssertionError("network forbidden")):
            catalog.build(self.root, out)
        first = {p.relative_to(out): p.read_bytes() for p in out.rglob("*") if p.is_file()}
        catalog.build(self.root, out)
        second = {p.relative_to(out): p.read_bytes() for p in out.rglob("*") if p.is_file()}
        self.assertEqual(first, second)
        html = (out / "index.html").read_text()
        self.assertIn("&lt;img src=x", html)
        self.assertNotIn('<img src=x onerror="alert(1)">', html)
        self.assertIn("https://free-ide.github.io/FreeIDE-Website/", html)
        self.assertIn("not enforced", html)
        self.assertNotIn("fetch(", (out / "app.js").read_text())
        class Links(HTMLParser):
            def handle_starttag(inner, tag, attrs):
                for key, value in attrs:
                    if key in ("href", "src") and not value.startswith(("https://", "#")):
                        self.assertTrue((out / value).exists(), value)
        Links().feed(html)
        index = json.loads((out / "plugin-index.json").read_text())
        self.assertEqual(index["plugins"][0]["name"], self.entry["name"])


class PackageTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.path = Path(self.temporary.name) / "fixture.fpk"
        shutil.copyfile(FIXTURE, self.path)
        self.artifact = {"target": "windows-x86_64-msvc", "cpp_abi": "fixture-abi"}
        self.refresh()

    def refresh(self):
        self.artifact.update(size=self.path.stat().st_size, sha256=hashlib.sha256(self.path.read_bytes()).hexdigest())

    def verify(self):
        verifier.verify_package(self.path, "test.example", "1.0.0", self.artifact)

    def write_archive(self, mutation=None, extra=()):
        with zipfile.ZipFile(FIXTURE) as original:
            manifest = json.loads(original.read("plugin.json"))
            module = original.read("plugin.dll")
        if mutation:
            mutation(manifest)
        with zipfile.ZipFile(self.path, "w", compression=zipfile.ZIP_DEFLATED) as archive:
            archive.writestr("plugin.json", json.dumps(manifest))
            archive.writestr("plugin.dll", module)
            for name, data in extra:
                archive.writestr(name, data)
        self.refresh()

    def test_tiny_fixture_is_inspected_offline(self):
        self.assertLess(self.path.stat().st_size, 1024)
        with patch("urllib.request.OpenerDirector.open", side_effect=AssertionError("network forbidden")):
            self.verify()

    def test_hash_and_size_mismatch(self):
        self.artifact["sha256"] = "0" * 64
        with self.assertRaises(catalog.CatalogError):
            self.verify()
        self.refresh()
        self.artifact["size"] += 1
        with self.assertRaises(catalog.CatalogError):
            self.verify()

    def test_manifest_mismatches_and_unsupported_runtime_fields(self):
        for field, value in (("id", "other"), ("version", "2.0.0"), ("target", "android-arm64-v8a"), ("cpp_abi", "other"), ("schema_version", True), ("execution_modes", ["worker_process"]), ("dependencies", []), ("host_version", "1.0.0"), ("extensions", [{"point": "fake.extension"}])):
            with self.subTest(field=field):
                self.write_archive(lambda m: m.update({field: value}))
                with self.assertRaises(catalog.CatalogError):
                    self.verify()

    def test_path_traversal_duplicates_and_extra_modules(self):
        for name in ("../outside", "resources/../outside", "resources/C:evil", "resources/CON.txt", "resources//x", "Plugin.dll", "plugin.so", "unknown.txt"):
            with self.subTest(name=name):
                self.write_archive(extra=[(name, b"x")])
                with self.assertRaises(catalog.CatalogError):
                    self.verify()

    def test_symlink_member_and_oversized_manifest(self):
        self.write_archive()
        with zipfile.ZipFile(self.path, "a") as archive:
            info = zipfile.ZipInfo("resources/link")
            info.create_system = 3
            info.external_attr = 0o120777 << 16
            archive.writestr(info, "outside")
        self.refresh()
        with self.assertRaises(catalog.CatalogError):
            self.verify()
        self.write_archive(lambda m: m.update(padding="x" * (64 * 1024)))
        with self.assertRaises(catalog.CatalogError):
            self.verify()

    def test_crc_corruption_is_rejected_even_with_matching_hash(self):
        data = bytearray(self.path.read_bytes())
        with zipfile.ZipFile(self.path) as archive:
            info = archive.getinfo("plugin.dll")
            name_len, extra_len = struct.unpack_from("<HH", data, info.header_offset + 26)
            start = info.header_offset + 30 + name_len + extra_len
            data[start] ^= 255
        self.path.write_bytes(data)
        self.refresh()
        with self.assertRaises(catalog.CatalogError):
            self.verify()

    def test_download_redirect_allowlist(self):
        handler = verifier.SafeRedirects()
        request = __import__("urllib.request", fromlist=["Request"]).Request("https://github.com/a/b")
        for url in ("http://github.com/x", "https://127.0.0.1/x", "https://evil.example/x", "https://github.com@evil.example/x"):
            with self.subTest(url=url), self.assertRaises(catalog.CatalogError):
                handler.redirect_request(request, None, 302, "Found", {}, url)


if __name__ == "__main__":
    unittest.main()
