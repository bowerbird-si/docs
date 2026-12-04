"""Facts about a package, read from its own files at the pinned commit and checked against the catalog.

sync.py calls `read_facts` for every package. Nothing here is hand-written: the version and its date come from
the changelog, the licence, MSRV and framework range from the manifests, the links from the files that exist. A
fact that the package's files don't state is left out. When the catalog contradicts the files (licence, status,
version, a release missing from the registry, the trust line on an unreleased package), the build fails.

Standard library only (Python 3.11+).
"""

from __future__ import annotations

import re
import tomllib
import urllib.error
import urllib.request
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable

MAINTENANCE = {"active": "Active", "maintenance": "Maintenance only", "unmaintained": "Unmaintained"}
LANGUAGES = {"laravel-rust": "Rust", "rust": "Rust", "laravel-php": "PHP", "php": "PHP", "typescript": "TypeScript",
             "python": "Python", "go": "Go", "tool": ""}
RUST = {"laravel-rust", "rust"}
# The framework crate a package of each ecosystem depends on, and how the site names it.
FRAMEWORKS = {"laravel-rust": "laravel-rust"}
LICENSE_FILES = ("LICENSE", "LICENSE.md", "LICENSE.txt", "LICENSE-MIT")
SECURITY_FILES = ("SECURITY.md", ".github/SECURITY.md", "docs/SECURITY.md")
UNRELEASED_RE = re.compile(r"^\[?unreleased\]?$", re.IGNORECASE)
# Keep a Changelog: "## [1.2.3] - 2026-12-04", optionally "[YANKED]".
RELEASE_RE = re.compile(r"^\[v?(\d+\.\d+\.\d+(?:-[0-9A-Za-z.-]+)?)\](?:\([^)]*\))?\s+-\s+(\d{4}-\d{2}-\d{2})"
                        r"(?:\s+\[YANKED\])?$")
CARET_RE = re.compile(r"^\^?(\d+)(?:\.(\d+))?(?:\.(\d+))?$")
USER_AGENT = "bowerbird-oss-docs-build (+https://oss.bowerbird.si)"


class FactsError(Exception):
    pass


@dataclass
class Facts:
    language: str = ""
    maintenance: str = ""
    maintenance_label: str = ""
    version: str = ""        # the newest released version; empty when none is released
    released: str = ""       # its date, YYYY-MM-DD
    framework: str = ""      # e.g. "laravel-rust 0.2.x"
    platform: str = ""       # e.g. "Rust 1.99 or later"
    platform_label: str = ""  # "MSRV" or "Go"
    links: list[dict] = field(default_factory=list)

    def summary(self) -> list[str]:
        """The facts as short "Label: value" strings, for llms.txt and the Markdown twins."""
        out = [f"Maintenance: {self.maintenance_label.lower()}",
               f"Latest release: {self.version} ({self.released})" if self.version else "Latest release: none yet"]
        if self.framework:
            out.append(f"Framework: {self.framework}")
        if self.platform:
            out.append(f"{self.platform_label}: {self.platform}")
        return out


# ---------------------------------------------------------------------------------------------------------------
# Changelog


def releases(text: str, where: str) -> list[tuple[str, str]]:
    """(version, date) for every release heading, newest first. Any other `## ` heading fails the build."""
    found, fence = [], None
    for line in text.splitlines():
        stripped = line.strip()
        if stripped.startswith(("```", "~~~")):
            marker = stripped[:3]
            fence = None if fence == marker else (fence or marker)
            continue
        if fence or not line.startswith("## "):
            continue
        heading = line[3:].strip()
        if UNRELEASED_RE.match(heading):
            continue
        match = RELEASE_RE.match(heading)
        if not match:
            raise FactsError(f"{where}: heading {heading!r} is not a Keep a Changelog release "
                             "(`## [x.y.z] - YYYY-MM-DD`)")
        found.append((match[1], match[2]))
    return found


# ---------------------------------------------------------------------------------------------------------------
# Rust manifests


def _cargo_manifests(checkout: Path) -> tuple[dict, dict[str, dict]]:
    """The workspace root's data, and every crate manifest by crate name (root, one and two levels down)."""
    root_path = checkout / "Cargo.toml"
    root = tomllib.loads(root_path.read_text()) if root_path.is_file() else {}
    crates = {}
    for pattern in ("Cargo.toml", "*/Cargo.toml", "*/*/Cargo.toml"):
        for path in sorted(checkout.glob(pattern)):
            parts = path.relative_to(checkout).parts
            if any(p.startswith(".") or p == "target" for p in parts) or path.is_symlink():
                continue
            data = root if path == root_path else tomllib.loads(path.read_text())
            name = data.get("package", {}).get("name")
            if isinstance(name, str):
                crates.setdefault(name, data)
    return root, crates


def _inherited(crate: dict, root: dict, key: str):
    value = crate.get("package", {}).get(key)
    if isinstance(value, dict) and value.get("workspace") is True:
        return root.get("workspace", {}).get("package", {}).get(key)
    return value


def _dependency_req(crate: dict, root: dict, name: str) -> str:
    dep = crate.get("dependencies", {}).get(name)
    if isinstance(dep, dict) and dep.get("workspace") is True:
        dep = root.get("workspace", {}).get("dependencies", {}).get(name)
    if isinstance(dep, dict):
        dep = dep.get("version")
    return dep if isinstance(dep, str) else ""


