"""Android display, audio, input, and root controls for managed profiles."""

import os
from pathlib import Path
import re
import shutil
import subprocess
import time

MAGISK_INIT = Path("/var/lib/waydroid/overlay/system/etc/init")
GPU_DRIVERS = {
    "i915": "intel", "xe": "intel", "amdgpu": "radeon", "panfrost": "panfrost",
    "msm": "freedreno", "vc4": "broadcom", "nouveau": "nouveau", "virtio_gpu": "virtio",
}


def render_device():
    for device in sorted(Path("/dev/dri").glob("renderD*")):
        driver = Path("/sys/class/drm") / device.name / "device/driver"
        if driver.is_symlink() and (name := driver.resolve().name) in GPU_DRIVERS:
            return device, GPU_DRIVERS[name]
    return None, None


def magisk_available(source):
    return source.is_dir() and all((source / file).is_file() for file in (
        "bootanim.rc", "magisk/magisk64", "magisk/magisk.apk",
    ))


def stage_wayland_keylayout(rootfs, directory):
    """Build a wayland_keyboard keylayout without Meta/Windows keys."""
    generic = rootfs / "system/usr/keylayout/Generic.kl"
    if not generic.is_file():
        return None
    # Unmapping META_LEFT/META_RIGHT keeps WM Super/Meta shortcuts (such as
    # workspace switches) from passing Meta to Android and triggering Assistant.
    meta_line = re.compile(r"^\s*key\s+(?:(?:125|126)\b|.*\b(?:META_LEFT|META_RIGHT)\b)")
    lines = [
        line for line in generic.read_text().splitlines(keepends=True)
        if not meta_line.match(line.split("#", 1)[0])
    ]
    layout = directory / "wayland_keyboard.kl"
    layout.write_text("".join(lines))
    layout.chmod(0o644)
    return layout, "system/usr/keylayout/wayland_keyboard.kl"


def stage_magisk(source, rootfs, directory):
    if not magisk_available(source):
        raise ValueError(f"Waydroid Magisk bootstrap is missing at {source}")
    rc = (source / "bootanim.rc").read_text()
    match = re.search(r"^\s*mkdir (/dev/magisk_[A-Za-z0-9]+) 700\s*$", rc, re.MULTILINE)
    if not match:
        raise ValueError(f"could not identify the in-container Magisk directory in {source / 'bootanim.rc'}")
    runtime_path = match[1]
    stage = directory / "magisk-init"
    stage.mkdir()
    shutil.copy2(source / "bootanim.rc", stage / "bootanim.rc")
    shutil.copytree(source / "magisk", stage / "magisk", symlinks=True)
    for name in ("magisk", "su"):
        link = rootfs / "system/bin" / name
        link.unlink(missing_ok=True)
        link.symlink_to(f"{runtime_path}/{name}")
    return [(stage / "bootanim.rc", "system/etc/init/bootanim.rc", "file"),
            (stage / "magisk", "system/etc/init/magisk", "dir")]


def start_headless(instance, binary, width, height, account):
    directory = instance.runtime / "wayland"
    directory.mkdir(mode=0o700)
    os.chown(directory, account.pw_uid, account.pw_gid)
    display = directory / "gamescope-0"
    # The compositor and its Xwayland helper belong to the systemd profile.
    # A desktop logout or closing an attached viewer cannot terminate it.
    child = subprocess.Popen(
        [binary, "--backend", "headless", "--expose-wayland",
         "-W", str(width), "-H", str(height), "-w", str(width), "-h", str(height),
         "--", "/usr/bin/sleep", "infinity"],
        user=account.pw_uid, group=account.pw_gid,
        extra_groups=os.getgrouplist(account.pw_name, account.pw_gid),
        env={"PATH": os.defpath, "XDG_RUNTIME_DIR": str(directory)})
    try:
        deadline = time.monotonic() + 12
        while not display.is_socket() and child.poll() is None and time.monotonic() < deadline:
            time.sleep(0.05)
        if not display.is_socket():
            raise RuntimeError(f"headless compositor failed to open {display}")
    except BaseException:
        child.terminate()
        raise
    return display, child


