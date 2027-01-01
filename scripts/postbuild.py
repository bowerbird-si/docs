#!/usr/bin/env python3
"""Finish and check the built site in public/.

    scripts/postbuild.py write --base-url <url>      # Markdown twins, llms.txt, _headers, parity badges
    scripts/postbuild.py check --base-url <url> [--production]

`check` fails the build on a personal name anywhere in the output (search index included), and when a page of a Laravel package (or a site page while the site has one) lacks the "not
affiliated with Laravel" line, the output carries an email
address or mailto: link, a page misses its title, description, canonical URL or single H1, a same-site link or
#fragment does not resolve, or (with --production) anything from the private preview overlay appears anywhere in
the output, including the compressed Pagefind index. It also checks script origins and the production-only
Rybbit tag on every page.

Standard library only (Python 3.11+).
"""

from __future__ import annotations

import argparse
import gzip
import html
import json
import re
import shutil
import sys
import tomllib
from html.parser import HTMLParser
from pathlib import Path
from urllib.parse import unquote, urljoin, urlsplit

import names  # personal names, checked by hash (rule, 2026-12-04)

ROOT = Path(__file__).resolve().parent.parent
PUBLIC = ROOT / "public"
BUILD = ROOT / ".build"
DEFAULT_OVERLAY = Path.home() / ".config/bowerbird-oss/packages.preview.toml"
PRODUCTION_BASE = "https://oss.bowerbird.si"
DISCLAIMER = "Community package, not affiliated with Laravel."
MAILTO_LINK = re.compile(r"""href\s*=\s*["']?\s*mailto:|\]\(\s*<?mailto:|<mailto:""", re.IGNORECASE)
EMAIL_RE = re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)*\.[A-Za-z]{2,}")
# The deploy tool's link check reads href/src attributes with this regex on the raw HTML, not with a parser.
DEPLOY_ATTRIBUTE_RE = re.compile(r"""\s(?:href|src)\s*=\s*("([^"]*)"|'([^']*)')""", re.IGNORECASE)
CODE_ELEMENT_RE = re.compile(r"(<code\b[^>]*>)(.*?)(</code>)", re.IGNORECASE | re.DOTALL)
TAG_RE = re.compile(r"(<[^>]*>)")


def escape_code_quotes(text: str) -> str:
    """Escape quotes in the text inside <code> elements.

    Inline code such as `<a href="/a">` renders as text with its quotes raw. The page shows the same either way, but
    the deploy tool's regex would read the raw text as a link and fail the deploy on it.
    """
    def code(match: re.Match) -> str:
        parts = TAG_RE.split(match[2])
        parts[::2] = [part.replace('"', "&quot;").replace("'", "&#39;") for part in parts[::2]]
        return match[1] + "".join(parts) + match[3]

    return CODE_ELEMENT_RE.sub(code, text)
TEXT_SUFFIXES = {".html", ".md", ".txt", ".xml", ".json", ".css", ".js", ".svg", ".webmanifest", ""}
# Top-level output entries the site itself produces; anything else must be a published package.
SITE_ENTRIES = {
    "404.html", "index.html", "about", "how-we-build", "testing-against-php", "versioning", "security", "privacy", "launch", "css", "js", "fonts", "pagefind", "favicon.ico", "favicon.svg", "bird.svg",
    "apple-touch-icon.png", "badges", "robots.txt", "sitemap.xml", "llms.txt", "_headers", "version.json",
}


def load_manifest() -> dict:
    return json.loads((BUILD / "manifest.json").read_text())


def site_config() -> dict:
    return json.loads(re.sub(r"^\s*//.*$", "", (ROOT / "ginger-sites.json").read_text(), flags=re.M))


def enabled_rybbit(manifest: dict, base: str) -> tuple[str, str] | None:
    if base != PRODUCTION_BASE or manifest.get("preview"):
        return None
    config = tomllib.loads((ROOT / "zola.toml").read_text())
    analytics = config.get("extra", {}).get("analytics", {})
    if site_id := analytics.get("rybbit_site_id"):
        return analytics["rybbit_origin"], site_id
    return None


