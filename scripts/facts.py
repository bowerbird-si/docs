"""Facts about a package, read from its own files at the pinned commit and checked against the catalog.

sync.py calls `read_facts` for every package. Nothing here is hand-written: the version and its date come from
the changelog, the licence, MSRV and framework range from the manifests, the links from the files that exist. A
fact that the package's files don't state is left out. When the catalog contradicts the files (licence, status,
version, a release missing from the registry), the build fails.

Standard library only (Python 3.11+).
"""

from __future__ import annotations

import os
import re
import tomllib
import urllib.error
import urllib.request
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable

MAINTENANCE = {"active": "Active", "maintenance": "Maintenance only", "unmaintained": "Unmaintained"}
LANGUAGES = {"laravel-rust": "Rust", "rust": "Rust", "laravel-php": "PHP", "php": "PHP", "typescript": "TypeScript",
             "python": "Python", "go": "Go", "laravel-go": "Go", "tool": ""}
RUST = {"laravel-rust", "rust"}
GO = {"laravel-go", "go"}
COMMUNITY_URL = "https://bowerbird.si/community"  # zola.toml extra.community_url
# The framework crate a package of each ecosystem depends on, and how the site names it.
FRAMEWORKS = {"laravel-rust": "laravel-rust"}
LICENSE_FILES = ("LICENSE", "LICENSE.md", "LICENSE.txt", "LICENSE-MIT")
SECURITY_FILES = ("SECURITY.md", ".github/SECURITY.md", "docs/SECURITY.md")
CONTRIBUTING_FILES = ("CONTRIBUTING.md", ".github/CONTRIBUTING.md", "docs/CONTRIBUTING.md")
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
    artifact_versions: dict[str, str] = field(default_factory=dict)
    primary_artifact: str = ""
    dependencies: set[str] = field(default_factory=set)

    def summary(self) -> list[str]:
        """The facts as short "Label: value" strings, for llms.txt and the Markdown twins."""
        out = [f"Maintenance: {self.maintenance_label.lower()}",
               f"Latest release: {self.version} ({self.released})" if self.version else "Latest release: none yet"]
        if self.artifact_versions:
            out.extend(f"Release of {name}: {version}" for name, version in self.artifact_versions.items())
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


def _published_dependencies(data: dict, root: dict) -> set[str]:
    """Crate names a manifest depends on at runtime: [dependencies] and target-specific dependencies,
    with renamed (`package = …`) and inherited (`workspace = true`) entries resolved to real crate names."""
    workspace = root.get("workspace", {}).get("dependencies", {})
    tables = [data.get("dependencies", {})]
    tables += [target.get("dependencies", {}) for target in data.get("target", {}).values() if isinstance(target, dict)]
    names = set()
    for table in tables:
        for key, dep in table.items():
            if isinstance(dep, dict) and dep.get("workspace") is True:
                dep = workspace.get(key, {})
            names.add(dep.get("package", key) if isinstance(dep, dict) else key)
    return names


def cargo_manifests(checkout: Path, *, locations: dict[str, Path] | None = None,
                    dependencies: set[str] | None = None) -> tuple[dict, dict[str, dict]]:
    """Read the workspace root and crate manifests. When gathering relations, also scan deeper members."""
    root_path = checkout / "Cargo.toml"
    root = tomllib.loads(root_path.read_text()) if root_path.is_file() else {}
    crates = {}
    paths = []
    for directory, subdirs, files in os.walk(checkout):
        folder = Path(directory)
        subdirs[:] = [name for name in subdirs if not name.startswith(".") and name != "target"]
        if dependencies is None and len(folder.relative_to(checkout).parts) >= 2:
            subdirs.clear()
        if "Cargo.toml" in files:
            path = folder / "Cargo.toml"
            if path.is_file() and not path.is_symlink():
                paths.append(path)
    for path in sorted(paths, key=lambda p: (len(p.parts), p)):
        data = root if path == root_path else tomllib.loads(path.read_text())
        name = data.get("package", {}).get("name")
        if isinstance(name, str):
            crates.setdefault(name, data)
            if locations is not None:
                locations.setdefault(name, path)
        if dependencies is not None and isinstance(name, str) and data["package"].get("publish", True) not in (False, []):
            # Only crates that are published count: examples, fuzz targets and test harnesses
            # (publish = false) are not part of what users install.
            dependencies.update(_published_dependencies(data, root))
    return root, crates


def cargo_field(crate: dict, root: dict, key: str):
    value = crate.get("package", {}).get(key)
    if isinstance(value, dict) and value.get("workspace") is True:
        return root.get("workspace", {}).get("package", {}).get(key)
    return value


