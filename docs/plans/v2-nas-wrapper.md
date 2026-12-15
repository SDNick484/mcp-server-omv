# mcp-server-omv v2: a NAS-side allow-list wrapper for `omv-rpc`

The design for [#18](https://github.com/SDNick484/mcp-server-omv/issues/18), written so the owner can decide
whether to build it. Nothing here is built yet. If the owner says yes, section 6 becomes prompt issues, one task
per PR, in the style of `docs/plans/v1.md` section 8, and sections 1 to 7 of `docs/plans/v1.md` still apply to
every one of them.

This repository is public. Nothing in it names a real person, host, address, or account. Use
`nas.example.com`, `192.0.2.0/24`, `user@example.com`, and `mcp.example.com`.

**The problem in one paragraph.** v1 installs nothing on the NAS. Its account is a non-root user whose sudoers
entry allows `/usr/sbin/omv-rpc` with any arguments, and `omv-rpc` run as root can schedule commands
(`Cron.set`, `Cron.execute`), write any configuration object (`Config.set`), and manage users and keys. So the
account is root on the NAS for anyone who can log in as it. The only thing that narrows what this server does is
the call policy in `src/omv_mcp/policy.py`, and that policy runs in the same process that holds the SSH key.
Whoever takes the key, or runs `ssh` on the machine that holds it, is not bound by the policy. The README says so
under "The honest limit of the NAS account".

**The proposal in one paragraph.** Install one small root-owned program on the NAS, `/usr/local/sbin/omv-mcp-rpc`,
make it the only command the account may run through sudo, and have it refuse every call that is not on an
allow-list before it runs `omv-rpc`. The allow-list is generated from `policy.py` and `catalog.py` in this
repository, so the NAS enforces a fixed, reviewable copy of what the server would allow, and a stolen key gets
that and nothing more. The server checks at first contact that the NAS has the list it expects.

Facts about OMV, Debian, or sudo that this design relies on and that no real NAS has confirmed are marked
**(unverified)** where they appear. Section 6 turns each into an `Assumption` and a `HARDWARE_VALIDATION.md`
check. "Read in the OMV source" is not "seen on a NAS".

## 1. Threat model

What is protected: root on the NAS, the data on its filesystems, and its configuration. The NAS is usually the
most valuable machine on a home network, and the machine running this server is usually a small, always-on
container that may also serve MCP over HTTP.

### What the wrapper defends against

| Threat | Today (v1) | With the wrapper |
|---|---|---|
| **A stolen key.** The private key is copied off the server host (a backup, a misplaced file, a shared volume). | Root on the NAS: `ssh omv-mcp@nas sudo -n /usr/sbin/omv-rpc -u admin Cron set ...`. | Only calls on the allow-list, with the parameter checks of section 2. With the NAS's writes switch off, reads only. |
| **A compromised server host.** Code execution in the MCP server, its dependencies, or the container. | The same as a stolen key, and the attacker can also edit `policy.py` in place. | The same as a stolen key. Editing the server's policy gains nothing, because the NAS no longer trusts it. |
| **A policy bug.** A gap in the deny list, a method name the read rule misjudges, a case variant, a new OMV method, or a model steered by injected text into an `omv_rpc` call the policy should have refused. | Reaches the NAS as root. | Must also be on the NAS's list and pass its checks. The list is exact names, not prefix rules, so the two checks fail in different ways. |

The second row matters most in practice. The remote endpoint (README "Remote access behind Cloudflare Access")
puts a network-facing HTTP server in the same process as the key. Its authentication is good, but a bug in it, or
in any dependency, is today a route to root on the NAS.

A policy bug can reach the generated list, since the list is made from the policy. Three things keep that from
being silent: the list is built over the fixed method catalog, so a name the policy would allow but the catalog
lacks never reaches it; the list is a checked-in file, so every new line shows up in a pull request diff; and a
test refuses any list entry that the deny list names, compared ignoring case.

### What it does not defend against

- **A root shell already on the NAS**, or any other administrative path: the OMV web interface's `admin`
  password, another SSH user, a member of the `sudo` group, physical access. Root can replace the wrapper.
- **An allowed method misused within its own parameters.** With writes on, the list includes `SMB.setShare`,
  `NFS.setShare`, `ShareMgmt.set`, `ShareMgmt.setPrivileges`, and `Config.applyChangesBg`. A stolen key can then
  share any shared folder to anyone, as a guest, read and write, and apply it. That is data exposure, not root,
  but it is real. With the NAS's writes switch off (section 2), none of these are reachable.
- **Reads that reveal the inventory.** Disk models and serials (the server masks serials, the wrapper does not
  see output), host name, OMV version, share names, and, through `Network` reads, addresses. The reads known to
  return secrets stay off the list (section 2), but the wrapper does not redact output.
- **Interference with OMV's own jobs.** `Exec.stop` with any `/tmp/bgstatus...` filename stops any OMV background
  job whose name is guessed, including one started from the web interface. `Apt.update` costs bandwidth.
- **Load and denial of service.** The wrapper does not rate-limit; `sshd` and the per-call cost of `omv-rpc` are
  the only brakes.
- **Bugs inside OMV's handling of an allowed call**, such as a parameter OMV passes unsafely to a shell. The
  wrapper's generic string checks (section 2) narrow this, but cannot rule it out.
- **An unprivileged shell as the NAS account.** The README's `authorized_keys` line has `restrict` but no forced
  command, so a stolen key can still run any command as `omv-mcp` without sudo: read world-readable files, try a
  local privilege escalation, use the NAS as a stepping stone. The sudoers wrapper does not change that. The
  forced command in section 5 and Task W6 does.
- **A misconfigured account.** If the account is still in the `openmediavault-engined` group (the README's
  "Without sudo" setup), it can talk to OMV's engine socket directly and the wrapper is moot (unverified: that
  the socket admits root and that group only). The same holds if any sudoers line other than the wrapper's still
  names the account. The install steps remove both, and the handshake reports them (section 4).

