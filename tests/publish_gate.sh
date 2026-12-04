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

The $NAME overview. Read [the guide](guide.md).
MD
cat >"$fixture/docs/guide.md" <<MD
# Guide

How $NAME works, with a template: \`{{ value|filter(2) }}\`.

## Usage with \`$NAME\`

\`\`\`blade
{{ \$user->name }}
\`\`\`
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
status = "unreleased"
maintenance = "active"
license = "MIT"
used_in_bowerbird = false
[[package.based_on]]
name = "Example"
url = "https://example.com/"
role = "Fixture credit."
TOML

site="$work/site"
mkdir "$site"
(cd "$repo" && git ls-files -z --cached --others --exclude-standard | xargs -0 -I{} cp --parents {} "$site/")
cp -R "$repo/.tools" "$site/.tools" 2>/dev/null || true
cd "$site"
export BWB_OSS_TEST_LOCAL_REPOS=1

echo "== preview build includes the overlay package"
scripts/build.sh --preview --base-url http://preview.invalid --overlay "$work/overlay.toml" >/dev/null
grep -q "$NAME" public/index.html
grep -q "zebraquokka/docs/guide/" public/sitemap.xml
grep -q "$NAME" public/llms.txt
test -f public/zebraquokka.md
test -f public/zebraquokka/index.html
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
