#!/usr/bin/env python3
"""Pull each package's docs into content/ from its repository at a pinned commit.

    scripts/sync.py check-package <dir> --slug S --ecosystem E [--entry FILE] [--kit-dir DIR] [--registry] [--json]
    scripts/sync.py --base-url https://oss.bowerbird.si             # production: public catalog only
    scripts/sync.py --base-url <url> --preview [--overlay <file>]   # tailnet preview: public catalog + private overlay

Production reads only packages.toml and fetches anonymously, so it can only publish what anyone can fetch.
A preview also reads the private overlay (default ~/.config/bowerbird-oss/packages.preview.toml) and may use
the box's GitHub login. Nothing from a package repository is ever executed: the script reads Markdown, rewrites
links, adds GitHub-compatible heading IDs and writes:

- content/<slug>/_index.md, the package's home page (from docs/home.toml in the package repository, if present),
- content/<slug>/docs/_index.md and content/<slug>/docs/<page>.md, its documentation, for Zola,
- .build/twins/<slug>.md, <slug>/docs.md and <slug>/docs/<page>.md, the Markdown twins with absolute links,
- .build/manifest.json, which postbuild.py reads for llms.txt and the output checks.

Standard library only (Python 3.11+).
"""

from __future__ import annotations

import argparse
import hashlib
import html
import importlib
import json
import os
import posixpath
import re
import shutil
import subprocess
import sys
import tempfile
import tomllib
import unicodedata
from datetime import UTC, datetime
from functools import cache
from urllib.parse import unquote, urlsplit

from dataclasses import dataclass, field, replace
from pathlib import Path

import facts as package_facts
import names  # public-site rule: no personal names, checked by hash (rule of 2026-12-04)
from postbuild import PRODUCTION_BASE, SITE_ENTRIES

ROOT = Path(__file__).resolve().parent.parent
CONTENT = ROOT / "content"
BUILD = ROOT / ".build"
# The site's own pages; everything else in content/ is generated.
WHY_PUNCTUATION = """.,;:'"()/&+-"""
WHY_LINK_RE = re.compile(r"(?:https?://|www\.)\S+", re.I)
SITE_PAGES = ("about", "how-we-build", "testing-against-php", "versioning", "security", "privacy", "launch")
OPTIONAL_SITE_SECTIONS = ("start", "cookbook")
TRACKED_CONTENT = {"_index.md", "start.md", "cookbook", *(f"{page}.md" for page in SITE_PAGES)}
KIT_REPO = "https://github.com/bowerbird-si/package-kit.git"  # the package kit (formerly bowerbird-si/.github)
DEFAULT_OVERLAY = Path.home() / ".config/bowerbird-oss/packages.preview.toml"

# Top-level URL segments the site itself uses; a package slug may not take one.
RESERVED_SLUGS = {
    *SITE_PAGES, *OPTIONAL_SITE_SECTIONS, "css", "fonts", "img", "js", "pagefind", "search", "static", "llms", "sitemap", "robots",
    "404", "index", "packages", "api", "version", "badges",
}
STATUSES = {"unreleased": "Unreleased", "alpha": "Alpha", "beta": "Beta", "stable": "Stable"}
KIT_STATUSES = {"pre-release": "unreleased", "alpha": "alpha", "beta": "beta", "stable": "stable"}
# What a package is for. `laravel` marks the ecosystems whose pages carry "not affiliated with Laravel".
ECOSYSTEMS = {
    "laravel-rust": {"label": "Laravel for Rust", "laravel": True, "artifacts": "Crates"},
    "laravel-go": {"label": "Laravel for Go", "laravel": True, "artifacts": "Go modules"},
    "laravel-php": {"label": "Laravel", "laravel": True, "artifacts": "Composer packages"},
    "rust": {"label": "Rust", "laravel": False, "artifacts": "Crates"},
    "php": {"label": "PHP", "laravel": False, "artifacts": "Composer packages"},
    "typescript": {"label": "TypeScript", "laravel": False, "artifacts": "npm packages"},
    "python": {"label": "Python", "laravel": False, "artifacts": "PyPI packages"},
    "go": {"label": "Go", "laravel": False, "artifacts": "Go modules"},
    "tool": {"label": "Tools", "laravel": False, "artifacts": "Releases"},
}
HOME_KEYS = {"tagline", "lead", "install", "feature", "example"}
ASSET_EXTENSIONS = {".png", ".jpg", ".jpeg", ".gif", ".svg", ".webp", ".avif"}
# rustdoc code block attributes; they are not languages.
RUSTDOC_ATTRS = {"ignore", "no_run", "should_panic", "compile_fail", "test_harness", "standalone_crate"}
LANG_ALIASES = {"text": "", "txt": "", "plain": "", "plaintext": "", "console": "shellsession", "sh": "shellscript",
                "bash": "shellscript", "shell": "shellscript", "zsh": "shellscript", "jinja2": "jinja", "j2": "jinja"}
SLUG_RE = re.compile(r"^[a-z][a-z0-9-]{1,30}$")
SHA_RE = re.compile(r"^[0-9a-f]{40}$")
REPO_RE = re.compile(r"^bowerbird-si/[A-Za-z0-9._-]+$")
SCHEME_RE = re.compile(r"^[a-zA-Z][a-zA-Z0-9+.-]*:")
FENCE_RE = re.compile(r"^( {0,3})(`{3,}|~{3,})(.*)$")
ATX_RE = re.compile(r"^( {0,3})(#{1,6})[ \t]+(.*?)(?:[ \t]+#+)?[ \t]*$")
# Only the label can span lines; keep the target and its optional title on one line.
INLINE_LINK_RE = re.compile(
    r"(!?)\[((?:[^\[\]]|\[[^\[\]]*\])*)\]\([^\S\n]*(<[^>\n]*>|[^)\s]+)"
    r"""((?:[^\S\n]+"[^"\n]*"|[^\S\n]+'[^'\n]*')?)[^\S\n]*\)"""
)
REF_DEF_RE = re.compile(r"^( {0,3}\[[^\]]+\]:[ \t]*)(<[^>\n]*>|\S+)(.*)$")
HTML_ATTR_RE = re.compile(r"""(\s(?:href|src)\s*=\s*)(["'])(.*?)\2""", re.IGNORECASE)
WEB_URL_RE = re.compile(r"""(?<![\w+.-])https?://[^\s<>"'`()\[\]\\]+""", re.IGNORECASE)
EMAIL_RE = re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)*\.[A-Za-z]{2,}")
# A Markdown link or image with an empty destination, such as `[User]()`; Zola refuses to render it.
EMPTY_LINK_RE = re.compile(r"!?\[[^\]\n]*\]\(\s*\)")


class SyncError(Exception):
    pass


# ---------------------------------------------------------------------------------------------------------------
# Catalog


@dataclass
class RelationInputs:
    twin_repo: str = ""
    related: list[tuple[str, str]] = field(default_factory=list)
    dependencies: set[str] = field(default_factory=set)


@dataclass
class Package:
    slug: str
    name: str
    title: str
    summary: str
    repo: str
    ref: str
    docs_dir: str
    ecosystem: str
    artifacts: list[str]
    status: str
    license: str
    based_on: list[dict]
    used_in_bowerbird: bool
    trust_line: bool
    maintenance: str = "active"  # active | maintenance | unmaintained (required in the catalog)
    changelog: str | None = None
    notice: str | None = None
    extra_pages: list[str] = field(default_factory=list)
    exclude: list[str] = field(default_factory=list)
    home: str = ""          # repository path of the home page data; default <docs_dir>/home.toml
    source: str = "public"  # public | overlay
    catalog_claims: dict = field(default_factory=dict)
    artifact_licenses: dict[str, str] = field(default_factory=dict)
    community: bool = False  # link the Bowerbird community from the package's links
    independent_crates: bool = False  # from kit.toml
    kind: str = ""  # from kit.toml, when present
    relation_inputs: RelationInputs = field(default_factory=RelationInputs)

    @property
    def licence_label(self) -> str:
        if not self.artifact_licenses:
            return self.license
        terms = ", ".join(f"{name}: {self.artifact_licenses[name]}" for name in self.artifacts
                          if name in self.artifact_licenses)
        return f"{self.license} ({terms})"

    @property
    def eco(self) -> dict:
        return ECOSYSTEMS[self.ecosystem]

    @property
    def is_local(self) -> bool:
        return self.repo.startswith("file://")

    @property
    def web_url(self) -> str:
        return f"https://github.com/{self.repo}"


def _req(entry: dict, key: str, kind: type, where: str):
    value = entry.get(key)
    if not isinstance(value, kind) or (kind is str and not value):
        raise SyncError(f"{where}: `{key}` must be a non-empty {kind.__name__}")
    return value


CLAIMS = ("maintenance", "trust_line", "used_in_bowerbird")


def parse_package(entry: dict, where: str, source: str, allow_local: bool) -> Package:
    known = {"slug", "name", "title", "summary", "repo", "ref", "docs_dir", "ecosystem", "artifacts", "status",
             "license", "based_on", "used_in_bowerbird", "trust_line", "changelog", "notice", "extra_pages",
             "exclude", "home", "maintenance", "artifact_licenses", "community"}
    unknown = set(entry) - known
    if unknown:
        raise SyncError(f"{where}: unknown keys {sorted(unknown)}")
    public_data = json.dumps(entry, ensure_ascii=False, default=str)
    if names.contains(public_data):
        raise SyncError(f"{where}: contains a personal name (public sites name no one)")
    if EMAIL_RE.search(public_data) or "mailto:" in public_data.lower():
        raise SyncError(f"{where}: contains an email address or mailto: link")
    slug = _req(entry, "slug", str, where)
    if not SLUG_RE.match(slug) or slug in RESERVED_SLUGS:
        raise SyncError(f"{where}: slug {slug!r} is invalid or reserved")
    repo = _req(entry, "repo", str, where)
    if not REPO_RE.match(repo) and not (allow_local and repo.startswith("file://")):
        raise SyncError(f"{where}: repo {repo!r} must be bowerbird-si/<name>")
    ref = _req(entry, "ref", str, where)
    if not SHA_RE.match(ref):
        raise SyncError(f"{where}: ref must be a full 40-character commit SHA")
    status = _req(entry, "status", str, where) if "status" in entry else ""
    if status and status not in STATUSES:
        raise SyncError(f"{where}: status must be one of {sorted(STATUSES)}")
    based_on = _req(entry, "based_on", list, where)
    if not based_on:
        raise SyncError(f"{where}: based_on must credit at least one upstream project")
    for i, credit in enumerate(based_on):
        for key in ("name", "url", "role"):
            if not isinstance(credit, dict) or not isinstance(credit.get(key), str) or not credit[key]:
                raise SyncError(f"{where}: based_on[{i}].{key} must be a non-empty string")
        if not credit["url"].startswith("https://"):
            raise SyncError(f"{where}: based_on[{i}].url must be https")
    ecosystem = _req(entry, "ecosystem", str, where)
    if ecosystem not in ECOSYSTEMS:
        raise SyncError(f"{where}: ecosystem must be one of {sorted(ECOSYSTEMS)}")
    artifacts = _req(entry, "artifacts", list, where)
    if not artifacts or not all(isinstance(artifact, str) and artifact.strip() for artifact in artifacts):
        raise SyncError(f"{where}: artifacts must list at least one non-empty string")
    artifact_licenses = entry.get("artifact_licenses", {})
    if not isinstance(artifact_licenses, dict) or any(
            key not in artifacts or not isinstance(term, str) or not re.fullmatch(r"[A-Za-z0-9 .()+-]+", term)
            or not term.strip() for key, term in artifact_licenses.items()):
        raise SyncError(f"{where}: artifact_licenses must map listed artifacts to SPDX expressions")
    if artifact_licenses and ecosystem not in package_facts.RUST:
        raise SyncError(f"{where}: artifact_licenses is only supported for Rust")
    # Claims are opt-in: both default to false, and true must be stated (and true) in the entry.
    for flag in ("used_in_bowerbird", "trust_line", "community"):
        if not isinstance(entry.get(flag, False), bool):
            raise SyncError(f"{where}: `{flag}` must be true or false")
    maintenance = _req(entry, "maintenance", str, where) if "maintenance" in entry else ""
    if maintenance and maintenance not in package_facts.MAINTENANCE:
        raise SyncError(f"{where}: maintenance must be one of {sorted(package_facts.MAINTENANCE)}")
    docs_dir = _req(entry, "docs_dir", str, where).strip("/")
    if ".." in docs_dir.split("/"):
        raise SyncError(f"{where}: docs_dir must stay inside the repository")
    return Package(
        slug=slug, name=_req(entry, "name", str, where), title=_req(entry, "title", str, where),
        summary=_req(entry, "summary", str, where), repo=repo, ref=ref, docs_dir=docs_dir, ecosystem=ecosystem,
        artifacts=artifacts,
        status=status, license=_req(entry, "license", str, where), based_on=based_on,
        used_in_bowerbird=entry.get("used_in_bowerbird", False), trust_line=entry.get("trust_line", False),
        maintenance=maintenance,
        changelog=entry.get("changelog"), notice=entry.get("notice"),
        extra_pages=list(entry.get("extra_pages", [])), exclude=list(entry.get("exclude", [])),
        home=entry.get("home") or f"{docs_dir}/home.toml", source=source,
        catalog_claims={key: entry[key] for key in (*CLAIMS, "status") if key in entry},
        artifact_licenses=artifact_licenses, community=entry.get("community", False),
    )


def load_catalog(public: Path, overlay: Path | None, allow_local: bool = False) -> list[Package]:
    packages: list[Package] = []
    for path, source in [(public, "public"), (overlay, "overlay")]:
        if path is None:
            continue
        if source == "overlay" and not path.exists():
            continue
        data = tomllib.loads(path.read_text())
        if set(data) - {"package"}:
            raise SyncError(f"{path}: only [[package]] entries are allowed")
        for i, entry in enumerate(data.get("package", [])):
            packages.append(parse_package(entry, f"{path.name} package[{i}]", source, allow_local))
    seen: set[str] = set()
    for p in packages:
        if p.slug in seen:
            raise SyncError(f"duplicate package slug {p.slug!r}")
        seen.add(p.slug)
    return packages


