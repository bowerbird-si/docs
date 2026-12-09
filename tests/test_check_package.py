"""Tests for the package kit's local validator command."""

import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

SYNC = Path(__file__).resolve().parents[1] / "scripts/sync.py"


class CheckPackageTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        (self.root / "Cargo.toml").write_text('[package]\nname = "demo"\nversion = "0.1.0"\nlicense = "MIT"\n')
        (self.root / "LICENSE").write_text("MIT License\n")
        (self.root / "CHANGELOG.md").write_text("# Changelog\n\n## [Unreleased]\n")
        (self.root / "docs").mkdir()
        (self.root / "docs/index.md").write_text("# Demo\n\nThe demo package overview, with a link to [the guide](guide.md#usage).\n")
        (self.root / "docs/guide.md").write_text("# Guide\n\nHow to use the demo package, step by step, in a real app.\n\n## Usage\n")

    def check(self, *args):
        return subprocess.run([sys.executable, str(SYNC), "check-package", str(self.root),
                               "--slug", "demo", "--ecosystem", "rust", *args],
                              capture_output=True, text=True)

    def test_success(self):
        result = self.check()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout.strip(), "✓ demo: 4 pages")
        result = self.check("--json")
        self.assertEqual(result.returncode, 0, result.stderr)
        data = json.loads(result.stdout)
        self.assertTrue(data["ok"])
        self.assertEqual(data["errors"], [])
        self.assertEqual([page["page"] for page in data["pages"]], ["home", "overview", "guide", "changelog"])

    def test_internal_crates_are_not_artifacts(self):
        # An unpublished helper crate without a licence, sorted before the real crate, is ignored.
        (self.root / "aaa/worker").mkdir(parents=True)
        (self.root / "aaa/worker/Cargo.toml").write_text('[package]\nname = "aaa-worker"\npublish = false\n')
        result = self.check("--json")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertTrue(json.loads(result.stdout)["ok"])
        self.assertEqual(json.loads(result.stdout)["pages"][0]["title"], "demo")

    def test_readme_relations_validate_without_a_catalogue(self):
        config = """[kit]
commit = "0000000000000000000000000000000000000000"

[package]
slug = "demo"
name = "demo"
language = "rust"
laravel = false
kind = "original"
maintenance = "active"
trust_line = false
used_in_bowerbird = false

[readme]
twin = "demo-go"

[[readme.related]]
package = "unlisted-demo"
why = "Optional tools for the demo"
"""
        kit = self.root / "kit.toml"
        kit.write_text(config)
        with (self.root / "Cargo.toml").open("a") as manifest:
            manifest.write('\n[dependencies]\nunlisted-demo = "1"\n')
        result = self.check("--json")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(set(json.loads(result.stdout)), {"ok", "errors", "pages"})

        kit.write_text(config.replace('package = "unlisted-demo"', 'package = "demo-go"'))
        result = self.check("--json")
        self.assertEqual(result.returncode, 1)
        data = json.loads(result.stdout)
        self.assertFalse(data["ok"])
        self.assertIn("duplicates the language twin", data["errors"][0])

    def test_release_does_not_require_registry_by_default(self):
        (self.root / "CHANGELOG.md").write_text("# Changelog\n\n## [0.1.0] - 2026-12-04\n")
        result = self.check()
        self.assertEqual(result.returncode, 0, result.stderr)

    def test_bad_docs(self):
        for file, text, message in [
            ("docs/extra.md", "# Extra\n", "pages not linked"),
            ("docs/index.md", "[Guide](guide.md#missing)\n", "missing anchor"),
            ("CHANGELOG.md", "# Changelog\n\n## Version 0.1\n", "Keep a Changelog"),
            ("docs/guide.md", "# Guide\n\n## Usage\n\nContact demo@example.invalid.\n", "contains an email address"),
            ("docs/guide.md", "# Guide\n\nAdd the module:\n\n## Usage\n", "must be 40 to 200 characters"),
        ]:
            with self.subTest(file=file, message=message):
                target = self.root / file
                previous = target.read_text() if target.exists() else None
                target.write_text(text)
                result = self.check()
                self.assertEqual(result.returncode, 1)
                self.assertIn(message, result.stderr)
                if previous is None:
                    target.unlink()
                else:
                    target.write_text(previous)

    def test_catalogue_licence_mismatch(self):
        entry = self.root / "entry.toml"
        for prefix in ("", "[[package]]\n"):
            with self.subTest(prefix=prefix):
                entry.write_text(prefix + 'license = "Apache-2.0"\n')
                result = self.check("--entry", str(entry), "--json")
                self.assertEqual(result.returncode, 1)
                self.assertEqual(result.stderr, "")
                data = json.loads(result.stdout)
                self.assertFalse(data["ok"])
                self.assertEqual(data["pages"], [])
                self.assertIn("declares licence 'MIT', the catalog 'Apache-2.0'", data["errors"][0])

    def test_full_catalogue_entry_must_credit_upstream(self):
        entry = self.root / "entry.toml"
        ref = "a" * 40
        entry.write_text(f'[[package]]\nref = "{ref}"\n')
        result = self.check("--entry", str(entry))
        self.assertEqual(result.returncode, 1)
        self.assertIn("based_on must credit at least one upstream project", result.stderr)
        entry.write_text(f'[[package]]\nref = "{ref}"\n\n[[package.based_on]]\nname = "upstream"\n'
                         'url = "https://example.invalid/"\nrole = "The upstream project."\n')
        result = self.check("--entry", str(entry))
        self.assertEqual(result.returncode, 0, result.stderr)

    def test_full_catalogue_entry_states_its_artifact_licences(self):
        (self.root / "core").mkdir()
        (self.root / "core/Cargo.toml").write_text(
            '[package]\nname = "demo-core"\nversion = "0.1.0"\nlicense = "MIT AND Apache-2.0"\n')
        entry = self.root / "entry.toml"
        full = (f'[[package]]\nref = "{"a" * 40}"\n{{licences}}'
                '\n[[package.based_on]]\nname = "upstream"\nurl = "https://example.invalid/"\n'
                'role = "The upstream project."\n')
        entry.write_text(full.format(licences=""))
        result = self.check("--entry", str(entry))
        self.assertEqual(result.returncode, 1)
        self.assertIn("demo-core declares licence 'MIT AND Apache-2.0', the catalog 'MIT'", result.stderr)
        entry.write_text(full.format(licences='artifact_licenses = { demo-core = "MIT AND Apache-2.0" }\n'))
        result = self.check("--entry", str(entry))
        self.assertEqual(result.returncode, 0, result.stderr)
        # Without a full entry the licences read from the manifests still stand in.
        self.assertEqual(self.check().returncode, 0)


if __name__ == "__main__":
    unittest.main()