## 2. What it enforces

The wrapper decides each call from the call alone: service, method, and params. It does not know which part of
the server is asking, whether the server's writes switch is on, or what the NAS's disk list says. Anything that
needs that context stays in the server.

### The allow-list

One entry per allowed `(service, method)`, matched exactly, case included. Anything not on it is refused, and an
unknown method is refused, never guessed at. Each entry carries two things:

- **`needs_writes`**: refused while the NAS's own writes switch is off. True for every write, false for reads and
  for the three calls the job tools make with the server's writes off (`Apt.update`, `Exec.getOutput`,
  `Exec.stop`).
- **A parameter rule name**, or none: one of the rules below, applied after the generic checks.

At the time of writing (main at `ed1f5a3`), the catalog has 194 methods. `omv_rpc` may reach 62 of them (50
reads, 12 writes), and the curated tools call 27 pairs that the catalog scan finds plus the `Smart` reads
`omv_get_disk_health` names at run time. The union is 68 entries. The six the curated tools add over `omv_rpc` are
`Apt.update`, `Config.applyChangesBg`, `Config.revertChanges`, `Exec.getOutput`, `Exec.stop`, and
`MdMgmt.enumerateDevices`.

### Generic checks, on every call

- The argv is exactly `-u admin <service> <method> <params>`: five words, `-u admin` fixed. Any other flag or
  user is refused, so the account cannot pick another OMV context.
- Service and method match `^[A-Za-z][A-Za-z0-9]{0,63}$`, as `runner.NAME` does.
- `params` is ASCII, at most 64 KiB (`runner.MAX_PARAMS`), and parses as a JSON object with no `NaN` or
  `Infinity`, no duplicate keys at any depth (so PHP and Python cannot read the same text two ways), and nesting
  no deeper than 32 (`policy._MAX_DEPTH`).
- **No control characters in any string value**, at any depth: nothing below U+0020 and no U+007F. OMV writes many
  values into configuration files line by line; a newline in a share comment or an NFS client is the classic way
  to add a line of one's own. No curated tool sends one today (Task W2 tests this against every call the test
  suite records).
- **`extraoptions`**: a non-empty `extraoptions` value anywhere in the params is refused, as policy rule 4 does,
  except an exact `(service, method, value)` from `policy.EXTRAOPTIONS` at the top level, with no other non-empty
  `extraoptions` elsewhere. Today that is `NFS.setShare` with `subtree_check` or `no_subtree_check`. The wrapper
  drops the origin part of that entry, since it cannot see it; the README's "NFS share options" says why neither
  value opens anything, whoever sends it.

### Parameter rules, per method

