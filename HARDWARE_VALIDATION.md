# Hardware validation (OpenMediaVault)

This server has only been run against fixtures built from the OpenMediaVault source (7.7.24 and 8.8.1), never
against a real NAS, so every entry in `src/omv_mcp/assumptions.py` is `simulator-only`. This is the checklist for
confirming them. It is written to be run by a person with an agent walking them through it one step at a time: each
step says what to run, what to look for, and what to record. The steps are ordered so each one depends only on the
ones before it, and each names the assumptions it confirms (ids and sources in `src/omv_mcp/assumptions.py`).

| Steps | What | Changes the NAS? |
| ----- | ---- | ---------------- |
| 1 to 6 | first contact, status, storage, shares, services and updates, the `omv_rpc` reads and the method catalog | no |
| 7 | the write flow on a scratch shared folder: stage, revert, stage, apply, then remove it by hand | **yes**, needs `OMV_ALLOW_WRITES=1` |
| 8 | background jobs: a package index refresh, and a SMART self-test if one is scheduled | the refresh changes no configuration; a self-test runs on the disk |
| 9 | a spot check that the call policy refuses what it should | no |
| 10 and 11 | the Alpine service, then the remote endpoint behind Cloudflare Access | no |

Plan on about two hours. OMV 7 and OMV 8 are validated separately, so a run covers one major; a second NAS (or the
same one after an upgrade) is a second run. Keep the numbering if you edit this file: `doctor` points at step 1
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
`"hardware-contradicted"`, put what you saw in `note`, change the code so it no longer relies on the claim, and keep
the output. Set the same status in that assumption's row of the README's verification table in the same commit:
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

Expected: `None`, then `OmvRpcError OMV refused NoSuchService.getAnything (error <n>): <message>`, with no trace.

If the first command prints something other than `null`, or prints the result on stderr, **O-RPC-CLI is
contradicted**: keep the output. If the error is not that JSON shape, or is not on stderr, **O-RPC-ERROR is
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
`uptime` in seconds, `loadAverage` as `{"1min": ..., "5min": ..., "15min": ...}`, `memTotal`, `memFree`, `memUsed`, and
`memAvailable` in bytes, `configDirty`, `dirtyModules`, `rebootRequired`, and `availablePkgUpdates`.
`Plugin.enumeratePlugins` prints a list in which each plugin has a `name` and an `installed` flag, and
`openmediavault-md` is `installed: true` exactly when the RAID page exists in the web interface. The third command
prints an error whose `code` is `404`.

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
not end in error `404`, or a service you know is installed shows as absent, **O-404-MISSING** is contradicted: say
which probe.

Confirms: **O-INFO-FIELDS**, **O-VERSION-STRING**, **O-PLUGIN-LIST**, **O-404-MISSING**.

---

## 3. Storage: disks, SMART, filesystems, and RAID

Needs step 2 to have passed. First by hand, over the same ssh command as step 1, to see the answers the four
storage tools read. Keep the output and look it over before pasting it anywhere: it holds serial numbers, models,
and mount points. Use a disk that is in the list for `<dev>` (for example `/dev/sda`).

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
system disk. `Smart.getList` has `devicefile`, `devicemodel`, `temperature` in degrees Celsius, `overallstatus`
(`GOOD` for a healthy disk), and `monitor`. `getInformation` prints the disk's identity block, either as an
object or as text (note which). `getAttributes` prints rows with `id`, `attrname`, `value`, `worst`, `treshold`,
`whenfailed`, and `rawvalue`; `getSelfTestLogs` rows with `num`, `description`, `status`, `remaining`, and
`lifetime`. `enumerateFilesystems` has one object per filesystem with `devicefile`, `parentdevicefile`, `label`,
`type`, `mounted`, `mountpoint`, `size`, `used`, `available`, and `percentage`, and an external or USB drive
appears there with its usage once it is mounted. `MdMgmt enumerateDevices` prints a list of arrays (`devicefile`,
`level`, `size`, `state`, `devices`) when the md plugin is installed and a 404 error when it is not.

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

