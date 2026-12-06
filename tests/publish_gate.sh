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
ecosystem = "rust"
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
sed "s/$NAME/format/" "$fixture/Cargo.toml" >"$public_fixture/Cargo.toml"
sed -e "s/$NAME/format/" -e 's/zebraquokka/format/' -e 's/kind = "port"/kind = "original"/' \
  "$fixture/kit.toml" >"$public_fixture/kit.toml"
git -C "$public_fixture" init -q
git -C "$public_fixture" add -A
git -C "$public_fixture" -c user.name="Bowerbird SI" -c user.email=fixture commit -qm fixture
public_sha=$(git -C "$public_fixture" rev-parse HEAD)

site="$work/site"
mkdir "$site"
(cd "$repo" && git ls-files -z --cached --others --exclude-standard | xargs -0 -I{} cp --parents {} "$site/")
cp -R "$repo/.tools" "$site/.tools" 2>/dev/null || true
cd "$site"
sed -e "s|file://$fixture|file://$public_fixture|" -e "s/$sha/$public_sha/" \
  -e "s/$NAME/format/" -e 's/zebraquokka/format/' "$work/overlay.toml" > packages.toml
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

echo "✓ publish gate holds"
