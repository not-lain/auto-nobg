#!/usr/bin/env bash
# Package a built autonobg into dist/autonobg-<ver>-<os>-<arch>.(tar.gz|zip).
# Build first: blood build app.main --release -o dist/autonobg
set -euo pipefail

usage() {
  echo "usage: scripts/package.sh [--version X.Y.Z] [--binary PATH] [--with-tools]" >&2
}
die() {
  echo "package.sh: $*" >&2
  exit 1
}

root="$(cd "$(dirname "$0")/.." && pwd)"
version=""
binary=""
with_tools=0
while [ $# -gt 0 ]; do
  case "$1" in
    --version) version="${2:?--version needs a value}"; shift 2 ;;
    --binary) binary="${2:?--binary needs a value}"; shift 2 ;;
    --with-tools) with_tools=1; shift ;;
    -h | --help) usage; exit 0 ;;
    *) usage; exit 2 ;;
  esac
done

exe=""
case "$(uname -s)" in
  Linux) os=linux ;;
  Darwin) os=macos ;;
  MINGW* | MSYS* | CYGWIN*) os=windows; exe=.exe ;;
  *) die "unsupported OS $(uname -s)" ;;
esac
case "$(uname -m)" in
  x86_64 | amd64) arch=x86_64 ;;
  arm64 | aarch64) arch=arm64 ;;
  *) die "unsupported architecture $(uname -m)" ;;
esac

[ -n "$version" ] || version="$(sed -nE 's/^[[:space:]]*version:[[:space:]]*"([^"]+)".*/\1/p' "$root/app/package.blood" | head -n1)"
[ -n "$version" ] || die "no version in app/package.blood; pass --version"
[ -n "$binary" ] || binary="$root/dist/autonobg$exe"

[ -f "$binary" ] || die "missing binary $binary (run: blood build app.main --release -o dist/autonobg)"
for f in models.json README.md LICENSE worker/pyproject.toml worker/uv.lock resolve/AutoNobg.bundled.lua docs/protocol.md docs/bridge.md; do
  [ -f "$root/$f" ] || die "missing $f"
done
[ -d "$root/worker/src" ] || die "missing worker/src"

name="autonobg-$version-$os-$arch"
mkdir -p "$root/dist"
stage="$(mktemp -d "$root/dist/.stage.XXXXXX")"
trap 'rm -rf "$stage"' EXIT
pkg="$stage/$name"
share="$pkg/share/autonobg"
mkdir -p "$pkg/bin" "$share/worker" "$share/resolve" "$share/docs"

cp "$binary" "$pkg/bin/autonobg$exe"
chmod +x "$pkg/bin/autonobg$exe"
cp "$root/models.json" "$share/"
cp "$root/worker/pyproject.toml" "$root/worker/uv.lock" "$share/worker/"
for f in "$root"/worker/README*; do
  [ -f "$f" ] && cp "$f" "$share/worker/"
done
cp -R "$root/worker/src" "$share/worker/src"
find "$share/worker/src" -type d -name __pycache__ -prune -exec rm -rf {} +
cp "$root/resolve/AutoNobg.bundled.lua" "$share/resolve/"
cp "$root/docs/protocol.md" "$root/docs/bridge.md" "$share/docs/"
cp "$root/README.md" "$root/LICENSE" "$pkg/"

if [ "$with_tools" = 1 ]; then
  # Needs self-contained (static) builds. Package manager shims and dynamically
  # linked builds do not survive being copied; check the licence of your ffmpeg build.
  for tool in uv ffmpeg ffprobe; do
    src="$(command -v "$tool$exe" || command -v "$tool")" || die "--with-tools: $tool not on PATH"
    cp -L "$src" "$pkg/bin/$tool$exe"
    flag=-version
    [ "$tool" = uv ] && flag=--version
    "$pkg/bin/$tool$exe" "$flag" >/dev/null 2>&1 || die "--with-tools: the copy of $src does not run on its own"
  done
fi

if [ "$os" = windows ]; then
  out="$root/dist/$name.zip"
  rm -f "$out"
  # Windows' own tar (bsdtar) writes zip files; Git Bash's GNU tar cannot.
  (cd "$stage" && "$(cygpath "$SYSTEMROOT")/System32/tar.exe" -a -cf "../$name.zip" "$name")
else
  out="$root/dist/$name.tar.gz"
  tar -czf "$out" -C "$stage" "$name"
fi
echo "$out"
