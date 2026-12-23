# Contributing

The most useful contribution right now is a **hardware report**: run
[HARDWARE_VALIDATION.md](HARDWARE_VALIDATION.md) (or just try the tools) on your NAS and
[tell us what happened](https://github.com/SDNick484/mcp-server-omv/issues/new?template=hardware_report.yml).
What this server knows about how OpenMediaVault answers `omv-rpc` was read in its source, and only part of it has been
confirmed on a real NAS (the README's verification table says which).

## Working on the code

```sh
git clone https://github.com/SDNick484/mcp-server-omv.git && cd mcp-server-omv
python -m venv .venv && . .venv/bin/activate
pip install -e ".[dev]"
pytest && ruff check . && ruff format --check . && mypy && python scripts/sync_shared.py --check
```

The rules the code follows (every call goes through the policy, writes are off by default, every unconfirmed
OMV detail recorded as an assumption, and the lists that stay one entry per line) are in [CLAUDE.md](CLAUDE.md).
`remote.py`, `logsafe.py`, `tasks.py`, `ratelimit.py`, `registry.py`, `lookup.py`, `tools.py`, `feedback.py` and
their tests are shared with sibling servers and come from
[mcp-server-shared](https://github.com/SDNick484/mcp-server-shared); change them there.

The `audit` job in `.github/workflows/ci.yml` scans the runtime dependencies (`pip install .`, in a fresh venv) for
known vulnerabilities with `pip-audit` and fails on any advisory. To run the same check locally, install the
package and the audit tool in separate venvs and point `pip-audit` at the first one:

```sh
python -m venv ~/.venvs/omv-runtime && ~/.venvs/omv-runtime/bin/pip install .
python -m venv ~/.venvs/omv-audit && ~/.venvs/omv-audit/bin/pip install ".[dev]"
~/.venvs/omv-audit/bin/pip-audit --path "$(~/.venvs/omv-runtime/bin/python -c 'import sysconfig; print(sysconfig.get_paths()["purelib"])')"
```

Nothing is ignored today. An `--ignore-vuln` entry needs the advisory id and a reason in the workflow, next to the
command that uses it. The job runs on the weekly schedule too, so a new advisory fails on a Monday even when
nothing changed here.

This repository is public. Do not put a real host, address, account, or person in code, tests, docs, commit
messages, or issues: use `nas.example.com`, `192.0.2.0/24`, and `user@example.com`.

## Releasing

The version lives only in `src/omv_mcp/__init__.py`. Pushing a tag like `v0.1.0` runs
`.github/workflows/release.yml`, which publishes to PyPI and creates a GitHub release. No PyPI token is stored
anywhere: PyPI's trusted publishing trusts the workflow instead.

One-time setup, by the repository owner:

1. On pypi.org, add a pending publisher for the project `mcp-server-omv` (Account settings, Publishing): owner
   `SDNick484`, repository `mcp-server-omv`, workflow `release.yml`, environment `pypi`.
2. On GitHub, create an environment named `pypi` (Settings, Environments). Require a reviewer if you want a
   manual gate before each upload.

For each release:

1. Set `__version__` in `src/omv_mcp/__init__.py` (for example `0.1.0`) and rename the CHANGELOG `[Unreleased]`
   heading to `## [0.1.0] - <date>`, with a fresh empty `[Unreleased]` above it. Merge that through a PR.
2. Tag the merge commit and push the tag: `git tag v0.1.0 && git push origin v0.1.0`.

The workflow stops before publishing if the tag does not equal `v` plus `__version__`, if CHANGELOG.md has no
section for that version, if `twine check --strict` fails, or if the built wheel does not install and answer an MCP
client over stdio with the right version. The GitHub release notes are that CHANGELOG section.

## The Alpine service

`deploy/alpine/install.sh` installs the server as an OpenRC service (see the header of that file for the layout);
`deploy/alpine/smoke-test.sh` is what CI runs, and you can run it too:

```sh
docker run --rm -v "$PWD:/src" -w /src python:3.12-alpine sh deploy/alpine/smoke-test.sh
```