Confirms: **O-DISK-FIELDS**, **O-SMART-FIELDS**, **O-FS-FIELDS**, **O-MD-PLUGIN**.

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
after it. `SMB getSettings` and `NFS getSettings` each print `"enable": true` or `false` that matches the service's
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
Optional, and not read-only: it switches SMB off for a few minutes, so skip it on a NAS people are using. Turn
SMB off in the web interface (Services, SMB/CIFS, Settings, clear Enabled, Save, then Apply), run `omv_list_shares`
again, and expect `enabled: false` with a `detail` that says the service is installed but disabled, and the shares
still listed. Then switch it back on and Apply, and confirm `omv_list_shares` says `enabled: true` again. If you can,
also run `omv_list_shares` on a NAS where the NFS plugin is absent: expect `available: false`, a `detail` that says
so, and no error.

If a field above is missing or has another name, **O-SHARE-FIELDS**, **O-SMB-LIST**, or **O-NFS-LIST** is
contradicted (name the field and keep the output). If `getCandidates` descriptions do not start with the label and
name the device file, **O-SHARE-FIELDS** is contradicted: the write side's lookup of a filesystem by label or device
depends on it.

Confirms: **O-SHARE-FIELDS**, **O-SMB-LIST**, **O-NFS-LIST**.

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
`name`, `title`, `enabled`, and `running` (compare with the Services pages of the web interface). `SSH.get` prints an
object with `enable`, `port`, `permitrootlogin`, `tcpforwarding`, `compression`, `passwordauthentication`, and
`pubkeyauthentication` (and `extraoptions`). `Apt.enumerateUpgraded` prints a list whose entries have a `name` and a
`version`, and perhaps `installedversion`; it is empty when nothing is upgradable.

Then the server's view:

```sh
export OMV_HOST=nas.example.com OMV_SSH_KEY=~/.ssh/omv-mcp
mcp-server-omv call omv_list_services
mcp-server-omv call omv_list_services name=smb
mcp-server-omv call omv_list_services name=ssh
mcp-server-omv call omv_list_services name=nfs
mcp-server-omv call omv_list_services name=rsyncd
mcp-server-omv call omv_list_updates
mcp-server-omv call omv_list_updates limit=2
```

Expected: the first lists every service the web interface shows, with `enabled` and `running` matching it. Each named
call adds `settings` with only short values (booleans, numbers, `workgroup`, `loglevel`) matching the web interface,
and `extra_options_set` true exactly when the service has extra options; none of them shows `extraoptions`,
`serverstring`, or a host name. If a name is not the one the NAS uses (the rsync server may be `rsync`), the error
lists the names it does report: note them. `omv_list_updates` prints `count` equal to the web interface's update count
and `omv_get_status`'s `updates_available`, packages with `candidate_version` (and `installed_version` if OMV sends
it), `truncated` false, and a hint naming `omv_start_job`. With `limit=2`, `packages` holds two and `truncated` is
true when there are more. Nothing in this step changes the NAS.

If `Services.getStatus` fails for those parameters, or its entries lack `name`, `enabled`, or `running`, or a
settings object lacks the keys above, **O-SERVICES-STATUS is contradicted**: keep the output. If the update entries
have no `name` or `version`, or a different field names the installed version, **O-APT-LIST is contradicted**: say
which fields you saw.

Confirms: **O-SERVICES-STATUS**, **O-APT-LIST**.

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
service on the NAS is a file under `/usr/share/openmediavault/engined/rpc/` that names itself in `getName()` and
registers each method with `registerMethod("...")`. Run this with your own login on the NAS (any account that can
read that directory; the `omv-mcp` account is not needed), and the second command on the machine with this
checkout:

```sh
ssh you@nas.example.com 'for f in /usr/share/openmediavault/engined/rpc/*.inc; do
  s=$(grep -A2 "function getName" "$f" | grep -o "return \"[A-Za-z0-9]*\"" | grep -o "\"[A-Za-z0-9]*\"" | tr -d "\"")
  grep -o "registerMethod(\"[A-Za-z0-9]*\"" "$f" | sed "s/registerMethod(\"/$s./; s/\"$//"
done' | LC_ALL=C sort -u > live-methods.txt
python -c 'from omv_mcp import catalog; print("\n".join(catalog.names(8)))' | LC_ALL=C sort > catalog-methods.txt  # 7 on OMV 7
LC_ALL=C comm -23 catalog-methods.txt live-methods.txt
```

Expected: `live-methods.txt` has a few hundred `Service.method` lines, and `comm` prints only methods of services
your NAS does not have (`MdMgmt.*` without the md plugin). Methods that are on the NAS and not in the catalog are
fine: the catalog covers the services v1 touches, not all of OMV.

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

