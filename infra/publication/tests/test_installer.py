"""Exercise the public installer with a loopback server and an isolated PATH."""

import functools
import hashlib
import http.server
import shutil
import subprocess
import sys
import threading
from pathlib import Path

import pytest

from release_fakes import REPO

DIGEST = "sha256:" + "a" * 64
IMAGE = "ghcr.io/rafaelmocelin/etchbi@" + DIGEST
FILES = [
    "docker-compose.yml",
    "docker-compose.aws.yml",
    "etchbi-cli.sh",
    "install.sh",
    "verify-release.sh",
]
RELEASE = ["--release-version", "v1.2.3", "--release-digest", DIGEST]


def sums(site, names):
    return "".join(
        f"{hashlib.sha256((site / name).read_bytes()).hexdigest()}  {name}\n"
        for name in sorted(names)
    )


@pytest.fixture
def build(tmp_path):
    for name in ["infra/scripts/build_site.py", *("deploy/" + f for f in FILES)]:
        dest = tmp_path / name
        dest.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy(REPO / name, dest)
    for name in [
        "site/index.html",
        "frontend/dist/etchbi-report.html",
        "frontend/dist/etchbi-offline.zip",
        "shared/portable-report/example.etchbi.json",
    ]:
        dest = tmp_path / name
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.touch()
    (tmp_path / "key").write_text("-----BEGIN PUBLIC KEY-----\n")

    def stage(*args, ok=True):
        result = subprocess.run(
            [
                sys.executable,
                "-B",
                "infra/scripts/build_site.py",
                "--output",
                "out",
                *args,
            ],
            cwd=tmp_path,
            capture_output=True,
            text=True,
        )
        assert (result.returncode == 0) == ok, result.stderr
        return tmp_path / "out"

    return stage


@pytest.mark.parametrize("args", [[], RELEASE, [*RELEASE, "--cosign-pub", "key"]])
def test_site(build, args):
    site = build(*args)
    names = FILES.copy()
    if args:
        names.append("latest.env")
        assert (
            site / "latest.env"
        ).read_text() == f"ETCHBI_VERSION=v1.2.3\nETCHBI_IMAGE={IMAGE}\n"
    else:
        assert not (site / "latest.env").exists()
    if "--cosign-pub" in args:
        names.append("cosign.pub")
    assert (site / "SHA256SUMS").read_text() == sums(site, names)


@pytest.mark.parametrize(
    "args",
    [
        RELEASE[:2],
        RELEASE[2:],
        [*RELEASE[:-1], DIGEST.upper()],
        [*RELEASE[:-1], DIGEST[:-1]],
        ["--release-version", "v1.2.3\nbad", *RELEASE[2:]],
    ],
)
def test_bad_release(build, args):
    build(*args, ok=False)


@pytest.mark.parametrize("name", FILES)
def test_site_symlink(build, tmp_path, name):
    path = tmp_path / "deploy" / name
    path.unlink()
    path.symlink_to(REPO / "deploy" / name)
    build(ok=False)


