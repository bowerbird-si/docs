"""Unit tests for scripts/names.py, the hashed personal-name check.

    python3 -m unittest discover -s tests

The tests use a made-up name and their own hash list, never the real list's names.
"""

import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "scripts"))

import names  # noqa: E402

# A made-up person: first name "Jane", two-word surname "Van Placeholder".
TEST_LIST = frozenset({names.digest("jane"), names.digest("van placeholder")})


class ContainsTest(unittest.TestCase):
    def test_names_are_caught(self):
        for text in ["Copyright Jane", "by jane", "JANE", "Van Placeholder", "van  placeholder",
                     "van\nplaceholder", "Van-Placeholder", "jane-style", "jane2"]:
            with self.subTest(text=text):
                self.assertTrue(names.contains(text, TEST_LIST))

    def test_other_words_pass(self):
        for text in ["Bowerbird SI", "Janet", "janes", "vanplaceholder", "placeholder", "van", "van the placeholder", ""]:
            with self.subTest(text=text):
                self.assertFalse(names.contains(text, TEST_LIST))

    def test_hash_entries_are_normalised(self):
        self.assertEqual(names.normalise("  Van   PLACEHOLDER "), "van placeholder")
        with self.assertRaises(ValueError):
            names.normalise("one two three")


class ListTest(unittest.TestCase):
    def test_the_repository_list_loads(self):
        self.assertTrue(names.load())

    def test_a_list_holds_only_digests(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "list.sha256"
            path.write_text(f"# comment\n{names.digest('jane')}  # trailing comment\n\n")
            self.assertEqual(names.load(path), frozenset({names.digest("jane")}))
            for bad in ["jane\n", names.digest("jane").upper() + "\n", "", "# only a comment\n"]:
                with self.subTest(bad=bad):
                    path.write_text(bad)
                    with self.assertRaises(ValueError):
                        names.load(path)


if __name__ == "__main__":
    unittest.main()
