# Changelog

## [Unreleased]

### Added

- The repository scaffold: package `omv_mcp` (version `0.1.0.dev0`), the console script `mcp-server-omv` with `serve` (stdio, or `--http` on port 8719 at `/omv/mcp`), `call`, and `--version`, and the one tool so far, `omv_get_status` (`read`), which reports whether a NAS is configured, whether writes and dry run are on, and configuration problems, without contacting the NAS. Settings come from `OMV_*` environment variables or `config.json` (`config.py`); writes are off by default and a bad value is a reported problem, never a crash.
- Each tool area gets its own module under `src/omv_mcp/toolsets/`, registered by one import line in `server.py`, so tool work can run in parallel. The assumption registry (`assumptions.py`), `HARDWARE_VALIDATION.md`, and the README tables start empty.
- Shared modules, tests, `scripts/sync_shared.py`, and `deploy/alpine/commit.sh` synced from mcp-server-shared ab70864 (`shared.lock`). CI: `test` on Python 3.11 to 3.14, `wheel-smoke` on Linux, macOS, and Windows, and `shared-drift`.
