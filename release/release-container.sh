#!/bin/bash

# Run the NetworkManager release process (release.sh) inside a Fedora
# container, so a release can be cut from any host that has podman (not just a
# Fedora box).
#
# Clone and push go over HTTPS using the api token (oauth2:<token>@), so no
# ssh-agent or ssh key is needed. Tag signing uses a smartcard (Nitrokey): the
# USB device is passed into the container, which runs its own scdaemon/gpg-agent
# and prompts for the card PIN with pinentry-curses on its own terminal. No gpg
# private key is copied into the container.
#
# Usage:
#   NM_RELEASE_TOKEN=<gitlab-api-token> \
#     release/release-container.sh devel|rc1|rc|major|major-post|minor [release.sh args...]
# (also symlinked at contrib/fedora/rpm/release-container.sh in the NM checkout)
#
# Must run from an interactive terminal: the card has a forced signature PIN, so
# pinentry runs once per signed tag (rc1 signs two).
#
# By default this is a dry run (release.sh does not push); pass --no-test for
# the real thing. The dry run still builds the RPMs and tarball inside the
# container, which validates the build on Fedora before any push. Built tarballs
# and checksums are copied to $NM_RELEASE_OUT even after a failed release.
#
# Env overrides:
#   NM_RELEASE_TOKEN    GitLab api token, needs api scope (required)
#   NM_RELEASE_HOST     only gitlab.freedesktop.org is supported by release.sh
#   NM_RELEASE_PROJECT  NetworkManager/NetworkManager (other projects: dry run only)
#   NM_RELEASE_SIGNKEY  gpg key id for signing (default: git config user.signingkey)
#   NM_RELEASE_CARD_USB smartcard USB vendor:product (default: 20a0:42b2, Nitrokey 3A)
#   NM_RELEASE_BRANCH   branch to release from (default: main; set nm-1-X
#                       for rc/major/minor)
#   NM_RELEASE_OUT      host dir for built tarballs (default: ./release-out)
#   NM_SRC              NetworkManager checkout (default: ~/rh-src/NetworkManager)

die() { echo "release-container: $*" >&2; exit 1; }

check_target() {
    # Upstream always authenticates on freedesktop.org and publishes to project 411.
    [[ $NM_RELEASE_HOST == gitlab.freedesktop.org ]] ||
        die "release.sh requires gitlab.freedesktop.org"
    local arg
    for arg; do
        if [[ $arg == --no-test && $NM_RELEASE_PROJECT != NetworkManager/NetworkManager ]]; then
            die "publishing requires NM_RELEASE_PROJECT=NetworkManager/NetworkManager"
        fi
    done
}

release_mode() {
    while (( $# )); do
        case $1 in
            --gitlab-token) shift ;;
            devel|rc1|rc|major|major-post|minor) echo "$1"; return ;;
        esac
        shift
    done
    return 1
}

checkout_release() {
    local refs=("refs/notes/*:refs/notes/*")
    # Older stable releases compare against main and newer local stable heads.
    if [[ $BRANCH == nm-* ]]; then
        refs+=("refs/heads/nm-*:refs/heads/nm-*")
    fi
    git fetch -q origin "${refs[@]}"
    [[ -z $BRANCH ]] || git checkout "$BRANCH"
}