class Install:
    def __init__(self, home, site, base):
        self.home = home
        self.site = site
        self.root = home / ".etchbi"
        self.config = self.root / ".env"
        self.bin = home / ".local/bin"
        self.cli = self.bin / "etchbi"
        self.tools = home / "tools"
        self.tools.mkdir()
        self.log = home / "calls"
        self.log.touch()
        self.env = dict(
            HOME=str(home),
            PATH=str(self.tools),
            ETCHBI_BASE_URL=base,
            ETCHBI_ALLOW_INSECURE_BASE_URL="1",
            ETCHBI_APPLICATIONS_DIR=str(home),
            ETCHBI_DOCKER_WAIT_SECONDS="0",
            TMPDIR=str(home),
        )
        for tool in "awk bash cat chmod grep head mkdir mktemp mv rm rmdir sed sh sleep tail".split():
            (self.tools / tool).symlink_to(shutil.which(tool))
        checksum = shutil.which("sha256sum") or shutil.which("shasum")
        (self.tools / Path(checksum).name).symlink_to(checksum)
        self.shim(
            "uname", 'case "$1" in -s) echo "${OS:-Linux}";; *) echo arm64;; esac'
        )
        self.shim(
            "curl",
            f'''[ -z "$LOG_CURL" ] || echo "curl $*" >> "$HOME/calls"
            case "$*" in
            *http://localhost:*) echo "${{HEALTH_CODE:-200}}" ;;
            *) exec "{shutil.which("curl")}" "$@" ;;
        esac''',
        )
        self.shim(
            "docker",
            """
            echo "$*" >> "$HOME/calls"
            case "$*" in
                info) [ -e "$HOME/running" ] || [ -z "$ERROR" ] || { echo "$ERROR" >&2; exit 1; } ;;
                "context show") echo "$CONTEXT" ;;
                "context inspect"*) echo "${DOCKER_ENDPOINT:-unix:///var/run/docker.sock}" ;;
                "compose version") [ -z "$NO_COMPOSE" ] || exit 1; echo v2.0 ;;
                *" up --help"*) [ -n "$NO_WAIT" ] || echo "  --wait  --wait-timeout" ;;
                ps*) echo "$OWNED" ;;
                pull*) echo pulling; [ -z "$FAIL" ] || { echo "registry offline" >&2; exit 1; } ;;
                *" up "*) echo starting; [ -z "$UP_FAIL" ] || { printf '%s\\n' "$UP_FAIL" >&2; exit 1; } ;;
            esac""",
        )
        self.shim(
            "python3",
            """[ "$1" = -I ] || { echo "missing -I" > "$HOME/python_no_I"; exit 2; }
            [ -z "$LOG_BIND" ] || echo "bind $4 $5" >> "$HOME/calls"
            case " $BUSY " in *" $5 "*) exit 1;; esac""",
        )
        for command in ("open", "colima", "xdg-open"):
            self.shim(
                command,
                f'echo "{command} $*" >> "$HOME/calls"; [ -n "$TIMEOUT" ] || : > "$HOME/running"',
            )

    def shim(self, name, script):
        path = self.tools / name
        path.write_text("#!/bin/sh\n" + script + "\n")
        path.chmod(0o755)

    def publish(self, data):
        (self.site / "latest.env").write_text(data)
        (self.site / "SHA256SUMS").write_text(
            sums(self.site, [*FILES, "latest.env", "cosign.pub"])
        )

    def run(self, *args, cli=False, ok=True, data=None, **env):
        cmd = (
            [str(self.cli)]
            if cli
            else [
                "sh",
                "-c",
                'curl -fsSL "$ETCHBI_BASE_URL/install.sh" | sh -s -- "$@"',
                "sh",
            ]
        )
        result = subprocess.run(
            [*cmd, *args],
            cwd=self.home,
            env={**self.env, **env},
            text=True,
            input=data,
            stdin=subprocess.DEVNULL if data is None else None,
            capture_output=True,
            start_new_session=True,
            timeout=15,
        )
        output = result.stdout + result.stderr
        assert not (self.home / "python_no_I").exists(), "python3 invoked without -I"
        assert (result.returncode == 0) == ok, output
        return output


@pytest.fixture
def install(build, tmp_path):
    site = build(*RELEASE, "--cosign-pub", "key")
    handler = functools.partial(
        http.server.SimpleHTTPRequestHandler, directory=str(site)
    )
    with http.server.ThreadingHTTPServer(("127.0.0.1", 0), handler) as server:
        thread = threading.Thread(target=server.serve_forever, args=(0.01,))
        thread.start()
        try:
            yield Install(tmp_path, site, f"http://127.0.0.1:{server.server_port}")
        finally:
            server.shutdown()
            thread.join()


