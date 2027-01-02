# CLAUDE.md

## What this is

`mcp-server-omv`: an MCP server for OpenMediaVault 7 and 8. It runs `omv-rpc` on the NAS over SSH (the system
`ssh`, no SSH library). Sibling of `mcp-server-harmony`, `-sofabaton`, `-onkyo`, `-shieldtv`, `-webos`,
`-batocera`, `-pixelcade`, and `-misterfpga`. The design and the task list are `docs/plans/v1.md`; sections 1 to
7 apply to every change.

## The gate

Run it before every commit, through the repo's virtualenv. CI runs the same checks.

```sh
pytest && ruff check . && ruff format --check . && mypy && python scripts/sync_shared.py --check
```

A skipped test because a tool is missing is not a pass. Never skip, xfail, or loosen a test.

## Layout

The per-file map is [docs/code-map.md](docs/code-map.md): one bullet per file or area, with what it holds and the
design notes that belong to it. Open it when you need to find where something lives, and read a file's bullet before
you change that file. Two bullets stay here because they are rules:

- **Shared with the siblings; the source of truth is mcp-server-shared. Do not edit these.**
  `src/omv_mcp/remote.py`, `logsafe.py`, `tasks.py`, `ratelimit.py`, `registry.py`, `lookup.py`, `tools.py`,
  `feedback.py`; `tests/test_remote.py`, `test_authorization.py`, `test_logsafe.py`, `test_tasks.py`,
  `test_ratelimit.py`, `test_registry.py`, `test_lookup.py`, `test_feedback.py`, `test_tool_annotations.py`;
  `scripts/sync_shared.py`; `deploy/alpine/commit.sh`; `shared.lock`. To change one, change it in
  mcp-server-shared, then run `python scripts/sync_shared.py --update` here and commit the files together with
  `shared.lock`. `--check` (CI's `shared-drift` job) fails on any difference from the locked commit, and a weekly
  scheduled run also fails once mcp-server-shared `main` has moved past it
- `deploy/app.toml`, `deploy/release/`: continuous deployment through ha-deploy's release mode (its
  `docs/contract.md` is the format). `build.sh` builds one release unprivileged into `$HADEPLOY_OUT`
  (a `--copies` venv and `run.sh`); `rehearse.sh` (the CI `release` job) runs a real adopt, deploy, and
  rollback, and checks the SSH key in the state directory comes through unchanged. The init script uses
  `/opt/mcp-server-omv/current` when it exists. A release is built in one place and run from another, so
  nothing in the service path may start the server through `venv/bin/mcp-server-omv`: use
  `python -m omv_mcp` (`run.sh` does)

## What changes together with a tool

A tool is not done until all of these are in the same PR:

1. its module under `src/omv_mcp/toolsets/`
2. one import line in `src/omv_mcp/server.py`
3. one line in `TOOL_NAMES` (`tests/test_tools.py`)
4. one row in the README `## Tools` table and one in the tier table
5. a `CHANGELOG.md` `[Unreleased]` bullet
6. any new assumption: the `Assumption(...)` in `assumptions.py`, a row in the README verification table, and a
   step in `HARDWARE_VALIDATION.md` (with a row in its "Which step confirms what" table)
7. a line in `docs/code-map.md`
8. a line in `src/omv_mcp/catalog.py` for each OMV method it calls that is not there yet (`tests/test_catalog.py`)

## One entry per line

Lists that several tasks add to are written one entry per line, so parallel branches add a line each and do not
conflict: the imports in `server.py`, `TOOL_NAMES`, `ASSUMPTIONS`, `SETTINGS_ENV`, the README tables, and the
fixture index. Add your line. Do not reflow, sort, or reorder anyone else's.

## Rules for changes

- **Every OMV call goes through the policy** (`policy.py`, from the runner task on). Nothing else may call the
  runner. A method the policy has never heard of is a write; unknown is never a read.
- **`omv_rpc` is narrower than the tools.** It reads only core services in `RPC_READS` and writes only to
  `RPC_WRITES`; never widen either to a plugin service. Results are redacted for every caller, which is defense
  in depth, not a reason to allow a read that returns secrets: deny that read instead.
