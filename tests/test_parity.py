"""Verify parity imports, kit metadata and rendered package facts.
Copyright (c) Bowerbird SI.
"""

import json
import subprocess
import sys
import tempfile
import tomllib
import unittest
from dataclasses import replace
from pathlib import Path
from unittest.mock import patch

from parity_fixture import KIT_CONFIG, PARITY, STUB, commit, git, make_kit, make_port

SCRIPTS = Path(__file__).resolve().parents[1] / "scripts"
sys.path.insert(0, str(SCRIPTS))
import sync


class ParityTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.kit = self.root / "upstream-kit"
        self.ref = make_kit(self.kit)
        self.port = self.root / "port"
        (self.port / "docs").mkdir(parents=True)
        (self.port / "docs/index.md").write_text("# Captcha\n\nA fixture port of a captcha package for the parity checks.\n")
        (self.port / "LICENSE").write_text("MIT License\n")
        (self.port / "Cargo.toml").write_text('[package]\nname = "captcha"\nversion = "0.1.0"\nlicense = "MIT"\n')
        make_port(self.port, self.ref, "captcha", "captcha")

    def test_imports_each_reachable_pin_as_its_own_package(self):
        (self.kit / "kit/util.py").write_text('VERSION_MARKER = "second kit commit"\n')
        newer = commit(self.kit, "Second kit version")
        remote = self.kit.as_uri()
        with patch.dict("os.environ", BWB_OSS_KIT_REPO=remote):
            with self.assertRaisesRegex(sync.SyncError, "only accepts file://"):
                sync.fetch_kit(self.ref, self.root / "cache", allow_local=False, local_package=True)
            first = sync.fetch_kit(self.ref, self.root / "cache", allow_local=True, local_package=True)
            second = sync.fetch_kit(newer, self.root / "cache", allow_local=True, local_package=True)
        paths = sys.path[:]
        self.assertEqual(sync.import_kit_parity(first, self.ref).VERSION_MARKER, "first kit commit")
        self.assertEqual(sync.import_kit_parity(second, newer).VERSION_MARKER, "second kit commit")
        self.assertIs(sync.import_kit_parity(first, self.ref), sync.import_kit_parity(first, self.ref))
        self.assertEqual(sys.path, paths)
        self.assertFalse(any(name == "kit" or name.startswith("kit.") for name in sys.modules))

    def test_rejects_pin_outside_main(self):
        git(self.kit, "switch", "-qc", "unmerged")
        (self.kit / "kit/parity.py").write_text('raise RuntimeError("unmerged code ran")\n')
        unmerged = commit(self.kit, "Unmerged kit version")
        with patch.dict("os.environ", BWB_OSS_KIT_REPO=self.kit.as_uri()):
            with self.assertRaisesRegex(sync.SyncError, "is not an ancestor"):
                sync.fetch_kit(unmerged, self.root / "cache", allow_local=True, local_package=True)

    def test_port_summary_and_jsonld(self):
        package = sync.check_entry(self.port, "captcha", "rust", None)
        out = self.root / "out"
        result = sync.build_package(package, self.port, "https://oss.bowerbird.si", content_root=out,
                                    build_root=self.root / "build", kit_dir=self.kit, local_check=True)
        self.assertEqual(result["parity_summary"], "PHP parity: core (1 covered, 1 diverged, 1 planned of 3 abilities; "
                         "1,204 fixtures; follows mews/captcha 3.5.1; verified 2026-12-04)")
        self.assertEqual(result["maintenance_label"], "Active")
        front = tomllib.loads((out / "captcha/_index.md").read_text().split("+++")[1])["extra"]
        self.assertEqual(front["parity"]["environment"], "PHP 8.3, mews/captcha 3.5.1")
        self.assertEqual(front["parity"]["coverage"][0]["tests"], 2)
        self.assertEqual(front["ld"]["isBasedOn"], [
            "https://example.invalid/",
            {"@type": "SoftwareSourceCode", "name": "mews/captcha", "version": "3.5.1",
             "codeRepository": "https://github.com/mewebstudio/captcha"},
        ])
        self.assertNotIn("level", front["ld"])
        # Findability: the port names the PHP package it ports in its title and description.
        page = tomllib.loads((out / "captcha/_index.md").read_text().split("+++")[1])
        self.assertEqual(front["port_of"], "Rust port of mews/captcha")
        self.assertEqual(result["port_of"], "Rust port of mews/captcha")
        self.assertTrue(page["description"].startswith("Rust port of mews/captcha: "))

    def build_home(self, name):
        package = sync.check_entry(self.port, "captcha", "rust", None)
        out = self.root / name
        result = sync.build_package(package, self.port, "https://oss.bowerbird.si", content_root=out,
                                    build_root=self.root / f"build-{name}", kit_dir=self.kit, local_check=True)
        return result, tomllib.loads((out / "captcha/_index.md").read_text().split("+++")[1])

    def test_independent_implementations_never_read_as_ports(self):
        # The kit's classifier: MIT-style licences allow a translation, every other licence means an
        # independent implementation of the upstream's behaviour.
        (self.kit / "kit/licences.py").write_text(
            'def classify(expression):\n    return "translate" if expression == "MIT" else "independent"\n')
        result, page = self.build_home("mit")
        self.assertEqual(result["port_of"], "Rust port of mews/captcha")
        sync.KIT_PARITY.clear()
        (self.port / "parity.toml").write_text(PARITY.replace('license = "MIT"', 'license = "GPL-2.0"'))
        result, page = self.build_home("gpl")
        lead = "Independent Rust implementation of the behaviour of mews/captcha"
        self.assertEqual(result["port_of"], lead)
        self.assertEqual(page["extra"]["port_of"], lead)
        self.assertTrue(page["description"].startswith(lead + ": "))
        self.assertNotIn("port of", page["extra"]["page_title"])
        self.assertLessEqual(len(page["extra"]["page_title"]), sync.TITLE_LIMIT)

    def test_porting_override_decides_only_unknown_licences(self):
        # The kit's rule: the override settles a licence the kit can't classify, never an MIT-style one.
        classify = ('def classify(expression):\n'
                    '    return {"MIT": "translate", "GPL-2.0": "independent"}.get(expression, "unknown")\n')
        (self.kit / "kit/licences.py").write_text(classify)
        port_lead = "Rust port of mews/captcha"
        independent = "Independent Rust implementation of the behaviour of mews/captcha"
        for licence, porting, expected in [("MIT", "independent", port_lead), ("Odd-1.0", "", port_lead),
                                           ("Odd-1.0", "independent", independent)]:
            with self.subTest(licence=licence, porting=porting):
                sync.KIT_PARITY.clear()
                extra = '\nporting = "independent"' if porting else ""
                (self.port / "parity.toml").write_text(PARITY.replace('license = "MIT"', f'license = "{licence}"{extra}'))
                result, _ = self.build_home(f"{licence}-{porting or 'none'}")
                self.assertEqual(result["port_of"], expected)

    def test_uses_the_kits_porting_kind_when_it_has_one(self):
        (self.kit / "kit/licences.py").write_text(
            'def classify(expression):\n    return "translate"\n'
            'def porting_kind(expression, porting=""):\n    return "independent"\n')
        result, _ = self.build_home("porting-kind")
        self.assertEqual(result["port_of"], "Independent Rust implementation of the behaviour of mews/captcha")

    def test_older_kits_without_licences_follow_the_override(self):
        (self.port / "parity.toml").write_text(PARITY.replace('license = "MIT"', 'license = "MIT"\nporting = "independent"'))
        result, _ = self.build_home("old-kit")
        self.assertEqual(result["port_of"], "Independent Rust implementation of the behaviour of mews/captcha")

    def test_page_title_shortens_independent_leads(self):
        package = replace(sync.check_entry(self.port, "captcha", "rust", None), name="laravel-rust-coda")
        lead = sync.port_lead("Rust", "codelicious/php-coda-parser", True)
        self.assertEqual(sync.page_title(package, lead, "codelicious/php-coda-parser", "Rust", True),
                         "laravel-rust-coda: Independent Rust implementation of php-coda-parser")

    def check_package(self, *args):
        return subprocess.run([sys.executable, str(SCRIPTS / "sync.py"), "check-package", str(self.port),
                               "--slug", "captcha", "--ecosystem", "rust", "--kit-dir", str(self.kit), "--json", *args],
                              capture_output=True, text=True)

    def test_validation_errors_and_bad_badges_fail(self):
        path = self.port / "parity.toml"
        path.write_text(PARITY.replace("schema = 1", "schema = 2"))
        result = self.check_package()
        self.assertEqual(result.returncode, 1, result.stderr)
        self.assertIn("stub validator rejected schema", json.loads(result.stdout)["errors"])
        path.write_text(PARITY)
        (self.kit / "kit/parity.py").write_text(STUB.replace('"PHP parity"', '"Unexpected label"'))
        result = self.check_package()
        self.assertEqual(result.returncode, 1, result.stderr)
        self.assertIn("invalid PHP parity badge", result.stdout)

    def test_followers_do_not_need_regeneration_or_environment_tables(self):
        head, rest = PARITY.split("[environment]", 1)
        _, tail = rest.split("[fixtures]\n", 1)
        (self.port / "parity.toml").write_text(head + "[fixtures]\n" + tail.replace(
            'source = "self"', f'source = "github.com/bowerbird-si/demo@{self.ref}:conformance/cases"\n'
            'path = "conformance/cases"'))
        result = self.check_package()
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

    def test_port_requires_kit_and_pin(self):
        path = self.port / "kit.toml"
        path.unlink()
        self.assertIn("valid [kit] commit is required", self.check_package().stdout)
        path.write_text(KIT_CONFIG.format(ref="invalid", name="captcha", slug="captcha"))
        self.assertIn("must be a full 40-character commit SHA", self.check_package().stdout)

    def test_kit_identity_kind_and_lifecycle_are_checked(self):
        config = KIT_CONFIG.format(ref=self.ref, name="captcha", slug="captcha")
        path = self.port / "kit.toml"
        # The catalogue's name comes in through --entry, as the kit's oss-check sends it.
        entry = self.root / "entry.toml"
        entry.write_text('name = "captcha"\n')
        for original, changed, message in [
            ('name = "captcha"', 'name = "other"', "name must match"),
            ('slug = "captcha"', 'slug = "other"', "slug must match"),
            ('laravel = false', 'laravel = true', "ecosystem must be 'laravel-rust'"),
            ('kind = "port"', 'kind = "original"', "original packages cannot have one"),
            ('maintenance = "active"', 'maintenance = "unmaintained"', "lifecycle"),
        ]:
            with self.subTest(message=message):
                path.write_text(config.replace(original, changed))
                result = self.check_package("--entry", str(entry))
                self.assertEqual(result.returncode, 1)
                self.assertIn(message, " ".join(json.loads(result.stdout)["errors"]))
        path.write_text(config.replace('maintenance = "active"', 'maintenance = "unmaintained"') +
                        '\n[lifecycle]\nlast_supported_framework = "0.2.x"\nsuccessor = "None"\n'
                        'security_reports = "Use private vulnerability reporting."\n')
        package = sync.check_entry(self.port, "captcha", "rust", None)
        effective, _, lifecycle = sync.package_kit_metadata(package, self.port, local_check=True)
        self.assertEqual(effective.maintenance, "unmaintained")
        self.assertEqual(lifecycle["last_supported_framework"], "0.2.x")
        (self.port / "parity.toml").unlink()
        result = self.check_package()
        self.assertEqual(result.returncode, 1)
        self.assertIn("ports require parity.toml", result.stdout)

    def test_entry_claims_must_agree_with_kit(self):
        entry = self.root / "entry.toml"
        entry.write_text('maintenance = "active"\ntrust_line = false\nused_in_bowerbird = false\n')
        result = self.check_package("--entry", str(entry))
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        package = sync.check_entry(self.port, "captcha", "rust", entry)
        with self.assertRaisesRegex(sync.SyncError, "remove maintenance from the catalogue"):
            sync.package_kit_metadata(package, self.port, local_check=False)
        entry.write_text('used_in_bowerbird = true\n')
        result = self.check_package("--entry", str(entry))
        self.assertEqual(result.returncode, 1)
        self.assertIn("--entry used_in_bowerbird differs", result.stdout)

    def test_kit_status_mapping(self):
        path = self.port / "kit.toml"
        config = path.read_text()
        package = sync.check_entry(self.port, "captcha", "rust", None)
        self.assertNotIn("status", package.catalog_claims)
        for line, expected in [
            ("", "unreleased"),
            ('status = "pre-release"\n', "unreleased"),
            ('status = "alpha"\n', "alpha"),
            ('status = "beta"\n', "beta"),
            ('status = "stable"\n', "stable"),
        ]:
            with self.subTest(line=line):
                path.write_text(config.replace("[package]\n", "[package]\n" + line))
                effective, _, _ = sync.package_kit_metadata(package, self.port, local_check=False)
                self.assertEqual(effective.status, expected)

    def test_kit_status_rejects_unknown_values(self):
        path = self.port / "kit.toml"
        config = path.read_text()
        package = sync.check_entry(self.port, "captcha", "rust", None)
        for value in ('"unreleased"', '"preview"', '["alpha"]'):
            with self.subTest(value=value):
                path.write_text(config.replace("[package]\n", f"[package]\nstatus = {value}\n"))
                with self.assertRaisesRegex(sync.SyncError, "status must be one of pre-release, alpha, beta, stable"):
                    sync.package_kit_metadata(package, self.port, local_check=False)

    def test_entry_status_must_agree_with_kit(self):
        entry = self.root / "entry.toml"
        for value in ("unreleased", "pre-release"):
            with self.subTest(value=value):
                entry.write_text(f'status = "{value}"\n')
                result = self.check_package("--entry", str(entry))
                self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        entry.write_text('status = "alpha"\n')
        result = self.check_package("--entry", str(entry))
        self.assertEqual(result.returncode, 1)
        self.assertIn("--entry status differs from [package] status", result.stdout)

    def test_catalogue_status_is_rejected_even_when_it_matches_kit(self):
        entry = self.root / "entry.toml"
        entry.write_text('status = "unreleased"\n')
        package = sync.check_entry(self.port, "captcha", "rust", entry)
        with self.assertRaisesRegex(sync.SyncError, "remove status from the catalogue; kit.toml supplies it"):
            sync.package_kit_metadata(package, self.port, local_check=False)

    def test_kit_alpha_requires_a_changelog_release(self):
        path = self.port / "kit.toml"
        path.write_text(path.read_text().replace("[package]\n", '[package]\nstatus = "alpha"\n'))
        (self.port / "CHANGELOG.md").write_text("# Changelog\n\n## [Unreleased]\n")
        result = self.check_package()
        self.assertEqual(result.returncode, 1)
        self.assertIn("says alpha, but the changelog has no release", result.stdout)

    def test_status_without_kit(self):
        (self.port / "kit.toml").unlink()
        (self.port / "parity.toml").unlink()
        package = sync.check_entry(self.port, "captcha", "rust", None)
        self.assertEqual(package.status, "unreleased")
        effective, _, _ = sync.package_kit_metadata(package, self.port, local_check=False)
        self.assertEqual(effective.status, "unreleased")
        with self.assertRaisesRegex(sync.SyncError, "the catalogue must set status for a package without kit.toml"):
            sync.package_kit_metadata(replace(package, status=""), self.port, local_check=False)

        (self.port / "CHANGELOG.md").write_text("# Changelog\n\n## [0.1.0] - 2026-12-04\n")
        self.assertEqual(sync.check_entry(self.port, "captcha", "rust", None).status, "alpha")
        entry = self.root / "entry.toml"
        entry.write_text('status = "stable"\n')
        package = sync.check_entry(self.port, "captcha", "rust", entry)
        effective, _, _ = sync.package_kit_metadata(package, self.port, local_check=False)
        self.assertEqual(effective.status, "stable")

    def test_production_requires_kit_listing(self):
        path = self.port / "kit.toml"
        config, _ = path.read_text().split("[readme]\n", 1)
        package = sync.check_entry(self.port, "captcha", "rust", None)
        for flags in ("listed = true\n", "parity_badge = true\n"):
            with self.subTest(flags=flags):
                path.write_text(config + "[readme]\n" + flags)
                sync.package_kit_metadata(package, self.port, local_check=False)
        for flags in ("", "[readme]\n", "[readme]\nparity_badge = false\n",
                      "[readme]\nlisted = false\nparity_badge = true\n", '[readme]\nlisted = "true"\n'):
            with self.subTest(flags=flags):
                path.write_text(config + flags)
                with self.assertRaisesRegex(sync.SyncError, r"captcha: kit\.toml \[readme\] listed must be true"):
                    sync.package_kit_metadata(package, self.port, local_check=False)

    def test_check_package_and_preview_allow_unlisted_kit_packages(self):
        path = self.port / "kit.toml"
        path.write_text(path.read_text().replace("listed = true", "listed = false"))
        result = self.check_package()
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        package = sync.check_entry(self.port, "captcha", "rust", None)
        sync.package_kit_metadata(package, self.port, local_check=False, production=False)


if __name__ == "__main__":
    unittest.main()
