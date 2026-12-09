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


if __name__ == "__main__":
    unittest.main()


class CodeQuotesTest(unittest.TestCase):
    def test_quotes_in_code_text_are_escaped_and_tags_are_kept(self):
        page = ('<p><a href="/real/">x</a> <code>&lt;a href="/a"&gt;A&lt;/a&gt;</code></p>'
                '<pre><code class="language-rust"><span style="color: red;">"/b"</span> \'c\'</code></pre>')
        escaped = postbuild.escape_code_quotes(page)
        self.assertIn('<a href="/real/">', escaped)
        self.assertIn("<code>&lt;a href=&quot;/a&quot;&gt;A&lt;/a&gt;</code>", escaped)
        self.assertIn('<span style="color: red;">&quot;/b&quot;</span> &#39;c&#39;', escaped)
        refs = [m[2] or m[3] for m in postbuild.DEPLOY_ATTRIBUTE_RE.finditer(escaped)]
        self.assertEqual(refs, ["/real/"])

    def test_tag_references_are_real_attributes_only(self):
        page = '<img src="/i.png"><a href="/x/">x</a><code>&lt;a href="/a"&gt;</code>'
        self.assertEqual(postbuild.tag_references(page), ["/i.png", "/x/"])
