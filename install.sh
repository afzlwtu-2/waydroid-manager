#!/usr/bin/env bash
# Waydroid Manager installer.
#
#   curl -fsSL https://raw.githubusercontent.com/afzlwtu-2/waydroid-manager/main/install.sh | bash
#
# Installs wmctl system-wide in /opt/waydroid-manager, installs host packages,
# and authorizes only the root-owned wmctl-helper for members of the
# "waydroid-manager" group (sudo rule and/or polkit rule). You type your password
# once here; wmctl and its systemd units then run without asking.
#
# Options (after `bash -s --` when piping):
#   --yes            answer yes to every prompt
#   --no-deps        don't install host packages
#   --with-magisk    install the Magisk bootstrap with waydroid_script if missing
#   --ref REF        Git branch or tag to install (default: main)
#   --user NAME      desktop user to authorize (default: the invoking user)
#   --uninstall      remove wmctl, the helper rules and /opt/waydroid-manager
set -euo pipefail

REPO="afzlwtu-2/waydroid-manager"
REF="main"
PREFIX="/opt/waydroid-manager"
GROUP="waydroid-manager"
POLICY_ID="io.github.afzlwtu2.waydroid-manager.helper"
POLICY_FILE="/usr/share/polkit-1/actions/io.github.afzlwtu2.waydroid-manager.policy"
RULES_FILE="/etc/polkit-1/rules.d/49-waydroid-manager.rules"
SUDOERS_FILE="/etc/sudoers.d/waydroid-manager"
IMAGES="/var/lib/waydroid/images"
MAGISK="/var/lib/waydroid/overlay/system/etc/init"
FILES_EXEC=(wmctl wmctl-helper waydroid-agent)
FILES_DATA=(wmruntime.py wmandroid.py wmlease.py wmworkarea.py wm-mcp.py wmui.py wmui.html wmui.svg
            profiles.example.toml README.md)
DESKTOP_FILE="/usr/share/applications/io.github.afzlwtu2.WaydroidManager.desktop"
ICON_FILE="/usr/share/icons/hicolor/scalable/apps/io.github.afzlwtu2.WaydroidManager.svg"

ASSUME_YES=0 DEPS=1 WITH_MAGISK=0 UNINSTALL=0 TARGET_USER=""

if [ -t 1 ]; then
    BOLD=$'\e[1m' DIM=$'\e[2m' GREEN=$'\e[32m' YELLOW=$'\e[33m' RED=$'\e[31m' CYAN=$'\e[36m' RESET=$'\e[0m'
else
    BOLD="" DIM="" GREEN="" YELLOW="" RED="" CYAN="" RESET=""
fi
step() { printf '\n%s==>%s %s%s%s\n' "$CYAN" "$RESET" "$BOLD" "$*" "$RESET"; }
ok() { printf '  %s✓%s %s\n' "$GREEN" "$RESET" "$*"; }
warn() { printf '  %s!%s %s\n' "$YELLOW" "$RESET" "$*" >&2; }
die() { printf '\n%serror:%s %s\n' "$RED" "$RESET" "$*" >&2; exit 1; }
have() { command -v "$1" >/dev/null 2>&1; }

ask() {
    # Read from the terminal even when the script itself arrives on stdin.
    local reply
    [ "$ASSUME_YES" -eq 1 ] && return 0
    if [ -r /dev/tty ]; then
        printf '  %s? %s[y/N]%s ' "$1" "$DIM" "$RESET" > /dev/tty
        read -r reply < /dev/tty || reply=""
    else
        return 1
    fi
    [[ "$reply" =~ ^[Yy] ]]
}

as_root() {
    if [ "$(id -u)" -eq 0 ]; then "$@"
    elif have sudo; then sudo -- "$@"
    elif have doas; then doas -- "$@"
    else die "run this installer as root, or install sudo or doas"
    fi
}

parse_args() {
    while [ $# -gt 0 ]; do
        case "$1" in
            --yes|-y) ASSUME_YES=1 ;;
            --no-deps) DEPS=0 ;;
            --with-magisk) WITH_MAGISK=1 ;;
            --ref) REF=${2:?--ref needs a value}; shift ;;
            --user) TARGET_USER=${2:?--user needs a value}; shift ;;
            --uninstall) UNINSTALL=1 ;;
            -h|--help) sed -n '2,20p' "${BASH_SOURCE[0]:-/dev/null}" 2>/dev/null || true; exit 0 ;;
            *) die "unknown option: $1" ;;
        esac
        shift
    done
    if [ -z "$TARGET_USER" ]; then
        if [ "$(id -u)" -eq 0 ]; then TARGET_USER=${SUDO_USER:-${DOAS_USER:-}}; else TARGET_USER=$(id -un); fi
    fi
    if [ "$UNINSTALL" -eq 0 ]; then
        [ -n "$TARGET_USER" ] && [ "$TARGET_USER" != root ] ||
            die "pass --user NAME for the desktop account that will run wmctl"
        id "$TARGET_USER" >/dev/null 2>&1 || die "unknown user: $TARGET_USER"
    fi
}