def describe_req(req: str) -> str:
    """A Cargo version requirement in words: "0.1.6" is "0.1.x (0.1.6 or later)", "0.2" is "0.2.x"."""
    match = CARET_RE.match(req.strip())
    if not match:
        return req.strip()
    major, minor, patch = match[1], match[2], match[3]
    if major != "0":
        series, floor_given = f"{major}.x", minor not in (None, "0") or patch not in (None, "0")
    elif minor is not None:
        series, floor_given = f"0.{minor}.x", patch not in (None, "0")
    else:
        return "0.x"
    floor = ".".join(p for p in (major, minor, patch) if p is not None)
    return f"{series} ({floor} or later)" if floor_given else series


def crates_io_has(name: str, version: str) -> bool:
    request = urllib.request.Request(f"https://crates.io/api/v1/crates/{name}/{version}",
                                     headers={"User-Agent": USER_AGENT})
    try:
        with urllib.request.urlopen(request, timeout=20) as response:
            return response.status == 200
    except urllib.error.HTTPError as error:
        if error.code == 404:
            return False
        raise FactsError(f"crates.io answered {error.code} for {name} {version}") from error
    except urllib.error.URLError as error:
        raise FactsError(f"crates.io is unreachable: {error.reason}") from error


# ---------------------------------------------------------------------------------------------------------------


def read_facts(package, checkout: Path, changelog_url: str, blob_url: Callable[[str], str],
               registry: Callable[[str, str], bool] = crates_io_has) -> Facts:
    """Facts for `package` (a sync.Package) from its checkout at the pinned commit. Raises FactsError."""
    where = f"{package.slug} @ {package.ref[:12]}"
    facts = Facts(language=LANGUAGES[package.ecosystem], maintenance=package.maintenance,
                  maintenance_label=MAINTENANCE[package.maintenance])

    if not any((checkout / name).is_file() for name in LICENSE_FILES):
        raise FactsError(f"{where}: no LICENSE file")
    if package.changelog:
        history = releases((checkout / package.changelog).read_text(), f"{where}: {package.changelog}")
        if history:
            facts.version, facts.released = history[0]
    released = bool(facts.version)
    if package.status == "unreleased" and released:
        raise FactsError(f"{where}: the changelog has release {facts.version}, but the catalog says unreleased")
    if package.status != "unreleased" and not released:
        raise FactsError(f"{where}: the catalog says {package.status}, but the changelog has no release")
    if package.trust_line and not released:
        raise FactsError(f"{where}: trust_line is set, but the package has no release")

    primary = package.artifacts[0]
    links = [{"label": "Repository", "url": package.web_url}]
    if package.ecosystem in RUST:
        root, crates = _cargo_manifests(checkout)
        for artifact in package.artifacts:
            crate = crates.get(artifact)
            if crate is None:
                raise FactsError(f"{where}: artifact {artifact!r} has no Cargo.toml")
            license_ = _inherited(crate, root, "license")
            if license_ != package.license:
                raise FactsError(f"{where}: {artifact} declares licence {license_!r}, the catalog {package.license!r}")
        main = crates[primary]
        msrv = _inherited(main, root, "rust-version")
        if isinstance(msrv, str):
            facts.platform, facts.platform_label = f"Rust {msrv} or later", "MSRV"
        framework = FRAMEWORKS.get(package.ecosystem)
        if framework:
            for artifact in package.artifacts:
                req = _dependency_req(crates[artifact], root, framework)
                if req:
                    facts.framework = f"{framework} {describe_req(req)}"
                    break
        if released:
            manifest_version = _inherited(main, root, "version")
            if manifest_version != facts.version:
                raise FactsError(f"{where}: the changelog's latest release is {facts.version}, "
                                 f"but {primary} is version {manifest_version}")
            for artifact in package.artifacts:
                if not registry(artifact, facts.version):
                    raise FactsError(f"{where}: {artifact} {facts.version} is not on crates.io")
            links += [{"label": "crates.io", "url": f"https://crates.io/crates/{primary}/{facts.version}"},
                      {"label": "docs.rs", "url": f"https://docs.rs/{primary}/{facts.version}"}]
    elif package.ecosystem == "go":
        go_mod = checkout / "go.mod"
        if go_mod.is_file():
            text = go_mod.read_text()
            go = re.search(r"^go\s+(\d+\.\d+(?:\.\d+)?)\s*$", text, re.M)
            if go:
                facts.platform, facts.platform_label = f"Go {go[1]} or later", "Go"
            module = re.search(r"^module\s+(\S+)\s*$", text, re.M)
            if released and module:
                links.append({"label": "pkg.go.dev", "url": f"https://pkg.go.dev/{module[1]}@v{facts.version}"})

    if changelog_url:
        links.append({"label": "Changelog", "url": changelog_url})
    security = next((name for name in SECURITY_FILES if (checkout / name).is_file()), None)
    links.append({"label": "Security policy", "url": blob_url(security)} if security else
                 {"label": "Report a vulnerability", "url": f"{package.web_url}/security/advisories/new"})
    facts.links = links
    return facts