# ---------------------------------------------------------------------------------------------------------------
# write


def site_guides(manifest: dict) -> list[dict]:
    return [p for p in (manifest.get("start"), manifest.get("cookbook"), *manifest.get("recipes", [])) if p]


def write_llms(manifest: dict, base: str) -> None:
    lines = [
        "# Bowerbird open source",
        "",
        "> Documentation for Bowerbird's open-source libraries and tools. Each package credits the projects it "
        "builds on; the Laravel packages are community packages, not affiliated with Laravel. Every link below is "
        "the Markdown version of an HTML page at the same path without `.md`.",
        "",
    ]
    if guides := site_guides(manifest):
        lines += ["## Guides", ""]
        lines.extend(f"- [{p['title']}]({base}{p['url']}): {p['description']}" for p in guides)
        lines.append("")
    if not manifest["packages"]:
        lines += ["No package is published yet.", ""]
    for pkg in manifest["packages"]:
        credits = ", ".join(f"[{c['name']}]({c['url']})" for c in pkg["based_on"])
        disclaimer = " Community package, not affiliated with Laravel." if pkg["laravel"] else ""
        lines += [f"## {pkg['name']}: {pkg['title']} ({pkg['ecosystem_label']})", "",
                  f"{pkg['port_of'] + '. ' if pkg.get('port_of') else ''}{pkg['summary']} Based on {credits}. Status: {pkg['status']}. {'. '.join(pkg['facts'])}. "
                  f"Licence: {pkg['license']}. Install: {', '.join(pkg['artifacts'])}.{disclaimer}", ""]
        if pkg.get("parity_summary"):
            lines += [pkg["parity_summary"], ""]
        for page in pkg["pages"]:
            label = {"home": "Home", "overview": "Docs overview"}.get(page["page"], page["title"])
            lines.append(f"- [{label}]({page['twin']}): {page['description']}")
        lines.append("")
    lines += [
        "## Optional",
        "",
        f"- [About these packages]({base}/about/): how the packages follow their PHP originals, and how to "
        "report a bug or contribute",
        f"- [How we build]({base}/how-we-build/): the rules every package follows",
        f"- [Testing against PHP]({base}/testing-against-php/): how ports prove they match PHP, and parity levels",
        f"- [Versioning and support]({base}/versioning/): version numbers, breaking changes, deprecation, support",
        f"- [Security]({base}/security/): how to report a vulnerability, response times, supported versions",
        f"- [Privacy]({base}/privacy/): what this site records when you visit, and what it never does",
        f"- [Launch post]({base}/launch/): 224 Laravel packages for Rust and Go, what there is and how it is tested",
        f"- [Sitemap]({base}/sitemap.xml)",
        "",
    ]
    (PUBLIC / "llms.txt").write_text("\n".join(lines))


