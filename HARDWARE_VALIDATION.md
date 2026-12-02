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

Finally record fixtures, so the tests run against your NAS:

```sh
mcp-server-omv doctor --dump ./recorded
ls recorded/omv*/
grep -rniE '([0-9]{1,3}\.){3}[0-9]{1,3}|@|ssh-(rsa|ed25519)' recorded/ | grep -v 'example.com\|192.0.2\|198.51.100\|203.0.113'
```

Expected: one `<Service>.<method>.json` per call, plus `.error.json` for a probe OMV answered with an error, and the
`grep` prints nothing (no address, key, or e-mail address survived the scrubbing). Read the files before you share
them; the fixtures README says where they go. If the grep finds something, that is a bug in `doctor.py`'s scrubber:
report which line, with the value replaced by its shape.

If `version` is missing or its major is not 7 or 8, **O-VERSION-STRING** is contradicted (or the NAS is not
supported). If a field in the `System.getInformation` list above is missing or has another type, **O-INFO-FIELDS** is
contradicted: keep the output. If `Plugin.enumeratePlugins` is not a list with `name` and `installed`, or
`doctor` says the plugin list could not be read, **O-PLUGIN-LIST** is contradicted. If the missing-service call does
not end in error `404`, or a service you know is installed shows as absent, **O-404-MISSING** is contradicted: say
which probe.

Confirms: **O-INFO-FIELDS**, **O-VERSION-STRING**, **O-PLUGIN-LIST**, **O-404-MISSING**.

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
## 4. Shared folders, SMB shares, and NFS shares

Needs step 2 to have passed. Read-only. Have at least one shared folder with an SMB share, and if you can, one NFS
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
mcp-server-omv call omv_list_shared_folders
mcp-server-omv call omv_list_shares
```

Expected: `omv_list_shared_folders` has one entry per folder in the web interface's Shared Folders page, with the right
`relative_path`, `path`, `filesystem.device`, and a `filesystem.description` that matches `getCandidates`. Every SMB
and NFS share appears under the folder it exports, an SMB entry's `enabled` matches the share's checkbox, and a
folder with no share has both lists empty. `omv_list_shares` has `available: true` and the right `enabled` for each
service, and each share's `guest`, `read_only`, `browseable`, NFS `client`, and `options` match the web interface.
Then stop the SMB service in the web interface (do not apply anything else), run `omv_list_shares` again, and expect
`enabled: false` with a `detail` that says the service is installed but disabled, and the shares still listed.
If you can, run it on a NAS where the NFS plugin is absent: expect `available: false`, a `detail` that says so, and no
error.

If a field above is missing or has another name, **O-SHARE-FIELDS**, **O-SMB-LIST**, or **O-NFS-LIST** is
contradicted (name the field and keep the output). If `getCandidates` descriptions do not start with the label and
name the device file, **O-SHARE-FIELDS** is contradicted: the write side's lookup of a filesystem by label or device
depends on it.

Confirms: **O-SHARE-FIELDS**, **O-SMB-LIST**, **O-NFS-LIST**.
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
## 6. Background jobs

Needs step 1 to have passed. First by hand, to see OMV's background pattern without this server in the way. The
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
    async with Client(server.mcp) as c:
        started = (await c.call_tool("omv_start_job", args)).structured_content
        print(json.dumps(started, indent=2))
        if not started or "job" not in started:
            return
        job = {"job_id": started["job"]}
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
OMV_ALLOW_WRITES=1 python jobs-check.py '{"kind": "smart_test"}'
OMV_ALLOW_WRITES=1 python jobs-check.py '{"kind": "smart_test", "target": "/dev/sdX", "test": "short"}'
```

For the SMART lines, create a short self-test schedule for a disk you do not mind testing first (Storage, S.M.A.R.T.,
Scheduled tests in the web interface), and put that disk in place of `/dev/sdX`.

Expected: `refresh_updates` works with `OMV_ALLOW_WRITES` unset, starts with `outcome: "started"` and a `job` id, and
ends `succeeded` with `apt-get update` lines (`Hit:` or `Get:` lines, then `Reading package lists...`) in `lines`;
no `/tmp/bgstatus` path appears anywhere in the output. `smart_test` without a target refuses and lists the scheduled
tests as `<device> <type>`, the one you created among them. With the target it starts, ends `succeeded`, and a few
minutes later the disk's self-test log (the web interface's S.M.A.R.T. device details) shows a short test run at that
time.

