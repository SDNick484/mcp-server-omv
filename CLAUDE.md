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

One bullet per file or area, so a task adds its own line and touches no other.

- `src/omv_mcp/__init__.py`: the version, and the only place it lives (`pyproject.toml` reads it)
- `src/omv_mcp/app.py`: the `MCPServer` instance `mcp`, its lifespan (loads `Settings`; nothing talks to the NAS
  at startup), `get_settings()`, and `get_client()` (one `OmvClient` per run; `make_runner` is what tests swap).
  Tool modules import `mcp` from here, never from `server.py`. The `instructions=` string is what the model reads
  first; `tests/test_instructions.py` holds it to the README's four points, real tool names only, and 120 words
- `src/omv_mcp/server.py`: imports `mcp` from `app`, then one `import omv_mcp.toolsets.<area>` line per tool module,
  then `trim_tools(mcp)`. Exports a module-level `mcp` (the shared authorization test imports it). A plain
  `import` and not `from .tools import <area>`, because ruff's isort merges the `from` form into one line
- `src/omv_mcp/toolsets/__init__.py`: empty. The package is `toolsets` because the synced `tools.py` owns the name
  `omv_mcp.tools`
- `src/omv_mcp/toolsets/status.py`: `omv_get_status`: the configuration, then the NAS's version, health, and capabilities;
  it always answers, with `error` saying what failed when the NAS cannot be reached; `tests/test_status.py`
- `src/omv_mcp/toolsets/storage.py`: `omv_list_disks`, `omv_get_disk_health`, `omv_list_filesystems`, and `omv_list_raid_arrays`; every field is read defensively (assumptions `O-DISK-FIELDS`, `O-SMART-FIELDS`, `O-FS-FIELDS`, `O-MD-PLUGIN`), serials are masked unless asked, and a device is sent to `Smart.*` only when it is in the disk list; `omv_list_disks` sends `Smart.getList` `nocheck: "standby"` (as does the `Smart` probe in `client.py`) so sleeping disks stay asleep and show `power_mode`, unless `wake_sleeping` (assumption `O-SMART-NOCHECK`); `tests/test_storage.py`
- `src/omv_mcp/config.py`: `Settings` from `OMV_*` environment variables and `config.json`; `SETTINGS_ENV` maps
  each variable to its field; a bad value becomes a sentence in `Settings.problems`, never an exception
- `src/omv_mcp/errors.py`: `OmvError(ToolError)`, what a tool raises for anything the model or person can act on,
  and its subclasses `OmvDenied` (policy), `OmvTransportError` (SSH, sudo, timeout), and `OmvRpcError` (`code`)
- `src/omv_mcp/runner.py`: `SshRunner`, the only code that starts `ssh`; builds the one `omv-rpc` command line,
  maps every failure to an error (`Failure`), and accepts only a `policy.Permit`
