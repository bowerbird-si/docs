"""Unit tests for scripts/facts.py: facts read from a package's files, and contradictions that fail the build.

    python3 -m unittest discover -s tests
"""

from __future__ import annotations

import sys
import tempfile
import tomllib
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "scripts"))

import facts  # noqa: E402
import sync  # noqa: E402

SHA = "b" * 40
WORKSPACE = """[workspace]
members = ["crates/core", "crates/laravel"]
[workspace.package]
version = "0.2.0"
edition = "2024"
rust-version = "1.99"
license = "MIT"
[workspace.dependencies]
laravel-rust = { version = "0.2", default-features = false }
"""
CORE = """[package]
name = "laravel-rust-demo-core"
version.workspace = true
license.workspace = true
rust-version.workspace = true
"""
ADAPTER = """[package]
name = "laravel-rust-demo"
version.workspace = true
license.workspace = true
rust-version.workspace = true
[dependencies]
laravel-rust = { workspace = true }
"""
RELEASED = "# Changelog\n\n## [Unreleased]\n\n## [0.2.0] - 2026-12-04\n\n### Added\n\n## [0.1.0] - 2026-11-20\n"


def package(**overrides) -> sync.Package:
    fields = dict(
        slug="demo", name="laravel-rust-demo", title="Demo", summary="A demo package.",
        repo="bowerbird-si/laravel-rust-demo", ref=SHA, docs_dir="docs", ecosystem="laravel-rust",
        artifacts=["laravel-rust-demo", "laravel-rust-demo-core"], status="alpha", license="MIT",
        based_on=[{"name": "Demo", "url": "https://github.com/example/demo", "role": "Everything."}],
        used_in_bowerbird=False, trust_line=False, maintenance="active", changelog="CHANGELOG.md",
    )
    fields.update(overrides)
    return sync.Package(**fields)


class ChangelogTest(unittest.TestCase):
    def test_releases_newest_first(self):
        self.assertEqual(facts.releases(RELEASED, "x"), [("0.2.0", "2026-12-04"), ("0.1.0", "2026-11-20")])

    def test_unreleased_only_and_fenced_headings(self):
        text = "## Unreleased\n\n```md\n## not a heading\n```\n"
        self.assertEqual(facts.releases(text, "x"), [])

    def test_other_headings_fail(self):
        for heading in ["## 0.2.0", "## [0.2.0]", "## Version 2", "## [0.2.0] 2026-12-04"]:
            with self.subTest(heading=heading), self.assertRaises(facts.FactsError):
                facts.releases(heading + "\n", "x")

    def test_yanked_and_prerelease(self):
        text = "## [1.0.0-rc.1] - 2026-12-01 [YANKED]\n"
        self.assertEqual(facts.releases(text, "x"), [("1.0.0-rc.1", "2026-12-01")])


class RequirementTest(unittest.TestCase):
    def test_caret_series(self):
        cases = {"0.1.6": "0.1.x (0.1.6 or later)", "0.2": "0.2.x", "0.2.0": "0.2.x", "^0.2.1": "0.2.x (0.2.1 or later)",
                 "1": "1.x", "1.4": "1.x (1.4 or later)", "0": "0.x", ">=0.1, <0.3": ">=0.1, <0.3"}
        for req, words in cases.items():
            with self.subTest(req=req):
                self.assertEqual(facts.describe_req(req), words)


class ReadFactsTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        (self.root / "crates/core").mkdir(parents=True)
        (self.root / "crates/laravel").mkdir(parents=True)
        (self.root / "Cargo.toml").write_text(WORKSPACE)
        (self.root / "crates/core/Cargo.toml").write_text(CORE)
        (self.root / "crates/laravel/Cargo.toml").write_text(ADAPTER)
        (self.root / "LICENSE").write_text("MIT License\n")
        (self.root / "CHANGELOG.md").write_text(RELEASED)
        self.go_published = {("github.com/bowerbird-si/laravel-go-demo", "0.2.0")}
        self.published: set[tuple[str, str]] = {("laravel-rust-demo", "0.2.0"), ("laravel-rust-demo-core", "0.2.0")}

    def tearDown(self):
        self.tmp.cleanup()

    def read(self, pkg: sync.Package) -> facts.Facts:
        return facts.read_facts(pkg, self.root, "https://oss.example/demo/docs/changelog/",
                                lambda path: f"https://github.com/{pkg.repo}/blob/{pkg.ref}/{path}",
                                registry=lambda name, version: (name, version) in self.published,
                                go_registry=lambda name, version: (name, version) in self.go_published)

    def test_released_rust_package(self):
        got = self.read(package())
        self.assertEqual((got.version, got.released), ("0.2.0", "2026-12-04"))
        self.assertEqual(got.framework, "laravel-rust 0.2.x")
        self.assertEqual((got.platform_label, got.platform), ("MSRV", "Rust 1.99 or later"))
        self.assertEqual(got.language, "Rust")
        labels = [link["label"] for link in got.links]
        self.assertEqual(labels, ["Repository", "crates.io", "docs.rs", "Changelog", "Report a vulnerability"])
        self.assertIn("https://docs.rs/laravel-rust-demo/0.2.0", [link["url"] for link in got.links])
        self.assertIn("Latest release: 0.2.0 (2026-12-04)", got.summary())

    def test_community_link_is_opt_in(self):
        self.assertNotIn("Community", [link["label"] for link in self.read(package()).links])
        links = self.read(package(community=True)).links
        self.assertEqual(links[-1], {"label": "Community", "url": facts.COMMUNITY_URL})
        config = tomllib.loads((sync.ROOT / "zola.toml").read_text())
        self.assertEqual(config["extra"]["community_url"], facts.COMMUNITY_URL)

    def test_released_app_links_to_docs_only_for_a_library(self):
        app = package(kind="app-port")
        links = {item["label"]: item["url"] for item in self.read(app).links}
        self.assertEqual(links["crates.io"], "https://crates.io/crates/laravel-rust-demo/0.2.0")
        self.assertNotIn("docs.rs", links)
        lib = self.root / "crates/core/src/lib.rs"
        lib.parent.mkdir()
        lib.touch()
        links = {item["label"]: item["url"] for item in self.read(app).links}
        self.assertEqual(links["docs.rs"], "https://docs.rs/laravel-rust-demo-core/0.2.0")

    def test_checked_per_artifact_licenses(self):
        path = self.root / "crates/core/Cargo.toml"
        path.write_text(CORE.replace("license.workspace = true", 'license = "MIT AND ISC"'))
        with self.assertRaisesRegex(facts.FactsError, "declares licence"):
            self.read(package())
        pkg = package(artifact_licenses={"laravel-rust-demo-core": "MIT AND ISC"})
        self.assertIn("MIT AND ISC", pkg.licence_label)
        self.assertEqual(self.read(pkg).version, "0.2.0")

    def test_independent_release_uses_each_members_own_version(self):
        path = self.root / "crates/core/Cargo.toml"
        path.write_text(CORE.replace("version.workspace = true", 'version = "0.3.0"'))
        (path.parent / "CHANGELOG.md").write_text(RELEASED.replace("0.2.0", "0.3.0"))
        (self.root / "crates/laravel/CHANGELOG.md").write_text(RELEASED)
        pkg = package(independent_crates=True, ecosystem="rust")
        self.published.remove(("laravel-rust-demo-core", "0.2.0"))
        with self.assertRaisesRegex(facts.FactsError, "core 0.3.0 is not on crates.io"):
            self.read(pkg)
        self.published.add(("laravel-rust-demo-core", "0.3.0"))
        self.assertEqual(self.read(pkg).artifact_versions,
                         {"laravel-rust-demo": "0.2.0", "laravel-rust-demo-core": "0.3.0"})
        (path.parent / "CHANGELOG.md").write_text(RELEASED)
        with self.assertRaisesRegex(facts.FactsError, "does not match its own release changelog"):
            self.read(pkg)

    def test_first_independent_release_does_not_require_a_released_sibling(self):
        (self.root / "CHANGELOG.md").write_text("## [Unreleased]\n")
        (self.root / "crates/core/CHANGELOG.md").write_text(RELEASED)
        self.published.remove(("laravel-rust-demo", "0.2.0"))
        got = self.read(package(independent_crates=True, ecosystem="rust"))
        self.assertEqual(got.artifact_versions, {"laravel-rust-demo-core": "0.2.0"})
        self.assertIn("https://crates.io/crates/laravel-rust-demo-core/0.2.0",
                      [link["url"] for link in got.links])

    def test_security_policy_is_linked_when_present(self):
        (self.root / ".github").mkdir()
        (self.root / ".github/SECURITY.md").write_text("# Security\n")
        got = self.read(package())
        self.assertEqual(got.links[-1], {"label": "Security policy",
                                         "url": f"https://github.com/bowerbird-si/laravel-rust-demo/blob/{SHA}/.github/SECURITY.md"})

    def test_contributing_guide_is_linked_when_present(self):
        (self.root / "CONTRIBUTING.md").write_text("# Contributing\n")
        got = self.read(package())
        self.assertIn({"label": "Contributing",
                       "url": f"https://github.com/bowerbird-si/laravel-rust-demo/blob/{SHA}/CONTRIBUTING.md"}, got.links)
        self.assertEqual([link["label"] for link in got.links][-2:], ["Contributing", "Report a vulnerability"])

    def test_unreleased_package_has_no_registry_links(self):
        (self.root / "CHANGELOG.md").write_text("## [Unreleased]\n")
        got = self.read(package(status="unreleased"))
        self.assertEqual(got.version, "")
        self.assertNotIn("crates.io", [link["label"] for link in got.links])
        self.assertIn("Latest release: none yet", got.summary())

    def test_contradictions_fail(self):
        cases = [
            ("unreleased with a release", package(status="unreleased"), None),
            ("released without one", package(), "## [Unreleased]\n"),
            ("licence", package(license="Apache-2.0"), None),
            ("missing artifact", package(artifacts=["laravel-rust-demo", "laravel-rust-demo-extra"]), None),
            ("manifest version", package(), "## [0.3.0] - 2026-12-05\n"),
        ]
        for name, pkg, changelog in cases:
            with self.subTest(name=name):
                (self.root / "CHANGELOG.md").write_text(changelog or RELEASED)
                with self.assertRaises(facts.FactsError):
                    self.read(pkg)

    def test_publish_settings(self):
        root = {"workspace": {"package": {"publish": False}}}
        cases = [({}, True), ({"publish": True}, True), ({"publish": ["crates-io"]}, True), ({"publish": False}, False),
                 ({"publish": []}, False), ({"publish": {"workspace": True}}, False)]
        for package_table, published in cases:
            with self.subTest(package=package_table):
                self.assertEqual(facts.cargo_published({"package": package_table}, root), published)

    def test_unpublished_artifact_fails(self):
        (self.root / "crates/core/Cargo.toml").write_text(CORE + "publish = false\n")
        with self.assertRaisesRegex(facts.FactsError, "publish = false"):
            self.read(package())

    def test_trust_line_is_the_owners_call(self):
        # trust_line is shown whenever it is set; the site applies no conditions of its own.
        (self.root / "CHANGELOG.md").write_text("## [Unreleased]\n")
        self.assertEqual(self.read(package(status="unreleased", trust_line=True)).version, "")

    def test_go_registry_falls_back_to_the_checksum_database(self):
        def fake(answers):
            seen = []
            def status(url, what):
                seen.append(url)
                return answers["sum" if "sum.golang.org" in url else "proxy"]
            return status, seen
        status, seen = fake({"proxy": 200, "sum": 404})
        self.assertTrue(facts.go_proxy_has("github.com/Bowerbird-SI/demo", "0.1.0", status))
        self.assertEqual(seen, ["https://proxy.golang.org/github.com/!bowerbird-!s!i/demo/@v/v0.1.0.info"])
        status, seen = fake({"proxy": 404, "sum": 200})  # a stale cached 404 at a proxy edge
        self.assertTrue(facts.go_proxy_has("github.com/x/demo", "0.1.0", status))
        self.assertEqual(seen[-1], "https://sum.golang.org/lookup/github.com/x/demo@v0.1.0")
        status, _ = fake({"proxy": 404, "sum": 404})
        self.assertFalse(facts.go_proxy_has("github.com/x/demo", "0.1.0", status))

    def test_release_missing_from_registry_fails(self):
        self.published.discard(("laravel-rust-demo-core", "0.2.0"))
        with self.assertRaisesRegex(facts.FactsError, "not on crates.io"):
            self.read(package())

    def test_missing_licence_file_fails(self):
        (self.root / "LICENSE").unlink()
        with self.assertRaisesRegex(facts.FactsError, "LICENSE"):
            self.read(package())

    def test_exact_framework_pin_in_a_crate(self):
        (self.root / "crates/laravel/Cargo.toml").write_text(ADAPTER.replace(
            "laravel-rust = { workspace = true }", 'laravel-rust = { version = "0.1.6", default-features = false }'))
        self.assertEqual(self.read(package()).framework, "laravel-rust 0.1.x (0.1.6 or later)")

    def test_renamed_framework_dependency(self):
        for line in ['laravel = { package = "laravel-rust", version = "0.2", default-features = false }',
                     'laravel = { workspace = true }']:
            with self.subTest(line=line):
                (self.root / "Cargo.toml").write_text(WORKSPACE.replace(
                    'laravel-rust = { version = "0.2", default-features = false }',
                    'laravel = { package = "laravel-rust", version = "0.2", default-features = false }'))
                (self.root / "crates/laravel/Cargo.toml").write_text(ADAPTER.replace(
                    "laravel-rust = { workspace = true }", line))
                self.assertEqual(self.read(package()).framework, "laravel-rust 0.2.x")

    def test_go_module(self):
        (self.root / "go.mod").write_text("module github.com/bowerbird-si/laravel-go-demo\n\ngo 1.23\n")
        got = self.read(package(ecosystem="go", artifacts=["github.com/bowerbird-si/laravel-go-demo"]))
        self.assertEqual((got.platform_label, got.platform), ("Go", "Go 1.23 or later"))
        self.assertIn("https://pkg.go.dev/github.com/bowerbird-si/laravel-go-demo@v0.2.0",
                      [link["url"] for link in got.links])

    def test_go_module_mismatch(self):
        (self.root / "go.mod").write_text("module github.com/example/other\n")
        with self.assertRaisesRegex(facts.FactsError, "go.mod declares module"):
            self.read(package(ecosystem="go", artifacts=["github.com/bowerbird-si/laravel-go-demo"]))

    def test_laravel_go_requirements(self):
        for requirement in ("require go.laravel.com v1.2.3",
                            "require (\n\tgo.laravel.com v1.2.3 // indirect\n)"):
            with self.subTest(requirement=requirement):
                (self.root / "go.mod").write_text("module github.com/bowerbird-si/laravel-go-demo\n" + requirement)
                got = self.read(package(ecosystem="laravel-go", artifacts=["github.com/bowerbird-si/laravel-go-demo"]))
                self.assertEqual(got.language, "Go")
                self.assertEqual(got.framework, "go.laravel.com v1.2.3 or later")

    def test_go_release_missing_from_proxy(self):
        (self.root / "go.mod").write_text("module github.com/bowerbird-si/laravel-go-demo\n")
        self.go_published.clear()
        with self.assertRaisesRegex(facts.FactsError, "not on the Go module proxy"):
            self.read(package(ecosystem="go", artifacts=["github.com/bowerbird-si/laravel-go-demo"]))

    def test_go_proxy_escaping(self):
        self.assertEqual(facts.escape_go_module("github.com/Example/HTTP/v2"), "github.com/!example/!h!t!t!p/v2")


if __name__ == "__main__":
    unittest.main()
