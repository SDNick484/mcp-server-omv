"""The Alpine service files and the release workflow.

The install, the upgrade that keeps what is the operator's, OpenRC, /healthz and an MCP call over HTTP are proven
by deploy/alpine/smoke-test.sh (CI's `alpine` job, in a stock python:3.12-alpine container). These tests cover
what that cannot cheaply: the files are OpenRC and never systemd, the settings template holds placeholders only
and every name in it is one the server reads, and release.yml publishes only on a version tag.
"""

from __future__ import annotations

import re
import shutil
import subprocess
from pathlib import Path

import pytest

from omv_mcp import cli, remote
from omv_mcp.config import SETTINGS_ENV, load_settings

ROOT = Path(__file__).parent.parent
ALPINE = ROOT / "deploy" / "alpine"
SCRIPTS = ("install.sh", "run.sh", "smoke-test.sh", "commit.sh")
SH = shutil.which("sh")

# Names the service's environment file may set besides the OMV_* settings: the shared HTTP and Access ones.
HTTP_NAMES = {
    "MCP_HTTP_BIND",
    "MCP_HTTP_PORT",
    "MCP_HTTP_PATH",
    "MCP_PUBLIC_HOSTS",
    "MCP_ALLOWED_EMAILS",
    "MCP_ALLOWED_SERVICE_TOKENS",
    "MCP_AUTOMATION_TIERS",
    "MCP_SERVE_ARGS",
    "CF_ACCESS_TEAM_DOMAIN",
    "CF_ACCESS_AUD",
}


def alpine(name: str) -> str:
    return (ALPINE / name).read_text()


def env_lines(*, commented: bool) -> list[tuple[str, str]]:
    """(name, value) for the template's live settings, or for its commented-out examples."""
    prefix = "#" if commented else ""
    return re.findall(rf"^{prefix}([A-Z][A-Z0-9_]*)=(\S*)", alpine("env.example"), re.M)


# --- OpenRC, never systemd ----------------------------------------------------------------------
def test_the_service_script_is_openrc():
    initd = alpine("mcp-server-omv.initd")
    assert initd.startswith("#!/sbin/openrc-run\n")
    assert 'command="/opt/mcp-server-omv/run.sh"' in initd
    assert 'command_user="mcp-omv:mcp-omv"' in initd
    assert 'supervisor="supervise-daemon"' in initd
    assert "depend()" in initd and "need net" in initd


def test_nothing_in_the_repository_is_a_systemd_unit():
    assert not [p for p in ROOT.rglob("*.service") if ".venv" not in p.parts and ".git" not in p.parts]
    for name in (*SCRIPTS, "mcp-server-omv.initd", "env.example"):
        text = alpine(name).lower()
        assert "systemd" not in text and "systemctl" not in text, name


def test_the_service_files_agree_on_names_and_paths():
    install, initd, run = alpine("install.sh"), alpine("mcp-server-omv.initd"), alpine("run.sh")
    for text in (install, initd, run):
        assert "mcp-server-harmony" not in text and "harmony" not in text.lower()
    assert "USER_NAME=mcp-omv" in install
    assert "PREFIX=/opt/mcp-server-omv" in install and "STATE=/var/lib/mcp-server-omv" in install
    assert "ETC=/etc/mcp-server-omv" in install
    assert '"$HERE/mcp-server-omv.initd" /etc/init.d/mcp-server-omv' in install
    assert "/opt/mcp-server-omv/venv/bin/mcp-server-omv serve --http" in run
    assert 'directory="/var/lib/mcp-server-omv"' in initd
    assert "/etc/mcp-server-omv/env" in run
    assert "openssh-client-default" in install


def test_the_ssh_settings_run_sh_provides_are_real_settings():
    run = alpine("run.sh")
    assert 'export OMV_CONFIG_DIR="${OMV_CONFIG_DIR:-/var/lib/mcp-server-omv}"' in run
    assert 'export OMV_SSH_KNOWN_HOSTS="${OMV_SSH_KNOWN_HOSTS:-/var/lib/mcp-server-omv/known_hosts}"' in run
    assert "OMV_SSH_KNOWN_HOSTS" in SETTINGS_ENV


@pytest.mark.skipif(SH is None, reason="needs a POSIX sh")
@pytest.mark.parametrize("name", SCRIPTS)
def test_the_shell_scripts_parse(name):
    assert SH is not None
    done = subprocess.run([SH, "-n", str(ALPINE / name)], capture_output=True, text=True, check=False)
    assert done.returncode == 0, done.stderr


def test_the_scripts_are_executable():
    for name in ("install.sh", "run.sh", "smoke-test.sh", "mcp-server-omv.initd"):
        assert (ALPINE / name).stat().st_mode & 0o111, name


# --- an upgrade never replaces what is the operator's ---------------------------------------------
def test_install_creates_settings_key_and_known_hosts_only_when_missing():
    install = alpine("install.sh")
    assert '[ -e "$ETC/env" ] || install -m 0640 -o root -g "$USER_NAME" "$HERE/env.example" "$ETC/env"' in install
    assert 'if [ ! -e "$STATE/id_ed25519" ] && [ ! -e "$STATE/id_ed25519.pub" ]; then' in install
    assert '[ -e "$STATE/known_hosts" ] ||' in install
    # Nothing in the installer removes or truncates state or settings.
    code = "\n".join(line.split("#", 1)[0] for line in install.splitlines())
    assert not re.search(r"\brm\b|\btruncate\b|\bmv\b|\bcp\b", code)
    assert code.count(">$STATE") == 1  # the one redirect, behind the known_hosts -e guard


