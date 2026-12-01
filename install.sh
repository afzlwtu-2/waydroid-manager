#!/bin/sh
# Install Waydroid Manager (wmctl) for the current desktop user.
# Requires an initialized official Waydroid installation with the Magisk bootstrap.
set -eu

ROOT=$(cd "$(dirname "$0")" && pwd -P)
BIN=${XDG_BIN_HOME:-$HOME/.local/bin}
IMAGES=/var/lib/waydroid/images
MAGISK=/var/lib/waydroid/overlay/system/etc/init

ok() { printf '  [ok] %s\n' "$1"; }
fail() { printf '  [missing] %s\n' "$1" >&2; missing=1; }
missing=0

if [ "$(id -u)" -eq 0 ]; then
    echo "Run install.sh as your desktop user, not root. wmctl calls sudo when it needs to." >&2
    exit 1
fi

echo "Checking prerequisites"
if python3 -c 'import sys; sys.exit(sys.version_info < (3, 11))' 2>/dev/null; then
    ok "Python $(python3 -c 'import platform; print(platform.python_version())')"
else
    fail "Python 3.11 or newer"
fi
if [ -x /usr/bin/waydroid ] || command -v waydroid >/dev/null 2>&1; then
    ok "Waydroid package"
else
    fail "Waydroid package: install it from https://docs.waydro.id/usage/install-on-desktops"
fi
if [ -f "$IMAGES/system.img" ] && [ -f "$IMAGES/vendor.img" ]; then
    ok "Waydroid images in $IMAGES"
else
    fail "Waydroid images: run 'sudo waydroid init' (add '-s GAPPS' for Google apps)"
fi
if [ -f "$MAGISK/bootanim.rc" ] && [ -d "$MAGISK/magisk" ]; then
    ok "Magisk bootstrap in $MAGISK"
else
    fail "Magisk bootstrap: run 'sudo python3 main.py install magisk' from https://github.com/casualsnek/waydroid_script"
fi
for command in sudo systemctl systemd-run lxc-start ip nft dnsmasq slirp4netns; do
    if command -v "$command" >/dev/null 2>&1; then ok "$command"; else fail "$command"; fi
done
for command in adb gamescope scrcpy uv; do
    command -v "$command" >/dev/null 2>&1 || printf '  [optional] %s not found\n' "$command"
done
if [ "$missing" -ne 0 ]; then
    echo "Install the missing prerequisites above, then rerun ./install.sh" >&2
    exit 1
fi

mkdir -p "$BIN"
if [ -e "$BIN/wmctl" ] && [ "$(readlink -f "$BIN/wmctl")" != "$ROOT/wmctl" ]; then
    echo "Refusing to replace $BIN/wmctl; remove it first." >&2
    exit 1
fi
ln -sfn "$ROOT/wmctl" "$BIN/wmctl"
echo "Linked $BIN/wmctl -> $ROOT/wmctl"
case ":$PATH:" in
    *":$BIN:"*) ;;
    *) echo "Add $BIN to your PATH to run wmctl from anywhere." ;;
esac

echo
"$ROOT/wmctl" doctor || {
    echo "wmctl doctor reported blocked checks. Fix them, then run: wmctl doctor" >&2
    exit 1
}
echo
echo "Done. Next: wmctl start agent-1 && wmctl status"
