"""Tests for the cookbook build guard."""

import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "scripts"))

import sync  # noqa: E402


class RecipeVersionTest(unittest.TestCase):
    def assert_version(self, tested, listed):
        self.assertEqual(sync.recipe_version("recipe.md", "format", tested, {"version": listed}), tested)

    def test_same_minor(self):
        self.assert_version("0.2.0", "0.2.0")

    def test_patch_bump(self):
        self.assert_version("0.2.9", "0.2.10")

    def test_minor_bump_after_one(self):
        self.assert_version("1.2.0", "1.3.0")

    def test_prerelease_precedence_and_build_metadata(self):
        self.assert_version("1.2.0-rc.2", "1.2.0-rc.10")
        self.assert_version("1.2.0-rc.10", "1.2.0")
        self.assert_version("1.2.0+build.9", "1.2.0")

    def test_breaking_bumps(self):
        for tested, listed in [("0.2.9", "0.3.0"), ("0.9.9", "1.0.0"), ("1.9.9", "2.0.0")]:
            with self.subTest(tested=tested, listed=listed):
                with self.assertRaisesRegex(sync.SyncError, "newer breaking line"):
                    self.assert_version(tested, listed)

    def test_tested_version_is_higher(self):
        for tested, listed in [("0.2.10", "0.2.9"), ("1.2.0", "1.2.0-rc.10")]:
            with self.subTest(tested=tested, listed=listed):
                with self.assertRaisesRegex(sync.SyncError, "newer than listed"):
                    self.assert_version(tested, listed)

    def test_invalid_versions(self):
        for value in (1, "1.2", "01.2.3", "1.2.3-rc.01", "1.2.3+"):
            with self.subTest(value=value):
                with self.assertRaisesRegex(sync.SyncError, "not a valid version"):
                    self.assert_version(value, "1.2.3")

    def test_unreleased_package(self):
        with self.assertRaisesRegex(sync.SyncError, "has no released version"):
            self.assert_version("0.2.0", "")


class SiteGuidesTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.content = Path(tmp.name) / "content"
        self.cookbook = self.content / "cookbook"
        self.cookbook.mkdir(parents=True)
        self.write_guide("_index", "")
        self.public = {"slug": "format", "name": "Formatting", "version": "0.2.0", "source": "public"}

    def write_guide(self, name, extra):
        (self.cookbook / f"{name}.md").write_text(
            f'+++\ntitle = "Fixture"\ndescription = "Fixture description to validate the site guides."\n{extra}+++\n'
        )

    def test_twin_is_missing(self):
        self.write_guide("one", '[extra]\necosystem = "rust"\ntwin = "two"\ntested_with = { format = "0.2.0" }\n')
        with self.assertRaisesRegex(sync.SyncError, "twin 'two' must name another cookbook recipe"):
            sync.site_guides(self.content, [self.public])

    def test_unknown_or_private_package(self):
        self.write_guide("one", '[extra]\necosystem = "rust"\ntested_with = { format = "0.2.0" }\n')
        for packages in ([], [{**self.public, "source": "overlay"}]):
            with self.subTest(packages=packages):
                with self.assertRaisesRegex(sync.SyncError, "'format' is not a listed public package"):
                    sync.site_guides(self.content, packages)

    def test_unknown_ecosystem(self):
        self.write_guide("one", '[extra]\necosystem = "unknown"\ntested_with = { format = "0.2.0" }\n')
        with self.assertRaisesRegex(sync.SyncError, "unknown ecosystem"):
            sync.site_guides(self.content, [self.public])

    def test_tested_with_required(self):
        for extra in ("", "tested_with = {}\n"):
            with self.subTest(extra=extra):
                self.write_guide("one", f'[extra]\necosystem = "rust"\n{extra}')
                with self.assertRaisesRegex(sync.SyncError, "tested_with"):
                    sync.site_guides(self.content, [self.public])
