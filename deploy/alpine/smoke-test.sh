#!/bin/sh
# CI: install and run the service in a stock python:3.12-alpine container, with no NAS configured.
# Proves the dependencies install on musl (cryptography and pydantic-core among them), the install layout and
# permissions, that an upgrade keeps the settings, the SSH key, known_hosts, and state, that OpenRC starts and
# stops the service, and that /healthz and one MCP call over HTTP (omv_get_status) answer.
#   docker run --rm -v "$PWD:/src" -w /src python:3.12-alpine sh deploy/alpine/smoke-test.sh
set -eux

# On failure, say where as a GitHub annotation (the job log isn't always at
# hand; annotations are), with the end of the service log if there is one.
report() {
	status=$?
	if [ "$status" != 0 ]; then
		tail_log=$(tail -n 30 "${STEP_LOG:-/var/log/mcp-server-omv/server.log}" 2>/dev/null | sed ':a;N;$!ba;s/%/%25/g;s/\n/%0A/g')
		echo "::error title=Alpine smoke test failed (exit $status)::last step: ${STEP:-?}%0A$tail_log"
	fi
}
trap report EXIT

PREFIX=/opt/mcp-server-omv
STATE=/var/lib/mcp-server-omv
ETC=/etc/mcp-server-omv
BIN=$PREFIX/venv/bin/mcp-server-omv

STEP='install'
apk add --no-cache openrc curl >/dev/null
sh deploy/alpine/install.sh /src

STEP='install layout'
[ "$(stat -c '%a %U' $STATE)" = "700 mcp-omv" ]
[ "$(stat -c '%a %U:%G' $ETC/env)" = "640 root:mcp-omv" ]
[ "$(stat -c '%a %U' $STATE/id_ed25519)" = "600 mcp-omv" ]
[ -s $STATE/id_ed25519.pub ]
[ "$(stat -c '%a %U' $STATE/known_hosts)" = "600 mcp-omv" ]
[ "$(stat -c '%a %U' $PREFIX/run.sh)" = "755 root" ]
[ -x /etc/init.d/mcp-server-omv ]
# The OpenSSH client the server shells out to is installed
ssh -V

STEP='seed what an upgrade must keep'
# What an operator has by now: edited settings, a recorded host key, a state file of the service's own.
# (The key is the one install.sh generated; an upgrade must not replace it.)
printf '%s\n' '# smoke-test setting an upgrade must keep' 'OMV_TIMEOUT=45' >>$ETC/env
printf '%s\n' 'nas.example.com ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAIsmoketestplaceholderplaceholderplaceholder' >>$STATE/known_hosts
echo 'state' >$STATE/state.db
chown mcp-omv:mcp-omv $STATE/state.db
kept() { (cd / && sha256sum $ETC/env $STATE/id_ed25519 $STATE/id_ed25519.pub $STATE/known_hosts $STATE/state.db; stat -c '%a %U:%G %n' $ETC/env $STATE/id_ed25519 $STATE/known_hosts $STATE/state.db); }
kept >/tmp/before

STEP='upgrade'
# Re-running install.sh must replace the code even though the version number hasn't changed
# (pip would otherwise keep the installed copy). Install a copy with a marker, then look for it.
cp -r /src /tmp/src2
echo '# smoke-test upgrade marker' >>/tmp/src2/src/omv_mcp/__init__.py
sh /tmp/src2/deploy/alpine/install.sh /tmp/src2
grep -q 'smoke-test upgrade marker' $PREFIX/venv/lib/python3*/site-packages/omv_mcp/__init__.py

STEP='upgrade keeps settings, key, known_hosts, and state'
kept >/tmp/after
diff /tmp/before /tmp/after
grep -q 'OMV_TIMEOUT=45' $ETC/env
# Only one key was ever made, and the upgrade's output must not have a second copy of it lying about
[ "$(ls $STATE | sort | tr '\n' ' ')" = "id_ed25519 id_ed25519.pub known_hosts state.db " ]

