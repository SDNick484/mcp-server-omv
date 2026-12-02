# Contributing

The most useful contribution right now is a **hardware report**: run
[HARDWARE_VALIDATION.md](HARDWARE_VALIDATION.md) (or just try the tools) on your NAS and
[tell us what happened](https://github.com/SDNick484/mcp-server-omv/issues/new?template=hardware_report.yml).
Everything this server knows about how OpenMediaVault answers `omv-rpc` was read in its source; nothing has been
confirmed on a real NAS yet.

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

This repository is public. Do not put a real host, address, account, or person in code, tests, docs, commit
messages, or issues: use `nas.example.com`, `192.0.2.0/24`, and `user@example.com`.

## Releasing

Not set up yet. The release workflow (PyPI trusted publishing on a `v*` tag) and its one-time PyPI steps arrive
with the Alpine service task, and this section is filled in then. The version lives only in
`src/omv_mcp/__init__.py`.
