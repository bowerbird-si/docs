"""Unit tests for scripts/sync.py: anchors, link rewriting, navigation and catalog validation.

    python3 -m unittest discover -s tests
"""

from __future__ import annotations

import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "scripts"))

import names  # noqa: E402
import sync  # noqa: E402

SHA = "a" * 40


def package(**overrides) -> sync.Package:
    fields = dict(
        slug="demo", name="laravel-rust-demo", title="Demo", summary="A demo package.",
        repo="bowerbird-si/laravel-rust-demo", ref=SHA, docs_dir="docs", ecosystem="laravel-rust",
        artifacts=["laravel-rust-demo"],
        status="unreleased", license="MIT",
        based_on=[{"name": "Demo", "url": "https://github.com/example/demo", "role": "Everything."}],
        used_in_bowerbird=False, trust_line=False, maintenance="active",
    )
    fields.update(overrides)
    return sync.Package(**fields)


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


class NavAndCatalogTest(unittest.TestCase):
    def test_nav_order_follows_index_links(self):
        index = "# X\n\n| [b](b.md) | [a](a.md#top) |\n\n```\n[c](c.md)\n```\n[b again](b.md)\n"
        self.assertEqual(sync.nav_order(index, "docs", {"docs/a.md", "docs/b.md", "docs/c.md"}),
                         ["docs/b.md", "docs/a.md"])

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


class HomeTest(unittest.TestCase):
    def load(self, text: str | None) -> dict:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "docs").mkdir()
            if text is not None:
                (root / "docs/home.toml").write_text(text)
            return sync.load_home(package(home="docs/home.toml"), root)

    def test_absent_file_gives_a_plain_home(self):
        self.assertEqual(self.load(None)["present"], False)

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

    def test_rejects_bad_home_files(self):
        for text in ['lead = "no tagline"', 'tagline = "x"\nunknown = 1', 'tagline = "mail someone@example.org"',
                     'tagline = "x"\n[[feature]]\ntitle = "t"']:
            with self.subTest(text=text), self.assertRaises(sync.SyncError):
                self.load(text)


class LocalFetchTest(unittest.TestCase):
    def test_fetches_exact_commit(self):
        with tempfile.TemporaryDirectory() as tmp:
            repo = Path(tmp) / "repo"
            repo.mkdir()
            run = lambda *a: subprocess.run(["git", *a], cwd=repo, check=True, capture_output=True, text=True)
            run("init", "-q")
            (repo / "f").write_text("1")
            run("add", "f")
            run("-c", "user.name=t", "-c", "user.email=t@example.invalid", "commit", "-qm", "one")
            sha = run("rev-parse", "HEAD").stdout.strip()
            checkout = sync.fetch(package(repo=f"file://{repo}", ref=sha), Path(tmp) / "cache", anonymous=False)
            self.assertEqual((checkout / "f").read_text(), "1")


if __name__ == "__main__":
    unittest.main()