- **Writes are off by default** (`OMV_ALLOW_WRITES=0`). Write tools are always listed and refuse with one sentence
  naming the switch. Write tools stage changes and never apply them.
- Every tool: name `omv_<verb>_<noun>`, a `title`, explicit `ToolAnnotations` from the shared `tools.py` presets
  (`open_world_hint` false), `@tier(...)` directly under `@mcp.tool`, arguments as `Annotated[T, Field(...)]`, a
  `TypedDict` result, and a docstring written for the model: its first line says what the tool returns, then one
  sentence starting "Use it when" gives two or three phrasings a person would use and names the better tool for a
  nearby request; the SMB tools say "Samba" too. `tests/test_tools.py` enforces it.
- Raise `OmvError` (a `ToolError`) for anything the model or person can act on, in one sentence.
- **Don't invent OMV behavior.** Anything not confirmed on a real NAS is an `Assumption` (id `O-...`), cited as
  `# ASSUMPTION <id>` where code depends on it, listed in the README verification table, and tied to a
  `HARDWARE_VALIDATION.md` step. `tests/test_assumptions.py` enforces it. "Verified in the OMV source" is not
  "verified on hardware".
- Log to **stderr only**, through `logsafe`. Stdout is the MCP stdio transport.
- Tests use `anyio` and an in-process `mcp.Client(server.mcp)`. They never contact a real NAS or any network host.
- Do not copy code from other OpenMediaVault projects.
- Init is OpenRC, never systemd. Use `vim` in any instruction.

## This repository is public

No real name, host, address, account, or employer anywhere: not in code, comments, tests, fixtures, docs,
commit messages, branch names, issues, or pull requests. Use `nas.example.com`, `192.0.2.0/24`,
`user@example.com`, and `mcp.example.com`. Household and network details stay in git-ignored config or runtime
config outside the repo. Before committing, grep the staged diff for anything that looks real.

## Writing

Prose in docs, pull requests, and issues uses the Oxford comma and no en dashes or em dashes. Commits are
authored as `Nick Andrade <SDNick484@users.noreply.github.com>`.

## Status

Every v1 tool exists (see `TOOL_NAMES`), with the SSH runner, the call policy, the Alpine service, and the release
workflow. Hardware run 1 (2026-12-01 and 2026-12-02, one OMV NAS in a virtual machine, OMV 8.2.7 then 8.8.1, all 11
steps of HARDWARE_VALIDATION.md) is recorded there and in `assumptions.py`: 11 assumptions `hardware-verified`, 0
`hardware-contradicted`, and 31 still `simulator-only` (a note on each says which part was seen). Trust a claim only as
far as its status says. Since the run, #36 is fixed (errors are code 0, so `client.is_not_found` decides "not found"
from OMV's message), #37 (`dirtyModules` is an object while changes are pending, read by `client.dirty_modules`), and
#39 (SMB is named `samba`; `services.ALIASES` maps `smb`), and #40 (five catalog lines OMV does not register are
removed; `O-CATALOG` is back to `simulator-only`, partly seen), and #38 (`NFS.setShare` needs a non-empty
`extraoptions`: `omv_create_nfs_share` sends its subtree choice there, the one value `policy.EXTRAOPTIONS` allows;
`O-NFS-SET` is back to `simulator-only`), none yet re-run on a NAS. The run found no md plugin,
SMART, labelled filesystem, or second NFS export to test, and OMV 7 was not seen. The hand-built fixtures still differ from
a real NAS in the ways `tests/fixtures/README.md` lists (recorded for storage and shares in `omv8-recorded/`, #42).

## Releases

The version lives only in `src/omv_mcp/__init__.py`. Bump it and add a CHANGELOG.md section for every release.
`.github/workflows/release.yml` runs on a `v*` tag and refuses one that does not match `__version__` or has no
`## [<version>]` CHANGELOG section. The steps, including the one-time PyPI setup, are in CONTRIBUTING.md.

## Commands

```sh
pip install -e ".[dev]" && pytest && ruff check . && ruff format --check . && mypy
mcp-server-omv serve [--http] [--dry-run]
mcp-server-omv call tools | call <tool> key=value
python scripts/sync_shared.py --check [--latest]   # shared files vs mcp-server-shared
python scripts/sync_shared.py --update             # take mcp-server-shared main
```