# ---------------------------------------------------------------------------------------------------------------
# Package relations


def conventional_twin_repo(repo: str) -> str:
    for source, target in (("laravel-rust-", "laravel-go-"), ("laravel-go-", "laravel-rust-")):
        prefix = f"bowerbird-si/{source}"
        if repo.startswith(prefix) and len(repo) > len(prefix):
            return "bowerbird-si/" + target + repo[len(prefix):]
    return ""


def parse_readme_relations(readme: dict, repo: str, where: str) -> RelationInputs:
    def repo_reference(value: object, key: str) -> str:
        if not isinstance(value, str) or not re.fullmatch(r"[A-Za-z0-9._-]+", value) or value in {".", ".."}:
            raise SyncError(f"{where} {key} must be a bowerbird-si repository name")
        return f"bowerbird-si/{value.lower()}"

    own_repo = repo.lower()
    twin_repo = repo_reference(readme["twin"], "twin") if "twin" in readme else ""
    if twin_repo == own_repo:
        raise SyncError(f"{where} twin cannot refer to this package")
    related = readme.get("related", [])
    if not isinstance(related, list) or len(related) > 6:
        raise SyncError(f"{where} related must be an array of at most 6 entries")
    rows = []
    seen = set()
    for i, entry in enumerate(related, 1):
        field_name = f"related entry {i}"
        if not isinstance(entry, dict) or set(entry) != {"package", "why"}:
            raise SyncError(f"{where} {field_name} must contain package and why")
        target = repo_reference(entry["package"], f"{field_name} package")
        if target == own_repo:
            raise SyncError(f"{where} {field_name} cannot refer to this package")
        if target in {twin_repo, conventional_twin_repo(own_repo)}:
            raise SyncError(f"{where} {field_name} duplicates the language twin")
        if target in seen:
            raise SyncError(f"{where} {field_name} duplicates a related package")
        why = _plain(entry["why"], f"{where} {field_name} why", 80, required=True)
        if why.endswith("."):
            raise SyncError(f"{where} {field_name} why must not end with a period")
        # The package kit's rule (kit/config.py at kit-v0.3.2): letters, digits, spaces and a little punctuation.
        if (entry["why"].splitlines() != [entry["why"]] or why.startswith("-")
                or any(not (c.isalpha() or c.isdecimal() or c in " " + WHY_PUNCTUATION) for c in why)):
            raise SyncError(f"{where} {field_name} why must be plain text: letters, digits, spaces and "
                            f"{WHY_PUNCTUATION!r}, with no leading hyphen")
        if WHY_LINK_RE.search(why):
            raise SyncError(f"{where} {field_name} why must not contain a link")
        if names.contains(why):
            raise SyncError(f"{where} {field_name} why contains a personal name")
        seen.add(target)
        rows.append((target, why))
    return RelationInputs(twin_repo=twin_repo, related=rows)


def resolve_relations(packages: list[Package], inputs: dict[str, RelationInputs]) -> dict[str, list[dict]]:
    """Resolve sources against this build's catalogue, then order the rows for both outputs."""
    by_slug = {p.slug: p for p in packages}
    by_repo = {p.repo.lower(): p for p in packages if not p.is_local}
    crates = {artifact: p.slug for p in packages if p.ecosystem in package_facts.RUST for artifact in p.artifacts}
    modules = {artifact: p.slug for p in packages if p.ecosystem in package_facts.GO for artifact in p.artifacts}
    # A nested module belongs to the most specific listed module, with a path segment boundary.
    module_paths = sorted(modules, key=len, reverse=True)
    depends_on: dict[str, set[str]] = {p.slug: set() for p in packages}
    used_by: dict[str, set[str]] = {p.slug: set() for p in packages}
    for p in packages:
        for artifact in inputs[p.slug].dependencies.difference(p.artifacts):
            if p.ecosystem in package_facts.GO:
                target = next((modules[m] for m in module_paths if artifact == m or artifact.startswith(m + "/")), None)
            else:
                target = crates.get(artifact)
            if target and target != p.slug:
                depends_on[p.slug].add(target)
                used_by[target].add(p.slug)

    def row(kind: str, package: Package, label: str) -> dict:
        return {"kind": kind, "slug": package.slug, "name": package.name, "title": package.title, "label": label}

    # The reverse of curated links: a companion that names a package shows up on that package's page,
    # so oxblade lists every package that declares it as related.
    related_by: dict[str, set[str]] = {p.slug: set() for p in packages}
    for p in packages:
        for repo, _ in inputs[p.slug].related:
            target = by_repo.get(repo)
            if target is not None and target.slug != p.slug:
                related_by[target.slug].add(p.slug)

    declared_twin_of: dict[str, Package] = {}
    for p in packages:
        target = by_repo.get(inputs[p.slug].twin_repo) if inputs[p.slug].twin_repo else None
        if target is not None and target.slug != p.slug:
            declared_twin_of.setdefault(target.slug, p)

    output = {}
    for p in packages:
        source = inputs[p.slug]
        twin = by_repo.get(conventional_twin_repo(p.repo.lower()))
        if twin is None and source.twin_repo:
            twin = by_repo.get(source.twin_repo)
        elif twin is None:
            slug = p.slug.removeprefix("go-") if p.slug.startswith("go-") else f"go-{p.slug}"
            candidate = by_slug.get(slug)
            if candidate and ((p.ecosystem in package_facts.GO and candidate.ecosystem in package_facts.RUST)
                              or (p.ecosystem in package_facts.RUST and candidate.ecosystem in package_facts.GO)):
                twin = candidate
        if twin is None:
            # Twins are symmetric: when only the other package declares `[readme] twin`, link back to it.
            twin = declared_twin_of.get(p.slug)
        rows = [row("twin", twin, f"The same package for {twin.eco['label']}")] if twin else []
        curated = set()
        for repo, why in source.related:
            target = by_repo.get(repo)
            if target is None:
                continue
            if target == twin:
                raise SyncError(f"{p.slug}: kit.toml [readme] related entry duplicates the language twin")
            # The kit lowercases `why` to fit its README sentence; on the site it stands alone, so capitalise it.
            rows.append(row("related", target, why[:1].upper() + why[1:]))
            curated.add(target.slug)
        shown = set(curated) | ({twin.slug} if twin else set())
        for kind, targets, label in (("depends_on", depends_on[p.slug], "This package depends on it"),
                                     ("used_by", used_by[p.slug], "Depends on this package"),
                                     ("related_by", related_by[p.slug], "Works with this package")):
            fresh = sorted(targets - shown)
            rows.extend(row(kind, by_slug[slug], label) for slug in fresh)
            shown.update(fresh)
        output[p.slug] = rows
    return output


# ---------------------------------------------------------------------------------------------------------------
# Fetching


def _git(args: list[str], cwd: Path, anonymous: bool) -> str:
    env = dict(os.environ, GIT_TERMINAL_PROMPT="0")
    if anonymous:
        # No global or system config: no credential helper, so only public repositories can be fetched.
        env.update(GIT_CONFIG_GLOBAL="/dev/null", GIT_CONFIG_NOSYSTEM="1")
    # No background auto-gc or maintenance in the cache: a detached gc rewriting .git/shallow raced the next
    # fetch ("shallow file has changed since we read it") when many packages share one kit checkout.
    quiet = ["-c", "gc.auto=0", "-c", "maintenance.auto=false"]
    result = subprocess.run(["git", *quiet, *args], cwd=cwd, env=env, capture_output=True, text=True)
    if result.returncode != 0:
        raise SyncError(f"git {' '.join(args[:2])} failed in {cwd}: {result.stderr.strip()[-500:]}")
    return result.stdout


def _fetch_branch_pin(ref: str, dest: Path, url: str, branch: str, tracking_ref: str,
                      *, anonymous: bool, off_branch_error: str) -> Path:
    """Refresh one branch and check out the pin after proving its ancestry."""
    dest.mkdir(parents=True, exist_ok=True)
    fetch_branch = ["fetch", "-q", "--no-tags", url, f"+{branch}:{tracking_ref}"]
    depth = 8
    if not (dest / ".git").is_dir():
        _git(["init", "-q"], dest, anonymous)
        _git([*fetch_branch, f"--depth={depth}"], dest, anonymous)
    else:
        _git(fetch_branch, dest, anonymous)
    while subprocess.run(["git", "merge-base", "--is-ancestor", ref, tracking_ref], cwd=dest,
                         capture_output=True).returncode:
        # Older cache entries or rewritten branches can leave shallow commits
        # behind. Only shallow boundaries reachable from this branch matter.
        shallow = dest / ".git" / "shallow"
        if not shallow.exists():
            raise SyncError(off_branch_error)
        roots = _git(["rev-list", "--max-parents=0", tracking_ref], dest, anonymous).splitlines()
        if set(shallow.read_text().splitlines()).isdisjoint(roots):
            raise SyncError(off_branch_error)
        _git([*fetch_branch, f"--deepen={depth}"], dest, anonymous)
        depth *= 2
    _git(["checkout", "-q", "--detach", ref], dest, anonymous)
    return dest


def fetch(package: Package, cache: Path, anonymous: bool) -> Path:
    """A checkout of exactly package.ref, cached by repository and commit."""
    key = package.repo.replace("file://", "local/").replace("/", "__")
    url = package.repo if package.is_local else f"https://github.com/{package.repo}.git"
    return _fetch_branch_pin(
        package.ref, cache / key / package.ref, url, "HEAD", "refs/remotes/origin/HEAD",
        anonymous=anonymous,
        off_branch_error=f"{package.slug}: pinned ref {package.ref[:12]} is not on the default branch "
                         f"of {package.repo} (rewritten history?); pin a commit on that branch",
    )


def fetch_kit(ref: str, cache: Path, *, allow_local: bool, local_package: bool = False) -> Path:
    # Tests point local file:// fixture packages at a stub kit. Packages from GitHub always use the real kit,
    # so a test build with the real catalog still checks real kit pins against the real kit.
    url = os.environ.get("BWB_OSS_KIT_REPO", KIT_REPO) if local_package else KIT_REPO
    if url != KIT_REPO and not (allow_local and url.startswith("file://")):
        raise SyncError("BWB_OSS_KIT_REPO only accepts file:// with --allow-local-repos")
    repo_key = hashlib.sha256(url.encode()).hexdigest()
    return _fetch_branch_pin(
        ref, cache / repo_key / ref, url, "refs/heads/main", "refs/remotes/origin/main",
        anonymous=True, off_branch_error=f"kit commit {ref} is not an ancestor of the kit's main",
    )


def import_kit_parity(root: Path, ref: str):
    key = (root, ref)
    if key in KIT_PARITY:
        return KIT_PARITY[key]
    if not all((root / "kit" / file).is_file() for file in ("__init__.py", "parity.py")):
        raise SyncError(f"kit {ref[:12]} has no kit.parity package")
    previous_path = sys.path[:]
    sys.path.insert(0, str(root))
    try:
        # kit.parity imports .util. Evict both before and after the import so
        # each pin resolves against its own checkout.
        clear_kit_modules()
        module = importlib.import_module("kit.parity")
        # The kit's licence classifier decides whether a port may translate its upstream's code or must be an
        # independent implementation. Kits from before it existed have no kit.licences.
        KIT_LICENCES[key] = (importlib.import_module("kit.licences")
                             if (root / "kit/licences.py").is_file() else None)
    finally:
        sys.path[:] = previous_path
        clear_kit_modules()
    KIT_PARITY[key] = module
    return module


def independent_port(port, licences) -> bool:
    """True when the package is an independent implementation of its upstream's behaviour rather than a
    translation of its code, by the pinned kit's rule: the kit classifies the upstream's licence, and a
    maintainer's `porting = "independent"` decides only a licence the kit can't classify. Kits from v0.3.21
    expose that rule as kit.licences.porting_kind; older ones get the same rule from classify."""
    porting = getattr(port, "porting", "")
    if licences is None:
        return porting == "independent"
    if hasattr(licences, "porting_kind"):
        return licences.porting_kind(port.license, porting=porting) == "independent"
    kind = licences.classify(port.license)
    return kind == "independent" or (kind == "unknown" and porting == "independent")


def port_lead(language: str, upstream: str, independent: bool) -> str:
    """How a page names the PHP package it follows (package standards §16), in the kit's wording."""
    if independent:
        return f"Independent {language} implementation of the behaviour of {upstream}"
    return f"{language} port of {upstream}"


def clear_kit_modules() -> None:
    for name in tuple(sys.modules):
        if name == "kit" or name.startswith("kit."):
            del sys.modules[name]


KIT_PARITY: dict = {}
KIT_LICENCES: dict = {}


def commit_date(checkout: Path) -> str:
    result = subprocess.run(["git", "show", "-s", "--format=%cs", "HEAD"], cwd=checkout,
                            capture_output=True, text=True)
    return result.stdout.strip() if result.returncode == 0 else datetime.now(UTC).date().isoformat()


# ---------------------------------------------------------------------------------------------------------------
# Markdown helpers


def github_slug(text: str, seen: dict[str, int]) -> str:
    """GitHub's heading anchor: lowercase, drop punctuation and symbols except '-' and '_', spaces to '-'."""
    out = []
    for ch in text.lower():
        cat = unicodedata.category(ch)
        if ch in "-_" or cat[0] in "LNM" or cat == "Pc":
            out.append(ch)
        elif ch == " ":
            out.append("-")
    slug = "".join(out)
    base = slug
    if base in seen:
        seen[base] += 1
        slug = f"{base}-{seen[base]}"
        while slug in seen:
            seen[base] += 1
            slug = f"{base}-{seen[base]}"
    seen.setdefault(slug, 0)
    return slug


def heading_text(markdown: str) -> str:
    """The visible text of a heading's inline Markdown, as GitHub slugs it."""
    text = re.sub(r"!\[([^\]]*)\]\([^)]*\)", r"\1", markdown)
    text = re.sub(r"\[([^\]]*)\]\([^)]*\)", r"\1", text)
    text = re.sub(r"<[^>]+>", "", text)
    parts = re.split(r"(`+)", text)
    plain, in_code, ticks = [], False, ""
    for part in parts:
        if part.startswith("`") and set(part) == {"`"}:
            if not in_code:
                in_code, ticks = True, part
            elif part == ticks:
                in_code = False
            else:
                plain.append(part)
            continue
        plain.append(part if in_code else re.sub(r"(\*\*|__|\*|~~)", "", part))
    return "".join(plain).strip()