def display_state(guest):
    result = guest("dumpsys", "display")
    # WindowManager's override contains the current logical size after rotation
    # and wm size changes. Restrict the query to Android's default display.
    for field in ("mOverrideDisplayInfo", "mBaseDisplayInfo"):
        for line in result.splitlines():
            if field + "=DisplayInfo{" not in line or not re.search(r'\bdisplayId 0\b', line):
                continue
            size = re.search(r"\breal (\d+) x (\d+)", line)
            rotation = re.search(r"\brotation ([0-3])\b", line)
            if size and rotation:
                width, height = map(int, size.groups())
                if width > 0 and height > 0:
                    return width, height, int(rotation[1]) * 90
    raise RuntimeError("Android did not report its current display size and rotation.")


def media_muted(guest):
    result = guest("dumpsys", "audio")
    stream = re.search(r"^- STREAM_MUSIC:\s*\n(.*?)(?=^- STREAM_|\Z)",
                       result, re.MULTILINE | re.DOTALL)
    match = re.search(r"\bMuted: (true|false)\b", stream[1]) if stream else None
    if not match:
        raise RuntimeError("Android did not report its media mute state.")
    return match[1] == "true"


def media_volume(guest, percent=None):
    command = ("cmd", "media_session", "volume", "--stream", "3")

    def read_level():
        result = guest(*command, "--get")
        match = re.search(r"volume is (\d+) in range \[(\d+)\.\.(\d+)\]", result)
        if not match:
            raise RuntimeError("Android did not report its media volume.")
        return tuple(map(int, match.groups()))

    level, minimum, maximum = read_level()
    if minimum != 0 or maximum <= minimum or not minimum <= level <= maximum:
        raise RuntimeError("Android reported an unsupported media volume range.")
    if percent is not None:
        requested = (percent * maximum + 50) // 100
        if percent > 0:
            requested = max(1, requested)
        guest(*command, "--set", str(requested))
        level, _, _ = read_level()
        if level != requested:
            raise RuntimeError(f"Android kept media volume at level {level}; requested {requested}.")
    return (level * 100 + maximum // 2) // maximum, level, maximum


def disable_play_protect(guest):
    # These are the Android/Play Protect app-verification controls, including
    # installs through ADB. Read them back before exposing the ready profile.
    keys = ("package_verifier_enable", "verifier_verify_adb_installs", "upload_apk_enable")
    deadline = time.monotonic() + 12
    while True:
        for key in keys:
            guest("settings", "put", "global", key, "0")
        values = {key: guest("settings", "get", "global", key) for key in keys}
        if all(value == "0" for value in values.values()):
            return
        # Google services can initialize defaults just after Android boots.
        if time.monotonic() >= deadline:
            raise RuntimeError(f"Android did not disable app verification: {values!r}.")
        time.sleep(0.5)


# Waydroid's GAPPS image is never Play Protect certified, so Google Play services
# posts "This device isn't Play Protect certified" on every boot. A profile
# without Play services disables these packages for user 0; the state lives in
# the profile's data, and every boot sets it again to match the profile.
GOOGLE_SERVICES = ("com.google.android.gms", "com.google.android.gsf", "com.android.vending")


def set_google_services(guest, enabled):
    installed = {line.removeprefix("package:") for line in guest("pm", "list", "packages").splitlines()}
    packages = [package for package in GOOGLE_SERVICES if package in installed]
    for package in packages:
        if enabled:
            guest("pm", "enable", "--user", "0", package)
        else:
            guest("pm", "disable-user", "--user", "0", package)
    disabled = {line.removeprefix("package:") for line in guest("pm", "list", "packages", "-d").splitlines()}
    wrong = [package for package in packages if (package in disabled) == enabled]
    if wrong:
        state = "enable" if enabled else "disable"
        raise RuntimeError(f"Android did not {state} Google services: {', '.join(wrong)}")
    return packages


def disable_heads_up(guest):
    # A pop-up notification covers the top of the screen and takes taps meant
    # for the app under test.
    guest("settings", "put", "global", "heads_up_notifications_enabled", "0")


def disable_keyboards(guest):
    # Disabling the IME service keeps Android from selecting a fallback IME,
    # including a voice-only service, when the active keyboard is removed.
    components = guest("ime", "list", "-a", "-s").splitlines()
    for component in components:
        if "/" in component:
            guest("pm", "disable", "--user", "0", component)
    guest("settings", "put", "secure", "show_ime_with_hard_keyboard", "0")
    deadline = time.monotonic() + 6
    while remaining := guest("ime", "list", "-s"):
        if time.monotonic() >= deadline:
            raise RuntimeError(f"Android still has enabled software input methods: {remaining}")
        time.sleep(0.3)


def configure_root(guest):
    query = ("INSERT OR REPLACE INTO policies (uid, policy, until, logging, notification) "
             "VALUES (2000, 2, 0, 1, 0)")
    deadline = time.monotonic() + 15
    detail = "the daemon did not report a version"
    while time.monotonic() < deadline:
        try:
            guest("magisk", "--sqlite", query)
            root = guest("su", "-c", "id -u")
            if root == "0" and guest("magisk", "-v"):
                break
            detail = f"su returned {root!r}"
        except subprocess.CalledProcessError as error:
            detail = (error.stderr or error.stdout or str(error)).strip()
        time.sleep(0.5)
    else:
        raise RuntimeError(f"Magisk did not authorize the Android shell: {detail}")

    manager = "io.github.huskydg.magisk"
    resolve = ("cmd", "package", "resolve-activity", "--brief", "--user", "0",
               "-a", "android.intent.action.MAIN", "-c", "android.intent.category.LAUNCHER", manager)
    # The daemon can install a stub under the same package name before boot completes.
    activity = f"{manager}/com.topjohnwu.magisk.ui.MainActivity"
    if activity in guest(*resolve).splitlines():
        return

    # On a first boot the package manager can publish the new activity late, or the daemon
    # can put its stub back after the install. Check again for a while and reinstall.
    apk = "/system/etc/init/magisk/magisk.apk"
    deadline = time.monotonic() + 45
    while True:
        try:
            result = guest("pm", "install", "-r", "--user", "0", apk, timeout=30)
        except subprocess.CalledProcessError as error:
            result = (error.stderr or error.stdout or str(error)).strip()
        for _ in range(10):
            resolved = guest(*resolve).splitlines()
            if activity in resolved:
                return
            time.sleep(0.5)
        if time.monotonic() >= deadline:
            found = resolved[-1] if resolved else "nothing"
            raise RuntimeError("The full Magisk app did not become available to Android user 0 "
                               f"(pm install: {result or 'no output'}; launcher resolves to {found})")


# LineageOS releases Waydroid has shipped, and the Android version each one is based on.
LINEAGE_ANDROID = {"17.1": "10", "18.1": "11", "19.1": "12L", "20.0": "13", "21.0": "14",
                   "22.1": "15", "22.2": "15", "23.0": "16"}


def android_version_for(lineage):
    """Android version of a LineageOS release such as '20.0', or None if unknown."""
    if not lineage:
        return None
    return LINEAGE_ANDROID.get(lineage) or LINEAGE_ANDROID.get(lineage.split(".")[0] + ".0")


def android_info(guest):
    """Android, LineageOS and Magisk versions of a running profile."""
    props = dict(re.findall(r"^\[([^\]]+)\]: \[([^\]]*)\]$", guest("getprop", timeout=8), re.M))
    build = props.get("ro.build.date.utc", "")
    info = {"android_version": props.get("ro.build.version.release") or None,
            "lineage_version": props.get("ro.lineage.build.version") or None,
            "build_utc": int(build) if build.isdecimal() else None,
            "root": None}
    try:
        name, _, code = guest("sh", "-c", "magisk -v; magisk -V").partition("\n")
    except (OSError, subprocess.SubprocessError):
        return info
    name = name.strip().split(":")[0]  # Kitsune Mask reports e.g. 0fe46c5a-delta:MAGISK:R
    if name:
        info["root"] = f"Magisk {name}" + (f" ({code.strip()})" if code.strip() else "")
    return info