Expected: `False []` when the web interface shows no pending-changes banner. If it prints `True`, apply or revert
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
growing. `omv_get_pending_changes` shows `dirty: true`, those modules, and two `staged_by_this_server` lines. The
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
share defaults" table, with nothing in its extra options. The rest of the script: the same folder and the same SMB
share come back `unchanged`, the read-only SMB share is refused as a duplicate, and client `*` is refused because
`allow_any_client` is not set. Also run `mcp-server-omv call omv_list_shared_folders` and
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
`NFS.setShare` refuses the new-object `mntentref`, or the export's options are not exactly what the tool built,
**O-NFS-SET** is contradicted. If `configDirty` or `dirtyModules` does not follow the changes, **O-DIRTY-MODULES**
is contradicted. If the apply does not end as described, or leaves modules dirty after a success, **O-APPLY** is
contradicted (if you ever see an apply fail, record its `lines` and what `pending` showed after it). If the revert
fails without a filename, leaves modules dirty, or removes the directory, **O-REVERT** is contradicted. If any create
changes a running service before the apply (the share is visible from a client at the prompt), **O-SET-MARKS-DIRTY**
is contradicted.

Confirms: **O-SHARE-SET**, **O-SMB-SET-DEFAULTS**, **O-NFS-SET**, **O-DIRTY-MODULES**, **O-APPLY**, **O-REVERT**,
**O-SET-MARKS-DIRTY**.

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

Expected: each answer is `{"filename": ..., "pos": <n>, "output": "...", "running": true|false}`, with `pos` the
length of what has been printed so far. Once an answer says `running: false`, the next `getOutput` for the same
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

---

## 10. The Alpine service

Needs steps 1 and 2 to have passed. Run this in an Alpine Linux container or VM that is not the machine you have
used so far (a Proxmox LXC, say), as root there. It needs TCP to the NAS's SSH port. The service is the same server,
run by OpenRC as user `mcp-omv` on port 8719, with its settings in `/etc/mcp-server-omv/env` and its SSH key and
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
curl -fsS http://127.0.0.1:8719/healthz
curl -fsS http://127.0.0.1:8719/omv/mcp/healthz
```

Expected: `status` says started, and each `curl` prints JSON with `"status": "ok"` (and the installed `commit` and
`repo`). Now one real MCP session against the service, the way CI's smoke test does it, but with a NAS configured:

```sh
URL=http://127.0.0.1:8719/omv/mcp
H='-H Content-Type:application/json -H Accept:application/json,text/event-stream'
SID=$(curl -fsS -D - -o /dev/null $H "$URL" -d '{"jsonrpc":"2.0","id":1,"method":"initialize","params":{"protocolVersion":"2025-06-18","capabilities":{},"clientInfo":{"name":"check","version":"0"}}}' \
  | tr -d '\r' | awk -F': ' 'tolower($1)=="mcp-session-id" {print $2}')
