#!/usr/bin/env bash
# End-to-end test of the publish gate: a package in the private overlay appears in a preview build and nowhere in a
# production build (pages, sitemap, llms.txt, twins, search index), and the production check catches a planted leak.
# Runs in a throwaway copy of the repository, with a local fixture package named so it cannot occur by chance.
set -euo pipefail
repo=$(cd "$(dirname "$0")/.." && pwd)
work=$(mktemp -d)
trap 'rm -rf "$work"' EXIT
NAME=zebraquokka-fixture-pkg

# The fixture package repository.
fixture="$work/fixture"
mkdir -p "$fixture/docs"
cat >"$fixture/docs/index.md" <<MD
# $NAME

This overview explains how to use the $NAME package.

## Getting started with \`$NAME\`

- [Guide](guide.md)

## Examples

- [Cookbook](cookbook.md)
MD
cat >"$fixture/docs/guide.md" <<MD
# Guide

How $NAME works, with a template: \`{{ value|filter(2) }}\`.

## Usage with \`$NAME\`

\`\`\`blade
{{ \$user->name }}
\`\`\`
MD
cat >"$fixture/docs/cookbook.md" <<'MD'
# Cookbook

Recipes and examples for using the fixture package.
MD
cat >"$fixture/Cargo.toml" <<TOML
[package]
name = "$NAME"
version = "0.1.0"
edition = "2024"
license = "MIT"
TOML
echo "MIT License" >"$fixture/LICENSE"
mkdir "$fixture/docs/_notes"
echo "# Internal notes" >"$fixture/docs/_notes/plan.md"   # _ folders are never published
python3 "$repo/tests/parity_fixture.py" "$work/kit" "$fixture" "$NAME" zebraquokka
sed -i 's/^laravel = false$/laravel = true/' "$fixture/kit.toml"
git -C "$fixture" init -q
git -C "$fixture" add -A
git -C "$fixture" -c user.name=test -c user.email=test@example.invalid commit -qm fixture
sha=$(git -C "$fixture" rev-parse HEAD)

cat >"$work/overlay.toml" <<TOML
[[package]]
slug = "zebraquokka"
name = "$NAME"
title = "Fixture"
summary = "A fixture package for the publish-gate test."
repo = "file://$fixture"
ref = "$sha"
docs_dir = "docs"
ecosystem = "laravel-rust"
artifacts = ["$NAME"]
license = "MIT"
[[package.based_on]]
name = "Example"
url = "https://example.com/"
role = "Fixture credit."
TOML

# Keep the public side of the gate local too. The tracked site pages link to this docs route.
public_fixture="$work/format"
mkdir -p "$public_fixture/docs"
printf '# Formatting\n\nThis fixture documents formatting behavior. Read [the parity guide](parity.md).\n' \
  >"$public_fixture/docs/index.md"
printf '# Parity\n\nThis fixture describes how formatting output is compared.\n' >"$public_fixture/docs/parity.md"
cp "$fixture/LICENSE" "$public_fixture/"
# A released tool uses changelog facts without a live registry lookup.
printf '# Changelog\n\n## [0.1.1] - 2026-01-01\n\n- Fixture patch release.\n' >"$public_fixture/CHANGELOG.md"
git -C "$public_fixture" init -q
git -C "$public_fixture" add -A
git -C "$public_fixture" -c user.name="Bowerbird SI" -c user.email=fixture commit -qm fixture
public_sha=$(git -C "$public_fixture" rev-parse HEAD)

site="$work/site"
mkdir "$site"
(cd "$repo" && git ls-files -z --cached --others --exclude-standard | xargs -0 -I{} cp --parents {} "$site/")
cp -R "$repo/.tools" "$site/.tools" 2>/dev/null || true
cd "$site"
# Exercise only our fixtures, even after real site guides are added to the repository.
rm -rf content/start.md content/cookbook
# The launch post links to real packages: keep its route (the about page links to it) without those links.
printf '+++\ntitle = "Launch"\ndescription = "A fixture launch page for the publish gate test, without package links."\n+++\n\nFixture launch page.\n' >content/launch.md
sed -e "s|file://$fixture|file://$public_fixture|" -e "s/$sha/$public_sha/" \
  -e "s/$NAME/format/" -e 's/zebraquokka/format/' \
  -e 's/^ecosystem = .*/ecosystem = "tool"\nchangelog = "CHANGELOG.md"\nmaintenance = "active"\nstatus = "stable"/' \
  "$work/overlay.toml" > packages.toml
# Add an application to the overlay after deriving the public catalogue from the library alone.
app_slug=zebraquokka-app
app_fixture="$work/$app_slug"
mkdir -p "$app_fixture/docs"
mkdir -p "$app_fixture/docs/examples" "$app_fixture/docs/setup"
cat >"$app_fixture/docs/index.md" <<'MD'
# Fixture application

This fixture serves team notes through a sample wiki application.

- [Setup](setup/index.md)
- [Examples](examples/)
MD
cat >"$app_fixture/docs/setup/index.md" <<'MD'
# Setup

Prepare the fixture application for its first use.

- [Install](install.md)
MD
cat >"$app_fixture/docs/setup/install.md" <<'MD'
# Install

These steps install the fixture application for a team.

See [the sample
output](<../examples/sample.md#output>) after installation.
MD
cat >"$app_fixture/docs/examples/index.md" <<'MD'
# Examples

These examples show what the fixture application can do.

## Basic tasks

- [Sample](sample.md)
MD
cat >"$app_fixture/docs/examples/sample.md" <<'MD'
# Sample

This example illustrates a basic fixture application task.

## Output

This is sample output for the fixture application.
MD
sed "s/$NAME/$app_slug/" "$fixture/Cargo.toml" >"$app_fixture/Cargo.toml"
printf '\n[dependencies]\nfixture-lib = { package = "%s", version = "0.1.0" }\n' "$NAME" >>"$app_fixture/Cargo.toml"
cp "$fixture/LICENSE" "$app_fixture/"
printf 'Upstream notice for the example wiki.\n' >"$app_fixture/NOTICE"
python3 "$repo/tests/parity_fixture.py" "$work/kit" "$app_fixture" "$app_slug" "$app_slug" app-port
git -C "$app_fixture" init -q
git -C "$app_fixture" add -A
git -C "$app_fixture" -c user.name="Bowerbird SI" -c user.email=fixture commit -qm fixture
app_sha=$(git -C "$app_fixture" rev-parse HEAD)
cat >>"$work/overlay.toml" <<TOML

[[package]]
slug = "$app_slug"
name = "$app_slug"
title = "Fixture application"
summary = "A preview fixture for the application port of a wiki."
repo = "file://$app_fixture"
ref = "$app_sha"
docs_dir = "docs"
ecosystem = "laravel-rust"
artifacts = ["$app_slug"]
license = "MIT"
notice = "NOTICE"
[[package.based_on]]
name = "Example Wiki"
url = "https://github.com/example/wiki"
role = "The upstream wiki application."
TOML
export BWB_OSS_TEST_LOCAL_REPOS=1
export BWB_OSS_KIT_REPO="file://$work/kit"

echo "== preview build includes the overlay package"
scripts/build.sh --preview --base-url http://preview.invalid --overlay "$work/overlay.toml" >/dev/null
grep -q "$NAME" public/index.html
grep -q "zebraquokka/docs/guide/" public/sitemap.xml
grep -q "$NAME" public/llms.txt
test -f public/zebraquokka.md
test -f public/zebraquokka/index.html
test -f public/badges/zebraquokka/parity.json
printf '%s' '{"schemaVersion": 1, "label": "PHP parity", "message": "core · 1,204 fixtures · mews/captcha 3.5", "color": "green"}' | cmp - public/badges/zebraquokka/parity.json
grep -q 'id="php-parity"' public/zebraquokka/index.html
grep -q 'href="http://preview.invalid/zebraquokka/docs/cookbook/">Cookbook</a>' public/zebraquokka/index.html
grep -q 'id="docs-nav-group-1">Getting started with <code>zebraquokka-fixture-pkg</code>' public/zebraquokka/docs/index.html
grep -q 'role="list" aria-labelledby="docs-nav-group-2"' public/zebraquokka/docs/cookbook/index.html
grep -q 'href="http://preview.invalid/zebraquokka/docs/cookbook/" aria-current="page">Cookbook' public/zebraquokka/docs/cookbook/index.html
grep -q 'Coverage by ability' public/zebraquokka/index.html
grep -q 'Differences from PHP' public/zebraquokka/index.html
python3 - <<'PY2'
import json
import re
from pathlib import Path
html = Path("public/zebraquokka/index.html").read_text()
graph = json.loads(re.search(r'<script type="application/ld\+json">(.*?)</script>', html, re.S)[1])["@graph"]
package = next(item for item in graph if item["@type"] == "SoftwareSourceCode")
assert package["isBasedOn"] == [
    "https://example.com/",
    {"@type": "SoftwareSourceCode", "name": "mews/captcha", "version": "3.5.1",
     "codeRepository": "https://github.com/mewebstudio/captcha"},
], package
assert "level" not in package
PY2
grep -q 'PHP parity: core (1 covered, 1 diverged, 1 planned of 3 abilities; 1,204 fixtures;' public/llms.txt
grep -q 'PHP parity: core' public/zebraquokka.md
grep -q 'PHP parity: core' public/zebraquokka/docs.md
grep -q 'PHP parity: core' public/zebraquokka/docs/guide.md
grep -q '^/badges/\*$' public/_headers
test -f public/zebraquokka/docs/guide.md
grep -q '{{ $user->name }}' public/zebraquokka/docs/guide.md
grep -q 'id="usage-with-zebraquokka-fixture-pkg"' public/zebraquokka/docs/guide/index.html
test ! -e public/zebraquokka/docs/_notes
grep -q "$NAME" public/zebraquokka/index.html

echo "== application ports have their own group, exact upstream tag, and application headings"
python3 - <<'PY2'
import json
import re
from pathlib import Path

public = Path("public")
index = (public / "index.html").read_text()
groups = dict(re.findall(r'<h3 class="packages__group">(.*?)</h3>\s*<ul class="package-list">(.*?)</ul>', index, re.S))
assert list(groups) == ["Tools", "Laravel for Rust", "Applications"], list(groups)
assert 'href="/zebraquokka/"' in groups["Laravel for Rust"]
assert 'href="/zebraquokka-app/"' not in groups["Laravel for Rust"]
assert re.findall(r'href="([^"]+)"', groups["Applications"]) == ["/zebraquokka-app/"]
table = index.split('<tbody>', 1)[1].split('</tbody>', 1)[0]
rows = [row for row in re.findall(r'<tr>(.*?)</tr>', table, re.S) if 'href="/zebraquokka-app/"' in row]
assert len(rows) == 1 and 'Laravel for Rust · Application' in rows[0], rows
manifest = json.loads(Path(".build/manifest.json").read_text())
kinds = {pkg["slug"]: pkg["kind"] for pkg in manifest["packages"]}
assert kinds == {"format": "", "zebraquokka": "port", "zebraquokka-app": "app-port"}, kinds
app = (public / "zebraquokka-app/index.html").read_text()
assert "<title>zebraquokka-app: Rust port of github.com/example/wiki</title>" in app
assert 'content="Rust port of github.com/example/wiki: A preview fixture' in app
assert 'Follows <a href="https://github.com/example/wiki">github.com/example/wiki</a> at v2.0 (commit <code>aaaaaaaaaaaa</code>)' in app
assert "Application: <code>zebraquokka-app</code>" in app
assert 'href="https://github.com/example/wiki">Example Wiki</a>' in app
assert '/NOTICE">Upstream notices</a>' in app
assert app.index(">Built on</h2>") < app.index(">Related packages</h2>") < app.index(">Documentation</h2>")
assert 'href="/zebraquokka/"><span class="doc-list__title">zebraquokka-fixture-pkg · Fixture</span>' in app
assert '>This package depends on it</span>' in app
library = (public / "zebraquokka/index.html").read_text()
assert 'href="/zebraquokka-app/"><span class="doc-list__title">' in library and '>Depends on this package</span>' in library
assert "http://preview.invalid/zebraquokka-app/) — Depends on this package" in (public / "zebraquokka.md").read_text()
assert "## Related packages" not in (public / "zebraquokka/docs.md").read_text()
assert ">Related packages</h2>" not in (public / "format/index.html").read_text()
docs = (public / "zebraquokka-app/docs/index.html").read_text()
assert 'Laravel for Rust · Application' in docs
assert 'data-search-package="zebraquokka-app"' in app
assert 'data-search-package="zebraquokka-app"' in docs
assert 'class="docs-nav__section" open' not in docs
examples = (public / "zebraquokka-app/docs/examples/index.html").read_text()
assert examples.count('class="docs-nav__section" open') == 1
assert 'href="/zebraquokka-app/docs/examples/" aria-current="page">Overview' in examples
assert 'href="/zebraquokka-app/docs/setup/install/"><span>Previous</span>Install' in examples
assert 'href="/zebraquokka-app/docs/examples/sample/"><span>Next</span>Sample' in examples
assert '>In this section</h2>' in examples
assert '<span class="doc-list__text">This example illustrates a basic fixture application task.</span>' in examples
sample = (public / "zebraquokka-app/docs/examples/sample/index.html").read_text()
assert 'href="/zebraquokka-app/docs/examples/sample/" aria-current="page">Sample' in sample
assert '<li><a href="/zebraquokka-app/docs/examples/">Examples</a></li>' in sample
assert '>Basic tasks</p>' in sample
ld = json.loads(re.search(r'<script type="application/ld\+json">(.*?)</script>', sample, re.S)[1])["@graph"]
crumbs = next(row["itemListElement"] for row in ld if row["@type"] == "BreadcrumbList")
assert [row["name"] for row in crumbs] == ["Packages", "zebraquokka-app", "Docs", "Examples", "Sample"]
assert [row["position"] for row in crumbs] == [1, 2, 3, 4, 5]
assert "http://preview.invalid/zebraquokka-app/docs/examples/sample/#output" in (
    public / "zebraquokka-app/docs/setup/install/index.html").read_text()
assert "## In this section" in (public / "zebraquokka-app/docs/examples.md").read_text()
assert 'http://preview.invalid/zebraquokka-app/docs/examples/sample.md)' in (public / "llms.txt").read_text()
assert 'http://preview.invalid/zebraquokka-app/docs/examples/sample/' in (public / "sitemap.xml").read_text()
assert "/:package/docs/:section/:page.md" in (public / "_headers").read_text()
badge = json.loads((public / "badges/zebraquokka-app/parity.json").read_text())
assert badge["message"] == "core · 1,204 fixtures · github.com/example/wiki v2.0", badge
PY2

echo "== production build leaves it out everywhere"
scripts/build.sh --overlay "$work/overlay.toml" >/dev/null
if grep -rl -e "$NAME" -e zebraquokka public; then echo "leak in production output" >&2; exit 1; fi
python3 - <<'PY'
import gzip, pathlib, sys
for p in pathlib.Path("public/pagefind").rglob("*"):
    if p.is_file():
        data = p.read_bytes()
        try:
            data = gzip.decompress(data)
        except (OSError, EOFError):
            pass
        if b"zebraquokka" in data:
            sys.exit(f"leak in search index {p}")
PY
test ! -e public/zebraquokka
test ! -e public/badges/zebraquokka
test -f public/format/index.html
! grep -q 'id="php-parity"' public/format/index.html
! grep -q '>Cookbook</a>' public/format/index.html
! grep -q 'id="docs-nav-group-' public/format/docs/index.html

echo "== the production check catches an unpublished badge"
mkdir -p public/badges/zebraquokka
printf '{}' > public/badges/zebraquokka/parity.json
if python3 scripts/postbuild.py check --base-url https://oss.bowerbird.si --production --overlay "$work/overlay.toml" 2>"$work/badge-errors"; then
  echo "postbuild check missed an unpublished badge" >&2
  exit 1
fi
grep -q 'unexpected badge folder badges/zebraquokka' "$work/badge-errors"
rm -r public/badges/zebraquokka

echo "== the production check catches a planted leak"
echo "<!-- $NAME -->" >>public/about/index.html
if python3 scripts/postbuild.py check --base-url https://oss.bowerbird.si --production --overlay "$work/overlay.toml" 2>/dev/null; then
  echo "postbuild check missed a planted leak" >&2
  exit 1
fi
mkdir public/zebraquokka
if python3 scripts/postbuild.py check --base-url https://oss.bowerbird.si --production --overlay "$work/overlay.toml" 2>/dev/null; then
  echo "postbuild check missed an unexpected output folder" >&2
  exit 1
fi

echo "== start and cookbook appear only with site content"
test ! -e public/start
test ! -e public/cookbook
! grep -q -e 'href="/start/"' -e 'href="/cookbook/"' public/index.html
mkdir content/cookbook
cat >content/start.md <<'MD'
+++
title = "Get started"
description = "Fixture showing where to get started with Laravel for Rust and Laravel for Go."
+++

## Laravel for Rust

Read the [Rust fixture](/format/docs/).

## Laravel for Go

Read the [Go fixture](/format/docs/).
MD
cat >content/cookbook/_index.md <<'MD'
+++
title = "Cookbook"
description = "Fixture cookbook for trying recipes with the published example packages."
+++

A few representative example recipes.
MD
cat >content/cookbook/format-with-rust.md <<'MD'
+++
title = "Format with Rust"
description = "Fixture recipe for formatting a value with the Rust example package."
[extra]
ecosystem = "laravel-rust"
twin = "format-with-go"
[extra.tested_with]
format = "0.1.0"
+++

Use this fixture to find out how to format a value.
MD
sed -e 's/Format with Rust/Format with Go/' -e 's/the Rust/the Go/' -e 's/laravel-rust/laravel-go/' \
  -e '/^twin =/d' content/cookbook/format-with-rust.md >content/cookbook/format-with-go.md

scripts/build.sh --overlay "$work/overlay.toml" >/dev/null
python3 - <<'PY2'
import re
from pathlib import Path

import sys

sys.path.insert(0, "scripts")
import postbuild

public = Path("public")
home = (public / "index.html").read_text()
for nav in re.findall(r'<nav [^>]+aria-label="Site">(.*?)</nav>', home, re.S):
    assert re.findall(r'href="([^"]+)"', nav)[:3] == ["/start/", "/#packages", "/cookbook/"], nav
assert len(re.findall(r'<nav [^>]+aria-label="Site">', home)) == 2
assert '<a class="button button--primary" href="/start/">Get started</a>' in home

start = (public / "start/index.html").read_text()
assert '<h2 id="laravel-for-rust">Laravel for Rust</h2>' in start
assert '<h2 id="laravel-for-go">Laravel for Go</h2>' in start
cookbook = (public / "cookbook/index.html").read_text()
assert cookbook.index('href="/cookbook/format-with-rust/"') < cookbook.index('href="/cookbook/format-with-go/"')
assert cookbook.index('>Laravel for Rust</h2>') < cookbook.index('>Laravel for Go</h2>')
assert "Fixture recipe for formatting a value with the Rust example package." in cookbook
assert "Uses format" in cookbook
recipe = (public / "cookbook/format-with-rust/index.html").read_text()
assert '<strong>Tested with</strong> <a href="/format/">format</a> 0.1.0' in recipe
assert '<a href="/cookbook/format-with-go/">The same recipe for Laravel for Go</a>' in recipe

sitemap = (public / "sitemap.xml").read_text()
llms = (public / "llms.txt").read_text()
search = [text for _, text in postbuild.pagefind_texts()]
for route in ("/start/", "/cookbook/", "/cookbook/format-with-rust/", "/cookbook/format-with-go/"):
    assert f"<loc>https://oss.bowerbird.si{route}</loc>" in sitemap, route
    assert f"](https://oss.bowerbird.si{route})" in llms, route
    assert any(f'"{route}"' in text for text in search), route
PY2

echo "== a recipe cannot use a private package even in preview"
sed -i 's/^format =/zebraquokka =/' content/cookbook/format-with-rust.md
if scripts/build.sh --preview --base-url http://preview.invalid --overlay "$work/overlay.toml" >"$work/recipe-errors" 2>&1; then
  echo "preview allowed a recipe to use a private package" >&2
  exit 1
fi
grep -q "tested_with 'zebraquokka' is not a listed public package" "$work/recipe-errors"

echo "✓ publish gate holds for packages and recipes"