detect_distro() {
    local id="" like=""
    if [ -r /etc/os-release ]; then
        # shellcheck disable=SC1091
        . /etc/os-release
        id=${ID:-} like=${ID_LIKE:-}
    fi
    case " $id $like " in
        *" arch "*|*" cachyos "*|*" manjaro "*|*" endeavouros "*) echo arch ;;
        *" debian "*|*" ubuntu "*) echo debian ;;
        *" fedora "*|*" rhel "*|*" centos "*) echo fedora ;;
        *" suse "*|*" opensuse "*) echo suse ;;
        *) echo unknown ;;
    esac
}

install_packages() {
    local distro required optional
    distro=$(detect_distro)
    case "$distro" in
        arch)   required="python lxc nftables dnsmasq slirp4netns iproute2 android-tools curl tar"
                optional="gamescope scrcpy uv" ;;
        debian) required="python3 lxc nftables dnsmasq-base slirp4netns iproute2 adb curl tar"
                optional="gamescope scrcpy" ;;
        fedora) required="python3 lxc lxc-templates nftables dnsmasq slirp4netns iproute android-tools curl tar"
                optional="gamescope uv" ;;
        suse)   required="python3 lxc nftables dnsmasq slirp4netns iproute2 android-tools curl tar"
                optional="gamescope scrcpy" ;;
        *) warn "unknown distribution: install lxc, nftables, dnsmasq, slirp4netns, iproute2 and adb yourself"
           return ;;
    esac
    step "Installing host packages ($distro)"
    printf '  %s%s%s\n' "$DIM" "$required" "$RESET"
    ask "Install these packages now" || { warn "skipped package installation"; return; }
    case "$distro" in
        arch)   as_root pacman -S --needed --noconfirm $required ;;
        debian) as_root apt-get update -qq && as_root apt-get install -y $required ;;
        fedora) as_root dnf install -y $required ;;
        suse)   as_root zypper --non-interactive install $required ;;
    esac
    local package
    for package in $optional; do
        case "$distro" in
            arch)   as_root pacman -S --needed --noconfirm "$package" >/dev/null 2>&1 ;;
            debian) as_root apt-get install -y "$package" >/dev/null 2>&1 ;;
            fedora) as_root dnf install -y "$package" >/dev/null 2>&1 ;;
            suse)   as_root zypper --non-interactive install "$package" >/dev/null 2>&1 ;;
        esac && ok "$package" || warn "optional $package is not in your repositories; install it separately"
    done
}

check_python() {
    /usr/bin/python3 -c 'import sys; sys.exit(sys.version_info < (3, 11))' 2>/dev/null ||
        die "/usr/bin/python3 must be Python 3.11 or newer"
    ok "Python $(/usr/bin/python3 -c 'import platform; print(platform.python_version())')"
}

check_waydroid() {
    step "Checking Waydroid"
    if [ -x /usr/bin/waydroid ] || have waydroid; then
        ok "Waydroid is installed"
    else
        die "Waydroid isn't installed. Install it the official way first:
    https://docs.waydro.id/usage/install-on-desktops
then run 'sudo waydroid init' and rerun this installer."
    fi
    if [ -f "$IMAGES/system.img" ] && [ -f "$IMAGES/vendor.img" ]; then
        ok "Android images in $IMAGES"
    else
        die "Waydroid has no images yet. Run 'sudo waydroid init' (or 'sudo waydroid init -s GAPPS'), then rerun."
    fi
    [ -d /usr/lib/waydroid/data/configs ] && ok "Waydroid LXC templates" ||
        warn "Waydroid LXC templates not found in /usr/lib/waydroid/data/configs"
}

check_magisk() {
    step "Checking root (Magisk)"
    if [ -f "$MAGISK/bootanim.rc" ] && [ -d "$MAGISK/magisk" ]; then
        ok "Magisk bootstrap in $MAGISK"
        return
    fi
    warn "the Magisk bootstrap is missing. Every wmctl profile boots with Magisk root."
    if [ "$WITH_MAGISK" -eq 1 ] || ask "Install it now with casualsnek/waydroid_script"; then
        have git || die "install git first"
        local work
        work=$(mktemp -d)
        git clone --depth 1 https://github.com/casualsnek/waydroid_script "$work/waydroid_script"
        /usr/bin/python3 -m venv "$work/venv" ||
            die "python venv is unavailable (on Debian/Ubuntu: sudo apt install python3-venv)"
        "$work/venv/bin/pip" install -q -r "$work/waydroid_script/requirements.txt"
        (cd "$work/waydroid_script" && as_root "$work/venv/bin/python3" main.py install magisk)
        rm -rf "$work"
        [ -f "$MAGISK/bootanim.rc" ] || die "waydroid_script finished but the Magisk bootstrap is still missing"
        ok "Magisk installed"
    else
        die "install Magisk, then rerun:
    git clone https://github.com/casualsnek/waydroid_script && cd waydroid_script
    python3 -m venv venv && venv/bin/pip install -r requirements.txt
    sudo venv/bin/python3 main.py install magisk"
    fi
}

