# Hardware validation (OpenMediaVault)

This server has only been run against fixtures built from the OpenMediaVault source (7.7.24 and 8.8.1), never
against a real NAS, so every entry in `src/omv_mcp/assumptions.py` is `simulator-only`. This is the checklist
for confirming them. The steps are ordered so each one depends only on the ones before it. Each step names the
assumptions it confirms (ids and sources in `src/omv_mcp/assumptions.py`).

The numbered steps are written by the last task of v1 (see `docs/plans/v1.md`), once every tool exists. Each task
that adds an assumption adds the step that confirms it, so keep the numbering if you edit this file.

## Before you start

- A NAS running OpenMediaVault 7 or 8 that you can reach over SSH, with a scratch shared folder you can lose.
- A dedicated non-root account on the NAS with key-only SSH, allowed to run `/usr/sbin/omv-rpc` through `sudo -n`
  and nothing else (the README has the exact setup). Say which OMV major you are testing: 7 and 8 are validated
  separately.
- The NAS address and the key file, kept out of anything you paste into an issue.

```sh
git clone https://github.com/SDNick484/mcp-server-omv.git && cd mcp-server-omv
python -m venv .venv && . .venv/bin/activate
pip install -e ".[dev]"
pytest -q          # expect: all passed
```

**Recording a result.** When a step confirms an assumption, set its `status` to `"hardware-verified"` in
`assumptions.py`. When it contradicts one, set `"hardware-contradicted"`, put what you saw in `note`, and keep
the output. Commit both. A misspelled status fails at import.

**Tool calls** use `mcp-server-omv call <tool> key=value ...`. It runs the tool through the same MCP layer the
model uses. `--dry-run` shows what would be sent. `call tools` lists the tools.

---

<!-- Numbered steps go here, one "## N. Title" section per step, in the order they should be run. Each ends with
"Confirms:" and the assumption ids. -->

---

## Which step confirms what

| Assumption | Step | Confidence before | Notes |
| ---------- | ---- | ----------------- | ----- |
