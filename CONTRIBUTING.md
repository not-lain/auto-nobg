# Contributing to auto-nobg

Thank you for considering contributing to auto-nobg. Contributions are welcome from everyone.

## Layout

| Folder | Contents |
|---|---|
| `core/`, `app/`, `gui/`, `mcpsrv/`, `tools/` | The Blood app, window, MCP server, libraries and build tools |
| `tests/e2e/` | Tests that drive the built binary |
| `worker/` | The Python worker, managed by uv |
| `resolve/` | The Lua script that runs inside DaVinci Resolve |
| `site/` | The docs site generator and its content |
| `docs/` | The contracts between the parts |
| `scripts/` | Dev setup and packaging |

## Dev setup

```bash
./scripts/setup-dev.sh      # macOS, Linux
.\scripts\setup-dev.ps1     # Windows
```

It is safe to run again. It installs the pinned Blood into `~/.blood` unless it finds that version already, runs `uv sync` in `worker/` (with `cu130` when `nvidia-smi` finds a GPU, else `cpu`), and lists missing system tools. Intel Macs are not supported.

On Windows, `blood` and `clang` are often not on `PATH`. In Git Bash:

```bash
export PATH="$HOME/.blood/bin:$PATH:/c/Program Files/LLVM/bin"
```

Windows x64 is the only platform tried on real hardware. CI builds on Linux x64 and macOS Apple Silicon, and the release workflow also builds Linux arm64. Reports from those machines are welcome.

A source build finds `models.json`, `worker/` and `resolve/` when the executable is inside the checkout. For a build anywhere else, set `AUTONOBG_RESOURCE_DIR` to the checkout.

## Tests

Run these from the repository root.

### Blood

```bash
blood pkg fetch
blood check
blood test
blood build app.main -o dist/autonobg
```

### Worker

```bash
cd worker
uv sync --extra cpu --frozen      # or --extra cu130
uv run --no-sync ruff check
uv run --no-sync ruff format --check
uv run --no-sync pyright
uv run --no-sync pytest -m "not slow"
```

Tests marked `slow` download real model weights.

### Lua

```bash
for f in resolve/*.lua resolve/modules/*.lua; do luajit -bl "$f" > /dev/null || echo "FAIL $f"; done
luajit resolve/tests/mock_resolve_test.lua
```

### End to end

`tests/e2e/` drives the built binary, the real worker, ffmpeg, and a mock Resolve. CI does not run this suite. Build `dist/autonobg` first (or set `AUTONOBG_BIN`). A test with a missing prerequisite is skipped with the reason, so read the skip list.

```bash
blood build app.main -o dist/autonobg
uv run --project tests/e2e pytest tests/e2e -m "not slow"
uv run --project tests/e2e pytest tests/e2e -m slow      # real FeyNobg
```

The slow test skips unless the weights are cached or `AUTONOBG_E2E_DOWNLOAD=1` is set (885 MB). The GUI driver needs Windows, and clicking moves the real mouse.

CI runs a shorter check: it processes a one second test clip with the `fake` model (no download) and checks the outputs with `ffprobe`. See the `e2e` job in [.github/workflows/ci.yml](.github/workflows/ci.yml). The `fake` model is only accepted with `AUTONOBG_ALLOW_FAKE=1`.

### Verify a change

A passing unit test does not show that a feature works. [.claude/skills/verify/SKILL.md](.claude/skills/verify/SKILL.md) describes how to drive the CLI, the window, the MCP server, and the Resolve script, and how to check the output files. Its driver keeps the data folder inside `tests/e2e/.cache`:

```bash
uv run --project tests/e2e python .claude/skills/verify/scripts/verify.py doctor
```

Never run `install-watcher`, `uninstall-watcher`, or `install-resolve-script` without `--no-watcher` as a test. They change your real login items. Use `install-watcher --dry-run`.

The mock Resolve does not prove the real sandbox or timeline API. [scripts/resolve_live/README.md](scripts/resolve_live/README.md) drives a real Resolve in a throwaway project.

## The Lua bundle

Resolve's sandbox has no `require`, so `resolve/AutoNobg.bundled.lua` carries every module. It is committed. After you edit `resolve/AutoNobg.lua` or `resolve/modules/`, regenerate it:

```bash
blood run tools.bundle_lua.main             # write the bundle
blood run tools.bundle_lua.main -- --check  # fail if it is stale (CI)
```

Don't edit the bundle by hand.

## Changing a protocol

[docs/protocol.md](docs/protocol.md) (app and worker) and [docs/bridge.md](docs/bridge.md) (app and Resolve) are the contracts. **Edit the doc first**, then change both sides in the same pull request.

## Blood version

The toolchain is pinned in `workspace.blood` (`toolchain: "0.0.28"`). Blood is pre-release and breaks between versions, so don't use another one.

To upgrade:

1. Preview the source migrations: `blood rewrite --to X.Y.Z`.
2. Apply them: `blood rewrite --to X.Y.Z --apply`. This also updates the pin. It runs on macOS and Linux.
3. Run `blood pkg update`, so `package.lock` matches the new release.
4. Set `BLOOD_VERSION` in `.github/workflows/ci.yml`, `release.yml` and `pages.yml`.
5. Run the Blood tests and the end to end check.

## Docs site

The site is generated into `site/dist/`. To preview it:

```bash
blood run site.main
python -m http.server -d site/dist
```

Then open <http://localhost:8000>. Pages are registered in `site/pages.blood`, their text is in `site/content/`, and images are in `site/static/img/`. The build fails on a broken local link or image. Test the generator with `blood check site/` and `blood test site/`. A push to `main` publishes it with [pages.yml](.github/workflows/pages.yml). The repository needs Settings > Pages > Source set to "GitHub Actions".

## Packaging

```bash
blood build app.main --release -o dist/autonobg
./scripts/package.sh                 # Windows: .\scripts\package.ps1
```

The archive lands in `dist/` with `bin/`, `share/autonobg/`, `README.md` and `LICENSE`. `--with-tools` (`-WithTools`) also copies `uv`, `ffmpeg` and `ffprobe` into `bin/`. It needs self-contained builds of those tools.

The "Release build" workflow runs this per platform. The archives are not signed.

## Pull requests

1. Branch from `main`.
2. Keep commit messages short.
3. Run the tests for what you changed.
4. Describe what changes for the user.