def mask_code_spans(text: str) -> str:
    """Mask inline code contents while preserving offsets and line breaks."""
    out = list(text)
    i = 0
    while i < len(text):
        if text[i] == "`":
            j = i
            while j < len(text) and text[j] == "`":
                j += 1
            ticks = text[i:j]
            close = text.find(ticks, j)
            while close != -1 and close + len(ticks) < len(text) and text[close + len(ticks)] == "`":
                close = text.find(ticks, close + len(ticks) + 1)
            if close == -1:
                i = j
                continue
            for k in range(j, close):
                if out[k] != "\n":
                    out[k] = "x"
            i = close + len(ticks)
        else:
            i += 1
    return "".join(out)


def plain_text(markdown: str) -> str:
    text = re.sub(r"!\[[^\]]*\]\([^)]*\)", "", markdown)
    text = re.sub(r"\[([^\]]*)\]\([^)]*\)", r"\1", text)
    text = re.sub(r"<[^>]+>", "", text)
    text = text.replace("`", "")
    text = re.sub(r"(\*\*|__|\*)", "", text)
    return re.sub(r"\s+", " ", text).strip()


_LINK_OR_CODE = re.compile(r"(`[^`\n]+`)|(!?)\[((?:`[^`\n]*`|[^\]`\n])*)\]\([^)\n]*\)")


def inline_html(markdown: str) -> str:
    """One line of package text as safe HTML that keeps only `code` spans: links become their text, other inline
    markup is dropped, everything else is escaped. Used for the hero and feature text, which package authors
    write in TOML or as a docs page's first paragraph."""
    # Links become their text and images go, skipping code spans; a link's text may itself hold a code span.
    markdown = _LINK_OR_CODE.sub(lambda m: m[1] or ("" if m[2] else m[3]), markdown)
    out = []
    for part in re.split(r"(`[^`\n]+`)", markdown):  # code spans first: their content stays literal
        if len(part) > 2 and part.startswith("`") and part.endswith("`"):
            out.append(f"<code>{html.escape(part[1:-1], quote=False)}</code>")
            continue
        text = re.sub(r"<[^>]+>", "", part)
        out.append(html.escape(re.sub(r"(\*\*|__|\*)", "", text), quote=False))
    return re.sub(r"\s+", " ", "".join(out)).strip()


def summarise(text: str, limit: int = 160) -> str:
    if len(text) <= limit:
        return text
    cut = text[: limit - 1].rsplit(" ", 1)[0].rstrip(",;:—-")
    return cut + "…"


def toml_str(value: str) -> str:
    return json.dumps(value, ensure_ascii=False)


def markdown_text(value: str) -> str:
    return re.sub(r"([\\`*_\[\]<>~&])", r"\\\1", value)


def nav_toml(value: dict | list | str) -> str:
    """Serialize navigation data (plain strings, arrays and inline tables) for Zola extras."""
    if isinstance(value, dict):
        return "{ " + ", ".join(f"{key} = {nav_toml(item)}" for key, item in value.items()) + " }"
    if isinstance(value, list):
        return "[" + ", ".join(map(nav_toml, value)) + "]"
    return toml_str(value)


# ---------------------------------------------------------------------------------------------------------------
# Rewriting one document


@dataclass
class Doc:
    rel: str            # path inside the repository, e.g. docs/dates.md
    page: str           # "" for the docs overview, else a slug or section/slug
    title: str = ""
    description: str = ""
    lead: str = ""      # the whole first paragraph as plain text; description is its search-length summary
    lead_html: str = "" # the same paragraph as HTML that keeps `code` spans
    zola_body: str = ""
    twin_body: str = ""
    weight: int = 0


class Rewriter:
    """Resolves one package's links against its checkout and the site's page map."""

    def __init__(self, package: Package, checkout: Path, base_url: str, pages: dict[str, str],
                 *, section_indexes: dict[str, str] | None = None):
        self.package = package
        self.checkout = checkout
        self.base_url = base_url.rstrip("/")
        self.pages = pages  # repository path -> page slug ("" for the overview)
        self.section_indexes = section_indexes or {}
        self.sections = {pages[index] for index in self.section_indexes.values()}
        self.assets: set[str] = set()
        self.errors: list[str] = []
        self.anchors: dict[str, set[str]] = {}
        self.fragments: set[tuple[str, str, str]] = set()

    def page_url(self, page: str, absolute: bool) -> str:
        path = docs_path(self.package.slug, page)
        return self.base_url + path if absolute else path

    def zola_ref(self, page: str) -> str:
        return f"@/{self.package.slug}/docs/" + doc_target(page, self.sections)

    def github_url(self, path: str) -> str:
        kind = "tree" if (self.checkout / path).is_dir() else "blob"
        base = self.package.repo if not self.package.is_local else "bowerbird-si/local-fixture"
        return f"https://github.com/{base}/{kind}/{self.package.ref}/{path}".rstrip("/")

    def resolve(self, target: str, source: str, absolute: bool) -> str:
        wrapped = target.startswith("<") and target.endswith(">")
        raw = target[1:-1] if wrapped else target
        if raw.startswith("#") and len(raw) > 1:
            self.fragments.add((source, source, unquote(raw[1:])))
        if not raw or raw.startswith("#"):
            return target
        if raw.lower().startswith("mailto:"):
            self.errors.append(f"{source}: mailto link {raw!r} (public sites carry no email addresses)")
            return target
        if SCHEME_RE.match(raw) or raw.startswith("//"):
            return target
        path, _, fragment = raw.partition("#")
        path, _, query = path.partition("?")
        suffix = (f"?{query}" if query else "") + (f"#{fragment}" if fragment else "")
        if path.startswith("/"):
            resolved = posixpath.normpath(path.lstrip("/"))
        else:
            resolved = posixpath.normpath(posixpath.join(posixpath.dirname(source), path))
        if resolved == ".":
            resolved = ""
        if resolved.startswith("../") or resolved == "..":
            self.errors.append(f"{source}: link {raw!r} leaves the repository")
            return target
        full = self.checkout / resolved
        if full.is_symlink():
            self.errors.append(f"{source}: link {raw!r} points at a symlink")
            return target
        resolved = self.section_indexes.get(resolved, resolved)
        if resolved in self.pages:
            if fragment:
                self.fragments.add((source, resolved, unquote(fragment)))
            page = self.pages[resolved]
            if absolute:
                out = self.page_url(page, True) + (f"#{fragment}" if fragment else "")
            else:
                out = self.zola_ref(page) + (f"#{fragment}" if fragment else "")
            return f"<{out}>" if wrapped else out
        docs_prefix = self.package.docs_dir + "/"
        if resolved.startswith(docs_prefix) and resolved.endswith(".md"):
            index = posixpath.join(posixpath.dirname(resolved), "index.md")
            if resolved.endswith("/index.md"):
                index = docs_prefix + "index.md"
            self.errors.append(f"{source}: link to {resolved}, which is not a published page (link it from "
                               f"{index} or list it in extra_pages)")
            return target
        asset = resolved.removeprefix(docs_prefix)
        if (resolved.startswith(docs_prefix) and not hidden_doc_path(Path(asset))
                and Path(resolved).suffix.lower() in ASSET_EXTENSIONS and full.is_file()):
            self.assets.add(asset)
            out = (f"{self.base_url}/{self.package.slug}/docs/{asset}" if absolute
                   else f"@/{self.package.slug}/docs/{asset}") + suffix
            return f"<{out}>" if wrapped else out
        if not full.exists():
            self.errors.append(f"{source}: broken link {raw!r} ({resolved} does not exist at {self.package.ref[:12]})")
            return target
        out = self.github_url(resolved) + suffix
        return f"<{out}>" if wrapped else out

    def rewrite_line(self, line: str, source: str, absolute: bool) -> str:
        ref = REF_DEF_RE.match(line)
        if ref:
            return ref.group(1) + self.resolve(ref.group(2), source, absolute) + ref.group(3)
        return self.rewrite_prose(line, source, absolute)

    def rewrite_prose(self, block: str, source: str, absolute: bool) -> str:
        # Match inline links across soft line breaks, replacing only the destination.
        out, last = [], 0
        for match in INLINE_LINK_RE.finditer(mask_code_spans(block)):
            start, end = match.span(3)
            out.append(block[last:start])
            out.append(self.resolve(block[start:end], source, absolute))
            last = end
        out.append(block[last:])
        return "\n".join(self.rewrite_html_links(line, source, absolute)
                         for line in "".join(out).split("\n"))

    def rewrite_html_links(self, line: str, source: str, absolute: bool) -> str:
        masked = mask_code_spans(line)
        out, last = [], 0
        for m in HTML_ATTR_RE.finditer(masked):
            start, end = m.span(3)
            out.append(line[last:start])
            out.append(self.resolve(line[start:end], source, absolute))
            last = end
        out.append(line[last:])
        return "".join(out)

    def convert(self, text: str, doc: Doc) -> None:
        """Fill doc.title, description, zola_body (with heading IDs) and twin_body (absolute links)."""
        if EMAIL_RE.search(text):
            self.errors.append(f"{doc.rel}: contains an email address (public sites carry none)")
        if names.contains(text):
            self.errors.append(f"{doc.rel}: contains a personal name (public sites name no one)")
        zola, twin = [], []
        unclosed_fence = False
        seen_ids: dict[str, int] = {}
        anchors = self.anchors.setdefault(doc.rel, set())
        title_found = False
        paragraph: list[str] = []
        description_done = False
        for _, block, kind, info, rewritten_fence in link_blocks(text):
            if kind != "prose":
                if kind == "open":
                    unclosed_fence = rewritten_fence
                    if rewritten_fence:
                        m = FENCE_RE.match(block)
                        assert m is not None
                        block = f"{m[1]}{m[2]}{highlight_language(fence_language(info))}"
                    if not description_done and paragraph:
                        description_done = True
                elif kind == "close":
                    unclosed_fence = False
                zola.append(block)
                twin.append(block)
                continue
            unclosed_fence = False  # a fence can also end with its surrounding container
            lines = block.split("\n")
            line = lines[0]
            h = ATX_RE.match(line)
            if h:
                level, content = len(h.group(2)), h.group(3)
                if level == 1 and not title_found:
                    doc.title = plain_text(content)
                    title_found = True
                    continue
                if not description_done and paragraph:
                    description_done = True
                explicit = re.search(r"\s*\{#([^}\s]+)\}\s*$", content)
                if explicit:
                    anchor = explicit.group(1)
                    seen_ids.setdefault(anchor, 0)
                    content = content[: explicit.start()]
                else:
                    anchor = github_slug(heading_text(content), seen_ids)
                anchors.add(anchor)
                rewritten = self.rewrite_line(content, doc.rel, False)
                zola.append(f"{'#' * level} {rewritten} {{#{anchor}}}")
                twin.append(f"{'#' * level} {self.rewrite_line(content, doc.rel, True)}")
                continue
            rewrite = self.rewrite_line if REF_DEF_RE.match(line) else self.rewrite_prose
            zola.append(rewrite(block, doc.rel, False))
            twin.append(rewrite(block, doc.rel, True))
            for line in lines:
                anchors.update(re.findall(r"""<[^<>]+\s+id=["']([^"']+)["']""", mask_code_spans(line)))
                if not description_done and title_found:
                    stripped = line.strip()
                    if not stripped:
                        if paragraph:
                            description_done = True
                    elif stripped[0] in "|<>-*+!" or stripped[0].isdigit() and ". " in stripped[:4]:
                        if paragraph:
                            description_done = True
                    else:
                        paragraph.append(stripped)
        if unclosed_fence:
            self.errors.append(f"{doc.rel}: unclosed code fence")
        if not title_found:
            self.errors.append(f"{doc.rel}: no '# Title' heading")
        doc.lead = plain_text(" ".join(paragraph)) if paragraph else ""
        doc.lead_html = inline_html(" ".join(paragraph)) if paragraph else ""
        doc.description = summarise(doc.lead)
        doc.zola_body = "\n".join(zola).strip() + "\n"
        doc.twin_body = "\n".join(twin).strip() + "\n"


def fence_language(info: str) -> str:
    """The first language token, before any comma or whitespace-separated attributes."""
    return next((token for token in re.split(r"[,\s]+", info.strip()) if token), "")


def highlight_language(language: str) -> str:
    if language in RUSTDOC_ATTRS or language.startswith("edition"):
        return "rust"
    return LANG_ALIASES.get(language.lower(), language.lower())


QUOTE_PREFIX_RE = re.compile(r"^ {0,3}>[ \t]?")
LIST_PREFIX_RE = re.compile(r"^ {0,3}(?:[-+*]|[0-9]{1,9}[.)]) {1,4}(?=\S)")


def markdown_lines(text: str):
    """Yield source lines as prose, fenced code, or a fence opener or closer.

    Strip block quote and list container prefixes for fence matching. Inside a
    fence, only its own container prefix and closing marker are significant.
    """
    containers: list[int | None] = []  # quote, or indentation relative to its parent
    fence: tuple[str, int] | None = None
    for number, line in enumerate(text.splitlines(), 1):
        body = line
        for depth, prefix in enumerate(containers):
            if prefix is None:
                marker = QUOTE_PREFIX_RE.match(body)
                if marker:
                    body = body[marker.end():]
                    continue
            elif not body.strip() or body.startswith(" " * prefix):
                body = body[prefix:]
                continue
            del containers[depth:]
            fence = None  # the surrounding quote or list item ended
            break
        if fence:
            marker = FENCE_RE.match(body)
            if marker and marker[2][0] == fence[0] and len(marker[2]) >= fence[1] and not marker[3].strip():
                fence = None
                yield number, line, "close", "", False
            else:
                yield number, line, "code", "", False
            continue
        while prefix_marker := QUOTE_PREFIX_RE.match(body) or LIST_PREFIX_RE.match(body):
            prefix = prefix_marker[0]
            containers.append(None if ">" in prefix else len(prefix))
            body = body[len(prefix):]
        marker = FENCE_RE.match(body)
        if marker and not (marker[2][0] == "`" and "`" in marker[3]):
            fence = (marker[2][0], len(marker[2]))
            yield number, line, "open", marker[3], not containers or FENCE_RE.match(line) is not None
        else:
            yield number, line, "prose", "", False


