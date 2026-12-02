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

## 1. First contact over SSH

By hand first, with the exact remote command the server builds, so a failure here is about the NAS account and
not about this server. Use your key file and the account you created; `nas.example.com` stands for your NAS (add
`-p <port>` if SSH is not on 22, and set `OMV_SSH_PORT` to match below).

```sh
ssh -o BatchMode=yes -i ~/.ssh/omv-mcp omv-mcp@nas.example.com -- \
  "sudo -n /usr/sbin/omv-rpc -u admin System noop '{}'"; echo "exit $?"
```

Expected: `null` on stdout, then `exit 0`. Nothing else on stdout or stderr.

```sh
ssh -o BatchMode=yes -i ~/.ssh/omv-mcp omv-mcp@nas.example.com -- \
  "sudo -n /usr/sbin/omv-rpc -u admin NoSuchService getAnything '{}'" 2> rpc-error.txt; echo "exit $?"
cat rpc-error.txt
```

Expected: nothing on stdout, `exit 1`, and `rpc-error.txt` holds one JSON object,
`{"response":null,"error":{"code":<n>,"message":"...","trace":"..."}}`. Note the code and the message.

```sh
ssh -o BatchMode=yes -i ~/.ssh/omv-mcp omv-mcp@nas.example.com -- "sudo -n /bin/true"; echo "exit $?"
```

Expected: `exit 1` and a line starting `sudo: ` (for example `sudo: a password is required`), not a password
prompt. This is also the check that the sudoers entry allows `omv-rpc` and nothing else.

Then through the server's own runner and policy (there is no NAS tool yet that calls it):

```sh
OMV_HOST=nas.example.com OMV_SSH_KEY=~/.ssh/omv-mcp python -c '
import asyncio
from omv_mcp.client import OmvClient
from omv_mcp.config import load_settings
c = OmvClient(load_settings())
print(asyncio.run(c.call("System", "noop")))
try:
    asyncio.run(c.call("NoSuchService", "getAnything"))
except Exception as e:
    print(type(e).__name__, e)
'
```

Expected: `None`, then `OmvRpcError OMV refused NoSuchService.getAnything (error <n>): <message>`, with no trace.

If the first command prints something other than `null`, or prints the result on stderr, **O-RPC-CLI is
contradicted**: keep the output. If the error is not that JSON shape, or is not on stderr, **O-RPC-ERROR is
contradicted**. If `sudo -n` prompts, hangs, or fails for `omv-rpc` itself, check the sudoers entry with
`sudo visudo -cf /etc/sudoers.d/<file>` first; if it is right and `sudo -n` still fails (`requiretty`, for
example), **O-SUDO is contradicted**. Look `rpc-error.txt` over before pasting it into an issue: the trace
names files on the NAS.

Confirms: **O-RPC-CLI**, **O-RPC-ERROR**, **O-SUDO**.

---

## Which step confirms what

| Assumption | Step | Confidence before | Notes |
| ---------- | ---- | ----------------- | ----- |
| `O-RPC-CLI` | 1 | medium | exit codes and which stream carries what |
| `O-RPC-ERROR` | 1 | medium | the error JSON shape on stderr |
| `O-SUDO` | 1 | medium | `sudo -n` with the absolute path, no TTY |
