#!/usr/bin/env bash
# Installs the pinned Zola and Pagefind binaries into .tools/bin, verified by SHA-256.
# Idempotent: a binary that already reports the pinned version is kept.
set -euo pipefail
cd "$(dirname "$0")/.."

ZOLA_VERSION=0.23.6
PAGEFIND_VERSION=1.6.0

case "$(uname -s)-$(uname -m)" in
  Linux-x86_64)
    zola_triple=x86_64-unknown-linux-gnu
    zola_sha=8f5132b3522412d04e395e0b25f6d68613ad272a873e54a2b3ebf664873024a4
    pagefind_triple=x86_64-unknown-linux-musl
    pagefind_sha=004d40c9a644c995dadc42b8031196c6f17e7a6dacf9a6c15c63286dd6ead5f2
    ;;
  Linux-aarch64 | Linux-arm64)
    zola_triple=aarch64-unknown-linux-gnu
    zola_sha=266448fffbf7c7004ca399d0e76dd699541771096d8a42aede98cebe2a029d02
    pagefind_triple=aarch64-unknown-linux-musl
    pagefind_sha=ad286f25e3109a2c6c740bb46998f75e1eae93df41f64c4699f0c2bc8db101ce
    ;;
  *)
    echo "tools.sh: no pinned binaries for $(uname -s)-$(uname -m)" >&2
    exit 1
    ;;
esac

bin=.tools/bin
mkdir -p "$bin"

# install <name> <version> <url> <sha256>
install() {
  local name=$1 version=$2 url=$3 sha=$4
  if [ -x "$bin/$name" ] && "$bin/$name" --version 2>/dev/null | grep -q "$version"; then
    return
  fi
  local tmp
  tmp=$(mktemp -d)
  trap 'rm -rf "$tmp"' RETURN
  curl -fsSL --retry 3 -o "$tmp/archive.tar.gz" "$url"
  echo "$sha  $tmp/archive.tar.gz" | sha256sum -c --quiet -
  tar -xzf "$tmp/archive.tar.gz" -C "$tmp" "$name"
  install_path="$bin/$name"
  mv "$tmp/$name" "$install_path"
  chmod 755 "$install_path"
  echo "installed $name $version"
}

install zola "$ZOLA_VERSION" \
  "https://github.com/getzola/zola/releases/download/v$ZOLA_VERSION/zola-v$ZOLA_VERSION-$zola_triple.tar.gz" \
  "$zola_sha"
install pagefind "$PAGEFIND_VERSION" \
  "https://github.com/Pagefind/pagefind/releases/download/v$PAGEFIND_VERSION/pagefind-v$PAGEFIND_VERSION-$pagefind_triple.tar.gz" \
  "$pagefind_sha"