def link_blocks(text: str):
    """Keep soft-wrapped prose together, but do not join separate Markdown blocks."""
    lines: list[str] = []
    first = 0
    for number, line, kind, info, rewritten in markdown_lines(text):
        standalone = (kind != "prose" or not line.strip() or ATX_RE.match(line) or REF_DEF_RE.match(line)
                      or line.lstrip().startswith("|"))
        if lines and (standalone or LIST_PREFIX_RE.match(line)):
            yield first, "\n".join(lines), "prose", "", False
            lines.clear()
        if standalone:
            yield number, line, kind, info, rewritten
        else:
            if not lines:
                first = number
            lines.append(line)
    if lines:
        yield first, "\n".join(lines), "prose", "", False


@cache
def zola_languages() -> frozenset[str]:
    path = ROOT / "scripts/zola-languages.txt"
    return frozenset(token for line in path.read_text(encoding="utf-8").splitlines() if not line.startswith("#")
                     for token in line.split())


def check_highlight_languages(package: Package, checkout: Path, pages: dict[str, str]) -> None:
    """Reject fenced languages that the pinned Zola build cannot render."""
    supported = zola_languages()
    errors = []
    for rel in pages:
        for number, _, kind, info, rewritten in markdown_lines((checkout / rel).read_text()):
            if kind != "open":
                continue
            language = fence_language(info)
            grammar = highlight_language(language) if rewritten else language.lower()
            if grammar and grammar not in supported:
                fix = "dotenv" if grammar == "env" else "text"
                errors.append(f"{rel}:{number}: fenced code language {language!r} is not supported by Zola. "
                              f"Use `{fix}` instead.")
    if errors:
        raise SyncError(f"{package.slug}:\n  " + "\n  ".join(errors))


def prose_without_code(text: str):
    """Yield numbered prose lines, masking inline code even across a soft line break."""
    for number, block, kind, _, _ in link_blocks(text):
        if kind == "prose" and block.strip():
            yield from enumerate(mask_code_spans(block).split("\n"), number)


def check_site_links(package: Package, checkout: Path, pages: dict[str, str], catalog: list[Package]) -> None:
    """Check only the first segment. The full site build checks destinations and anchors."""
    host = urlsplit(PRODUCTION_BASE).hostname
    slugs = {p.slug for p in catalog} | {package.slug}
    valid = SITE_ENTRIES | {*SITE_PAGES, *OPTIONAL_SITE_SECTIONS, "search", "privacy"} | slugs
    repo_slugs = {p.repo.rsplit("/", 1)[-1].lower(): p.slug for p in catalog}
    sources = list(pages)
    if (checkout / package.home).is_file():
        sources.append(package.home)
    errors = []
    for rel in sources:
        for number, line in prose_without_code((checkout / rel).read_text()):
            for match in WEB_URL_RE.finditer(line):
                url = match[0].rstrip(".,;:!?")
                try:
                    parts = urlsplit(url)
                except ValueError:
                    continue
                if parts.hostname != host:
                    continue
                segment = unquote(parts.path).lstrip("/").partition("/")[0]
                slug = segment.removesuffix(".md")
                if not segment or segment in valid or slug in slugs:
                    continue
                suggestion = repo_slugs.get(slug.lower())
                hint = f" Use the catalogue slug `{suggestion}` instead." if suggestion else ""
                errors.append(f"{rel}:{number}: link {url!r} has unknown site segment {segment!r}.{hint}")
    if errors:
        raise SyncError(f"{package.slug}:\n  " + "\n  ".join(errors))


# ---------------------------------------------------------------------------------------------------------------
# One package


def doc_target(page: str, sections: set[str]) -> str:
    if not page:
        return "_index.md"
    return f"{page}/_index.md" if page in sections else f"{page}.md"


def hidden_doc_path(path: Path) -> bool:
    return any(part.startswith(("_", ".")) for part in path.parts)


def section_index_paths(docs_dir: str, paths: set[str]) -> dict[str, str]:
    return {posixpath.dirname(path): path for path in paths
            if path.startswith(docs_dir + "/") and path.removeprefix(docs_dir + "/").count("/") == 1
            and path.endswith("/index.md")}


def nav_groups(index_text: str, docs_dir: str, available: set[str], section_indexes: dict[str, str] | None = None
               ) -> tuple[bool, list[tuple[str, list[str]]]]:
    """Whether the index uses H2s, plus the nonempty groups of paths and their safe HTML labels."""
    groups: list[tuple[str, list[str]]] = [("", [])]
    seen: set[str] = set()
    for _, block, kind, _, _ in link_blocks(index_text):
        if kind != "prose":
            continue
        heading = ATX_RE.match(block)
        if heading and heading[2] == "##":
            label = re.sub(r"\s*\{#[^}\s]+\}\s*$", "", heading[3])
            groups.append((inline_html(label), []))
        for m in INLINE_LINK_RE.finditer(mask_code_spans(block)):
            target = m.group(3).strip("<>").split("#")[0].split("?")[0]
            if not target or SCHEME_RE.match(target):
                continue
            path = posixpath.normpath(posixpath.join(docs_dir, target))
            if section_indexes:
                path = section_indexes.get(path, path)
            if path in available and path not in seen:
                groups[-1][1].append(path)
                seen.add(path)
    return len(groups) > 1, [(label, paths) for label, paths in groups if paths]


def ordered_index(package: Package, checkout: Path, index: str, children: set[str], extras: list[str],
                  section_indexes: dict[str, str] | None = None
                  ) -> tuple[bool, list[tuple[str, list[str]]], list[str]]:
    folder = posixpath.dirname(index)
    grouped, groups = nav_groups((checkout / index).read_text(), folder, children, section_indexes)
    listed = {rel for _, paths in groups for rel in paths}
    trailing = list(dict.fromkeys(rel for rel in extras if rel in children and rel not in listed))
    unlisted = sorted(children - listed - set(trailing))
    if unlisted:
        raise SyncError(f"{package.slug}: pages not linked from {index}: {', '.join(unlisted)} "
                        "(link them, or list them in extra_pages or exclude)")
    return grouped, groups, trailing


def page_slug(package: Package, name: str, kind: str) -> str:
    slug = name.lower()
    if slug in {"changelog", "index"} or not re.fullmatch(r"[a-z0-9][a-z0-9_-]*", slug):
        raise SyncError(f"{package.slug}: {kind} name {slug!r} is reserved or not URL-safe")
    return slug


def scan_docs(package: Package, checkout: Path, docs: Path) -> set[str]:
    available = set()
    for path in sorted(docs.rglob("*")):
        relative = path.relative_to(docs)
        if hidden_doc_path(relative):
            continue  # drafts and notes are never published
        rel = path.relative_to(checkout).as_posix()
        if path.is_symlink():
            raise SyncError(f"{package.slug}: {rel} is a symlink; package docs must be regular files")
        if path.suffix == ".md" and path.is_file():
            if len(relative.parts) > 2:
                raise SyncError(f"{package.slug}: {rel}: docs support only one level of sections")
            if relative.as_posix() not in package.exclude:
                available.add(rel)
    return available


def doc_navigation(package: Package, checkout: Path, available: set[str]):
    """Return the flat source-to-URL map in reading order and each index's navigation groups."""
    root = package.docs_dir
    index = f"{root}/index.md"
    if index not in available:
        raise SyncError(f"{package.slug}: {index} is required (the package overview and its navigation)")
    section_indexes = section_index_paths(root, available)
    section_rels = set(section_indexes.values())
    top = {rel for rel in available if posixpath.dirname(rel) == root} - {index}
    children: dict[str, set[str]] = {}
    for rel in available - top - {index}:
        children.setdefault(posixpath.dirname(rel), set()).add(rel)
    for folder in sorted(children.keys() - section_indexes.keys()):
        raise SyncError(f"{package.slug}: {folder}/index.md is required for a docs section")

    extras = []
    for extra in package.extra_pages:
        rel = f"{root}/{extra}"
        if rel not in available:
            raise SyncError(f"{package.slug}: extra_pages entry {extra!r} does not exist")
        extras.append(rel)

    slugs = {}
    for rel in sorted(top | section_rels):
        is_section = rel in section_rels
        name = Path(rel).parent.name if is_section else Path(rel).stem
        slugs[rel] = page_slug(package, name, "section" if is_section else "page")
    by_slug = {}
    for rel, slug in slugs.items():
        if slug in by_slug:
            raise SyncError(f"{package.slug}: docs URL collision between {by_slug[slug]} and {rel} ({slug}/)")
        by_slug[slug] = rel

    grouped, groups, trailing = ordered_index(package, checkout, index, set(slugs), extras, section_indexes)
    ordered = [rel for _, paths in groups for rel in paths] + trailing
    pages = {index: ""}
    sections = {}
    for rel in ordered:
        slug = slugs[rel]
        pages[rel] = slug
        if rel not in section_rels:
            continue
        _, subgroups, extra_children = ordered_index(package, checkout, rel,
                                                     children[posixpath.dirname(rel)] - {rel}, extras)
        if extra_children:
            subgroups.append(("", extra_children))
        sections[rel] = subgroups
        sub_slugs = set()
        for _, paths in subgroups:
            for child in paths:
                sub_slug = page_slug(package, Path(child).stem, "page")
                if sub_slug in sub_slugs:
                    raise SyncError(f"{package.slug}: {child}: docs URL collision ({slug}/{sub_slug}/)")
                sub_slugs.add(sub_slug)
                pages[child] = f"{slug}/{sub_slug}"
    return pages, grouped, groups, trailing, sections


