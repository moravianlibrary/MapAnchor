#!/bin/sh
set -eu

main() {
    repo="moravianlibrary/MapAnchor"
    python_version="3.13"
    docs="https://moravianlibrary.github.io/MapAnchor"

    check_platform
    need_downloader

    uv=$(find_uv)
    if [ -z "$uv" ]; then
        say "Installing uv, the tool that installs MapAnchor and its Python..."
        download https://astral.sh/uv/install.sh | sh || fail "uv could not be installed."
        uv=$(find_uv)
        [ -n "$uv" ] || fail "uv was installed but cannot be found. Open a new terminal and run this line again."
    fi

    tag="${MAPANCHOR_VERSION:-}"
    if [ -z "$tag" ]; then
        tag=$(latest_tag) || fail "could not reach GitHub to find the latest MapAnchor release."
    fi
    case "$tag" in
        v[0-9]*) ;;
        *) fail "could not find the latest MapAnchor release (got '$tag')." ;;
    esac

    bin=$("$uv" tool dir --bin)
    PATH=$(path_without "$bin") "$uv" tool update-shell >/dev/null 2>&1 || true
    PATH="$bin:$PATH"
    export PATH

    say "Installing MapAnchor $tag. This downloads about a hundred megabytes and takes a minute or two..."
    "$uv" tool install --force --python "$python_version" \
        "mapanchor[api] @ https://github.com/$repo/archive/refs/tags/$tag.zip" \
        || fail "uv could not install MapAnchor $tag."

    "$bin/mapanchor" --version >/dev/null 2>&1 || fail "MapAnchor was installed but does not start."

    say ""
    say "MapAnchor $tag is installed."
    say "Close this terminal window, open a new one, and type:  mapanchor app"
    say "The first start downloads the place names (about 117 MB) once."
}

say() {
    printf '%s\n' "$*"
}

fail() {
    printf '\nMapAnchor install failed: %s\n' "$*" >&2
    printf 'Help: %s/troubleshooting/\n' "$docs" >&2
    exit 1
}

check_platform() {
    os=$(uname -s)
    case "$os" in
        Linux | Darwin) ;;
        *) fail "unsupported system '$os'. On Windows, use the PowerShell line from $docs/install/" ;;
    esac
}

need_downloader() {
    if command -v curl >/dev/null 2>&1; then
        return
    fi
    if command -v wget >/dev/null 2>&1; then
        return
    fi
    fail "neither curl nor wget is installed."
}

download() {
    if command -v curl >/dev/null 2>&1; then
        curl -LsSf "$1"
    else
        wget -qO- "$1"
    fi
}

latest_tag() {
    url="https://github.com/$repo/releases/latest"
    if command -v curl >/dev/null 2>&1; then
        final=$(curl -fsSLI -o /dev/null -w '%{url_effective}' "$url") || return 1
    else
        final=$(wget -S --spider "$url" 2>&1 | sed -n 's/^ *[Ll]ocation: *//p' | tail -n 1 | tr -d '\r' | sed 's/ .*//') || return 1
    fi
    printf '%s\n' "${final##*/}"
}

path_without() {
    printf '%s\n' "$PATH" | tr ':' '\n' | grep -vxF "$1" | grep -vxF "$1/" | paste -sd: -
}

find_uv() {
    if command -v uv >/dev/null 2>&1; then
        command -v uv
        return
    fi
    for dir in "${XDG_BIN_HOME:-}" "$HOME/.local/bin" "${CARGO_HOME:-$HOME/.cargo}/bin"; do
        if [ -n "$dir" ] && [ -x "$dir/uv" ]; then
            printf '%s\n' "$dir/uv"
            return
        fi
    done
}

main "$@"
