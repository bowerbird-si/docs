"""Tests for catalogue links from package manifests and kit metadata.
Copyright (c) Bowerbird SI.
"""

import sys
import tempfile
import tomllib
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))

import facts
import postbuild
import sync


def package(slug, repo, ecosystem="laravel-rust", *artifacts):
    return sync.Package(slug=slug, repo=f"bowerbird-si/{repo}", name=repo, title=f"{repo} tools",
                        ecosystem=ecosystem, artifacts=list(artifacts) or [repo], summary="", ref="",
                        docs_dir="docs", status="unreleased", license="MIT", based_on=[],
                        used_in_bowerbird=False, trust_line=False)


def rows(packages, **overrides):
    inputs = {p.slug: overrides.get(p.slug, sync.RelationInputs()) for p in packages}
    return sync.resolve_relations(packages, inputs)


class ResolveRelationsTest(unittest.TestCase):
    def test_twin_precedence_and_missing_twin(self):
        packages = [
            package("rust-sample", "laravel-rust-sample"),
            package("go-sample", "laravel-go-sample", "laravel-go"),
            package("rust-widget", "fancy-widget"),
            package("go-widget-standalone", "widget-go", "laravel-go"),
            package("fallback", "rust-shape"),
            package("go-fallback", "go-shape", "laravel-go"),
            package("missing", "laravel-rust-missing"),
        ]
        output = rows(packages, **{
            "rust-sample": sync.RelationInputs(twin_repo="bowerbird-si/widget-go"),
            "rust-widget": sync.RelationInputs(twin_repo="bowerbird-si/widget-go"),
            "go-widget-standalone": sync.RelationInputs(twin_repo="bowerbird-si/fancy-widget"),
            "missing": sync.RelationInputs(twin_repo="bowerbird-si/unlisted"),
        })
        pairs = {"rust-sample": "go-sample", "rust-widget": "go-widget-standalone", "fallback": "go-fallback"}
        for left, right in pairs.items():
            self.assertEqual([(r["kind"], r["slug"]) for r in output[left]], [("twin", right)])
            self.assertEqual([(r["kind"], r["slug"]) for r in output[right]], [("twin", left)])
            self.assertEqual(output[left][0]["label"], "The same package for Laravel for Go")
            self.assertEqual(output[right][0]["label"], "The same package for Laravel for Rust")
        self.assertEqual(output["missing"], [])

    def test_cargo_dependencies_from_workspace_and_crates(self):
        with tempfile.TemporaryDirectory() as tmp:
            checkout = Path(tmp)
            (checkout / "Cargo.toml").write_text("""
[workspace]
members = ["packages/examples/runner"]

[workspace.dependencies]
workspace-lib = "1"
renamed-in-workspace = { package = "workspace-target", version = "1" }
""")
            member = checkout / "packages/examples/runner"
            member.mkdir(parents=True)
            (member / "Cargo.toml").write_text("""
[package]
name = "sample-runner"

[dependencies]
regular = "1"
renamed = { package = "renamed-target", version = "1" }
renamed-in-workspace.workspace = true
sample-lib = { path = "../../sample-lib" }

[dev-dependencies]
dev-only = "1"

[build-dependencies]
build-only = "1"
""")
            example = checkout / "examples/consumer"
            example.mkdir(parents=True)
            (example / "Cargo.toml").write_text('[package]\nname = "consumer"\npublish = false\n\n[dependencies]\nexample-only = "1"\n')
            cached = checkout / "target/examples"
            cached.mkdir(parents=True)
            (cached / "Cargo.toml").write_text('[dependencies]\ncache-only = "1"\n')
            dependencies = set()
            facts.cargo_manifests(checkout, dependencies=dependencies)
        # Declared in [workspace.dependencies] but used by no published crate: workspace-lib. Unpublished
        # crates (publish = false, e.g. examples): example-only. Neither counts.
        self.assertEqual(dependencies, {"workspace-target", "regular", "renamed-target", "sample-lib"})
        packages = [
            package("example", "sample-repo", "rust", "sample-lib"),
            package("common", "common-repo", "rust", "regular", "renamed-target"),
            package("helpers", "helper-repo", "rust", "workspace-target"),
        ]
        output = rows(packages, example=sync.RelationInputs(dependencies=dependencies))
        self.assertEqual([(r["kind"], r["slug"]) for r in output["example"]],
                         [("depends_on", "common"), ("depends_on", "helpers")])
        self.assertEqual([(r["kind"], r["slug"]) for r in output["common"]], [("used_by", "example")])
        self.assertEqual([(r["kind"], r["slug"]) for r in output["helpers"]], [("used_by", "example")])

    def test_go_direct_requires_and_longest_segment_prefix(self):
        with tempfile.TemporaryDirectory() as tmp:
            checkout = Path(tmp)
            (checkout / "go.mod").write_text("""
module example.invalid/consumer

require example.invalid/tools-extra v1.0.0
require example.invalid/standalone v1.0.0 // another comment
require (
    example.invalid/tools/nested/v2 v2.0.0
    example.invalid/transitive v1.0.0 // indirect
)
""")
            dependencies = set()
            directives = facts.go_mod_directives(checkout, dependencies=dependencies)
        self.assertEqual(dependencies, {"example.invalid/tools-extra", "example.invalid/tools/nested/v2",
                                        "example.invalid/standalone"})
        self.assertIn(["example.invalid/transitive", "v1.0.0"], directives["require"])
        packages = [
            package("consumer", "consumer", "go", "example.invalid/consumer"),
            package("tools", "tools", "go", "example.invalid/tools"),
            package("nested", "nested", "go", "example.invalid/tools/nested"),
            package("transitive", "transitive", "go", "example.invalid/transitive"),
        ]
        output = rows(packages, consumer=sync.RelationInputs(dependencies=dependencies))
        self.assertEqual([(r["kind"], r["slug"]) for r in output["consumer"]], [("depends_on", "nested")])
        self.assertEqual([(r["kind"], r["slug"]) for r in output["nested"]], [("used_by", "consumer")])
        self.assertEqual(output["tools"], [])
        self.assertEqual(output["transitive"], [])

    def test_curated_rows_map_repositories_skip_unlisted_and_win_over_dependencies(self):
        packages = [
            package("weather", "laravel-rust-weather"),
            package("go-weather", "laravel-go-weather", "laravel-go"),
            package("data", "weather-datasets", "rust", "weather-data"),
            package("maps", "weather-maps", "rust", "maps-core"),
            package("solar", "forecaster-solar", "rust", "solar-forecast"),
            package("client", "forecaster-client", "rust", "forecast-client"),
        ]
        metadata = tomllib.loads("""
[[readme.related]]
package = "weather-maps"
why = "Draws a map from the forecast"

[[readme.related]]
package = "not-in-the-catalogue"
why = "Never makes it to the built site"

[[readme.related]]
package = "weather-datasets"
why = "Loads weather data for forecasts"
""")
        inputs = sync.parse_readme_relations(metadata["readme"], packages[0].repo, "kit.toml [readme]")
        inputs.dependencies.update({"weather-data", "solar-forecast"})
        output = rows(packages, weather=inputs,
                      maps=sync.RelationInputs(dependencies={"laravel-rust-weather"}),
                      client=sync.RelationInputs(dependencies={"laravel-rust-weather"}))
        self.assertEqual([(r["kind"], r["slug"], r["label"]) for r in output["weather"]], [
            ("twin", "go-weather", "The same package for Laravel for Go"),
            ("related", "maps", "Draws a map from the forecast"),
            ("related", "data", "Loads weather data for forecasts"),
            ("depends_on", "solar", "This package depends on it"),
            ("used_by", "client", "Depends on this package"),
        ])
        self.assertEqual([(r["kind"], r["slug"]) for r in output["data"]], [("used_by", "weather")])
        self.assertIn("[weather-maps · weather-maps tools](https://example.invalid/maps/) — Draws a map",
                      postbuild.related_markdown(output["weather"], "https://example.invalid"))

    def test_declared_twin_links_back(self):
        packages = [package("engine", "rusty-engine"), package("go-engine", "go-engine-port", "go")]
        output = rows(packages, **{"go-engine": sync.RelationInputs(twin_repo="bowerbird-si/rusty-engine")})
        self.assertEqual([(r["kind"], r["slug"]) for r in output["go-engine"]][:1], [("twin", "engine")])
        self.assertEqual([(r["kind"], r["slug"]) for r in output["engine"]][:1], [("twin", "go-engine")])

    def test_reverse_curated_rows_and_capitalised_why(self):
        packages = [package("core", "core-engine"), package("icons", "core-icons"), package("forms", "core-forms")]
        output = rows(packages,
                      icons=sync.RelationInputs(related=[("bowerbird-si/core-engine", "engine that renders the icons")]),
                      forms=sync.RelationInputs(related=[("bowerbird-si/core-engine", "Engine for form views")],
                                                dependencies={"core-engine"}))
        # The companion's own row keeps its text, capitalised for display.
        self.assertEqual([(r["kind"], r["label"]) for r in output["icons"]],
                         [("related", "Engine that renders the icons")])
        # The core package lists both companions: forms once (as a dependant), icons as a reverse curated link.
        self.assertEqual([(r["kind"], r["slug"], r["label"]) for r in output["core"]], [
            ("used_by", "forms", "Depends on this package"),
            ("related_by", "icons", "Works with this package"),
        ])

    def test_curated_row_cannot_repeat_slug_fallback_twin(self):
        packages = [package("square", "squared"), package("go-square", "go-squared", "go")]
        with self.assertRaisesRegex(sync.SyncError, "duplicates the language twin"):
            rows(packages, square=sync.RelationInputs(related=[("bowerbird-si/go-squared", "Other implementation")]))


