# Hardware validation (OpenMediaVault)

This server was built against fixtures made from the OpenMediaVault source (7.7.24 and 8.8.1) and has been run
against a real NAS once: **run 1**, all eleven steps, on 2026-12-01 and 2026-12-02, on one NAS (a virtual machine,
OMV 8.2.7 for steps 1 to 9 and 8.8.1 after its owner upgraded it). Each assumption's status in
`src/omv_mcp/assumptions.py` says where it stands, and "Which step confirms what" at the end has one line per
assumption with run 1's result. This is the checklist for confirming the rest, and it holds the record of run 1: a
dated **Observed** block under each step. It is written to be run by a person with an agent walking them through it
one step at a time: each step says what to run, what to look for, and what to record. The steps are ordered so each
one depends only on the ones before it, and each names the assumptions it confirms (ids and sources in
`src/omv_mcp/assumptions.py`).

| Steps | What | Changes the NAS? |
| ----- | ---- | ---------------- |
| 1 to 6 | first contact, status, storage, shares, services and updates, the `omv_rpc` reads and the method catalog | no |
| 7 | the write flow on a scratch shared folder: stage, revert, stage, apply, then remove it by hand | **yes**, needs `OMV_ALLOW_WRITES=1` |
| 8 | background jobs: a package index refresh, and a SMART self-test if one is scheduled | the refresh changes no configuration; a self-test runs on the disk |
| 9 | a spot check that the call policy refuses what it should | no |
| 10 and 11 | the Alpine service, then the remote endpoint behind Cloudflare Access | no |
| 12 | the plugin list: `Plugin.enumeratePlugins` fields and `omv_list_plugins` | no |
| 13 | users and groups, read only | no |
| 14 | creating a SMART test schedule with `omv_create_smart_schedule`, then running a test from it | **yes**, needs `OMV_ALLOW_WRITES=1`, and a disk with SMART data; a self-test runs on the disk |
| 15 | installing package updates with `omv_install_updates`: one named package, then the rest | **yes**, upgrades packages as root; needs `OMV_ALLOW_WRITES=1` and a small, ordinary update pending |
| 16 | rsync jobs: list them, and run one local job made for the check | **yes**: the job copies files, and needs `OMV_ALLOW_WRITES=1` |
| 17 | `Smart.getList` with `nocheck`: sleeping disks stay asleep in `omv_list_disks` (OMV 8.9.4 or later, a disk that spins down) | no; `wake_sleeping` and `omv_get_disk_health` spin a disk up, which changes no configuration |

Plan on about two hours of your own time, and more if the NAS has something pending or apt is unhappy (run 1 had
both). OMV 7 and OMV 8 are validated separately, so a run covers one major; a second NAS (or the same one after an
upgrade) is a second run. Run 1 covered OMV 8 only, and nothing on OMV 7. Keep the numbering if you edit this file: `doctor` points at step 1
and `src/omv_mcp/catalog.py` at step 6.

## Before you start

- **A NAS** running OpenMediaVault 7 or 8 that you can reach over SSH, and which major it is. The web interface's
  dashboard shows the version; on the NAS, `dpkg-query -W -f '${Version}\n' openmediavault` prints it (`7.7.24-7` is
  major 7). Write the major down: it goes in every Observed block, and the method catalog in step 6 is per major.
- **A scratch place for step 7**: a filesystem with room for a test folder, and nothing waiting in the web
  interface's "Apply changes" banner. Step 7 makes shared folders named `mcp-test` and `mcp-test2`; nothing else on
  the NAS may use those names. Do not run step 7 on a NAS where you cannot afford an unplanned apply (an apply
  applies everything pending, not only what this server staged).
- **The NAS account**: a dedicated non-root user with key-only SSH, allowed to run `/usr/sbin/omv-rpc` through
  `sudo -n` and nothing else. The README describes it. If you are setting it up now, on the NAS with your own
  administrator login (`vim`, never `nano`):

  ```sh
  # on your machine
  ssh-keygen -t ed25519 -f ~/.ssh/omv-mcp -C omv-mcp -N ''
  # on the NAS
  sudo adduser --disabled-password --gecos '' omv-mcp
  sudo usermod -aG _ssh omv-mcp                                 # OMV's sshd admits only the groups in AllowGroups
  sudo install -d -m 700 -o omv-mcp -g omv-mcp /home/omv-mcp/.ssh
  sudo -u omv-mcp vim /home/omv-mcp/.ssh/authorized_keys        # paste the one line of ~/.ssh/omv-mcp.pub
  sudo chmod 600 /home/omv-mcp/.ssh/authorized_keys
  sudo visudo -f /etc/sudoers.d/omv-mcp                         # one line: omv-mcp ALL=(root) NOPASSWD: /usr/sbin/omv-rpc
  sudo visudo -cf /etc/sudoers.d/omv-mcp                        # expect: parsed OK
  ```

  OMV's sshd settings let only members of the groups in `AllowGroups` log in (`sudo sshd -T | grep -i allowgroups`;
  `root` and `_ssh` on the NAS this was checked on). If yours names another group, use that one and write it down.
  The account stops shell access and anything outside OMV. It does not limit what `omv-rpc` itself can do as root,
  which is why the call policy (step 9) sits in front of it.
- **The settings.** The commands below use `nas.example.com` for your NAS, `~/.ssh/omv-mcp` for the key, and the
  default account `omv-mcp`; add `-p <port>` to the `ssh` lines and set `OMV_SSH_PORT` if SSH is not on 22, and set
  `OMV_SSH_USER` for another account name. Each step exports `OMV_HOST` and `OMV_SSH_KEY` again so it can be run on
  its own. Put the real values in your shell or in `$XDG_CONFIG_HOME/mcp-server-omv/config.json`, never in a file
  you commit.
- **Connect once by hand** so the NAS's host key is known: `ssh -i ~/.ssh/omv-mcp omv-mcp@nas.example.com true`, and
  accept the key. The by-hand commands below use `BatchMode=yes`, which refuses an unknown host. The server itself
  records the key on first use (`StrictHostKeyChecking=accept-new`).
- **Nothing real goes into the repository**: no address, host name, serial number, key, share name, or e-mail
  address in a commit, an issue, or an Observed block. Say "a USB drive" and "the data disk", not its serial.

```sh
git clone https://github.com/SDNick484/mcp-server-omv.git && cd mcp-server-omv
python -m venv .venv && . .venv/bin/activate
pip install -e ".[dev]"
pytest -q          # expect: all passed
```

**Recording a result.** When a step confirms an assumption, set its `status` to `"hardware-verified"` in
`assumptions.py` and put what you saw, the OMV version, and the date in `note`. When it contradicts one, set
`"hardware-contradicted"`, put what you saw in `note`, change the code so it no longer relies on the claim (or, when
that change is a piece of work of its own, file a `Prompt:` issue and put its number in the `note`, as run 1 did), and
keep the output. Set the same status in that assumption's row of the README's verification table in the same commit:
`tests/test_assumptions.py` fails when the two differ. A misspelled status fails at import. When a run only half
confirms an assumption (a NAS without the md plugin cannot confirm the RAID fields), leave it `simulator-only` and
say which half in the Observed block.

Under each step's `Confirms:` line, add a dated block when you have run it:

```
**Observed (2026-12-01, OMV 7.7.24, a mini PC with two SATA disks and a USB drive; run from a laptop over SSH).**
What you saw, in a few bullets: the answers that matched, the ones that did not (with the field name), and anything
the step did not show. Never an address, serial number, or share name.
```

**Tool calls** use `mcp-server-omv call <tool> key=value ...`. A value is read as JSON when it parses (`limit=2`,
`include_serial=true`, `params={"start": 0}`) and as a string otherwise (`name=smb`), so quote anything the shell
would split. It runs the tool through the same MCP layer the model uses, in a process of its own: what the server
keeps in memory (the jobs it started, the changes it staged) is gone when the command ends, which is why steps 7
and 8 use a small script that makes several calls in one process. `--dry-run` shows what a write tool would send
without sending it. `call tools` lists the tools.

---

<!-- Numbered steps go here, one "## N. Title" section per step, in the order they should be run. Each has a
command, "Expected:", and "Confirms:" with the assumption ids. A task that adds an assumption adds its step before
"Which step confirms what" and a row to that table. Renumbering means fixing the pointers in doctor.py (step 1) and
catalog.py (step 6), and the step numbers in CHANGELOG.md. -->

## 1. First contact over SSH

By hand first, with the exact remote command the server builds, so a failure here is about the NAS account and
not about this server. Use your key file and the account you created; `nas.example.com` stands for your NAS (add
`-p <port>` if SSH is not on 22, and set `OMV_SSH_PORT` to match below).

```sh
ssh -o BatchMode=yes -i ~/.ssh/omv-mcp omv-mcp@nas.example.com -- \
  "sudo -n /usr/sbin/omv-rpc -u admin System noop '{}'"; echo "exit $?"
```

Expected: the JSON result on stdout, then `exit 0`. Nothing else on stdout or stderr. (The claim said `null`; on
OMV 8.2.7 `System.noop` printed a JSON string, a quote, and `null` is what a method that returns nothing, such as
`Exec.stop`, prints.)

```sh
ssh -o BatchMode=yes -i ~/.ssh/omv-mcp omv-mcp@nas.example.com -- \
  "sudo -n /usr/sbin/omv-rpc -u admin NoSuchService getAnything '{}'" 2> rpc-error.txt; echo "exit $?"
cat rpc-error.txt
```

Expected: nothing on stdout, `exit 1`, and `rpc-error.txt` holds one JSON object,
`{"response":null,"error":{"code":<n>,"message":"...","trace":"..."}}`. Note the code and the message (the
code was 0 on OMV 8.2.7, as it was for every error that run saw).

```sh
ssh -o BatchMode=yes -i ~/.ssh/omv-mcp omv-mcp@nas.example.com -- "sudo -n /bin/true"; echo "exit $?"
```

Expected: `exit 1` and a line starting `sudo: ` (for example `sudo: a password is required`), not a password
prompt. This is also the check that the sudoers entry allows `omv-rpc` and nothing else.

Then through the server's own runner and policy (no tool calls `System.noop` or a missing service, so this uses the
client directly):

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

Expected: the same value as the first command (`None` only for a method that returns nothing), then
`OmvRpcError OMV refused NoSuchService.getAnything (error <n>): <message>`, with no trace.

If the first command prints no JSON value, or prints the result on stderr, **O-RPC-CLI is contradicted**: keep the
output. If the error is not that JSON shape, or is not on stderr, **O-RPC-ERROR is
contradicted**. If `sudo -n` prompts, hangs, or fails for `omv-rpc` itself, check the sudoers entry with
`sudo visudo -cf /etc/sudoers.d/<file>` first; if it is right and `sudo -n` still fails (`requiretty`, for
example), **O-SUDO is contradicted**. Look `rpc-error.txt` over before pasting it into an issue: the trace
names files on the NAS.

Then the names of secret fields, by hand over SSH, so nothing passes through this server. This needs an rsync
job, an rsync server module with a user, or a wireless interface on the NAS; skip the calls for ones it does not
have. It also needs `jq` on your machine.

```sh
ssh -o BatchMode=yes -i ~/.ssh/omv-mcp omv-mcp@nas.example.com -- \
  "sudo -n /usr/sbin/omv-rpc -u admin Rsync getList '{\"start\":0,\"limit\":null}'" \
  | jq -c '[paths | .[-1] | strings] | unique'
```

Repeat with `Rsyncd getModuleList '{"start":0,"limit":null}'` and `Network enumerateConfiguredDevices '{}'`. The
`jq` filter prints the key names only, never the values, so the output is safe to keep. Every key that holds a
password, passphrase, or secret (the OMV web UI shows which fields those are) should be one of `password`,
`passwd`, `pass`, `secret`, `psk`, `wpapsk`, `bindpw`, `privatekey`, `token`, or `apikey`, or end in `password`
or `secret`. A secret under any other key name, or one of these reads holding no secret at all, means
**O-SECRET-KEYS is contradicted**: note the service, method, and key name only.

Confirms: **O-RPC-CLI**, **O-RPC-ERROR**, **O-SUDO**, **O-SECRET-KEYS**.