If `Apt.update` or `Smart.executeScheduledTest` answers with anything but a `/tmp/bgstatus...` string,
**O-BG-FILENAME** is contradicted: keep the answer. If `getOutput` answers in another shape, or `pos` is not the
length printed so far, **O-EXEC-OUTPUT** is contradicted. If `getOutput` still answers after it has said
`running: false`, **O-EXEC-DELETES** is contradicted (that is harmless here; record it). If `Exec.stop` fails, or
the job goes on running after it, **O-EXEC-STOP** is contradicted; the `getOutput` after it is the part this server
only guesses, so record what it did either way. If `refresh_updates` fails with writes off, or OMV refuses
`Apt.update` for any reason but pending `apt` changes, **O-APT-UPDATE** is contradicted. If the scheduled tests are
missing from the refusal, have other fields than `uuid`, `devicefile`, and `type` `S`/`L`/`C`/`O`, or the test does
not show in the disk's log, **O-SMART-EXECUTE** is contradicted.

Confirms: **O-BG-FILENAME**, **O-EXEC-OUTPUT**, **O-EXEC-DELETES**, **O-EXEC-STOP**, **O-APT-UPDATE**,
**O-SMART-EXECUTE**.
## 7. The escape hatch and the method catalog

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

## 8. Shares, write side, and two-phase apply

Needs steps 4 and 6 to have passed. This step changes the NAS: use a filesystem you can write a test folder to, and
names nothing else uses (`mcp-test` and `mcp-test2` below). The server cannot delete anything, so the cleanup at
the end is done in the web interface. First by hand, the pending state the tools read:

```sh
ssh -o BatchMode=yes -i ~/.ssh/omv-mcp omv-mcp@nas.example.com -- \
  "sudo -n /usr/sbin/omv-rpc -u admin System getInformation '{}'" \
  | python -c 'import json, sys; i = json.load(sys.stdin); print(i["configDirty"], i["dirtyModules"])'
```

Expected: `False []` when the web interface shows no pending-changes banner.

Then dry run, which must send no write:

```sh
export OMV_HOST=nas.example.com OMV_SSH_KEY=~/.ssh/omv-mcp
mcp-server-omv call omv_create_shared_folder name=mcp-test filesystem=<label>
OMV_ALLOW_WRITES=1 OMV_DRY_RUN=1 mcp-server-omv call omv_create_shared_folder name=mcp-test filesystem=<label>
```

Expected: the first is refused in one sentence naming `OMV_ALLOW_WRITES=1`; the second answers `outcome: "dry_run"`
and the web interface shows no new folder and no banner. Use the label `omv_list_filesystems` shows for `<label>`.

The rest runs in one process, because the staged-change list and the apply job are kept in memory, and because
`omv_apply_changes` asks for confirmation. Save this as `changes-check.py` outside the repository and run it with
the repository's venv; it prints each answer and asks you to type `yes` before the apply:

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

