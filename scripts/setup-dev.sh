#!/usr/bin/env bash
# Set up a macOS or Linux dev environment. Safe to run again.
# Installs only the pinned Blood (into ~/.blood) and the worker's Python
# environment. Missing system packages are listed with a hint, not installed.
set -euo pipefail

root="$(cd "$(dirname "$0")/.." && pwd)"
blood_ver="$(sed -nE 's/^[[:space:]]*toolchain:[[:space:]]*"([^"]+)".*/\1/p' "$root/workspace.blood")"
[ -n "$blood_ver" ] || { echo "no toolchain pin in workspace.blood" >&2; exit 1; }

missing=0
need() { # name, hint
  echo "MISSING  $1"
  echo "         $2"
  missing=1
}
ok() { echo "ok       $1"; }

case "$(uname -s)-$(uname -m)" in
  Darwin-arm64) host=macos-arm64 ;;
  Linux-x86_64) host=linux-x86_64 ;;
  Linux-aarch64 | Linux-arm64) host=linux-arm64 ;;
  Darwin-x86_64)
    echo "Intel macOS is not supported: Blood has no build for it, and the worker needs a PyTorch that does not exist for it." >&2
    exit 1
    ;;
  *) echo "unsupported platform $(uname -sm); on Windows use scripts/setup-dev.ps1" >&2; exit 1 ;;
esac

if [ "$(uname -s)" = Darwin ]; then
  clang_min=16
  clang_hint="xcode-select --install"
  luajit_hint="brew install luajit"
  ffmpeg_hint="brew install ffmpeg"
else
  clang_min=19
  clang_hint="sudo apt install clang-19   (or your distribution's Clang 19+)"
  luajit_hint="sudo apt install luajit"
  ffmpeg_hint="sudo apt install ffmpeg"
fi

# Blood: use whatever already provides the pinned version, else install it.
toolchain="$HOME/.blood/toolchains/v$blood_ver"
has_pin() {
  [ -x "$1" ] || return 1
  case "$(BLOOD_TOOLCHAIN=local "$1" --version 2>/dev/null)" in "blood $blood_ver "*) return 0 ;; *) return 1 ;; esac
}
blood=""
for candidate in "$(command -v blood || true)" "$HOME/.blood/bin/blood" "$toolchain/blood"; do
  if [ -n "$candidate" ] && has_pin "$candidate"; then blood="$candidate"; break; fi
done
if [ -z "$blood" ]; then
  echo "Installing Blood $blood_ver into $toolchain"
  [ ! -e "$toolchain" ] || { echo "$toolchain exists but does not run; remove it and retry" >&2; exit 1; }
  archive="blood-$blood_ver-$host.tar.gz"
  base="https://github.com/anomalyco/blood/releases/download/v$blood_ver"
  mkdir -p "$HOME/.blood/toolchains"
  tmp="$(mktemp -d "$HOME/.blood/toolchains/.tmp.XXXXXX")"
  trap 'chmod -R u+w "$tmp" 2>/dev/null || true; rm -rf "$tmp"' EXIT
  curl -fsSL "$base/$archive" -o "$tmp/$archive"
  curl -fsSL "$base/SHA256SUMS.txt" -o "$tmp/SHA256SUMS.txt"
  (
    cd "$tmp"
    grep "  $archive\$" SHA256SUMS.txt > archive.sha256
    if command -v sha256sum >/dev/null; then sha256sum -c archive.sha256
    else shasum -a 256 -c archive.sha256; fi
  )
  mkdir "$tmp/install"
  tar -xzf "$tmp/$archive" -C "$tmp/install"
  mv "$tmp/install" "$toolchain"
  blood="$toolchain/blood"
  has_pin "$blood" || { echo "installed Blood does not report $blood_ver" >&2; exit 1; }
fi
ok "blood $blood_ver ($blood)"

clang_bin=""
for c in "${BLOOD_CC:-}" clang clang-23 clang-22 clang-21 clang-20 clang-19; do
  if [ -z "$c" ] || ! command -v "$c" >/dev/null; then continue; fi
  v="$("$c" --version | sed -nE 's/.*clang version ([0-9]+).*/\1/p' | head -n1)"
  if [ -n "$v" ] && [ "$v" -ge "$clang_min" ]; then clang_bin="$c"; break; fi
done
if [ -n "$clang_bin" ]; then ok "clang ($clang_bin)"; else need "clang $clang_min+" "$clang_hint"; fi

if command -v luajit >/dev/null; then ok luajit; else need luajit "$luajit_hint"; fi
if command -v ffmpeg >/dev/null && command -v ffprobe >/dev/null; then ok "ffmpeg, ffprobe"; else need "ffmpeg and ffprobe" "$ffmpeg_hint"; fi

accel=cpu
if [ "$(uname -s)" = Linux ] && command -v nvidia-smi >/dev/null && nvidia-smi -L >/dev/null 2>&1; then accel=cu130; fi
if command -v uv >/dev/null; then
  ok uv
  echo "Syncing the worker environment (--extra $accel)"
  (cd "$root/worker" && uv sync --frozen --extra "$accel")
else
  need uv "curl -LsSf https://astral.sh/uv/install.sh | sh"
fi

echo "Fetching Blood packages"
(cd "$root" && "$blood" pkg fetch)

if [ "$missing" = 1 ]; then
  echo
  echo "Install the missing tools above, then run this script again."
  exit 1
fi

blood_dir="$(dirname "$blood")"
cat <<NEXT

Ready. Next, from $root:
  export PATH="$blood_dir:\$PATH"
  export BLOOD_CC="$clang_bin"
  blood check && blood test
  blood build app.main -o dist/autonobg
  (cd worker && uv run --no-sync pytest -m "not slow")
  luajit resolve/tests/mock_resolve_test.lua
NEXT