def write_headers(manifest: dict, base: str) -> None:
    project = site_config()["project"]
    rybbit = enabled_rybbit(manifest, base)
    analytics_source = f" {rybbit[0]}" if rybbit else ""
    csp = (f"default-src 'self'; script-src 'self' 'wasm-unsafe-eval'{analytics_source}; "
           f"style-src 'self' 'unsafe-inline'; img-src 'self' data:; font-src 'self'; "
           f"connect-src 'self'{analytics_source}; object-src 'none'; base-uri 'self'; "
           "form-action 'self'; frame-ancestors 'none'; upgrade-insecure-requests")
    rules = [
        "/*",
        f"  Content-Security-Policy: {csp}",
        "  X-Content-Type-Options: nosniff",
        "  Referrer-Policy: strict-origin-when-cross-origin",
        "  Permissions-Policy: camera=(), microphone=(), geolocation=(), payment=(), usb=()",
        "  Cross-Origin-Opener-Policy: same-origin",
        "",
        "/fonts/*",
        "  Cache-Control: public, max-age=31536000, immutable",
        "",
        "/pagefind/*",
        "  Cache-Control: public, max-age=600",
        "",
        "/badges/*",
        "  Content-Type: application/json; charset=utf-8",
        "  Access-Control-Allow-Origin: *",
        "  Cache-Control: public, max-age=3600",
        "",
        "/version.json",
        "  Cache-Control: no-store",
        "",
        "/*.md",
        "  Content-Type: text/markdown; charset=utf-8",
        "",
        "/:package/docs/:page.md",
        f"  Link: <{base}/:package/docs/:page/>; rel=\"canonical\"",
        "",
        "/:package/docs.md",
        f"  Link: <{base}/:package/docs/>; rel=\"canonical\"",
        "",
        "/llms.txt",
        "  Content-Type: text/plain; charset=utf-8",
        "",
    ]
    if any("/" in page["page"] for pkg in manifest["packages"] for page in pkg["pages"]):
        rules += ["/:package/docs/:section/:page.md",
                  f'  Link: <{base}/:package/docs/:section/:page/>; rel="canonical"', ""]
    for pkg in manifest["packages"]:
        rules += [f"/{pkg['slug']}.md", f"  Link: <{base}/{pkg['slug']}/>; rel=\"canonical\"", ""]
    # The project's pages.dev hosts are copies of the site: keep them out of search indexes.
    rules += [
        f"https://{project}.pages.dev/*",
        "  X-Robots-Tag: noindex",
        "",
        f"https://:deployment.{project}.pages.dev/*",
        "  X-Robots-Tag: noindex",
        "",
    ]
    (PUBLIC / "_headers").write_text("\n".join(rules))


def related_markdown(rows: list[dict], base: str) -> str:
    def escape(text: str) -> str:
        # Keep catalogue titles and the kit's plain-text reasons literal in Markdown.
        return re.sub(r"([\\`*_[\]<>~&])", r"\\\1", text)

    lines = ["## Related packages", ""]
    for row in rows:
        name, title = row["name"], row["title"]
        link = escape(name if name == title else f"{name} · {title}")
        lines.append(f"- [{link}]({base}/{row['slug']}/) — {escape(row['label'])}")
    return "\n".join(lines) + "\n"


def cmd_write(args: argparse.Namespace) -> int:
    base = args.base_url.rstrip("/")
    manifest = load_manifest()
    twins = BUILD / "twins"
    relations = manifest.get("package_relations", {})
    if twins.is_dir():
        for src in twins.rglob("*.md"):
            relative = src.relative_to(twins)
            dest = PUBLIC / relative
            dest.parent.mkdir(parents=True, exist_ok=True)
            rows = relations.get(src.stem) if relative.parent == Path(".") else None
            if rows:
                dest.write_text(src.read_text().rstrip() + "\n\n" + related_markdown(rows, base))
            else:
                shutil.copyfile(src, dest)
    for pkg in manifest["packages"]:
        if badge := pkg.get("parity_badge"):
            dest = PUBLIC / "badges" / pkg["slug"] / "parity.json"
            dest.parent.mkdir(parents=True, exist_ok=True)
            dest.write_text(badge, encoding="utf-8")
    for page in PUBLIC.rglob("*.html"):
        text = page.read_text(encoding="utf-8")
        escaped = escape_code_quotes(text)
        if escaped != text:
            page.write_text(escaped, encoding="utf-8")
    write_llms(manifest, base)
    write_headers(manifest, base)
    print(f"wrote twins, llms.txt, _headers and parity badges for {len(manifest['packages'])} package(s)")
    return 0


# ---------------------------------------------------------------------------------------------------------------
# check


class ScriptSources(HTMLParser):
    def __init__(self) -> None:
        super().__init__()
        self.sources: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag == "script":
            self.sources.extend(value or "" for key, value in attrs if key == "src")


class TagHrefs(HTMLParser):
    """href attributes of real tags; an href shown as text (inside <code>, escaped) is data, not a link."""

    def __init__(self) -> None:
        super().__init__()
        self.hrefs: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        self.hrefs.extend(value for key, value in attrs if key == "href" and value)