def test_pipe_and_management(install):
    i = install
    output = i.run(BUSY="8000 8001")
    assert (
        "Using 8002" in output and "pulling" not in output and "starting" not in output
    )
    assert f'export PATH="{i.bin}:$PATH"' in output.splitlines()
    assert i.config.stat().st_mode & 0o777 == 0o600
    assert i.root.stat().st_mode & 0o777 == 0o700
    assert i.cli.stat().st_mode & 0o777 == 0o755
    calls = i.log.read_text()
    assert f"pull {IMAGE}" in calls
    assert (
        f"compose -p etchbi-install --env-file {i.config} -f {i.root}/docker-compose.yml up -d --no-build --wait"
        in calls
    )
    assert "open " not in calls
    assert IMAGE in i.run("status", cli=True)
    for action in ("start", "stop", "restart", "open"):
        i.run(action, cli=True, DISPLAY=":1")
    i.run("logs", "api", "-f", "--tail", "5", cli=True)
    assert "logs api -f --tail 5" in i.log.read_text()
    assert "xdg-open http://localhost:8002" in i.log.read_text()
    i.log.write_text("")
    i.run("open", cli=True, DISPLAY=":1", SSH_CONNECTION="ssh")
    i.run("start", "--no-open", cli=True, DISPLAY=":1")
    assert "xdg-open" not in i.log.read_text()


def test_update_and_secrets(install):
    i = install
    i.run("--port", "9001")
    secrets = "# custom\nDATABASE_URL=secret-data\nAPP_TOKEN=$(touch unsafe)\nKMS_MASTER_KEY=private-value\n"
    i.config.write_text(i.config.read_text() + secrets)
    assert "export PATH" not in i.run(PATH=f"{i.tools}:{i.bin}")
    assert secrets in i.config.read_text()
    assert "Already" in i.run("update", cli=True)
    new = IMAGE.replace("a" * 64, "b" * 64)
    i.publish(f"ETCHBI_VERSION=v2.0.0-rc.1\nETCHBI_IMAGE={new}\n")
    assert "Back up" in i.run("update", "--yes", cli=True)
    data = i.config.read_text()
    assert (
        secrets in data
        and new in data
        and IMAGE not in data
        and "ETCHBI_PORT=9001" in data
    )
    assert "v2.0.0-rc.1" in i.run("version", cli=True)
    report = i.run("doctor", cli=True)
    assert "/api/auth/session 200" in report and "9001" in report
    assert all(s not in report for s in ("private-value", "secret-data", "unsafe"))
    assert not (i.home / "unsafe").exists()


def test_uninstall(install):
    i = install
    i.run()
    i.run("uninstall", cli=True)
    assert i.config.exists() and " down\n" in i.log.read_text()
    assert "No terminal" in i.run("uninstall", "--purge", cli=True, ok=False)
    assert "down -v" not in i.log.read_text()
    i.run("uninstall", "--purge", "--yes", cli=True)
    assert "down -v" in i.log.read_text() and not i.root.exists() and not i.cli.exists()


@pytest.mark.parametrize("name", [*FILES, "latest.env", "cosign.pub"])
def test_checksum(install, name):
    with (install.site / name).open("a") as f:
        f.write("\n# tampered\n")
    assert "Checksum mismatch" in install.run(ok=False)
    assert not install.root.exists()


@pytest.mark.parametrize(
    "bad",
    [
        f"ETCHBI_VERSION=$(touch unsafe)\nETCHBI_IMAGE={IMAGE}",
        f"ETCHBI_VERSION=v1.2.3\nETCHBI_IMAGE={IMAGE};touch unsafe",
        f"ETCHBI_VERSION=v1.2.3\nETCHBI_IMAGE={IMAGE.replace('ghcr.io', 'localhost')}",
        f"ETCHBI_VERSION=v1.2.3\nETCHBI_IMAGE={IMAGE}\nKEY=x",
    ],
)
def test_injection(install, bad):
    install.publish(bad + "\n")
    install.run(ok=False)
    assert not (install.home / "unsafe").exists() and not install.log.read_text()


def test_https_and_dry_run(install):
    assert "https://" in install.run(ok=False, ETCHBI_ALLOW_INSECURE_BASE_URL="0")
    assert "Would install" in install.run("--dry-run")
    assert not install.root.exists() and not install.log.read_text()