curl -fsS $H -H "mcp-session-id: $SID" "$URL" -d '{"jsonrpc":"2.0","method":"notifications/initialized"}' >/dev/null
curl -fsS $H -H "mcp-session-id: $SID" "$URL" -d '{"jsonrpc":"2.0","id":2,"method":"tools/call","params":{"name":"omv_get_status","arguments":{}}}'
```

Expected: the answer has `"configured": true`, the NAS's OMV version and major (the same as step 2), and no `error`.
Then:

```sh
ls -l /var/lib/mcp-server-omv            # id_ed25519 and known_hosts are mode 600, owned by mcp-omv
cat /var/lib/mcp-server-omv/known_hosts  # one line for the NAS, added by the first call
sha256sum /etc/mcp-server-omv/env /var/lib/mcp-server-omv/id_ed25519 /var/lib/mcp-server-omv/known_hosts > /tmp/before
sh deploy/alpine/install.sh .            # an upgrade
sha256sum /etc/mcp-server-omv/env /var/lib/mcp-server-omv/id_ed25519 /var/lib/mcp-server-omv/known_hosts | diff /tmp/before - && echo kept
tail -n 30 /var/log/mcp-server-omv/server.log
```

Expected: the files are as listed, `known_hosts` holds the NAS's host key, the upgrade prints `kept`, and the log shows
the calls without a key, a password, or (addresses are masked by default) an IP address; a host name may appear.
Write down whether the log named the NAS. Then the unreachable case:

```sh
vim /etc/mcp-server-omv/env        # set OMV_HOST=nas.invalid
rc-service mcp-server-omv restart
# repeat the three curl lines of the MCP session above (a new session), then:
curl -i http://127.0.0.1:8719/healthz
vim /etc/mcp-server-omv/env        # put OMV_HOST back
rc-service mcp-server-omv restart
curl -fsS http://127.0.0.1:8719/healthz
```

Expected: with the bad host, `omv_get_status` still answers, with `error` saying the NAS could not be reached, and
`/healthz` returns `503` with `"status": "degraded"`; after you put the host back, `200` and `ok` again.

If a call as `mcp-omv` fails where step 1 passed from your machine, the usual causes are the key not in the NAS
account's `authorized_keys`, the container unable to reach the SSH port, or `known_hosts` not writable. This step
confirms no registry assumption; it checks the packaging and the service's own account.

Confirms: no registry assumption (it re-runs steps 1 and 2 as the service user, from a second machine).

---

## 11. The remote endpoint behind Cloudflare Access

Needs step 10 to have passed. The service answers on loopback in the container; this step publishes it through a
Cloudflare Tunnel with Cloudflare Access in front, and checks that the only way in is through Access. Placeholders
below: `mcp.example.com` (the public host name), `<team>.cloudflareaccess.com` (your Access team domain), `<aud tag>`
(the Access application's audience tag), and `you@example.com`. Real values live only in
`/etc/mcp-server-omv/env` (mode 0640) and the Cloudflare dashboard, never in the repository.

In Cloudflare Zero Trust: a tunnel whose public hostname `mcp.example.com` (path `/omv/mcp`) points at
`http://127.0.0.1:8719` (run `cloudflared` in the same container, or in host network mode beside it), and an Access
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
curl -i -H 'Cf-Connecting-IP: 203.0.113.7' http://127.0.0.1:8719/omv/mcp -H 'Content-Type: application/json' -d '{}'
curl -i http://127.0.0.1:8719/omv/mcp/healthz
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

---

## Replacing the hand-built fixtures with your NAS's answers

`tests/fixtures/omv7/` and `omv8/` are hand-built from the OMV source (their README's index says so, one row per
file), and the tests run against them through `FakeRunner`. A hardware run can replace them with what a real NAS
answered. `mcp-server-omv doctor --dump DIR` writes the files in the fixtures' own format, so a recorded file can be
copied over the hand-built one of the same name.

1. **Record.** Step 2 runs `mcp-server-omv doctor --dump ./recorded`. It calls the nine reads in `DUMP_CALLS`
   (`System.noop`, `System.getInformation`, `Plugin.enumeratePlugins`, and the optional services' probes:
   `MdMgmt.enumerateDevices`, `SMB.getSettings`, `NFS.getSettings`, `Rsyncd.getSettings`, `Smart.getList` with a page
   of one row, and `Apt.enumerateUpgraded`) and writes `recorded/omv<major>/<Service>.<method>.json`, plus
   `.error.json` for a call OMV answered with an error (a `404` for a plugin the NAS lacks is exactly the fixture a
   test needs). Each file gets a `_source` line saying what recorded it, from which OMV version, and when.
