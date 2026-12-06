"""Local package and kit fixtures for the parity checks.
Copyright (c) Bowerbird SI.
"""

import subprocess
import sys
from pathlib import Path

PARITY = '''schema = 1

[upstream]
package = "mews/captcha"
version = "3.5.1"
commit = "7154a930e88bdb7b02630b14105c5b7b3ecc7fb4"
license = "MIT"
url = "https://github.com/mewebstudio/captcha"

[environment]
image = "php:8.3-cli@sha256:0000000000000000000000000000000000000000000000000000000000000000"
php = "8.3"
[environment.packages]
"mews/captcha" = "3.5.1"

[regenerate]
command = "php conformance/generate.php"
outputs = ["conformance/cases"]

[fixtures]
count = 1204
source = "self"

[parity]
level = "core"
verified = 2026-12-04

[[ability]]
id = "captcha.create"
upstream = "Captcha::create()"
status = "covered"
core = true
tests = ["tests/create.rs::matches_php", "conformance/cases/api.json#create-default"]

[[ability]]
id = "captcha.check.timing"
upstream = "Captcha::check()"
status = "diverged"
reason = "Comparison takes constant time in the port."

[[ability]]
id = "captcha.config.fonts"
upstream = "config('captcha.fontsDirectory')"
status = "planned"
'''

KIT_CONFIG = '''[kit]
version = "0.1.0"
commit = "{ref}"

[package]
name = "{name}"
slug = "{slug}"
language = "rust"
kind = "port"
laravel = false
maintenance = "active"
trust_line = false
used_in_bowerbird = false

[readme]
listed = true
'''

STUB = '''
import tomllib
from types import SimpleNamespace
from .util import VERSION_MARKER


class Parity(SimpleNamespace):
    def counts(self):
        return {s: sum(row.status == s for row in self.abilities) for s in ("covered", "diverged", "planned")}

    def computed_level(self):
        if not any(row.status == "planned" for row in self.abilities):
            return "full"
        if any(row.core and row.status == "planned" for row in self.abilities):
            return "partial"
        return "core"


def load(root):
    data = tomllib.loads((root / "parity.toml").read_text())
    environment = data.get("environment", {})
    rows = [SimpleNamespace(**({"core": False, "tests": [], "reason": ""} | row)) for row in data["ability"]]
    return Parity(**data["upstream"], **data["parity"], abilities=rows, fixture_count=data["fixtures"]["count"],
                  php=environment.get("php", ""), packages=environment.get("packages", {}), schema=data["schema"])


def validate(port):
    return ["stub validator rejected schema"] if port.schema != 1 else []


def badge(port):
    major_minor = ".".join(port.version.lstrip("v").split(".")[:2])
    return {"schemaVersion": 1, "label": "PHP parity",
            "message": f"{port.level} · {port.fixture_count:,} fixtures · {port.package} {major_minor}",
            "color": {"full": "brightgreen", "core": "green", "partial": "yellow"}[port.level]}


def table(port):
    return f"Follows {port.package} {port.version}"
'''


def git(root, *args):
    return subprocess.check_output(["git", "-C", str(root), *args], text=True).strip()


def commit(root, subject):
    git(root, "add", ".")
    git(root, "-c", "user.name=Bowerbird SI", "-c", "user.email=fixture@example.invalid", "commit", "-qm", subject)
    return git(root, "rev-parse", "HEAD")


def make_kit(root):
    (root / "kit").mkdir(parents=True)
    (root / "kit/__init__.py").write_text("")
    (root / "kit/util.py").write_text('VERSION_MARKER = "first kit commit"\n')
    (root / "kit/parity.py").write_text(STUB)
    git(root, "init", "-qb", "main")
    return commit(root, "Stub parity API")


def make_port(root, ref, name, slug, *, kind="port"):
    app = kind == "app-port"
    config = KIT_CONFIG.format(ref=ref, name=name, slug=slug)
    if app:
        config = config.replace('kind = "port"', 'kind = "app-port"').replace("laravel = false", "laravel = true")
    (root / "kit.toml").write_text(config)
    parity = PARITY
    if app:
        parity = parity.replace("mews/captcha", "github.com/example/wiki").replace("3.5.1", "v2.0")
        parity = parity.replace("https://github.com/mewebstudio/captcha", "https://github.com/example/wiki")
        parity = parity.replace("7154a930e88bdb7b02630b14105c5b7b3ecc7fb4", "a" * 40)
    (root / "parity.toml").write_text(parity)
    (root / "tests").mkdir()
    (root / "tests/create.rs").write_text("#[test]\nfn matches_php() {}\n")
    (root / "conformance/cases").mkdir(parents=True)
    (root / "conformance/cases/api.json").write_text('["create-default"]\n')


if __name__ == "__main__":
    kit, port, name, slug, *kind = sys.argv[1:]
    kit = Path(kit)
    ref = git(kit, "rev-parse", "HEAD") if kit.exists() else make_kit(kit)
    make_port(Path(port), ref, name, slug, kind=kind[0] if kind else "port")
