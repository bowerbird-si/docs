"""Unit tests for scripts/sync.py: anchors, link rewriting, navigation and catalog validation.

    python3 -m unittest discover -s tests
"""

from __future__ import annotations

import io
import json
import re
import subprocess
import sys
import tempfile
import tomllib
import unittest
from contextlib import redirect_stdout
from dataclasses import replace
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "scripts"))

import names  # noqa: E402
import sync  # noqa: E402
from parity_fixture import KIT_CONFIG, make_kit, make_port

SHA = "a" * 40


def package(*, allow_local: bool = False, **overrides) -> sync.Package:
    fields = dict(
        slug="demo", name="laravel-rust-demo", title="Demo", summary="A demo package.",
        repo="bowerbird-si/laravel-rust-demo", ref=SHA, docs_dir="docs", ecosystem="laravel-rust",
        artifacts=["laravel-rust-demo"],
        status="unreleased", license="MIT",
        based_on=[{"name": "Demo", "url": "https://github.com/example/demo", "role": "Everything."}],
        used_in_bowerbird=False, trust_line=False, maintenance="active",
    )
    fields.update(overrides)
    return sync.parse_package(fields, "test package", "public", allow_local=allow_local)


class InlineHtmlTest(unittest.TestCase):
    def test_code_spans_are_kept_and_the_rest_is_escaped(self):
        self.assertEqual(sync.inline_html("Rust's `format!(\"{:.2}\", 1.005)` prints <b>1.00</b>"),
                         "Rust's <code>format!(\"{:.2}\", 1.005)</code> prints 1.00")
        self.assertEqual(sync.inline_html("Write `{{ x|f }}` & see [the docs](a.md), **bold**."),
                         "Write <code>{{ x|f }}</code> &amp; see the docs, bold.")
        self.assertEqual(sync.inline_html("`<script>` stays text"), "<code>&lt;script&gt;</code> stays text")

    def test_links_whose_text_is_code_keep_the_code(self):
        self.assertEqual(sync.inline_html("Port of [`a/b`](https://example.com/a/b): data."),
                         "Port of <code>a/b</code>: data.")
        self.assertEqual(sync.inline_html("See ![logo](l.png)[the `x` docs](x.md)."),
                         "See the <code>x</code> docs.")
        self.assertEqual(sync.inline_html("Literal `[a](b)` stays"), "Literal <code>[a](b)</code> stays")


class PageTitleTest(unittest.TestCase):
    def test_titles_fit_and_keep_the_ported_package(self):
        pkg = package(name="laravel-rust-disposable-domains", title="Disposable email domains")
        self.assertEqual(sync.page_title(pkg, "Rust port of rinvex/countries", "rinvex/countries"),
                         "laravel-rust-disposable-domains: Rust port of rinvex/countries")
        long = sync.page_title(pkg, "Rust port of propaganistas/laravel-disposable-email",
                               "propaganistas/laravel-disposable-email")
        self.assertEqual(long, "laravel-rust-disposable-domains: Rust port of laravel-disposable-email")
        self.assertLessEqual(len(long), sync.TITLE_LIMIT)
        self.assertTrue(sync.page_title(pkg, "", "").startswith("laravel-rust-disposable-domains: Disposable email domains"))


    def test_github_upstream_title_drops_host_and_owner_only_when_needed(self):
        pkg = package(name="sample-app")
        short = "github.com/example/wiki"
        self.assertEqual(sync.page_title(pkg, f"Rust port of {short}", short), f"sample-app: Rust port of {short}")
        long = "github.com/example-organization-with-a-long-name/handbook-server"
        self.assertEqual(sync.page_title(pkg, f"Rust port of {long}", long), "sample-app: Rust port of handbook-server")


class AppPortTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.checkout = self.root / "sample-app"
        self.kit = self.root / "kit"
        self.checkout.mkdir()
        self.package = package(name="sample-app", status="unreleased", maintenance="active",
                               artifacts=["sample-app"], summary="Use this fixture to explore a port of a wiki application.")
        self.package.catalog_claims.clear()

    def test_kind_is_only_read_from_the_kit(self):
        config = self.checkout / "kit.toml"
        parity = self.checkout / "parity.toml"
        for kind in ("port", "app-port", "original", "unknown"):
            for has_parity in (True, False):
                with self.subTest(kind=kind, has_parity=has_parity):
                    base = KIT_CONFIG.format(ref=SHA, name="sample-app", slug="demo")
                    config.write_text(base.replace('kind = "port"', f'kind = "{kind}"')
                                      .replace("laravel = false", "laravel = true"))
                    if has_parity:
                        parity.touch()
                    else:
                        parity.unlink(missing_ok=True)
                    if kind == "unknown" or has_parity != (kind != "original"):
                        with self.assertRaises(sync.SyncError):
                            sync.package_kit_metadata(self.package, self.checkout, local_check=True)
                    else:
                        pkg, pin, _ = sync.package_kit_metadata(self.package, self.checkout, local_check=True)
                        self.assertEqual((pkg.kind, pin), (kind, SHA if has_parity else ""))
        with self.assertRaisesRegex(sync.SyncError, "unknown keys"):
            package(kind="app-port")

    def test_build_keeps_exact_github_pin_and_carries_kind(self):
        make_port(self.checkout, make_kit(self.kit), "sample-app", "demo", kind="app-port")
        (self.checkout / "docs").mkdir()
        (self.checkout / "docs/index.md").write_text("# Sample app\n\nA fixture for serving documentation from a sample wiki.\n")
        (self.checkout / "Cargo.toml").write_text('[package]\nname = "sample-app"\nversion = "0.1.0"\nlicense = "MIT"\n')
        (self.checkout / "LICENSE").write_text("MIT License\n")
        content = self.root / "content"
        built = sync.build_package(self.package, self.checkout, "https://example.invalid", content_root=content,
                                   build_root=self.root / "build", kit_dir=self.kit, check_registry=False)
        self.assertEqual(built["kind"], "app-port")
        self.assertEqual(built["port_of"], "Rust port of github.com/example/wiki")
        self.assertTrue(built["pages"][0]["description"].startswith(built["port_of"]))
        self.assertTrue(json.loads(built["parity_badge"])["message"].endswith("github.com/example/wiki v2.0"))
        home = tomllib.loads((content / "demo/_index.md").read_text().split("+++")[1])["extra"]
        docs = tomllib.loads((content / "demo/docs/_index.md").read_text().split("+++")[1])["extra"]
        self.assertEqual(home["kind"], docs["kind"])
        self.assertEqual(home["kind"], "app-port")
        self.assertEqual(home["artifacts_label"], "Application")
        self.assertEqual(home["parity"]["package"], "github.com/example/wiki")
        self.assertEqual(home["parity"]["version"], "v2.0")
        self.assertEqual(home["parity"]["url"], "https://github.com/example/wiki")
        self.assertEqual(home["parity"]["commit"], "aaaaaaaaaaaa")
        description = tomllib.loads((content / "demo/_index.md").read_text().split("+++")[1])["description"]
        self.assertTrue(description.startswith("Rust port of github.com/example/wiki: "), description)

    def test_tagline_that_already_names_the_port_is_not_prefixed_again(self):
        make_port(self.checkout, make_kit(self.kit), "sample-app", "demo", kind="app-port")
        (self.checkout / "docs").mkdir()
        (self.checkout / "docs/index.md").write_text("# Sample app\n\nA fixture for serving documentation from a sample wiki.\n")
        (self.checkout / "docs/home.toml").write_text(
            'tagline = "Rust port of github.com/example/wiki: serve documentation from a sample wiki."\n')
        (self.checkout / "Cargo.toml").write_text('[package]\nname = "sample-app"\nversion = "0.1.0"\nlicense = "MIT"\n')
        (self.checkout / "LICENSE").write_text("MIT License\n")
        content = self.root / "content"
        sync.build_package(self.package, self.checkout, "https://example.invalid", content_root=content,
                           build_root=self.root / "build", kit_dir=self.kit, check_registry=False)
        description = tomllib.loads((content / "demo/_index.md").read_text().split("+++")[1])["description"]
        self.assertEqual(description.count("Rust port of"), 1, description)


