# Changelog

## [Unreleased]

### Added

- The repository scaffold: package `omv_mcp` (version `0.1.0.dev0`), the console script `mcp-server-omv` with `serve` (stdio, or `--http` on port 8719 at `/omv/mcp`), `call`, and `--version`, and the one tool so far, `omv_get_status` (`read`), which reports whether a NAS is configured, whether writes and dry run are on, and configuration problems, without contacting the NAS. Settings come from `OMV_*` environment variables or `config.json` (`config.py`); writes are off by default and a bad value is a reported problem, never a crash.
- Each tool area gets its own module under `src/omv_mcp/toolsets/`, registered by one import line in `server.py`, so tool work can run in parallel. The assumption registry (`assumptions.py`), `HARDWARE_VALIDATION.md`, and the README tables start empty.
- The Alpine service: `deploy/alpine/` (`install.sh`, the OpenRC script `mcp-server-omv.initd`, `run.sh`, `env.example`, `smoke-test.sh`) installs the server on port 8719 at `/omv/mcp` as user `mcp-omv`, with settings in `/etc/mcp-server-omv/env` and the SSH key and `known_hosts` in `/var/lib/mcp-server-omv`. Re-running it upgrades the code and never overwrites the settings, the key, `known_hosts`, or state. CI's `alpine` job proves a clean install, an upgrade, `/healthz`, and one MCP call over HTTP on `python:3.12-alpine`; `tests/test_deploy.py` checks the files are OpenRC and the template holds placeholders only.
- `OMV_SSH_KNOWN_HOSTS`: the `known_hosts` file for the SSH client. The service sets it to a file in its state directory; the SSH runner passes it as `-o UserKnownHostsFile=`.
- `.github/workflows/release.yml`: on a `v*` tag, checks the tag against `__version__` and for a CHANGELOG section, builds, runs the stdio smoke test against the wheel, publishes to PyPI by trusted publishing (no token), and creates the GitHub release.
- Shared modules, tests, `scripts/sync_shared.py`, and `deploy/alpine/commit.sh` synced from mcp-server-shared ab70864 (`shared.lock`). CI: `test` on Python 3.11 to 3.14, `wheel-smoke` on Linux, macOS, and Windows, and `shared-drift`.