| Rule | Methods | What it checks |
|---|---|---|
| `bg_filename` | `Exec.getOutput`, `Exec.stop` | `filename` matches `^/tmp/bgstatus[A-Za-z0-9]+$` (`policy.BG_FILENAME`); `pos`, when present, is a non-negative integer; no other keys |
| `devicefile` | `Smart.getInformation`, `Smart.getAttributes`, `Smart.getSelfTestLogs` | `devicefile` starts with `/dev/`, uses only letters, digits, and `._:/-`, and has no `..` component. Hardware run 1 saw `DiskMgmt.enumerateDevices` report `/dev/disk/by-id/...` paths (#42), which `omv_get_disk_health` passes on, so the pattern allows them |
| `exact_params` | `Config.applyChangesBg`, `Config.revertChanges` | the params equal one fixed value: `{"modules":[],"force":false}` and `{}`. `Config.revertChanges` takes an optional `filename` to restore a configuration from (docs/plans/v1.md section 3, read in the source; unverified on a NAS). A stolen key with a shell could write a file and restore it, and a configuration can carry a cron job, so the filename must never pass |
| `relative_path` | `ShareMgmt.set` | `reldirpath` is not absolute, has no `..` component, and no empty component; the same rule `omv_create_shared_folder` applies, now also for `omv_rpc` and a stolen key |

**Done in the server since this was written (2026-12-15 security scan, F2, F4, and F6).** For `omv_rpc` only, the
server's policy now applies the generic control-character check above (rule 8, reads and writes) and the
`relative_path` rule to `ShareMgmt.set`, plus checks this plan leaves to the server: an NFS client of one host or
network and `options` from `omv_create_nfs_share`'s vocabulary, SMB host lists of hosts and networks only, and no
moving an existing shared folder. The checks are `src/omv_mcp/validate.py`, shared with the curated tools, so the
wrapper's list generator can reuse them. None of this binds a stolen key: that part of the wrapper is still to do.

### What stays only in the server's policy

- **Origins and grants.** Which part of the server may call `Exec`, `Config.applyChangesBg`, and
  `Config.revertChanges`. The wrapper allows them to anyone who passes the parameter rules.
- **The server's writes switch, dry run, and the tiers.** The NAS has its own writes switch instead (below); the
  two are independent and both must be on for a write to happen.
- **The split between the curated tools and `omv_rpc`.** `RPC_READS` and `RPC_WRITES` narrow `omv_rpc` within the
  server. The wrapper sees only the union.
- **Checks that need the NAS's state or the tool's arguments**: a device file must be in the disk list, a shared
  folder must exist, an NFS client must be one host or network, an SMB share must not already exist, and the
  rest of the curated tools' validation.
- **Redaction** of results, the 64 KB cap on `omv_rpc` reads, and everything about how output reaches the model.

### The NAS's writes switch

A root-owned file, `/etc/omv-mcp-rpc.conf`, with one setting: `writes=0` or `writes=1`. A missing file means
`writes=0`. With `writes=0` the wrapper refuses every entry with `needs_writes`, so a NAS whose owner never turns
writes on in the server can also refuse them on the NAS, where a stolen key cannot change it. The wrapper refuses
to run at all (exit 78, below) if the file exists and is not owned by root or is writable by group or others.

### How the list is produced, so it cannot drift

The list is not written by hand. A generator in this repository computes it:

1. Every catalog method (`catalog.METHODS`) that `policy.check(service, method, params, writes_enabled=True,
   origin=Origin.RPC)` allows. Every `omv_rpc` call is then on the list, as long as the method is in the catalog.
2. Every call in a new table, `policy.TOOL_CALLS` (Task W1): one `(origin, service, method)` per line, naming each
   call a curated tool, a job, a change tool, a capability probe, or `doctor` makes. Today `Origin.TOOL` may make
   any write the deny list does not name (the policy allows `EmailNotification.set` or `System.setTimeSettings`
   from a curated tool, though none calls them), which is far wider than what the code does. Task W1 makes
   `policy.check` refuse a curated-origin call not in `TOOL_CALLS`, so the list from step 2 is exactly what the
   policy allows and not a guess.
3. `needs_writes` is false where the call is a read, or a grant with `needs_writes=False`, and true otherwise.
   The parameter rule comes from a small table next to `TOOL_CALLS` and from `BG_FILENAME` and `EXTRAOPTIONS`.

The generator writes the list into the wrapper's own source, between `BEGIN GENERATED` and `END GENERATED`
marker lines, with a version stamp: the server's `__version__`, a plus sign, and the first 12 hex digits of the
SHA-256 of the list's canonical JSON (for example `0.2.0+3f9c0a1b7d2e`). One file holds both code and list, so
there is one thing to copy, check, and protect on the NAS.

`tests/test_nas_wrapper.py` keeps the two from drifting, with no change to the gate:

- regenerating in memory gives exactly the checked-in file (the same idea as `sync_shared.py --check`);
- for every catalog method and every origin, if `policy.check` allows the call with representative params, the
  wrapper's `decide()` allows it too (the NAS is never stricter than the server, or a tool would break), and if
  `decide()` allows it, some origin's `policy.check` does (the NAS is never wider);
- no list entry is named by `policy.DENY`, compared ignoring case;
- every call the whole test suite sends through `FakeRunner` passes `decide()`, through a session fixture in
  `tests/conftest.py`, so a curated tool's real params (not representative ones) are checked against the
  parameter rules.

One behavior changes for `omv_rpc` with the wrapper: a read of a method that is not in the catalog, which the
server's policy allows today on an `RPC_READS` service, is refused on the NAS. Section 7 asks whether the server
should refuse it too, so both modes behave the same.

## 3. Shape

### Language: the NAS's own Python 3, standard library only

OMV 7 is built on Debian 12 and OMV 8 on Debian 13, and OMV deploys its configuration with SaltStack, which is
Python. So `/usr/bin/python3` is on every OMV NAS (3.11 on Debian 12, 3.13 on Debian 13; unverified on a NAS).
The wrapper uses the standard library only: no package to install on OMV.

- POSIX `sh` loses: it can match a service and method in a `case` statement, but it cannot parse JSON, so none of
  the parameter rules are possible, and `jq` is not something to count on being installed (unverified).
- PHP, OMV's own language, is certainly present, but this repository has no PHP toolchain, so the wrapper could
  not share the test suite, `ruff`, or `mypy`, and the drift tests of section 2 would have to run a second
  language in CI.
- Python lets the wrapper be a module in this package, `src/omv_mcp/nas_wrapper.py`, linted and type-checked with
  the rest, imported by the tests to call `decide()` directly, and also run on its own on the NAS. It must import
  nothing from `omv_mcp`; a test runs it with `python -I -S` from an empty directory to prove that.

The shebang is `#!/usr/bin/python3 -IS`: `-I` ignores `PYTHON*` variables, the user site directory, and the
script's directory on `sys.path`, and `-S` skips `site`. sudo's `env_reset` already clears most of the
environment; this does not depend on it.

### Path, ownership, and modes

| Path | Owner | Mode | What |
|---|---|---|---|
| `/usr/local/sbin/omv-mcp-rpc` | `root:root` | `0755` | the wrapper, list included |
| `/etc/omv-mcp-rpc.conf` | `root:root` | `0644` | `writes=0` or `writes=1` |
| `/etc/sudoers.d/omv-mcp` | `root:root` | `0440` | the one sudoers line, written with `visudo` |

Debian packages never write under `/usr/local`, so an OMV upgrade leaves the wrapper alone. Every directory from
`/` to the wrapper must be owned by root and not writable by group or others, or whoever can write there can
replace it. Debian has at times made `/usr/local` directories group-writable by `staff` (unverified for Debian 12
and 13), so the install steps check the modes and say what to fix, and the wrapper checks its own path at every
run and refuses (exit 78) if any directory or the file itself fails.

### How it calls `omv-rpc`

After the checks, the wrapper replaces itself with `omv-rpc` (`os.execve`, no shell, no child process):

```
/usr/sbin/omv-rpc -u admin <service> <method> <params re-serialized>
```

- The params sent are the parsed value written back out with `json.dumps(..., ensure_ascii=True,
  separators=(",", ":"))`: exactly what was checked, as `policy.Permit.params_json` is.
- `exec` means `omv-rpc`'s exit status, stdout, and stderr reach the runner unchanged, so `runner.classify` keeps
  every mapping it has (O-RPC-CLI, O-RPC-ERROR) for an allowed call.
- The environment is a fixed, minimal one: `PATH=/usr/sbin:/usr/bin:/sbin:/bin` and `LANG=C.UTF-8`, nothing
  inherited. That `omv-rpc` works with only these is unverified and becomes an assumption.
- The wrapper does not read or filter output. Redacting in the wrapper would mean parsing every answer as root and
  holding it in memory; the reads known to return secrets are not on the list, and the server still redacts.
  Section 7 asks this once more.

### The handshake call

The wrapper answers one call itself, without running `omv-rpc`: service `OmvMcpWrapper`, method `getInfo`,
params `{}`. Its answer, on stdout with exit 0, is a JSON object:

```json
{"wrapper": "omv-mcp-rpc", "list": "0.2.0+3f9c0a1b7d2e", "writes": false, "python": "3.11.2",
 "account": {"engined_group": false, "other_sudo_rules": false}}
```

`account` is a best-effort posture check the wrapper can make as root: whether the calling user
(`SUDO_USER`) is in the `openmediavault-engined` group, and whether `sudo -l -U <user>` lists anything other
than the wrapper. Either being true means the wrapper is not the boundary it claims to be. Parsing `sudo -l` output
is fragile (unverified across sudo versions), so a value it cannot decide is `null`, never `false`.

A pseudo-call keeps the runner's single command shape and goes through the policy like any read. Without the
wrapper, the same call reaches OMV, which answers that service `OmvMcpWrapper` does not exist
(`client.is_not_found`, O-404-MISSING), so one call tells the server which mode the NAS is in. The policy refuses
it through `omv_rpc` (it is not in `RPC_READS`), and it is in `TOOL_CALLS` for `doctor` and the status tool.

### How a refusal reaches the runner

| Exit | stderr | Meaning | `runner.py` maps it to |
|---|---|---|---|
| 77 (`EX_NOPERM`) | one JSON line, below | the call is refused | `OmvDenied`, naming the call and the reason |
| 78 (`EX_CONFIG`) | one JSON line, below | the wrapper cannot run safely: a bad path mode, a bad conf file | `OmvTransportError`, saying what to fix on the NAS |
| anything else | from `omv-rpc` | an allowed call, after `exec` | exactly as today |

```json
{"omv_mcp_wrapper": {"refused": "writes-off", "service": "SMB", "method": "setShare", "list": "0.2.0+3f9c0a1b7d2e"}}
```

Reasons: `not-allowed`, `writes-off`, `usage` (argv not in the fixed shape), `params` (the generic checks),
`extraoptions`, `bg-filename`, `devicefile`, `exact-params`, `relative-path`, and, with exit 78, `config`. The
wrapper catches every exception, so a bug in it exits 78 with `"refused": "internal"` and no traceback on stderr.
Neither 77 nor 78 is an exit status `ssh` (255), `sudo` (1), a missing command (127), or `omv-rpc` (0 and 1,
O-RPC-CLI) produces today. Each refusal is also logged to syslog (facility `auth`, level `warning`) with the
calling user, service, method, and reason, so an owner can see what a stolen key tried. sudo already logs every
allowed call with its arguments.

Messages the person sees, for example: "The NAS refused SMB.setShare: writes are off on the NAS
(/etc/omv-mcp-rpc.conf); set writes=1 there to allow it." and "The NAS refused Cron.set: it is not on the NAS's
allow-list (list 0.2.0+3f9c0a1b7d2e)."

## 4. Install and upgrade

### On the NAS, once

As root on the NAS, as for the README's "Set up the NAS account". The examples use `nas.example.com` for the NAS
and `192.0.2.10` for the machine that runs this server.

1. **Get the wrapper that matches the server.** On the machine that runs the server:

   ```sh
   mcp-server-omv nas-wrapper --print > omv-mcp-rpc
   mcp-server-omv nas-wrapper --sha256
   ```

   The wrapper ships inside the server's package, so its list is the one this server version expects. Copy the
   file to the NAS by any route you already use (for example `scp` as a user who may log in, to `/tmp`).

2. **Install it, then check the digest and the directory modes.**

   ```sh
   install -o root -g root -m 0755 /tmp/omv-mcp-rpc /usr/local/sbin/omv-mcp-rpc
   sha256sum /usr/local/sbin/omv-mcp-rpc          # must equal the --sha256 line from step 1
   stat -c '%U:%G %a %n' / /usr /usr/local /usr/local/sbin /usr/local/sbin/omv-mcp-rpc
   ```

   Every line must say `root:root`, and no mode may have the group or other write bit (`2775` on
   `/usr/local/sbin` fails: `chmod 0755 /usr/local/sbin` and `chgrp root` it).

3. **Choose the NAS's writes switch.**

   ```sh
   vim /etc/omv-mcp-rpc.conf      # one line: writes=0   (or writes=1 to allow staged changes)
   chown root:root /etc/omv-mcp-rpc.conf && chmod 0644 /etc/omv-mcp-rpc.conf
   ```

4. **Point sudo at the wrapper and nothing else.**

   ```sh
   EDITOR=vim visudo -f /etc/sudoers.d/omv-mcp
   ```

   Replace the v1 line with:

   ```
   omv-mcp ALL=(root) NOPASSWD: /usr/local/sbin/omv-mcp-rpc
   ```

   then `visudo -cf /etc/sudoers.d/omv-mcp` and `sudo -l -U omv-mcp`, which must list the wrapper and nothing
   else. If the account was set up without sudo, take it out of the engine's group:
   `gpasswd -d omv-mcp openmediavault-engined`.

5. **Check it from the machine that runs the server.** Set `OMV_NAS_WRAPPER=1` (Task W3), then:

   ```sh
   mcp-server-omv doctor
   # OK   wrapper   omv-mcp-rpc list 0.2.0+3f9c0a1b7d2e matches this server; NAS writes off
   ssh -i /path/to/key omv-mcp@nas.example.com -- sudo -n /usr/sbin/omv-rpc -u admin System noop '{}'
   # must fail: sudo: a password is required
   ssh -i /path/to/key omv-mcp@nas.example.com -- sudo -n /usr/local/sbin/omv-mcp-rpc -u admin Cron set '{}'; echo "exit $?"
   # exit 77, and a refused line naming not-allowed
   ```

OpenRC is not involved: the wrapper is not a service. It runs once per call, under sudo, and exits.

### Upgrading

When a server release changes the list, its CHANGELOG section says so in a line of its own ("The NAS wrapper's
list changed: reinstall it"), and the server notices at first contact anyway. Upgrading is steps 1 and 2 again;
the conf file and the sudoers line stay. Installing never touches `/etc/omv-mcp-rpc.conf`, as the Alpine installer
never touches the server's settings. An OMV upgrade, from 7 to 8 included, should leave `/usr/local/sbin` and
`/etc/sudoers.d` alone (unverified: that OMV does not manage `/etc/sudoers.d`); `mcp-server-omv check` after an
OMV upgrade, as the README already asks, shows it.

### The version handshake

The client calls `OmvMcpWrapper.getInfo` once, with the capabilities, and caches it the same way (read again
after an SSH failure). `doctor` gets a new layer, `wrapper`, between `connect` and `version`; `omv_get_status`
gets a `nas_wrapper` field: `{mode, list, expected, matches, writes, account}`.

| What the NAS says | `OMV_NAS_WRAPPER=1` | `OMV_NAS_WRAPPER=0` |
|---|---|---|
| `getInfo` answers, list matches | OK | not reached: the server runs `/usr/sbin/omv-rpc`, which says the service does not exist |
| `getInfo` answers, list differs | WARN in `doctor` and status, with the reinstall command; calls go on | as above |
| `OmvMcpWrapper` not found | not reached: sudo refuses `omv-mcp-rpc`, or says it is not found | WARN: "the NAS account is root-equivalent inside OMV; see the README's NAS wrapper steps" |
| sudo refuses the wrapper, or it is missing | FAIL at `connect`, naming the wrapper path and the sudoers line | not reached |
| `account` shows the engine group or another sudo rule | WARN: the wrapper is not the boundary; says which | not reached |

**A mismatch warns and does not stop the server.** The NAS enforces its own list, so an older or newer list can
never widen what the NAS allows; the worst case is a refusal of a call the newer server needs, and its message
says the list may be out of date. Refusing every call on a mismatch would turn a missed reinstall into an outage
and protect nothing. A server whose `OMV_ALLOW_WRITES=1` meets a NAS with `writes: false` says so in status, so
the person knows which switch to turn.

## 5. Alternatives considered

### OMV's own RPC permission model: loses

OMV's RPC methods check the caller's role, and in the source there are only two that matter, administrator and
user (read in the OMV source from memory; unverified). Every method this server needs, reads included, requires
the administrator role, which is all of OMV at once. `omv-rpc -u <a non-admin user>` would refuse almost
everything, and there is no per-service or per-method grant to configure. Nothing to build on.

### A non-admin user on OMV's web API: loses

The web interface's JSON-RPC endpoint takes the same roles over HTTP with a session login. A non-admin web user has
the same user role as above, so it cannot read disks or stage a share; an admin web user is as powerful as root
through the web interface. It also replaces a key with a password the server must store, and adds the web
interface to the attack surface. No narrower than v1, and weaker in other ways.

### A forced command in `authorized_keys`: wins, as a second layer

`command="..."` in `authorized_keys` makes `sshd` run one program whatever the client asked for, with the
client's request in `SSH_ORIGINAL_COMMAND`. Alone, it would be a boundary for the key (the thief could run only
that program), but a weak one: the program runs as the unprivileged account, the sudoers line behind it would still
allow any `omv-rpc` call, `authorized_keys` lives in that account's home and is owned by it, and OMV may
rewrite the keys of users it manages and drop the option (unverified; the README already warns about OMV
regenerating SSH settings). Nothing on the server side could tell if the option silently vanished.

Together with the sudoers wrapper it closes the gap section 1 names: a stolen key gets no shell as `omv-mcp` at
all. Task W6 adds it: the line becomes
`restrict,from="192.0.2.10",command="/usr/local/sbin/omv-mcp-rpc --ssh" ssh-ed25519 AAAA... mcp-server-omv`,
and in `--ssh` mode, as the unprivileged user, the wrapper splits `SSH_ORIGINAL_COMMAND` with `shlex`, requires
exactly the runner's command line (`sudo -n /usr/local/sbin/omv-mcp-rpc -u admin <service> <method> <params>`),
and runs `sudo -n` on itself with those words. The root half still does every check, so a forced command that
OMV drops leaves the sudoers boundary intact.

### sudoers argument patterns: loses

sudo 1.9.10 and later accept regular expressions in a command's arguments (Debian 12 ships 1.9.13 and Debian 13
1.9.16; unverified on a NAS). One line per method, such as
`omv-mcp ALL=(root) NOPASSWD: /usr/sbin/omv-rpc ^-u admin SMB getShareList \{.*\}$`, would install nothing but a
sudoers file. But a regular expression over JSON cannot check `extraoptions` at depth, duplicate keys, a
filename, or exact params, which section 2 shows are where the real risks are (`Config.revertChanges` with a
`filename` is one line of JSON). About 70 hand-generated sudoers lines are also easy to get subtly wrong, and a
mistake there is hard to test in CI.

