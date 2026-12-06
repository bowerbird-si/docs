#!/usr/bin/env bash
# Releases main to Cloudflare Pages (project bowerbird-oss, https://oss.bowerbird.si) from an operator box.
#
#   scripts/release.sh             # from a clean checkout of main that equals origin/main
#
# Until GitHub Actions runs on the bowerbird-si organisation, releases run from rz. The script:
#   1. refuses unless HEAD is a clean main equal to origin/main, and holds a lock so releases never overlap;
#   2. runs scripts/check.sh and builds production without any credential;
#   3. exports the private ginger-sites deploy tool at a pinned commit into .cache/ (never into this public repo);
#   4. writes version.json, validates the output, then deploys with the shared sites token (Cloudflare Pages
#      direct upload, smoke checks on the immutable deployment URL, rollback on failure);
#   5. smoke-tests https://oss.bowerbird.si once it resolves, and records the release in .ci/.
#
# It takes several minutes (every package is fetched and the site is built twice): give the calling tool a timeout
# of 15 minutes or more. Only the last line "release.sh: released …" means success; anything else failed and
# deployed nothing new.
set -euo pipefail
cd "$(dirname "$0")/.."
umask 022
step=start
trap 'echo "release.sh: FAILED during \"$step\" (exit $?); nothing was recorded, the live site is unchanged unless the deploy step finished" >&2' ERR

GINGER_SITES_REF=8d0a1fdc281ca753800528002920a80922fae679
GINGER_SITES_REPO=${GINGER_SITES_REPO:-$HOME/Projects/ginger-sites}
TOKEN_FILE=${TOKEN_FILE:-$HOME/Projects/ginger-infra/.secrets/cloudflare-ginger-sites.env}

exec 9>"$HOME/.cache/bowerbird-oss-release.lock"
flock -n 9 || { echo "release.sh: another release is running" >&2; exit 1; }

git fetch -q origin main
[ "$(git rev-parse --abbrev-ref HEAD)" = main ] || { echo "release.sh: check out main first" >&2; exit 1; }
[ -z "$(git status --porcelain)" ] || { echo "release.sh: the checkout is not clean" >&2; exit 1; }
[ "$(git rev-parse HEAD)" = "$(git rev-parse origin/main)" ] || { echo "release.sh: HEAD is not origin/main" >&2; exit 1; }
commit=$(git rev-parse HEAD)

step="check and production build"; echo "== check and production build"
scripts/check.sh   # ends with a strict production build in public/

step="deploy tool"; echo "== deploy tool"
tool=".cache/ginger-sites/$GINGER_SITES_REF"
if [ ! -f "$tool/.installed" ]; then
  rm -rf "$tool"
  mkdir -p "$tool"
  git -C "$GINGER_SITES_REPO" fetch -q origin "$GINGER_SITES_REF" 2>/dev/null || true
  git -C "$GINGER_SITES_REPO" archive "$GINGER_SITES_REF" deploy package.json bun.lock tsconfig.json | tar -x -C "$tool"
  (cd "$tool" && PLAYWRIGHT_SKIP_BROWSER_DOWNLOAD=1 bun install --frozen-lockfile --silent)
  touch "$tool/.installed"
fi

[ -r "$TOKEN_FILE" ] || { echo "release.sh: $TOKEN_FILE is missing" >&2; exit 1; }
# The real account ID stays out of this public repository: take it from the token file into .ci/ (ignored).
mkdir -p .ci
account=$(sed -n 's/^\(export \)\{0,1\}CLOUDFLARE_ACCOUNT_ID=//p' "$TOKEN_FILE" | tr -d '"' | head -1)
[[ "$account" =~ ^[0-9a-f]{32}$ ]] || { echo "release.sh: no CLOUDFLARE_ACCOUNT_ID in $TOKEN_FILE" >&2; exit 1; }
python3 - "$account" <<'PY'
import json, re, sys
config = json.loads(re.sub(r"^\s*//.*$", "", open("ginger-sites.json").read(), flags=re.M))
config["accountId"] = sys.argv[1]
open(".ci/ginger-sites.json", "w").write(json.dumps(config, indent=2) + "\n")
PY

step="deploy"; echo "== deploy"
bun "$tool/deploy/version.ts" --config .ci/ginger-sites.json
bun "$tool/deploy/check-output.ts" --config .ci/ginger-sites.json
(
  set -a
  # shellcheck disable=SC1090
  . "$TOKEN_FILE"
  set +a
  CLOUDFLARE_API_TOKEN=$CF_SITES_DEPLOY_TOKEN CLOUDFLARE_ACCOUNT_ID=$account \
    env -u CF_SITES_DEPLOY_TOKEN -u CF_SITES_OPERATOR_TOKEN -u CF_SITES_REDIRECT_TOKEN \
    bun "$tool/deploy/deploy.ts" --allow-local --config .ci/ginger-sites.json
)

step="live smoke test"; echo "== live smoke test"
if getent hosts oss.bowerbird.si >/dev/null; then
  bun scripts/live-smoke.ts "$tool" "$commit"
  live=checked
else
  echo "oss.bowerbird.si does not resolve yet; skipped the live smoke test"
  live=skipped
fi

python3 - "$commit" "$GINGER_SITES_REF" "$live" <<'PY'
import hashlib, json, pathlib, sys
commit, tool, live = sys.argv[1:]
release = json.loads(pathlib.Path(".ci/release.json").read_text())
manifest = json.loads(pathlib.Path(".build/manifest.json").read_text())
digest = hashlib.sha256()
for p in sorted(pathlib.Path("public").rglob("*")):
    if p.is_file():
        digest.update(p.relative_to("public").as_posix().encode() + b"\0" + p.read_bytes())
record = {
    "commit": commit, "ginger_sites": tool, "deployment": release.get("deploymentId"),
    "outcome": release.get("outcome"), "live_smoke": live, "artifact_sha256": digest.hexdigest(),
    "packages": {p["slug"]: p["ref"] for p in manifest["packages"]}, "finished_at": release.get("finishedAt"),
}
with open(".ci/releases.jsonl", "a") as f:
    f.write(json.dumps(record) + "\n")
print(json.dumps(record, indent=2))
PY
step=done
echo "release.sh: released ${commit:0:12} (deployment $(python3 -c "import json;print(json.load(open('.ci/release.json')).get('deploymentId'))"), live smoke $live)"