- `src/omv_mcp/policy.py`: `check()` decides every call and is the only maker of a `Permit`; `DENY` and `GRANTS`
  are data, one entry per line; `Origin` says which part of the server is calling (`RPC` for `omv_rpc`).
  `RPC_READS` and `RPC_WRITES` (one per line) are the only services `omv_rpc` may read and write; the curated
  origins are not limited by them, so a tool reading a new core service adds it to `RPC_READS` (a test checks).
  `EXTRAOPTIONS` (one per line) is the only exception to refusing a non-empty `extraoptions`: an exact origin,
  method, and value set (today `omv_create_nfs_share`'s `subtree_check` or `no_subtree_check`); never add one for
  `Origin.RPC`, and the README's "NFS share options" says why each value opens nothing. Rule 8 screens `Origin.RPC`
  params (`RPC_PARAMS`, one per line, refusals in group `RPC_PARAMS_REFUSED`) with `validate.py`'s checks; the one
  that needs the NAS (an existing shared folder is never moved) is in `toolsets/rpc.py`
- `src/omv_mcp/client.py`: `OmvClient.call(service, method, params, origin=...)`: the policy, then the runner. What
  tool modules use from it, instead of writing their own: `await client.capabilities()` (cached, detected from
  `System.getInformation`, `Plugin.enumeratePlugins`, and probes; `omv_major`, `plugins`, `services`, `supported`;
  read again after an SSH failure), `await client.has_service("MdMgmt")` (one of `OPTIONAL_SERVICES`: MdMgmt, SMB,
  NFS, Rsyncd, Smart, Apt), and `await client.list_all(service, method, params)` (pages a `{start, limit}` list RPC
  and returns the `data` rows). `client.reachable` is what `/healthz` reads. Every result `call` returns has
  passed through `redact()` (secret-looking keys become `"[redacted]"`, empty values stay empty; `O-SECRET-KEYS`).
  `is_not_found(exc)` says whether an `OmvRpcError` means the called service or method does not exist (from OMV's
  message, since OMV 8 sends code 0 for every error; `O-404-MISSING`); never compare `exc.code` with 404.
  `dirty_modules(info["dirtyModules"])` gives the pending module names from a list or from OMV 8's object of name
  to description (`O-INFO-FIELDS`); every reader of `dirtyModules` uses it
- `src/omv_mcp/validate.py`: value checks shared by the curated write tools and policy rule 8 (`omv_rpc` params):
  `relative_path`, `nfs_client`, `nfs_options` and `NFS_OPTIONS`, `smb_hosts`, `control_text`, and `NEW_UUID`. Each
  raises `OmvError` naming the field it was given. A check both sides need goes here, never a copy in either
- `src/omv_mcp/sizes.py`: byte sizes for results, shared by storage and shares: `size(value)` gives
  `{"bytes", "human"}` (`"1.8 TiB"`) or None, `to_bytes()` reads what OMV sent (int, float, or digit string)
- `src/omv_mcp/doctor.py`: `check` and `doctor` (layer by layer), and `doctor --dump DIR`, which records the calls in
  `DUMP_CALLS` as scrubbed fixture files (`Scrubber`: addresses, serials, WWNs, keys, e-mail addresses; one entry
  per line, add yours when a task needs a fixture from a real NAS). `tests/test_doctor.py`
- `src/omv_mcp/assumptions.py`: `ASSUMPTIONS`, one `Assumption(...)` per entry; the record and the queries are
  the shared `registry.py`
- `src/omv_mcp/cli.py`: `serve` (stdio, or `--http` through `remote.add_http_arguments(default_port=8710,
  default_path="/omv/mcp")`), `call`, `check`, `doctor`, `--version`; `check_health` is `/healthz` (a bare bool, answered before the
  Access check; false only while the NAS is known to be unreachable; its `System.noop` probe is single-flight and runs at most once
  per `HEALTH_PROBE_INTERVAL`, measured on `_monotonic`, which tests swap)
- **Shared with the siblings; the source of truth is mcp-server-shared. Do not edit these.**
  `src/omv_mcp/remote.py`, `logsafe.py`, `tasks.py`, `ratelimit.py`, `registry.py`, `lookup.py`, `tools.py`,
  `feedback.py`; `tests/test_remote.py`, `test_authorization.py`, `test_logsafe.py`, `test_tasks.py`,
  `test_ratelimit.py`, `test_registry.py`, `test_lookup.py`, `test_feedback.py`, `test_tool_annotations.py`;
  `scripts/sync_shared.py`; `deploy/alpine/commit.sh`; `shared.lock`. To change one, change it in
  mcp-server-shared, then run `python scripts/sync_shared.py --update` here and commit the files together with
  `shared.lock`. `--check` (CI's `shared-drift` job) fails on any difference from the locked commit, and a weekly
  scheduled run also fails once mcp-server-shared `main` has moved past it
- `deploy/alpine/`: the OpenRC service (`install.sh`, `mcp-server-omv.initd`, `run.sh`, `env.example`, and
  `smoke-test.sh`, which CI's `alpine` job runs in `python:3.12-alpine`). User `mcp-omv`, port 8710, settings in
  `/etc/mcp-server-omv/env`, the SSH key and `known_hosts` in `/var/lib/mcp-server-omv`; an upgrade never
  overwrites any of them. `commit.sh` there is synced (see below)
- `deploy/app.toml`, `deploy/release/`: continuous deployment through ha-deploy's release mode (its
  `docs/contract.md` is the format). `build.sh` builds one release unprivileged into `$HADEPLOY_OUT`
  (a `--copies` venv and `run.sh`); `rehearse.sh` (the CI `release` job) runs a real adopt, deploy, and
  rollback, and checks the SSH key in the state directory comes through unchanged. The init script uses
  `/opt/mcp-server-omv/current` when it exists. A release is built in one place and run from another, so
  nothing in the service path may start the server through `venv/bin/mcp-server-omv`: use
  `python -m omv_mcp` (`run.sh` does)
- `.github/workflows/release.yml`: PyPI trusted publishing on a `v*` tag, after the tag, `__version__`, and
  CHANGELOG agree. See Releases
- `scripts/smoke_stdio.py`: launches an installed server over stdio and checks the first exchange (CI's
  `wheel-smoke` job runs it against the built wheel)
- `tests/`: `conftest.py` (an autouse fixture that clears `OMV_*` and gives each test its own config directory;
  `FakeRunner` and its `fake_runner` fixture, documented in its docstring), `test_tools.py` (`TOOL_NAMES`),
  `test_config.py` (also checks the README settings table against `config.py`), `test_cli.py`, `test_stdio.py`,
  `test_assumptions.py`, `test_deploy.py` (the service files are OpenRC, the env template holds placeholders only,
  `release.yml` triggers only on a `v*` tag), `test_redaction.py` (the redactor every result passes through),
  and `test_instructions.py` (the server instructions, and the README's tool table, tier table, account setup,
  dash characters, and addresses). Async tests use anyio's plugin, not pytest-asyncio
- `tests/fixtures/`: `omv7/` and `omv8/`, `<Service>.<method>.json` and `.error.json`, each with `_source`; its
  `README.md` has the format and the index, one row per file. The NAS in them is `nas`: a system disk, two data disks,
  one external NVMe drive, SMB and NFS, and the md plugin on `omv7/` only, so both paths are tested. Extend these
  files rather than adding a second NAS
- `tests/test_runner.py` (with `tests/stub_ssh.py`, the portable stand-in for `ssh`) and `tests/test_policy.py`
- `src/omv_mcp/toolsets/services.py`: `omv_list_services` (`Services.getStatus`; one named service adds its settings, only
  the keys in that service's allow-list `SETTINGS`, never the raw object; `SETTINGS` is keyed by the NAS's own name,
  folded to lower case, so SMB is `samba`, and `ALIASES` maps another name such as `smb` to it) and `omv_list_updates`
  (`Apt.enumerateUpgraded`; read only, the hint points at `omv_start_job` kind `refresh_updates`). `tests/test_services.py`
- `src/omv_mcp/toolsets/shares.py`: `omv_list_shared_folders` and `omv_list_shares` (SMB and NFS; an absent or disabled
  service is stated, never an error), and the reusable lookups `find_shared_folder` / `require_shared_folder` (by name)
  and `find_filesystem` (by label or device file, from `ShareMgmt.getCandidates`). NAS text stays in data fields.
  `tests/test_shares.py`
- `src/omv_mcp/toolsets/plugins.py`: `omv_list_plugins` (`Plugin.enumeratePlugins`, read only; every field from an allow-list, `installed_only`; install, remove, and upload stay in the deny list; assumption `O-PLUGIN-FIELDS`). `tests/test_plugins.py`
- `src/omv_mcp/jobs.py`: background jobs: the job table (`get_table()`, one per client, so a restart starts empty)
  and one follower task per job (`spawn_task`) polling `Exec.getOutput` only, never `Exec.isRunning`. Other tools use
  `run_job(kind_label, service, method, params, origin=..., target=...)` (the starting call uses `origin`, the
  follower always `Origin.JOBS`) and `await job.wait(timeout)`. Job output goes only in `lines`, never `detail`.
  `app.py`'s lifespan stops the followers with `stop_background_tasks` on shutdown
- `src/omv_mcp/toolsets/jobs.py`: `omv_start_job` (`refresh_updates`, or `smart_test` from an existing SMART schedule;
  dry run covers both), `omv_get_job`, `omv_stop_job`; `tests/test_jobs.py` tests both modules
- `src/omv_mcp/toolsets/changes.py`: `omv_get_pending_changes` (from `System.getInformation`, never `Config.isDirty`),
  `omv_apply_changes` (`costly`; its arguments are what is pending, so the prompt shows it, and it refuses on a mismatch; `Config.applyChangesBg` through `jobs.run_job` with `Origin.CHANGES`, waits `APPLY_WAIT`),
  and `omv_revert_changes`; the journal of staged lines (`record_staged`, one per client) and the helpers the write
  tools use (`stage_check`, `read_pending`, `StageResult`). The create tools are at the end of `toolsets/shares.py`
  (`SMB_DEFAULTS` is the README's SMB defaults table). `tests/test_shares_write.py` (its `StagingNas` fake keeps the
  dirty modules) and `tests/test_changes.py`
- `src/omv_mcp/toolsets/smart.py`: `omv_create_smart_schedule` (`Smart.setScheduledTest`, staged through `shares._stage`; disabled by default at the
  fixed time `SCHEDULE_TIME`; the disk comes from storage's `_find_disk` and must have SMART data; refuses a duplicate disk and type; assumptions
  `O-SMART-SCHEDULE-SET` and `O-SMART-SCHEDULE-RUN`); `tests/test_smart_schedule.py` (its `SmartNas` fake keeps the schedule list and dirty modules)
- `src/omv_mcp/toolsets/rpc.py`: `omv_rpc` (always `Origin.RPC`; tier from the arguments; OMV's answer under `result`,
  a 64 KB cap on reads; each accepted write goes to `changes.record_staged`) and `omv_list_methods`; `src/omv_mcp/catalog.py`: the method catalog per OMV major, one
  method per line in `_DATA` (`8` or `7` for one major only; `memory` marks a line the source does not confirm, none today). It is every `registerMethod` of the core services, `MdMgmt`, and `EnvVars` at 7.7.24 and 8.9.5, and the policy sorts each line (a new refusal is a `DENY` entry and a test). A
  task whose tool calls a method not listed there adds its line; `tests/test_rpc.py` and `tests/test_catalog.py`
  (which scans `src/omv_mcp/` and the fixtures for the methods tools call)
- `src/omv_mcp/toolsets/accounts.py`: `omv_list_users` (`UserMgmt.getUserList`, primary group names from
  `enumerateAllGroups`) and `omv_list_groups` (`getGroupList`), read only, always `Origin.ACCOUNTS`, the only origin
  granted `UserMgmt` reads (the deny list refuses them to every other, `omv_rpc` included); each row is an allow-list:
  `ssh_keys` is a count, and keys, e-mail addresses, and password fields never leave. `tests/test_accounts.py`
- `src/omv_mcp/toolsets/rsync.py`: `omv_list_rsync_jobs` (`Rsync.getList` with `Origin.RSYNC`, the only origin granted it;
  allow-listed fields only, remote `user@host` masked unless `show_remote`, never a password or `extraoptions` text) and
  `omv_run_rsync_job` (`costly`; one existing job by uuid or comment, `Rsync.execute` through `jobs.run_job` with
  `Origin.RSYNC`, waits `RUN_WAIT`); list and run only, never create, change, or delete. `tests/test_rsync.py`
- `src/omv_mcp/toolsets/updates.py`: `omv_install_updates` (`costly`; `Apt.upgrade` for every package or `Apt.install`
  for names `Apt.enumerateUpgraded` lists, through `jobs.run_job` with `Origin.UPDATES`, the only origin granted them;
  waits `INSTALL_WAIT`). It registers `toolsets/jobs.py`'s `FINISHERS` (`omv_get_job` adds `reboot_required` and the
  engine-restart caveat once the job has ended) and `NO_STOP` (`omv_stop_job` refuses it). `tests/test_updates.py`

## What changes together with a tool

A tool is not done until all of these are in the same PR:

1. its module under `src/omv_mcp/toolsets/`
2. one import line in `src/omv_mcp/server.py`
3. one line in `TOOL_NAMES` (`tests/test_tools.py`)
4. one row in the README `## Tools` table and one in the tier table
5. a `CHANGELOG.md` `[Unreleased]` bullet
6. any new assumption: the `Assumption(...)` in `assumptions.py`, a row in the README verification table, and a
   step in `HARDWARE_VALIDATION.md` (with a row in its "Which step confirms what" table)
7. a line in this file's Layout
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
a real NAS in the ways `tests/fixtures/README.md` lists (#42).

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