@pytest.mark.parametrize(
    "option,value",
    [
        ("--project", "a" * 64),
        ("--project", "A"),
        ("--port", "65536"),
        ("--port", "0"),
        ("--image", IMAGE + "\nx"),
        ("--image", "repo:tag"),
        ("--dir", "/"),
        ("--bin-dir", ""),
    ],
)
def test_invalid_options(install, option, value):
    install.run(option, value, ok=False)
    assert not install.log.read_text()


def test_explicit(install):
    i = install
    (i.site / "latest.env").unlink()
    i.cli = i.home / "custom bin/etchbi"
    custom = IMAGE.replace("ghcr.io", "localhost:5000")
    i.run(
        "--image",
        custom,
        "--dir",
        str(i.home / "my install"),
        "--bin-dir",
        str(i.cli.parent),
        "--project",
        "local-test",
        "--verbose",
    )
    assert custom in i.run("version", cli=True)
    i.run("stop", cli=True)
    assert "compose -p local-test" in i.log.read_text()


@pytest.mark.parametrize("path", ["root", "bin", "config", "cli"])
def test_symlink(install, path):
    target = getattr(install, path)
    target.parent.mkdir(parents=True, exist_ok=True)
    target.symlink_to(install.home / "missing")
    assert "symlink" in install.run(ok=False)
    assert not install.log.read_text()


@pytest.mark.parametrize(
    "context,app,command",
    [
        ("orbstack", "OrbStack", "open -a OrbStack"),
        ("desktop-linux", "Docker", "open -a Docker"),
        ("colima", "", "colima start"),
    ],
)
def test_stopped_mac(install, context, app, command):
    if app:
        (install.home / (app + ".app")).mkdir()
    install.run("--yes", "--no-open", OS="Darwin", ERROR="offline", CONTEXT=context)
    assert command in install.log.read_text()


def test_mac_failures(install):
    i = install
    (i.home / "Docker.app").mkdir()
    i.env.update(OS="Darwin", ERROR="offline")
    assert "docker context use desktop-linux" in i.run(ok=False, CONTEXT="orbstack")
    assert "No terminal" in i.run(ok=False, CONTEXT="desktop-linux")
    assert "Timed out" in i.run("--yes", ok=False, CONTEXT="desktop-linux", TIMEOUT="1")


def test_linux_failures(install):
    i = install
    assert "usermod" in i.run(ok=False, ERROR="permission denied on docker.sock")
    assert "systemctl" in i.run(ok=False, ERROR="not running")
    assert "Compose v2" in i.run(ok=False, NO_COMPOSE="1")
    assert "registry offline" in i.run(ok=False, FAIL="1")
    (i.tools / "docker").unlink()
    assert "Docker Engine" in i.run(ok=False)
    assert "OrbStack" in i.run(ok=False, OS="Darwin")
    assert not i.root.exists()


def test_port_collision(install):
    assert "busy" in install.run("--port", "8000", BUSY="8000", ok=False)
    install.run("--port", "8000", BUSY="8000", OWNED="127.0.0.1:8000->8000/tcp")
    assert "[warn]" in install.run(BUSY="8000")


def test_signatures(install):
    i = install
    assert "cosign 2.x" in i.run("--require-verify", ok=False)
    assert "pull " not in i.log.read_text()
    i.shim(
        "cosign",
        """echo "cosign $*" >> "$HOME/calls"
        case "$1" in version) echo "{}";; verify) [ -z "$INVALID" ];; esac""",
    )
    i.shim("jq", """if [ "$1" = -r ]; then read -r line; echo v2.5.3; fi""")
    i.run(ok=False, INVALID="1")
    assert "pull " not in i.log.read_text()
    i.run("--require-verify")
    calls = i.log.read_text()
    assert (
        calls.index("cosign verify ")
        < calls.index("cosign verify-attestation")
        < calls.index("pull ")
    )


@pytest.mark.parametrize("copies", [0, 2])
def test_exact_checksum_entry(install, copies):
    path = install.site / "SHA256SUMS"
    entry = sums(install.site, ["etchbi-cli.sh"])
    path.write_text(
        path.read_text().replace(
            entry, entry * copies + entry.replace("cli.sh", "cli.sh.old")
        )
    )
    assert "checksum" in install.run(ok=False)
    assert not install.log.read_text()