fetch_source() {
    # Prefer the checkout this script lives in; otherwise download the requested ref.
    local here
    here=$(cd "$(dirname "${BASH_SOURCE[0]:-.}")" 2>/dev/null && pwd -P || true)
    if [ -n "$here" ] && [ -f "$here/wmctl" ] && [ -f "$here/wmctl-helper" ]; then
        SOURCE="$here"
        ok "using local checkout $SOURCE"
        return
    fi
    WORK=$(mktemp -d)
    local url="https://github.com/$REPO/archive/$REF.tar.gz"
    if have curl; then curl -fsSL "$url" -o "$WORK/src.tar.gz"
    elif have wget; then wget -qO "$WORK/src.tar.gz" "$url"
    else die "install curl or wget"
    fi
    tar -xzf "$WORK/src.tar.gz" -C "$WORK"
    SOURCE=$(find "$WORK" -mindepth 1 -maxdepth 1 -type d | head -n1)
    [ -f "$SOURCE/wmctl-helper" ] || die "downloaded archive doesn't contain wmctl-helper"
    ok "downloaded $REPO@$REF"
}

install_files() {
    step "Installing to $PREFIX"
    local stage="$PREFIX.new.$$" file
    as_root rm -rf "$stage"
    as_root install -d -m 0755 -o root -g root "$stage"
    for file in "${FILES_EXEC[@]}"; do as_root install -m 0755 -o root -g root "$SOURCE/$file" "$stage/$file"; done
    for file in "${FILES_DATA[@]}"; do as_root install -m 0644 -o root -g root "$SOURCE/$file" "$stage/$file"; done
    as_root rm -rf "$PREFIX.old"
    if [ -e "$PREFIX" ]; then as_root mv "$PREFIX" "$PREFIX.old"; fi
    as_root mv "$stage" "$PREFIX"
    as_root rm -rf "$PREFIX.old"
    as_root install -d -m 0755 /usr/local/bin
    as_root ln -sfn "$PREFIX/wmctl" /usr/local/bin/wmctl
    ok "$PREFIX (root-owned, read-only for users)"
    ok "/usr/local/bin/wmctl"

    local tmp
    tmp=$(mktemp)
    cat > "$tmp" <<EOF
[Desktop Entry]
Type=Application
Name=Waydroid Manager
GenericName=Android Instance Manager
Comment=Run, monitor and control multiple Waydroid Android instances
Exec=/usr/local/bin/wmctl ui
Icon=io.github.afzlwtu2.WaydroidManager
Terminal=false
Categories=System;Emulator;Monitor;
Keywords=waydroid;android;emulator;container;adb;
StartupWMClass=waydroid-manager
EOF
    as_root install -D -m 0644 -o root -g root "$tmp" "$DESKTOP_FILE"
    as_root install -D -m 0644 -o root -g root "$SOURCE/wmui.svg" "$ICON_FILE"
    rm -f "$tmp"
    have update-desktop-database && as_root update-desktop-database -q /usr/share/applications 2>/dev/null || true
    have gtk-update-icon-cache && as_root gtk-update-icon-cache -q /usr/share/icons/hicolor 2>/dev/null || true
    ok "app launcher \"Waydroid Manager\" (runs wmctl ui)"
}