def cargo_published(crate: dict, root: dict) -> bool:
    """False for internal crates: `publish = false`, `publish = []`, or either inherited from the workspace."""
    publish = cargo_field(crate, root, "publish")
    return not (publish is False or publish == [])


def cargo_library(crate: dict, manifest: Path) -> bool:
    """Whether a crate has a library target that can be documented."""
    lib = crate.get("lib")
    if lib is not None:
        return lib.get("doc", True)
    return crate["package"].get("autolib", True) and (manifest.parent / "src/lib.rs").is_file()


def _dependency_req(crate: dict, root: dict, name: str) -> str:
    """The version requirement on crate `name`, also when the dependency is renamed
    (`laravel = { package = "laravel-rust", version = "0.2" }`) or inherited from the workspace."""
    workspace_deps = root.get("workspace", {}).get("dependencies", {})
    for key, dep in crate.get("dependencies", {}).items():
        if isinstance(dep, dict) and dep.get("workspace") is True:
            inherited = workspace_deps.get(key)
            dep = {**inherited, **{k: v for k, v in dep.items() if k != "workspace"}} \
                if isinstance(inherited, dict) else inherited
        package = dep.get("package", key) if isinstance(dep, dict) else key
        if package != name:
            continue
        version = dep.get("version") if isinstance(dep, dict) else dep
        if isinstance(version, str):
            return version
    return ""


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
# Go manifests and registry


def go_mod_directives(checkout: Path, *, dependencies: set[str] | None = None) -> dict[str, list[list[str]]]:
    """Collect module, go and require directives, and optionally collect only direct dependency names."""
    path = checkout / "go.mod"
    directives = {"module": [], "go": [], "require": []}
    in_require = False
    if not path.is_file():
        return directives
    for line in path.read_text().splitlines():
        content, _, comment = line.partition("//")
        fields = content.split()
        if not fields:
            continue
        if in_require:
            if fields == [")"]:
                in_require = False
                continue
            requirement = fields
        elif fields == ["require", "("]:
            in_require = True
            continue
        elif fields[0] == "require" and len(fields) > 1:
            requirement = fields[1:]
        else:
            if fields[0] in directives and len(fields) > 1:
                directives[fields[0]].append(fields[1:])
            continue
        directives["require"].append(requirement)
        if dependencies is not None and comment.split()[:1] != ["indirect"]:
            dependencies.add(requirement[0].strip('"'))
    return directives


def go_module(directives: dict[str, list[list[str]]]) -> str:
    entries = directives["module"]
    return entries[0][0].strip('"') if entries else ""


def escape_go_module(module: str) -> str:
    """Go's module proxy escapes uppercase ASCII letters to preserve case in paths."""
    return re.sub(r"[A-Z]", lambda match: "!" + match[0].lower(), module)


def _http_status(url: str, what: str) -> int:
    """The HTTP status of a GET, raising FactsError only when the service can't be reached or errors."""
    request = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    try:
        with urllib.request.urlopen(request, timeout=20) as response:
            return response.status
    except urllib.error.HTTPError as error:
        if error.code in (404, 410):
            return error.code
        raise FactsError(f"{what} answered {error.code} for {url}") from error
    except urllib.error.URLError as error:
        raise FactsError(f"{what} is unreachable: {error.reason}") from error


def go_proxy_has(module: str, version: str, status: Callable[[str, str], int] = _http_status) -> bool:
    """True when the version is published. The module proxy's edges cache a "not found" for up to half an hour
    after a first publish, so a 404 or 410 there is checked against the checksum database: sum.golang.org has an
    entry for a version only once the proxy has fetched it from its origin."""
    escaped = escape_go_module(module)
    if status(f"https://proxy.golang.org/{escaped}/@v/v{version}.info", "Go module proxy") == 200:
        return True
    return status(f"https://sum.golang.org/lookup/{escaped}@v{version}", "Go checksum database") == 200


# ---------------------------------------------------------------------------------------------------------------