### Staying as v1: loses, unless the owner judges the NAS not worth it

v1 costs nothing to keep, and its README is honest about the limit. But the limit is that the security of the NAS
equals the security of the server host, and the remote endpoint makes that host network-facing. The wrapper is
one file, about 300 lines with the list, using what is already on the NAS, and the drift tests keep it from
becoming a second policy to maintain by hand. Staying as v1 wins only if the owner decides the server will never
run over HTTP and the host is as trusted as the NAS.

## 6. Changes this repository would need

Each task is one PR, in order (each depends on the one before, except W6 and W7, which wait for a hardware run).
Every task also adds its `CHANGELOG.md` bullet, its `CLAUDE.md` layout line, and README rows, as v1's tasks do.

### Task W1: curated calls are an explicit list

Files: `policy.py` (`TOOL_CALLS`: one `(origin, service, method)` per line for every call the curated tools,
jobs, change tools, capability probes, `doctor`, and `doctor --dump` make; `check()` refuses a `TOOL`, `JOBS`, or
`CHANGES` call not in it, with a sentence that calls it a server bug), and the tools unchanged.
Tests: `tests/test_policy.py` (a listed call is decided as before; an unlisted curated call is refused; `RPC` is
unaffected); a session fixture in `tests/conftest.py` that fails if any call `FakeRunner` records is not in
`TOOL_CALLS` or allowed for `Origin.RPC`. `tests/test_catalog.py`'s scan keeps finding methods; it also checks
that every pair it finds is in `TOOL_CALLS`. No NAS change and no assumption.

