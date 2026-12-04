#!/bin/sh
# What the OpenRC service runs (as user mcp-omv). Loads the environment file, then
# replaces itself with the server, so supervise-daemon watches the server process
# itself. Run it by hand to see exactly what the service does:
#   su -s /bin/sh mcp-omv -c /opt/mcp-server-omv/run.sh
# (or /opt/mcp-server-omv/current/run.sh under ha-deploy's release mode)
set -eu
ENV_FILE="${MCP_OMV_ENV:-/etc/mcp-server-omv/env}"
if [ -r "$ENV_FILE" ]; then
	set -a  # export every variable the file sets
	# shellcheck disable=SC1090
	. "$ENV_FILE"
	set +a
fi
export OMV_CONFIG_DIR="${OMV_CONFIG_DIR:-/var/lib/mcp-server-omv}"
# ssh records the NAS's host key here, in the state directory, not in a home directory the service lacks
export OMV_SSH_KNOWN_HOSTS="${OMV_SSH_KNOWN_HOSTS:-/var/lib/mcp-server-omv/known_hosts}"
# MCP_SERVE_ARGS is split into words on purpose (e.g. "--dry-run --no-redact")
# shellcheck disable=SC2086
# The venv beside this script: /opt/mcp-server-omv/venv after install.sh, or the release's own under
# ha-deploy's release mode, where this is /opt/mcp-server-omv/current/run.sh (a link to the running
# release, hence readlink). `python -m`, not the venv's mcp-server-omv script: that script names the
# interpreter by the path the venv was built at, and a release is built in one place and run from another.
here=$(dirname "$(readlink -f "$0")")
exec "$here/venv/bin/python" -m omv_mcp serve --http ${MCP_SERVE_ARGS:-}