def read_facts(package, checkout: Path, changelog_url: str, blob_url: Callable[[str], str],
               registry: Callable[[str, str], bool] | None = crates_io_has,
               go_registry: Callable[[str, str], bool] | None = go_proxy_has, *,
               collect_dependencies: bool = False) -> Facts:
    """Facts for `package` (a sync.Package) from its checkout at the pinned commit. Raises FactsError."""
    where = f"{package.slug} @ {package.ref[:12]}"
    facts = Facts(language=LANGUAGES[package.ecosystem], maintenance=package.maintenance,
                  maintenance_label=MAINTENANCE[package.maintenance])

    if not any((checkout / name).is_file() for name in LICENSE_FILES):
        raise FactsError(f"{where}: no LICENSE file")
    locations = {}
    dependencies = facts.dependencies if collect_dependencies else None
    root, crates = (cargo_manifests(checkout, locations=locations, dependencies=dependencies)
                    if package.ecosystem in RUST else ({}, {}))
    primary = package.artifacts[0]
    if package.independent_crates:
        dates = {}
        for artifact in package.artifacts:
            if artifact not in locations:
                raise FactsError(f"{where}: artifact {artifact!r} has no Cargo.toml")
            changelog = locations[artifact].with_name("CHANGELOG.md")
            history = releases(changelog.read_text(), str(changelog)) if changelog.is_file() else []
            if not history:
                continue  # sibling has not had its first release
            version, date = history[0]
            if version != cargo_field(crates[artifact], root, "version"):
                raise FactsError(f"{where}: {artifact} does not match its own release changelog")
            facts.artifact_versions[artifact], dates[artifact] = version, date
        if facts.artifact_versions:
            primary = max(dates, key=dates.__getitem__)
            facts.version, facts.released = facts.artifact_versions[primary], dates[primary]
            facts.primary_artifact = primary
    elif package.changelog:
        history = releases((checkout / package.changelog).read_text(), f"{where}: {package.changelog}")
        if history:
            facts.version, facts.released = history[0]
    released = bool(facts.version)
    if package.status == "unreleased" and released:
        raise FactsError(f"{where}: the changelog has release {facts.version}, but the catalog says unreleased")
    if package.status != "unreleased" and not released:
        raise FactsError(f"{where}: the catalog says {package.status}, but the changelog has no release")

    links = [{"label": "Repository", "url": package.web_url}]
    if package.ecosystem in RUST:
        for artifact in package.artifacts:
            crate = crates.get(artifact)
            if crate is None:
                raise FactsError(f"{where}: artifact {artifact!r} has no Cargo.toml")
            if not cargo_published(crate, root):
                raise FactsError(f"{where}: artifact {artifact!r} sets publish = false; list only published crates")
            license_ = cargo_field(crate, root, "license")
            expected = package.artifact_licenses.get(artifact, package.license)
            if license_ != expected:
                raise FactsError(f"{where}: {artifact} declares licence {license_!r}, the catalog {expected!r}")
        main = crates[primary]
        msrv = cargo_field(main, root, "rust-version")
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
            if package.independent_crates:
                versions = facts.artifact_versions
            else:
                manifest_version = cargo_field(main, root, "version")
                if manifest_version != facts.version:
                    raise FactsError(f"{where}: the changelog's latest release is {facts.version}, "
                                     f"but {primary} is version {manifest_version}")
                versions = dict.fromkeys(package.artifacts, facts.version)
            for artifact, version in versions.items():
                if registry is not None and not registry(artifact, version):
                    raise FactsError(f"{where}: {artifact} {version} is not on crates.io")
            links.append({"label": "crates.io", "url": f"https://crates.io/crates/{primary}/{versions[primary]}"})
            docs_crate = primary
            if package.kind == "app-port":
                docs_crate = next((name for name in versions if cargo_library(crates[name], locations[name])), "")
            if docs_crate:
                links.append({"label": "docs.rs", "url": f"https://docs.rs/{docs_crate}/{versions[docs_crate]}"})
    elif package.ecosystem in GO:
        directives = go_mod_directives(checkout, dependencies=dependencies)
        module = go_module(directives)
        if not module:
            raise FactsError(f"{where}: go.mod must declare module {primary!r}")
        if module != primary:
            raise FactsError(f"{where}: go.mod declares module {module!r}, the catalog {primary!r}")
        if directives["go"]:
            facts.platform, facts.platform_label = f"Go {directives['go'][0][0]} or later", "Go"
        if package.ecosystem == "laravel-go":
            for requirement in directives["require"]:
                if len(requirement) == 2 and requirement[0].strip('"') == "go.laravel.com":
                    facts.framework = f"go.laravel.com {requirement[1]} or later"
                    break
        if released:
            if go_registry is not None and not go_registry(module, facts.version):
                raise FactsError(f"{where}: {module} v{facts.version} is not on the Go module proxy")
            links.append({"label": "pkg.go.dev", "url": f"https://pkg.go.dev/{module}@v{facts.version}"})

    if changelog_url:
        links.append({"label": "Changelog", "url": changelog_url})
    contributing = next((name for name in CONTRIBUTING_FILES if (checkout / name).is_file()), None)
    if contributing:
        links.append({"label": "Contributing", "url": blob_url(contributing)})
    security = next((name for name in SECURITY_FILES if (checkout / name).is_file()), None)
    links.append({"label": "Security policy", "url": blob_url(security)} if security else
                 {"label": "Report a vulnerability", "url": f"{package.web_url}/security/advisories/new"})
    if getattr(package, "community", False):
        links.append({"label": "Community", "url": COMMUNITY_URL})
    facts.links = links
    return facts