class ValidateRelationsTest(unittest.TestCase):
    def test_kit_constraints(self):
        def row(package="extra-tools", why="Optional support for weather data"):
            return {"package": package, "why": why}

        cases = [
            ({"related": [row(str(i)) for i in range(7)]}, "at most 6"),
            ({"related": [row(why="x" * 81)]}, "longer than 80"),
            ({"related": [row(why="Has punctuation. ")]}, "end with a period"),
            ({"related": [row(why="[link](target)")]}, "plain text"),
            ({"related": [row(why="Two lines\n")]}, "plain text"),
            ({"related": [row(why="- Leading hyphen")]}, "no leading hyphen"),
            ({"related": [row(why="See www.example.invalid for more")]}, "must not contain a link"),
            ({"related": [row(why="Uses `code` spans")]}, "plain text"),
            ({"related": [row(), row("Extra-Tools")]}, "duplicates a related package"),
            ({"related": [row("laravel-rust-forecast")]}, "refer to this package"),
            ({"related": [row("laravel-go-forecast")]}, "duplicates the language twin"),
            ({"twin": "other-forecast", "related": [row("other-forecast")]}, "duplicates the language twin"),
            ({"related": [row("bowerbird-si/repo-name")]}, "must be a bowerbird-si repository name"),
            ({"twin": "laravel-rust-forecast"}, "cannot refer to this package"),
            ({"twin": "https://example.invalid/repo"}, "must be a bowerbird-si repository name"),
        ]
        for data, error in cases:
            with self.subTest(data=data), self.assertRaisesRegex(sync.SyncError, error):
                sync.parse_readme_relations(data, "bowerbird-si/laravel-rust-forecast", "kit.toml [readme]")

    def test_check_rejects_references_outside_production_catalogue(self):
        manifest = {
            "packages": [{"slug": "source", "source": "public"}, {"slug": "draft", "source": "overlay"}],
            "package_relations": {"source": [{"slug": "draft"}]},
        }
        self.assertEqual(postbuild.check_package_relations(manifest, production=False), [])
        self.assertEqual(postbuild.check_package_relations(manifest, production=True),
                         ["source: related package draft is not listed in this build"])
        manifest["package_relations"]["source"] = [{"slug": "unknown"}]
        self.assertEqual(postbuild.check_package_relations(manifest, production=True),
                         ["source: related package unknown is not listed in this build"])


if __name__ == "__main__":
    unittest.main()
