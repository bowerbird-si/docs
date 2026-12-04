#!/usr/bin/env bash
# Every check a pull request needs, run locally until GitHub Actions runs on the bowerbird-si organisation:
# unit tests, the publish-gate test, script syntax, and strict production and preview builds.
set -euo pipefail
cd "$(dirname "$0")/.."
scripts/tools.sh
python3 -m unittest discover -s tests
tests/publish_gate.sh
for f in static/js/*.js; do node --check "$f"; done
bash -n scripts/*.sh tests/*.sh
python3 -m py_compile scripts/sync.py scripts/postbuild.py scripts/names.py scripts/facts.py
scripts/build.sh
echo "✓ all checks passed"