STEP='pytest on musl'
# The full test suite on musl, from the installed venv
$PREFIX/venv/bin/pip install --quiet "/src[dev]"
STEP_LOG=/tmp/pytest.log
cd /src
$PREFIX/venv/bin/pytest -q -p no:cacheprovider -rf >"$STEP_LOG" 2>&1 || { cat "$STEP_LOG"; false; }
tail -n 3 "$STEP_LOG"
cd /
STEP_LOG=''

STEP='service start'
# OpenRC in a container: it needs to believe it has booted, and that the
# network (which the service `need`s) is provided by the host
printf 'rc_sys="docker"\nrc_provide="loopback net"\n' >>/etc/rc.conf
mkdir -p /run/openrc && touch /run/openrc/softlevel
rc-service mcp-server-omv start
for _ in $(seq 50); do curl -fsS http://127.0.0.1:8710/healthz && break; sleep 0.2; done
rc-service mcp-server-omv status

STEP='running commit'
# Installed from a checkout, so install.sh stamped its HEAD (the copy from the upgrade step, same HEAD),
# and both health routes report it: the one under the MCP path is the one a tunnel reaches.
commit=$(git -c safe.directory=/src -C /src rev-parse HEAD)
[ "$(sed -n 1p $PREFIX/COMMIT)" = "$commit" ]
[ "$(stat -c '%a %U' $PREFIX/COMMIT)" = "644 root" ]
curl -fsS http://127.0.0.1:8710/omv/mcp/healthz | grep -q "\"commit\": \"$commit\""
curl -fsS http://127.0.0.1:8710/healthz | grep -q '"repo": "SDNick484/mcp-server-omv"'

STEP='service user'
# The process runs as the service user, not root. (busybox ps truncates user
# names to 8 characters, so ask /proc for the owner of the server's process.)
# shellcheck disable=SC2009
pid=$(ps -o pid,args | grep '[o]mv_mcp serve --http' | awk 'NR==1 {print $1}')
[ -n "$pid" ] && [ "$(stat -c %U "/proc/$pid")" = mcp-omv ]
# run.sh gave it the settings the SSH client needs (the state directory, and a known_hosts file in it) and
# the operator's env file was read. Only the service user may read its process's environment, so ask as it.
proc_env=$(su -s /bin/sh mcp-omv -c "tr '\\0' '\\n' </proc/$pid/environ")
echo "$proc_env" | grep -qx "OMV_SSH_KNOWN_HOSTS=$STATE/known_hosts"
echo "$proc_env" | grep -qx "OMV_CONFIG_DIR=$STATE"
echo "$proc_env" | grep -qx "OMV_TIMEOUT=45"

STEP='mcp over http'
# A real MCP session against the service: initialize, then omv_get_status. No NAS is configured, so the
# status must say so (and the call must succeed: an unconfigured server still answers).
URL=http://127.0.0.1:8710/omv/mcp
H='-H Content-Type:application/json -H Accept:application/json,text/event-stream'
# shellcheck disable=SC2086
SID=$(curl -fsS -D - -o /dev/null $H "$URL" -d '{"jsonrpc":"2.0","id":1,"method":"initialize","params":{"protocolVersion":"2025-06-18","capabilities":{},"clientInfo":{"name":"smoke","version":"0"}}}' \
	| tr -d '\r' | awk -F': ' 'tolower($1)=="mcp-session-id" {print $2}')
[ -n "$SID" ]
# shellcheck disable=SC2086
curl -fsS $H -H "mcp-session-id: $SID" "$URL" -d '{"jsonrpc":"2.0","method":"notifications/initialized"}' >/dev/null
# shellcheck disable=SC2086
out=$(curl -fsS $H -H "mcp-session-id: $SID" "$URL" -d '{"jsonrpc":"2.0","id":2,"method":"tools/call","params":{"name":"omv_get_status","arguments":{}}}')
echo "$out" | tail -c 600
echo "$out" | grep -q '\\"configured\\": *false\|"configured": *false'
echo "$out" | grep -q '"isError": *true' && false

STEP='service stop'
rc-service mcp-server-omv stop
cat /var/log/mcp-server-omv/server.log
echo "Alpine smoke test passed"