def build_package(package: Package, checkout: Path, base_url: str, *, content_root: Path = CONTENT,
                  build_root: Path = BUILD, check_registry: bool = True, kit_dir: Path | None = None,
                  local_check: bool = False, allow_local: bool = False, production: bool = True,
                  relation_inputs: dict[str, RelationInputs] | None = None) -> dict:
    package, kit_ref, lifecycle = package_kit_metadata(package, checkout, local_check, production=production)
    docs = checkout / package.docs_dir
    if not docs.is_dir() or docs.is_symlink():
        raise SyncError(f"{package.slug}: {package.docs_dir}/ is missing at {package.ref[:12]}")
    pages, grouped, groups, trailing, sections = doc_navigation(package, checkout, scan_docs(package, checkout, docs))
    group_by_path = {rel: i for i, (_, paths) in enumerate(groups, 1) for rel in paths} if grouped else {}
    section_index_by_dir = {posixpath.dirname(rel): rel for rel in sections}
    changelog_rel = None
    if package.changelog:
        changelog_rel = posixpath.normpath(package.changelog)
        if not (checkout / changelog_rel).is_file() or (checkout / changelog_rel).is_symlink():
            raise SyncError(f"{package.slug}: changelog {package.changelog} is missing")
        if changelog_rel in pages:
            raise SyncError(f"{package.slug}: changelog {changelog_rel} is already a docs page")
        pages[changelog_rel] = "changelog"

    check_highlight_languages(package, checkout, pages)
    rewriter = Rewriter(package, checkout, base_url, pages, section_indexes=section_index_by_dir)
    docs_out: list[Doc] = []
    for weight, (rel, page) in enumerate(pages.items()):
        doc = Doc(rel=rel, page=page, weight=weight)
        rewriter.convert((checkout / rel).read_text(), doc)
        if page == "changelog":
            doc.title = "Changelog"
            # Always the site's own line: a changelog's opening paragraph is boilerplate
            # ("All notable changes to this project will be documented in this file").
            doc.description = f"What changed in each release of {package.name}: additions, changes and fixes."
        description_error(doc.description or package.summary, rel, rewriter.errors)
        docs_out.append(doc)
    for source, target, fragment in sorted(rewriter.fragments):
        if fragment not in rewriter.anchors[target]:
            rewriter.errors.append(f"{source}: link to {target}#{fragment} points at a missing anchor")
    if rewriter.errors:
        raise SyncError(f"{package.slug}:\n  " + "\n  ".join(rewriter.errors))

    updated = commit_date(checkout)
    try:
        facts = package_facts.read_facts(
            package, checkout, base_url + docs_path(package.slug, "changelog") if changelog_rel else "",
            rewriter.github_url, registry=(REGISTRY if check_registry is True else
                      (lambda name, version: name not in check_registry or REGISTRY(name, version))
                      if check_registry else None),
            go_registry=GO_REGISTRY if check_registry else None, collect_dependencies=relation_inputs is not None)
    except package_facts.FactsError as error:
        raise SyncError(str(error)) from error
    home = load_home(package, checkout)
    if local_check:
        # check-package validates public links and a candidate slug, without a preview mode.
        check_site_links(package, checkout, pages, load_catalog(ROOT / "packages.toml", None))
    check_unreleased_installs(package, facts.version, checkout, pages,
                             released_artifacts=set(facts.artifact_versions) if package.independent_crates else None)
    check_released_docs(package, facts.version, checkout, pages,
                        released_artifacts=set(facts.artifact_versions) if package.independent_crates else None)
    install_package = package
    if facts.primary_artifact:
        install_package = replace(package, artifacts=[facts.primary_artifact, *(
            name for name in package.artifacts if name != facts.primary_artifact)])
    home["install"] = install_command(install_package, facts.version, home["install"])
    port, badge, independent = read_parity(package, checkout, kit_ref, kit_dir, local_check, allow_local)
    parity_summary = port_summary(port) if port else ""
    # Findability (package standards §16): a port names the PHP package it follows in its title and description.
    port_of = port_lead(facts.language, port.package, independent) if port else ""
    pkg_dir = content_root / package.slug
    out_dir = pkg_dir / "docs"
    out_dir.mkdir(parents=True)
    for asset in sorted(rewriter.assets):
        dest = out_dir / asset
        dest.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(docs / asset, dest)
    notice_url = None
    if package.notice:
        if not (checkout / package.notice).is_file():
            raise SyncError(f"{package.slug}: notice {package.notice} is missing")
        notice_url = rewriter.github_url(package.notice)
    source_tree = rewriter.github_url(package.docs_dir)
    common = [
        f"package = {toml_str(package.slug)}",
        f"updated = {toml_str(updated)}",
        f"laravel = {str(package.eco['laravel']).lower()}",
        f"kind = {toml_str(package.kind)}",
    ]

    # The package's home page: its landing, separate from the docs overview.
    overview = docs_out[0]
    home_description = plain_text(home["tagline"]) or package.summary
    # Taglines written to the kit's standards already lead with the port line; don't say it twice.
    if port_of and not home_description.casefold().startswith(port_of.casefold()):
        home_description = f"{port_of}: {home_description}"
    if home["present"]:  # the tagline is the package's; a short catalog summary is caught by postbuild.py
        home_errors: list[str] = []
        description_error(summarise(home_description), f"{package.home} tagline", home_errors)
        if home_errors:
            raise SyncError(f"{package.slug}: " + home_errors[0])
    meta = [
        f"name = {toml_str(package.name)}",
        f"short_title = {toml_str(package.title)}",
        f"summary = {toml_str(package.summary)}",
        f"ecosystem = {toml_str(package.ecosystem)}",
        f"ecosystem_label = {toml_str(package.eco['label'])}",
        f"artifacts_label = {toml_str('Application' if package.kind == 'app-port' else package.eco['artifacts'])}",
        f"artifacts = [{', '.join(toml_str(a) for a in package.artifacts)}]",
        f"repo_url = {toml_str(package.web_url)}",
        f"issues_url = {toml_str(package.web_url + '/issues')}",
        f"ref = {toml_str(package.ref)}",
        f"source_tree = {toml_str(source_tree)}",
        f"status = {toml_str(package.status)}",
        f"status_label = {toml_str(STATUSES[package.status])}",
        f"license = {toml_str(package.licence_label)}",
        f"used_in_bowerbird = {str(package.used_in_bowerbird).lower()}",
        f"trust_line = {str(package.trust_line).lower()}",
        f"notice_url = {toml_str(notice_url or '')}",
        f"tagline = {toml_str(home['tagline'])}",
        f"lead = {toml_str(plain_text(home['lead']) or overview.lead)}",
        f"lead_html = {toml_str(inline_html(home['lead']) if home['lead'] else overview.lead_html)}",
        f"tagline_html = {toml_str(inline_html(home['tagline']))}",
        f"install = {toml_str(home['install'])}",
        f"has_home = {str(home['present']).lower()}",
        f"port_of = {toml_str(port_of)}",
        f"page_title = {toml_str(page_title(package, port_of, port.package if port else '', facts.language, independent))}",
        *facts_front(facts),
    ]
    if pages.get(f"{package.docs_dir}/cookbook.md") == "cookbook":
        meta.append("has_cookbook = true")
    if not home["features"]:
        meta.append("features = []")
    for link in facts.links:
        meta += ["[[extra.links]]", f"label = {toml_str(link['label'])}", f"url = {toml_str(link['url'])}"]
    meta += jsonld_front(facts, package, port)
    if port:
        meta += parity_front(port, rewriter)
    if lifecycle:
        meta += ["[extra.lifecycle]", *(f"{key} = {toml_str(value)}" for key, value in lifecycle.items())]
    for credit in package.based_on:
        meta += ["[[extra.based_on]]", f"name = {toml_str(credit['name'])}", f"url = {toml_str(credit['url'])}",
                 f"role = {toml_str(credit['role'])}"]
    for feature in home["features"]:
        meta += ["[[extra.features]]", f"title = {toml_str(feature['title'])}", f"text = {toml_str(feature['text'])}",
                 f"text_html = {toml_str(inline_html(feature['text']))}"]
    home_front = ["+++", f"title = {toml_str(package.name)}", f"description = {toml_str(summarise(home_description))}",
                  'template = "package-home.html"', "[extra]", *common,
                  f"twin = {toml_str(f'/{package.slug}.md')}",
                  f"source_url = {toml_str(rewriter.github_url(package.home) if home['present'] else package.web_url)}",
                  *meta, "+++"]
    (pkg_dir / "_index.md").write_text("\n".join(home_front) + "\n\n" + home["examples_md"])
    write_home_twin(package, home, home_description, base_url, facts, build_root, parity_summary)

    manifest_pages = [{
        "page": "home", "title": package.name, "description": summarise(home_description),
        "url": f"{base_url}/{package.slug}/", "twin": f"{base_url}/{package.slug}.md",
        "source_url": package.web_url,
    }]
    docs_by_rel = {doc.rel: doc for doc in docs_out}

    def nav_item(rel: str) -> dict:
        item = docs_by_rel[rel]
        return {"title": item.title, "url": docs_path(package.slug, item.page),
                "description": item.description or package.summary}

    def nav_tree(rows: list[tuple[str, list[str]]]) -> list[dict]:
        return [{"label_html": label, "items": [
            dict(nav_item(rel), groups=nav_tree(sections[rel])) if rel in sections else nav_item(rel)
            for rel in paths
        ]} for label, paths in rows]

    if changelog_rel:
        trailing.append(changelog_rel)
    tree = nav_tree(groups + ([("", trailing)] if trailing else [])) if sections else []
    for doc in docs_out:
        source_url = rewriter.github_url(doc.rel)
        description = doc.description or package.summary
        front = ["+++", f"title = {toml_str(doc.title)}", f"description = {toml_str(description)}"]
        if not doc.page or doc.rel in sections:
            front += ['sort_by = "weight"', 'template = "package.html"', 'page_template = "package-page.html"']
        else:
            front += [f"updated = {updated}", f"weight = {doc.weight}"]
        front += ["[extra]", *common, f"source_url = {toml_str(source_url)}",
                  f"twin = {toml_str(twin_path(package.slug, doc.page))}"]
        section_pages = []
        if sections:
            if not doc.page:
                front.append(f"nav_tree = {nav_toml(tree)}")
            if doc.rel in sections:
                section_pages = [nav_item(rel) for _, paths in sections[doc.rel] for rel in paths]
                front.append(f"section_pages = {nav_toml(section_pages)}")
            elif "/" in doc.page:
                parent = section_index_by_dir[posixpath.dirname(doc.rel)]
                front.append(f"parent_section = {nav_toml(nav_item(parent))}")
            if doc.weight > 0:
                prev = nav_item(docs_out[doc.weight - 1].rel)
                if doc.weight == 1:
                    prev["title"] = "Overview"
                front.append(f"prev_page = {nav_toml(prev)}")
            if doc.weight + 1 < len(docs_out):
                front.append(f"next_page = {nav_toml(nav_item(docs_out[doc.weight + 1].rel))}")
        elif doc.page == "" and grouped:
            if not groups:
                front.append("nav_groups = []")
            for label, _ in groups:
                front += ["[[extra.nav_groups]]", f"label_html = {toml_str(label)}"]
        elif doc.rel in group_by_path:
            front.append(f"nav_group = {group_by_path[doc.rel]}")
        front.append("+++")
        target = out_dir / doc_target(doc.page, rewriter.sections)
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text("\n".join(front) + "\n\n" + doc.zola_body)
        if section_pages:
            doc.twin_body += "\n## In this section\n\n" + "\n".join(
                f"- [{markdown_text(item['title'])}]({base_url}{item['url']}) — {markdown_text(item['description'])}"
                for item in section_pages
            ) + "\n"
        write_twin(package, doc, description, source_url, base_url, facts, build_root, parity_summary)
        manifest_pages.append({
            "page": doc.page or "overview", "title": doc.title, "description": description,
            "url": base_url + docs_path(package.slug, doc.page), "twin": base_url + twin_path(package.slug, doc.page),
            "source_url": source_url,
        })
    if relation_inputs is not None:
        relation_inputs[package.slug] = replace(package.relation_inputs, dependencies=facts.dependencies)
    return {
        "slug": package.slug, "name": package.name, "title": package.title, "summary": package.summary,
        "repo": package.repo, "ref": package.ref, "status": package.status, "source": package.source,
        "kind": package.kind, "ecosystem": package.ecosystem, "ecosystem_label": package.eco["label"],
        "laravel": package.eco["laravel"],
        "listing_group": "Applications" if package.kind == "app-port" else package.eco["label"],
        "based_on": package.based_on, "used_in_bowerbird": package.used_in_bowerbird,
        "trust_line": package.trust_line, "artifacts": package.artifacts, "updated": updated,
        "license": package.license, "artifact_licenses": package.artifact_licenses, "facts": facts.summary(), "pages": manifest_pages,
        "status_label": STATUSES[package.status], "maintenance_label": facts.maintenance_label,
        "version": facts.version, "released": facts.released, "parity_level": port.level if port else "", "port_of": port_of,
        **({"parity_summary": parity_summary, "parity_badge": badge} if port else {}),
    }


DESCRIPTION_RANGE = (40, 200)  # postbuild.py checks the built pages against the same range


def description_error(description: str, where: str, errors: list[str]) -> None:
    """Search results show the meta description, so the site requires 40 to 200 characters. Catch it here, where
    check-package sees it, rather than only in the built site."""
    low, high = DESCRIPTION_RANGE
    if not low <= len(description) <= high:
        errors.append(f"{where}: the page description ({description!r}, {len(description)} characters) must be "
                      f"{low} to {high} characters; it comes from the first paragraph, so open with a fuller sentence")


def docs_path(slug: str, page: str) -> str:
    return f"/{slug}/docs/" + (f"{page}/" if page else "")


def twin_path(slug: str, page: str) -> str:
    return f"/{slug}/docs/{page}.md" if page else f"/{slug}/docs.md"


DISCLAIMER = "Community package, not affiliated with Laravel."


def trust_text(package: Package) -> str:
    if not package.trust_line:
        return ""
    return ("Used in production across multiple projects, including Bowerbird." if package.used_in_bowerbird
            else "Used in production across multiple projects.")


def _plain(value, where: str, limit: int, required: bool = False) -> str:
    if value is None and not required:
        return ""
    if not isinstance(value, str) or (required and not value.strip()):
        raise SyncError(f"{where} must be a non-empty string")
    if len(value) > limit:
        raise SyncError(f"{where} is longer than {limit} characters")
    if EMAIL_RE.search(value) or "mailto:" in value.lower():
        raise SyncError(f"{where} contains an email address (public sites carry none)")
    # Home text renders as Markdown, where `New[User]()` outside backticks is a link with no URL and fails the build.
    empty = EMPTY_LINK_RE.search(re.sub(r"(`+).*?\1", "", value))
    if empty:
        raise SyncError(f"{where}: {empty[0]!r} renders as a Markdown link with no URL; put code in `backticks`")
    return value.strip()


TITLE_LIMIT = 80  # postbuild.py fails a <title> longer than this


def page_title(package: Package, port_of: str, ported: str, language: str = "", independent: bool = False) -> str:
    """The home page's <title>: the name and what the package is, shortened to fit TITLE_LIMIT. A port keeps its
    language and the upstream's name (dropping the vendor or GitHub host and owner first)."""
    if port_of:
        language = language or port_of.split(" port of ", 1)[0]
        short = ported.rsplit('/', 1)[-1]
        candidates = [f"{package.name}: {port_of}", f"{package.name}: {port_lead(language, short, independent)}"]
        if independent:
            candidates.append(f"{package.name}: Independent {language} implementation of {short}")
    else:
        candidates = [f"{package.name}: {package.title} for {package.eco['label']}"]
    candidates += [f"{package.name}: {package.title}", package.name]
    return next((title for title in candidates if len(title) <= TITLE_LIMIT), package.name)


def install_command(package: Package, version: str, explicit: str) -> str:
    if explicit or not version:
        return explicit
    if package.kind == "app-port":
        return f"cargo install --locked {package.artifacts[0]}"
    if package.ecosystem in package_facts.GO:
        return f"go get {package.artifacts[0]}@v{version}"
    if package.ecosystem in package_facts.RUST:
        return f"cargo add {package.artifacts[0]}"
    return ""


CARGO_INSTALL_VALUE_FLAGS = frozenset({
    "--package", "-p", "--manifest-path", "--registry", "--index", "--target", "--features", "-F",
    "--rename", "--root", "--version", "--profile", "--bin", "--example", "--color", "--config",
    "--jobs", "-j", "-Z", "--path", "--git", "--branch", "--tag", "--rev",
})


DOCKER_RUN_VALUE_FLAGS = frozenset({
    "--add-host", "--annotation", "--attach", "-a", "--blkio-weight", "--blkio-weight-device", "--cap-add",
    "--cap-drop", "--cgroup-parent", "--cgroupns", "--cidfile", "--cpu-count", "--cpu-percent", "--cpu-period",
    "--cpu-quota", "--cpu-rt-period", "--cpu-rt-runtime", "--cpu-shares", "-c", "--cpus", "--cpuset-cpus",
    "--cpuset-mems", "--detach-keys", "--device", "--device-cgroup-rule", "--device-read-bps", "--device-read-iops",
    "--device-write-bps", "--device-write-iops", "--dns", "--dns-option", "--dns-search", "--domainname",
    "--entrypoint", "--env", "-e", "--env-file", "--expose", "--gpus", "--group-add", "--health-cmd",
    "--health-interval", "--health-retries", "--health-start-interval", "--health-start-period", "--health-timeout",
    "--hostname", "-h", "--init-path", "--ip", "--ip6", "--ipc", "--isolation", "--label", "-l", "--label-file",
    "--link", "--link-local-ip", "--log-driver", "--log-opt", "--mac-address", "--memory", "-m",
    "--memory-reservation", "--memory-swap", "--memory-swappiness", "--mount", "--name", "--network",
    "--network-alias", "--oom-score-adj", "--pid", "--pids-limit", "--platform", "--publish", "-p", "--pull",
    "--restart", "--runtime", "--security-opt", "--shm-size", "--stop-signal", "--stop-timeout", "--storage-opt",
    "--sysctl", "--tmpfs", "--ulimit", "--user", "-u", "--userns", "--uts", "--volume", "-v",
    "--volume-driver", "--volumes-from", "--workdir", "-w",
})
DOCKER_PULL_VALUE_FLAGS = frozenset({"--platform"})
TAGGED_IMAGE_RE = re.compile(r"ghcr\.io/bowerbird-si/([^:/@]+):[A-Za-z0-9_][A-Za-z0-9_.-]*")