class KitLicenceTest(unittest.TestCase):
    """Go has no manifest licence, so a Go package's kit.toml licence must match the catalogue."""

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.checkout = Path(tmp.name)
        (self.checkout / "parity.toml").touch()

    def metadata(self, language: str, licence: str | None, catalogue: str):
        config = (KIT_CONFIG.format(ref=SHA, name="laravel-x-demo", slug="demo")
                  .replace('language = "rust"', f'language = "{language}"')
                  .replace("laravel = false", "laravel = true"))
        if licence is not None:
            config = config.replace('kind = "port"', f'kind = "port"\nlicense = "{licence}"')
        (self.checkout / "kit.toml").write_text(config)
        pkg = package(name="laravel-x-demo", ecosystem=f"laravel-{language}", license=catalogue,
                      status="unreleased", maintenance="active")
        pkg.catalog_claims.clear()
        return sync.package_kit_metadata(pkg, self.checkout, local_check=True)

    def test_go_kit_licence_must_match_the_catalogue(self):
        self.metadata("go", "MIT AND CC-BY-4.0", "MIT AND CC-BY-4.0")
        with self.assertRaisesRegex(sync.SyncError, r"license is 'MIT AND CC-BY-4.0', the catalogue 'MIT'"):
            self.metadata("go", "MIT AND CC-BY-4.0", "MIT")

    def test_without_a_kit_licence_the_licence_file_still_decides(self):
        self.metadata("go", None, "MIT")

    def test_rust_licences_come_from_cargo(self):
        self.metadata("rust", "MIT AND CC-BY-4.0", "MIT")

    def test_kit_licence_must_be_a_non_empty_string(self):
        with self.assertRaisesRegex(sync.SyncError, "non-empty string"):
            self.metadata("go", " ", "MIT")


class GithubSlugTest(unittest.TestCase):
    def slug(self, *texts: str) -> list[str]:
        seen: dict[str, int] = {}
        return [sync.github_slug(sync.heading_text(t), seen) for t in texts]

    def test_matches_github(self):
        self.assertEqual(self.slug("Relative time with `diff_for_humans`"), ["relative-time-with-diff_for_humans"])
        self.assertEqual(self.slug("What's new?"), ["whats-new"])
        self.assertEqual(self.slug("C++ & Rust"), ["c--rust"])
        self.assertEqual(self.slug("Hello 👋 World"), ["hello--world"])
        self.assertEqual(self.slug("Ünïcödé Straße"), ["ünïcödé-straße"])
        self.assertEqual(self.slug("[Linked](https://example.com) **bold** title"), ["linked-bold-title"])
        self.assertEqual(self.slug("`Str::slug` and `Str::ascii`"), ["strslug-and-strascii"])

    def test_repeated_headings(self):
        self.assertEqual(self.slug("Foo", "Foo", "Foo-1", "Foo"), ["foo", "foo-1", "foo-1-1", "foo-2"])


class RewriteTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        root = Path(self.tmp.name)
        (root / "docs").mkdir()
        (root / "src").mkdir()
        (root / "docs/index.md").write_text("# Demo\n")
        (root / "docs/guide.md").write_text("# Guide\n")
        (root / "docs/img.png").write_bytes(b"png")
        (root / "README.md").write_text("# Readme\n")
        (root / "src/lib.rs").write_text("")
        self.rewriter = sync.Rewriter(package(), root, "https://oss.example", {
            "docs/index.md": "", "docs/guide.md": "guide",
        })

    def tearDown(self):
        self.tmp.cleanup()

    def line(self, text: str, absolute: bool = False) -> str:
        return self.rewriter.rewrite_line(text, "docs/index.md", absolute)

    def test_pages_and_fragments(self):
        self.assertEqual(self.line("See [the guide](guide.md#setup)."), "See [the guide](@/demo/docs/guide.md#setup).")
        self.assertEqual(self.line("[x](guide.md)", absolute=True), "[x](https://oss.example/demo/docs/guide/)")
        self.assertEqual(self.line("[x](index.md)"), "[x](@/demo/docs/_index.md)")

    def test_outside_docs_goes_to_github_at_the_pin(self):
        self.assertEqual(self.line("[r](../README.md#install)"),
                         f"[r](https://github.com/bowerbird-si/laravel-rust-demo/blob/{SHA}/README.md#install)")
        self.assertEqual(self.line("[s](../src/)"),
                         f"[s](https://github.com/bowerbird-si/laravel-rust-demo/tree/{SHA}/src)")

    def test_assets_are_served(self):
        self.assertEqual(self.line("![i](img.png)"), "![i](@/demo/docs/img.png)")
        self.assertEqual(self.rewriter.assets, {"img.png"})

    def test_code_spans_and_external_links_are_untouched(self):
        self.assertEqual(self.line("`[x](guide.md)` and [e](https://example.com)"),
                         "`[x](guide.md)` and [e](https://example.com)")

    def test_link_text_with_code(self):
        self.assertEqual(self.line("| [`guide`](guide.md) |"), "| [`guide`](@/demo/docs/guide.md) |")

    def test_reference_definitions(self):
        self.assertEqual(self.line("[guide]: guide.md"), "[guide]: @/demo/docs/guide.md")

    def test_errors(self):
        self.line("[m](mailto:someone@example.com)")
        self.line("[b](missing.md)")
        self.line("[u](../docs-unlisted.md)")
        self.line("[e](../../outside.md)")
        self.assertEqual(len(self.rewriter.errors), 4, self.rewriter.errors)

    def convert(self, body: str) -> sync.Doc:
        doc = sync.Doc(rel="docs/index.md", page="")
        self.rewriter.convert(f"# Demo\n\n{body}", doc)
        return doc

    def test_wrapped_links_preserve_breaks_in_both_outputs(self):
        doc = self.convert("See [the guide](guide.md) for examples and [the\n"
                           "overview](index.md) for details.\n\n"
                           '![An example\nimage](img.png "caption")\n')
        self.assertEqual(doc.zola_body, "See [the guide](@/demo/docs/guide.md) for examples and [the\n"
                         "overview](@/demo/docs/_index.md) for details.\n\n"
                         '![An example\nimage](@/demo/docs/img.png "caption")\n')
        self.assertEqual(doc.twin_body, "See [the guide](https://oss.example/demo/docs/guide/) for examples and [the\n"
                         "overview](https://oss.example/demo/docs/) for details.\n\n"
                         '![An example\nimage](https://oss.example/demo/docs/img.png "caption")\n')
        self.assertEqual(self.rewriter.assets, {"img.png"})
        self.assertEqual(self.rewriter.errors, [])

    def test_wrapped_link_to_missing_page_is_reported_at_its_source(self):
        self.convert("See [the missing\npage](missing.md).\n")
        self.assertIn("docs/index.md: link to docs/missing.md", self.rewriter.errors[0])

    def test_wrapped_links_in_code_are_left_alone(self):
        body = ("A code span `[a\nb](missing.md)` stays literal.\n\n"
                "```\n[a\nb](missing.md)\n```\n\n"
                "> ```\n> [a\n> b](missing.md)\n> ```\n")
        doc = self.convert(body)
        self.assertEqual(doc.zola_body, body)
        self.assertEqual(doc.twin_body, body)
        self.assertEqual(self.rewriter.errors, [])

    def test_wrapped_code_can_be_part_of_a_link_label(self):
        doc = self.convert("See [the `[inline\ncode](x)` guide](guide.md).\n")
        self.assertEqual(doc.zola_body, "See [the `[inline\ncode](x)` guide](@/demo/docs/guide.md).\n")
        self.assertEqual(self.rewriter.errors, [])

    def test_links_do_not_span_block_boundaries_or_split_the_target(self):
        body = ("See [the\n \nother](missing.md).\n\n"
                "- [First item\n- second item](missing.md)\n\n"
                "| [First row |\n| second row](missing.md) |\n\n"
                "[Opening bracket\n\n## Section\nclosing bracket](missing.md).\n\n"
                "[Link]\n(missing.md) and [link](missing\n.md).\n")
        doc = self.convert(body)
        self.assertEqual(doc.zola_body, body.replace("## Section", "## Section {#section}"))
        self.assertEqual(doc.twin_body, body)
        self.assertEqual(self.rewriter.errors, [])


