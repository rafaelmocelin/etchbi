#!/bin/sh
set -eu

die() {
    printf '[error] %s\n' "$*" >&2
    exit 1
}

safe_dir() {
    case "$1" in
        ''|/|"$HOME"|*/|*/.|*/..|*/../*|*/./*|*//*|*'
'*) die "Unsafe installation directory." ;;
        /*) ;;
        *) die "Use an absolute installation directory." ;;
    esac
    [ ! -L "$1" ] || die "Refusing symlink: $1"
}

fetch() {
    name=$1
    set -- -q -fsSL --proto "$protocol" --proto-redir "$protocol"
    if [ "$tls" = 1 ]; then set -- "$@" --tlsv1.2; fi
    curl "$@" -o "$stage/$name" "$base/$name" || die "Could not download $name. Check the release URL."
}

artifact() {
    fetch "$1"
    expected=$(awk -v file="$1" '
        length($0)==66+length(file) && substr($0,65)=="  " file {
            n++; print substr($0,1,64)
        }
        END { if (n!=1) exit 1 }
    ' "$stage/SHA256SUMS") || die "Missing or duplicate checksum for $1."
    if command -v sha256sum >/dev/null; then
        actual=$(sha256sum < "$stage/$1")
    else
        actual=$(shasum -a 256 < "$stage/$1")
    fi
    [ "${actual%% *}" = "$expected" ] || die "Checksum mismatch for $1."
}

main() {
    umask 077
    export LC_ALL=C
    ETCHBI_HOME=${ETCHBI_HOME-"$HOME/.etchbi"}
    ETCHBI_BIN_DIR=${ETCHBI_BIN_DIR-"$HOME/.local/bin"}
    export ETCHBI_HOME ETCHBI_BIN_DIR
    project_set=0
    if [ "${ETCHBI_PROJECT+x}" = x ]; then project_set=1; fi
    image='' version='' port='' require=0 verbose=0 dry=0 no_open=0
    yes_flag=${ETCHBI_YES:-0}
    while [ "$#" -gt 0 ]; do
        case "$1" in
            --help)
                echo 'Install EtchBI [--yes] [--dir PATH] [--bin-dir PATH] [--port N]'
                echo '  [--project NAME] [--image REPO@sha256:DIGEST] [--version vX.Y.Z]'
                echo '  [--require-verify] [--no-open] [--verbose] [--dry-run]'
                return ;;
            --yes) yes_flag=1 ;;
            --require-verify) require=1 ;;
            --no-open) no_open=1 ;;
            --verbose) verbose=1 ;;
            --dry-run) dry=1 ;;
            --dir|--bin-dir|--port|--project|--image|--version)
                [ -n "${2-}" ] || die "Missing value for $1."
                case "$1" in
                    --dir) ETCHBI_HOME=$2 ;;
                    --bin-dir) ETCHBI_BIN_DIR=$2 ;;
                    --port) port=$2 ;;
                    --project) ETCHBI_PROJECT=$2; project_set=1 ;;
                    --image) image=$2 ;;
                    --version) version=$2 ;;
                esac
                shift ;;
            *) die "Unknown option. See --help." ;;
        esac
        shift
    done

    case "$(uname -s)" in Darwin|Linux) ;; *) die "EtchBI requires macOS or Linux." ;; esac
    case "$(uname -m)" in x86_64|amd64|arm64|aarch64) ;; *) die "Use an x86-64 or ARM64 machine." ;; esac
    safe_dir "$ETCHBI_HOME"
    safe_dir "$ETCHBI_BIN_DIR"
    command -v curl >/dev/null || die "Install curl first."
    command -v sha256sum >/dev/null || command -v shasum >/dev/null || die "Install sha256sum or shasum."
    base=${ETCHBI_BASE_URL:-https://rafaelmocelin.github.io/etchbi}
    base=${base%/}
    protocol='=https'
    case "$base" in
        https://?*) ;;
        http://?*) [ "${ETCHBI_ALLOW_INSECURE_BASE_URL:-0}" = 1 ] || die "ETCHBI_BASE_URL requires https://"
            protocol='=http,https' ;;
        *) die "Invalid ETCHBI_BASE_URL. Use https://" ;;
    esac
    tls=0
    if curl -q --tlsv1.2 --version >/dev/null 2>&1; then tls=1; fi
    stage=$(mktemp -d)
    trap 'rm -rf "$stage"' EXIT
    trap 'exit 1' HUP INT TERM
    echo '[1/5] Downloading and checking EtchBI files'
    fetch SHA256SUMS
    artifact install.sh
    artifact etchbi-cli.sh
    if [ -z "$image" ]; then artifact latest.env; fi
    artifact docker-compose.yml
    if grep -Eq '(^|[[:space:]])docker-compose[.]aws[.]yml([[:space:]]|$)' "$stage/SHA256SUMS"; then
        artifact docker-compose.aws.yml
    fi
    artifact verify-release.sh
    if grep -Eq '(^|[[:space:]])cosign\.pub([[:space:]]|$)' "$stage/SHA256SUMS"; then
        artifact cosign.pub
    elif [ "$require" = 1 ]; then
        die "Signature verification requires a published cosign.pub, cosign 2.x, jq and bash."
    fi
    if [ "$project_set" = 1 ]; then export ETCHBI_PROJECT; fi
    sh "$stage/etchbi-cli.sh" _install "$stage" "$image" "$version" "$port" \
        "$require" "$verbose" "$dry" "$no_open" "$yes_flag"
}

main "$@"