def command_operands(args: list[str], value_flags: frozenset[str]):
    arguments = iter(args)
    for arg in arguments:
        if arg == "--":
            yield from arguments
            return
        if arg in value_flags:
            next(arguments, None)
        elif not arg.startswith("-"):
            yield arg


def install_lines(text: str):
    """Join shell line continuations and keep the starting line number for diagnostics."""
    lines = iter(enumerate(text.splitlines(), 1))
    for number, line in lines:
        while line.endswith("\\"):
            _, continuation = next(lines, (number, ""))
            line = line[:-1] + continuation
        yield number, line


# Keep quoted arguments together, and stop at Markdown, TOML or shell command delimiters.
INSTALL_ARGUMENT_RE = r"""(?:"[^"`]*"|'[^'`]*'|[^ \t`"';&|<>()#\\]+)"""


def install_commands(subcommands: list[str]) -> re.Pattern:
    return re.compile(rf"(?<![\w./-])({'|'.join(subcommands)})((?:[ \t]+{INSTALL_ARGUMENT_RE})+)")


def install_arguments(command: re.Match) -> list[str]:
    return [arg.strip("'\"") for arg in re.findall(INSTALL_ARGUMENT_RE, command[2])]


def install_sources(package: Package, checkout: Path, pages: dict[str, str]):
    for rel, page in pages.items():
        if page != "changelog":
            yield rel, (checkout / rel).read_text()
    if (checkout / package.home).is_file():
        yield package.home, (checkout / package.home).read_text()


def check_unreleased_installs(package: Package, version: str, checkout: Path, pages: dict[str, str], *,
                              released_artifacts: set[str] | None = None) -> None:
    """Reject registry install examples for each of the package's unreleased artifacts."""
    if released_artifacts is None:
        if version:
            return
        released_artifacts = set()
    unreleased = set(package.artifacts) - released_artifacts
    image_names = set(package.artifacts) | {package.name} if not version else set()
    rust = package.ecosystem in package_facts.RUST
    subcommands = []
    if unreleased and rust:
        subcommands.append(r"cargo[ \t]+(?:add|install)")
    elif unreleased and package.ecosystem in package_facts.GO:
        subcommands.append(r"go[ \t]+(?:get|install)")
    if image_names:
        subcommands.append(r"docker[ \t]+(?:run|pull)")
    if not subcommands:
        return
    commands = install_commands(subcommands)
    errors = []
    for rel, text in install_sources(package, checkout, pages):
        for number, line in install_lines(text):
            for command in commands.finditer(line):
                args = install_arguments(command)
                if command[1].startswith("docker"):
                    flags = DOCKER_RUN_VALUE_FLAGS if command[1].endswith("run") else DOCKER_PULL_VALUE_FLAGS
                    image = next(command_operands(args, flags), "")
                    match = TAGGED_IMAGE_RE.fullmatch(image)
                    registry_install = match is not None and match[1] in image_names
                    registry, fix = "GHCR", "a locally built image"
                elif rust:
                    if any(arg.split("=", 1)[0] in {"--git", "--path"} for arg in args):
                        continue
                    registry_install = any(arg.split("@", 1)[0] in unreleased
                                           for arg in command_operands(args, CARGO_INSTALL_VALUE_FLAGS))
                    registry, fix = "crates.io", "--git or --path"
                else:
                    registry_install = any(
                        re.match(r"v[0-9]", revision) and (path == artifact or path.startswith(artifact + "/"))
                        for path, _, revision in (arg.partition("@") for arg in args)
                        for artifact in unreleased
                    )
                    registry, fix = "the Go module proxy", "@latest or a commit hash"
                if registry_install:
                    errors.append(f"{rel}:{number}: `{command[0]}` installs from {registry}, but {package.slug} "
                                  f"has no released version yet. Use {fix} until the first release.")
    if errors:
        raise SyncError(f"{package.slug}:\n  " + "\n  ".join(errors))


CARGO_DEPENDENCY_RE = re.compile(r"""^\s*(?:[\w-]+|"[\w-]+"|'[\w-]+')\s*=\s*["'{]""")
CARGO_VERSION_RE = re.compile(r"^[0-9*^<>=~]")
GO_VERSION_QUERY_RE = re.compile(r"v\d+(?:\.\d+)?|v\d+\.\d+\.\d+(?:-[0-9A-Za-z.-]+)?(?:\+incompatible)?")
GO_PSEUDOVERSION_RE = re.compile(r"\d{14}-[a-f0-9]{12}(?:\+incompatible)?$")
VERSIONING_SECTION_RE = re.compile(r"(?:versioning(?: policy)?|release policy)", re.IGNORECASE)
HOME_STRING_RE = re.compile(r"""^\s*(tagline|lead|install|title|text|lang|code)\s*=\s*(\x22{3}|'{3}|"|')(.*)$""")
UNRELEASED_PREDICATE = (
    r"(?:is\s+(?:pre[- ]release|unreleased|not\s+(?:yet\s+(?:released|published)|"
    r"(?:released|published)\s+yet))|has\s+not\s+(?:yet\s+been\s+(?:released|published)"
    r"|been\s+(?:released|published)\s+yet))"
)


def cargo_deps(line: str):
    """Recognize Cargo.toml dependency examples, including renamed dependencies."""
    for snippet in [line.strip(), *re.findall(r"`([^`]+)`", line)]:
        if not CARGO_DEPENDENCY_RE.match(snippet):
            continue
        try:
            deps = tomllib.loads(snippet)
        except tomllib.TOMLDecodeError:
            continue
        for key, value in deps.items():
            name = value.get("package", key) if isinstance(value, dict) else key
            if not isinstance(name, str):
                continue
            if isinstance(value, dict) and ("git" in value or "path" in value):
                yield name, True, snippet
            else:
                version = value.get("version") if isinstance(value, dict) else value
                if isinstance(version, str) and CARGO_VERSION_RE.match(version):
                    yield name, False, snippet


def documented_installs(package: Package, artifacts: set[str], text: str):
    """Yield the location, artifact, source-only flag, and example for each install."""
    rust = package.ecosystem in package_facts.RUST
    if not rust and package.ecosystem not in package_facts.GO:
        return
    commands = install_commands([r"cargo[ \t]+(?:add|install)" if rust else r"go[ \t]+(?:get|install)"])
    for number, line in install_lines(text):
        for command in commands.finditer(line):
            args = install_arguments(command)
            if rust:
                flags = args[:args.index("--")] if "--" in args else args
                source = any(arg.partition("=")[0] in {"--git", "--path"} for arg in flags)
                for artifact in command_operands(args, CARGO_INSTALL_VALUE_FLAGS):
                    name = artifact.partition("@")[0]
                    if name in artifacts:
                        yield number, name, source, command[0]
            else:
                for arg in command_operands(args, frozenset()):
                    path, _, revision = arg.partition("@")
                    matches = [name for name in artifacts if path == name or path.startswith(name + "/")]
                    if not matches or (not revision and command[1].endswith("install")):
                        continue
                    # A module can have nested published modules. Credit the most specific match.
                    name = max(matches, key=len)
                    registry = (revision in {"", "latest", "patch", "upgrade"}
                                or (GO_VERSION_QUERY_RE.fullmatch(revision)
                                    and not GO_PSEUDOVERSION_RE.search(revision)))
                    yield number, name, not registry, command[0]
        if rust:
            for name, source, snippet in cargo_deps(line):
                if name in artifacts:
                    yield number, name, source, snippet


def home_prose(text: str):
    """Yield prose values from home.toml, with original line numbers, skipping example code."""
    delimiter = field = ""
    for number, line in enumerate(text.splitlines(), 1):
        if not delimiter:
            match = HOME_STRING_RE.match(line)
            if not match:
                continue
            field, delimiter, line = match.groups()
        value, closing, _ = line.partition(delimiter)
        if field in {"tagline", "lead", "title", "text"}:
            yield number, value
        if closing or len(delimiter) == 1:
            delimiter = ""


def doc_prose(text: str):
    """Yield non-code prose, skipping versioning-policy sections."""
    policy_level = None
    for number, line, kind, _, _ in markdown_lines(text):
        if kind != "prose":
            continue
        heading = ATX_RE.match(line)
        if heading:
            level = len(heading[2])
            if policy_level is not None and level <= policy_level:
                policy_level = None
            title = re.sub(r"\s*\{#[^}\s]+\}\s*$", "", heading[3])
            if VERSIONING_SECTION_RE.fullmatch(title.strip()):
                policy_level = level if policy_level is None else min(level, policy_level)
        if policy_level is None:
            yield number, line


def prose_paragraphs(prose):
    """Keep contiguous prose together so a hard-wrapped sentence is still checked."""
    lines: list[str] = []
    previous = 0
    for number, line in prose:
        separate = ATX_RE.match(line) or LIST_PREFIX_RE.match(line)
        if lines and (number != previous + 1 or separate or not line.strip()):
            yield previous - len(lines) + 1, "\n".join(lines)
            lines.clear()
        if separate:
            yield number, line
        elif line.strip():
            lines.append(line)
        previous = number
    if lines:
        yield previous - len(lines) + 1, "\n".join(lines)


def unreleased_statements(package: Package, artifacts: set[str], prose):
    names = "|".join(re.escape(name) for name in sorted({package.name, package.slug, *artifacts}))
    generic = r"(?:this|the)\s+(?:package|crate|module|library|adapter)"
    subject = rf"(?:{generic}|(?:{names})(?:\s+(?:package|crate|module|library|adapter))?)"
    self_claim = re.compile(rf"(?<![\w/-]){subject}\s+{UNRELEASED_PREDICATE}\b(?![-\w])", re.IGNORECASE)
    status = re.compile(r"^status\s*:\s*(?:pre[- ]release|unreleased)\b(?![-\w])", re.IGNORECASE)
    first = re.compile(rf"^(?:until|before)\s+the\s+first\s+release\b"
                       rf"(?:\s+of\s+{subject}\b|(?!\s+of\b))", re.IGNORECASE)
    standalone = re.compile(r"^not\s+(?:released\s+yet|yet\s+published)[.!]?$", re.IGNORECASE)
    for number, paragraph in prose_paragraphs(prose):
        # Keep names in inline code but ignore Markdown formatting and link destinations.
        clean = INLINE_LINK_RE.sub(r"\2", paragraph).replace("`", "").replace("**", "").replace("__", "")
        for match in re.finditer(r"\S.*?(?:[.!?](?=\s|$)|$)", clean, re.DOTALL):
            sentence = re.sub(r"^(?:[-*+>#]+\s+)*", "", match[0]).strip()
            if (self_claim.search(sentence) or status.match(sentence)
                    or first.match(sentence) or standalone.fullmatch(sentence)):
                yield number + clean.count("\n", 0, match.start()), " ".join(sentence.split())


def check_released_docs(package: Package, version: str, checkout: Path, pages: dict[str, str], *,
                        released_artifacts: set[str] | None = None) -> None:
    """Reject stale pre-release wording and source-only installs of released artifacts."""
    if not version:
        return
    artifacts = set(package.artifacts) if released_artifacts is None else released_artifacts
    registry_installs: set[str] = set()
    source_installs = []
    errors = []
    for rel, text in install_sources(package, checkout, pages):
        is_home = rel == package.home
        install_text = text.replace(r'\"', '"') if is_home else text
        for number, artifact, source, example in documented_installs(package, artifacts, install_text):
            if source:
                source_installs.append((rel, number, artifact, example))
            else:
                registry_installs.add(artifact)
        if not is_home and VERSIONING_SECTION_RE.fullmatch(Path(rel).stem.replace("-", " ")):
            continue
        prose = home_prose(text) if is_home else doc_prose(text)
        for number, statement in unreleased_statements(package, artifacts, prose):
            errors.append(f"{rel}:{number}: {statement!r} describes {package.slug} as unreleased, but {version} "
                          "is released. Update the wording to describe the released package.")
    home = checkout / package.home
    if home.is_file():
        # The home page's install command is the headline one, shown with a copy button: once released, it must
        # install the release, never a source checkout, even when a registry install is documented elsewhere.
        headline = tomllib.loads(home.read_text()).get("install")
        if isinstance(headline, str):
            for _, artifact, source, example in documented_installs(package, artifacts, headline):
                if source:
                    errors.append(f"{package.home}: install = {headline!r} installs {artifact!r} from source, but "
                                  f"{version} is released. Use the registry install, or drop the key for the "
                                  "site's default.")
    for rel, number, artifact, example in source_installs:
        if artifact not in registry_installs:
            if package.ecosystem in package_facts.RUST:
                fix = f"document a crates.io install for {artifact!r}"
            else:
                fix = f"document a Go module proxy install for {artifact!r} using a release tag or @latest"
            errors.append(f"{rel}:{number}: `{example}` installs from source, but no registry install is "
                          f"documented for {artifact!r}. Also {fix}.")
    if errors:
        raise SyncError(f"{package.slug}:\n  " + "\n  ".join(errors))