export_pair() (
    local archive=$1 out=$2 stage
    [[ ! -d $out/${archive##*/} && ! -d $out/${archive##*/}.sha256sum ]] || return 1
    stage=$(mktemp -d "$out/.release.XXXXXXXX") || return 1
    trap 'rm -rf -- "$stage"' EXIT
    # A missing checksum or interrupted copy must not overwrite an earlier build.
    cp -- "$archive" "$archive.sha256sum" "$stage/" &&
        mv -v -- "$stage"/* "$out/"
)

# The upstream release POST can exit zero on an HTTP error. Check the record
# and both package links after exporting every build, without repeating a POST.
verify_release() {
    local archive=$1 api=https://gitlab.freedesktop.org/api/v4/projects/411
    local tag=${archive#NetworkManager-}
    tag=${tag%.tar.xz}
    curl -qfsS --max-time 30 -H @- "$api/releases/$tag" <<<"PRIVATE-TOKEN: $NM_RELEASE_TOKEN" |
        jq -es --arg tag "$tag" --arg url "$api/packages/generic/NetworkManager/$tag/$archive" '
            length == 1 and (.[0] | .tag_name == $tag and
                ([.assets.links[].url] | index($url) != null and index($url + ".sha256sum") != null))
        ' >/dev/null
}

run_release() {
    local source=$1 out=$2 status=0 archive sum mode
    local exported=0 candidate=0 development=0
    shift 2
    mode=$(release_mode "$@") || return 1
    local -a codes archives
    set -o pipefail
    ./contrib/fedora/rpm/release.sh "$@" --gitlab-token "$NM_RELEASE_TOKEN" 2>&1 \
        | stdbuf -oL sed -e "s|${NM_RELEASE_TOKEN}|<REDACTED>|g" | tee "$out/release-$mode.log" || {
        codes=("${PIPESTATUS[@]}")
        status=${codes[0]}
        if (( status == 0 )); then status=1; fi
    }

    # An upload can fail after the refs were pushed. Keep every completed build.
    shopt -s nullglob
    archives=("$source"/NetworkManager-*.tar.xz)
    for archive in "${archives[@]}"; do
        if export_pair "$archive" "$out"; then
            ((++exported))
            case $archive in
                *-rc1.tar.xz) candidate=1 ;;
                *-dev.tar.xz) development=1 ;;
            esac
        else
            echo "release-container: could not export $archive and its checksum" >&2
            if (( status == 0 )); then status=1; fi
        fi
    done
    for sum in "$source"/NetworkManager-*.tar.xz.sha256sum; do
        if [[ ! -f ${sum%.sha256sum} ]]; then
            echo "release-container: no tarball for $sum" >&2
            if (( status == 0 )); then status=1; fi
        fi
    done
    (( status == 0 )) || return "$status"
    if [[ $mode == rc1 ]]; then
        (( exported == 2 && candidate && development )) ||
            die "rc1 requires the release candidate and next development tarballs with checksums"
    else
        (( exported == 1 )) || die "$mode requires one tarball with checksum"
    fi
    local arg
    for arg; do
        [[ $arg == --no-test ]] || continue
        for archive in "${archives[@]}"; do
            if ! verify_release "${archive##*/}"; then
                echo "release-container: could not confirm ${archive##*/} on GitLab. Inspect refs, packages and release before retrying." >&2
                status=1
            fi
        done
        break
    done
    return "$status"
}

[[ ${BASH_SOURCE[0]} == "$0" ]] || return 0
set -e

: "${NM_RELEASE_HOST:=gitlab.freedesktop.org}"
: "${NM_RELEASE_PROJECT:=NetworkManager/NetworkManager}"
check_target "$@"

DIR="$(realpath "${NM_SRC:-$HOME/rh-src/NetworkManager}")"
[ -f "$DIR/contrib/fedora/rpm/release.sh" ] || die "$DIR is not a NetworkManager checkout (set NM_SRC)"
cd "$DIR"

MODE=$(release_mode "$@") || die "give a release mode (devel|rc1|rc|major|major-post|minor)"
[ -t 0 ] || die "must run from an interactive terminal (the card needs a PIN via pinentry)"

FEDORA_VERSION="$(sed '/^    tier: 1/,/^  - name/!d' .gitlab-ci/config.yml | sed -n "s/^      - '\([0-9]\+\)'$/\1/p" | sed -n 1p)"
[ -n "$FEDORA_VERSION" ] || die "cannot detect tier-1 Fedora version from .gitlab-ci/config.yml"
IMAGE="nm-release:f$FEDORA_VERSION"

: "${NM_RELEASE_SIGNKEY:=$(git config --get user.signingkey)}"
: "${NM_RELEASE_CARD_USB:=20a0:42b2}"
: "${NM_RELEASE_OUT:=$DIR/release-out}"
[ -n "$NM_RELEASE_TOKEN" ]   || die "set NM_RELEASE_TOKEN to a GitLab api token"
[ -n "$NM_RELEASE_SIGNKEY" ] || die "set NM_RELEASE_SIGNKEY or git config user.signingkey"

if ! podman image exists "$IMAGE"; then
    echo "Building $IMAGE ..."
    podman build --tag "$IMAGE" -f - "$DIR" <<EOF
FROM fedora:$FEDORA_VERSION
COPY contrib/fedora/REQUIRED_PACKAGES /root/REQUIRED_PACKAGES
RUN dnf -y upgrade \
 && NM_NO_EXTRA=1 NM_INSTALL="dnf install -y --allowerasing" bash /root/REQUIRED_PACKAGES \
 && dnf install -y gnupg2 pinentry pcsc-lite pcsc-lite-ccid libusb1 \
 && dnf clean all
EOF
fi

# Locate the smartcard's USB node. Bus/device numbers renumber on replug, so
# derive them from the vendor:product id rather than hardcoding.
read -r BUS DEV < <(lsusb -d "$NM_RELEASE_CARD_USB" | sed -nE 's/^Bus ([0-9]+) Device ([0-9]+):.*/\1 \2/p' | head -1)
[ -n "$BUS" ] || die "smartcard $NM_RELEASE_CARD_USB not found on USB (is it plugged in?)"
USB_NODE="/dev/bus/usb/$BUS/$DEV"
[ -e "$USB_NODE" ] || die "USB node $USB_NODE does not exist"

CLONE_URL="https://oauth2:${NM_RELEASE_TOKEN}@${NM_RELEASE_HOST}/${NM_RELEASE_PROJECT}.git"

# Check the token before the ~25 min build; release.sh only checks it after.
# The endpoint intermittently returns gateway errors, retry with backoff.
BACKOFF=5
for i in 1 2 3 4 5; do
    CODE="$(curl -s -o /dev/null -w '%{http_code}' --max-time 30 \
        --header "PRIVATE-TOKEN: $NM_RELEASE_TOKEN" \
        "https://$NM_RELEASE_HOST/api/v4/personal_access_tokens/self")" || CODE=000
    [ "$CODE" = 200 ] && break
    echo "release-container: token preflight got HTTP $CODE (attempt $i/5)" >&2
    sleep "$BACKOFF"
    BACKOFF=$((BACKOFF * 2))
done
[ "$CODE" = 200 ] || die "token preflight failed (HTTP $CODE): check NM_RELEASE_TOKEN (api scope) and https://$NM_RELEASE_HOST"

FPR="$(gpg --fingerprint --with-colons "$NM_RELEASE_SIGNKEY" | awk -F: '/^fpr:/{print $10; exit}')"
[ -n "$FPR" ] || die "cannot find gpg key $NM_RELEASE_SIGNKEY"
PUBKEY="$(mktemp)"
trap 'rm -f "$PUBKEY"' EXIT
gpg --export "$NM_RELEASE_SIGNKEY" > "$PUBKEY"
mkdir -p "$NM_RELEASE_OUT"
LOG="$NM_RELEASE_OUT/release-$MODE.log"

# Release the card from the host so the container's scdaemon can claim it. The
# host gpg-agent respawns scdaemon on demand later. Do not use gpg on the host
# during the run, or the host re-grabs the card and the container loses it.
gpgconf --kill scdaemon 2>/dev/null || true

# -it: the container needs a real terminal so its pinentry-curses can prompt for
# the card PIN. Output is NOT piped on the host (a pipe breaks -t and curses);
# logging and token redaction happen inside the container instead.
#
# Bind-mount the whole /dev/bus/usb so libusb/CCID can enumerate the reader (a
# single --device node is not enough to find it). Rootless podman maps container
# root to the host uid, which the card node's ACL grants access to. keep-groups
# preserves host supplementary groups in case the reader is group-owned.
# shellcheck disable=SC2016
podman run --rm -it \
    --network host \
    -v /dev/bus/usb:/dev/bus/usb \
    -v /run/udev:/run/udev:ro \
    --group-add keep-groups \
    -e NM_RELEASE_TOKEN \
    -e CLONE_URL="$CLONE_URL" \
    -e SIGNKEY="$NM_RELEASE_SIGNKEY" \
    -e FPR="$FPR" \
    -e BRANCH="$NM_RELEASE_BRANCH" \
    -e GIT_NAME="$(git config --get user.name)" \
    -e GIT_EMAIL="$(git config --get user.email)" \
    -v "$PUBKEY:/root/pubkey.gpg:ro" \
    -v "$NM_RELEASE_OUT:/out:Z" \
    "$IMAGE" \
    bash -euc "$(declare -f die release_mode checkout_release export_pair verify_release run_release)"'
        install -d -m 700 ~/.gnupg
        printf "pinentry-program /usr/bin/pinentry-curses\npinentry-timeout 300\n" > ~/.gnupg/gpg-agent.conf
        gpg --import /root/pubkey.gpg
        echo "$FPR:6:" | gpg --import-ownertrust

        # Fedora scdaemon reaches the card through pcscd. Start it with polkit
        # auth disabled: there is no D-Bus/polkit in the container, and pcscd
        # would otherwise reject scdaemon as an unauthorized client.
        pcscd --disable-polkit 2>/dev/null || true
        gpg --card-status   # generates the card key stubs; fails loudly if no reader

        # rc1 signs two tags with a ~10 min build between them. The card powers
        # down / USB-autosuspends when idle, so the second signature can hit
        # "please insert the card". A light periodic probe keeps it awake.
        ( while :; do gpg-connect-agent "SCD SERIALNO" /bye >/dev/null 2>&1 || true; sleep 60; done ) &
        trap "kill $! 2>/dev/null || true" EXIT

        git clone --branch main "$CLONE_URL" /src
        cd /src
        checkout_release
        git config user.name  "${GIT_NAME:-NetworkManager}"
        git config user.email "${GIT_EMAIL:-networkmanager@example.com}"
        git config user.signingkey "$SIGNKEY"
        git config commit.gpgsign true

        # release.sh output is piped to tee below, so gpg cannot autodetect the
        # terminal; point GPG_TTY at the container pty (from -it) so pinentry-curses
        # can draw the PIN prompt. Without this it fails with "Inappropriate ioctl".
        GPG_TTY="$(tty)"; export GPG_TTY
        gpg-connect-agent updatestartuptty /bye >/dev/null 2>&1 || true

        run_release /tmp /out "$@"
    ' _ "$@"
echo "release-container: full log at $LOG" >&2
