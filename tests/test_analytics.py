"""Tests for the production-only Rybbit hook."""

from __future__ import annotations

import json
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))

import postbuild  # noqa: E402

PRODUCTION = "https://oss.bowerbird.si"
PREVIEW = "https://preview.invalid"
ORIGIN = "https://analytics.gingermedia.biz"
SITE_ID = "0123456789ab"
SCRIPT = f'<script defer src="{ORIGIN}/api/script.js?siteId={SITE_ID}"></script>'
ZOLA = ROOT / ".tools/bin/zola"


def config_with_id(site_id: str) -> str:
    return re.sub(r"^rybbit_site_id\s*=.*$", f'rybbit_site_id = "{site_id}"',
                  (ROOT / "zola.toml").read_text(), flags=re.M)


class AnalyticsHeadersTest(unittest.TestCase):
    def test_csp_changes_only_when_enabled_in_production(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            shutil.copyfile(ROOT / "ginger-sites.json", root / "ginger-sites.json")
            with mock.patch.multiple(postbuild, ROOT=root, PUBLIC=root):
                def headers(base: str, preview: bool, site_id: str) -> str:
                    (root / "zola.toml").write_text(config_with_id(site_id))
                    postbuild.write_headers({"packages": [], "preview": preview}, base)
                    return (root / "_headers").read_text()

                off = headers(PRODUCTION, False, "")
                self.assertNotIn(ORIGIN, off)
                expected = off.replace("script-src 'self' 'wasm-unsafe-eval';",
                                       f"script-src 'self' 'wasm-unsafe-eval' {ORIGIN};")
                expected = expected.replace("connect-src 'self';", f"connect-src 'self' {ORIGIN};")
                self.assertEqual(headers(PRODUCTION, False, SITE_ID), expected)
                self.assertEqual(headers(PREVIEW, True, SITE_ID), off.replace(PRODUCTION, PREVIEW))
                self.assertEqual(headers(PRODUCTION, True, SITE_ID), off)
                self.assertEqual(headers(PREVIEW, False, SITE_ID), off.replace(PRODUCTION, PREVIEW))


class AnalyticsScriptTest(unittest.TestCase):
    def test_site_scripts_are_allowed(self):
        page = (f'<script src="{PRODUCTION}:443/js/site.js"></script>'
                '<script src="/js/theme.js"></script>'
                '<script src="../js/local.js"></script>'
                '<script type="application/ld+json">{}</script>'
                '<pre>&lt;script src="https://foreign.invalid/test.js"&gt;</pre>')
        self.assertEqual(postbuild.check_scripts(page, PRODUCTION, None), [])

    def test_foreign_script_origins_are_rejected(self):
        for src in ("https://foreign.invalid/x.js", "//foreign.invalid/x.js",
                    "///foreign.invalid/x.js", f"{PRODUCTION}:444/x.js",
                    "http://oss.bowerbird.si/x.js", "data:text/javascript,void(0)"):
            with self.subTest(src=src):
                self.assertEqual(len(postbuild.check_scripts(f"<SCRIPT SRC='{src}'></SCRIPT>",
                                                            PRODUCTION, None)), 1)

    def test_rybbit_is_required_only_when_enabled(self):
        enabled = (ORIGIN, SITE_ID)
        self.assertEqual(postbuild.check_scripts(SCRIPT, PRODUCTION, enabled), [])
        self.assertEqual(postbuild.check_scripts("", PRODUCTION, enabled), ["missing Rybbit script"])
        self.assertEqual(postbuild.check_scripts(SCRIPT.replace(SITE_ID, "wrong-id"), PRODUCTION, enabled),
                         ["missing Rybbit script"])
        for base in (PRODUCTION, PREVIEW):
            with self.subTest(base=base):
                self.assertEqual(len(postbuild.check_scripts(SCRIPT, base, None)), 1)


@unittest.skipUnless(ZOLA.is_file(), "run scripts/tools.sh to install Zola")
class AnalyticsTemplateTest(unittest.TestCase):
    def test_production_and_preview_pages(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            for directory in ("content", "templates", ".build"):
                (root / directory).mkdir()
            (root / "content/_index.md").write_text("+++\n+++\n")
            (root / "templates/index.html").write_text('{% extends "base.html" %}')
            for name in ("base.html", "404.html", "components.html"):
                shutil.copyfile(ROOT / "templates" / name, root / "templates" / name)
            for name in ("css/site.css", "js/theme.js", "js/site.js"):
                target = root / "static" / name
                target.parent.mkdir(parents=True, exist_ok=True)
                target.touch()

            for base, preview, site_id, enabled in (
                (PRODUCTION, False, "", False),
                (PRODUCTION, False, SITE_ID, True),
                (PREVIEW, True, SITE_ID, False),
                (PRODUCTION, True, SITE_ID, False),
            ):
                with self.subTest(base=base, preview=preview, site_id=site_id):
                    (root / "zola.toml").write_text(config_with_id(site_id))
                    (root / ".build/manifest.json").write_text(
                        json.dumps({"has_laravel": False, "preview": preview}))
                    result = subprocess.run([ZOLA, "build", "--base-url", base], cwd=root,
                                            capture_output=True, text=True)
                    self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
                    for name in ("index.html", "404.html"):
                        page = (root / "public" / name).read_text()
                        if enabled:
                            self.assertEqual(page.count(SCRIPT), 1, name)
                        else:
                            self.assertNotIn(ORIGIN, page, name)


class TagHrefsTest(unittest.TestCase):
    def test_hrefs_in_code_text_are_not_links(self):
        page = '<p>HTML <code>&lt;a href="..."&gt;</code> and <a href="/real/?a=1&amp;b=2">a link</a></p>'
        self.assertEqual(postbuild.tag_hrefs(page), ["/real/?a=1&b=2"])