def test_optional_key_with_dash_when_available(install):
    dash = shutil.which("dash")
    if dash:
        (install.tools / "sh").unlink()
        (install.tools / "sh").symlink_to(dash)
    (install.site / "cosign.pub").unlink()
    (install.site / "SHA256SUMS").write_text(sums(install.site, [*FILES, "latest.env"]))
    assert "cosign.pub" in install.run("--require-verify", ok=False)
    assert "skipped" in install.run()


@pytest.mark.parametrize(
    "field",
    [
        "PORT=8;touch unsafe",
        "VERSION=v1.2",
        "PROJECT=NotValid",
        "IMAGE=repo:latest",
        "BIND_HOST=bad host",
    ],
)
def test_bad_local_setting(install, field):
    install.root.mkdir()
    (install.root / ".etchbi-managed").touch()
    install.config.write_text(f"ETCHBI_{field}\n")
    out = install.run(ok=False)
    assert "Invalid" in out
    assert not install.log.read_text()
    assert not (install.home / "unsafe").exists()


def test_nested_symlink(install):
    (install.home / ".local").symlink_to(install.tools)
    assert "symlink" in install.run(ok=False)
    assert not (install.tools / "bin").exists()


def test_python_isolated_from_cwd(install):
    (install.tools / "python3").unlink()
    (install.tools / "python3").symlink_to(sys.executable)
    (install.home / "socket.py").write_text(
        "from pathlib import Path\nPath('pwned').write_text('x')\nraise SystemExit(1)\n"
    )
    install.run()
    assert not (install.home / "pwned").exists()


@pytest.mark.parametrize(
    "remote_env",
    [{"DOCKER_ENDPOINT": "ssh://prod"}, {"DOCKER_HOST": "tcp://1.2.3.4:2376"}],
)
def test_remote_docker_rejected(install, remote_env):
    i = install
    assert "remote Docker" in i.run(ok=False, **remote_env)
    calls = i.log.read_text()
    assert "pull " not in calls and "compose " not in calls and "info\n" not in calls
    i.run()
    for cmd in (["status"], ["stop"], ["logs"], ["uninstall", "--purge", "--yes"]):
        i.log.write_text("")
        assert "remote Docker" in i.run(*cmd, cli=True, ok=False, **remote_env)
        calls = i.log.read_text()
        assert "compose " not in calls and "info\n" not in calls


def test_unmanaged_dir_refused_and_empty_allowed(install):
    i = install
    existing = i.home / "existing"
    existing.mkdir(mode=0o755)
    existing.chmod(0o755)
    keep = existing / "docker-compose.yml"
    keep.write_text("keep")
    keep.chmod(0o644)
    for extra in ((), ("--dry-run",)):
        assert "non-empty" in i.run("--dir", str(existing), *extra, ok=False)
    assert keep.read_text() == "keep"
    assert keep.stat().st_mode & 0o777 == 0o644
    assert existing.stat().st_mode & 0o777 == 0o755
    assert not i.log.read_text()

    empty = i.home / "empty-dir"
    empty.mkdir()
    i.run("--dir", str(empty))
    assert (empty / ".etchbi-managed").is_file()

    (empty / ".etchbi-managed").unlink()
    i.log.write_text("")
    assert "unmanaged" in i.run(
        "uninstall", "--purge", "--yes", cli=True, ok=False, ETCHBI_HOME=str(empty)
    )
    assert (empty / ".env").exists() and "down -v" not in i.log.read_text()


def test_malformed_cosign_checksum_rejected(install):
    path = install.site / "SHA256SUMS"
    entry = sums(install.site, ["cosign.pub"])
    path.write_text(path.read_text().replace(entry, entry[:-1] + " \n"))
    assert "checksum" in install.run(ok=False)
    assert not install.log.read_text()