```sh
export OMV_ALLOW_WRITES=1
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

Put your LAN's network in place of `192.0.2.0/24`. Expected, in order: the folder is `staged`, its `detail` says
the directory was created on disk now, and before anything is applied the web interface's Shared Folders page lists
`mcp-test` and the directory exists under the filesystem's mount point. Run the `System getInformation` command
above at this point: `True` and a non-empty module list. The SMB and NFS shares are `staged`, each `pending` growing;
note the module names. `omv_get_pending_changes` shows `dirty: true`, those modules, and three
`staged_by_this_server` lines. The apply asks for confirmation, then answers `outcome: "applied"` with OMV's output
in `lines` and `pending` empty; the web interface's banner is gone and `omv_get_pending_changes` shows nothing
staged. Then: the same folder and the same SMB share are `unchanged`, the read-only SMB share is refused as a
duplicate, and client `*` is refused because `allow_any_client` is not set. Finally check from a client:
`smbclient -L nas.example.com -N` (or the Network view of a file manager) lists `mcp-test`, `showmount -e
nas.example.com` lists the export for your network, and the share's settings in the web interface (SMB/CIFS,
Shares, edit `mcp-test`) match the README's "SMB share defaults" table, with nothing in its extra options.

Then a revert:

```sh
python changes-check.py '[
  ["omv_create_shared_folder", {"name": "mcp-test2", "filesystem": "<label>"}],
  ["omv_get_pending_changes", {}],
  ["omv_revert_changes", {}],
  ["omv_get_pending_changes", {}]
]'
```

Expected: the revert answers `outcome: "reverted"`, `dropped_modules` lists what was pending, `dropped_staged` the
one `mcp-test2` line, and its `detail` says directories stay on disk. The web interface no longer lists `mcp-test2`
and shows no banner, but the `mcp-test2` directory is still under the mount point. `mcp-test` and its shares are
untouched.

Clean up in the web interface: delete the SMB and NFS shares of `mcp-test`, then the shared folder, apply, and
remove the `mcp-test` and `mcp-test2` directories on the NAS.

If `ShareMgmt.set` refuses the params, does not create the directory at call time, or rejects one of the modes
listed in `MODES`, **O-SHARE-SET** is contradicted. If `SMB.setShare` refuses for a missing field (OMV names it), or
a default does not mean what the README says, **O-SMB-SET-DEFAULTS** is contradicted: keep the error. If
`NFS.setShare` refuses the new-object `mntentref`, or the export's options are not exactly what the tool built,
**O-NFS-SET** is contradicted. If `configDirty` or `dirtyModules` does not follow the changes, **O-DIRTY-MODULES**
is contradicted. If the apply does not end as described, or leaves modules dirty after a success, **O-APPLY** is
contradicted (if you ever see an apply fail, record its `lines` and what `pending` showed after it). If the revert
fails without a filename, leaves modules dirty, or removes the directory, **O-REVERT** is contradicted. If any create
changes a running service before the apply (the SMB share is visible from a client before `omv_apply_changes`),
**O-SET-MARKS-DIRTY** is contradicted.

Confirms: **O-SHARE-SET**, **O-SMB-SET-DEFAULTS**, **O-NFS-SET**, **O-DIRTY-MODULES**, **O-APPLY**, **O-REVERT**,
**O-SET-MARKS-DIRTY**.

---

## Which step confirms what

| Assumption | Step | Confidence before | Notes |
| ---------- | ---- | ----------------- | ----- |
| `O-RPC-CLI` | 1 | medium | exit codes and which stream carries what |
| `O-RPC-ERROR` | 1 | medium | the error JSON shape on stderr |
| `O-SUDO` | 1 | medium | `sudo -n` with the absolute path, no TTY |
| `O-INFO-FIELDS` | 2 | medium | the fields and types of `System.getInformation` |
| `O-VERSION-STRING` | 2 | medium | the major is the digits before the first dot of `version` |
| `O-PLUGIN-LIST` | 2 | medium | `Plugin.enumeratePlugins` shape; `openmediavault-md` provides MdMgmt |
| `O-404-MISSING` | 2 | medium | a missing service is error 404; the probe methods exist when it is present |
| `O-SERVICES-STATUS` | 5 | medium | `Services.getStatus` rows and the settings keys the allow-lists read |
| `O-APT-LIST` | 5 | low | `Apt.enumerateUpgraded` entries: `name`, `version`, maybe `installedversion` |
| `O-SHARE-FIELDS` | 4 | medium | `ShareMgmt.getList` fields (device, absolute path, in use) and `getCandidates` `{uuid, description}` |
| `O-SMB-LIST` | 4 | medium | `SMB.getShareList` fields and `SMB.getSettings` `enable` |
| `O-NFS-LIST` | 4 | medium | `NFS.getShareList` fields and `NFS.getSettings` `enable` |
| `O-DISK-FIELDS` | 3 | low | `DiskMgmt.enumerateDevices` fields and the size in bytes |
| `O-SMART-FIELDS` | 3 | low | `Smart` list, information, attribute, and self-test fields; `treshold` spelling |
| `O-FS-FIELDS` | 3 | medium | `FileSystemMgmt.enumerateFilesystems` fields, usage in bytes, the unmounted case |
| `O-MD-PLUGIN` | 3 | medium | `MdMgmt.enumerateDevices` fields, and the service exists exactly with the plugin |
| `O-BG-FILENAME` | 6 | medium | a background RPC answers with a `/tmp/bgstatus...` path |
| `O-EXEC-OUTPUT` | 6 | medium | `Exec.getOutput`'s shape; a failed job is an RPC error |
| `O-EXEC-DELETES` | 6 | medium | the status file is gone after the read that reports the end |
| `O-EXEC-STOP` | 6 | low | `Exec.stop` sends SIGTERM; what a read after it returns |
| `O-APT-UPDATE` | 6 | medium | `Apt.update` is a background job and works with writes off |
| `O-SMART-EXECUTE` | 6 | medium | `Smart.getScheduleList` fields and `executeScheduledTest` as a job |
| `O-SECRET-KEYS` | 1 | low | secret fields carry one of the redactor's key names; the denied sensitive reads return secrets |
| `O-SHARE-SET` | 8 | medium | `ShareMgmt.set` fields, the new-object uuid, the modes, and the directory created at call time |
| `O-SMB-SET-DEFAULTS` | 8 | medium | `SMB.setShare`'s required fields and what this server's fixed defaults mean |
| `O-NFS-SET` | 8 | low | `NFS.setShare` fields, the new-object `mntentref`, and `options` written as given |
| `O-DIRTY-MODULES` | 8 | medium | `configDirty` and `dirtyModules` follow staged changes and clear on apply or revert |
| `O-APPLY` | 8 | medium | `Config.applyChangesBg {modules: [], force: false}` as a job, its success and failure |
| `O-REVERT` | 8 | medium | `Config.revertChanges {}` drops pending changes and leaves directories on disk |
| `O-SET-MARKS-DIRTY` | 8 | medium | the set calls only stage; nothing reaches a service before the apply |
| `O-CATALOG` | 7 | low | every catalog line names a method the NAS registers |