def load_home(package: Package, checkout: Path) -> dict:
    """The package's home page data from <docs_dir>/home.toml; a plain landing when the file is absent.

    tagline = "one line"          # under the name, at most 120 characters
    lead = "two or three sentences"  # `backticks` mark code in tagline, lead and feature text
    install = "cargo add …"       # one shell command, shown with a copy button
    [[feature]]                   # up to 8: title and one or two sentences
    title = "…"
    text = "…"
    [[example]]                   # up to 6: a titled code sample, with optional text above it
    title = "…"
    text = "…"
    lang = "rust"
    code = \"\"\"…\"\"\"
    """
    path = checkout / package.home
    home = {"present": False, "tagline": "", "lead": "", "install": "", "features": [], "examples_md": ""}
    if not path.exists():
        return home
    if path.is_symlink() or not path.is_file():
        raise SyncError(f"{package.slug}: {package.home} must be a regular file")
    where = f"{package.slug}: {package.home}"
    if names.contains(path.read_text()):
        raise SyncError(f"{where}: contains a personal name (public sites name no one)")
    try:
        data = tomllib.loads(path.read_text())
    except tomllib.TOMLDecodeError as error:
        raise SyncError(f"{where}: {error}") from None
    unknown = set(data) - HOME_KEYS
    if unknown:
        raise SyncError(f"{where}: unknown keys {sorted(unknown)}")
    home["present"] = True
    home["tagline"] = _plain(data.get("tagline"), f"{where} tagline", 120, required=True)
    home["lead"] = _plain(data.get("lead"), f"{where} lead", 600)
    home["install"] = _plain(data.get("install"), f"{where} install", 200)
    features = data.get("feature", [])
    if not isinstance(features, list) or len(features) > 8:
        raise SyncError(f"{where}: at most 8 [[feature]] entries")
    for i, feature in enumerate(features):
        if not isinstance(feature, dict) or set(feature) - {"title", "text"}:
            raise SyncError(f"{where}: feature[{i}] takes title and text")
        home["features"].append({"title": _plain(feature.get("title"), f"{where} feature[{i}].title", 80, True),
                                 "text": _plain(feature.get("text"), f"{where} feature[{i}].text", 400, True)})
    examples = data.get("example", [])
    if not isinstance(examples, list) or len(examples) > 6:
        raise SyncError(f"{where}: at most 6 [[example]] entries")
    blocks = []
    for i, example in enumerate(examples):
        if not isinstance(example, dict) or set(example) - {"title", "text", "lang", "code"}:
            raise SyncError(f"{where}: example[{i}] takes title, text, lang and code")
        title = _plain(example.get("title"), f"{where} example[{i}].title", 80, True)
        text = _plain(example.get("text"), f"{where} example[{i}].text", 600)
        lang = _plain(example.get("lang"), f"{where} example[{i}].lang", 30)
        lang = LANG_ALIASES.get(lang.lower(), lang.lower())
        code = example.get("code")
        if not isinstance(code, str) or not code.strip() or len(code) > 4000:
            raise SyncError(f"{where}: example[{i}].code must be 1–4000 characters")
        if EMAIL_RE.search(code):
            raise SyncError(f"{where}: example[{i}].code contains an email address")
        fence = "`" * max(3, max((len(m) for m in re.findall(r"`+", code)), default=0) + 1)
        anchor = github_slug(heading_text(title), {})
        blocks.append(f"### {title} {{#{anchor}}}\n\n" + (f"{text}\n\n" if text else "")
                      + f"{fence}{lang}\n{code.rstrip()}\n{fence}\n")
    home["examples_md"] = "\n".join(blocks)
    return home


# Checks that a released version is on its registry. Tests replace it.
REGISTRY = package_facts.crates_io_has
GO_REGISTRY = package_facts.go_proxy_has


def facts_front(facts: package_facts.Facts) -> list[str]:
    """The facts as [extra] front-matter keys for the templates; empty strings for facts the package doesn't state."""
    return [
        f"maintenance = {toml_str(facts.maintenance)}",
        f"maintenance_label = {toml_str(facts.maintenance_label)}",
        f"version = {toml_str(facts.version)}",
        f"released = {toml_str(facts.released)}",
        f"framework = {toml_str(facts.framework)}",
        f"platform = {toml_str(facts.platform)}",
        f"platform_label = {toml_str(facts.platform_label)}",
        f"language = {toml_str(facts.language)}",
    ]


def package_kit_metadata(package: Package, checkout: Path, local_check: bool, *,
                         production: bool = True) -> tuple[Package, str, dict]:
    path = checkout / "kit.toml"
    parity_path = checkout / "parity.toml"
    has_parity = parity_path.exists() or parity_path.is_symlink()
    where = f"{package.slug}: kit.toml"
    if not path.exists() and not path.is_symlink():
        if has_parity:
            raise SyncError(f"{where} with a valid [kit] commit is required for parity.toml")
        for key in ("maintenance", "status"):
            if not getattr(package, key):
                raise SyncError(f"{package.slug}: the catalogue must set {key} for a package without kit.toml")
        return package, "", {}
    if path.is_symlink() or not path.is_file():
        raise SyncError(f"{where} must be a regular file")
    data = tomllib.loads(path.read_text())
    pin = _req(_req(data, "kit", dict, where), "commit", str, where)
    if not SHA_RE.fullmatch(pin):
        raise SyncError(f"{where}: [kit] commit must be a full 40-character commit SHA")
    meta = _req(data, "package", dict, where)
    for key in ("slug", "name"):
        if meta.get(key) != getattr(package, key):
            raise SyncError(f"{where}: [package] {key} must match the catalogue")
    language = _req(meta, "language", str, where)
    if language not in {"rust", "go"}:
        raise SyncError(f"{where}: [package] language must be rust or go")
    laravel = _req(meta, "laravel", bool, where)
    ecosystem = f"laravel-{language}" if laravel else language
    if package.ecosystem != ecosystem:
        raise SyncError(f"{where}: catalogue ecosystem must be {ecosystem!r}")
    licence = meta.get("license")
    if licence is not None:
        if not isinstance(licence, str) or not licence.strip():
            raise SyncError(f"{where}: [package] license must be a non-empty string")
        # Go has no manifest licence field, so kit.toml is where a Go package declares it. Rust packages declare it
        # in Cargo.toml, which facts.py checks per crate.
        if language == "go" and licence != package.license:
            raise SyncError(f"{where}: [package] license is {licence!r}, the catalogue {package.license!r}")
    kind = meta.get("kind")
    if kind not in ("port", "app-port", "original"):
        raise SyncError(f"{where}: [package] kind must be port, app-port or original")
    if kind == "app-port" and language != "rust":
        raise SyncError(f"{where}: app-port requires Rust")
    if (kind in ("port", "app-port")) != has_parity:
        raise SyncError(f"{where}: ports require parity.toml and original packages cannot have one")
    claims = {key: _req(meta, key, str if key == "maintenance" else bool, where) for key in CLAIMS}
    status = meta.get("status", "pre-release")
    if not isinstance(status, str) or status not in KIT_STATUSES:
        raise SyncError(f"{where}: [package] status must be one of {', '.join(KIT_STATUSES)}")
    claims["status"] = KIT_STATUSES[status]
    for key, value in package.catalog_claims.items():
        if not local_check:
            raise SyncError(f"{where}: remove {key} from the catalogue; kit.toml supplies it")
        if value != claims[key]:
            raise SyncError(f"{where}: --entry {key} differs from [package] {key}")
    readme = data.get("readme", {})
    if not isinstance(readme, dict):
        raise SyncError(f"{where}: [readme] must be a table")
    relation_inputs = parse_readme_relations(readme, package.repo, f"{where} [readme]")
    if production and not local_check:
        if readme.get("listed", readme.get("parity_badge", False)) is not True:
            raise SyncError(f"{where} [readme] listed must be true for a package on the site")
    maintenance = claims["maintenance"]
    if maintenance not in package_facts.MAINTENANCE:
        raise SyncError(f"{where}: maintenance must be one of {sorted(package_facts.MAINTENANCE)}")
    lifecycle = {}
    if maintenance == "unmaintained":
        info = _req(data, "lifecycle", dict, where)
        lifecycle = {key: _plain(info.get(key), f"{where} [lifecycle] {key}", 500, required=True)
                     for key in ("last_supported_framework", "successor", "security_reports")}
        if names.contains(" ".join(lifecycle.values())):
            raise SyncError(f"{where}: [lifecycle] contains a personal name")
    independent = meta.get("independent_crates", False)
    if type(independent) is not bool or independent and (language != "rust" or kind != "original"):
        raise SyncError(f"{where}: independent_crates requires an original Rust package")
    effective = replace(package, kind=kind, independent_crates=independent, relation_inputs=relation_inputs, **claims)
    return effective, pin if has_parity else "", lifecycle


def read_parity(package: Package, checkout: Path, ref: str, kit_dir: Path | None, local_check: bool,
                allow_local: bool):
    if not ref:
        return None, "", False
    path = checkout / "parity.toml"
    if path.is_symlink() or not path.is_file():
        raise SyncError(f"{package.slug}: parity.toml must be a regular file")
    if local_check and kit_dir is None:
        raise SyncError(f"{package.slug}: pass --kit-dir to validate parity.toml without fetching the kit")
    root = kit_dir if kit_dir is not None else fetch_kit(ref, ROOT / ".cache/kit", allow_local=allow_local,
                                                                  local_package=package.is_local)
    try:
        kit = import_kit_parity(root, ref)
        port = kit.load(checkout)
        problems = kit.validate(port)
        badge = kit.badge(port) if not problems else {}
        independent = independent_port(port, KIT_LICENCES.get((root, ref)))
    except Exception as error:
        raise SyncError(f"{package.slug}: {error}") from error
    if problems:
        raise SyncError(f"{package.slug}:\n  " + "\n  ".join(problems))
    if (not isinstance(badge, dict) or type(badge.get("schemaVersion")) is not int or badge["schemaVersion"] != 1
            or badge.get("label") != "PHP parity" or badge.get("color") not in ("brightgreen", "green", "yellow")
            or not isinstance(badge.get("message"), str)):
        raise SyncError(f"{package.slug}: the kit returned an invalid PHP parity badge")
    if port.package.startswith("github.com/"):
        # Older kit badges shorten the version as if it were a Packagist release.
        # A GitHub tag is an exact ref, so preserve it while keeping the kit's badge format.
        prefix, separator, upstream = badge["message"].rpartition(" · ")
        if upstream.startswith(f"{port.package} "):
            badge = {**badge, "message": f"{prefix}{separator}{port.package} {port.version}"}
    public_text = " ".join((path.read_text(), json.dumps(badge, ensure_ascii=False), port_environment(port)))
    if names.contains(public_text):
        raise SyncError(f"{package.slug}: parity data contains a personal name")
    # Fixture source pins and image digests use @, but are not email addresses.
    published = [port.package, port.version, port.url, badge["message"], port_environment(port)]
    published.extend(f"{row.id} {row.upstream} {row.reason}" for row in port.abilities)
    if any(EMAIL_RE.search(text) or "mailto:" in text.lower() for text in published):
        raise SyncError(f"{package.slug}: parity data contains an email address or mailto: link")
    return port, json.dumps(badge, ensure_ascii=False), independent


def port_summary(port) -> str:
    c = port.counts()
    return (f"PHP parity: {port.level} ({c['covered']} covered, {c['diverged']} diverged, "
            f"{c['planned']} planned of {len(port.abilities)} abilities; {port.fixture_count:,} fixtures; "
            f"follows {port.package} {port.version}; verified {port.verified.isoformat()})")


def port_environment(port) -> str:
    env = [f"PHP {port.php}"] if port.php else []
    env += [f"{name} {version}" for name, version in sorted(port.packages.items())]
    return ", ".join(env)


def parity_front(port, rewriter: Rewriter) -> list[str]:
    fields = {
        "package": port.package, "version": port.version, "commit": port.commit[:12], "url": port.url,
        "level": port.level, "fixtures": f"{port.fixture_count:,}", "verified": port.verified.isoformat(),
        "environment": port_environment(port), "source": rewriter.github_url("parity.toml"),
        "abilities": len(port.abilities), **port.counts(),
    }
    out = ["[extra.parity]", *(f"{key} = {json.dumps(value, ensure_ascii=False)}" for key, value in fields.items())]
    for row in port.abilities:
        out += ["[[extra.parity.coverage]]", f"id = {toml_str(row.id)}", f"upstream = {toml_str(row.upstream)}",
                f"status = {toml_str(row.status)}", f"core = {str(row.core).lower()}",
                f"tests = {len(row.tests)}", f"reason = {toml_str(row.reason)}"]
    return out


def jsonld_front(facts: package_facts.Facts, package: Package, port=None) -> list[str]:
    """Extra SoftwareSourceCode properties, only those the package's files state. The template spreads them in.
    schema.org has softwareRequirements on SoftwareApplication only, so it goes on the targetProduct."""
    ld = ["[extra.ld]"]
    if port:
        upstream = {"@type": "SoftwareSourceCode", "name": port.package, "version": port.version,
                    "codeRepository": port.url}
        sources = [toml_str(credit["url"]) for credit in package.based_on]
        sources.append("{ " + ", ".join(f"{toml_str(key)} = {toml_str(value)}" for key, value in upstream.items()) + " }")
        ld.append("isBasedOn = [" + ", ".join(sources) + "]")
    if facts.language:
        ld.append(f"programmingLanguage = {toml_str(facts.language)}")
    if facts.version:
        ld.append(f"version = {toml_str(facts.version)}")
    if facts.platform:
        ld.append(f"runtimePlatform = {toml_str(facts.platform)}")
    if facts.framework or facts.version:
        ld += ["[extra.ld.targetProduct]", '"@type" = "SoftwareApplication"', f"name = {toml_str(package.name)}",
               'applicationCategory = "DeveloperApplication"']
        if facts.framework:
            ld.append(f"softwareRequirements = {toml_str(facts.framework)}")
        if facts.version:
            ld.append(f"softwareVersion = {toml_str(facts.version)}")
    return ld


def twin_header(package: Package, facts: package_facts.Facts, parity_summary: str = "") -> list[str]:
    credits = "; ".join(f"[{c['name']}]({c['url']}): {c['role']}" for c in package.based_on)
    links = ", ".join(f"[{link['label']}]({link['url']})" for link in facts.links)
    lines = [
        f"- Package: {package.name} ({package.eco['label']}, {STATUSES[package.status].lower()}), "
        f"{package.eco['artifacts'].lower()}: " + ", ".join(f"`{a}`" for a in package.artifacts),
        f"- {'; '.join([*facts.summary(), f'Licence: {package.licence_label}'])}",
        f"- Links: {links}",
        f"- Based on: {credits}",
    ]
    if parity_summary:
        lines.append(f"- {parity_summary}")
    trust = trust_text(package)
    if trust:
        lines.append(f"- {trust}")
    if package.eco["laravel"]:
        lines.append(f"- {DISCLAIMER}")
    return lines


def write_home_twin(package: Package, home: dict, description: str, base_url: str,
                    facts: package_facts.Facts, build_root: Path = BUILD, parity_summary: str = "") -> None:
    lines = [f"# {package.name}", "", f"> {description}", "", *twin_header(package, facts, parity_summary),
             f"- HTML version: {base_url}/{package.slug}/",
             f"- Documentation: {base_url}{twin_path(package.slug, '')}", ""]
    if home["lead"]:
        lines += [home["lead"], ""]
    if home["install"]:
        lines += ["```shell", home["install"], "```", ""]
    for feature in home["features"]:
        lines += [f"- **{feature['title']}.** {feature['text']}"]
    if home["features"]:
        lines.append("")
    lines.append(re.sub(r" \{#[^}]+\}$", "", home["examples_md"], flags=re.M))
    target = build_root / "twins" / f"{package.slug}.md"
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text("\n".join(lines))