### Task W2: the wrapper and its generator

Files: `src/omv_mcp/nas_wrapper.py` (standalone, standard library only: argv and params checks, the parameter
rules, the conf file and path checks, `getInfo`, exit 77 and 78, syslog, `exec`; the generated list between
markers), `scripts/gen_nas_wrapper.py` (writes the generated region and the version stamp; `--check` for local
use). The wrapper's `main()` takes the exec function and the paths it checks as arguments so tests never run
`omv-rpc` or need root, and its command-line entry passes the real ones.
Tests: `tests/test_nas_wrapper.py`: the drift checks of section 2; `decide()` for each rule with an allowed and a
refused example, including hostile argv (extra words, another `-u`, a newline in a string, duplicate keys, `NaN`,
a 65 KiB params, depth 33); the conf file (missing, `writes=1`, group-writable, not root-owned); `getInfo`; that the
file runs under `python -I -S` from an empty directory and imports nothing from `omv_mcp`; that it parses on
Python 3.11. Assumptions: `O-WRAPPER-PYTHON` (`/usr/bin/python3` is present on OMV 7 and 8, 3.11 or newer),
`O-WRAPPER-ENV` (`omv-rpc` works with only the fixed environment), `O-WRAPPER-PATH` (`/usr/local/sbin` can be made
root-owned and not group-writable, and OMV upgrades leave it and `/etc/sudoers.d` alone).

