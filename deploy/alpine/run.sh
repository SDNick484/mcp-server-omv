#!/bin/sh
# What the OpenRC service runs (as user mcp-omv). Loads the environment file, then
# replaces itself with the server, so supervise-daemon watches the server process
# itself. Run it by hand to see exactly what the service does:
#   su -s /bin/sh mcp-omv -c /opt/mcp-server-omv/run.sh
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
exec /opt/mcp-server-omv/venv/bin/mcp-server-omv serve --http ${MCP_SERVE_ARGS:-}