class TagReferences(HTMLParser):
    """href and src attributes of real tags, as the deploy tool reads them."""

    def __init__(self) -> None:
        super().__init__()
        self.references: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        self.references.extend(value for key, value in attrs if key in ("href", "src") and value)


def tag_references(text: str) -> list[str]:
    parser = TagReferences()
    parser.feed(text)
    parser.close()
    return parser.references


def tag_hrefs(text: str) -> list[str]:
    parser = TagHrefs()
    parser.feed(text)
    parser.close()
    return parser.hrefs


def web_origin(url: str) -> tuple[str, str, int] | None:
    try:
        parts = urlsplit(url)
        default_ports = {"http": 80, "https": 443}
        if parts.hostname and parts.scheme in default_ports:
            port = parts.port if parts.port is not None else default_ports[parts.scheme]
            return parts.scheme, parts.hostname, port
    except ValueError:
        pass
    return None


def check_scripts(text: str, base: str, rybbit: tuple[str, str] | None) -> list[str]:
    parser = ScriptSources()
    parser.feed(text)
    parser.close()
    allowed = {web_origin(base)}
    if rybbit:
        allowed.add(web_origin(rybbit[0]))
    findings = []
    for src in parser.sources:
        # Browsers treat backslashes as slashes in HTTP(S) URLs and accept extra leading slashes.
        ref = src.translate(str.maketrans("\\", "/", "\t\r\n")).strip()
        if ref.startswith("//"):
            ref = "//" + ref.lstrip("/")
        try:
            parts = urlsplit(ref)
            origin = web_origin(ref if parts.scheme else urljoin(base + "/", ref))
        except ValueError:
            origin = None
        if origin is None or origin not in allowed:
            findings.append(f"unexpected script src {src!r}")
    if rybbit and f"{rybbit[0]}/api/script.js?siteId={rybbit[1]}" not in parser.sources:
        findings.append("missing Rybbit script")
    return findings


def text_files() -> list[Path]:
    return [p for p in PUBLIC.rglob("*") if p.is_file() and p.suffix in TEXT_SUFFIXES
            and "pagefind" not in p.relative_to(PUBLIC).parts]


def pagefind_texts() -> list[tuple[Path, str]]:
    out = []
    for p in (PUBLIC / "pagefind").rglob("*") if (PUBLIC / "pagefind").is_dir() else []:
        if not p.is_file():
            continue
        data = p.read_bytes()
        try:
            data = gzip.decompress(data)
        except (OSError, EOFError):
            pass
        out.append((p, data.decode("utf-8", "replace")))
    return out


def page_url_to_file(path: str) -> Path | None:
    path = unquote(path)
    candidate = PUBLIC / path.lstrip("/")
    for option in (candidate / "index.html", candidate, Path(str(candidate) + ".html")):
        if option.is_file():
            return option
    return None


def forbidden_from_overlay(overlay: Path, published: set[str]) -> list[str]:
    if not overlay.exists():
        return []
    data = tomllib.loads(overlay.read_text())
    words: list[str] = []
    for entry in data.get("package", []):
        if entry.get("slug") in published:
            continue
        words += [entry.get("name", ""), entry.get("repo", ""), *entry.get("crates", [])]
        words.append(f"/{entry.get('slug', '')}/")
    return sorted({w for w in words if w and len(w) > 3})


def check_package_relations(manifest: dict, *, production: bool) -> list[str]:
    listed = {pkg["slug"] for pkg in manifest["packages"] if not production or pkg["source"] == "public"}
    findings = []
    for slug, rows in manifest.get("package_relations", {}).items():
        if slug not in listed:
            findings.append(f"related packages for unlisted package {slug}")
        for row in rows:
            if row["slug"] not in listed:
                findings.append(f"{slug}: related package {row['slug']} is not listed in this build")
    return findings