2. **Read every file before it goes anywhere.** The scrubber replaces IP and MAC addresses with documentation
   placeholders (`192.0.2.x`, `00:00:5e:...`), serial numbers and WWNs, SSH keys, tokens and passwords, e-mail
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
5. **The calls the dump does not make.** Everything steps 3 to 8 read (`DiskMgmt`, `Smart.getInformation` and the
   other `Smart` calls, `FileSystemMgmt`, `ShareMgmt`, `SMB.getShareList`, `NFS.getShareList`, `Services.getStatus`,
   `SSH.get`) is not in `DUMP_CALLS`. Either add a line for it to `DUMP_CALLS` in `src/omv_mcp/doctor.py` (one entry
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
     "sudo -n /usr/sbin/omv-rpc -u admin DiskMgmt enumerateDevices '{}'" \
     | python make-fixture.py DiskMgmt enumerateDevices 7.7.24 recorded/omv7
   ```

   Then read and copy it as in steps 2 to 4. The write calls (`ShareMgmt.set`, `SMB.setShare`, `NFS.setShare`,
   `Config.applyChangesBg`, `Config.revertChanges`) and the job calls (`Apt.update`, `Exec.*`,
   `Smart.executeScheduledTest`) stay hand-built: the dump cannot make them, and their `_source` says so.

---

## Which step confirms what

In run order. "Confidence before" is the registry's confidence in the claim, judged from its source; a note says what a
run needs to confirm it fully. Steps 9, 10, and 11 confirm no assumption.

| Assumption | Step | Confidence before | Notes |
| ---------- | ---- | ----------------- | ----- |
| `O-RPC-CLI` | 1 | medium | exit codes and which stream carries what |
| `O-RPC-ERROR` | 1 | medium | the error JSON shape on stderr |
| `O-SUDO` | 1 | medium | `sudo -n` with the absolute path, no TTY; step 10 repeats it as the service user |
| `O-SECRET-KEYS` | 1 | low | secret fields carry one of the redactor's key names; the denied sensitive reads return secrets. Needs an rsync job, an rsync server module with a user, or a wireless interface on the NAS; with none, leave it `simulator-only` |
| `O-INFO-FIELDS` | 2 | medium | the fields and types of `System.getInformation` |
| `O-VERSION-STRING` | 2 | medium | the major is the digits before the first dot of `version` |
| `O-PLUGIN-LIST` | 2 | medium | `Plugin.enumeratePlugins` shape; `openmediavault-md` provides MdMgmt |
| `O-404-MISSING` | 2 | medium | a missing service is error 404; the probe methods exist when it is present |
| `O-DISK-FIELDS` | 3 | low | `DiskMgmt.enumerateDevices` fields and the size in bytes |
| `O-SMART-FIELDS` | 3 | low | `Smart` list, information, attribute, and self-test fields; `treshold` spelling |
| `O-FS-FIELDS` | 3 | medium | `FileSystemMgmt.enumerateFilesystems` fields, usage in bytes, the unmounted case |
| `O-MD-PLUGIN` | 3 | medium | `MdMgmt.enumerateDevices` fields, and the service exists exactly with the plugin. A NAS without the md plugin confirms only the 404 half; the fields need one with it |
| `O-SHARE-FIELDS` | 4 | medium | `ShareMgmt.getList` fields (device, absolute path, in use) and `getCandidates` `{uuid, description}` |
| `O-SMB-LIST` | 4 | medium | `SMB.getShareList` fields and `SMB.getSettings` `enable` |
| `O-NFS-LIST` | 4 | medium | `NFS.getShareList` fields and `NFS.getSettings` `enable`. Needs the NFS plugin and a share |
| `O-SERVICES-STATUS` | 5 | medium | `Services.getStatus` rows and the settings keys the allow-lists read |
| `O-APT-LIST` | 5 | low | `Apt.enumerateUpgraded` entries: `name`, `version`, maybe `installedversion`. Needs at least one upgradable package |
| `O-CATALOG` | 6 | low | every catalog line names a method the NAS registers |
| `O-SHARE-SET` | 7 | medium | `ShareMgmt.set` fields, the new-object uuid, the modes, and the directory created at call time |
| `O-SMB-SET-DEFAULTS` | 7 | medium | `SMB.setShare`'s required fields and what this server's fixed defaults mean |
| `O-NFS-SET` | 7 | low | `NFS.setShare` fields, the new-object `mntentref`, and `options` written as given. Needs the NFS plugin |
| `O-DIRTY-MODULES` | 7 | medium | `configDirty` and `dirtyModules` follow staged changes and clear on apply or revert |
| `O-APPLY` | 7 | medium | `Config.applyChangesBg {modules: [], force: false}` as a job, its success and failure |
| `O-REVERT` | 7 | medium | `Config.revertChanges {}` drops pending changes and leaves directories on disk |
| `O-SET-MARKS-DIRTY` | 7 | medium | the set calls only stage; nothing reaches a service before the apply |
| `O-BG-FILENAME` | 8 | medium | a background RPC answers with a `/tmp/bgstatus...` path |
| `O-EXEC-OUTPUT` | 8 | medium | `Exec.getOutput`'s shape; a failed job is an RPC error |
| `O-EXEC-DELETES` | 8 | medium | the status file is gone after the read that reports the end |
| `O-EXEC-STOP` | 8 | low | `Exec.stop` sends SIGTERM; what a read after it returns |
| `O-APT-UPDATE` | 8 | medium | `Apt.update` is a background job and works with writes off |
| `O-SMART-EXECUTE` | 8 | medium | `Smart.getScheduleList` fields and `executeScheduledTest` as a job. Needs a scheduled self-test |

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
