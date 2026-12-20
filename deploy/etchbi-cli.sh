#!/bin/sh
set -eu
umask 077
export LC_ALL=C

die() {
    printf '[error] %s\n' "$*" >&2
    exit 1
}

# Installation defaults are comments so paths are always read as literal data.
default_value() {
    sed -n "s/^# $1=//p" "$0"
}

check_dir() {
    case "$1" in
        ''|/|"$HOME"|*/|*/.|*/..|*/../*|*/./*|*//*|*'
'*) die "Unsafe installation directory." ;;
        /*) ;;
        *) die "Use an absolute installation directory." ;;
    esac
    # Check intermediate directories under HOME too, before mkdir or chmod.
    ancestor=$1
    while [ -n "$ancestor" ] && [ "$ancestor" != "$HOME" ]; do
        case "$ancestor" in
            /tmp|/var|/etc) break ;; # System aliases on macOS.
        esac
        [ ! -L "$ancestor" ] || die "Refusing symlink: $ancestor"
        ancestor=${ancestor%/*}
    done
    if [ -d "$1" ]; then
        physical=$(cd -P "$1" && pwd -P)
        [ "$physical" != / ] && [ "$physical" != "$(cd -P "$HOME" && pwd -P)" ] ||
            die "Unsafe installation directory."
    fi
}

check_target() {
    if [ -L "$1" ] || { [ -e "$1" ] && [ ! -f "$1" ]; }; then
        die "Refusing symlink or special file: $1"
    fi
}

dir_nonempty() {
    for entry in "$1"/* "$1"/.[!.]* "$1"/..?*; do
        if [ -e "$entry" ] || [ -L "$entry" ]; then return 0; fi
    done
    return 1
}

check_managed_or_empty() {
    if [ -e "$root" ] && [ ! -d "$root" ]; then
        die "Installation path is not a directory: $root"
    fi
    if [ -d "$root" ] && [ ! -f "$root/.etchbi-managed" ] && dir_nonempty "$root"; then
        die "Refusing non-empty directory without an EtchBI install: $root. Choose an empty --dir."
    fi
}

# Check the whole argument, including embedded newlines. Avoid awk -v escape expansion.
validate() {
    VALUE=$2 awk -v key="$1" 'BEGIN {
        v=ENVIRON["VALUE"]
        if (key=="VERSION") ok=v~/^v[0-9]+\.[0-9]+\.[0-9]+([.-][0-9A-Za-z.-]+)?$/
        if (key=="PROJECT") ok=length(v)<=63 && v~/^[a-z0-9][a-z0-9_-]*$/
        if (key=="AWS_PROFILE") ok=length(v)<=128 && v~/^[A-Za-z0-9._-]+$/
        if (key=="PORT") ok=v~/^[0-9]+$/ && v+0>=1 && v+0<=65535
        if (key=="BIND_HOST") ok=v~/^[0-9A-Za-z.:-]+$/
        if (key=="START_TIMEOUT") ok=v~/^[0-9]+$/ && v+0>=0 && v+0<=3600
        if (key=="IMAGE") {
            ok=v~/^[a-z0-9]+([._-][a-z0-9]+)*(:[0-9]+)?(\/[a-z0-9]+([._-][a-z0-9]+)*)+@sha256:[0-9a-f]+$/
            sub(/^.*@sha256:/,"",v)
            ok=ok && length(v)==64
        }
        exit !ok
    }' || die "Invalid ETCHBI_$1."
}

setting() {
    awk -F= -v key="ETCHBI_$1" '
        $1==key { if (++seen>1 || NF!=2 || $2=="") exit 1; print $2 }
    ' "$2" || die "Invalid or duplicate ETCHBI_$1."
}

load_release() {
    awk -F= 'NF!=2 || $1!~/^ETCHBI_(VERSION|IMAGE)$/ {exit 1} END {if (NR!=2) exit 1}' \
        "$stage/latest.env" || die "Invalid latest.env."
    image=$(setting IMAGE "$stage/latest.env")
    published=$(setting VERSION "$stage/latest.env")
    case "$image" in ghcr.io/rafaelmocelin/etchbi@sha256:*) ;; *) die "Unexpected release repository." ;; esac
    [ -z "$version" ] || [ "$version" = "$published" ] || die "Requested version differs from latest.env."
    version=$published
    validate VERSION "$version"
}

read_tty() {
    printf '%s' "$1" >&2
    { IFS= read -r reply </dev/tty; } 2>/dev/null || die "No terminal. Run again with --yes to confirm."
}

start_mac() {
    context=$(docker context show 2>/dev/null || :)
    apps=${ETCHBI_APPLICATIONS_DIR:-/Applications}
    available=''
    if command -v colima >/dev/null; then available="colima"; fi
    if [ -d "$apps/Docker.app" ]; then available="desktop-linux $available"; fi
    if [ -d "$apps/OrbStack.app" ]; then available="orbstack $available"; fi
    [ -n "$available" ] || die "Start OrbStack, Docker Desktop or Colima."
    case "$context" in
        default|'') context=${available%% *} ;;
        *) case " $available " in
            *" $context "*) ;;
            *) die "Docker context mismatch. Run: docker context use ${available%% *}" ;;
        esac ;;
    esac
    wait_seconds=60
    case "$context" in
        orbstack) app=OrbStack ;;
        desktop-linux) app=Docker; wait_seconds=90 ;;
        colima) app=Colima ;;
    esac
    if [ "$yes_flag" != 1 ]; then
        read_tty "Start $app? [Y/n] "
        case "$reply" in ''|y|Y|yes|Yes) ;; *) die "Start $app and try again." ;; esac
    fi
    if [ "$app" = Colima ]; then
        colima start || die "Could not start Colima."
    else
        open -a "$app" || die "Could not open $app."
    fi
    echo "[info] Waiting for $app"
    remaining=${ETCHBI_DOCKER_WAIT_SECONDS:-$wait_seconds}
    until docker info >/dev/null 2>&1; do
        [ "$remaining" -gt 0 ] || die "Timed out waiting for $app. Check docker info."
        sleep 1
        remaining=$((remaining - 1))
    done
}

check_local_docker() {
    if [ -n "${DOCKER_HOST:-}" ]; then
        endpoint=$DOCKER_HOST
    else
        endpoint=$(docker context inspect --format '{{.Endpoints.docker.Host}}' 2>/dev/null || :)
    fi
    case "$endpoint" in
        ''|unix://*|npipe://*) ;;
        *) die "Refusing remote Docker endpoint ($endpoint). Switch to a local Docker context." ;;
    esac
}

ensure_docker() {
    if ! command -v docker >/dev/null; then
        if [ "$os" = Darwin ]; then
            die "Install OrbStack (https://orbstack.dev) or Docker Desktop (https://www.docker.com/products/docker-desktop/)."
        fi
        die "Install Docker Engine: https://docs.docker.com/engine/install/"
    fi
    check_local_docker
    if ! docker info >"$work/info" 2>&1; then
        if [ "$os" = Darwin ]; then
            start_mac
        elif grep -qi 'permission denied' "$work/info"; then
            # shellcheck disable=SC2016
            die 'Docker socket permission denied. Ask an administrator about usermod -aG docker "$USER", then log out and back in.'
        else
            die "Start Docker with systemctl start docker or start your rootless daemon."
        fi
    fi
    compose_version=$(docker compose version 2>/dev/null) || die "Install Docker Compose v2."
    case "$compose_version" in *"version v1."*|*"version 1."*|v1.*|1.*) die "Install Docker Compose v2." ;; esac
}

port_free() {
    if command -v python3 >/dev/null; then
        python3 -I -c 'import socket,sys; h=sys.argv[1]; s=socket.socket(socket.AF_INET6 if ":" in h else socket.AF_INET); s.bind((h,int(sys.argv[2]))); s.close()' "$bind_host" "$1" 2>/dev/null
    elif command -v lsof >/dev/null; then
        if lsof -nP -iTCP:"$1" -sTCP:LISTEN >/dev/null; then return 1; fi
    elif command -v ss >/dev/null; then
        if ss -Hltn "sport = :$1" | grep -q .; then return 1; fi
    elif command -v nc >/dev/null; then
        if nc -z "$bind_host" "$1" 2>/dev/null; then return 1; fi
    else
        die "Install python3, lsof, ss or nc to check localhost ports."
    fi
}

available_port() {
    port_free "$1" && return 0
    escaped_host=$(printf '%s' "$bind_host" | sed 's/[.]/\\./g')
    case "$bind_host" in
        *:*) owner_re="(^|[,[:space:]])(\\[${escaped_host}\\]|\\[::\\]|::):$1->" ;;
        *) owner_re="(^|[,[:space:]])(${escaped_host}|0\\.0\\.0\\.0):$1->" ;;
    esac
    docker ps --filter "label=com.docker.compose.project=$project" \
        --format '{{.Ports}}' | grep -Eq "$owner_re"
}

choose_port() {
    if [ -n "$requested" ]; then
        port=$requested
        available_port "$port" || die "Port $port is busy. Choose a different --port."
    elif [ -n "$port" ]; then
        available_port "$port" || echo "[warn] Saved port $port is busy. Free it or use --port."
    else
        port=8000
        until available_port "$port"; do
            port=$((port + 1))
            [ "$port" -le 8020 ] || die "Ports 8000 through 8020 are busy. Specify --port."
        done
        if [ "$port" != 8000 ]; then echo "[info] Port 8000 is busy. Using $port."; fi
    fi
}

verify_image() {
    if [ -f "$stage/cosign.pub" ] && command -v cosign >/dev/null && command -v jq >/dev/null &&
        command -v bash >/dev/null &&
        cosign version --json 2>/dev/null | jq -r '.gitVersion // empty' | grep -q '^v2\.'; then
        bash "$stage/verify-release.sh" "$image" "$stage/cosign.pub" || die "Image verification failed."
    elif [ "$require" = 1 ]; then
        die "Install cosign 2.x, jq and bash and check that cosign.pub is published."
    else
        echo "[info] Signature verification skipped. It requires cosign 2.x, jq, bash and cosign.pub."
    fi
}

# Share the token grammar with the standalone Desktop helper.
# shellcheck disable=SC2016 # $0 is the awk record.
token_filter='
    {
        if (!headers) {
            sub(/^[ \r]+/, "")
            sub(/[ \r]+$/, "")
            if (!length) next
        }
        if (++count != 1 || length > 4096 || $0 !~ /^[A-Za-z0-9._~+\/-]+=*$/) {
            invalid=1
            exit
        }
        token=$0
    }
    END {
        if (invalid || count != 1) exit 1
        if (headers) printf "{\"Authorization\":\"Bearer %s\"}\n", token
        else print token
    }'

read_token() {
    tty_state=$(stty -g 2>/dev/null </dev/tty) || die "No terminal. Use --stdin."
    trap 'stty "$tty_state" </dev/tty; exit 1' HUP INT TERM
    stty -echo </dev/tty
    printf 'Personal MCP token: ' >&2
    reply=''
    IFS= read -r reply </dev/tty || reply=''
    stty "$tty_state" </dev/tty
    trap 'exit 1' HUP INT TERM
    printf '\n' >&2
    printf '%s\n' "$reply"
}

save_token() {
    [ -d "$root" ] || die "EtchBI is not installed. Run the installer."
    case "$#:${1:-}" in
        0:) read_token > "$work/input" ;;
        1:--stdin) cat > "$work/input" ;;
        *) die "Usage: etchbi mcp-token [--stdin]" ;;
    esac
    awk "$token_filter" "$work/input" > "$work/token" || die "Invalid MCP token."
    {
        echo '#!/bin/sh'
        printf '# token=%s/mcp-token\n' "$root"
        cat <<'HELPER'
set -eu
umask 077
export LC_ALL=C
file=$(sed -n 's/^# token=//p' "$0")
[ -f "$file" ] && [ ! -L "$file" ] || exit 1
HELPER
        printf "awk -v headers=1 '%s' \"\$file\"\n" "$token_filter"
    } > "$work/helper"
    atomic_copy "$work/token" "$root/mcp-token" 600
    atomic_copy "$work/helper" "$root/mcp-headers.sh" 700
    printf '[ok] Saved MCP token.\nHeaders helper script:\n%s/mcp-headers.sh\n' "$root"
}

check_aws_dir() {
    check_dir "$1"
    # Keep the unquoted dotenv value literal and the volume spec unambiguous.
    case "$1" in
        *..*|*:*|*=*|*'$'*|*'#'*|*\\*|*'"'*|*"'"*|*' '|*[[:cntrl:]]*) die "Invalid AWS directory." ;;
    esac
    [ -d "$1" ] && [ ! -L "$1" ] || die "AWS directory missing or unsafe. Run etchbi aws-profile --off to disable."
}

require_override() {
    [ -f "$root/docker-compose.aws.yml" ] || die "Missing AWS override. Run etchbi update."
}

configure_aws() {
    [ -f "$config" ] || die "EtchBI is not installed. Run the installer."
    if [ "$#" = 0 ]; then
        aws_profile=$(setting AWS_PROFILE "$source_env")
        if [ -n "$aws_profile" ]; then validate AWS_PROFILE "$aws_profile"; fi
        printf '%s\n' "${aws_profile:-AWS profile mount is disabled.}"
        return
    fi
    awk -F= '$1!~/^ETCHBI_AWS_(PROFILE|DIR)$/' "$config" > "$work/config"
    if [ "$1" = --off ] && [ "$#" = 1 ]; then
        atomic_copy "$work/config" "$config" 600
        echo '[ok] Disabled AWS profile mount. Run etchbi restart to apply.'
        return
    fi
    aws_profile=$1
    validate AWS_PROFILE "$aws_profile"
    aws_dir=$HOME/.aws
    if [ "$#" != 1 ]; then
        [ "$#" = 3 ] && [ "$2" = --aws-dir ] && [ "$1" != --off ] ||
            die "Usage: etchbi aws-profile [NAME [--aws-dir PATH] | --off]"
        aws_dir=$3
    fi
    require_override
    check_aws_dir "$aws_dir"
    printf 'ETCHBI_AWS_PROFILE=%s\nETCHBI_AWS_DIR=%s\n' "$aws_profile" "$aws_dir" >> "$work/config"
    atomic_copy "$work/config" "$config" 600
    printf '[ok] Configured AWS profile %s. Run etchbi restart to apply.\n' "$aws_profile"
    if [ "$os" = Linux ]; then echo 'On Linux, the container user needs read access to the host AWS files.'; fi
}

compose() {
    if [ -n "$aws_profile" ]; then
        check_aws_dir "$aws_dir"
        require_override
        export ETCHBI_AWS_PROFILE="$aws_profile" ETCHBI_AWS_DIR="$aws_dir"
        set -- -f "$root/docker-compose.aws.yml" "$@"
    fi
    check_local_docker
    ETCHBI_IMAGE=$image ETCHBI_PORT=$port docker compose -p "$project" --env-file "$config" \
        -f "$root/docker-compose.yml" "$@"
}

# Suppress diagnostics containing private settings, including Compose parse errors.
diagnostics() {
    token_file=/dev/null
    if [ -f "$root/mcp-token" ]; then token_file=$root/mcp-token; fi
    awk -F= '
        function add_secret(s) {
            if (length(s)>0) secret[++n]=s
        }
        FILENAME==ARGV[2] {add_secret($0); next}
        FILENAME==ARGV[1] {
            if ($1~/(_KEY|_TOKEN|_PASSWORD|_SECRET|DATABASE_URL)$/ && length($0)>length($1)+1) {
                raw=substr($0,length($1)+2)
                if (length(raw)>=2 && substr(raw,1,1)=="\047" && substr(raw,length(raw),1)=="\047") {
                    inner=substr(raw,2,length(raw)-2)
                    if (length(inner)>0) {
                        add_secret(raw)
                        add_secret(inner)
                    }
                } else if (length(raw)>=2 && substr(raw,1,1)=="\"" && substr(raw,length(raw),1)=="\"") {
                    inner=substr(raw,2,length(raw)-2)
                    if (length(inner)>0) {
                        add_secret(raw)
                        add_secret(inner)
                        gsub(/\\"/, "\"", inner)
                        gsub(/\\\\/, "\\", inner)
                        add_secret(inner)
                    }
                } else {
                    add_secret(raw)
                }
            }
            next
        }
        {
            for (i=1;i<=n;i++) if (index($0,secret[i])) next
            if ($0 !~ /(_KEY|_TOKEN|_PASSWORD|_SECRET|DATABASE_URL|[.]env)/) print
        }
    ' "$source_env" "$token_file" "$work/log" >&2
}

run() {
    failure=$1
    shift
    if "$@" >"$work/log" 2>&1; then
        if [ "$verbose" = 1 ]; then diagnostics 2>&1; fi
    else
        echo "[error] $failure" >&2
        diagnostics 2>&1 | tail -n 12 >&2
        exit 1
    fi
}

atomic_copy() {
    check_target "$2"
    pending=$(mktemp "${2%/*}/.etchbi.XXXXXXXX")
    cat "$1" > "$pending"
    chmod "$3" "$pending"
    mv -f "$pending" "$2"
    pending=''
}

save_install() {
    mkdir -p "$root" "$bin"
    chmod 700 "$root"
    awk -F= '$1!~/^ETCHBI_(IMAGE|VERSION|PORT|PROJECT)$/' "$source_env" > "$work/config"
    {
        printf 'ETCHBI_PROJECT=%s\n' "$project"
        printf 'ETCHBI_IMAGE=%s\n' "$image"
        if [ -n "$version" ]; then printf 'ETCHBI_VERSION=%s\n' "$version"; fi
        printf 'ETCHBI_PORT=%s\n' "$port"
    } >> "$work/config"
    for file in install.sh docker-compose.yml docker-compose.aws.yml verify-release.sh cosign.pub; do
        if [ -f "$stage/$file" ]; then
            atomic_copy "$stage/$file" "$root/$file" 600
        else
            rm -f "$root/$file"
        fi
    done
    printf 'managed-by=etchbi-cli\n' > "$work/managed"
    atomic_copy "$work/managed" "$root/.etchbi-managed" 600
    atomic_copy "$work/config" "$config" 600
    source_env=$config
    {
        head -n 1 "$stage/etchbi-cli.sh"
        printf '# root=%s\n# bin=%s\n# project=%s\n' "$root" "$bin" "$project"
        sed '1d' "$stage/etchbi-cli.sh"
    } > "$work/cli"
    atomic_copy "$work/cli" "$bin/etchbi" 755
    case ":$PATH:" in
        *":$bin:"*) ;;
        *) escaped=$(printf '%s' "$bin" | sed 's/[\\"$`]/\\&/g')
            # shellcheck disable=SC2016
            printf 'export PATH="%s:$PATH"\n' "$escaped" ;;
    esac
}

browser() {
    if [ "$no_open" = 1 ] || [ -n "${SSH_CONNECTION:-}" ]; then return; fi
    if [ "$os" = Darwin ]; then
        open "$url" >/dev/null 2>&1 || :
    elif [ -n "${DISPLAY:-}${WAYLAND_DISPLAY:-}" ]; then
        xdg-open "$url" >/dev/null 2>&1 || :
    fi
}

start() {
    url=http://localhost:$port
    timeout=${ETCHBI_START_TIMEOUT:-180}
    validate START_TIMEOUT "$timeout"
    up_help=$(docker compose up --help 2>/dev/null || :)
    case "$up_help" in
        *--wait*)
            set -- up -d --no-build --wait
            case "$up_help" in
                *--wait-timeout*) set -- "$@" --wait-timeout "$timeout" ;;
            esac
            run "EtchBI could not start. Check etchbi logs." compose "$@" ;;
        *)
            run "EtchBI could not start. Check etchbi logs." compose up -d --no-build
            remaining=$timeout
            while :; do
                code=$(curl -q -s --noproxy '*' --max-time 3 -o /dev/null -w '%{http_code}' "$url/health" 2>/dev/null || :)
                [ "$code" = 200 ] && break
                [ "$remaining" -gt 0 ] || die "Timed out waiting for EtchBI to pass health checks. Check etchbi logs."
                sleep 1
                remaining=$((remaining - 1))
            done ;;
    esac
    echo "[ok] EtchBI is ready at $url"
    browser
}

install_release() {
    stage=$1 image=$2 version=$3 requested=$4 require=$5 verbose=$6 dry=$7 no_open=$8 yes_flag=$9
    if [ -z "$image" ]; then load_release; fi
    validate IMAGE "$image"
    if [ -n "$version" ]; then validate VERSION "$version"; fi
    if [ -n "$requested" ]; then validate PORT "$requested"; fi
    check_managed_or_empty
    if [ "$old_image" = "$image" ]; then
        echo '[info] Already on the requested digest.'
        version=${version:-$old_version}
    fi
    if [ "$dry" = 1 ]; then
        echo "[info] Would install $image in $root for $project."
        return
    fi
    echo '[2/5] Checking Docker and localhost ports'
    ensure_docker
    choose_port
    echo '[3/5] Checking release signature'
    verify_image
    echo '[4/5] Pulling the pinned image'
    run "Could not pull the EtchBI image. Check registry access." docker pull "$image"
    save_install
    echo '[5/5] Starting EtchBI and waiting for health checks'
    start
}

probe() {
    printf '%s ' "$1"
    curl -q -s --noproxy '*' --max-time 3 -o /dev/null -w '%{http_code}' "$url$1" 2>/dev/null || :
    echo
}

docker_state() {
    printf 'Docker CLI: '
    docker --version 2>/dev/null || echo missing
    printf 'Context: '
    docker context show 2>/dev/null || echo unavailable
    if docker info >/dev/null 2>&1; then echo 'Daemon running'; else echo 'Daemon unavailable'; fi
    docker compose version 2>/dev/null || echo 'Compose v2 unavailable'
}

show_version() {
    digest=${image##*:}
    printf 'EtchBI %s (%.12s)\n%s\n' "${version:-custom}" "$digest" "$image"
}

main() {
    action=${1:-help}
    if [ "$#" -gt 0 ]; then shift; fi
    case "$action" in
        help|--help)
            echo 'etchbi start|stop|restart|status|open|logs [service] [-f] [--tail N]'
            echo 'etchbi update [--yes] [--require-verify] [--image REF] [--no-open] [--verbose]'
            echo 'etchbi mcp-token [--stdin] | etchbi mcp-headers'
            echo 'etchbi aws-profile [NAME [--aws-dir PATH] | --off]'
            echo 'etchbi doctor|version|help|uninstall [--purge] [--yes]'
            return ;;
    esac
    env_project_set=0
    if [ "${ETCHBI_PROJECT+x}" = x ]; then env_project_set=1; fi
    root=$(default_value root)
    bin=$(default_value bin)
    project=$(default_value project)
    root=${ETCHBI_HOME-${root:-"$HOME/.etchbi"}}
    bin=${ETCHBI_BIN_DIR-${bin:-"$HOME/.local/bin"}}
    project=${ETCHBI_PROJECT-${project:-etchbi-install}}
    check_dir "$root"
    check_dir "$bin"
    validate PROJECT "$project"
    config=$root/.env
    for file in .env .etchbi-managed mcp-token mcp-headers.sh docker-compose.yml \
        docker-compose.aws.yml verify-release.sh install.sh cosign.pub; do
        check_target "$root/$file"
    done
    check_target "$bin/etchbi"
    os=$(uname -s)
    work=$(mktemp -d)
    pending=''
    trap 'rm -rf "$work"; if [ -n "$pending" ]; then rm -f "$pending"; fi' EXIT
    trap 'exit 1' HUP INT TERM
    source_env=/dev/null
    if [ -f "$config" ]; then source_env=$config; fi
    case "$action" in
        mcp-token) save_token "$@"; return ;;
        mcp-headers)
            [ "$#" = 0 ] || die "Usage: etchbi mcp-headers"
            [ -f "$root/mcp-token" ] || die "No MCP token. Run etchbi mcp-token."
            awk -v headers=1 "$token_filter" "$root/mcp-token" || die "Invalid MCP token."
            return ;;
        aws-profile) configure_aws "$@"; return ;;
    esac
    aws_profile=$(setting AWS_PROFILE "$source_env")
    aws_dir=$(setting AWS_DIR "$source_env")
    if [ -n "$aws_profile" ]; then
        validate AWS_PROFILE "$aws_profile"
        check_aws_dir "$aws_dir"
    fi
    saved_project=$(setting PROJECT "$source_env")
    if [ -n "$saved_project" ]; then
        validate PROJECT "$saved_project"
        if [ "$env_project_set" = 0 ]; then project=$saved_project; fi
    fi
    saved_bind=$(setting BIND_HOST "$source_env")
    bind_host=${ETCHBI_BIND_HOST-${saved_bind:-127.0.0.1}}
    if [ -z "$bind_host" ]; then bind_host=127.0.0.1; fi
    validate BIND_HOST "$bind_host"
    old_image=$(setting IMAGE "$source_env")
    old_version=$(setting VERSION "$source_env")
    port=$(setting PORT "$source_env")
    if [ -n "$old_image" ]; then validate IMAGE "$old_image"; fi
    if [ -n "$old_version" ]; then validate VERSION "$old_version"; fi
    if [ -n "$port" ]; then validate PORT "$port"; fi
    if [ "$action" = _install ]; then install_release "$@"; return; fi
    image=$old_image version=$old_version port=${port:-8000}
    url=http://localhost:$port
    yes_flag=${ETCHBI_YES:-0} verbose=0 purge=0 no_open=0
    case "$action" in
        doctor)
            echo "$os $(uname -m) ETCHBI_HOME=$root"
            docker_state
            for tool in cosign jq bash; do
                command -v "$tool" || echo "$tool missing"
            done
            echo "Port $port"
            probe /health
            probe /api/auth/session
            return ;;
        update)
            echo '[warn] Back up your database and secrets before updating.'
            export ETCHBI_HOME="$root" ETCHBI_BIN_DIR="$bin" ETCHBI_PROJECT="$project"
            sh "$root/install.sh" "$@"
            return ;;
        logs) compose logs "$@"; return ;;
    esac
    for flag do
        case "$action:$flag" in
            uninstall:--purge) purge=1 ;;
            *:--yes) yes_flag=1 ;;
            *:--verbose) verbose=1 ;;
            *:--no-open) no_open=1 ;;
            *) die "Unknown option. See etchbi help." ;;
        esac
    done
    [ -n "$image" ] || die "EtchBI is not installed. Run the installer."
    case "$action" in
        version|--version) show_version ;;
        status)
            check_local_docker
            docker_state
            show_version
            echo "$url"
            probe /health
            verbose=1
            run "Could not read container status." compose ps ;;
        open) browser ;;
        start) ensure_docker; start ;;
        restart) ensure_docker; run "Could not stop EtchBI." compose down; start ;;
        stop) ensure_docker; run "Could not stop EtchBI." compose down ;;
        uninstall)
            if [ "$purge" = 1 ]; then
                [ -f "$root/.etchbi-managed" ] ||
                    die "Refusing to purge unmanaged directory: $root"
                if [ "$yes_flag" != 1 ]; then
                    read_tty "Type DELETE to erase EtchBI data and secrets: "
                    [ "$reply" = DELETE ] || die "Cancelled."
                fi
                ensure_docker
                run "Could not remove EtchBI volumes." compose down -v
                rm -f "$config" "$root/.etchbi-managed" "$root/docker-compose.yml" \
                    "$root/mcp-token" "$root/mcp-headers.sh" "$root/docker-compose.aws.yml" \
                    "$root/verify-release.sh" "$root/install.sh" "$root/cosign.pub" "$bin/etchbi"
                rmdir "$root" 2>/dev/null || echo "[info] Kept other files in $root."
            else
                ensure_docker
                run "Could not stop EtchBI." compose down
                echo "[info] Kept volumes and $config. Run etchbi uninstall --purge to remove them."
            fi ;;
        *) die "Unknown command. See etchbi help." ;;
    esac
}

main "$@"