def cmd_check(args: argparse.Namespace) -> int:
    base = args.base_url.rstrip("/")
    host = urlsplit(base).netloc
    manifest = load_manifest()
    rybbit = enabled_rybbit(manifest, base)
    findings = check_package_relations(manifest, production=args.production)
    published = {p["slug"] for p in manifest["packages"]}
    guide_paths = {p["url"].strip("/") + "/index.html" for p in site_guides(manifest)}
    site_entries = SITE_ENTRIES | {path.split("/")[0] for path in guide_paths}
    for path in sorted(guide_paths):
        if not (PUBLIC / path).is_file():
            findings.append(f"missing {path}")

    if args.production and manifest.get("preview"):
        findings.append("the manifest comes from a preview sync; production must be synced without --preview")

    badges = PUBLIC / "badges"
    if badges.is_dir():
        for entry in sorted(badges.iterdir()):
            if entry.name not in published:
                findings.append(f"unexpected badge folder {entry.relative_to(PUBLIC)} (not a published package)")

    html_files = [p for p in PUBLIC.rglob("*.html") if "pagefind" not in p.relative_to(PUBLIC).parts]
    laravel = {p["slug"]: p["laravel"] for p in manifest["packages"]}
    ids_cache: dict[Path, set[str]] = {}

    def ids_of(path: Path) -> set[str]:
        if path not in ids_cache:
            ids_cache[path] = set(re.findall(r'\sid="([^"]+)"', path.read_text()))
        return ids_cache[path]

    for page in html_files:
        rel = page.relative_to(PUBLIC).as_posix()
        if rel.startswith("cookbook/") and rel not in guide_paths:
            findings.append(f"{rel}: not a validated cookbook page")
        text = page.read_text()
        findings.extend(f"{rel}: {finding}" for finding in check_scripts(text, base, rybbit))
        top = rel.split("/")[0]
        needs_disclaimer = laravel[top] if top in laravel else manifest.get("has_laravel", False)
        if needs_disclaimer and DISCLAIMER not in html.unescape(text):
            findings.append(f"{rel}: missing “{DISCLAIMER}”")
        if rel == "404.html":
            continue
        if len(re.findall(r"<h1[\s>]", text)) != 1:
            findings.append(f"{rel}: needs exactly one <h1>")
        title = re.search(r"<title>([^<]+)</title>", text)
        if not title or len(html.unescape(title.group(1))) > 80:
            findings.append(f"{rel}: <title> missing or longer than 80 characters")
        desc = re.search(r'<meta name="description" content="([^"]*)"', text)
        if not desc or not 40 <= len(html.unescape(desc.group(1))) <= 200:
            findings.append(f"{rel}: meta description missing or outside 40–200 characters")
        canonical = re.findall(r'<link rel="canonical" href="([^"]+)"', text)
        expected = base + "/" + (rel[: -len("index.html")] if rel.endswith("index.html") else rel)
        if canonical != [expected]:
            findings.append(f"{rel}: canonical {canonical} should be [{expected}]")
        if "application/ld+json" in text:
            for block in re.findall(r'<script type="application/ld\+json">(.*?)</script>', text, re.S):
                try:
                    json.loads(block)
                except json.JSONDecodeError as error:
                    findings.append(f"{rel}: invalid JSON-LD ({error})")
        real = set(tag_references(text))
        for match in DEPLOY_ATTRIBUTE_RE.finditer(text):
            reference = html.unescape(match[2] if match[2] is not None else match[3])
            if reference.startswith("/") and not reference.startswith("//") and reference not in real:
                findings.append(f"{rel}: text {match[0].strip()!r} reads as a link to the deploy tool's check; "
                                "escape its quotes")
        for href in tag_hrefs(text):  # HTMLParser already unescapes attribute values
            parts = urlsplit(href)
            if parts.scheme in ("http", "https") and parts.netloc != host:
                continue
            if parts.scheme not in ("", "http", "https") or href.startswith("//"):
                continue
            path = parts.path or "/" + rel
            if not parts.path:
                target = page
            else:
                target = page_url_to_file(path)
            if target is None:
                if not (PUBLIC / unquote(path).lstrip("/")).exists():
                    findings.append(f"{rel}: broken link {href}")
                continue
            if parts.fragment and target.suffix == ".html" and unquote(parts.fragment) not in ids_of(target):
                findings.append(f"{rel}: link {href} points at a missing anchor")

    for path in text_files():
        rel = path.relative_to(PUBLIC).as_posix()
        text = path.read_text(errors="replace")
        # A mailto: link, not the word: package docs may mention the scheme in prose or code.
        if MAILTO_LINK.search(text):
            findings.append(f"{rel}: contains a mailto: link")
        for match in EMAIL_RE.findall(text):
            if not match.endswith((".png", ".svg", ".woff2", ".js", ".css")):
                findings.append(f"{rel}: contains an email address")
                break
        if names.contains(text):
            findings.append(f"{rel}: contains a personal name")

    for path, text in pagefind_texts():
        if names.contains(text):
            findings.append(f"{path.relative_to(PUBLIC)}: the search index contains a personal name")

    for pkg in manifest["packages"]:
        for page in pkg["pages"]:
            twin = PUBLIC / page["twin"].replace(base, "").lstrip("/")
            if not twin.is_file():
                findings.append(f"missing Markdown twin {twin.relative_to(PUBLIC)}")
            elif pkg["laravel"] and DISCLAIMER not in twin.read_text():
                findings.append(f"{twin.relative_to(PUBLIC)}: missing “{DISCLAIMER}”")

    for required in ("llms.txt", "sitemap.xml", "robots.txt", "_headers", "404.html", "index.html"):
        if not (PUBLIC / required).is_file():
            findings.append(f"missing {required}")

    if args.production:
        for entry in PUBLIC.iterdir():
            name = entry.name
            if name in site_entries or name in published or (name.endswith(".md") and name[:-3] in published):
                continue
            findings.append(f"unexpected top-level output entry {name!r} (not a published package)")
        forbidden = forbidden_from_overlay(args.overlay, published)
        if forbidden:
            sources = [(p, p.read_text(errors="replace")) for p in text_files()] + pagefind_texts()
            # A slug such as "/countries/" is only a leak as a top-level path (a link to the
            # unpublished package), not inside a published package's own path such as
            # "/iban/docs/countries/".
            def mentions(word: str, text: str) -> bool:
                if not (word.startswith("/") and word.endswith("/")):
                    return word in text
                top = rf"(?:(?<![\w./-])|(?<={re.escape(host)})){re.escape(word)}"
                return re.search(top, text) is not None

            for path, text in sources:
                for word in forbidden:
                    if mentions(word, text):
                        findings.append(f"{path.relative_to(PUBLIC)}: mentions unpublished {word!r}")
        sitemap = (PUBLIC / "sitemap.xml").read_text()
        for loc in re.findall(r"<loc>([^<]+)</loc>", sitemap):
            segment = urlsplit(loc).path.strip("/").split("/")[0]
            if segment and segment not in published and segment not in site_entries:
                findings.append(f"sitemap.xml lists {loc}, outside the published packages")

    if findings:
        for finding in findings[:200]:
            print(f"✗ {finding}", file=sys.stderr)
        if len(findings) > 200:
            print(f"✗ …and {len(findings) - 200} more", file=sys.stderr)
        return 1
    print(f"✓ checked {len(html_files)} pages ({'production' if args.production else 'preview'})")
    return 0


def main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = parser.add_subparsers(dest="command", required=True)
    write = sub.add_parser("write")
    write.add_argument("--base-url", required=True)
    check = sub.add_parser("check")
    check.add_argument("--base-url", required=True)
    check.add_argument("--production", action="store_true")
    check.add_argument("--overlay", type=Path, default=DEFAULT_OVERLAY)
    args = parser.parse_args(argv)
    return cmd_write(args) if args.command == "write" else cmd_check(args)


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