authorize() {
    step "Authorizing $TARGET_USER to run the wmctl helper without a password"
    getent group "$GROUP" >/dev/null || as_root groupadd --system "$GROUP"
    as_root usermod -aG "$GROUP" "$TARGET_USER"
    ok "added $TARGET_USER to the $GROUP group"
    local helper="$PREFIX/wmctl-helper" authorized=0 tmp
    if have sudo && [ -d /etc/sudoers.d ]; then
        tmp=$(mktemp)
        cat > "$tmp" <<EOF
# Managed by the Waydroid Manager installer. Only the root-owned helper is allowed.
$TARGET_USER, %$GROUP ALL=(root) NOPASSWD: $helper
EOF
        if as_root visudo -cqf "$tmp" >/dev/null 2>&1 || ! have visudo; then
            as_root install -m 0440 -o root -g root "$tmp" "$SUDOERS_FILE"
            ok "sudo rule $SUDOERS_FILE"
            authorized=1
        else
            warn "visudo rejected the generated sudo rule; skipped it"
        fi
        rm -f "$tmp"
    fi
    if [ -d /usr/share/polkit-1 ] || have pkexec; then
        tmp=$(mktemp)
        cat > "$tmp" <<EOF
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE policyconfig PUBLIC "-//freedesktop//DTD PolicyKit Policy Configuration 1.0//EN"
 "http://www.freedesktop.org/standards/PolicyKit/1/policyconfig.dtd">
<policyconfig>
  <vendor>Waydroid Manager</vendor>
  <vendor_url>https://github.com/$REPO</vendor_url>
  <action id="$POLICY_ID">
    <description>Manage your Waydroid Manager Android profiles</description>
    <message>Authentication is required to start or stop Android profiles</message>
    <defaults>
      <allow_any>auth_admin</allow_any>
      <allow_inactive>auth_admin</allow_inactive>
      <allow_active>auth_admin_keep</allow_active>
    </defaults>
    <annotate key="org.freedesktop.policykit.exec.path">$helper</annotate>
  </action>
</policyconfig>
EOF
        as_root install -d -m 0755 "$(dirname "$POLICY_FILE")"
        as_root install -m 0644 -o root -g root "$tmp" "$POLICY_FILE"
        cat > "$tmp" <<EOF
// Managed by the Waydroid Manager installer.
polkit.addRule(function (action, subject) {
    if (action.id == "$POLICY_ID" &&
        (subject.user == "$TARGET_USER" || subject.isInGroup("$GROUP"))) {
        return polkit.Result.YES;
    }
});
EOF
        as_root install -d -m 0755 "$(dirname "$RULES_FILE")"
        as_root install -m 0644 -o root -g root "$tmp" "$RULES_FILE"
        rm -f "$tmp"
        ok "polkit rule $RULES_FILE"
        authorized=1
    fi
    [ "$authorized" -eq 1 ] || warn "neither sudo nor polkit is available; wmctl must run its helper as root"
}

uninstall() {
    step "Removing Waydroid Manager"
    if [ "$(readlink /usr/local/bin/wmctl 2>/dev/null)" = "$PREFIX/wmctl" ]; then as_root rm -f /usr/local/bin/wmctl; fi
    as_root rm -rf "$PREFIX" "$SUDOERS_FILE" "$POLICY_FILE" "$RULES_FILE" "$DESKTOP_FILE" "$ICON_FILE"
    ok "removed $PREFIX, /usr/local/bin/wmctl and the helper rules"
    printf '  Android data is kept in /var/lib/waydroid-manager and profiles in ~/.config/waydroid-manager.\n'
    printf '  Remove the %s group with: sudo groupdel %s\n' "$GROUP" "$GROUP"
}

main() {
    parse_args "$@"
    printf '%s📱 Waydroid Manager installer%s\n' "$BOLD" "$RESET"
    if [ "$UNINSTALL" -eq 1 ]; then uninstall; return; fi
    have systemctl && [ -d /run/systemd/system ] || die "Waydroid Manager needs a systemd-based Linux system"
    [ "$DEPS" -eq 1 ] && install_packages
    step "Checking prerequisites"
    check_python
    local command
    for command in systemd-run lxc-start lxc-attach ip nft dnsmasq slirp4netns; do
        have "$command" || [ -x "/usr/sbin/$command" ] || [ -x "/sbin/$command" ] ||
            die "$command is missing; install it (or rerun without --no-deps)"
    done
    ok "lxc, iproute2, nftables, dnsmasq and slirp4netns"
    check_waydroid
    check_magisk
    step "Fetching Waydroid Manager"
    fetch_source
    install_files
    authorize
    [ -n "${WORK:-}" ] && rm -rf "$WORK"

    step "Running wmctl doctor"
    local run_as=()
    [ "$(id -u)" -eq 0 ] && run_as=(runuser -u "$TARGET_USER" --)
    ${run_as[@]+"${run_as[@]}"} /usr/local/bin/wmctl doctor || warn "fix the blocked checks above, then run: wmctl doctor"

    printf '\n%s✓ Installed.%s Try:\n' "$GREEN$BOLD" "$RESET"
    printf '    wmctl ui          # dashboard (also in your app menu as "Waydroid Manager")\n'
    printf '    wmctl start phone\n    wmctl attach phone\n'
    printf '  Profiles: ~/.config/waydroid-manager/profiles.toml   Docs: https://github.com/%s\n' "$REPO"
    printf '  %sLog out and back in once so the %s group membership applies everywhere.%s\n' "$DIM" "$GROUP" "$RESET"
}

main "$@"