def write_twin(package: Package, doc: Doc, description: str, source_url: str, base_url: str,
               facts: package_facts.Facts, build_root: Path = BUILD, parity_summary: str = "") -> None:
    page_url = base_url + docs_path(package.slug, doc.page)
    heading = f"{doc.title} ({package.name})" if doc.page else f"{package.name} documentation"
    lines = [
        f"# {heading}",
        "",
        f"> {description}",
        "",
        *twin_header(package, facts, parity_summary),
        f"- HTML version: {page_url}",
        f"- Source: {source_url}",
        "",
        doc.twin_body,
    ]
    target = build_root / "twins" / twin_path(package.slug, doc.page).lstrip("/")
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text("\n".join(lines))


# ---------------------------------------------------------------------------------------------------------------


SEMVER_NUMBER = r"(?:0|[1-9][0-9]*)"
SEMVER_ID = r"[0-9A-Za-z-]+"
SEMVER = re.compile(
    rf"({SEMVER_NUMBER})\.({SEMVER_NUMBER})\.({SEMVER_NUMBER})"
    rf"(?:-({SEMVER_ID}(?:\.{SEMVER_ID})*))?(?:\+{SEMVER_ID}(?:\.{SEMVER_ID})*)?"
)


def version_key(value: object) -> tuple:
    """SemVer precedence, ignoring build metadata."""
    match = SEMVER.fullmatch(value) if isinstance(value, str) else None
    if not match:
        raise ValueError(f"{value!r} is not a valid version")
    identifiers = match[4].split(".") if match[4] else []
    if any(part.isdecimal() and len(part) > 1 and part.startswith("0") for part in identifiers):
        raise ValueError(f"{value!r} is not a valid version")
    prerelease = tuple((0, int(part)) if part.isdecimal() else (1, part) for part in identifiers)
    return int(match[1]), int(match[2]), int(match[3]), not identifiers, prerelease


def recipe_version(where: str, slug: str, tested: object, package: dict | None) -> str:
    if package is None:
        raise SyncError(f"{where}: tested_with {slug!r} is not a listed public package")
    listed = package["version"]
    if not listed:
        raise SyncError(f"{where}: {slug} has no released version")
    try:
        tested_key, listed_key = version_key(tested), version_key(listed)
    except ValueError as error:
        raise SyncError(f"{where}: {slug}: {error}") from error
    if tested_key > listed_key:
        raise SyncError(f"{where}: {slug} tested version {tested} is newer than listed {listed}")
    line_length = 1 if listed_key[0] else 2
    if tested_key[:line_length] != listed_key[:line_length]:
        raise SyncError(f"{where}: {slug} listed version {listed} is on a newer breaking line than tested {tested}")
    return tested


def guide_front_matter(path: Path, where: str) -> dict:
    match = re.match(r"^\+\+\+[ \t]*\n(.*?)^\+\+\+[ \t]*$", path.read_text(), re.M | re.S)
    if not match:
        raise SyncError(f"{where}: expected +++ TOML front matter")
    try:
        return tomllib.loads(match[1])
    except tomllib.TOMLDecodeError as error:
        raise SyncError(f"{where}: {error}") from error


def site_guides(content: Path, packages: list[dict]) -> dict:
    def metadata(path: Path, url: str) -> tuple[dict, dict]:
        where = path.relative_to(content.parent).as_posix()
        front = guide_front_matter(path, where)
        return front, {"url": url, "title": _req(front, "title", str, where),
                       "description": _req(front, "description", str, where)}

    start, cookbook, recipes = None, None, []
    if (path := content / "start.md").is_file():
        _, start = metadata(path, "/start/")
    directory = content / "cookbook"
    paths = sorted(p for p in directory.glob("*.md") if p.is_file() and not p.name.startswith(("_", ".")))
    slugs = {path.stem for path in paths}
    if (path := directory / "_index.md").is_file():
        _, cookbook = metadata(path, "/cookbook/")
    elif paths:
        raise SyncError("content/cookbook/_index.md: required when there are recipes")
    public = {p["slug"]: p for p in packages if p["source"] == "public"}
    for path in paths:
        where = path.relative_to(content.parent).as_posix()
        slug = path.stem
        if not re.fullmatch(r"[a-z0-9]+(?:-[a-z0-9]+)*", slug):
            raise SyncError(f"{where}: use a lowercase, hyphen-separated recipe slug")
        front, recipe = metadata(path, f"/cookbook/{slug}/")
        extra = _req(front, "extra", dict, where)
        ecosystem = _req(extra, "ecosystem", str, where)
        if ecosystem not in ECOSYSTEMS:
            raise SyncError(f"{where}: unknown ecosystem {ecosystem!r}")
        twin = extra.get("twin")
        if "twin" in extra and (not isinstance(twin, str) or twin not in slugs or twin == slug):
            raise SyncError(f"{where}: twin {twin!r} must name another cookbook recipe")
        tested_with = _req(extra, "tested_with", dict, where)
        if not tested_with:
            raise SyncError(f"{where}: tested_with must list at least one package")
        tested = []
        for package_slug, version in sorted(tested_with.items()):
            version = recipe_version(where, package_slug, version, public.get(package_slug))
            tested.append({"slug": package_slug, "name": public[package_slug]["name"], "version": version})
        recipes.append({**recipe, "ecosystem_label": ECOSYSTEMS[ecosystem]["label"], "tested_with": tested,
                        "twin_url": f"/cookbook/{twin}/" if twin else ""})
    labels = {r["url"]: r["ecosystem_label"] for r in recipes}
    for r in recipes:
        r["twin_label"] = labels.get(r["twin_url"], "")
    order = {label: i for i, label in enumerate(e["label"] for e in ECOSYSTEMS.values())}
    recipes.sort(key=lambda r: (order[r["ecosystem_label"]], r["title"].casefold()))
    return {"start": start, "cookbook": cookbook, "recipes": recipes}


def clean_content() -> None:
    for entry in CONTENT.iterdir():
        if entry.name in TRACKED_CONTENT:
            continue
        if entry.is_dir() and not entry.is_symlink():
            shutil.rmtree(entry)
        else:
            entry.unlink()
    shutil.rmtree(BUILD, ignore_errors=True)
    BUILD.mkdir()


def check_entry(checkout: Path, slug: str, ecosystem: str, entry_path: Path | None) -> Package:
    """Supply enough catalogue metadata to validate an unpublished local checkout."""
    overrides = tomllib.loads(entry_path.read_text()) if entry_path else {}
    if "package" in overrides:
        packages = overrides["package"]
        if set(overrides) != {"package"} or not isinstance(packages, list) or len(packages) != 1:
            raise SyncError(f"{entry_path}: expected a single [[package]] entry")
        overrides = packages[0]
    where = str(entry_path or checkout)
    if "ref" in overrides and "based_on" not in overrides:
        # A full catalogue entry (one that pins a commit) must credit its upstream like packages.toml does; the
        # placeholder credit below only stands in for partial overrides and inferred defaults.
        raise SyncError(f"{where}: based_on must credit at least one upstream project")
    ecosystem = overrides.get("ecosystem", ecosystem)
    name = checkout.name
    license_ = "MIT"
    artifacts = [name]
    artifact_licenses = {}
    if ecosystem in package_facts.RUST:
        root, crates = package_facts.cargo_manifests(checkout)
        # Internal crates (publish = false) are not artifacts. Prefer the crate named after the repository.
        published = [crate for crate, data in crates.items() if package_facts.cargo_published(data, root)]
        if published:
            name = checkout.name if checkout.name in published else published[0]
            artifacts = [name, *(crate for crate in published if crate != name)]
            license_ = package_facts.cargo_field(crates[name], root, "license") or license_
            for crate in published:
                licence = package_facts.cargo_field(crates[crate], root, "license")
                if isinstance(licence, str) and licence != license_:
                    artifact_licenses[crate] = licence
    elif ecosystem in package_facts.GO:
        module = package_facts.go_module(package_facts.go_mod_directives(checkout))
        if module:
            name = module.rsplit("/", 1)[-1]
            artifacts = [module]
    kit_config = checkout / "kit.toml"
    if kit_config.is_file():  # kit.toml names the package; prefer it over the guess from the manifests
        kit_name = tomllib.loads(kit_config.read_text()).get("package", {}).get("name")
        if isinstance(kit_name, str) and kit_name:
            name = kit_name
            if ecosystem in package_facts.RUST and kit_name in artifacts:
                artifacts = [kit_name, *(crate for crate in artifacts if crate != kit_name)]
    head = subprocess.run(["git", "rev-parse", "HEAD"], cwd=checkout, capture_output=True, text=True)
    changelog = overrides.get("changelog", "CHANGELOG.md" if (checkout / "CHANGELOG.md").is_file() else None)
    if changelog is not None and (not isinstance(changelog, str) or not changelog):
        raise SyncError(f"{where}: changelog must be a non-empty string")
    entry = {
        "slug": slug, "ecosystem": ecosystem, "name": name, "artifacts": artifacts, "repo": f"bowerbird-si/{name}",
        "ref": head.stdout.strip() if head.returncode == 0 else "0" * 40, "docs_dir": "docs",
        # A full catalogue entry states its own per-crate licences, as packages.toml must; only a partial override
        # or a guessed entry borrows the ones read from the manifests.
        "license": license_, "artifact_licenses": {} if "ref" in overrides else artifact_licenses, "changelog": changelog,
        "notice": "NOTICE" if (checkout / "NOTICE").is_file() else None,
        "title": name, "summary": name,
        "based_on": [{"name": "upstream", "url": "https://example.invalid/", "role": "check-package placeholder"}],
    }
    if not (checkout / "kit.toml").exists():
        entry["maintenance"] = "active"
        history = package_facts.releases((checkout / changelog).read_text(), changelog) if changelog else []
        entry["status"] = "alpha" if history else "unreleased"
    elif overrides.get("status") == "pre-release":
        overrides["status"] = KIT_STATUSES["pre-release"]
    return parse_package(entry | overrides, where, "public", allow_local=False)


def check_package(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(prog="sync.py check-package", description="Validate a local package checkout.")
    parser.add_argument("directory", type=Path)
    parser.add_argument("--slug", required=True)
    parser.add_argument("--ecosystem", required=True, choices=ECOSYSTEMS)
    parser.add_argument("--entry", type=Path, help="override inferred values with real catalogue metadata")
    parser.add_argument("--kit-dir", type=Path, help="local kit checkout for validating a port offline")
    parser.add_argument("--registry", action="store_true", help="check released versions on public registries")
    parser.add_argument("--registry-artifact", action="append", default=[],
                        help="check only this Rust artifact on crates.io (repeatable)")
    parser.add_argument("--json", action="store_true", help="emit a JSON result")
    args = parser.parse_args(argv)
    errors, pages = [], []
    try:
        checkout = args.directory.resolve()
        if not checkout.is_dir():
            raise SyncError(f"{checkout}: package directory does not exist")
        package = check_entry(checkout, args.slug, args.ecosystem, args.entry)
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            built = build_package(package, checkout, PRODUCTION_BASE, content_root=root / "content",
                                  build_root=root / "build", check_registry=True if args.registry else set(args.registry_artifact), local_check=True,
                                  kit_dir=args.kit_dir.resolve() if args.kit_dir else None)
            pages = built["pages"]
    except (SyncError, package_facts.FactsError, OSError, ValueError) as error:
        errors = [line.strip() for line in str(error).splitlines() if line.strip()]
    if args.json:
        print(json.dumps({"ok": not errors, "errors": errors, "pages": pages}, ensure_ascii=False))
    elif errors:
        print("\n".join(errors), file=sys.stderr)
    else:
        print(f"✓ {package.slug}: {len(pages)} pages")
    return int(bool(errors))


def main(argv: list[str]) -> int:
    if argv and argv[0] == "check-package":
        return check_package(argv[1:])
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--base-url", required=True)
    parser.add_argument("--preview", action="store_true", help="include the private overlay (tailnet only)")
    parser.add_argument("--overlay", type=Path, default=Path(os.environ.get("BWB_OSS_OVERLAY", DEFAULT_OVERLAY)))
    parser.add_argument("--catalog", type=Path, default=ROOT / "packages.toml")
    parser.add_argument("--allow-local-repos", action="store_true", help="tests only: file:// repositories")
    args = parser.parse_args(argv)
    base_url = args.base_url.rstrip("/")
    try:
        packages = load_catalog(args.catalog, args.overlay if args.preview else None, args.allow_local_repos)
        clean_content()
        manifest = {"base_url": base_url, "preview": args.preview, "packages": [], "has_laravel": False}
        relation_inputs: dict[str, RelationInputs] = {}
        for package in packages:
            anonymous = not args.preview or package.source == "public"
            cache = ROOT / ".cache" / ("public-repos" if anonymous else "preview-repos")
            checkout = fetch(package, cache, anonymous=anonymous and not package.is_local)
            built = build_package(package, checkout, base_url, allow_local=args.allow_local_repos,
                                  production=not args.preview, relation_inputs=relation_inputs)
            manifest["packages"].append(built)
            manifest["has_laravel"] = manifest["has_laravel"] or built["laravel"]
            print(f"synced {package.slug} ({package.repo} @ {package.ref[:12]}, {package.source})")
        manifest["package_relations"] = resolve_relations(packages, relation_inputs)
        groups = dict.fromkeys(pkg["listing_group"] for pkg in manifest["packages"])
        # Keep the catalogue's ecosystem order and always put applications last.
        manifest["package_groups"] = sorted(groups, key=lambda group: group == "Applications")
        manifest.update(site_guides(CONTENT, manifest["packages"]))
        (BUILD / "manifest.json").write_text(json.dumps(manifest, indent=2, ensure_ascii=False) + "\n")
        if not packages:
            print("synced 0 packages")
    except (SyncError, ValueError, OSError) as error:
        print(f"sync: {error}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