class ConvertTest(unittest.TestCase):
    def test_title_description_ids_and_fences(self):
        with tempfile.TemporaryDirectory() as tmp:
            rewriter = sync.Rewriter(package(), Path(tmp), "https://oss.example", {})
            doc = sync.Doc(rel="docs/x.md", page="x")
            rewriter.convert(
                "# Title here\n\nFirst `paragraph` line,\nsecond line.\n\n## Section {#custom}\n\n"
                "```rust,ignore\nlet x = \"{{ y }}\";\n# not a heading\n```\n\n## `Str::slug`\n\n```text\nplain\n```\n",
                doc,
            )
            self.assertEqual(doc.title, "Title here")
            self.assertEqual(doc.description, "First paragraph line, second line.")
            self.assertIn("## Section {#custom}", doc.zola_body)
            self.assertIn("## `Str::slug` {#strslug}", doc.zola_body)
            self.assertIn("```rust\nlet x = \"{{ y }}\";\n# not a heading\n```", doc.zola_body)
            self.assertIn("```\nplain\n```", doc.zola_body)
            self.assertNotIn("{#", doc.twin_body)
            self.assertEqual(rewriter.errors, [])


class PersonalNameSyncTest(unittest.TestCase):
    def test_a_personal_name_in_package_docs_fails(self):
        test_list = frozenset({names.digest("placeholder")})
        with tempfile.TemporaryDirectory() as tmp, mock.patch.object(names, "blocked", lambda: test_list):
            rewriter = sync.Rewriter(package(), Path(tmp), "https://oss.example", {})
            rewriter.convert("# Title\n\n```text\nThanks to Jane Placeholder\n```\n", sync.Doc(rel="docs/x.md", page="x"))
            self.assertTrue(any("personal name" in e for e in rewriter.errors), rewriter.errors)


class NavigationTest(unittest.TestCase):
    def test_index_without_h2s_keeps_the_flat_link_order(self):
        index = "# Demo\n\n| [b](b.md) | [a](a.md#top) |\n\n```\n## Example\n[c](c.md)\n```\n[b again](b.md)\n"
        self.assertEqual(sync.nav_groups(index, "docs", {"docs/a.md", "docs/b.md", "docs/c.md"}),
                         (False, [("", ["docs/b.md", "docs/a.md"])]))

    def test_groups_follow_h2s_and_only_the_first_link_to_each_page_counts(self):
        index = ("# Demo\n[a](a.md)\n"
                 "## **Basics** for `demo` {#basics}\n[b](b.md)\n### Setup\n[c](c.md)\n"
                 "## Empty\n[b again](b.md#setup) and [external](https://example.invalid)\n"
                 "## [Recipes](https://example.invalid) & tips ##\n[d](d.md) and [a again](a.md)\n")
        available = {f"docs/{page}.md" for page in "abcd"}
        self.assertEqual(sync.nav_groups(index, "docs", available), (True, [
            ("", ["docs/a.md"]),
            ("Basics for <code>demo</code>", ["docs/b.md", "docs/c.md"]),
            ("Recipes &amp; tips", ["docs/d.md"]),
        ]))

    def test_wrapped_links_are_ordered_within_their_heading_group(self):
        index = ("# Demo\n\n## Basics\n- [First\n  page](a.md)\n"
                 "- [Second](b.md)\n- `[Code\n  sample](c.md)`\n"
                 "## Reference\n[Third\npage](c.md)\n")
        self.assertEqual(sync.nav_groups(index, "docs", {"docs/a.md", "docs/b.md", "docs/c.md"}),
                         (True, [("Basics", ["docs/a.md", "docs/b.md"]), ("Reference", ["docs/c.md"])]))

    def test_h2s_without_new_links_make_no_empty_groups(self):
        index = "# Demo\n[a](a.md)\n## Reference\n[a again](a.md)\n"
        self.assertEqual(sync.nav_groups(index, "docs", {"docs/a.md"}), (True, [("", ["docs/a.md"])]))


class SectionNavigationTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.checkout = self.root / "fixture"
        self.content = self.root / "content"
        self.build_root = self.root / "build"
        self.package = package(ecosystem="tool")
        self.base = "https://example.invalid"
        self.write("LICENSE", "MIT License\n")
        self.write("docs/index.md", self.doc("Fixture", """
## Start here

[Setup](setup.md)
[Guide
overview](<guide/index.md>)

## More

[Examples](examples/)
[Reference](reference.md)
"""))
        self.write("docs/setup.md", self.doc("Setup", "\nRead the [first step](guide/first.md#steps).\n"))
        self.write("docs/guide/index.md", self.doc("Guide", """
## Basic `tasks`

[Second](second.md)
[First](first.md)

## More tasks

[Third](third.md)
"""))
        self.write("docs/guide/second.md", self.doc("Second", "\nSee [Setup](../setup.md).\n"))
        self.write("docs/guide/first.md", self.doc("First", """
## Steps

See the [example
output](<../examples/sample.md#output>) and the [examples overview](../examples/).
"""))
        self.write("docs/guide/third.md", self.doc("Third"))
        self.write("docs/examples/index.md", self.doc("Examples", "\n[Sample](sample.md)\n"))
        self.write("docs/examples/sample.md", self.doc("Sample", "\n## Output\n\nExample output.\n"))
        self.write("docs/reference.md", self.doc("Reference"))
        self.write("docs/_draft/deep/notes.md", self.doc("Draft"))
        self.write("docs/guide/.hidden/notes.md", self.doc("Hidden"))
        self.write("docs/guide/_draft.md", self.doc("Draft"))

    def write(self, rel, text):
        target = self.checkout / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(text)

    def doc(self, title, body=""):
        return f"# {title}\n\nThis page explains how to work with the example package.\n{body}"

    def build(self, **kwargs):
        return sync.build_package(self.package, self.checkout, self.base, content_root=self.content,
                                  build_root=self.build_root, check_registry=False, **kwargs)

    def front(self, name):
        return tomllib.loads((self.content / "demo/docs" / name).read_text().split("+++", 2)[1])["extra"]

    def test_nav_and_pager_follow_both_index_levels(self):
        built = self.build()
        tree = self.front("_index.md")["nav_tree"]
        self.assertEqual([[p["title"] for p in group["items"]] for group in tree],
                         [["Setup", "Guide"], ["Examples", "Reference"]])
        guide = tree[0]["items"][1]
        self.assertEqual([group["label_html"] for group in guide["groups"]],
                         ["Basic <code>tasks</code>", "More tasks"])
        self.assertEqual([[p["title"] for p in group["items"]] for group in guide["groups"]],
                         [["Second", "First"], ["Third"]])
        self.assertEqual([p["page"] for p in built["pages"]], [
            "home", "overview", "setup", "guide", "guide/second", "guide/first", "guide/third",
            "examples", "examples/sample", "reference",
        ])
        for name, prev, nxt in [
            ("_index.md", None, "Setup"),
            ("setup.md", "Overview", "Guide"),
            ("guide/_index.md", "Setup", "Second"),
            ("guide/third.md", "First", "Examples"),
            ("examples/_index.md", "Third", "Sample"),
            ("examples/sample.md", "Examples", "Reference"),
            ("reference.md", "Sample", None),
        ]:
            with self.subTest(page=name):
                extra = self.front(name)
                self.assertEqual(extra.get("prev_page", {}).get("title"), prev)
                self.assertEqual(extra.get("next_page", {}).get("title"), nxt)
        self.assertEqual(self.front("guide/first.md")["parent_section"]["url"], "/demo/docs/guide/")

    def test_section_listing_is_template_data_and_a_list_in_the_twin(self):
        self.build()
        pages = self.front("guide/_index.md")["section_pages"]
        self.assertEqual([p["title"] for p in pages], ["Second", "First", "Third"])
        self.assertEqual(pages[0]["description"], "This page explains how to work with the example package.")
        docs = self.build_root / "twins/demo/docs"
        overview = (docs / "guide.md").read_text()
        self.assertIn("## In this section\n", overview)
        self.assertIn(f"- [Second]({self.base}/demo/docs/guide/second/) — {pages[0]['description']}", overview)
        self.assertTrue((docs / "guide/second.md").is_file())
        self.assertNotIn("In this section", (self.content / "demo/docs/guide/_index.md").read_text())

    def test_relative_and_wrapped_links_between_sections_and_flat_pages(self):
        self.build()
        out = self.content / "demo/docs"
        self.assertIn("[examples overview](@/demo/docs/examples/_index.md)", (out / "guide/first.md").read_text())
        self.assertIn("output](<@/demo/docs/examples/sample.md#output>)", (out / "guide/first.md").read_text())
        self.assertIn("[Setup](@/demo/docs/setup.md)", (out / "guide/second.md").read_text())
        self.assertIn("[first step](@/demo/docs/guide/first.md#steps)", (out / "setup.md").read_text())

    def test_bad_cross_section_anchor(self):
        self.write("docs/guide/first.md", self.doc("First",
                   "\n## Steps\n\n[Missing](../examples/sample.md#missing)\n"))
        with self.assertRaisesRegex(sync.SyncError, "docs/examples/sample.md#missing points at a missing anchor"):
            self.build()

    def test_deep_markdown_is_rejected(self):
        self.write("docs/guide/deep/index.md", self.doc("Deep"))
        with self.assertRaisesRegex(sync.SyncError, "docs/guide/deep/index.md: docs support only one level"):
            self.build()

    def test_section_requires_index(self):
        self.write("docs/other/page.md", self.doc("Other"))
        with self.assertRaisesRegex(sync.SyncError, "docs/other/index.md is required"):
            self.build()

    def test_page_and_section_cannot_share_slug(self):
        self.write("docs/GUIDE.md", self.doc("Other guide"))
        with self.assertRaisesRegex(sync.SyncError, "docs URL collision between docs/GUIDE.md and docs/guide/index.md"):
            self.build()

    def test_section_extra_and_unlisted_checks_use_its_own_index(self):
        self.write("docs/guide/extra.md", self.doc("Extra"))
        with self.assertRaisesRegex(sync.SyncError, "not linked from docs/guide/index.md: docs/guide/extra.md"):
            self.build()
        self.package.extra_pages = ["guide/extra.md"]
        self.build()
        self.assertEqual(self.front("guide/_index.md")["section_pages"][-1]["title"], "Extra")
        self.assertEqual(self.front("guide/extra.md")["next_page"]["title"], "Examples")

    def test_excluded_section_page_is_not_published_or_linkable(self):
        self.package.exclude = ["guide/third.md"]
        with self.assertRaisesRegex(sync.SyncError, "docs/guide/third.md, which is not a published page"):
            self.build()

    def test_check_package_accepts_sections(self):
        out = io.StringIO()
        with redirect_stdout(out):
            rc = sync.check_package([str(self.checkout), "--slug", "demo", "--ecosystem", "tool", "--json"])
        self.assertEqual(rc, 0, out.getvalue())
        result = json.loads(out.getvalue())
        self.assertIn("guide/first", [page["page"] for page in result["pages"]])

    def test_install_and_release_guards_include_nested_pages(self):
        self.package = package(artifacts=["demo-crate"], ecosystem="rust")
        self.write("Cargo.toml", '[package]\nname = "demo-crate"\nversion = "0.1.0"\nlicense = "MIT"\n')
        self.write("docs/guide/third.md", self.doc("Third", "\n```sh\ncargo add demo-crate\n```\n"))
        with self.assertRaisesRegex(sync.SyncError, "docs/guide/third.md:.*cargo add demo-crate"):
            self.build()
        self.package.status = "alpha"
        self.package.changelog = "CHANGELOG.md"
        self.write("CHANGELOG.md", "# Changelog\n\n## [0.1.0] - 2026-01-01\n\n- Demo release.\n")
        self.write("docs/guide/third.md", self.doc("Third", "\nThe package is pre-release.\n"))
        with self.assertRaisesRegex(sync.SyncError, "docs/guide/third.md:.*Update the wording"):
            self.build()

    def test_check_package_checks_nested_code_languages_and_site_links(self):
        args = [str(self.checkout), "--slug", "demo", "--ecosystem", "tool", "--json"]
        for body, expected in (
                ("\n```env\nKEY=value\n```\n", "Use `dotenv` instead."),
                ("\nSee [a package](https://oss.bowerbird.si/imaginary-package/).\n", "unknown site segment")):
            with self.subTest(expected=expected):
                self.write("docs/guide/third.md", self.doc("Third", body))
                out = io.StringIO()
                with redirect_stdout(out):
                    self.assertEqual(sync.check_package(args), 1)
                self.assertIn("docs/guide/third.md", out.getvalue())
                self.assertIn(expected, out.getvalue())


class CatalogTest(unittest.TestCase):
    def test_catalog_rejects_bad_entries(self):
        good = {
            "slug": "demo", "name": "n", "title": "t", "summary": "s", "repo": "bowerbird-si/demo", "ref": SHA,
            "docs_dir": "docs", "ecosystem": "rust", "artifacts": ["c"], "status": "alpha", "license": "MIT",
            "based_on": [{"name": "n", "url": "https://x", "role": "r"}], "used_in_bowerbird": False,
            "trust_line": True, "maintenance": "active",
        }
        sync.parse_package(good, "t", "public", False)
        for key, value in [("slug", "about"), ("repo", "someone/else"), ("ref", "main"), ("status", "done"),
                           ("based_on", []), ("used_in_bowerbird", "no"), ("docs_dir", "../x"),
                           ("ecosystem", "cobol"), ("maintenance", "abandoned"), ("maintenance", None)]:
            with self.subTest(key=key), self.assertRaises(sync.SyncError):
                sync.parse_package({**good, key: value}, "t", "public", False)
        with self.assertRaises(sync.SyncError):
            sync.parse_package({**good, "repo": "file:///tmp/x"}, "t", "public", False)

    def test_claims_are_opt_in(self):
        entry = {
            "slug": "demo", "name": "n", "title": "t", "summary": "s", "repo": "bowerbird-si/demo", "ref": SHA,
            "docs_dir": "docs", "ecosystem": "rust", "artifacts": ["c"], "status": "alpha", "license": "MIT",
            "based_on": [{"name": "n", "url": "https://x", "role": "r"}], "maintenance": "active",
        }
        package = sync.parse_package(entry, "t", "public", False)
        self.assertFalse(package.trust_line)
        self.assertFalse(package.used_in_bowerbird)
        self.assertTrue(sync.parse_package({**entry, "trust_line": True}, "t", "public", False).trust_line)
        self.assertFalse(package.community)
        self.assertTrue(sync.parse_package({**entry, "community": True}, "t", "public", False).community)
        with self.assertRaises(sync.SyncError):
            sync.parse_package({**entry, "community": "yes"}, "t", "public", False)


