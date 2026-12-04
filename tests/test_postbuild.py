"""Unit tests for scripts/postbuild.py checks.

    python3 -m unittest discover -s tests
"""

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "scripts"))

import postbuild  # noqa: E402


class MailtoTest(unittest.TestCase):
    def test_links_are_caught(self):
        for text in ['<a href="mailto:x">', "<a href='mailto:x'>", "<a href=mailto:x>", "[a](mailto:x)", "<mailto:x>"]:
            with self.subTest(text=text):
                self.assertTrue(postbuild.MAILTO_LINK.search(text))

    def test_the_word_in_prose_or_code_is_not_a_link(self):
        for text in ["attached <code>mailto:</code> and <code>xmpp:</code> prefixes", "`mailto:` and `xmpp:`"]:
            with self.subTest(text=text):
                self.assertFalse(postbuild.MAILTO_LINK.search(text))


class PersonalNameTest(unittest.TestCase):
    def test_names_are_caught(self):
        for text in ["Copyright Rutger", "by rutger", "De Maeyer", "de  maeyer"]:
            with self.subTest(text=text):
                self.assertTrue(postbuild.PERSONAL_NAME.search(text))

    def test_other_words_pass(self):
        for text in ["Bowerbird SI", "rutgers-style", "demaeyerx", "Rutgerson"]:
            with self.subTest(text=text):
                self.assertFalse(postbuild.PERSONAL_NAME.search(text))


if __name__ == "__main__":
    unittest.main()