def test_the_smoke_test_checks_an_upgrade_keeps_them():
    smoke = alpine("smoke-test.sh")
    for part in ("$ETC/env", "$STATE/id_ed25519", "$STATE/known_hosts", "$STATE/state.db"):
        assert part in smoke
    assert "diff /tmp/before /tmp/after" in smoke
    assert "omv_get_status" in smoke and "/healthz" in smoke


# --- the settings template ------------------------------------------------------------------------
def test_the_template_has_only_comments_and_settings():
    for line in alpine("env.example").splitlines():
        assert not line.strip() or line.startswith("#") or re.match(r"^[A-Z][A-Z0-9_]*=\S*$", line), line


def test_every_name_in_the_template_is_one_the_server_reads():
    names = {n for n, _ in env_lines(commented=False)} | {n for n, _ in env_lines(commented=True)}
    assert names, "the template sets nothing"
    unknown = names - set(SETTINGS_ENV) - HTTP_NAMES
    assert not unknown, f"the template names settings nothing reads: {sorted(unknown)}"


def test_the_template_holds_placeholders_only():
    text = alpine("env.example")
    # Every host, address, and email in it is a documentation one.
    for host in re.findall(r"\b[a-z0-9-]+(?:\.[a-z0-9-]+)+\b", text):
        if host.endswith((".sh", ".json", ".pub")) or re.fullmatch(r"[\d.]+", host):
            continue
        assert host.endswith("example.com") or host.endswith("cloudflareaccess.com") or host == "token-1.access", host
    for ip in re.findall(r"\b\d{1,3}(?:\.\d{1,3}){3}\b", text):
        assert ip == "127.0.0.1" or ip.startswith("192.0.2."), ip
    assert not re.search(r"\b192\.168\.", text)
    assert "<the Access application's AUD tag>" in text  # the audience tag is a placeholder, not a value
    # No live setting names the NAS or an account: those are the operator's to add.
    live = dict(env_lines(commented=False))
    assert not {"OMV_HOST", "OMV_SSH_USER", "CF_ACCESS_AUD", "CF_ACCESS_TEAM_DOMAIN", "MCP_ALLOWED_EMAILS"} & set(live)
    assert not re.search(r"(?i)token|secret|password|passphrase", "\n".join(f"{n}={v}" for n, v in live.items()))


def test_the_template_listens_where_the_server_does_by_default():
    live = dict(env_lines(commented=False))
    args = cli.build_parser().parse_args(["serve", "--http"])
    cfg = remote.http_config(args, env=live)
    assert (cfg.bind, cfg.port, cfg.path) == ("127.0.0.1", 8710, "/omv/mcp")
    assert cfg.access is None  # loopback needs no Access; a wider bind asks for it (the template says so)


@pytest.mark.skipif(SH is None, reason="needs a POSIX sh")
def test_run_sh_reads_the_template_as_the_server_would(tmp_path):
    """Source the template the way run.sh does, then load settings from what it exported: no problems, no NAS."""
    assert SH is not None
    env = subprocess.run(
        [SH, "-c", f"set -a; . '{ALPINE / 'env.example'}'; set +a; env"], capture_output=True, text=True, check=True
    ).stdout
    exported = dict(line.split("=", 1) for line in env.splitlines() if re.match(r"^(OMV|MCP|CF)_[A-Z_]+=", line))
    settings = load_settings(exported)
    assert settings.problems == ()
    assert settings.configured is False
    assert settings.ssh_key == "/var/lib/mcp-server-omv/id_ed25519"
    assert settings.allow_writes is False and settings.dry_run is False


# --- the release workflow -------------------------------------------------------------------------
def test_release_runs_only_on_a_version_tag():
    text = (ROOT / ".github" / "workflows" / "release.yml").read_text()
    on_block = re.search(r"^on:\n((?:[ ]+.*\n|\n)+)", text, re.M)
    assert on_block, "release.yml has no `on:` block"
    assert re.sub(r"\s+", " ", on_block.group(1)).strip() == 'push: tags: ["v*"]'


def test_release_checks_the_tag_the_changelog_and_publishes_without_a_token():
    text = (ROOT / ".github" / "workflows" / "release.yml").read_text()
    assert "src/omv_mcp/__init__.py" in text
    assert '"v$version" != "$GITHUB_REF_NAME"' in text
    assert 'grep -q "^## \\[$version\\]" CHANGELOG.md' in text
    assert "id-token: write" in text and "environment:" in text and "name: pypi" in text
    assert re.search(r"pypa/gh-action-pypi-publish@[0-9a-f]{40}", text)
    assert not re.search(r"(?i)password|api[-_]?token|PYPI_TOKEN|secrets\.", text)
    assert "mcp-server-harmony" not in text and "harmony" not in text.lower()


def test_ci_runs_the_smoke_test_in_an_alpine_job():
    text = (ROOT / ".github" / "workflows" / "ci.yml").read_text()
    job = re.search(r"^  alpine:\n((?:    .*\n|\n)+)", text, re.M)
    assert job, "ci.yml has no alpine job"
    assert "python:3.12-alpine sh deploy/alpine/smoke-test.sh" in job.group(1)


def test_ci_audit_job_scans_runtime_dependencies_without_an_ignore_list():
    text = (ROOT / ".github" / "workflows" / "ci.yml").read_text()
    job = re.search(r"^  audit:\n((?:    .*\n|\n)+)", text, re.M)
    assert job, "ci.yml has no audit job"
    body = job.group(1)
    assert "timeout-minutes:" in body
    assert 'python -m venv "$RUNNER_TEMP/runtime"' in body
    assert '"$RUNNER_TEMP/runtime/bin/pip" install .\n' in body  # runtime dependencies only, no extras
    assert 'pip-audit" --path' in body
    assert "--ignore-vuln" not in text and "--ignore" not in body