class HomeTest(unittest.TestCase):
    def load(self, text: str | None) -> dict:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "docs").mkdir()
            if text is not None:
                (root / "docs/home.toml").write_text(text)
            return sync.load_home(package(home="docs/home.toml"), root)

    def test_cookbook_flag_requires_a_published_cookbook(self):
        for state in ("absent", "excluded", "published"):
            with self.subTest(state=state), tempfile.TemporaryDirectory() as tmp:
                root = Path(tmp)
                docs = root / "docs"
                docs.mkdir()
                overview = "# Demo\n\nThis overview explains how to set up and use the demo package.\n"
                if state != "absent":
                    (docs / "cookbook.md").write_text(
                        "# Cookbook\n\nThese recipes show how to configure and use the demo package.\n")
                if state == "published":
                    overview += "\n[Recipes](cookbook.md)\n"
                (docs / "index.md").write_text(overview)
                (root / "LICENSE").write_text("MIT License\n")
                (root / "Cargo.toml").write_text(
                    '[package]\nname = "demo"\nversion = "0.1.0"\nlicense = "MIT"\n')
                demo = package(ecosystem="rust", artifacts=["demo"],
                               exclude=["cookbook.md"] if state == "excluded" else [])
                content = root / "content"
                sync.build_package(demo, root, "https://example.invalid", content_root=content,
                                   build_root=root / "build", check_registry=False)
                front = tomllib.loads((content / "demo/_index.md").read_text().split("+++")[1])
                self.assertEqual(front["extra"].get("has_cookbook"), True if state == "published" else None)

    def test_absent_file_gives_a_plain_home(self):
        self.assertEqual(self.load(None)["present"], False)

    def test_install_falls_back_to_the_released_artifact(self):
        for ecosystem in ("laravel-go", "go", "laravel-rust", "rust", "php"):
            with self.subTest(ecosystem=ecosystem):
                is_go = ecosystem in ("laravel-go", "go")
                artifact = "github.com/example/demo" if is_go else "demo"
                demo = package(ecosystem=ecosystem, artifacts=[artifact, "other"])
                expected = f"go get {artifact}@v1.2.3" if is_go else "cargo add demo"
                self.assertEqual(sync.install_command(demo, "1.2.3", ""), expected if ecosystem != "php" else "")
                self.assertEqual(sync.install_command(demo, "", ""), "")
                self.assertEqual(sync.install_command(demo, "1.2.3", "manual command"), "manual command")

    def test_released_app_installs_first_artifact(self):
        app = replace(package(artifacts=["sample-app", "sample-core"]), kind="app-port")
        self.assertEqual(sync.install_command(app, "1.2.3", ""), "cargo install --locked sample-app")
        self.assertEqual(sync.install_command(app, "", ""), "")
        self.assertEqual(sync.install_command(app, "1.2.3", "manual command"), "manual command")

    def test_reads_features_and_renders_examples(self):
        home = self.load('''tagline = "Fast."
install = "cargo add demo"
[[feature]]
title = "One"
text = "First."
[[example]]
title = "Use it"
lang = "rust"
code = "let x = \\"{{ y }}\\";\\n// ```"
''')
        self.assertEqual(home["tagline"], "Fast.")
        self.assertEqual(home["features"], [{"title": "One", "text": "First."}])
        self.assertIn("### Use it {#use-it}", home["examples_md"])
        self.assertIn("````rust\nlet x = \"{{ y }}\";\n// ```\n````", home["examples_md"])

    def test_code_in_backticks_may_look_like_an_empty_link(self):
        home = self.load('tagline = "x"\n[[feature]]\ntitle = "t"\ntext = "Install `pkg.New[User]()` first."')
        self.assertEqual(home["features"][0]["text"], "Install `pkg.New[User]()` first.")

    def test_rejects_bad_home_files(self):
        for text in ['lead = "no tagline"', 'tagline = "x"\nunknown = 1', 'tagline = "mail someone@example.org"',
                     'tagline = "x"\n[[feature]]\ntitle = "t"',
                     'tagline = "x"\n[[feature]]\ntitle = "t"\ntext = "Install pkg.New[User]() first."']:
            with self.subTest(text=text), self.assertRaises(sync.SyncError):
                self.load(text)


class HighlightLanguageTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        (self.root / "docs").mkdir()
        self.index = self.root / "docs/index.md"
        self.pages = {"docs/index.md": ""}

    def test_pinned_snapshot_matches_the_build_tool(self):
        pin = next(line for line in (sync.ROOT / "scripts/tools.sh").read_text().splitlines()
                   if line.startswith("ZOLA_VERSION=")).split("=")[1]
        snapshot = (sync.ROOT / "scripts/zola-languages.txt").read_text().splitlines()[0]
        self.assertTrue(snapshot.startswith(f"# zola {pin} "),
                        "Run python3 scripts/update-zola-languages.py after installing the new Zola pin")

    def test_supported_fences_attributes_case_and_plain_text(self):
        self.index.write_text("".join(f"{marker}{info}\nexample\n{marker}\n" for marker, info in [
            ("```", "RUST,hide_lines=1"), ("~~~", "PyThOn {.example}"), ("```", "C++"),
            ("```", "j2"), ("```", "no_run"), ("```", "text"), ("```", ""),
        ]))
        sync.check_highlight_languages(package(), self.root, self.pages)

    def test_collects_fence_openers_in_docs_and_changelog_only(self):
        self.index.write_text(
            "# Demo\n\n```ENV,hide_lines=1\nKEY=value\n```\n\n"
            "````markdown\n```not-an-opener\n```\n````\n\n"
            "> ~~~unknown {.example}\n> code\n> ~~~\n\n"
            "- ```unknown-list\n  code\n  ```\n"
        )
        (self.root / "HISTORY.md").write_text("# History\n\n~~~unknown-history\ncode\n~~~\n")
        (self.root / "docs/_draft.md").write_text("```unknown-draft\ncode\n```\n")
        with self.assertRaises(sync.SyncError) as error:
            sync.check_highlight_languages(package(), self.root, {**self.pages, "HISTORY.md": "changelog"})
        lines = str(error.exception).splitlines()
        self.assertEqual(len(lines), 5)
        self.assertIn("docs/index.md:3: fenced code language 'ENV'", lines[1])
        self.assertIn("Use `dotenv` instead.", lines[1])
        self.assertIn("docs/index.md:12: fenced code language 'unknown'", lines[2])
        self.assertIn("Use `text` instead.", lines[2])
        self.assertIn("docs/index.md:16: fenced code language 'unknown-list'", lines[3])
        self.assertIn("HISTORY.md:3: fenced code language 'unknown-history'", lines[4])


class UnreleasedInstallTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        (self.root / "docs").mkdir()
        self.index = self.root / "docs/index.md"
        self.pages = {"docs/index.md": ""}

    def test_rust_registry_installs(self):
        demo = package(artifacts=["demo", "demo-cli"])
        commands = ("cargo add demo@0.1 other@1", "cargo install --locked demo-cli --version 0.1.0")
        self.index.write_text(f"```sh\n$ {commands[0]}\n```\n\nRun `{commands[1]}` to install the tool.\n")
        with self.assertRaises(sync.SyncError) as error:
            sync.check_unreleased_installs(demo, "", self.root, self.pages)
        self.assertIn(f"docs/index.md:2: `{commands[0]}` installs from crates.io", str(error.exception))
        self.assertIn(f"docs/index.md:5: `{commands[1]}` installs from crates.io", str(error.exception))
        self.assertIn("Use --git or --path until the first release", str(error.exception))
        sync.check_unreleased_installs(demo, "0.1.0", self.root, self.pages)

    def test_rust_source_installs_and_other_crates(self):
        demo = package(ecosystem="rust", artifacts=["demo", "demo-cli"])
        self.index.write_text(
            "cargo add demo --git https://example.invalid/demo\n"
            "cargo install --git https://example.invalid/demo demo-cli\n"
            "cargo add demo --path ../demo\n"
            "cargo install --path=../demo demo-cli\n"
            "cargo add other\n"
        )
        sync.check_unreleased_installs(demo, "", self.root, self.pages)

    def test_tagged_app_images_and_registry_cargo_install(self):
        app = replace(package(name="sample-app", artifacts=["sample-bin", "sample-core"]), kind="app-port")
        commands = (
            "docker run --rm -p 8080:80 'ghcr.io/bowerbird-si/sample-app:edge' serve",
            "docker pull --platform=linux/arm64 ghcr.io/bowerbird-si/sample-bin:v2.0",
            "cargo install sample-bin",
        )
        self.index.write_text("\n".join(f"Run `{command}`." for command in commands))
        (self.root / app.home).write_text('install = "docker pull ghcr.io/bowerbird-si/sample-core:latest"\n')
        with self.assertRaises(sync.SyncError) as error:
            sync.check_unreleased_installs(app, "", self.root, self.pages)
        for command in commands[:2]:
            self.assertIn(f"`{command}` installs from GHCR", str(error.exception))
        self.assertIn("`cargo install sample-bin` installs from crates.io", str(error.exception))
        self.assertIn("docs/home.toml:1: `docker pull ghcr.io/bowerbird-si/sample-core:latest`", str(error.exception))
        sync.check_unreleased_installs(app, "1.2.3", self.root, self.pages)

    def test_tagged_image_on_a_continued_shell_line(self):
        app = replace(package(name="sample-app"), kind="app-port")
        self.index.write_text("Run:\n" + chr(92).join(("docker run --rm ", "\n  ghcr.io/bowerbird-si/sample-app:edge\n")))
        with self.assertRaisesRegex(sync.SyncError, "docs/index.md:2: .* installs from GHCR"):
            sync.check_unreleased_installs(app, "", self.root, self.pages)

    def test_local_untagged_and_unrelated_images_are_allowed(self):
        app = replace(package(name="sample-app", artifacts=["sample-bin"]), kind="app-port")
        self.index.write_text(
            "docker run sample-app:local\n"
            "docker run ghcr.io/bowerbird-si/sample-app\n"
            "docker pull ghcr.io/bowerbird-si/sample-app-more:edge\n"
            "docker run ghcr.io/other/sample-app:edge\n"
            "docker run other:edge echo ghcr.io/bowerbird-si/sample-app:edge\n"
            "cargo install --path . sample-bin\n"
            "cargo install --git https://example.invalid/app sample-bin\n"
        )
        sync.check_unreleased_installs(app, "", self.root, self.pages)

    def test_go_tagged_installs(self):
        module = "example.invalid/demo"
        demo = package(ecosystem="go", artifacts=[module])
        commands = (f"go get {module}@v0.1.0", f"go install {module}/cmd/demo@v0.1.0")
        self.index.write_text(f"Run `{commands[0]}` or `{commands[1]}`.\n")
        with self.assertRaises(sync.SyncError) as error:
            sync.check_unreleased_installs(demo, "", self.root, self.pages)
        for command in commands:
            self.assertIn(f"docs/index.md:1: `{command}` installs from the Go module proxy", str(error.exception))
        self.assertIn("Use @latest or a commit hash until the first release", str(error.exception))
        sync.check_unreleased_installs(demo, "0.1.0", self.root, self.pages)

    def test_go_untagged_installs_and_other_modules(self):
        module = "example.invalid/demo"
        demo = package(ecosystem="laravel-go", artifacts=[module])
        self.index.write_text(
            f"go get {module}\n"
            f"go install {module}/cmd/demo@latest\n"
            f"go get {module}@main\n"
            f"go get {module}@a1b2c3d4e5f6\n"
            f"go get {module}-other@v1.0.0\n"
        )
        sync.check_unreleased_installs(demo, "", self.root, self.pages)

    def test_changelog_is_ignored(self):
        demo = package(artifacts=["demo"], changelog="HISTORY.md")
        self.index.write_text("Package overview")
        (self.root / "HISTORY.md").write_text("Previously we used `cargo add demo`.\n")
        sync.check_unreleased_installs(demo, "", self.root, {**self.pages, "HISTORY.md": "changelog"})

    def test_build_checks_published_docs_and_raw_home(self):
        demo = package(ecosystem="rust", artifacts=["demo"])
        self.index.write_text("# Demo\n\nThis overview explains how to set up and use the demo package.\n\n"
                              "```sh\ncargo add demo\n```\n")
        (self.root / "docs/home.toml").write_text(
            'tagline = "A fixture that documents how to use the demo package."\n'
            'install = "cargo install demo"\n'
        )
        (self.root / "docs/_draft.md").write_text("`cargo add demo`\n")
        (self.root / "LICENSE").write_text("MIT License\n")
        (self.root / "Cargo.toml").write_text('[package]\nname = "demo"\nversion = "0.1.0"\nlicense = "MIT"\n')
        with self.assertRaises(sync.SyncError) as error:
            sync.build_package(demo, self.root, "https://example.invalid", content_root=self.root / "content",
                               build_root=self.root / "build", check_registry=False)
        self.assertEqual(len(str(error.exception).splitlines()), 3)
        self.assertIn("docs/index.md:6: `cargo add demo`", str(error.exception))
        self.assertIn("docs/home.toml:2: `cargo install demo`", str(error.exception))


class ReleasedDocsTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        (self.root / "docs").mkdir()
        self.index = self.root / "docs/index.md"
        self.pages = {"docs/index.md": ""}
        self.package = package(artifacts=["demo", "demo-cli"])

    def check_docs(self, version="0.1.0", **kwargs):
        sync.check_released_docs(self.package, version, self.root, self.pages, **kwargs)

    def test_rust_git_and_path_examples_without_registry_installs(self):
        self.index.write_text(
            "```sh\n"
            "cargo add demo --git https://example.invalid/demo\n"
            "cargo install --git=https://example.invalid/demo --locked demo-cli\n"
            "cargo install --path . demo-cli\n"
            "cargo add different --git https://example.invalid/different\n"
            "```\n\n```toml\n"
            'demo = { git = "https://example.invalid/demo", version = "0.1" }\n'
            'renamed = { package = "demo-cli", path = "../demo-cli" }\n'
            "```\n"
        )
        self.check_docs(version="")
        with self.assertRaises(sync.SyncError) as error:
            self.check_docs()
        problems = str(error.exception).splitlines()
        self.assertEqual(len(problems), 6)
        for problem, number in zip(problems[1:], [2, 3, 4, 9, 10], strict=True):
            self.assertIn(f"docs/index.md:{number}:", problem)
            self.assertIn("crates.io", problem)

    def test_registry_install_elsewhere_counts_only_for_its_artifact(self):
        self.index.write_text("Run `cargo add --git https://example.invalid/demo demo` or "
                              "`cargo install --path . demo-cli`.\n")
        guide = self.root / "docs/guide.md"
        self.pages["docs/guide.md"] = "guide"
        guide.write_text('```toml\nalias = { package = "demo", version = "0.1" }\n```\n')
        with self.assertRaises(sync.SyncError) as error:
            self.check_docs()
        self.assertIn("no registry install is documented for 'demo-cli'", str(error.exception))
        self.assertNotIn("no registry install is documented for 'demo'", str(error.exception))
        self.check_docs(released_artifacts={"demo"})
        (self.root / "docs/home.toml").write_text('install = "cargo install --locked demo-cli@0.1.0"\n')
        self.check_docs()
        guide.write_text('demo = "0.1"\n')
        self.check_docs()
        guide.write_text('demo = "0.1"\n\nThe demo-cli crate is not released yet.\n')
        self.check_docs(released_artifacts={"demo"})
        with self.assertRaisesRegex(sync.SyncError, "demo-cli crate is not released yet"):
            self.check_docs()

    def test_home_install_must_be_a_registry_install_once_released(self):
        self.index.write_text("```sh\ncargo add demo\n```\n")
        home = self.root / "docs/home.toml"
        home.write_text('install = "cargo add demo --git https://example.invalid/demo"\n')
        self.check_docs(version="")
        with self.assertRaisesRegex(sync.SyncError, "docs/home.toml: install = .* installs 'demo' from source"):
            self.check_docs()
        home.write_text('install = "cargo add demo"\n')
        self.check_docs()

    def test_go_commits_branches_and_tagged_alternatives(self):
        module = "example.invalid/demo"
        self.package = package(ecosystem="go", artifacts=[module])
        self.index.write_text(
            f"go get {module}@main\n"
            f"go get {module}@v2-development\n"
            f"go get {module}@a1b2c3d4e5f6\n"
            f"go get {module}@v0.0.0-20260101000000-a1b2c3d4e5f6\n"
            f"go get {module}-other@v1.0.0\n"
        )
        with self.assertRaises(sync.SyncError) as error:
            self.check_docs()
        self.assertEqual(len(str(error.exception).splitlines()), 5)
        self.assertIn("Go module proxy", str(error.exception))
        for install in (f"go get {module}@v0.1.0", f"go get {module}@latest",
                        f"go install {module}/cmd/demo@v0.1.0", f"go get {module}"):
            with self.subTest(install=install):
                guide = self.root / "docs/guide.md"
                self.pages["docs/guide.md"] = "guide"
                guide.write_text(install + "\n")
                self.check_docs()

    def test_stale_wording_only_about_the_package(self):
        self.index.write_text(
            "The package is pre-release. To try it from the repository, add the adapter.\n\n"
            "This crate is not released yet.\n\n"
            "`demo` is\nnot yet published.\n\n"
            "Until the first release, try the repo.\n\n"
            "Before the first release of this package, use the repository.\n\n"
            "**Status:** Pre-release\n\n"
            "### Notes\n\n"
            "An optional dependency is not released yet.\n"
            "Before the first release of a plugin, ask its maintainers.\n"
            "The package is not released under a different license.\n"
            "This package has pre-release builds.\n"
            "The optional migration is not yet published.\n"
        )
        self.check_docs(version="")
        with self.assertRaises(sync.SyncError) as error:
            self.check_docs()
        problems = str(error.exception).splitlines()
        self.assertEqual(len(problems), 7)
        for problem, number in zip(problems[1:], [1, 3, 5, 8, 10, 12], strict=True):
            self.assertIn(f"docs/index.md:{number}:", problem)
            self.assertIn("Update the wording", problem)

    def test_code_versioning_and_changelog_exclusions(self):
        self.index.write_text(
            "### Examples\n\n```text\nStatus: pre-release\nThe package is pre-release.\n```\n\n"
            "> ~~~text\n> The package is not yet published.\n> ~~~\n\n"
            "### Versioning policy {#release-policy}\n\nBefore the first release, follow these general rules.\n"
            "#### First release\n\nUntil the first release, use a test tag.\n"
            "### Installation\n\nThe package has tagged versions.\n"
        )
        for rel, page in (("HISTORY.md", "changelog"), ("docs/versioning.md", "versioning")):
            (self.root / rel).write_text("The package is pre-release.\n`cargo add demo --path .`\n"
                                         if page == "changelog" else
                                         "Before the first release, follow these general rules.\n")
            self.pages[rel] = page
        home = self.root / "docs/home.toml"
        home.write_text('tagline = "A fixture demonstrating how to use the demo package."\n'
                        '[[example]]\ntitle = "Status output"\nlang = "text"\n'
                        'code = """\nStatus: pre-release\nThe package is pre-release.\n"""\n')
        self.check_docs()
        self.index.write_text("### Versioning\n\nBefore the first release, ignore this example.\n\n"
                              "### Installation\n\nThis package is pre-release.\n")
        with self.assertRaisesRegex(sync.SyncError, "docs/index.md:7: .* describes"):
            self.check_docs()

    def test_home_install_and_prose_are_checked(self):
        self.index.write_text("An example package.\n")
        (self.root / "docs/home.toml").write_text(
            'tagline = "An example package."\n'
            'lead = "This package has not yet been published."\n'
            'install = "cargo add demo --path ./demo"\n'
        )
        with self.assertRaises(sync.SyncError) as error:
            self.check_docs()
        self.assertIn("docs/home.toml:2: 'This package has not yet been published.'", str(error.exception))
        self.assertIn("docs/home.toml:3: `cargo add demo --path ./demo`", str(error.exception))


class CheckPackageGuardsTest(unittest.TestCase):
    def test_check_package_json_keeps_its_shape_for_both_guard_failures(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "docs").mkdir()
            (root / "LICENSE").write_text("MIT License\n")
            (root / "Cargo.toml").write_text('[package]\nname = "demo"\nversion = "0.1.0"\nlicense = "MIT"\n')
            (root / "CHANGELOG.md").write_text("# Changelog\n\n## [0.1.0] - 2026-01-01\n\n- Demo release.\n")
            command = [sys.executable, str(sync.ROOT / "scripts/sync.py"), "check-package", str(root),
                       "--slug", "demo", "--ecosystem", "rust", "--json"]
            introduction = "# Demo\n\nThis overview explains how to set up and use the demo package.\n\n"
            for body, expected in (("```env\nKEY=value\n```\n", "Use `dotenv` instead."),
                                   ("The package is pre-release.\n", "Update the wording")):
                with self.subTest(expected=expected):
                    (root / "docs/index.md").write_text(introduction + body)
                    result = subprocess.run(command, capture_output=True, text=True, timeout=10)
                    self.assertEqual(result.returncode, 1, result.stderr)
                    data = json.loads(result.stdout)
                    self.assertEqual(set(data), {"ok", "errors", "pages"})
                    self.assertFalse(data["ok"])
                    self.assertEqual(data["pages"], [])
                    self.assertIn("docs/index.md:5:", data["errors"][1])
                    self.assertIn(expected, data["errors"][1])


class CheckPackageSiteLinksTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        (self.root / "docs").mkdir()
        (self.root / "LICENSE").write_text("MIT License\n")
        self.intro = "# Demo\n\nThis overview explains how to set up and use the demo package.\n\n"
        self.catalog = [package(slug="go-fixture", repo="bowerbird-si/laravel-go-fixture")]

    def check(self, body="", *, expect_catalogue=True):
        (self.root / "docs/index.md").write_text(self.intro + body)
        out = io.StringIO()
        with mock.patch.object(sync, "load_catalog", return_value=self.catalog) as load, redirect_stdout(out):
            rc = sync.check_package([str(self.root), "--slug", "demo", "--ecosystem", "tool", "--json"])
        if expect_catalogue:
            load.assert_called_once_with(sync.ROOT / "packages.toml", None)
        else:
            load.assert_not_called()
        data = json.loads(out.getvalue())
        self.assertEqual(rc, int(not data["ok"]))
        return data

    def test_accepts_catalogue_and_candidate_slugs_and_leaves_deeper_paths_to_the_build(self):
        data = self.check(
            "[Reference](http://OSS.BOWERBIRD.SI/go-fixture/docs/a-page/#an-anchor)\n"
            "<https://oss.bowerbird.si/demo>\n"
            "[twin]: https://oss.bowerbird.si/go-fixture.md?plain=1\n"
        )
        self.assertTrue(data["ok"], data["errors"])
        self.assertEqual(len(data["pages"]), 2)

    def test_accepts_the_root_site_pages_and_output_entries(self):
        paths = ("", "/", "/how-we-build/", "/start", "/cookbook/recipe/", "/privacy/", "/launch/",
                 "/search", "/pagefind/pagefind.js", "/llms.txt", "/sitemap.xml")
        data = self.check("\n".join(f"[Link](https://oss.bowerbird.si{path})" for path in paths))
        self.assertTrue(data["ok"], data["errors"])

    def test_suggests_catalogue_slug_for_repository_name(self):
        url = "https://oss.bowerbird.si/laravel-go-fixture/"
        data = self.check(f"[Other package]({url})\n")
        self.assertFalse(data["ok"])
        self.assertEqual(data["pages"], [])
        self.assertIn(f"docs/index.md:5: link {url!r}", data["errors"][1])
        self.assertIn("Use the catalogue slug `go-fixture` instead.", data["errors"][1])

    def test_rejects_unknown_segment_in_published_docs_and_changelog(self):
        url = "https://oss.bowerbird.si/unknown-place/"
        wrong_link = f'<a href="{url}">Missing</a>'
        (self.root / "docs/guide.md").write_text(self.intro + wrong_link)
        (self.root / "CHANGELOG.md").write_text(
            f"# Changelog\n\n## [0.1.0] - 2026-01-01\n\n- [Missing]({url})\n"
        )
        data = self.check("[Guide](guide.md)\n")
        self.assertFalse(data["ok"])
        self.assertEqual(len(data["errors"]), 3)
        self.assertIn(f"docs/guide.md:5: link {url!r}", data["errors"][1])
        self.assertIn(f"CHANGELOG.md:5: link {url!r}", data["errors"][2])

    def test_rejects_site_link_with_a_wrapped_label_at_the_url_line(self):
        url = "https://oss.bowerbird.si/unknown-place/"
        data = self.check(f"[Missing\npage]({url})\n")
        self.assertFalse(data["ok"])
        self.assertIn(f"docs/index.md:6: link {url!r}", data["errors"][1])

    def test_check_package_rejects_missing_local_page_in_wrapped_link(self):
        data = self.check("See [the missing\npage](missing.md).\n", expect_catalogue=False)
        self.assertFalse(data["ok"])
        self.assertIn("docs/index.md: link to docs/missing.md", data["errors"][1])

    def test_ignores_code_drafts_and_other_hosts(self):
        url = "https://oss.bowerbird.si/not-published/"
        for name in ("_draft.md", ".hidden.md"):
            (self.root / "docs" / name).write_text(self.intro + f"[Draft]({url})")
        data = self.check(
            f"> ```text\n> [Sample]({url})\n> ```\n\n"
            f"``[Inline sample]({url})``\n\n"
            f"`A wrapped code span containing\n{url}`\n\n"
            "[Different host](https://oss.bowerbird.si.example.invalid/not-published/)\n"
        )
        self.assertTrue(data["ok"], data["errors"])

    def test_rejects_home_toml_url_at_its_source_line(self):
        url = "https://oss.bowerbird.si/nowhere/"
        (self.root / "docs/home.toml").write_text(
            'tagline = "A demo package that documents the example workflow."\n'
            f'lead = "Visit {url} for more information."\n'
        )
        data = self.check()
        self.assertFalse(data["ok"])
        self.assertIn(f"docs/home.toml:2: link {url!r}", data["errors"][1])


class LocalFetchTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.repo = Path(tmp.name) / "repo"
        self.repo.mkdir()
        self.cache = Path(tmp.name) / "cache"
        self.url = self.repo.as_uri()
        self.git("init", "-q", "--initial-branch=trunk")
        (self.repo / "f").write_text("1")
        self.git("add", "f")
        self.first = self.commit("first")

    def git(self, *args):
        return subprocess.run(
            ["git", "-c", "user.name=Fixture", "-c", "user.email=fixture", "-c", "commit.gpgSign=false", *args],
            cwd=self.repo, check=True, capture_output=True, text=True,
        ).stdout.strip()

    def commit(self, message):
        self.git("commit", "-q", "--allow-empty", "-m", message)
        return self.git("rev-parse", "HEAD")

    def fetch(self, ref):
        return sync.fetch(package(repo=self.url, ref=ref, allow_local=True), self.cache, anonymous=False)

    def assert_off_default_branch(self, ref):
        with self.assertRaises(sync.SyncError) as error:
            self.fetch(ref)
        self.assertEqual(
            str(error.exception),
            f"demo: pinned ref {ref[:12]} is not on the default branch "
            f"of {self.url} (rewritten history?); pin a commit on that branch",
        )

    def test_fetches_exact_commit(self):
        for i in range(20):
            self.commit(f"follow-up {i}")
        (self.repo / "f").write_text("2")
        self.git("add", "f")
        self.commit("change file")
        checkout = self.fetch(self.first)
        self.assertEqual((checkout / "f").read_text(), "1")

    def test_near_tip_pin_needs_only_one_fetch(self):
        self.commit("next")
        with mock.patch.object(sync, "_git", wraps=sync._git) as git:
            self.fetch(self.first)
        self.assertEqual(sum(call.args[0][0] == "fetch" for call in git.call_args_list), 1)

    def test_pin_on_non_default_branch_fails(self):
        self.git("switch", "-qc", "main")
        other = self.commit("only on main")
        self.git("switch", "-q", "trunk")
        self.assert_off_default_branch(other)

    def test_cached_pin_left_behind_by_amend_fails(self):
        (self.repo / "f").write_text("2")
        self.git("add", "f")
        pin = self.commit("original")
        self.fetch(pin)
        self.git("commit", "--amend", "-qm", "other")
        self.git("cat-file", "-e", pin)
        self.assert_off_default_branch(pin)

    def test_cached_pin_fails_when_default_switches_to_unrelated_history(self):
        for i in range(10):
            pin = self.commit(f"follow-up {i}")
        checkout = self.fetch(pin)
        self.assertTrue((checkout / ".git/shallow").is_file())
        self.git("switch", "-q", "--orphan", "new-default")
        self.commit("new root")
        self.assert_off_default_branch(pin)


if __name__ == "__main__":
    unittest.main()


class IndependentInstallTest(unittest.TestCase):
    def test_released_member_does_not_unlock_sibling_installs(self):
        pkg = package(artifacts=["member-a", "member-b"])
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "docs").mkdir()
            home = root / "docs/home.toml"
            home.write_text('install = "cargo add member-b"\n')
            with self.assertRaisesRegex(sync.SyncError, "cargo add member-b"):
                sync.check_unreleased_installs(pkg, "0.1.0", root, {}, released_artifacts={"member-a"})
            home.write_text('install = "cargo add member-a --package member-b"\n')
            sync.check_unreleased_installs(pkg, "0.1.0", root, {}, released_artifacts={"member-a"})
            home.write_text('install = "cargo add member-a"\n')
            sync.check_unreleased_installs(pkg, "0.1.0", root, {}, released_artifacts={"member-a"})
            home.write_text('install = "cargo add member-a --package member-b"\n')
            sync.check_unreleased_installs(pkg, "0.1.0", root, {}, released_artifacts={"member-a"})


class ZolaLanguagesSnapshotTest(unittest.TestCase):
    def test_snapshot_matches_the_pinned_zola(self):
        """Bumping ZOLA_VERSION in tools.sh needs scripts/update-zola-languages.py run again."""
        root = Path(__file__).resolve().parent.parent
        pinned = re.search(r"^ZOLA_VERSION=(\S+)$", (root / "scripts/tools.sh").read_text(), re.M)[1]
        header = (root / "scripts/zola-languages.txt").read_text().splitlines()[0]
        self.assertRegex(header, rf"^# zola {re.escape(pinned)} \(")