### Task W3: the runner and settings

Files: `config.py` (`OMV_NAS_WRAPPER`, default `0`; `1` sends `/usr/local/sbin/omv-mcp-rpc` where the runner
sends `/usr/sbin/omv-rpc`; `OMV_SUDO=0` with `OMV_NAS_WRAPPER=1` is a problem in `Settings.problems`, since the
wrapper needs sudo), `runner.py` (the path, exit 77 to `OmvDenied` and 78 to `OmvTransportError` from the JSON
line, a sudo refusal or a missing wrapper to its own `Failure` naming the sudoers line), `client.py` (the
`getInfo` call, cached with the capabilities; `OmvMcpWrapper.getInfo` in `TOOL_CALLS`), `catalog.py` is not
changed (the pseudo-call is not an OMV method; `tests/test_catalog.py` learns to skip it).
Tests: `tests/test_runner.py` against the stub `ssh` (the wrapper path, both exits, the messages), `tests/test_config.py`
(the README settings row). Fixtures: `OmvMcpWrapper.getInfo.json` and `.error.json` (OMV's "not found") in
`omv7/` and `omv8/`. Assumption: `O-WRAPPER-REFUSAL` (exit 77 and 78 and the JSON line reach the server through
`sudo -n` and `ssh` unchanged).

### Task W4: doctor, status, and the CLI

Files: `doctor.py` (the `wrapper` layer and the table in section 4), `toolsets/status.py` (`nas_wrapper` in
`omv_get_status`; no new tool, so no `TOOL_NAMES` line), `cli.py` (`nas-wrapper --print` and `--sha256`),
`pyproject.toml` if the module needs to be marked as package data (it is a module, so it should not).
Tests: `tests/test_doctor.py` and `tests/test_status.py` for each row of the handshake table, `tests/test_cli.py`
(the printed file is the module's source, byte for byte, and the digest matches it).

### Task W5: README and HARDWARE_VALIDATION

Files: `README.md` ("Set up the NAS account" gains the wrapper as a step between the key and the sudoers
line, the sudoers line changes, "Without sudo" says it cannot be combined with the wrapper; "Safety design"
rewrites "The honest limit of the NAS account" to say what is still true with the wrapper and what is not, from
section 1; the settings row; the verification rows), `HARDWARE_VALIDATION.md` (one new step, number assigned by
the queue: install the wrapper; `getInfo` matches; a direct `omv-rpc` through sudo is refused; `Cron.set` exits 77;
a write with `writes=0` exits 77 with `writes-off`; the read-only steps 1 to 6 pass again through the wrapper; the
write flow of step 7 passes again with `writes=1`; a group-writable `/usr/local/sbin` exits 78; plus its rows in
"Which step confirms what" and the steps table), `assumptions.py` (each assumption from W2 and W3 tied to that
step). Roadmap: #18 moves from "later" to built.

### Task W6: the forced command (after a hardware run of W5)

Files: `nas_wrapper.py` (`--ssh` mode as section 5 describes), README (the `authorized_keys` line), one
HARDWARE_VALIDATION step (the forced command runs; `ssh ... true` and `ssh ... id` do nothing but refuse; the
server works unchanged). Tests: `--ssh` with valid, hostile, and malformed `SSH_ORIGINAL_COMMAND` values.
Assumption: `O-AUTHKEYS-COMMAND` (OMV keeps the `command=` option, for a user made with `adduser` and for one
made on OMV's Users page).

### Task W7: the wrapper by default (after W5 and W6 pass on a NAS)

Files: `config.py` (`OMV_NAS_WRAPPER` defaults to `1`), README (the wrapper steps become the setup, the v1
line becomes the documented fallback), `deploy/alpine/install.sh` (prints the wrapper's digest and the reinstall
reminder on upgrade when it changed), CHANGELOG under a new minor version. Tests: the default.

## 7. Open questions for the owner

1. **Build it at all?** Recommendation: yes. It changes the NAS account from root-equivalent to a real limit for
   one root-owned file, and the remote endpoint makes the server host the likeliest way in.
2. **Python on the NAS, or POSIX `sh`, or PHP?** Recommendation: the NAS's `/usr/bin/python3`, standard library
   only. Only Python lets the wrapper check params and share this repository's tests and linters.
3. **Should Task W1 also limit the curated origins in the server's own policy, not just record them?**
   Recommendation: yes. It makes the server no wider than the NAS, turns a missing `TOOL_CALLS` line into a test
   failure instead of a silent gap, and costs one line per new call, in the one-entry-per-line style.
4. **Should `omv_rpc` refuse a method that is not in the catalog, in both modes?** Recommendation: yes, so a call
   behaves the same with and without the wrapper. A catalog line OMV lacks only produces OMV's "not found"
   (O-CATALOG), and a real method the catalog lacks is one `catalog.py` line away.
5. **A writes switch on the NAS, defaulting to off?** Recommendation: yes. It is the only part of this design that
   protects the data from a compromised server host with writes on in the server, and it costs one conf line.
6. **Add the forced command (Task W6)?** Recommendation: yes, after W5's hardware run. Without it a stolen key
   still gets an unprivileged shell on the NAS.
7. **Make the wrapper the default (Task W7), and when?** Recommendation: optional (`OMV_NAS_WRAPPER=0`) for the
   first release that has it, default in the release after a hardware run passes W5 and W6, with `doctor` warning
   in direct mode from the start.
8. **On a list mismatch, warn or refuse?** Recommendation: warn, as section 4 explains. The NAS enforces its own
   list either way.
9. **Should the wrapper redact output too?** Recommendation: no. It would parse every answer as root for little
   gain, since the reads known to return secrets are not on the list and the server redacts anyway.
10. **Review the 12 `omv_rpc` writes the list will carry.** Generating the list showed that `omv_rpc` may call
    `Rsyncd.deleteModule`, `Smart.deleteScheduledTest`, and `ShareMgmt.setPrivileges` (the last changes who may
    read a shared folder) with writes on, because `RPC_WRITES` names whole services. Recommendation: keep
    whole-service `RPC_WRITES` for now, and treat the generated list as the place to review this; narrowing
    `RPC_WRITES` to named methods is a separate issue if the owner wants it.
11. **Paths and names: `/usr/local/sbin/omv-mcp-rpc`, `/etc/omv-mcp-rpc.conf`, `OMV_NAS_WRAPPER`, and the
    pseudo-call `OmvMcpWrapper.getInfo`?** Recommendation: yes, as written; they are easy to find, sit where
    Debian never writes, and the pseudo-call lets one call tell the two modes apart.
