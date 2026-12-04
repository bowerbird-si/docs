#!/usr/bin/env bash
# Builds the site into public/.
#
#   scripts/build.sh                                   production: public catalog, anonymous fetches, strict checks
#   scripts/build.sh --preview [--base-url <url>]      tailnet preview: also the private overlay
#   --overlay <file>                                   another private overlay (default ~/.config/bowerbird-oss/packages.preview.toml)
#
# The preview base URL defaults to this checkout's dev URL (dev url), falling back to http://localhost.
set -euo pipefail
cd "$(dirname "$0")/.."
umask 022  # the served files must be readable by the web server (dev grants it access through ACLs)

mode=production
base_url=https://oss.bowerbird.si
while [ $# -gt 0 ]; do
  case "$1" in
    --preview) mode=preview; shift ;;
    --base-url) base_url=$2; explicit_base=1; shift 2 ;;
    --overlay) export BWB_OSS_OVERLAY=$2; shift 2 ;;
    *) echo "build.sh: unknown argument $1" >&2; exit 2 ;;
  esac
done
if [ "$mode" = preview ] && [ -z "${explicit_base:-}" ]; then
  base_url=$(dev url 2>/dev/null || echo http://localhost)
fi
base_url=${base_url%/}

scripts/tools.sh
start=$(date +%s%N)
sync_args=(--base-url "$base_url")
[ "$mode" = preview ] && sync_args+=(--preview)
# Tests only (tests/publish_gate.sh): allow file:// fixture repositories.
[ "${BWB_OSS_TEST_LOCAL_REPOS:-}" = 1 ] && sync_args+=(--allow-local-repos)
python3 scripts/sync.py "${sync_args[@]}"
# Build into .build/site, then replace public/'s contents. public/ itself stays, so its ACLs (dev grants the web
# server read access with default ACLs) carry over to the new files.
rm -rf .build/site
.tools/bin/zola build --base-url "$base_url" --output-dir .build/site
mkdir -p public
find public -mindepth 1 -delete
cp -R .build/site/. public/
chmod -R u=rwX,go=rX public
python3 scripts/postbuild.py write --base-url "$base_url"
.tools/bin/pagefind --site public --output-subdir pagefind --quiet
if [ "$mode" = production ]; then
  python3 scripts/postbuild.py check --base-url "$base_url" --production ${BWB_OSS_OVERLAY:+--overlay "$BWB_OSS_OVERLAY"}
else
  python3 scripts/postbuild.py check --base-url "$base_url"
fi
echo "built $mode site for $base_url in $(( ($(date +%s%N) - start) / 1000000 )) ms"