def test_quoted_and_escaped_secrets_redacted(install):
    i = install
    i.run()
    i.config.write_text(
        i.config.read_text()
        + "SINGLE_SECRET='single-raw'\n"
        + 'DOUBLE_SECRET="double \\"quoted\\" \\\\slash"\n'
        + 'EMPTY_SECRET=""\n'
    )
    up_fail = "\n".join(
        [
            "leaked single-raw here",
            'leaked double "quoted" \\slash here',
            'leaked double \\"quoted\\" \\\\slash here',
            'harmless "" detail',
        ]
    )
    out = i.run("start", cli=True, ok=False, UP_FAIL=up_fail)
    assert "single-raw" not in out
    assert "quoted" not in out
    assert 'harmless "" detail' in out


def test_wait_fallback_and_timeout(install):
    i = install
    i.run()
    assert "--wait --wait-timeout 180" in i.log.read_text()
    i.log.write_text("")
    i.run("start", cli=True, NO_WAIT="1", HEALTH_CODE="200")
    calls = i.log.read_text()
    assert "up -d --no-build\n" in calls and "--wait" not in calls
    assert "Timed out" in i.run(
        "start",
        cli=True,
        ok=False,
        NO_WAIT="1",
        HEALTH_CODE="000",
        ETCHBI_START_TIMEOUT="0",
    )


def test_bind_host_and_ipv6_port_ownership(install):
    i = install
    assert "busy" in i.run(
        "--port", "8000", BUSY="8000", OWNED="[::]:8000->8000/tcp", ok=False
    )
    assert "busy" in i.run(
        "--port", "8000", BUSY="8000", OWNED="127.0.0.2:8000->8000/tcp", ok=False
    )
    i.run(
        "--port",
        "8000",
        BUSY="8000",
        OWNED="0.0.0.0:8000->8000/tcp, [::]:8000->8000/tcp",
    )
    i.log.write_text("")
    i.run(
        "--port",
        "8000",
        BUSY="8000",
        OWNED="[::1]:8000->8000/tcp",
        ETCHBI_BIND_HOST="::1",
        LOG_BIND="1",
    )
    assert "bind ::1 8000" in i.log.read_text()


def test_saved_project_honored(install):
    i = install
    i.run()
    i.config.write_text(
        i.config.read_text().replace(
            "ETCHBI_PROJECT=etchbi-install", "ETCHBI_PROJECT=from-env"
        )
    )
    i.log.write_text("")
    i.run("stop", cli=True)
    assert "compose -p from-env " in i.log.read_text()
    i.log.write_text("")
    i.run()
    assert "compose -p from-env " in i.log.read_text()
    assert "ETCHBI_PROJECT=from-env\n" in i.config.read_text()


def test_missing_bash_skips_or_fails_verify(install):
    i = install
    i.shim("cosign", 'echo "cosign $*" >> "$HOME/calls"; echo "{}"')
    i.shim("jq", 'echo v2.5.3')
    (i.tools / "bash").unlink()
    assert "bash" in i.run("--require-verify", ok=False)
    assert "skipped" in i.run()
    assert "cosign verify" not in i.log.read_text()


def test_curl_proto_redir(install):
    install.run("--dry-run", LOG_CURL="1")
    assert "--proto-redir =http,https" in install.log.read_text()


def test_mcp_helper(install):
    i = install
    root = i.home / "Team's install $1"
    i.run("--dir", str(root))
    token = "test._~+/-123=="
    assert "No terminal" in i.run("mcp-token", cli=True, ok=False)
    assert "No MCP token" in i.run("mcp-headers", cli=True, ok=False)
    output = i.run("mcp-token", "--stdin", cli=True, data=f" \r\n {token} \r\n")
    helper = root / "mcp-headers.sh"
    saved = root / "mcp-token"
    assert str(helper) in output and token not in output
    assert saved.stat().st_mode & 0o777 == 0o600
    assert helper.stat().st_mode & 0o777 == 0o700
    expected = '{"Authorization":"Bearer ' + token + '"}\n'
    assert i.run("mcp-headers", cli=True) == expected
    assert subprocess.check_output([helper], text=True) == expected
    output = i.run("start", cli=True, UP_FAIL=f"oops {token}", ok=False)
    assert token not in output
    for bad in ("", "=", "x=y", "a b", "a\nb", "bad!", "a" * 4097):
        output = i.run("mcp-token", "--stdin", data=bad, cli=True, ok=False)
        assert output.strip() == "[error] Invalid MCP token."
    assert saved.read_text().strip() == token
    saved.write_text("bad!")
    assert "Invalid MCP token" in i.run("mcp-headers", cli=True, ok=False)
    result = subprocess.run([helper], capture_output=True)
    assert result.returncode and not result.stdout
    i.run("uninstall", "--purge", "--yes", cli=True)
    assert not root.exists()