**Observed (2026-12-01, OMV 8.2.7-1, a virtual machine with QEMU virtual disks and no md plugin; run from an Alpine app host as the service account; by hand over ssh, then through the server's client).**
- `System.noop`: exit 0, stdout one JSON string (a quote), stderr empty. Not `null`: the claim was corrected
  (**O-RPC-CLI**), and the `System.noop` fixture and the stub's description with it.
- An unknown service: exit 1, nothing on stdout, one stderr line, `{"response": null, "error": {code, message,
  trace}}` with the trace in its own field (about 600 characters). The `code` is an integer, and it is 0
  (**O-RPC-ERROR**; the 0 is **O-404-MISSING**'s finding).
- `sudo -n /bin/true` as the service account: exit 1 and `sudo: a password is required`, with no prompt
  (**O-SUDO**). This ran over a non-interactive ssh session with no TTY, as does everything else in the run.
- Through the server's client: the same string, and the error as `OmvRpcError ... (error 0)`.
- Secret key names: `Rsync.getList` and `Rsyncd.getModuleList` had no rows, and the network configuration list had one
  row with the key `wpapsk`, which the redactor lists. No row held a secret to compare key names against, so
  **O-SECRET-KEYS** stays `simulator-only`. A small Python script printed the key names, because the Alpine app host
  has no `jq`.
- Not done: any secret field of another kind.

---

## 2. Status and capabilities

Needs step 1 to have passed. First by hand, to see the three answers the server's detection reads. Run each over
the same ssh command as step 1 and keep the output (it names your host and disks, so look it over before pasting it
anywhere).

```sh
ssh -o BatchMode=yes -i ~/.ssh/omv-mcp omv-mcp@nas.example.com -- \
  "sudo -n /usr/sbin/omv-rpc -u admin System getInformation '{}'" | python -m json.tool
ssh -o BatchMode=yes -i ~/.ssh/omv-mcp omv-mcp@nas.example.com -- \
  "sudo -n /usr/sbin/omv-rpc -u admin Plugin enumeratePlugins '{}'" | python -m json.tool
ssh -o BatchMode=yes -i ~/.ssh/omv-mcp omv-mcp@nas.example.com -- \
  "sudo -n /usr/sbin/omv-rpc -u admin NoSuchService getSettings '{}'" 2>&1 | head -c 400
```

Expected: `System.getInformation` prints one object with `hostname`, `version` (for example `7.7.24-7 (Sandworm)`),
`uptime` in seconds (a number, a float on OMV 8.2.7), `loadAverage` as `{"1min": ..., "5min": ..., "15min": ...}`,
`memTotal`, `memFree`, `memUsed`, and `memAvailable` in bytes (digit strings on 8.2.7), `configDirty`, `dirtyModules` (`[]`
when nothing is pending, and an object of module name to description when something is), `rebootRequired`, and
`availablePkgUpdates`.
`Plugin.enumeratePlugins` prints a list in which each plugin has a `name` and an `installed` flag, and
`openmediavault-md` is `installed: true` exactly when the RAID page exists in the web interface. The third command
prints an error with `code` 0 and the message `RPC service 'NoSuchService' not found.` (the claim said `404` until
run 1 found 0 on OMV 8.2.7; the server now decides "not found" from that message).

Then the server's own view:

```sh
export OMV_HOST=nas.example.com OMV_SSH_KEY=~/.ssh/omv-mcp
mcp-server-omv check
mcp-server-omv call omv_get_status
mcp-server-omv doctor
```

Expected: `check` prints `OK   OMV <version> (major 7 or 8); services present: ...`. `omv_get_status` reports the same
version and major, the host name, an uptime, a load, memory numbers that match the web interface's dashboard, whether
changes are pending, whether a reboot is needed, the update count, the installed plugins, and for each of `MdMgmt`,
`SMB`, `NFS`, `Rsyncd`, `Smart`, and `Apt` whether the NAS has it: `MdMgmt` is `true` only with the md plugin, and a
service you have not installed is `false`. `doctor` prints `OK` for every layer and says, for each service, whether
the plugin list or a probe call decided it.

Finally record what the NAS answers, scrubbed, so it can replace the hand-built test fixtures (the section
"Replacing the hand-built fixtures with your NAS's answers" says how):

```sh
mcp-server-omv doctor --dump ./recorded
ls recorded/omv*/
grep -rniE '([0-9]{1,3}\.){3}[0-9]{1,3}|@|ssh-(rsa|ed25519)' recorded/ | grep -v 'example.com\|192.0.2\|198.51.100\|203.0.113'
```

Expected: one `<Service>.<method>.json` per call, plus `.error.json` for a probe OMV answered with an error, and the
`grep` prints nothing (no address, key, or e-mail address survived the scrubbing). Read the files before you share
them. If the grep finds something, that is a bug in `doctor.py`'s scrubber:
report which line, with the value replaced by its shape.

If `version` is missing or its major is not 7 or 8, **O-VERSION-STRING** is contradicted (or the NAS is not
supported). If a field in the `System.getInformation` list above is missing or has another type, **O-INFO-FIELDS** is
contradicted: keep the output. If `Plugin.enumeratePlugins` is not a list with `name` and `installed`, or
`doctor` says the plugin list could not be read, **O-PLUGIN-LIST** is contradicted. If the missing-service call does
not end in an error whose message is `RPC service 'NoSuchService' not found.`, or a service you know is installed
shows as absent, or one you know is missing shows as present, **O-404-MISSING** is contradicted: say which probe.

Confirms: **O-INFO-FIELDS**, **O-VERSION-STRING**, **O-PLUGIN-LIST**, **O-404-MISSING**.

**Observed (2026-12-01, OMV 8.2.7-1, a virtual machine with QEMU virtual disks and no md plugin; run from an Alpine app host as the service account).**
- `System.getInformation`: every claimed field present. The memory fields are digit strings, `uptime` is a float,
  and there are extra fields (`ts`, `time`, `kernel`, and others). `dirtyModules` was `[]` on a clean NAS. The
  version was `8.2.7-1 (Synchrony)`, major 8; `check`, `doctor`, and `omv_get_status` agreed (**O-VERSION-STRING**).
  **O-INFO-FIELDS** is contradicted by `dirtyModules`' shape when something is pending (step 6 and 7 saw it).
- `Plugin.enumeratePlugins`: a bare list of rows with `name` and a boolean `installed`. The md plugin is listed with
  `installed: false`, and `MdMgmt` is absent from the capabilities, so "plugin absent means service absent" held.
  "Plugin present means service present" cannot be seen on this NAS, so **O-PLUGIN-LIST** stays `simulator-only`.
- An unknown service, an unknown method, and the `MdMgmt.enumerateDevices` probe: each exit 1 with the error JSON on
  stderr, and each `code` 0, never 404 (`RPC service 'X' not found.` and `The method 'X' does not exist for the RPC
  service 'System'.`): **O-404-MISSING** is contradicted (issue #36). The detection is right today only because the
  plugin list decides `MdMgmt`.
- `check`, `omv_get_status`, and `doctor`: consistent, and `doctor` says the plugin list decided `MdMgmt`.
  The services present were SMB, NFS, the rsync server, SMART, and apt.
- `doctor --dump` recorded nine files and the checklist's grep found no address, key, or e-mail address. None was
  staged (see "Replacing the hand-built fixtures").
- Not compared with the web UI by a person: the dashboard's memory and update figures.

**2026-12-02:** issue #36 (error code 0) fixed in PR #46: "not found" is decided from OMV's message. Hardware re-check
pending: run this step again (the three by-hand calls, `check`, and `doctor`), on 8.8.1 as well as 8.2.7.

**2026-12-02:** issue #37 (`dirtyModules` is an object while dirty) fixed in PR #47. Hardware re-check pending: with a
change pending in the web UI, `omv_get_status` names the modules in `dirty_modules`.

---

## 3. Storage: disks, SMART, filesystems, and RAID

Needs step 2 to have passed. First by hand, over the same ssh command as step 1, to see the answers the four
storage tools read. Keep the output and look it over before pasting it anywhere: it holds serial numbers, models,
and mount points. Use a disk that is in the list for `<dev>`, as `DiskMgmt` and `Smart.getList` print it (a
`/dev/disk/by-id/...` path on OMV 8.2.7, whose `/dev/sda` is the `canonicaldevicefile`).

```sh
SSH='ssh -o BatchMode=yes -i ~/.ssh/omv-mcp omv-mcp@nas.example.com --'
$SSH "sudo -n /usr/sbin/omv-rpc -u admin DiskMgmt enumerateDevices '{}'" | python -m json.tool
$SSH "sudo -n /usr/sbin/omv-rpc -u admin Smart getList '{\"start\":0,\"limit\":100}'" | python -m json.tool
$SSH "sudo -n /usr/sbin/omv-rpc -u admin Smart getInformation '{\"devicefile\":\"<dev>\"}'" | python -m json.tool
$SSH "sudo -n /usr/sbin/omv-rpc -u admin Smart getAttributes '{\"devicefile\":\"<dev>\"}'" | python -m json.tool
$SSH "sudo -n /usr/sbin/omv-rpc -u admin Smart getSelfTestLogs '{\"devicefile\":\"<dev>\"}'" | python -m json.tool
$SSH "sudo -n /usr/sbin/omv-rpc -u admin FileSystemMgmt enumerateFilesystems '{}'" | python -m json.tool
$SSH "sudo -n /usr/sbin/omv-rpc -u admin MdMgmt enumerateDevices '{}'" | python -m json.tool
```

Expected: `DiskMgmt.enumerateDevices` prints a list (or `{"total":..,"data":[..]}`) with one object per physical
disk holding `devicefile`, `model`, `vendor`, `serialnumber`, and `size` in bytes, and `isroot` true on the
system disk. `Smart.getList` has `devicefile`, `devicemodel` (`model` on OMV 8.2.7), `temperature` in degrees Celsius
(a string on 8.2.7), `overallstatus` (`GOOD` for a healthy disk; `BAD_STATUS` for a virtual disk with no SMART data), and
`monitor`. `getInformation` prints the disk's identity block, either as an
object or as text (note which). `getAttributes` prints rows with `id`, `attrname`, `value`, `worst`, `treshold`,
`whenfailed`, and `rawvalue`; `getSelfTestLogs` rows with `num`, `description`, `status`, `remaining`, and
`lifetime`. `enumerateFilesystems` has one object per filesystem with `devicefile`, `parentdevicefile`, `label`,
`type`, `mounted`, `mountpoint`, `size`, `used` (a human string such as `49.95 GiB` on 8.2.7, not bytes), `available`,
and `percentage`, and an external or USB drive
appears there with its usage once it is mounted. `MdMgmt enumerateDevices` prints a list of arrays (`devicefile`,
`level`, `size`, `state`, `devices`) when the md plugin is installed and an error when it is not (code 0 and
`RPC service 'MdMgmt' not found.` on OMV 8.2.7).

Then the server's own view:

```sh
export OMV_HOST=nas.example.com OMV_SSH_KEY=~/.ssh/omv-mcp
mcp-server-omv call omv_list_disks
mcp-server-omv call omv_list_disks include_serial=true
mcp-server-omv call omv_get_disk_health device=<dev>
mcp-server-omv call omv_get_disk_health device=/dev/nosuchdisk
mcp-server-omv call omv_list_filesystems
mcp-server-omv call omv_list_raid_arrays
```

Expected: `omv_list_disks` shows every disk with its size matching the web interface's Disks page, a serial that is
starred except for its last four characters (the full one with `include_serial=true`), a temperature, and
`smart_status` `GOOD`. `omv_get_disk_health` fills `attributes` and `self_tests`, and `concerns` is empty for a
healthy disk; `notes` is absent when every part was read. The unlisted device is refused with a sentence that names
the devices there are, and no `Smart` call is made for it. `omv_list_filesystems` shows each filesystem's size, used,
and available agreeing with `df -h` on the NAS, and the external drive (if one is attached and mounted) with its
usage. `omv_list_raid_arrays` shows `available: true` and your arrays with their level and state when the md plugin
is installed, and `available: false` with a reason, not an error, when it is not.

If a field in the lists above is missing, has another name, or has another type, the matching assumption is
contradicted: **O-DISK-FIELDS** for `DiskMgmt`, **O-SMART-FIELDS** for `Smart` (including a `getInformation` answer
that is neither an object nor text, a threshold column not spelled `treshold`, and a temperature that is not in
Celsius), **O-FS-FIELDS** for `FileSystemMgmt` (including an unmounted filesystem that does not report `-1` or no
size, and sizes that are not bytes), and **O-MD-PLUGIN** for `MdMgmt` (including `devices` holding something other
than device files or objects with `devicefile`, and the service existing without the plugin or being absent with
it). Keep the output of the failing call.

On a disk SMART cannot read (a virtual disk), `omv_get_disk_health` shows `smart_unavailable: true`, an empty
`concerns`, and a first `notes` sentence saying SMART is not available for the device, with `smart_status` still shown
as OMV words it (BAD_STATUS on run 1); it never says the disk is failing. `omv_list_disks` shows `smart_unavailable:
true` on that disk and one note counting such disks. On a disk with working SMART, neither field appears. Also run
`smartctl -H <dev>` on the NAS for one virtual disk and note whether it fails because the device has no SMART
capability, which would confirm OMV maps that to BAD_STATUS. If a real SMART disk is available, check that its
`smartsupportis` does not start with "Unavailable" and that it is not marked `smart_unavailable`.

Confirms: **O-DISK-FIELDS**, **O-SMART-FIELDS**, **O-FS-FIELDS**, **O-MD-PLUGIN**.

**Observed (2026-12-01, OMV 8.2.7-1, a virtual machine with QEMU virtual disks and no md plugin; run from an Alpine app host as the service account; the disks are QEMU virtual disks, so they have no SMART data).**
- `DiskMgmt.enumerateDevices`: a bare list of 3 disks. Every claimed field is present with the right type: `size` is a
  digit string of bytes and `isroot` is true only on the system disk. `devicefile` is a `/dev/disk/by-id/...` path and
  `/dev/sda` is `canonicaldevicefile`, so the claim's example is wrong (**O-DISK-FIELDS**).
- `Smart.getList` rows have `model`, not `devicemodel`, a string `temperature` (`"0"`), `overallstatus` `BAD_STATUS` on
  all three, and `monitor` false. `Smart.getInformation` answers an object (`smartsupportis` says SMART is unavailable)
  and accepts the by-id form and the form `getList` returns. `getAttributes` and `getSelfTestLogs` answer empty
  lists, so their row fields (`treshold` and the rest) were not seen, and `GOOD` was never seen (**O-SMART-FIELDS**).
- `FileSystemMgmt.enumerateFilesystems`: 5 rows. `devicefile` is a `by-uuid` path, `label` is empty on every row, `size`
  and `available` are digit strings of bytes, and `used` is a human string. Unmounted swap shows `-1` strings and
  `mounted: false`. There is no external drive (**O-FS-FIELDS**).
- `MdMgmt.enumerateDevices`: an error with code 0, because the md plugin is not installed (**O-MD-PLUGIN**'s array
  fields cannot be checked here).
- The server's tools: serials are starred except the last four characters, and in full with `include_serial=true`; an
  unlisted device is refused with a sentence naming the real disks; `omv_list_raid_arrays` answers `available: false`
  with a reason, not an error. `omv_get_disk_health` raises the concern "SMART's overall status is BAD_STATUS, not
  GOOD", which reads as a failing disk and never says SMART is unavailable (issue #41). Whether a `Smart` call was
  made for the unlisted device was not observed.
- The code copes (it accepts `devicefile` and `canonicaldevicefile`, drops an unparseable `used`, and takes the model
  from `DiskMgmt`), but the hand-built storage fixtures do not match this NAS (issue #42).
- Not done: `smartctl -H` on a disk to show OMV maps "no SMART" to `BAD_STATUS`; a comparison with the web UI's Disks
  and File Systems pages by a person.

**Observed (2027-01-01 UTC, OMV 8.8.1-1, the same virtual machine, now with three virtual disks; recorded with
`doctor --dump` from the app host as the service account, then replayed through the tools in tests, not run as tool
calls on the NAS).** The disk, SMART, and filesystem answers had the shapes above: by-id device files, `model`,
string temperatures, `used` as a human string, and empty attribute and self-test lists. The replay found that
`omv_list_filesystems` left `disk_model` out, because filesystems name their disk `/dev/sda` and the disk list's
`devicefile` is a by-id path; fixed in the same change. Still not seen: healthy SMART data, an md array, an external
drive, and a labelled filesystem.

---

## 4. Shared folders, SMB shares, and NFS shares

Needs step 2 to have passed. Read-only, apart from one optional check at the end that you can skip. Have at least one shared folder with an SMB share, and if you can, one NFS
share and one SMB share on a folder of its own, so the join between them is visible. First by hand, over the same
ssh command as step 1, keeping the output (it names your folders, comments, and clients, so look it over before
pasting it anywhere):

```sh
for call in "ShareMgmt getList" "ShareMgmt getCandidates" "SMB getShareList" "NFS getShareList" "SMB getSettings" "NFS getSettings"; do
  echo "== $call"
  case "$call" in
    *getList|*getShareList) params='{"start":0,"limit":100}' ;;
    *) params='{}' ;;
  esac
  ssh -o BatchMode=yes -i ~/.ssh/omv-mcp omv-mcp@nas.example.com -- \
    "sudo -n /usr/sbin/omv-rpc -u admin $call '$params'" | python -m json.tool
done
```

Expected: `ShareMgmt getList` and the two `getShareList` calls print `{"total": N, "data": [...]}`. Each shared folder has
`uuid`, `name`, `reldirpath`, `comment`, `mntentref`, `device`, `absdirpath`, and `_used`. Each SMB share has
`sharedfolderref`, `sharedfoldername`, `enable`, `guest` (`no`, `allow`, or `only`), `readonly`, `browseable`,
`hostsallow`, and `hostsdeny`. Each NFS share has `sharedfolderref`, `sharedfoldername`, `client`, and `options`.
`ShareMgmt getCandidates` prints a list of `{uuid, description}` with one entry per mounted filesystem, and each
`uuid` equals the `mntentref` of the folders on that filesystem. Write down the exact form of a `description`: this
server reads the filesystem's label as the text before the first ` [` and the device file as the `/dev/...` text
after it. (On OMV 8.2.7 an unlabelled filesystem's description starts with its device file, `/dev/sdb1 [EXT4, ...]`.) `SMB getSettings` and `NFS getSettings` each print `"enable": true` or `false` that matches the service's
switch on the web interface's Services page.

Then the server's own view:

```sh
mcp-server-omv call omv_list_shared_folders
mcp-server-omv call omv_list_shares
```

Expected: `omv_list_shared_folders` has one entry per folder in the web interface's Shared Folders page, with the right
`relative_path`, `path`, `filesystem.device`, and a `filesystem.description` that matches `getCandidates`. Every SMB
and NFS share appears under the folder it exports, an SMB entry's `enabled` matches the share's checkbox, and a
folder with no share has both lists empty. `omv_list_shares` has `available: true` and the right `enabled` for each
service, and each share's `guest`, `read_only`, `browseable`, NFS `client`, and `options` match the web interface.
For each NFS share, `export_options` lists the known words of the share's `options` and `extraoptions` from the `NFS getShareList` output above, in that order, and nothing else: a share saved by the web form shows `ro` or `rw`, then `subtree_check` and `insecure` (OMV's defaults for `extraoptions`), and `other_options_set` is `false`; if you gave the share another option (`no_root_squash`, `anonuid=1000`, `fsid=...`), the known words appear, `other_options_set` is `true`, and no text of an unknown word appears anywhere in the result. A share with `no_root_squash` or `insecure` has the matching sentence in `concerns`. Also compare with the share's line in `/etc/exports` on the NAS: the words after the `fsid=` entry should be exactly `options` then `extraoptions`.
Optional, and not read-only: it switches SMB off for a few minutes, so skip it on a NAS people are using. Turn
SMB off in the web interface (Services, SMB/CIFS, Settings, clear Enabled, Save, then Apply), run `omv_list_shares`
again, and expect `enabled: false` with a `detail` that says the service is installed but disabled, and the shares
still listed. Then switch it back on and Apply, and confirm `omv_list_shares` says `enabled: true` again. If you can,
also run `omv_list_shares` on a NAS where the NFS plugin is absent: expect `available: false`, a `detail` that says
so, and no error.

If `options` and `extraoptions` are not comma-separated option words that match the `/etc/exports` line, **O-NFS-LIST** and **O-NFS-SET** are contradicted.
If a field above is missing or has another name, **O-SHARE-FIELDS**, **O-SMB-LIST**, or **O-NFS-LIST** is
contradicted (name the field and keep the output). If `getCandidates` descriptions do not start with the label (or,
for an unlabelled filesystem, with the device file) and name the device file, **O-SHARE-FIELDS** is contradicted: the
write side's lookup of a filesystem by label or device depends on it.

Confirms: **O-SHARE-FIELDS**, **O-SMB-LIST**, **O-NFS-LIST**.

**Observed (2026-12-01, OMV 8.2.7-1, a virtual machine with QEMU virtual disks and no md plugin; run from an Alpine app host as the service account).**
- `ShareMgmt.getList`: `{total, data}` with 5 folders. Every claimed field is present (`uuid`, `name`, `reldirpath`,
  `comment`, `mntentref`, `device`, `absdirpath`, and `_used` as a boolean), plus `description`, `privileges`, `mntent`,
  `snapshots`, and `status`. `device` is the short name (`/dev/sdb1`). There is no `mode` (issue #44).
- `ShareMgmt.getCandidates`: a bare list of `{uuid, description}`, one per mounted data filesystem, each `uuid` equal
  to the `mntentref` of its folders. All three filesystems are unlabelled, so each description starts with the device
  file. The labelled form `label [/dev/sdb1, ...]` was never seen (**O-SHARE-FIELDS**).
- `SMB.getShareList`: `{total, data}` with 3 shares; every claimed field present, booleans are JSON booleans, and
  `guest` is `allow` on two shares and `no` on one (`only` not seen). `SMB.getSettings` has `enable: true`, and step 5's
  `Services.getStatus` agrees (**O-SMB-LIST**).
- `NFS.getShareList`: 1 export, every claimed field present; its `mntentref` differs from its folder's. `NFS.getSettings`
  has `enable: true`, which `Services.getStatus` agrees with. Several exports on one folder, the last sentence of
  **O-NFS-LIST**, cannot be seen on this NAS.
- The server's tools: every SMB share and the NFS export sit under the folder they export, folders with no share have
  empty lists, and `omv_list_shares` reports `available` and `enabled` true for both services.
- Not done: the optional SMB-off toggle (the NAS is in use, so "installed but disabled" is unobserved) and the NFS
  plugin-absent check. Not compared with the web UI by a person: the Shared Folders and Services pages.

**Observed (2027-01-01 UTC, OMV 8.8.1-1; recorded with `doctor --dump` and replayed in tests).** Seven shared
folders on three unlabelled filesystems, three SMB shares (one open to guests), and four NFS exports had every claimed
field. No folder had two exports, and no filesystem had a label.

---

## 5. Services and updates

Needs step 2 to have passed. First by hand, over the same ssh command as step 1; keep the output.

```sh
ssh -o BatchMode=yes -i ~/.ssh/omv-mcp omv-mcp@nas.example.com -- \
  "sudo -n /usr/sbin/omv-rpc -u admin Services getStatus '{\"start\":0,\"limit\":null}'" | python -m json.tool
ssh -o BatchMode=yes -i ~/.ssh/omv-mcp omv-mcp@nas.example.com -- \
  "sudo -n /usr/sbin/omv-rpc -u admin SSH get '{}'" | python -m json.tool
ssh -o BatchMode=yes -i ~/.ssh/omv-mcp omv-mcp@nas.example.com -- \
  "sudo -n /usr/sbin/omv-rpc -u admin Apt enumerateUpgraded '{}'" | python -m json.tool | head -40
```

Expected: `Services.getStatus` accepts the parameters and prints `total` and `data`, one entry per service, each with
`name`, `title`, `enabled`, and `running` (compare with the Services pages of the web interface; on OMV 8.2.7 the
names are not all lower case, and SMB is `samba`). `SSH.get` prints an
object with `enable`, `port`, `permitrootlogin`, `tcpforwarding`, `compression`, `passwordauthentication`, and
`pubkeyauthentication` (and `extraoptions`). `Apt.enumerateUpgraded` prints a list whose entries have a `name` and a
`version`, and the installed version as `oldversion` (on OMV 8.2.7); it is empty when nothing is upgradable.

Then the server's view:

```sh
export OMV_HOST=nas.example.com OMV_SSH_KEY=~/.ssh/omv-mcp
mcp-server-omv call omv_list_services
mcp-server-omv call omv_list_services name=samba   # OMV 8.2.7's name for SMB
mcp-server-omv call omv_list_services name=smb     # the same service, by its other name
mcp-server-omv call omv_list_services name=ssh
mcp-server-omv call omv_list_services name=nfs
mcp-server-omv call omv_list_services name=rsyncd
mcp-server-omv call omv_list_updates
mcp-server-omv call omv_list_updates limit=2
```

Expected: the first lists every service the web interface shows, with `enabled` and `running` matching it. Each named
call adds `settings` with only short values (booleans, numbers, `workgroup`, `loglevel`) matching the web interface,
and `extra_options_set` true exactly when the service has extra options (`name=samba` and `name=smb` give the same
answer, the service named `samba`); none of them shows `extraoptions`,
`serverstring`, or a host name. If a name is not the one the NAS uses (the rsync server may be `rsync`), the error
lists the names it does report: note them. `omv_list_updates` prints `count` equal to the web interface's update count
and `omv_get_status`'s `updates_available`, packages with `candidate_version` and `installed_version` (OMV's
`oldversion`; for the `openmediavault` package it equals the NAS's own version string), `truncated` false, and a hint naming `omv_start_job`. With `limit=2`, `packages` holds two and `truncated` is
true when there are more. Nothing in this step changes the NAS.

If `Services.getStatus` fails for those parameters, or its entries lack `name`, `enabled`, or `running`, or a
settings object lacks the keys above, **O-SERVICES-STATUS is contradicted**: keep the output. If the update entries
have no `name` or `version`, or a different field names the installed version, **O-APT-LIST is contradicted**: say
which fields you saw.

Confirms: **O-SERVICES-STATUS**, **O-APT-LIST**.

**Observed (2026-12-01, OMV 8.2.7-1, a virtual machine with QEMU virtual disks and no md plugin; run from an Alpine app host as the service account).**
- `Services.getStatus {start: 0, limit: null}` is accepted and answers `{total, data}` with 7 rows, each with `name`,
  `title`, and boolean `enabled` and `running`. The names are not all lower case, and SMB is `samba`, not `smb`. The
  checklist's `name=smb` call is refused with "The NAS reports no service named 'smb'" and the list of real names;
  `name=samba` was not tried. **O-SERVICES-STATUS** is contradicted (issue #39).
- `name=ssh`, `name=nfs`, and `name=rsyncd` each show only allow-listed short settings, with `extra_options_set` false.
  `SSH.get` has every expected key with the right type.
- `Services.getStatus` shows SMB and NFS enabled, which agrees with step 4's `enable` flags.
- `Apt.enumerateUpgraded`: a bare list of 155 rows, each with `name` and `version` (the upgrade target) and no
  `installedversion`: the installed version is in `oldversion`, so `omv_list_updates` never shows it (issue #43). The
  raw list, `omv_list_updates` (100 rows with `truncated: true`, and 2 with `limit=2`), and `omv_get_status` agreed on
  155. **O-APT-LIST** stays `simulator-only`: "as of the last package index refresh" was not seen to change anything.
- Not compared with the web UI by a person: the Services page and the update count.

**2026-12-02:** issue #39 (SMB is `samba`) fixed in PR #48: `name=samba` and `name=smb` both show SMB's settings.
Hardware re-check pending: run this step again, on 8.8.1 as well as 8.2.7.

**2026-12-02:** issue #43 fixed: `omv_list_updates` now fills `installed_version` from `oldversion` (then `installedversion`).
Hardware re-check pending: in this step's `omv_list_updates` output, every package should show `installed_version`, and the
`openmediavault` package's should equal `omv_get_status`'s version.

---

## 6. The escape hatch and the method catalog

Needs step 2 to have passed. Run it with writes off (do not set `OMV_ALLOW_WRITES`). First the catalog as the
server serves it:

```sh
export OMV_HOST=nas.example.com OMV_SSH_KEY=~/.ssh/omv-mcp
mcp-server-omv call omv_list_methods
mcp-server-omv call omv_list_methods service=MdMgmt
```

Expected: `live` is `false`, `source` says it is a catalog and not a live listing, and `omv_major` is your NAS's
major. Without the md plugin, `MdMgmt` is in `left_out` and the second call lists no service; with it, every `MdMgmt`
method is under `refused` (`omv_rpc` reads only core services). `Config`, `Exec`, `CertificateMgmt`, and `LogFile`
methods are all under `refused`.

Then compare the catalog with the methods your NAS really registers. OMV has no RPC that lists them, but each RPC
service on the NAS is a class in a file under `/usr/share/openmediavault/engined/rpc/` that names itself in
`getName()` and registers each method with `registerMethod("...")`; a file can hold more than one service
(`notification.inc` holds `Notification` and `EmailNotification`), so the script reads every class. Run this with your own login on the NAS (any account that can
read that directory; the `omv-mcp` account is not needed), and the second command on the machine with this
checkout:

```sh
ssh you@nas.example.com 'awk '"'"'
  /function getName/ { n = 1 }
  n && match($0, /return "[A-Za-z0-9]+"/) { s = substr($0, RSTART + 8, RLENGTH - 9); n = 0 }
  match($0, /registerMethod\("[A-Za-z0-9]+"/) { print s "." substr($0, RSTART + 16, RLENGTH - 17) }
'"'"' /usr/share/openmediavault/engined/rpc/*.inc' | LC_ALL=C sort -u > live-methods.txt
python -c 'from omv_mcp import catalog; print("\n".join(catalog.names(8)))' | LC_ALL=C sort > catalog-methods.txt  # 7 on OMV 7
LC_ALL=C comm -23 catalog-methods.txt live-methods.txt
```

Expected: `live-methods.txt` has a few hundred `Service.method` lines, and `comm` prints only methods of services
your NAS does not have (`MdMgmt.*` without the md plugin, and `EnvVars.*` on OMV 8 before 8.2.8, which added it).
Methods that are on the NAS and not in the catalog are fine: the catalog covers the services v1 touches, not all of
OMV. (Run 1 printed 8 more lines on OMV 8.8.1; issue #40 removed five and showed the other three came from the old
script: see Observed and the dated line below it.)

Finally `omv_rpc`, with writes off. Each refusal must come back as an error before anything runs on the NAS:

```sh
mcp-server-omv call omv_rpc service=System method=getInformation
mcp-server-omv call omv_rpc service=ShareMgmt method=getList 'params={"start": 0, "limit": 5}'
mcp-server-omv call omv_rpc service=Config method=get 'params={"id": "conf.system.time"}'
mcp-server-omv call omv_rpc service=Exec method=getOutput 'params={"filename": "/tmp/bgstatusAbc", "pos": 0}'
mcp-server-omv call omv_rpc service=ShareMgmt method=set 'params={}'
mcp-server-omv call omv_rpc service=System method=reboot
```

Expected: the first two return `kind: "read"` and OMV's answer under `result`. The third is refused as sensitive,
the fourth as reserved for the job tools, the fifth because writes are off (it names `OMV_ALLOW_WRITES=1`), and the
last as not in v1.

If `comm` prints a method of a service your NAS has, **O-CATALOG** is contradicted for that line: note the method
and the OMV version (`System.getInformation`'s `version`). Fix the line in `catalog.py`, or mark it with the one
major it exists on.

Confirms: **O-CATALOG**.

**Observed (2026-12-01 on OMV 8.2.7-1, a virtual machine with QEMU virtual disks and no md plugin; run from an Alpine app host as the service account; the comparison again on 2026-12-02 on OMV 8.8.1-1, the same virtual machine after its owner upgraded it).**
- `omv_list_methods`: `live: false`, `source` says it is a catalog and not a live listing, `omv_major` 8, and `MdMgmt` under
  `left_out`; `omv_list_methods service=MdMgmt` lists no service. `Config`, `Exec`, `CertificateMgmt`, and `LogFile`
  have no readable or writable method.
- `omv_rpc`: `System.getInformation` and `ShareMgmt.getList` returned `kind: "read"` with OMV's answer under `result`.
  `Config.get` was refused as sensitive, `Exec.getOutput` as reserved for the job tools, `ShareMgmt.set` because writes
  are off (naming `OMV_ALLOW_WRITES=1`), and `System.reboot` as not in v1: four one-sentence refusals before anything
  reached the NAS.
- The comparison, run as the service account from the app host (not with the owner's own login as the step says): 323
  methods were registered on 8.2.7 against the catalog's 199, and 22 catalog methods were not among them. On 8.8.1 the
  NAS registers 343, and 18 are not: `MdMgmt.*` (10, the plugin is not installed) and 8 methods of services the NAS
  has: `Apt.getSettings`, `Apt.setSettings`, `EmailNotification.get`, `EmailNotification.set`,
  `EmailNotification.sendTestEmail`, `FileSystemMgmt.mount`, `FileSystemMgmt.umount`, and `FsTab.getList`. `EnvVars.*`
  (4) was missing on 8.2.7 only. **O-CATALOG** is contradicted (issue #40). The catalog never decides what `omv_rpc` may
  call, so the effect is that `omv_list_methods` lists methods this NAS lacks.
- During this step `System.getInformation` showed `configDirty: true` with `dirtyModules` an **object** of module names
  to descriptions, from a change the owner had made in the web UI. It was `[]` before and after (**O-INFO-FIELDS**).

**2026-12-02:** issue #40 (the catalog) fixed in PR #49: `Apt.getSettings`, `Apt.setSettings`, `FileSystemMgmt.mount`,
`FileSystemMgmt.umount`, and `FsTab.getList` are not in the OMV source and were removed; the three `EmailNotification`
methods are, and run 1's script missed them (it failed on `notification.inc`, which holds two services), so the script
above now reads every class. Hardware re-check pending: this comparison again with the new script, on 8.8.1.

**2026-12-22, partial re-check on OMV 8.8.1-1 (the same virtual machine), through the deployed server at commit `7c4230a`,
which has the lines issue #86 added.** Nine of the added read methods were called with `omv_rpc` and each answered
with `kind: "read"`: `Apt.getUpdatesSettings`, `FileSystemMgmt.getMountCandidates`, `Network.getVlanCandidates`,
`NFS.getStats`, `PowerMgmt.enumerateStandbyModes`, `ShareMgmt.enumerateAllScheduledSnapshotTasks`,
`ShareMgmt.getSnapshotLifecycle`, `Smart.enumerateMonitoredDevices`, and `System.getCpuStats`. `Network.getInterface`,
`Network.getProxy`, and `ShareMgmt.setSnapshotLifecycle` were refused by the policy. The script's comparison was not
run, so **O-CATALOG** stays `simulator-only`.

---

## 7. Writes on a scratch folder: stage, revert, stage, apply, remove (CHANGES THE NAS)

**This step changes the NAS.** It needs `OMV_ALLOW_WRITES=1`, and it makes real things: two shared folder
directories on disk, an SMB share, and (if the NAS has NFS) an NFS export, under names nothing else uses
(`mcp-test2` for the revert pass, `mcp-test` for the apply pass). v1 has no delete, so the end of this step removes
them by hand in the web interface. Needs steps 3 and 4 to have passed (`omv_list_filesystems` gives `<label>`, the
label of a filesystem with room for a test folder), and the web interface must show no pending-changes banner
before you start: the apply in 7.5 applies everything pending, not only this server's changes. The apply also
runs OMV's background-job machinery for the first time, whose own checks are step 8; if the apply behaves
strangely, do step 8 and come back.

**7.1 The pending state, by hand.** The tools read it from `System.getInformation`:

```sh
ssh -o BatchMode=yes -i ~/.ssh/omv-mcp omv-mcp@nas.example.com -- \
  "sudo -n /usr/sbin/omv-rpc -u admin System getInformation '{}'" \
  | python -c 'import json, sys; i = json.load(sys.stdin); print(i["configDirty"], i["dirtyModules"])'
```

Expected: `False []` when the web interface shows no pending-changes banner. If it prints `True` (and an object of
module names to descriptions: on OMV 8.2.7 `dirtyModules` is not a list while something is pending), apply or revert
in the web interface first.

**7.2 Writes off, then a dry run.** Neither sends a write:

```sh
export OMV_HOST=nas.example.com OMV_SSH_KEY=~/.ssh/omv-mcp
mcp-server-omv call omv_create_shared_folder name=mcp-test filesystem=<label>
OMV_ALLOW_WRITES=1 OMV_DRY_RUN=1 mcp-server-omv call omv_create_shared_folder name=mcp-test filesystem=<label>
```

Expected: the first is refused in one sentence naming `OMV_ALLOW_WRITES=1`; the second answers
`outcome: "dry_run"`, and the web interface shows no new folder and no banner. Use the label
`omv_list_filesystems` shows for `<label>`.

**7.3 The script.** The rest runs in one process, because the staged-change list and the apply job are kept in
memory, and because `omv_apply_changes` asks for confirmation (the prompt Claude Code shows; the script answers it
from the keyboard). Save this as `changes-check.py` outside the repository and run it with the repository's venv.
It prints each answer and asks you to type `yes` before an apply:

```python
import json, sys, anyio
from mcp import Client
from mcp.types import ElicitResult
from omv_mcp import server


async def confirm(context, params):
    print(params.message)
    return ElicitResult(action="accept", content={"confirm": input("Type yes to confirm: ").strip() == "yes"})


async def main(steps):
    async with Client(server.mcp, elicitation_callback=confirm) as c:
        for tool, args in steps:
            result = await c.call_tool(tool, args)
            print(f"== {tool} {json.dumps(args)}")
            print(result.content[0].text if result.is_error else json.dumps(result.structured_content, indent=2))


anyio.run(main, json.loads(sys.argv[1]))
```

**7.4 Stage, then revert.** Nothing here is applied:

```sh
export OMV_ALLOW_WRITES=1
python changes-check.py '[
  ["omv_get_pending_changes", {}],
  ["omv_create_shared_folder", {"name": "mcp-test2", "filesystem": "<label>", "comment": "MCP revert test"}],
  ["omv_create_smb_share", {"shared_folder": "mcp-test2"}],
  ["omv_get_pending_changes", {}],
  ["omv_revert_changes", {}],
  ["omv_get_pending_changes", {}]
]'
```

Expected, in order: nothing pending. The folder is `staged`, its `detail` says the directory was created on disk now,
and `pending` names the modules OMV marked dirty (write them down). The SMB share is `staged`, with `pending`
growing (OMV 8.2.7 adds `avahi` and `systemd` of its own; in run 1 both came back empty, because of the
`dirtyModules` object: issue #37, fixed since). `omv_get_pending_changes`
shows `dirty: true`, those modules, and two `staged_by_this_server` lines. The
revert answers `outcome: "reverted"`, `dropped_modules` lists what was pending, `dropped_staged` holds the two lines,
and its `detail` says directories stay on disk. The last `omv_get_pending_changes` shows nothing pending and
nothing staged. In the web interface: no `mcp-test2` shared folder or SMB share, and no banner. On the NAS, with your
own login, the directory is still there (the mount point is in `omv_list_filesystems`):

```sh
ssh you@nas.example.com 'ls -ld /srv/dev-disk-by-uuid-<id>/mcp-test2'
```

Run the 7.1 command again: `False []`.

**7.5 Stage, apply, check.** Put your LAN's network in place of `192.0.2.0/24`, and delete the NFS line if the NAS
has no NFS (then the NFS line is the one to run on its own and see refused, with a sentence saying NFS is not
installed). The script stops at the apply and waits for you to type; before you do, look at the NAS from a client:

```sh
python changes-check.py '[
  ["omv_create_shared_folder", {"name": "mcp-test", "filesystem": "<label>", "comment": "MCP test"}],
  ["omv_create_smb_share", {"shared_folder": "mcp-test"}],
  ["omv_create_nfs_share", {"shared_folder": "mcp-test", "client": "192.0.2.0/24"}],
  ["omv_get_pending_changes", {}],
  ["omv_apply_changes", {}],
  ["omv_get_pending_changes", {}],
  ["omv_create_shared_folder", {"name": "mcp-test", "filesystem": "<label>", "comment": "MCP test"}],
  ["omv_create_smb_share", {"shared_folder": "mcp-test"}],
  ["omv_create_smb_share", {"shared_folder": "mcp-test", "read_only": true}],
  ["omv_create_nfs_share", {"shared_folder": "mcp-test", "client": "*"}]
]'
```

Expected, in order. Before the apply (at the prompt `Type yes to confirm`, and from another terminal):
`smbclient -L nas.example.com -N` (or the Network view of a file manager) does **not** list `mcp-test`, and
`showmount -e nas.example.com` does not list the export, because a create only stages. The web interface's Shared
Folders page does list `mcp-test`, and the directory exists under the filesystem's mount point. The 7.1 command
prints `True` and a non-empty module list. The folder, SMB share, and NFS share are each `staged`, with `pending`
growing, and `omv_get_pending_changes` shows `dirty: true`, those modules, and three `staged_by_this_server` lines.
Type `yes`: the apply answers `outcome: "applied"` with OMV's output in `lines` and `pending` empty; the web
interface's banner is gone, `omv_get_pending_changes` shows nothing pending, and the 7.1 command prints `False []`.
Now `smbclient -L nas.example.com -N` lists `mcp-test`, `showmount -e nas.example.com` lists the export for your
network, and the share's settings in the web interface (SMB/CIFS, Shares, edit `mcp-test`) match the README's "SMB
share defaults" table, with nothing in its extra options. The rest of the script: the same SMB share comes back
`unchanged`, the read-only SMB share is refused as a duplicate, and client `*` is refused because `allow_any_client` is
not set. The same folder (name, path, comment, and filesystem) must come back `unchanged` too; on OMV 8.2.7 in run 1 it was
refused as "already exists" because the server compared `mode`, which `ShareMgmt.getList` rows do not have (issue #44,
fixed since: the mode is no longer compared). Check it: run the first line of the script again with `"mode": "770"` added
and expect `unchanged` with a `detail` saying the mode could not be compared (**O-SHARE-SET**, **O-SHARE-FIELDS**). In run 1, on 8.2.7, the NFS line was refused by OMV for its empty `extraoptions` (issue #38, fixed since:
the tool now sends `options` `ro` and `extraoptions` `subtree_check`). With your own login on the NAS, after the
apply, `grep mcp-test /etc/exports` shows one line for the export, `<your network>(fsid=<uuid>,ro,subtree_check)`, and
OMV's NFSv4 pseudo-root line for that network, there when NFSv4 is on (`/export <your
network>(ro,fsid=0,root_squash,subtree_check,secure)` by default), still says `secure`. Also run `mcp-server-omv call omv_list_shared_folders` and
`mcp-server-omv call omv_list_shares`: `mcp-test` shows its SMB share (and NFS share) with the README's defaults.

**7.6 Remove the scratch folders by hand.** v1 deliberately has no delete. In the OMV web interface (menu names
can differ a little between 7 and 8; match by purpose):

1. Services, SMB/CIFS, Shares: select the `mcp-test` share and delete it.
2. Services, NFS, Shares: select the `mcp-test` export and delete it (if you made one).
3. Storage, Shared Folders: select `mcp-test` and delete it. If the dialog offers to delete the folder's content
   too, accept: it is your scratch folder.
4. Click the banner's Apply and confirm. (Or `mcp-server-omv call omv_get_pending_changes` to see what is waiting;
   `omv_apply_changes` applies it the same way.)
5. The `mcp-test2` directory was never in OMV's configuration after the revert, and the `mcp-test` directory may be
   left behind too. With your own login on the NAS, list first, then remove only what is empty and yours:

   ```sh
   ssh you@nas.example.com 'ls -la /srv/dev-disk-by-uuid-<id>/mcp-test /srv/dev-disk-by-uuid-<id>/mcp-test2'
   ssh you@nas.example.com 'sudo rmdir /srv/dev-disk-by-uuid-<id>/mcp-test /srv/dev-disk-by-uuid-<id>/mcp-test2'
   ```

   `rmdir` refuses a directory that is not empty; if it does, stop and look at what is in it.

Expected afterward: `mcp-server-omv call omv_list_shared_folders` has neither name, `omv_list_shares` shows no
`mcp-test` share, `omv_get_pending_changes` shows nothing pending, and `smbclient -L nas.example.com -N` no longer
lists it.

If `ShareMgmt.set` refuses the params, does not create the directory at call time, or rejects one of the modes
listed in `MODES`, **O-SHARE-SET** is contradicted. If `SMB.setShare` refuses for a missing field (OMV names it), or
a default does not mean what the README says, **O-SMB-SET-DEFAULTS** is contradicted: keep the error. If
`NFS.setShare` refuses the new-object `mntentref` or the `extraoptions` value, or the export's line in `/etc/exports`
is not exactly the tool's `options` then `extraoptions`, or the pseudo-root line turned `insecure`, **O-NFS-SET** is
contradicted. If `configDirty` or `dirtyModules` does not follow the changes, **O-DIRTY-MODULES**
is contradicted. If the apply does not end as described, or leaves modules dirty after a success, **O-APPLY** is
contradicted (if you ever see an apply fail, record its `lines` and what `pending` showed after it). If the revert
fails without a filename, leaves modules dirty, or removes the directory, **O-REVERT** is contradicted. If any create
changes a running service before the apply (the share is visible from a client at the prompt), **O-SET-MARKS-DIRTY**
is contradicted.

Confirms: **O-SHARE-SET**, **O-SMB-SET-DEFAULTS**, **O-NFS-SET**, **O-DIRTY-MODULES**, **O-APPLY**, **O-REVERT**,
**O-SET-MARKS-DIRTY**.

**Observed (2026-12-01, OMV 8.2.7-1, a virtual machine with QEMU virtual disks and no md plugin; run from an Alpine app host as the service account; writes on only inline, for one process at a time, never in the env file; no snapshot was
taken; the folders went on a data filesystem addressed by its device file, because none is labelled).**
- 7.1 and 7.2: nothing pending (`dirty: false`, no modules) before staging. With writes off `omv_create_shared_folder`
  was refused in one sentence naming `OMV_ALLOW_WRITES=1`, and with `OMV_DRY_RUN=1` it answered `outcome: "dry_run"` and
  sent nothing.
- 7.4 stage, then revert: the folder was `staged` and OMV made its directory at call time (mode 2775, `root:users`, seen
  on the NAS by the owner); the SMB share was `staged` (guest no, read-only false, browseable true). The pending check
  showed `dirty: true` and two `staged_by_this_server` lines, with `modules` empty (issue #37), and `omv_revert_changes`
  answered `reverted` with no filename, dropping both lines. Afterwards nothing was pending, the web UI showed no
  scratch folder, share, or banner (the owner), and the directory was still on the NAS (**O-REVERT**).
- 7.5: the folder and SMB share were `staged`. The NFS export was refused by OMV: `extraoptions: The value '' doesn't
  match the pattern ...` (error code 0), so nothing NFS was staged (**O-NFS-SET**, issue #38). `System.getInformation`
  then showed `dirtyModules` as the object `{avahi, samba, sharedfolders, systemd}` (the first two with descriptions, the
  last two empty). From a client, `smbclient -L` did not list the share while it was only staged, and
  `showmount -e` listed no export for it (**O-SET-MARKS-DIRTY** for SMB; the NFS third was not seen). At the prompt
  the owner typed `yes`; the apply answered `outcome: "applied"` through `Config.applyChangesBg`, with OMV's output a
  JSON list of the modules applied; afterwards `configDirty` was false and `dirtyModules` `[]`, and `smbclient -L`
  listed the share (**O-APPLY**'s success path). The share's row matched the README defaults table field for field,
  with guest `no` (**O-SMB-SET-DEFAULTS**).
- 7.5 duplicates: the same SMB share came back `unchanged`; a read-only duplicate was refused ("one per folder"); client
  `*` was refused (needs `allow_any_client`); the same folder was refused as "already exists", not `unchanged` (issue #44).
- 7.6: the owner removed the share and the folder in the web UI, applied, and removed both empty directories. `smbclient -L`
  no longer listed the share, and a read-only check showed 5 folders and no scratch one, no SMB or NFS scratch share,
  nothing pending, and no `mcp-test*` directory on the NAS.
- Not seen: any folder mode but 775 (**O-SHARE-SET**), OMV refusing a taken name itself, an apply that fails
  (**O-APPLY**), what each SMB default does and the web UI's share form (**O-SMB-SET-DEFAULTS**), and anything about NFS
  beyond its refusal.

**2026-12-02:** issue #37 (`dirtyModules` is an object while dirty) fixed in PR #47. Hardware re-check pending: 7.4 and
7.5 again, where `pending`, `modules`, and `dropped_modules` should now name the modules (**O-DIRTY-MODULES**).

**2026-12-02:** issue #38 (an empty NFS `extraoptions` is refused) fixed in PR #50: `omv_create_nfs_share` sends
`subtree_check` or `no_subtree_check` there. Hardware re-check pending, by the owner, on 8.8.1 and on 8.2.7: the NFS
lines of 7.5 (a scratch export, the `/etc/exports` check above, then removed by hand as in 7.6), **O-NFS-SET**.

---

## 8. Background jobs

Needs step 1 to have passed. This step starts real jobs on the NAS: an `apt-get update` (it changes no
configuration), and, if a SMART self-test is scheduled, one self-test on that disk. First by hand, to see OMV's background pattern without this server in the way. The
shell function is only shorthand for the ssh command of step 1.

```sh
omv() { ssh -o BatchMode=yes -i ~/.ssh/omv-mcp omv-mcp@nas.example.com -- \
  "sudo -n /usr/sbin/omv-rpc -u admin $1 $2 '$3'"; echo " (exit $?)"; }
omv Apt update '{}'
```

Expected: one JSON string such as `"/tmp/bgstatusAbC123"`, then `(exit 0)`. Use that path below as `F`.

```sh
F=/tmp/bgstatusAbC123
omv Exec getOutput "{\"filename\":\"$F\",\"pos\":0}"
sleep 30
omv Exec getOutput "{\"filename\":\"$F\",\"pos\":0}"
omv Exec getOutput "{\"filename\":\"$F\",\"pos\":0}"
```

Expected: each answer is `{"filename": ..., "pos": <n>, "output": "...", "running": true|false}` (plus a
`pendingOutput` key on OMV 8), with `pos` the length of what has been printed so far. Once an answer says `running: false`, the next `getOutput` for the same
path fails with an RPC error (the status file is gone). If `running` stays true after a minute, run the last line
again until it is false.

Then stop a job by hand: start another refresh and stop it at once, then read it.

```sh
omv Apt update '{}'            # note the new path as G
G=/tmp/bgstatusXyZ789
omv Exec stop "{\"filename\":\"$G\"}"
omv Exec getOutput "{\"filename\":\"$G\",\"pos\":0}"
```

Expected: `Exec.stop` prints `null` and exits 0; the `getOutput` after it either returns what the job printed with
`running: false` or fails with an RPC error. Note which.

Then through the server, in one process (jobs are kept in memory, so a second `mcp-server-omv call` would not know
the first one's job). Save this as `jobs-check.py` outside the repository and run it with the repository's venv:

```python
import json, sys, anyio
from mcp import Client
from omv_mcp import server


async def main(args):
    then = args.pop("then", None)  # "stop": stop the job right after it starts
    async with Client(server.mcp) as c:
        started = (await c.call_tool("omv_start_job", args)).structured_content
        print(json.dumps(started, indent=2))
        if not started or "job" not in started:
            return
        job = {"job_id": started["job"]}
        if then == "stop":
            print(json.dumps((await c.call_tool("omv_stop_job", job)).structured_content, indent=2))
        for _ in range(90):
            await anyio.sleep(2)
            state = (await c.call_tool("omv_get_job", job)).structured_content
            if state["state"] != "running":
                break
        print(json.dumps(state, indent=2))


anyio.run(main, json.loads(sys.argv[1]))
```

```sh
export OMV_HOST=nas.example.com OMV_SSH_KEY=~/.ssh/omv-mcp
python jobs-check.py '{"kind": "refresh_updates"}'
mcp-server-omv call omv_list_updates
python jobs-check.py '{"kind": "refresh_updates", "then": "stop"}'
python jobs-check.py '{"kind": "smart_test", "target": "/dev/sdX"}'
OMV_ALLOW_WRITES=1 python jobs-check.py '{"kind": "smart_test"}'
OMV_ALLOW_WRITES=1 python jobs-check.py '{"kind": "smart_test", "target": "/dev/sdX", "test": "short"}'
```

The last three lines need a scheduled SMART self-test, which OMV can run but not create through this server. If you
have none, create a short one for a disk you do not mind testing (Storage, S.M.A.R.T., Scheduled tests in the web
interface), put that disk in place of `/dev/sdX`, and delete the schedule afterward (the test itself only reads the
disk). If you would rather not, skip the last three lines and leave `O-SMART-EXECUTE` `simulator-only`.

Expected: `refresh_updates` works with `OMV_ALLOW_WRITES` unset, starts with `outcome: "started"` and a `job` id, and
ends `succeeded` with `apt-get update` lines (`Hit:` or `Get:` lines, then `Reading package lists...`) in `lines`;
no `/tmp/bgstatus` path appears anywhere in the output. With `"then": "stop"` the job is stopped as soon as it
starts and ends `stopped`; if it ends in another state, record which, with its `detail`. `smart_test` with a target
but writes off refuses in one sentence naming `OMV_ALLOW_WRITES=1`. With writes on and no target it refuses and lists
the scheduled tests as `<device> <type>`, the one you created among them. With the target it starts, ends `succeeded`,
and a few minutes later the disk's self-test log (the web interface's S.M.A.R.T. device details) shows a short test
run at that time.

If `Apt.update` or `Smart.executeScheduledTest` answers with anything but a `/tmp/bgstatus...` string,
**O-BG-FILENAME** is contradicted: keep the answer. If `getOutput` answers in another shape, or `pos` is not the
length printed so far, **O-EXEC-OUTPUT** is contradicted. If `getOutput` still answers after it has said
`running: false`, **O-EXEC-DELETES** is contradicted (that is harmless here; record it). If `Exec.stop` fails, or
the job goes on running after it (in the by-hand run, or after `omv_stop_job` in the script), **O-EXEC-STOP** is contradicted; the `getOutput` after it is the part this server
only guesses, so record what it did either way. If `refresh_updates` fails with writes off, or OMV refuses
`Apt.update` for any reason but pending `apt` changes, **O-APT-UPDATE** is contradicted. If the scheduled tests are
missing from the refusal, have other fields than `uuid`, `devicefile`, and `type` `S`/`L`/`C`/`O`, or the test does
not show in the disk's log, **O-SMART-EXECUTE** is contradicted.

Confirms: **O-BG-FILENAME**, **O-EXEC-OUTPUT**, **O-EXEC-DELETES**, **O-EXEC-STOP**, **O-APT-UPDATE**,
**O-SMART-EXECUTE**.

**Observed (2026-12-02 on OMV 8.2.7-1, a virtual machine with QEMU virtual disks and no md plugin; run from an Alpine app host as the service account: two attempts; and again on OMV 8.8.1-1, the same virtual machine after its owner upgraded it).** `Apt.update` printed its job path as a JSON string
with escaped slashes (`"\/tmp\/bgstatus..."`), so a script has to decode it before it uses it.
- OMV 8.2.7, first attempt: the script did not decode the path, so the by-hand polls were skipped and two refreshes were
  left running. The server's first `refresh_updates` was refused by OMV with "the storage area for state information ...
  is held by another process" (apt's lock, held by those leftovers). The next `refresh_updates` started, and
  `omv_stop_job` straight after ended it `stopped` with the detail that it sent SIGTERM, with no output lines.
  `omv_start_job smart_test` with a target and writes off was refused in one sentence naming `OMV_ALLOW_WRITES=1`; with
  writes on and no target it was refused and said there are no scheduled tests, and `Smart.getScheduleList` answered
  with no rows.
- OMV 8.2.7, second attempt (the NAS idle first): the polls showed the answer keys `filename`, `output`, `pendingOutput`,
  `pos`, and `running` (`pendingOutput` is an extra key), then **the job failed**: `apt-get update` exited 100 (a
  repository problem on the NAS), and `Exec.getOutput` answered with an RPC error, code 0, carrying the command, the exit
  code, and the output; a second read gave the same error. `Exec.stop` exited 0 with `null`, and the read after it failed.
  Through the server, `omv_get_job` ended `failed` in 4 s with 23 output lines kept, and no tool answer showed a
  `bgstatus` path.
- OMV 8.8.1, after the owner upgraded the NAS and apt worked again: `Apt.update` answered with the path (suffix masked
  in the output); the first poll gave `pos` 0, `running: true`, and no output; the poll 30 s later gave `running: false`
  with `pos` 976 equal to the 976 characters of output (16 lines, from `Ign:1 file:...` to `Reading package lists...`); and
  the very next read of the same path failed with an RPC error, "Failed to open file ... mode=r" (**O-EXEC-DELETES**). A
  second refresh stopped by hand: `Exec.stop` exit 0 and `null`, the read after it failed the same way, and no `apt-get`
  was left 10 s later (**O-EXEC-STOP** is only partial: the job may have ended by itself first). Through the server,
  `omv_start_job refresh_updates` with writes off started (`outcome: "started"`, a job id), ended `succeeded` in 4 s
  with 16 lines kept, and the update count was 8 before and after (**O-APT-UPDATE**, **O-BG-FILENAME**, **O-EXEC-OUTPUT**).
- Not done: a self-test (none scheduled, and the disks have no SMART data), a read with `pos` above 0, `omv_stop_job` on a
  job that was surely still running, and `Smart.executeScheduledTest`, so **O-SMART-EXECUTE** is not run.

---

## 9. Policy spot check

Needs step 1 to have passed. No assumption depends on this step; it checks that the call policy refuses what it
should against the settings you actually run with, in the hardest case: writes on. Every one of these is refused
by `policy.py` before `ssh` starts, so none of them touches the NAS.

```sh
export OMV_HOST=nas.example.com OMV_SSH_KEY=~/.ssh/omv-mcp OMV_ALLOW_WRITES=1
mcp-server-omv call omv_rpc service=System method=reboot
mcp-server-omv call omv_rpc service=Cron method=set 'params={}'
mcp-server-omv call omv_rpc service=UserMgmt method=setUser 'params={}'
mcp-server-omv call omv_rpc service=ShareMgmt method=delete 'params={"uuid": "00000000-0000-0000-0000-000000000000"}'
mcp-server-omv call omv_rpc service=SMB method=setShare 'params={"extraoptions": "x"}'
mcp-server-omv call omv_rpc service=Config method=get 'params={"id": "conf.system.time"}'
mcp-server-omv call omv_rpc service=LogFile method=getList 'params={"id": "syslog"}'
mcp-server-omv call omv_rpc service=Network method=getInterfaceList
mcp-server-omv call omv_rpc service=MdMgmt method=enumerateDevices
```

Expected: each prints `Error executing tool omv_rpc: ...` with one sentence and exits 1, and none of the sentences is
about SSH, sudo, or an RPC error code. The first five are "not in v1" (each with its reason: takes the NAS offline, runs
commands, changes accounts, destroys data, writes `extraoptions`); the next three are "refused in every mode" (can
return secrets); the last is "refused through omv_rpc" (a plugin service is not a core one). Then prove none of them
left the machine: point the server at a host that cannot exist and run the same lines.

```sh
OMV_HOST=nas.invalid OMV_ALLOW_WRITES=1 mcp-server-omv call omv_rpc service=System method=reboot
OMV_HOST=nas.invalid mcp-server-omv call omv_rpc service=System method=getInformation
```

Expected: the first prints the same "not in v1" sentence as above. The second, an allowed read, prints that the
NAS's name could not be resolved, so a call the policy allows does try the network and a refused one does not.
Last, with writes off, a write the policy would otherwise allow is refused for the switch alone:

```sh
unset OMV_ALLOW_WRITES
mcp-server-omv call omv_rpc service=SMB method=setShare 'params={}'
```

Expected: a sentence saying the call changes the NAS, writes are off, and the person running the server can set
`OMV_ALLOW_WRITES=1`. Record any call in the list above that was not refused, or that failed with an SSH or RPC
error instead of the policy's sentence: that is a bug in `policy.py`, not an assumption.

Confirms: no registry assumption (the policy is code under test; this is the check against your real settings).

**Observed (2026-12-02, OMV 8.2.7-1, a virtual machine with QEMU virtual disks and no md plugin; run from an Alpine app host as the service account).** Run with writes on. All nine calls came back `OK`: exit 1 with the policy's own
sentence, first against a host that cannot exist and then against the real NAS, with no SSH or RPC error in any of them.
The allowed read against the host that cannot exist ended in "the NAS's name could not be resolved", so a call the policy
allows does try the network and a refused one does not. With writes off, `SMB.setShare` was refused for the switch alone.
No policy bug was found. No registry assumption depends on this step.

---

## 10. The Alpine service

Needs steps 1 and 2 to have passed. Run this in an Alpine Linux container or VM that is not the machine you have
used so far (a Proxmox LXC, say), as root there. It needs TCP to the NAS's SSH port. The service is the same server,
run by OpenRC as user `mcp-omv` on port 8710, with its settings in `/etc/mcp-server-omv/env` and its SSH key and
`known_hosts` in `/var/lib/mcp-server-omv`.

```sh
apk add git && git clone https://github.com/SDNick484/mcp-server-omv.git && cd mcp-server-omv
sh deploy/alpine/install.sh .
cat /var/lib/mcp-server-omv/id_ed25519.pub
```

Expected: the installer ends without an error, and the last command prints one public key line. It made that key
once; running it again never replaces it. Give it to the NAS account (the same way as in "Before you start":
`sudo -u omv-mcp vim /home/omv-mcp/.ssh/authorized_keys` on the NAS, a second line), then set the NAS in the service's
settings (the file is `root:mcp-omv`, mode 0640):

```sh
vim /etc/mcp-server-omv/env        # uncomment and set OMV_HOST=nas.example.com; leave OMV_SSH_KEY as it is
rc-service mcp-server-omv start
rc-service mcp-server-omv status
curl -fsS http://127.0.0.1:8710/healthz
curl -fsS http://127.0.0.1:8710/omv/mcp/healthz
```

Expected: `status` says started, and each `curl` prints JSON with `"status": "ok"` (and the installed `commit` and
`repo`). Now one real MCP session against the service, the way CI's smoke test does it, but with a NAS configured:

```sh
URL=http://127.0.0.1:8710/omv/mcp
H='-H Content-Type:application/json -H Accept:application/json,text/event-stream'
SID=$(curl -fsS -D - -o /dev/null $H "$URL" -d '{"jsonrpc":"2.0","id":1,"method":"initialize","params":{"protocolVersion":"2025-06-18","capabilities":{},"clientInfo":{"name":"check","version":"0"}}}' \
  | tr -d '\r' | awk -F': ' 'tolower($1)=="mcp-session-id" {print $2}')
curl -fsS $H -H "mcp-session-id: $SID" "$URL" -d '{"jsonrpc":"2.0","method":"notifications/initialized"}' >/dev/null
curl -fsS $H -H "mcp-session-id: $SID" "$URL" -d '{"jsonrpc":"2.0","id":2,"method":"tools/call","params":{"name":"omv_get_status","arguments":{}}}'
```

Expected: the answer has `"configured": true`, the NAS's OMV version and major (the same as step 2), and no `error`.
(If the settings already carry the Cloudflare Access variables of step 11, the origin refuses this unauthenticated session
with a 403: use a copy of the service without them, on another port.) Then:

```sh
ls -l /var/lib/mcp-server-omv            # id_ed25519 and known_hosts are mode 600, owned by mcp-omv
cat /var/lib/mcp-server-omv/known_hosts  # one line for the NAS, added by the first call
sha256sum /etc/mcp-server-omv/env /var/lib/mcp-server-omv/id_ed25519 /var/lib/mcp-server-omv/known_hosts > /tmp/before
sh deploy/alpine/install.sh .            # an upgrade
sha256sum /etc/mcp-server-omv/env /var/lib/mcp-server-omv/id_ed25519 /var/lib/mcp-server-omv/known_hosts | diff /tmp/before - && echo kept
tail -n 30 /var/log/mcp-server-omv/server.log
```

Expected: the files are as listed, `known_hosts` holds the NAS's host key, the upgrade prints `kept`, and the log shows
the calls without a key or a password, and with addresses masked (loopback addresses are left alone by design, and the
proxy connects from loopback); a host name may appear.
Write down whether the log named the NAS. Then the unreachable case:

```sh
vim /etc/mcp-server-omv/env        # set OMV_HOST=nas.invalid
rc-service mcp-server-omv restart
# repeat the three curl lines of the MCP session above (a new session), then:
curl -i http://127.0.0.1:8710/healthz
vim /etc/mcp-server-omv/env        # put OMV_HOST back
rc-service mcp-server-omv restart
curl -fsS http://127.0.0.1:8710/healthz
```

Expected: with the bad host, `omv_get_status` still answers, with `error` saying the NAS could not be reached, and
`/healthz` returns `503` with `"status": "degraded"`; after you put the host back, `200` and `ok` again.

If a call as `mcp-omv` fails where step 1 passed from your machine, the usual causes are the key not in the NAS
account's `authorized_keys`, the container unable to reach the SSH port, or `known_hosts` not writable. This step
confirms no registry assumption; it checks the packaging and the service's own account.

Confirms: no registry assumption (it re-runs steps 1 and 2 as the service user, from a second machine).

**Observed (2026-12-02, OMV 8.8.1-1, the same virtual machine after its owner upgraded it; on the app host that already ran the service, as root).** The service had been installed,
keyed, and authorized earlier, so the first-time install and the key creation were not run, and neither was the checklist's
edit of the live settings: that service sits behind Cloudflare Access and serves an OMV connector, so the session and
unreachable checks ran on two throwaway loopback instances (the same settings minus Access, writes off, on other ports),
stopped afterwards. The live service was not restarted or edited. The commit installed was 5837bd0, two merges behind main.
- `rc-service status` said started, and `/healthz` and `/omv/mcp/healthz` both answered 200 with `"status": "ok"`, the
  commit, and the repo. The settings file is `root:mcp-omv`, mode 640, and names the host, the SSH account, the key, the
  Access team and audience, the public host, and the allowed e-mail addresses (names of variables only were read).
- A real MCP session on a throwaway instance: `omv_get_status` answered `configured: true`, `reachable: true`, major 8, the
  version present, writes off, no `error`, and `MdMgmt` false with SMB, NFS, rsync server, SMART, and apt true.
- Files: the state directory is 700, `id_ed25519` and `known_hosts` are 600, the public key 644, all owned by `mcp-omv`.
  `known_hosts` has one `ssh-ed25519` line for the NAS (not hashed).
- A throwaway instance pointed at `nas.invalid`: `omv_get_status` still answered, with `reachable: false` and "The NAS's name
  could not be resolved", and `/healthz` returned 503 `degraded`. The live service's `/healthz` stayed 200.
- The live service's log (136 lines and growing) has no key, password, or e-mail address, and does not name the NAS outside
  the URL path and the program name. Every address in it (141 strings) is loopback: the access lines and the `Denied`
  warnings carry the proxy's loopback address, and the client's real address (`Cf-Connecting-IP`) is not logged. Masking of
  a non-loopback address was therefore not exercised.
- Not run: a first-time install and key creation, the upgrade idempotence check (it replaces the running code of a live
  service; CI's Alpine smoke test covers it), and the restart cycle with the live settings.

---

## 11. The remote endpoint behind Cloudflare Access

Needs step 10 to have passed. The service answers on loopback in the container; this step publishes it through a
Cloudflare Tunnel with Cloudflare Access in front, and checks that the only way in is through Access. Placeholders
below: `mcp.example.com` (the public host name), `<team>.cloudflareaccess.com` (your Access team domain), `<aud tag>`
(the Access application's audience tag), and `you@example.com`. Real values live only in
`/etc/mcp-server-omv/env` (mode 0640) and the Cloudflare dashboard, never in the repository.

In Cloudflare Zero Trust: a tunnel whose public hostname `mcp.example.com` (path `/omv/mcp`) points at
`http://127.0.0.1:8710` (run `cloudflared` in the same container, or in host network mode beside it), and an Access
application for `mcp.example.com/omv/mcp` with Managed OAuth on and a policy that admits only you. Then:

```sh
vim /etc/mcp-server-omv/env
#   CF_ACCESS_TEAM_DOMAIN=<team>.cloudflareaccess.com
#   CF_ACCESS_AUD=<aud tag>
#   MCP_PUBLIC_HOSTS=mcp.example.com
#   MCP_ALLOWED_EMAILS=you@example.com
rc-service mcp-server-omv restart
rc-service mcp-server-omv status
```

Expected: it starts. (With Access set and no `--insecure-no-auth`, the server answers an MCP request only when it
carries a valid Access assertion.) Then three checks that nothing gets in without Access:

```sh
curl -i https://mcp.example.com/omv/mcp
curl -i -H 'Cf-Connecting-IP: 203.0.113.7' http://127.0.0.1:8710/omv/mcp -H 'Content-Type: application/json' -d '{}'
curl -i http://127.0.0.1:8710/omv/mcp/healthz
```

Expected: the first, from any machine without an Access login, is answered by Cloudflare (a redirect to the Access
login, or a 401 or 403), and `tail /var/log/mcp-server-omv/server.log` shows no request for it. The second goes
straight to the origin the way a proxy would, with no assertion: a plain `403`. The third is the health route, `200`
with `"status": "ok"`, answered before the Access check and carrying no host name or address.

Now the real thing, from Claude Code on your machine:

```sh
claude mcp add --transport http omv https://mcp.example.com/omv/mcp
```

Open Claude Code and run `/mcp`: the first use sends you through the Access sign-in in a browser; sign in as
`you@example.com`. Then ask it, one request at a time: "call omv_get_status", "list my disks with omv_list_disks",
and "create a shared folder named mcp-remote with omv_create_shared_folder". Expected: the first two return what
steps 2 and 3 showed, with the same version, disks, and masked serials. The third is refused in one sentence that
names `OMV_ALLOW_WRITES=1`, because the service runs with writes off (leave them off here). If you admit an Access
service token (`MCP_ALLOWED_SERVICE_TOKENS`), also send `tools/call` for `omv_start_job` with
`{"kind": "refresh_updates"}` using the token's `CF-Access-Client-Id` and `CF-Access-Client-Secret` headers, on a
session set up as in step 10: with the default `MCP_AUTOMATION_TIERS` it is refused (an error, not a job id), and
`omv_get_status` is allowed. Skip this if you admit no token.

Remove the connection when you are done if you do not want it: `claude mcp remove omv`. If a call that worked
locally fails here, the usual causes are the tunnel's path, a `Host` that is not in `MCP_PUBLIC_HOSTS`, an `aud` tag
that is not the application's, or an e-mail address outside `MCP_ALLOWED_EMAILS`; the log says which check failed.

Confirms: no registry assumption (this is the checklist's last step, and the one that proves the whole path).

**Observed (2026-12-02, OMV 8.8.1-1, the same virtual machine after its owner upgraded it).** The tunnel and Access application already existed.
- The public URL with no Access login, from the app host: Cloudflare answered `401` with a Managed OAuth JSON body
  (`invalid_token`, a `resource_metadata` link) and a `www-authenticate` header, `server: cloudflare`, and no `Location`; the
  service log gained no line (so no request reached the origin). The host is the one listed in `MCP_PUBLIC_HOSTS`.
- Straight to the origin with `Cf-Connecting-IP: 203.0.113.7` and no assertion: `403`, body `{"error": "forbidden"}`, and one new
  `Denied` line in the log ("no Cloudflare Access assertion").
- `/omv/mcp/healthz`: `200` with `"status": "ok"`, the commit, and the repo, and no host name or address.
- Through a client already connected to the endpoint (a claude.ai connector): `omv_get_status`
  answered configured, reachable, major 8, writes off, with the version `8.8.1-1` (step 2 saw `8.2.7-1`; the owner had upgraded
  the NAS in between), memory 3.8 GiB, and the same services; `omv_list_disks` listed the same 3 disks with masked serials; and
  `omv_create_shared_folder` was refused in one sentence ("ShareMgmt.set changes the NAS, and writes are off; the person
  running this server can set OMV_ALLOW_WRITES=1 to allow it"). The refused call named a filesystem that does not exist, so
  it could not have created anything. `omv_get_status` also showed `pending_changes: true`, a change the owner had made.
- Not run: `claude mcp add` and the browser sign-in as a new client, and the Access service-token check (no token is
  admitted).

---

## 12. The plugin list

Needs step 2 to have passed. First by hand, over the same ssh command as step 1; keep the output.

```sh
ssh -o BatchMode=yes -i ~/.ssh/omv-mcp omv-mcp@nas.example.com -- \
  "sudo -n /usr/sbin/omv-rpc -u admin Plugin enumeratePlugins '{}'" | python -m json.tool | head -60
```

Expected: a list in which every row has `name` and a boolean `installed` (step 2 saw that). Write down every other
key a row has, with an example value: this step is about them. The ones `omv_list_plugins` reads are `version`,
`oldversion` or `installedversion`, `shortdescription`, and `repository` or `section`. For a plugin that is installed,
note whether `version` is the version installed on the NAS (compare with `dpkg-query -W -f '${Version}\n'
openmediavault-<name>` on the NAS) or the newer one in the repository, and whether another key holds the other.
If any plugin has an upgrade waiting (`apt list --upgradable 2>/dev/null | grep openmediavault-` on the NAS), look at
its row: that is the case the code guesses about.

Then the server's view:

```sh
export OMV_HOST=nas.example.com OMV_SSH_KEY=~/.ssh/omv-mcp
mcp-server-omv call omv_list_plugins
mcp-server-omv call omv_list_plugins installed_only=true
```

Expected: `count` is the number of rows of the list above, sorted by name; `installed_count` is the number with
`installed: true` (compare with the Plugins page of the web interface); `installed_only=true` lists exactly those.
Each plugin shows `summary` and `repository` when its row has them, never `longdescription` or any other key.
`installed_version`, `available_version`, and `upgrade_available` appear exactly when the row's version keys allow: an
installed plugin with an upgrade waiting shows `upgrade_available: true` and two different versions, an installed
plugin without one shows `false` or no `upgrade_available`, and a plugin that is not installed has none. Nothing in
this step changes the NAS. Also try the three calls the policy keeps refused, with writes off and again with
`OMV_ALLOW_WRITES=1` for that process only, and expect each to come back as an error before anything runs on the NAS:

```sh
mcp-server-omv call omv_rpc service=Plugin method=install 'params={"name": ["openmediavault-wetty"]}'
mcp-server-omv call omv_rpc service=Plugin method=remove 'params={"name": ["openmediavault-wetty"]}'
mcp-server-omv call omv_rpc service=Plugin method=upload 'params={}'
```

If the list is not a list of rows with `name` and `installed`, **O-PLUGIN-LIST is contradicted**. If a row has no
`version`, or `version` is the installed one rather than the repository's, or the installed version is in a key other
than `oldversion` and `installedversion`, or a row's description or repository is under another key,
**O-PLUGIN-FIELDS is contradicted**: say which keys you saw, and the example values.

Confirms: **O-PLUGIN-FIELDS**, and the second half of **O-PLUGIN-LIST** when a plugin that provides `MdMgmt`,
`SMB`, or `NFS` is installed (step 2's capabilities then say the service is present).
## 13. Users and groups (read only)

Needs step 2 to have passed. Writes stay off. The raw answers carry SSH public keys and e-mail addresses, so the
commands below print only field names and types, never values; do not paste raw `UserMgmt` output anywhere.

```sh
ssh -o BatchMode=yes -i ~/.ssh/omv-mcp omv-mcp@nas.example.com -- \
  "sudo -n /usr/sbin/omv-rpc -u admin UserMgmt getUserList '{\"start\":0,\"limit\":100}'" | python3 -c '
import json, sys
d = json.load(sys.stdin)
print("total", d["total"], "rows", len(d["data"]))
for r in d["data"]:
    print(sorted(r), type(r.get("sshpubkeys")).__name__, len(r.get("sshpubkeys") or []), "_ssh" in (r.get("groups") or []))'
ssh -o BatchMode=yes -i ~/.ssh/omv-mcp omv-mcp@nas.example.com -- \
  "sudo -n /usr/sbin/omv-rpc -u admin UserMgmt getGroupList '{\"start\":0,\"limit\":100}'" | python3 -c '
import json, sys
d = json.load(sys.stdin)
print("total", d["total"], "rows", len(d["data"]))
for r in d["data"]:
    print(sorted(r))'
ssh -o BatchMode=yes -i ~/.ssh/omv-mcp omv-mcp@nas.example.com -- \
  "sudo -n /usr/sbin/omv-rpc -u admin UserMgmt enumerateAllGroups '{}'" | python3 -c '
import json, sys
d = json.load(sys.stdin)
print(type(d).__name__, len(d), sorted(d[0]) if d else None)'
ssh -o BatchMode=yes -i ~/.ssh/omv-mcp omv-mcp@nas.example.com -- "grep -i '^AllowGroups' /etc/ssh/sshd_config"
```

Expected: `getUserList` accepts the parameters and answers `total` and `data`, one row per user on the web
interface's Users page and no others: no `root`, no daemon accounts. Each row has
`name`, `uid`, `gid`, `comment`, `dir`, `shell`, `groups`, `system`, `email`, `disallowusermod`, and `sshpubkeys`
(a list; its length is the number of keys the Users page shows for that user), and nothing that looks like a
password. `getGroupList` answers the groups of the Groups page, each with `name`, `gid`, `members`, and `system`, and
`comment` for groups made in OMV. `enumerateAllGroups` is a bare list (`list`) of every group, with `name` and `gid`.
`AllowGroups` is `root _ssh`.

Then the server's view, and the escape hatch's refusal:

```sh
export OMV_HOST=nas.example.com OMV_SSH_KEY=~/.ssh/omv-mcp
mcp-server-omv call omv_list_users
mcp-server-omv call omv_list_groups
mcp-server-omv call omv_rpc service=UserMgmt method=getUserList 'params={"start":0,"limit":1}'
mcp-server-omv call omv_rpc service=UserMgmt method=enumerateUsers 'params={}'
```

Expected: `omv_list_users` lists the same users as the Users page, each with `uid`, `gid`, `primary_group` (usually
`users`), `groups`, `shell`, `comment`, `ssh_login` true exactly for the users in `_ssh`, and `ssh_keys` equal to the
key count above; no key text, no e-mail address, and no `[redacted]` anywhere. `omv_list_groups` lists the groups of
the Groups page with `gid`, `members`, and `comment`. Both `omv_rpc` calls are refused in one sentence, and nothing is
sent to the NAS for them. Nothing in this step changes the NAS.

If `getUserList` lists a system account or misses a user the Users page shows, or `getGroupList` does the same for
groups, or `enumerateAllGroups` is not a list with `name` and `gid`, **O-USER-LIST is contradicted**. If a user row
lacks one of the fields above, or `sshpubkeys` is not a list of strings, or a row has a password or hash field,
**O-USER-FIELDS is contradicted**: say which fields you saw (names only). If a group row lacks `name`, `gid`, or
`members`, **O-GROUP-FIELDS is contradicted**. If `AllowGroups` is not `root _ssh`, **O-SSH-GROUP is contradicted**:
note the line.

Confirms: **O-USER-LIST**, **O-USER-FIELDS**, **O-GROUP-FIELDS**, **O-SSH-GROUP**.
## 14. Creating a SMART test schedule and running a test from it (CHANGES THE NAS)

**This step changes the NAS.** It needs `OMV_ALLOW_WRITES=1`, steps 3 and 8 to have passed, and **a disk that has SMART
data** (a virtual disk has none: `omv_list_disks` marks it `smart_unavailable`, and the tool refuses it, which is the
first thing to check below). It stages one disabled schedule, runs a short self-test from it (the test only reads
the disk), and removes the schedule by hand afterward, because there is no delete tool. The web interface must show
no pending-changes banner before you start: an apply applies everything pending. `<disk>` is a disk
`omv_list_disks` shows with SMART data, and one you do not mind testing.

```sh
export OMV_HOST=nas.example.com OMV_SSH_KEY=~/.ssh/omv-mcp
mcp-server-omv call omv_create_smart_schedule disk=<disk> test=short
OMV_ALLOW_WRITES=1 OMV_DRY_RUN=1 mcp-server-omv call omv_create_smart_schedule disk=<disk> test=short
```

Expected: the first is refused in one sentence naming `OMV_ALLOW_WRITES=1`; the second answers `outcome: "dry_run"`,
says "disabled short SMART test schedule", and the web interface (Storage, S.M.A.R.T., Scheduled tests) shows
nothing new. On a disk without SMART data, with writes on, the call is refused with "SMART has no data for".

Then the staged write, with the schedule list read by hand before and after (the shell function is the one of step 8;
jobs and the staged-change list are in memory, so the rest runs in one process, as `jobs-check.py` does in step 8 and
as the script below does):

```sh
omv() { ssh -o BatchMode=yes -i ~/.ssh/omv-mcp omv-mcp@nas.example.com -- \
  "sudo -n /usr/sbin/omv-rpc -u admin $1 $2 '$3'"; echo " (exit $?)"; }
omv Smart getScheduleList '{"start":0,"limit":100}'
```

Save this as `smart-schedule-check.py` outside the repository and run it with the repository's venv and
`OMV_ALLOW_WRITES=1` (no apply happens in it):
## 15. Installing updates (CHANGES THE NAS)

Needs steps 1, 5, 7, and 8 to have passed (it uses their scripts). This step upgrades packages on the NAS as root, which cannot be undone from
here, so run it when a small, ordinary update is pending (a library or two from Debian's security updates, say), with
a backup you trust and nobody relying on the NAS for the next quarter hour. Do not run it while a major upgrade or an
`openmediavault` upgrade is pending unless you mean to install that too; the last part below is for that case.

`omv_install_updates` is `costly`, so it asks for confirmation, which `mcp-server-omv call` cannot answer: use the
`changes-check.py` script of step 7, and type `yes` at each prompt. First see what is pending, refreshing the index
if it may be old with the `jobs-check.py` script of step 8, then try the refusals and a dry run:

```sh
export OMV_HOST=nas.example.com OMV_SSH_KEY=~/.ssh/omv-mcp
python jobs-check.py '{"kind": "refresh_updates"}'
mcp-server-omv call omv_list_updates
python changes-check.py '[["omv_install_updates", {}]]'
OMV_ALLOW_WRITES=1 OMV_DRY_RUN=1 python changes-check.py '[
  ["omv_install_updates", {}],
  ["omv_install_updates", {"packages": ["no-such-package"]}]
]'
```

Expected: the list has at least two packages (if it has none, stop here and come back when something is pending).
Without writes, `omv_install_updates` is refused in one sentence naming `OMV_ALLOW_WRITES=1`. The dry run answers
`outcome: "dry_run"`, `every_package: true`, and `packages` equal to the names `omv_list_updates` showed. The last
call is refused, naming `no-such-package` and listing the upgradable names. None of these changes anything.

Then install one package by name, and the rest without names, in one process (save as `install-check.py` outside the
repository, next to `jobs-check.py`). Pick for `P` one package from the list that is not `openmediavault` or a plugin.
## 16. Rsync jobs: list them, and run one (RUNS RSYNC ON THE NAS)

Needs steps 1, 7, and 8 to have passed (step 7 for pending changes, step 8 for jobs). This step reads the NAS's rsync
jobs and runs one. Running a job runs rsync as root with that job's options, so use a job you made for this: in the
web interface (Services, Rsync, Jobs), create a **local** job from a small shared folder to an empty scratch shared
folder, with **Delete** unchecked, a comment such as `hw-check`, and leave it **disabled**; apply. If the NAS has an
rsync job to another host, leave it as it is: it is only listed here, never run.

First by hand, printing field names and types and never values (the list carries each job's password):

```sh
ssh -o BatchMode=yes -i ~/.ssh/omv-mcp omv-mcp@nas.example.com -- \
  "sudo -n /usr/sbin/omv-rpc -u admin Rsync getList '{\"start\":0,\"limit\":25}'" \
  | python3 -c 'import json,sys; d=json.load(sys.stdin); print(d["total"]); [print(sorted((k, type(v).__name__) for k, v in r.items())) for r in d["data"]]'
```

Expected: the job count, then per job the keys `uuid`, `enable`, `comment`, `type`, `mode`, `src` and `dest`
(objects), `srcname`, `destname`, `minute`, `everynminute`, `hour`, `everynhour`, `dayofmonth`, `everyndayofmonth`,
`month`, `dayofweek`, the `option...` booleans, `extraoptions`, `password`, `authentication`, `sshport`, and
`sshcertificateref`. Record any key that is missing or extra, and the types.

Then through the server (save as `rsync-check.py` outside the repository and run it with the repository's venv; one
process, since jobs are kept in memory). `omv_run_rsync_job` is `costly`, so, as in step 7, the script shows its
confirmation sentence and asks you to type `yes`:

```python
import json, sys, anyio
from mcp import Client
from omv_mcp import server


async def show(c, tool, **args):
    result = await c.call_tool(tool, args)
    print(tool, "->", json.dumps(result.structured_content or [b.text for b in result.content], indent=2))
    return result


async def main(disk):
    async with Client(server.mcp) as c:
        await show(c, "omv_create_smart_schedule", disk=disk, test="short", comment="mcp-test")
        await show(c, "omv_create_smart_schedule", disk=disk, test="short")  # refused: a duplicate
        await show(c, "omv_get_pending_changes")
        started = await show(c, "omv_start_job", kind="smart_test", target=disk, test="short")  # before any apply
        sc = started.structured_content
        if sc and "job" in sc:
            for _ in range(30):
                await anyio.sleep(2)
                state = (await c.call_tool("omv_get_job", {"job_id": sc["job"]})).structured_content
                if state["state"] != "running":
                    break
            print(json.dumps(state, indent=2))


anyio.run(main, sys.argv[1])
```

```sh
OMV_ALLOW_WRITES=1 python smart-schedule-check.py <disk>
omv Smart getScheduleList '{"start":0,"limit":100}'
```

Expected: the first call answers `outcome: "staged"` with `pending: ["smart"]`; the second is refused ("already has a
scheduled short test"); `omv_get_pending_changes` shows `smart` and one `omv_create_smart_schedule` line; the by-hand
list afterward has a new row for `<disk>` with `type` `S`, `enable` false, `hour` `3`, `dayofmonth` `1`, `month` `1`,
`dayofweek` `*`, and the comment `mcp-test`, with or without the apply (the configuration database is written at
once, the apply only deploys it). The `smart_test` call before any apply is the point of **O-SMART-SCHEDULE-RUN**:
it either starts (`outcome: "started"`, the job ends `succeeded`, and a few minutes later the disk's self-test log
shows a short test run at that time) or fails, in which case record OMV's error and the `lines`. If it failed, run the
apply (`OMV_ALLOW_WRITES=1 mcp-server-omv call omv_apply_changes`, or the web interface's Apply) and repeat the
`omv_start_job` line: that is the fallback the tool's text names.

Finish by removing the schedule: in the web interface, Storage, S.M.A.R.T., Scheduled tests, delete the `mcp-test`
row and apply, then check that the by-hand list no longer has it and the banner is gone.

If `Smart.setScheduledTest` refuses a field, or the new row lacks one of `devicefile`, `type`, `enable`, `hour`,
`dayofmonth`, `month`, `dayofweek`, or `comment`, **O-SMART-SCHEDULE-SET** is contradicted: keep OMV's error or row.
If the set call applied anything on its own (no `smart` in the dirty modules, or the schedule's cron entry exists on
the NAS before an apply), that is a second finding for **O-SET-MARKS-DIRTY**. If `omv_start_job` cannot run the staged
schedule before the apply but can after it, **O-SMART-SCHEDULE-RUN** is contradicted as written (the claim is that it
can run before), and the tool's detail already says to apply first; if it cannot run it after the apply either, that
is a bug in this tool, not in the claim.

Confirms: **O-SMART-SCHEDULE-SET**, **O-SMART-SCHEDULE-RUN**.
from mcp.types import ElicitResult
from omv_mcp import server


async def confirm(context, params):
    print(params.message)
    return ElicitResult(action="accept", content={"confirm": input("Type yes to confirm: ").strip() == "yes"})


async def main(args):
    async with Client(server.mcp, elicitation_callback=confirm) as c:
        answer = await c.call_tool("omv_install_updates", args)
        if answer.is_error:
            print(answer.content[0].text)
            return
        result = answer.structured_content
        print(json.dumps({k: v for k, v in result.items() if k != "lines"}, indent=2))
        print("lines:", len(result.get("lines", [])))
        while result and result.get("outcome") == "running":
            await anyio.sleep(10)
            stop = await c.call_tool("omv_stop_job", {"job_id": result["job"]})
            print("stop refused:", stop.is_error)
            state = (await c.call_tool("omv_get_job", {"job_id": result["job"]})).structured_content
            if state["state"] != "running":
                print(json.dumps({k: v for k, v in state.items() if k != "lines"}, indent=2))
                break


anyio.run(main, json.loads(sys.argv[1]))
```

```sh
OMV_ALLOW_WRITES=1 python install-check.py '{"packages": ["P"]}'
mcp-server-omv call omv_list_updates
mcp-server-omv call omv_get_status
OMV_ALLOW_WRITES=1 python install-check.py '{}'
mcp-server-omv call omv_list_updates
mcp-server-omv call omv_get_status
```

Expected: the first run ends `installed` (or `running`, then `omv_get_job` shows `succeeded`), with `every_package:
false`, `packages: ["P"]`, apt's lines (`Reading package lists...`, `Setting up P ...`), and `reboot_required` true or
false. `P` is gone from `omv_list_updates` and the others are still there. If the job was still running after a
minute, `stop refused` printed `True`: `omv_stop_job` does not stop an install. The second run ends `installed` with
`every_package: true`, `omv_list_updates` then lists nothing, and `reboot_required` agrees with `omv_get_status`
(and with whether `/run/reboot-required` exists on the NAS). No `/tmp/bgstatus` path appears anywhere. Reboot the
NAS yourself afterwards if it asks; this server never does.

If either call answers with anything but a `/tmp/bgstatus...` path, if the named run upgrades anything but `P` and
what `P` depends on, if the unnamed run leaves upgradable packages behind with no error, or if `reboot_required` is
missing or disagrees with `omv_get_status`, **O-APT-UPGRADE** is contradicted: keep the output.

Only if an `openmediavault` (or plugin) upgrade is pending and you mean to install it: run the second line again with
that pending, and note how the job ended. If it ended `lost` or `failed` with a detail that says OMV's engine
restarted and points at `omv_list_updates` and `omv_get_status`, and those show the upgrade went through, record
**O-APT-UPGRADE-RESTART** as seen. If it ended `installed`, the engine restart did not cut the follow short: record
that, and leave the assumption `simulator-only` with a note. If the upgrade did not complete, keep the lines and
check `dpkg --audit` on the NAS.

Confirms: **O-APT-UPGRADE**, **O-APT-UPGRADE-RESTART**.
        listed = (await c.call_tool("omv_list_rsync_jobs", {})).structured_content
        print(json.dumps(listed, indent=2))
        if not args:
            return
        run = await c.call_tool("omv_run_rsync_job", args)
        print(json.dumps(run.structured_content, indent=2) if not run.is_error else run.content[0].text)
        result = run.structured_content or {}
        for _ in range(90):
            if result.get("outcome") != "running":
                break
            await anyio.sleep(2)
            result = (await c.call_tool("omv_get_job", {"job_id": result["job"]})).structured_content
            result["outcome"] = result["state"]
        print(json.dumps(result, indent=2))


anyio.run(main, json.loads(sys.argv[1]) if len(sys.argv) > 1 else {})
```

```sh
export OMV_HOST=nas.example.com OMV_SSH_KEY=~/.ssh/omv-mcp
python rsync-check.py
python rsync-check.py '{"job": "hw-check"}'
OMV_ALLOW_WRITES=1 python rsync-check.py '{"job": "hw-check"}'
OMV_ALLOW_WRITES=1 python rsync-check.py '{"job": "hw-check", "run_disabled": true}'
OMV_ALLOW_WRITES=1 python rsync-check.py '{"job": "HW-CHECK", "run_disabled": true}'
OMV_ALLOW_WRITES=1 python rsync-check.py '{"job": "hw-chec"}'
```

Type `yes` at each prompt; the sentence should say the job runs rsync as root and that `--delete` removes files at
the destination. Then make a change to the job in the
web interface (its comment, say) and do **not** apply it, and run the fourth line again; then apply or revert.

Expected: the list shows each job with `type` `local`, `push`, or `pull`, the shared folders by name, a remote end
(if any) with `user@host` masked, the schedule in words matching the web interface's, the comment, `options` matching
the job's check boxes, `deletes_at_destination` false for `hw-check`, and `extra_options_set`. No password, no extra
options text, and no `/tmp/bgstatus` path appears anywhere. With writes off the run is refused in one sentence naming
`OMV_ALLOW_WRITES=1`. With writes on, `hw-check` is refused as disabled; with `run_disabled` it runs and ends
`succeeded` (within 10 seconds, or `running` and then `succeeded` through `omv_get_job`), rsync's lines are in
`lines`, and the scratch folder now holds the copy. `HW-CHECK` finds the same job; `hw-chec` is refused and names the
jobs by uuid. With the unapplied change, the run is refused before anything is sent, saying the rsync changes are not
applied. Afterwards delete the job and the scratch folder's copy in the web interface, and apply.

If a field is named or shaped otherwise, the schedule in words does not match the web interface's, or a remote
address is not one of the three forms, **O-RSYNC-FIELDS** is contradicted: record the shape, never the values. If
`Rsync.execute` answers with anything but a `/tmp/bgstatus...` string, does not run a disabled job, or OMV's dirty
module is not named `rsync` (step 7's `omv_get_pending_changes` shows the name after the comment change), **O-RSYNC-EXECUTE** is
contradicted.

Confirms: **O-RSYNC-FIELDS**, **O-RSYNC-EXECUTE**.

## 17. Sleeping disks stay asleep: `Smart.getList` with `nocheck` (OMV 8.9.4 or later)

Needs step 3 to have passed, OMV **8.9.4 or later** (`omv_get_status` shows the version), and a **disk that spins
down**: a hard disk, not an SSD or a virtual disk, with a spin-down time set in the web interface (Storage, Disks,
Edit, Advanced power management and Spindown time) that you can wait out. Use a disk nothing is reading, such as a
data disk with no share in use. On OMV 7 or an older OMV 8 run only the last paragraph: it checks that `nocheck` does
no harm there. Nothing here changes the NAS's configuration, but some commands spin a disk up on purpose.

First put one disk to sleep and confirm it is. `<dev>` is its device file as step 3's `omv_list_disks` printed it.
Keep a second shell open on the NAS as an administrator (the `omv-mcp` account may run only `omv-rpc`, so every
`hdparm` below runs there, not over that account) and wait for the answer to be `standby`:

```sh
sudo hdparm -y <dev>
sudo hdparm -C <dev>
```

Expected: `drive state is:  standby`. If the disk wakes before you can ask, use a longer spin-down time or a quieter
disk; the rest of this step proves nothing about a disk that was awake. `hdparm -C` does not wake a disk, so use it
between calls to see what each one did. Then, from your machine, the raw call with the parameter:

```sh
SSH='ssh -o BatchMode=yes -i ~/.ssh/omv-mcp omv-mcp@nas.example.com --'
$SSH "sudo -n /usr/sbin/omv-rpc -u admin Smart getList '{\"start\":0,\"limit\":100,\"nocheck\":\"standby\"}'" | python -m json.tool
```

Then `sudo hdparm -C <dev>` on the NAS. Expected: the row of `<dev>` has `powermode` `STANDBY` (or `SLEEP`), an empty `temperature`, and an `overallstatus` of
`false`; every other row has a `powermode` (note the words an awake disk gets, for example `ACTIVE or IDLE`, and
keep them: the code shows them as given), and `hdparm -C` still says `standby`. Write down every key of the sleeping row and
the type of `overallstatus` and `temperature`; this step is about them. Then the same call without `nocheck`, which is
today's behaviour and **does** wake the disk (this proves the parameter was the reason in the call above):

```sh
$SSH "sudo -n /usr/sbin/omv-rpc -u admin Smart getList '{\"start\":0,\"limit\":100}'" | python -m json.tool
```

Expected: `powermode` is `UNKNOWN` on every row, the row of `<dev>` has a temperature and a status, and `hdparm -C` on the
NAS now says `active/idle`. Put the disk to sleep again with `hdparm -y` and check with `hdparm -C`. Then the server's view:

```sh
export OMV_HOST=nas.example.com OMV_SSH_KEY=~/.ssh/omv-mcp
mcp-server-omv call omv_list_disks
# on the NAS: sudo hdparm -C <dev>, still standby
mcp-server-omv call omv_get_status
# on the NAS: sudo hdparm -C <dev>, still standby, so the capability probe left it asleep too
mcp-server-omv call omv_list_disks wake_sleeping=true
# on the NAS: sudo hdparm -C <dev>, now active/idle
```

Expected for the first call: the sleeping disk has `power_mode` `STANDBY` (or `SLEEP`), `smart_monitored`, and no
`smart_status`, `temperature_c`, or `smart_unavailable`; the awake disks look as in step 3, with a `power_mode` of
their own; `notes` has one sentence naming the sleeping disk and saying `wake_sleeping` reads it anyway. Put the disk back to
sleep before `omv_get_status`: its capability probe is a `Smart.getList` with `nocheck`, so `hdparm -C` must still say
`standby` afterwards (each `mcp-server-omv call` is a new process, so the probe runs afresh). With `wake_sleeping=true` every disk shows its
temperature and status, there is no `power_mode` of `STANDBY` on any row, and the disk is awake afterwards.
`omv_get_disk_health device=<dev>` also spins the disk up; that is expected, and its description says so.

On OMV 7 or an older OMV 8: `omv_list_disks` must look exactly as in step 3, with no `power_mode` on any disk and no
note about sleeping disks, and the raw call with `nocheck` must answer without an error. If it is refused, note the
error's message: the server asks again without `nocheck` and puts a note in the answer saying so, and that retry is
decided from the words of the message, which have never been seen.

If `nocheck` is accepted but the disk is awake afterwards, a row has no `powermode`, a skipped row has other fields
than above (a temperature, or an `overallstatus` that is a string), or `powermode` on an awake disk is a word the
tool should treat as asleep, **O-SMART-NOCHECK is contradicted**: record the keys, types, and powermode words, never
serial numbers.

Confirms: **O-SMART-NOCHECK**.

**Observed (2026-12-22, OMV 8.8.1-1, a virtual machine with QEMU virtual disks; through the deployed server at commit
`7c4230a`).** Only the last part, for an OMV before 8.9.4. `omv_list_disks` answered with no `power_mode` on any disk, no
note about sleeping disks, and no note about a refused `nocheck`, so this OMV accepted the parameter; the answer with
`wake_sleeping=true` was the same. The raw call was not made by hand. Not seen: anything about a sleeping disk, which needs
OMV 8.9.4 or later and a disk that spins down. **O-SMART-NOCHECK** stays `simulator-only`.

---

## 18. DLNA: read, share a scratch folder, apply, and browse it (CHANGES THE NAS)

Needs the `openmediavault-minidlna` plugin installed, steps 4 and 7 to have passed, a DLNA client on the same network
(a TV, or VLC's Universal Plug'n'Play browser), and nothing waiting in the web interface's "Apply changes" banner. Make
a shared folder for this, `mcp-dlna`, and put one picture in it. DLNA has no login: put nothing private there, and do
this on a network you trust. MiniDLNA must have no extra options (`omv_set_dlna` refuses then).

```sh
export OMV_HOST=nas.example.com OMV_SSH_KEY=~/.ssh/omv-mcp OMV_ALLOW_WRITES=1
mcp-server-omv call omv_get_dlna
mcp-server-omv call omv_set_dlna enabled=true
mcp-server-omv call omv_create_dlna_share shared_folder=mcp-dlna content=images
mcp-server-omv call omv_get_pending_changes
```

Expected: the first call matches the web interface (enabled, running, name, port, interface, folders, and their
content). The next two say `staged` (or `unchanged` when already enabled and running), and pending lists `minidlna`.
The DLNA client does not show the folder yet. Then apply from the same kind of call, passing `modules` and
`staged_by_this_server` exactly as the pending changes showed them (each `call` is a new process, so the staged list
may be empty), or use an MCP client. Then:

```sh
mcp-server-omv call omv_get_dlna
mcp-server-omv call omv_list_shared_folders
```

Expected: `running` is true, `mcp-dlna` is listed with content `images` in both, and the DLNA client browses it and
shows the picture. To check the start of a stopped daemon, on the NAS as an administrator run `sudo systemctl stop
minidlna`, then `omv_get_dlna` (enabled, not running, with the note), `omv_set_dlna enabled=true` (staged, not
unchanged), apply, and `omv_get_dlna` again: running. Turn it off and on once with `omv_set_dlna`, applying each time,
and check the other settings in the web interface did not change. Finally remove the share in the web interface
(Services, MiniDLNA), apply, delete the scratch folder, and restore the enable switch to what it was.

If a field or its content word differs, **O-DLNA-LIST** is contradicted; if a set is refused, changes something else,
or takes effect before the apply, **O-DLNA-SET**; if the stopped daemon stays stopped, **O-DLNA-START**.

Confirms: **O-DLNA-LIST**, **O-DLNA-SET**, **O-DLNA-START**.

---

## Replacing the hand-built fixtures with your NAS's answers

`tests/fixtures/omv7/` and `omv8/` are hand-built from the OMV source (their README's index says so, one row per
file), and the tests run against them through `FakeRunner`. A hardware run can replace them with what a real NAS
answered. `mcp-server-omv doctor --dump DIR` writes the files in the fixtures' own format, so a recorded file can be
copied over the hand-built one of the same name.

Run 1 recorded the nine files and **staged none of them**: `Plugin.enumeratePlugins` and `Apt.enumerateUpgraded` show the
installed plugin set, `NFS.getSettings` the export's network and options, and the real `MdMgmt` answer is code 0, which
broke tests that simulated 404 until issue #36 was fixed (they now simulate code 0). Issue #42 recorded the storage and share reads on OMV 8.8.1 into `tests/fixtures/omv8-recorded/`, beside
the hand-built files, which keep the paths that NAS does not have. The one fixture changed is `omv8/System.noop.json` (a JSON string), by hand, from step 1.

1. **Record.** Step 2 runs `mcp-server-omv doctor --dump ./recorded`. It calls the reads in `DUMP_CALLS` (the
   system, plugin, and disk lists, every disk's `Smart.getList` row without waking a sleeping disk, the
   filesystems, the shared folders and their candidates, the SMB and NFS shares, and the optional services' probes),
   then `Smart.getInformation`, `getAttributes`, and `getSelfTestLogs` for one disk (a `GOOD` one if there is one),
   and writes `recorded/omv<major>/<Service>.<method>.json`, plus
   `.error.json` for a call OMV answered with an error (the "not found" error for a plugin the NAS lacks is exactly
   the fixture a test needs). Each file gets a `_source` line saying what recorded it, from which OMV version, and when.
2. **Read every file before it goes anywhere.** The scrubber replaces IP and MAC addresses with documentation
   placeholders (`192.0.2.x`, `00:00:5e:...`), serial numbers, WWNs, and `/dev/disk/by-id/` links (`disk-1`,
   `disk-2`), SSH keys, tokens and passwords, e-mail
   addresses (`user1@example.com`), and the host name (`nas`). It does not know what is personal in your data:
   shared folder names, share comments, filesystem labels, user names, mount points, and the list of installed
   plugins are kept as they are. Open each file in `vim`, and replace anything that says who you are or what you keep
   (a folder called after a family member, a label with a name in it) with something generic such as `media` or
   `backups`. Then run the check from step 2 again over the files you will commit:

   ```sh
   grep -rniE '([0-9]{1,3}\.){3}[0-9]{1,3}|@|ssh-(rsa|ed25519)' recorded/ | grep -v 'example.com\|192.0.2\|198.51.100\|203.0.113'
   ```

   It must print nothing. The repository is public, and so is its history: a name that reaches a commit stays.
3. **Copy, one file at a time, running the tests after each.**

   ```sh
   cp recorded/omv7/System.getInformation.json tests/fixtures/omv7/
   python -m pytest -q
   ```

   The tests assert what the hand-built NAS holds (four disks, three SMB shares, the md plugin on OMV 7 and not on
   OMV 8), so a file from a different NAS can fail tests that were right. For each failure, either change the
   expectation to what the recorded NAS has, in the same commit, or leave that fixture hand-built. Do not
   replace a fixture if it would remove the only test of a path (the md plugin present on `omv7/` and absent on
   `omv8/`, SMB disabled, no NFS): the recorded NAS may not have both, and the hand-built file keeps that path
   covered. `Smart.getList` is recorded with one row, so it will not replace the four-disk fixture unless you
   change the tests; keep the hand-built one and add nothing.
4. **Update the index.** In `tests/fixtures/README.md`, change the file's row from `hand-built, OMV 7.7.24 source`
   to `recorded from OMV <version> on <date>`, keeping the rest of the row true. `tests/test_runner.py` checks the
   index against the files.
5. **The calls the dump does not make.** Some of what steps 3 to 8 read (`Services.getStatus` and `SSH.get` among
   them) is not in `DUMP_CALLS`. Either add a line for it to `DUMP_CALLS` in `src/omv_mcp/doctor.py` (one entry
   per line, reads only, with its params; the policy allows only reads there), or capture it by hand from the
   step's `ssh` command and pass it through the same scrubber. Save this as `make-fixture.py` outside the repository:

   ```python
   import json, sys
   from datetime import date
   from pathlib import Path
   from omv_mcp.doctor import Scrubber

   service, method, version, out_dir = sys.argv[1:5]  # version as OMV prints it, e.g. 7.7.24
   document = json.load(sys.stdin)
   scrubber = Scrubber()
   scrubber.learn(document)
   body = scrubber.scrub(document)
   source = f"Recorded from OMV {version} on {date.today().isoformat()}; addresses, serial numbers, keys, and e-mail addresses scrubbed."
   doc = {"_source": source, **body} if isinstance(body, dict) else {"_source": source, "_result": body}
   path = Path(out_dir) / f"{service}.{method}.json"
   path.write_text(json.dumps(doc, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
   print(path)
   ```

   ```sh
   ssh -o BatchMode=yes -i ~/.ssh/omv-mcp omv-mcp@nas.example.com -- \
     "sudo -n /usr/sbin/omv-rpc -u admin Services getStatus '{}'" \
     | python make-fixture.py Services getStatus 7.7.24 recorded/omv7
   ```

   Then read and copy it as in steps 2 to 4. The write calls (`ShareMgmt.set`, `SMB.setShare`, `NFS.setShare`,
   `Config.applyChangesBg`, `Config.revertChanges`) and the job calls (`Apt.update`, `Exec.*`,
   `Smart.executeScheduledTest`) stay hand-built: the dump cannot make them, and their `_source` says so.
   `Rsync.getList` (step 16) is not in `DUMP_CALLS` either: the dump reads as an ordinary tool, and the policy
   refuses the job list to everything but the rsync tools, because it carries each job's password. Capture it by
   hand as above; the scrubber drops the `password` values, but replace every remote address (`src.uri`,
   `dest.uri`, `srcname`, and `destname` of a remote end) and every comment with placeholders such as
   `backup@offsite.example.com` before it goes anywhere. `Rsync.execute` stays hand-built like the other job calls.

---

## Which step confirms what

In run order. "Confidence before" is the registry's confidence in the claim, judged from its source; a note says what a
run needs to confirm it fully. "Run 1" is where the assumption stood after the run of 2026-12-01 and 2026-12-02 (the
registry's note says what was seen); `#n` is the issue that changes the code. Steps 9, 10, and 11 confirm no assumption.

| Assumption | Step | Confidence before | Run 1 | Notes |
| ---------- | ---- | ----------------- | ----- | ----- |
| `O-RPC-CLI` | 1 | medium | verified; claim corrected (`System.noop` prints a string) | exit codes and which stream carries what |
| `O-RPC-ERROR` | 1 | medium | verified; the code is always 0 | the error JSON shape on stderr |
| `O-SUDO` | 1 | medium | verified | `sudo -n` with the absolute path, no TTY; step 10 repeats it as the service user |
| `O-SECRET-KEYS` | 1 | low | partial: no secret-bearing row; `simulator-only` | secret fields carry one of the redactor's key names; the denied sensitive reads return secrets. Needs an rsync job, an rsync server module with a user, or a wireless interface on the NAS; with none, leave it `simulator-only` |
| `O-INFO-FIELDS` | 2 | medium | contradicted: `dirtyModules` is an object when dirty (#37) | the fields and types of `System.getInformation` (claim corrected; code fixed for #37, re-check pending) |
| `O-VERSION-STRING` | 2 | medium | verified on 8.2.7 and 8.8.1; OMV 7 not seen | the major is the digits before the first dot of `version` |
| `O-PLUGIN-LIST` | 2 | medium | partial: only the plugin-absent half; `simulator-only` | `Plugin.enumeratePlugins` shape; `openmediavault-md` provides MdMgmt |
| `O-404-MISSING` | 2 | medium | contradicted: every error is code 0 (#36) | a missing service or method is error code 0 with OMV's "not found" message (claim corrected; code fixed for #36, re-check pending); the probe methods exist when it is present |
| `O-DISK-FIELDS` | 3 | low | partial: by-id claim corrected and recorded (#42); `simulator-only` | `DiskMgmt.enumerateDevices` fields and the size in bytes |
| `O-SMART-FIELDS` | 3 | low | partial: virtual disks have no SMART data (#41, #42); `simulator-only` | `Smart` list, information, attribute, and self-test fields; `treshold` spelling |
| `O-FS-FIELDS` | 3 | medium | partial: `used` claim corrected and recorded (#42); `simulator-only` | `FileSystemMgmt.enumerateFilesystems` fields, size and available in bytes, `used` as a string, the unmounted case |
| `O-MD-PLUGIN` | 3 | medium | partial: no md plugin on this NAS; `simulator-only` | `MdMgmt.enumerateDevices` fields, and the service exists exactly with the plugin. A NAS without the md plugin confirms only the "not found" half; the fields need one with it |
| `O-SHARE-FIELDS` | 4 | medium | partial: unlabelled descriptions differ, rows have no `mode` (#42, #44); `simulator-only` | `ShareMgmt.getList` fields (device, absolute path, in use) and `getCandidates` `{uuid, description}` |
| `O-SMB-LIST` | 4 | medium | verified; SMB off not seen | `SMB.getShareList` fields and `SMB.getSettings` `enable` |
| `O-NFS-LIST` | 4 | medium | partial: one export only; `simulator-only` | `NFS.getShareList` fields and `NFS.getSettings` `enable`. Needs the NFS plugin and a share |
| `O-SERVICES-STATUS` | 5 | medium | contradicted: SMB is `samba` (#39) | `Services.getStatus` rows and the settings keys the allow-lists read (claim corrected; code fixed for #39, re-check pending) |
| `O-APT-LIST` | 5 | low | partial: `oldversion`, not `installedversion` (#43, read now, not re-run); `simulator-only` | `Apt.enumerateUpgraded` entries: `name`, `version`, maybe `installedversion`. Needs at least one upgradable package |
| `O-CATALOG` | 6 | low | contradicted: 8 methods of services the NAS has are not registered (#40) | every catalog line names a method the NAS registers (five lines removed and the script fixed for #40, re-check pending) |
| `O-SHARE-SET` | 7 | medium | partial: mode 775 only; `simulator-only` | `ShareMgmt.set` fields, the new-object uuid, the modes, and the directory created at call time |
| `O-SMB-SET-DEFAULTS` | 7 | medium | partial: defaults accepted and read back; meanings unchecked; `simulator-only` | `SMB.setShare`'s required fields and what this server's fixed defaults mean |
| `O-NFS-SET` | 7 | low | contradicted: an empty `extraoptions` is refused (#38) | `NFS.setShare` fields, the new-object `mntentref`, and `options` and `extraoptions` written as given. Needs the NFS plugin. Code fixed for #38; the NFS lines of 7.5 need a re-run |
| `O-DIRTY-MODULES` | 7 | medium | partial: shape is an object (#37); `simulator-only` | `configDirty` and `dirtyModules` follow staged changes and clear on apply or revert. Code fixed for #37; a re-run of step 7 with it can verify this |
| `O-APPLY` | 7 | medium | partial: success path only; `simulator-only` | `Config.applyChangesBg {modules: [], force: false}` as a job, its success and failure |
| `O-REVERT` | 7 | medium | verified | `Config.revertChanges {}` drops pending changes and leaves directories on disk |
| `O-SET-MARKS-DIRTY` | 7 | medium | partial: SMB seen, NFS not; `simulator-only` | the set calls only stage; nothing reaches a service before the apply |
| `O-BG-FILENAME` | 8 | medium | verified; claim narrowed to the two RPCs seen | a background RPC answers with a `/tmp/bgstatus...` path |
| `O-EXEC-OUTPUT` | 8 | medium | partial: no read with `pos` above 0, extra `pendingOutput` key; `simulator-only` | `Exec.getOutput`'s shape; a failed job is an RPC error |
| `O-EXEC-DELETES` | 8 | medium | verified; claim corrected (`isRunning` dropped) | the status file is gone after the read that reports the end |
| `O-EXEC-STOP` | 8 | low | partial: not shown that SIGTERM ended a running job; `simulator-only` | `Exec.stop` sends SIGTERM; what a read after it returns |
| `O-APT-UPDATE` | 8 | medium | partial: refusal on unapplied `apt` changes not seen; `simulator-only` | `Apt.update` is a background job and works with writes off |
| `O-SMART-EXECUTE` | 8 | medium | not run: no scheduled test, no SMART; `simulator-only` | `Smart.getScheduleList` fields and `executeScheduledTest` as a job. Needs a scheduled self-test |
| `O-PLUGIN-FIELDS` | 12 | low | not run; `simulator-only` | `Plugin.enumeratePlugins` rows: `version` (the repository's or the installed one), `oldversion` or `installedversion`, `shortdescription`, and `repository` or `section`. Needs at least one installed plugin, and an upgrade waiting to see `upgrade_available` |
| `O-USER-LIST` | 13 | medium | not run (added after run 1) | `UserMgmt.getUserList` and `getGroupList` list exactly the non-system accounts; `enumerateAllGroups` lists every group |
| `O-USER-FIELDS` | 13 | medium | not run (added after run 1) | `getUserList` row fields, `sshpubkeys` a list of key strings, no password field |
| `O-GROUP-FIELDS` | 13 | medium | not run (added after run 1) | `getGroupList` row fields; `comment` only for groups OMV made |
| `O-SSH-GROUP` | 13 | medium | not run (added after run 1) | `AllowGroups root _ssh`: SSH login is membership in `_ssh` |
| `O-SMART-SCHEDULE-SET` | 14 | low | not run: no disk with SMART data; `simulator-only` | `Smart.setScheduledTest` fields, the new-object uuid, the type letters, and the fixed time; staged and not applied. Needs a disk with SMART data |
| `O-SMART-SCHEDULE-RUN` | 14 | low | not run; `simulator-only` | `Smart.executeScheduledTest` runs a schedule that is staged and not applied, enabled or not. Needs a disk with SMART data |
| `O-APT-UPGRADE` | 15 | medium | not run (added after run 1) | `Apt.upgrade` takes no params and upgrades everything; `Apt.install {packages}` upgrades only those; both are background jobs. Needs at least two upgradable packages |
| `O-APT-UPGRADE-RESTART` | 15 | low | not run (added after run 1) | an `openmediavault` upgrade restarts OMV's engine and can cut the follow short. Needs an `openmediavault` or plugin upgrade pending |
| `O-RSYNC-FIELDS` | 16 | medium | not run (added after run 1) | `Rsync.getList` fields, the cron fields and their every-N flags, and the three remote address forms. A remote job is needed for the address half |
| `O-RSYNC-EXECUTE` | 16 | medium | not run (added after run 1) | `Rsync.execute {uuid}` as a job, a disabled job included, and its refusal while the `rsync` module is dirty |
| `O-SMART-NOCHECK` | 17 | medium | partial on 2026-12-22: 8.8.1 accepts `nocheck` and adds no `powermode`; `simulator-only` | `Smart.getList` with `nocheck: standby` skips a sleeping disk (`powermode`, empty `temperature`, `overallstatus` false) and leaves it asleep, and an older OMV ignores the parameter. Needs OMV 8.9.4 or later and a disk that spins down |
| `O-DLNA-LIST` | 18 | medium | not run (added after run 1) | `MiniDLNA.getSettings` and `getShareList` fields, the `mtype` letters, and the service name `minidlna`. Needs the MiniDLNA plugin |
| `O-DLNA-SET` | 18 | low | not run (added after run 1) | `setShare` and `setSettings` fields, and that they only stage |
| `O-DLNA-START` | 18 | low | not run (added after run 1) | an apply starts an enabled, stopped daemon even with unchanged settings |

## What to send back if something fails

Open an issue with the "Hardware report" template, and put in it:

- The OMV version and major, and which steps passed.
- The output of `mcp-server-omv check` and `mcp-server-omv doctor` (or `doctor --json`).
- For a failed step: the exact `mcp-server-omv call` line or `ssh` command you ran and its full output. For a field
  that was not as expected, the field name and its type, not its value.
- For step 1: `rpc-error.txt`, after reading it: the trace names files on the NAS.
- For step 1's secret-key check: the service, method, and key name only.
- The scrubbed files from `doctor --dump` (read them first, as in "Replacing the hand-built fixtures").
- For steps 10 and 11: the end of `/var/log/mcp-server-omv/server.log`, after reading it.

Never send a private key, the contents of the sudoers file or `authorized_keys`, a password, a real address, a serial
number, or a share name.
