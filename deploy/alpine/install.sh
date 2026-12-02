#!/bin/sh
# Install mcp-server-omv as an OpenRC service on Alpine (e.g. a Proxmox LXC).
# Same layout as the sibling servers' deploy/alpine, so they sit side by side.
#
#   sh deploy/alpine/install.sh [SOURCE]      # SOURCE: a checkout dir or a pip spec
#
# Layout (each part owned so the service can read its settings and change
# nothing else):
#   /opt/mcp-server-omv/venv       the code                      root:root          0755
#   /opt/mcp-server-omv/run.sh     the service command           root:root          0755
#   /opt/mcp-server-omv/COMMIT     the installed commit, if any  root:root          0644
#   /etc/mcp-server-omv/env        HTTP, Access, and NAS settings root:mcp-omv      0640
#   /var/lib/mcp-server-omv/       the service's own state       mcp-omv            0700
#       id_ed25519, .pub             the SSH key the server logs in to the NAS with (created once)
#       known_hosts                  the NAS's host key, recorded on first connection
#                                    (OMV_SSH_KNOWN_HOSTS; the SSH client writes it)
#   /var/log/mcp-server-omv/       server.log                    mcp-omv            0750
#   /etc/init.d/mcp-server-omv     the OpenRC script
# Re-running upgrades the code and keeps the settings, the SSH key, known_hosts, and everything else in the
# state directory: each is created only if it is missing, and never rewritten.
# The LXC needs TCP to the NAS's SSH port (22 unless you changed it). The NAS-side account is in the README.
# COMMIT (the SHA installed, and this repo) is what /healthz and /omv/mcp/healthz report; the default SOURCE
# is pinned to main's current commit first, so the stamp names what pip installed.
set -eu

SRC="${1:-git+https://github.com/SDNick484/mcp-server-omv}"
USER_NAME=mcp-omv
PREFIX=/opt/mcp-server-omv
ETC=/etc/mcp-server-omv
STATE=/var/lib/mcp-server-omv
LOG=/var/log/mcp-server-omv
HERE=$(cd "$(dirname "$0")" && pwd)

[ "$(id -u)" = 0 ] || { echo "run as root" >&2; exit 1; }

# python3 and its venv module; git for the default git+https source; the OpenSSH client (the server runs the
# system `ssh`, there is no SSH library) and ssh-keygen. Every compiled dependency ships a musl wheel, so no
# compiler is needed (the smoke test proves it in a stock Alpine container).
apk add --no-cache python3 py3-pip openrc git openssh-client-default openssh-keygen >/dev/null

if ! id "$USER_NAME" >/dev/null 2>&1; then
	addgroup -S "$USER_NAME"
	adduser -S -D -H -h "$STATE" -s /sbin/nologin -G "$USER_NAME" "$USER_NAME"
fi

# Which commit SOURCE is, worked out before pip (commit.sh, shared with the sibling servers)
. "$HERE/commit.sh"
REPO=SDNick484/mcp-server-omv
pinned=$(commit_source "$SRC" "$REPO")
SRC=$(printf '%s\n' "$pinned" | sed -n 1p)
COMMIT=$(printf '%s\n' "$pinned" | sed -n 2p)

python3 -m venv "$PREFIX/venv"
"$PREFIX/venv/bin/pip" install --quiet --upgrade pip
"$PREFIX/venv/bin/pip" install --quiet --upgrade "$SRC"
# Every commit can carry the same version number, so pip calls an installed copy "already satisfied"
# and keeps it: re-running this script would upgrade nothing. Reinstall the package itself (not its
# dependencies) so it always gets the code from SOURCE.
"$PREFIX/venv/bin/pip" install --quiet --force-reinstall --no-deps "$SRC"
# Only now that pip succeeded (set -e stops before this otherwise), so COMMIT never names code that isn't installed
write_commit "$PREFIX" "$COMMIT" "$REPO"
install -m 0755 "$HERE/run.sh" "$PREFIX/run.sh"

install -d -m 0750 -o root -g "$USER_NAME" "$ETC"
[ -e "$ETC/env" ] || install -m 0640 -o root -g "$USER_NAME" "$HERE/env.example" "$ETC/env"
install -d -m 0700 -o "$USER_NAME" -g "$USER_NAME" "$STATE"
install -d -m 0750 -o "$USER_NAME" -g "$USER_NAME" "$LOG"
install -m 0755 "$HERE/mcp-server-omv.initd" /etc/init.d/mcp-server-omv

AS_SERVICE="su -s /bin/sh $USER_NAME -c"
# The SSH key and the known_hosts file are created once, by the service user, and never replaced. Neither
# an existing key nor a key someone put there by hand (a lone .pub, say) is touched.
if [ ! -e "$STATE/id_ed25519" ] && [ ! -e "$STATE/id_ed25519.pub" ]; then
	$AS_SERVICE "ssh-keygen -q -t ed25519 -N '' -C mcp-server-omv -f $STATE/id_ed25519"
fi
[ -e "$STATE/known_hosts" ] || $AS_SERVICE "umask 077 && : >$STATE/known_hosts"

echo "Installed $("$PREFIX/venv/bin/mcp-server-omv" --version)."
if [ -r "$STATE/id_ed25519.pub" ]; then
	echo "The key this server logs in to the NAS with (put it in the NAS account's authorized_keys):"
	cat "$STATE/id_ed25519.pub"
fi
echo "Next: set OMV_HOST and the Access settings in $ETC/env (vim), then start:"
echo "  rc-update add mcp-server-omv default && rc-service mcp-server-omv start"
echo "  curl http://127.0.0.1:8719/omv/mcp/healthz"