@pytest.mark.parametrize(
    "name", ["mcp-token", "mcp-headers.sh", "docker-compose.aws.yml"]
)
def test_managed_symlinks(install, name):
    i = install
    i.run()
    target = i.root / name
    target.unlink(missing_ok=True)
    target.symlink_to(i.config)
    assert "symlink" in i.run("mcp-token", "--stdin", data="secret", cli=True, ok=False)


def test_aws_profile(install):
    i = install
    i.run()
    aws = i.home / ".aws"
    aws.mkdir()
    override = i.root / "docker-compose.aws.yml"
    original = i.config.read_text() + "PRIVATE_KEY=keep\n"
    i.config.write_text(original)
    assert "disabled" in i.run("aws-profile", cli=True)
    assert str(override) not in i.log.read_text()
    i.run("aws-profile", "team-1", cli=True)
    assert i.config.stat().st_mode & 0o777 == 0o600
    assert i.run("aws-profile", cli=True).strip() == "team-1"
    assert f"ETCHBI_AWS_DIR={aws}\n" in i.config.read_text()
    i.run("update", "--yes", cli=True)
    assert f"-f {i.root}/docker-compose.yml -f {override} up" in i.log.read_text()
    assert "PRIVATE_KEY=keep" in i.config.read_text()
    assert i.run("aws-profile", cli=True).strip() == "team-1"
    custom = i.home / "Team AWS"
    custom.mkdir()
    i.run("aws-profile", "team.2", "--aws-dir", str(custom), cli=True)
    assert f"ETCHBI_AWS_DIR={custom}\n" in i.config.read_text()
    custom.rmdir()
    custom.symlink_to(aws)
    i.run("start", cli=True, ok=False)
    i.run("aws-profile", "--off", cli=True)
    assert "ETCHBI_AWS_" not in i.config.read_text()
    i.log.write_text("")
    i.run("restart", cli=True)
    assert str(override) not in i.log.read_text()
    for bad in ("", "a" * 129, "bad name", "x\ny", "x$"):
        i.run("aws-profile", bad, cli=True, ok=False)
    for path in (custom, "relative", f"{aws}/../.aws", f"{aws}\n", i.config):
        i.run("aws-profile", "abc", "--aws-dir", str(path), cli=True, ok=False)


def test_legacy_site_without_override(install):
    i = install
    names = [name for name in FILES if name != "docker-compose.aws.yml"]
    (i.site / "SHA256SUMS").write_text(
        sums(i.site, [*names, "latest.env", "cosign.pub"])
    )
    i.run()
    assert "etchbi update" in i.run("aws-profile", "team", cli=True, ok=False)


def test_aws_override():
    import yaml

    services = yaml.safe_load((REPO / "deploy/docker-compose.aws.yml").read_text())[
        "services"
    ]
    for name in ("api", "worker"):
        assert services[name]["volumes"] == ["${ETCHBI_AWS_DIR}:/home/etchbi/.aws:ro"]
        assert services[name]["environment"] == {
            "AWS_PROFILE": "${ETCHBI_AWS_PROFILE:-}",
            "AWS_CONFIG_FILE": "/home/etchbi/.aws/config",
            "AWS_SHARED_CREDENTIALS_FILE": "/home/etchbi/.aws/credentials",
            "AWS_SDK_LOAD_CONFIG": "1",
        }
