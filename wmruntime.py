"""Run a Waydroid Android image in a profile-owned LXC container."""

from contextlib import contextmanager
from dataclasses import dataclass
from functools import partial
import base64
import binascii
import configparser
import fcntl
import hashlib
from ipaddress import IPv4Address, IPv4Interface, IPv4Network
import json
import os
from pathlib import Path
import platform
import pwd
import re
import shutil
import signal
import socket
import stat
import struct
import subprocess
import sys
import tempfile
import time
import wmandroid

WAYDROID_CONFIGS = Path("/usr/lib/waydroid/data/configs")
IMAGE_FILES = ("system.img", "vendor.img")
STOCK_WORK = Path("/var/lib/waydroid")
DEPENDENCIES = ("systemd-run", "systemctl", "lxc-start", "lxc-stop", "lxc-attach",
                "ip", "nft", "mount", "dnsmasq", "slirp4netns")
BINDER_DEVICES = ("binder", "hwbinder", "vndbinder")
BOOT_TIMEOUT = 130
START_TIMEOUT = 255
DISPOSABLE_IDLE_SECONDS = 2 * 60 * 60
DISPOSABLE_INSTANCE = re.compile(r"wd[0-9a-f]{4}")
INSTANCE_NAME = re.compile(r"[a-z][a-z0-9]{0,5}")
HELPER = Path(__file__).resolve().with_name("wmctl-helper")
POLKIT_POLICY = Path("/usr/share/polkit-1/actions/io.github.afzlwtu2.waydroid-manager.policy")
PRIVATE_NETWORKS = tuple(map(IPv4Network, ("10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16")))
MAGISK_INIT = wmandroid.MAGISK_INIT


@dataclass(frozen=True)
class Instance:
    name: str
    uid: int
    disposable: bool = False

    @property
    def unit_base(self):
        return f"wmctl-{self.uid}-{self.name}"

    @property
    def unit(self):
        return self.unit_base + ".service"

    @property
    def bridge(self):
        # Used by cleanup for services started before the shared network.
        return f"waydroid-{self.name}"

    @property
    def tag(self):
        return f"Waydroid Manager {self.unit_base}"

    @property
    def firewall(self):
        return f"wmctl_{self.name}"

    @property
    def runtime(self):
        return Path("/run") / self.unit_base

    @property
    def state(self):
        parent = Path("/var/lib/waydroid-manager") / str(self.uid)
        if self.disposable:
            parent /= "disposable"
        return parent / self.name

    @property
    def lxc(self):
        return self.runtime / "lxc"

    @property
    def adb_socket(self):
        return self.runtime / "adb" / "server.sock"

    def lxc_command(self, action, *options):
        return [f"lxc-{action}", "-P", self.lxc, "-n", self.name, *options]


def link_network(subnet):
    """The on-link network that carries the profiles of the /24 `subnet`.

    The host bridge, the slirp4netns gateway and its DNS forwarder take .1, .2 and .3 of the
    link (slirp4netns fixes the last two). An odd /24 is the upper half of its /23, so the link
    is that /23 and they sit in the even /24 below it, which leaves .1 to .254 of the odd /24
    for profiles. An even /24 is its own link and profiles use .4 to .254.
    """
    if subnet.prefixlen == 24 and int(subnet.network_address) & 256:
        return subnet.supernet()
    return subnet


def first_guest_host(subnet):
    return 1 if link_network(subnet) != subnet else 4


def guest_address_error(address):
    """Explain why the IPv4Interface `address` cannot be a profile address, or return None."""
    network = address.network
    if network.prefixlen != 24 or not any(network.subnet_of(block) for block in PRIVATE_NETWORKS):
        return "use a private IPv4 /24 address"
    first = first_guest_host(network)
    if not first <= int(address.ip) - int(network.network_address) <= 254:
        return f"use an address between .{first} and .254 of {network}"
    return None


@dataclass(frozen=True)
class Network:
    subnet: IPv4Network  # the link: a profile /24, or the /23 of an odd one (see link_network)
    uid: int

    @classmethod
    def for_profiles(cls, subnet, uid):
        return cls(link_network(subnet), uid)

    @property
    def unit_base(self):
        suffix = "" if self.subnet.prefixlen == 24 else f"-{self.subnet.prefixlen}"
        return f"wmctl-network-{self.uid}-{self.subnet.network_address}{suffix}"

    @property
    def host(self):
        return self.subnet.network_address + 1

    @property
    def gateway(self):
        return self.subnet.network_address + 2

    @property
    def dns(self):
        return self.subnet.network_address + 3

    @property
    def unit(self):
        return self.unit_base + ".service"

    @property
    def tag(self):
        return f"Waydroid Manager {self.unit_base}"

    @property
    def bridge(self):
        digest = hashlib.sha256(self.unit_base.encode()).hexdigest()[:10]
        return f"wmbr{digest}"

    @property
    def firewall(self):
        return self.bridge

    @property
    def runtime(self):
        return Path("/run") / self.unit_base

    @property
    def members(self):
        return self.runtime / "members"

    @property
    def isolated(self):
        return self.runtime / "isolated"


def guest_mac(ip):
    # Tie the DHCP identity to the configured address so it survives IP reuse.
    return "02:00:" + ip.packed.hex(":")


def run(*args, timeout=12, **kwargs):
    return subprocess.run(args, timeout=timeout, check=True, text=True, **kwargs)


def root_owned(path):
    # The helper's code and every parent directory must be immutable to the caller.
    try:
        for entry in (path, *path.parents):
            info = entry.stat()
            if info.st_uid != 0 or info.st_mode & 0o022:
                return False
    except OSError:
        return False
    return True


def sudo_allows_helper(sudo):
    try:
        return subprocess.run([sudo, "-n", "-l", "--", str(HELPER)], stdin=subprocess.DEVNULL,
                              capture_output=True, timeout=12).returncode == 0
    except (OSError, subprocess.SubprocessError):
        return False


def escalation_modes():
    """Return (prefix, description) candidates in preference order."""
    sudo, pkexec = shutil.which("sudo"), shutil.which("pkexec")
    interactive = sys.stdin.isatty()
    if sudo and sudo_allows_helper(sudo):
        yield ([sudo, "--"] if interactive else [sudo, "-n", "--"]), "sudo rule (no password)"
    if pkexec and POLKIT_POLICY.is_file() and root_owned(HELPER):
        yield [pkexec], "polkit rule"
    if sudo and interactive:
        yield [sudo, "--"], "sudo (asks for your password)"
    if pkexec:
        yield [pkexec], "pkexec (asks for your password)"


_escalation = None


def escalation():
    global _escalation
    if _escalation is None:
        mode = next(escalation_modes(), None)
        if mode is None:
            raise ValueError("wmctl needs sudo or pkexec for privileged steps. Install it with the "
                             "Waydroid Manager installer to authorize them without a password")
        _escalation = mode[0]
    return _escalation


def privileged(*args, timeout=12, **kwargs):
    """Run one wmctl-helper operation as root for the calling user."""
    return run(*escalation(), HELPER, *map(str, args), timeout=timeout, **kwargs)


def output(*args, timeout=12):
    return run(*args, timeout=timeout, capture_output=True).stdout.strip()


def overlapping_routes(network, *owners):
    bridges = {owner.bridge for owner in owners if bridge_alias(owner) == owner.tag}
    routes = json.loads(output("ip", "-j", "-4", "route", "show", "table", "all"))
    return sorted({route["dst"] for route in routes
                   if route.get("dst") not in (None, "default", "0.0.0.0/0")
                   and route.get("dev") not in bridges
                   and network.overlaps(IPv4Network(route["dst"], strict=False))})


def wayland_socket():
    display = os.environ.get("WAYLAND_DISPLAY")
    runtime = os.environ.get("XDG_RUNTIME_DIR")
    if not display or (not Path(display).is_absolute() and not runtime):
        raise ValueError("run wmctl start from your Wayland desktop session")
    path = Path(display) if Path(display).is_absolute() else Path(runtime) / display
    validate_socket(path, os.getuid())
    return path


def validate_socket(path, uid):
    if (not path.is_absolute() or any(char in str(path) for char in "\r\n")
            or not path.is_socket() or path.stat().st_uid != uid):
        raise ValueError(f"expected a Wayland socket owned by UID {uid}: {path}")


def systemd_status(instance):
    fields = ("Description", "Transient", "ActiveState", "SubState", "StatusText")
    values = dict(line.split("=", 1) for line in
                  output("systemctl", "show", instance.unit,
                         *(f"--property={field}" for field in fields)).splitlines())
    if values["Description"] == instance.tag and values["Transient"] == "yes":
        text = values.get("StatusText", "")
        target = f"{IPv4Address(text.removeprefix('ADB '))}:5555" if text.startswith("ADB ") else None
        return values["ActiveState"], values["SubState"], target
    if values["ActiveState"] != "inactive" or values["Description"] != instance.unit:
        raise RuntimeError(f"systemd unit name is already in use: {instance.unit}")
    return "inactive", "dead", None


def display_size(instance):
    try:
        width, height = (instance.runtime / "display-size").read_text().split()
        return int(width), int(height)
    except (FileNotFoundError, ValueError):
        return None


def systemd_command(args):
    # ExecStopPost uses systemd unit syntax. Main argv uses systemd-run directly.
    return " ".join(json.dumps(str(arg), ensure_ascii=False).replace("%", "%%").replace("$", "$$")
                    for arg in args)


def start(instance, images, address, width, height, display, adb_key, magisk, imported_stock,
          media_percent=None, play_services=True, isolated=False):
    active, _, _ = systemd_status(instance)
    if active != "inactive":
        raise RuntimeError(f"{instance.name} is {active}; stop it before starting again")
    adb = shutil.which("adb")
    compositor = shutil.which("gamescope") if display is None else None
    request = {
        "instance": instance.name, "disposable": instance.disposable, "images": str(images),
        "address": str(address), "width": width, "height": height,
        "display": str(display or ""), "adb_key": str(adb_key or ""),
        "adb_binary": str(Path(adb).resolve()) if adb else "",
        "adb_vendor_keys": os.environ.get("ADB_VENDOR_KEYS", ""),
        "magisk": bool(magisk), "compositor": str(Path(compositor).resolve()) if compositor else "",
        "imported_stock": imported_stock, "media_percent": media_percent,
        "play_services": play_services, "isolated": bool(isolated),
    }
    privileged("start", instance.name, json.dumps(request), timeout=START_TIMEOUT)


def launch(uid, request):
    """Root side of start: validate a request and start the profile's system service."""
    r = validate_start_request(uid, request)
    instance = Instance(r["instance"], uid, r["disposable"])
    active, _, _ = systemd_status(instance)
    if active != "inactive":
        raise RuntimeError(f"{instance.name} is {active}; stop it before starting again")
    address = r["address"]
    worker = Path(__file__).resolve()
    command = [Path(sys.executable).resolve(), worker, instance.name, str(instance.uid)]
    properties = (
        f"RuntimeDirectory={instance.unit_base}",
        "RuntimeDirectoryMode=0711",
        f"StateDirectory={instance.state.relative_to('/var/lib')}",
        "StateDirectoryMode=0700",
        "PrivateMounts=yes",
        "Delegate=yes",
        "KillMode=mixed",
        "TimeoutStartSec=220",
        "TimeoutStopSec=25",
        f"ExecStopPost={systemd_command([*command, 'cleanup', address.network])}",
    )
    started = time.time() - 1
    try:
        launch_unit(instance, properties, command, r)
    except subprocess.CalledProcessError as error:
        reason = failure_reason(instance, started)
        if reason:
            raise RuntimeError(f"{instance.unit} failed: {reason}") from error
        raise


def launch_unit(instance, properties, command, r):
    run("systemd-run", "--unit", instance.unit, "--description", instance.tag,
        "--service-type=notify", "--collect", "--expand-environment=false",
        *(f"--property={entry}" for entry in properties),
        *command, "serve", r["images"], str(r["address"]), str(r["width"]), str(r["height"]),
        r["display"], r["adb_key"], r["adb_binary"], r["adb_vendor_keys"],
        MAGISK_INIT if r["magisk"] else "", r["compositor"],
        "yes" if r["imported_stock"] else "no",
        "" if r["media_percent"] is None else str(r["media_percent"]),
        "gms" if r["play_services"] else "no-gms",
        *(('disposable',) if instance.disposable else ()),
        *(('isolated',) if r["isolated"] else ()),
        timeout=START_TIMEOUT)


def require_images(images):
    if not images.is_absolute() or not images.is_dir() or not root_owned(images):
        raise ValueError(f"images must be a root-owned directory that only root can write: {images}")
    for name in IMAGE_FILES:
        image = images / name
        info = image.lstat()
        if not stat.S_ISREG(info.st_mode) or info.st_uid != 0 or info.st_mode & 0o022:
            raise ValueError(f"expected a root-owned image file: {image}")


def require_readable_by(path, uid):
    # Root reads this for the caller, so only accept files the caller could read.
    info = path.stat()
    if not stat.S_ISREG(info.st_mode) or not (info.st_uid == uid or info.st_mode & 0o004):
        raise ValueError(f"expected a file owned by UID {uid} or readable by everyone: {path}")


def require_executable(value):
    path = Path(value)
    if not path.is_absolute() or not path.is_file() or not os.access(path, os.X_OK):
        raise ValueError(f"expected an absolute executable path: {value}")


def validate_start_request(uid, request):
    expected = {"instance", "disposable", "images", "address", "width", "height", "display", "adb_key",
                "adb_binary", "adb_vendor_keys", "magisk", "compositor", "imported_stock",
                "media_percent", "play_services", "isolated"}
    if not isinstance(request, dict) or set(request) != expected:
        raise ValueError("malformed start request")
    r = dict(request)
    if not isinstance(r["instance"], str) or not INSTANCE_NAME.fullmatch(r["instance"]):
        raise ValueError("invalid instance name")
    for key in ("disposable", "magisk", "imported_stock", "play_services", "isolated"):
        if type(r[key]) is not bool:
            raise ValueError(f"{key} must be a boolean")
    if r["disposable"] and (not DISPOSABLE_INSTANCE.fullmatch(r["instance"]) or r["imported_stock"]):
        raise ValueError("invalid disposable instance")
    for key in ("images", "display", "adb_key", "adb_binary", "adb_vendor_keys", "compositor", "address"):
        if not isinstance(r[key], str) or any(char in r[key] for char in "\0\r\n"):
            raise ValueError(f"invalid {key}")
    for key in ("width", "height"):
        if type(r[key]) is not int or not 1 <= r[key] <= 9999:
            raise ValueError(f"{key} must be an integer from 1 to 9999")
    if r["media_percent"] is not None and (type(r["media_percent"]) is not int
                                           or not 0 <= r["media_percent"] <= 100):
        raise ValueError("media_percent must be from 0 to 100")
    address = IPv4Interface(r["address"])
    problem = guest_address_error(address)
    if problem:
        raise ValueError(f"invalid address: {problem}")
    r["address"] = address
    require_images(Path(r["images"]))
    if bool(r["display"]) == bool(r["compositor"]):
        raise ValueError("expected either a Wayland display or a headless compositor")
    if r["display"]:
        validate_socket(Path(r["display"]), uid)
    if r["compositor"]:
        require_executable(r["compositor"])
    if r["adb_binary"]:
        require_executable(r["adb_binary"])
    if r["adb_key"]:
        require_readable_by(Path(r["adb_key"]), uid)
        adb_public_key(Path(r["adb_key"]))
    if r["imported_stock"] and r["disposable"]:
        raise ValueError("imported profiles cannot be disposable")
    return r


def stop(instance):
    active, _, _ = systemd_status(instance)
    if active != "inactive":
        privileged("stop", instance.name, timeout=40)


def delete_disposable_state(instance):
    if not instance.disposable or not DISPOSABLE_INSTANCE.fullmatch(instance.name):
        raise ValueError("only disposable instance data can be deleted")
    privileged("delete-disposable", instance.name, timeout=120)


def delete_instance_state(instance):
    if instance.disposable or not INSTANCE_NAME.fullmatch(instance.name):
        raise ValueError("invalid persistent instance")
    privileged("delete-instance", instance.name, timeout=120)


def _remove_state_dir(instance):
    active, _, _ = systemd_status(instance)
    if (active != "inactive" or instance.runtime.exists()
            or (Path("/sys/class/net") / instance.bridge).exists()):
        raise ValueError(f"instance {instance.name} still has an active runtime; stop it before deleting")
    state = instance.state
    if state.resolve() != state:
        raise ValueError(f"refusing to delete a redirected path: {state}")
    try:
        mode = state.lstat().st_mode
    except FileNotFoundError:
        return
    if not stat.S_ISDIR(mode):
        raise ValueError(f"expected an instance data directory: {state}")
    for line in Path("/proc/self/mountinfo").read_text().splitlines():
        mount = Path(line.split()[4])
        if mount == state or state in mount.parents:
            raise ValueError(f"refusing to delete mounted instance data: {mount}")
    shutil.rmtree(state)


def remove_disposable_state(instance):
    if not instance.disposable or not DISPOSABLE_INSTANCE.fullmatch(instance.name):
        raise ValueError("only disposable instance data can be deleted")
    _remove_state_dir(instance)


def remove_instance_state(instance):
    if instance.disposable or not INSTANCE_NAME.fullmatch(instance.name):
        raise ValueError("invalid persistent instance")
    _remove_state_dir(instance)


def install_system_agent_guard():
    privileged("install-agent-guard")


def copy_system_agent_guard():
    target = Path("/usr/local/bin/waydroid")
    script = Path(__file__).resolve().with_name("waydroid-agent").read_bytes()
    with tempfile.NamedTemporaryFile(dir=target.parent) as draft:
        draft.write(script)
        draft.flush()
        os.fchmod(draft.fileno(), 0o755)
        try:
            os.link(draft.name, target)
        except FileExistsError:
            existing = target.lstat()
            if not (stat.S_ISREG(existing.st_mode) and existing.st_uid == 0
                    and existing.st_mode & 0o777 == 0o755 and target.read_bytes() == script):
                raise ValueError(f"refusing to replace an existing command: {target}")


def import_stock(instance, images):
    privileged("import-stock", instance.name, images, timeout=600)


def copy_stock(instance, images):
    def require_stopped():
        if output("lxc-info", "-P", STOCK_WORK / "lxc", "-n", "waydroid", "-sH") != "STOPPED":
            raise ValueError("stop the stock Waydroid session before importing its data")

    require_stopped()
    config = configparser.ConfigParser(interpolation=None)
    with (STOCK_WORK / "waydroid.cfg").open() as handle:
        config.read_file(handle)
    stock_images = Path(config["waydroid"]["images_path"])
    if images.resolve() != stock_images.resolve():
        raise ValueError(f"import requires the stock images in {stock_images}")
    props = dict(line.split("=", 1) for line in (STOCK_WORK / "waydroid.prop").read_text().splitlines()
                 if "=" in line and not line.startswith("#"))
    source = Path(props["waydroid.host_data_path"]).resolve()
    if not source.is_dir() or source.stat().st_uid != instance.uid:
        raise ValueError(f"stock Android data is missing or belongs to a different user: {source}")
    origin = json.dumps({"data": str(source), "images": str(stock_images.resolve())}) + "\n"
    marker = instance.state / "stock-origin.json"
    if instance.state.exists():
        if marker.is_file() and marker.read_text() == origin:
            return
        raise ValueError(f"profile already has data in {instance.state}")

    def copy_directory(path, target):
        if path.is_dir():
            target.mkdir(parents=True)
            run("cp", "--archive", "--reflink=always", "--one-file-system", f"{path}/.", target,
                timeout=540)

    instance.state.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    with tempfile.TemporaryDirectory(prefix=f".import-{instance.name}-", dir=instance.state.parent) as name:
        draft = Path(name) / "profile"
        draft.mkdir(mode=0o700)
        copy_directory(source, draft / "data")
        copy_directory(STOCK_WORK / "overlay", draft / "stock-overlay" / "system")
        copy_directory(STOCK_WORK / "overlay" / "vendor", draft / "stock-overlay" / "vendor")
        for partition in ("system", "vendor"):
            copy_directory(STOCK_WORK / "overlay_rw" / partition, draft / "overlay" / partition)
        (draft / "stock-properties.json").write_text(json.dumps(dict(config.items("properties"))
                                                                if config.has_section("properties") else {}))
        (draft / marker.name).write_text(origin)
        require_stopped()
        os.rename(draft, instance.state)


def delegate_cgroup(instance):
    # Keep Android and its LXC monitor in the systemd unit. The worker lives
    # in a leaf so the unit can delegate cgroup controllers to Android.
    path = next((line.removeprefix("0::/") for line in Path("/proc/self/cgroup").read_text().splitlines()
                 if line.startswith("0::/")), "")
    if Path(path).name != instance.unit:
        raise RuntimeError("expected a delegated cgroup v2 systemd service")
    group = Path("/sys/fs/cgroup") / path
    supervisor = group / "supervisor"
    supervisor.mkdir()
    (supervisor / "cgroup.procs").write_text(str(os.getpid()))
    controllers = (group / "cgroup.controllers").read_text().split()
    if controllers:
        (group / "cgroup.subtree_control").write_text(" ".join(f"+{name}" for name in controllers))
    return path


def mount_images(instance, images):
    rootfs = instance.runtime / "rootfs"
    rootfs.mkdir()
    for partition, filename in zip(("system", "vendor"), IMAGE_FILES):
        lower = instance.runtime / partition
        upper = instance.state / "overlay" / partition
        work = instance.state / "work" / partition
        for directory in (lower, upper, work):
            directory.mkdir(parents=True, exist_ok=True)
        run("mount", "-o", "ro,loop", images / filename, lower)
        target = rootfs if partition == "system" else rootfs / "vendor"
        imported = instance.state / "stock-overlay" / partition
        layers = f"{imported}:{lower}" if imported.is_dir() else str(lower)
        # A copied upper root cannot retain an inode index tied to the stock lower.
        index = ",index=off" if imported.is_dir() else ""
        run("mount", "-t", "overlay", "overlay", "-o",
            f"lowerdir={layers},upperdir={upper},workdir={work}{index}", target)
    return rootfs


def mount_binder(instance):
    binderfs = instance.runtime / "binder"
    binderfs.mkdir()
    run("mount", "-t", "binder", "binder", binderfs)
    # Compatibility with both empty C binderfs and Rust binderfs with precreated nodes.
    with (binderfs / "binder-control").open("rb") as control:
        for name in BINDER_DEVICES:
            node = binderfs / name
            if not node.is_char_device():
                fcntl.ioctl(control, 0xC1086201, struct.pack("256sII", name.encode(), 0, 0))
            node.chmod(0o666)
    return binderfs


def lxc_path(path):
    return str(path).replace("\\", r"\134").replace(" ", r"\040").replace("\t", r"\011")


def adb_public_key(path):
    with path.open("rb") as handle:
        fields = handle.read(4096).split(maxsplit=1)
    try:
        if fields and len(base64.b64decode(fields[0], validate=True)) == 524:
            return fields[0].decode("ascii")
    except binascii.Error:
        pass
    raise ValueError(f"{path} is not an ADB public key")


def state_dir():
    base = os.environ.get("XDG_STATE_HOME") or str(Path.home() / ".local/state")
    return Path(base) / "waydroid-manager"


def adb_key_dir():
    return state_dir() / "adb"


def disposable_idle_path(instance):
    return state_dir() / "disposable-idle" / instance.name


def read_disposable_activity(instance):
    try:
        return float(disposable_idle_path(instance).read_text().strip())
    except (FileNotFoundError, ValueError):
        return None


def _write_timestamp_file(path, value):
    with tempfile.NamedTemporaryFile(mode="w", prefix=f".{path.name}-",
                                     dir=path.parent, delete=False, encoding="utf-8") as handle:
        draft = Path(handle.name)
        try:
            handle.write(f"{float(value):.6f}\n")
            handle.flush()
            os.replace(draft, path)
        finally:
            draft.unlink(missing_ok=True)


def record_disposable_activity(instance, timestamp=None):
    if not instance.disposable:
        return
    path = disposable_idle_path(instance)
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    _write_timestamp_file(path, time.time() if timestamp is None else timestamp)


def clear_disposable_activity(instance):
    disposable_idle_path(instance).unlink(missing_ok=True)


def touch_disposable_idle_on_cleanup(instance):
    try:
        account = pwd.getpwuid(instance.uid)
        path = Path(account.pw_dir) / ".local/state/waydroid-manager/disposable-idle" / instance.name
        if not path.is_file():
            return
        os.setegid(account.pw_gid)
        os.seteuid(instance.uid)
        try:
            _write_timestamp_file(path, time.time())
        finally:
            os.seteuid(0)
            os.setegid(0)
    except OSError:
        pass


def default_adb_key(instance, *, required=True):
    conventional = Path.home() / ".android/adbkey.pub"
    if conventional.is_file() and conventional.with_suffix("").is_file():
        return conventional
    if not shutil.which("adb"):
        if not required:
            return None
        raise ValueError("install adb or configure adb_public_key before starting headless")
    directory = adb_key_dir()
    directory.mkdir(parents=True, exist_ok=True, mode=0o700)
    private_key = directory / instance.name
    public_key = private_key.with_suffix(".pub")
    guard = os.open(directory, os.O_RDONLY | os.O_DIRECTORY)
    try:
        fcntl.flock(guard, fcntl.LOCK_EX)
        if not private_key.exists():
            run("adb", "keygen", private_key)
        if not public_key.exists():
            result = output("adb", "pubkey", private_key)
            public_key.write_text(result + "\n")
    finally:
        os.close(guard)
    keys = os.environ.get("ADB_VENDOR_KEYS")
    os.environ["ADB_VENDOR_KEYS"] = f"{keys}:{private_key}" if keys else str(private_key)
    return public_key


def delete_adb_keys(instance):
    directory = adb_key_dir()
    if not directory.is_dir():
        return
    guard = os.open(directory, os.O_RDONLY | os.O_DIRECTORY)
    try:
        fcntl.flock(guard, fcntl.LOCK_EX)
        for path in (directory / instance.name, directory / f"{instance.name}.pub"):
            path.unlink(missing_ok=True)
    finally:
        os.close(guard)


headless_key = default_adb_key


def write_container_config(instance, rootfs, binderfs, cgroup, width, height, display, adb_key, magisk,
                           network, ip):
    data = instance.state / "data"
    data.mkdir(exist_ok=True)
    account = pwd.getpwuid(instance.uid)
    props = {
        "sys.use_memfd": "true",
        "ro.adb.secure": 1,
        "ro.debuggable": 0,
        "ro.opengles.version": 196610,
        "ro.vndk.lite": "true",
        "debug.stagefright.ccodec": 0,
        "waydroid.updater.disabled": "true",
        "waydroid.host.user": account.pw_name,
        "waydroid.host.uid": instance.uid,
        "waydroid.host.gid": account.pw_gid,
        "waydroid.host_data_path": data,
        "waydroid.background_start": "false",
        "waydroid.xdg_runtime_dir": "/run/xdg",
        "waydroid.wayland_display": "wayland-0",
        "waydroid.stub_sensors_hal": 1,
        "persist.waydroid.multi_windows": "false",
        "persist.waydroid.width": width,
        "persist.waydroid.height": height,
        "persist.adb.tcp.port": 5555,
    }
    imported = instance.state / "stock-properties.json"
    if imported.is_file():
        props = json.loads(imported.read_text()) | props
    render, vulkan_driver = wmandroid.render_device()
    props.update({
        "ro.hardware.gralloc": "gbm" if render else "default",
        "ro.hardware.egl": "mesa" if render else "swiftshader",
    })
    intel_video = False
    if render:
        props["gralloc.gbm.device"] = render
        if (rootfs / f"vendor/lib64/hw/vulkan.{vulkan_driver}.so").is_file():
            props["ro.hardware.vulkan"] = vulkan_driver
            intel_video = vulkan_driver == "intel"
            # Intel Vulkan device creation can abort Android's launcher in HWUI.
            props["debug.hwui.renderer"] = "skiagl" if intel_video else "skiavk"
            print(f"Android Vulkan driver {vulkan_driver} on {render}", flush=True)
    pulse = Path("/run/user") / str(instance.uid) / "pulse/native"
    if pulse.is_socket():
        props["waydroid.pulse_runtime_path"] = "/run/xdg/pulse"

    directory = instance.lxc / instance.name
    directory.mkdir(parents=True, mode=0o700)
    prop_file = directory / "waydroid.prop"
    prop_file.write_text("".join(f"{key}={value}\n" for key, value in props.items()))
    stock = "\n".join((WAYDROID_CONFIGS / name).read_text()
                      for name in ("config_base", "config_3", "config_4"))
    managed = {
        "lxc.rootfs.path": rootfs,
        "lxc.arch": platform.machine(),
        "lxc.uts.name": f"waydroid-{instance.name}",
        "lxc.cgroup.dir": cgroup,
        "lxc.seccomp.profile": WAYDROID_CONFIGS / "waydroid.seccomp",
        "lxc.net.0.link": network.bridge,
        "lxc.net.0.hwaddr": guest_mac(ip),
    }
    config = ["# Based on the installed Waydroid LXC templates."]
    for line in stock.splitlines():
        key = line.partition("=")[0].strip()
        if key not in managed and key not in ("lxc.include", "lxc.hook.post-stop"):
            config.append(line)
    config.extend(f"{key} = {value}" for key, value in managed.items())

    def entry(source, target, kind, options):
        config.append(f"lxc.mount.entry = {lxc_path(source)} {target} {kind} {options} 0 0")

    entry("tmpfs", "dev", "tmpfs", "nosuid")
    for source in ("/dev/null", "/dev/zero", "/dev/full", "/dev/tty", "/dev/fuse",
                   "/dev/uhid", "/dev/net/tun", render, *sorted(Path("/dev/dma_heap").glob("*"))):
        if source and Path(source).exists():
            entry(source, str(source).lstrip("/"), "none", "bind,create=file")
    for name in BINDER_DEVICES:
        entry(binderfs / name, f"dev/{name}", "none", "bind,create=file")
    entry("none", "dev/pts", "devpts", "newinstance,mode=644,ptmxmode=666,create=dir")
    for target in ("mnt_extra", "tmp", "var", "run", "run/xdg"):
        entry("tmpfs", target, "tmpfs", "nodev,create=dir")
    entry(display, "run/xdg/wayland-0", "none", "bind,ro,create=file")
    if pulse.is_socket():
        entry(pulse, "run/xdg/pulse/native", "none", "bind,ro,create=file")
    entry(data, "data", "none", "bind")
    entry(prop_file, "vendor/waydroid.prop", "none", "bind,ro,create=file")
    if adb_key:
        key_file = directory / "adb_keys"
        key_file.write_text(adb_public_key(adb_key) + "\n")
        key_file.chmod(0o644)
        entry(key_file, "adb_keys", "none", "bind,ro,create=file")
    if keylayout := wmandroid.stage_wayland_keylayout(rootfs, directory):
        source, target = keylayout
        entry(source, target, "none", "bind,ro,create=file")
    if intel_video:
        gpu_init = directory / "wmctl-gpu.rc"
        gpu_init.write_text("on early-init\n    export ANV_DEBUG video-decode,video-encode\n")
        entry(gpu_init, "vendor/etc/init/wmctl-gpu.rc", "none", "bind,ro,create=file")
    if magisk:
        for source, target, kind in wmandroid.stage_magisk(magisk, rootfs, directory):
            entry(source, target, "none", f"bind,ro,create={kind}")
    (directory / "config").write_text("\n".join(config) + "\n")


def bridge_alias(instance):
    try:
        return (Path("/sys/class/net") / instance.bridge / "ifalias").read_text().strip()
    except FileNotFoundError:
        return None


def host_ipv4_addresses(network):
    """Host IPv4 addresses/CIDRs that isolated guests must not reach via slirp4netns."""
    addresses = {"127.0.0.0/8", str(network.host), str(network.gateway)}
    try:
        links = json.loads(output("ip", "-j", "-4", "addr", "show"))
    except (OSError, ValueError, subprocess.SubprocessError):
        links = []
    for link in links:
        for info in link.get("addr_info", ()):
            local = info.get("local")
            if not local:
                continue
            try:
                ip = IPv4Address(local)
            except ValueError:
                continue
            if not ip.is_loopback and ip != network.dns:
                addresses.add(str(ip))
    return sorted(addresses)


def _iptables_has_input_chain():
    return (shutil.which("iptables") is not None
            and subprocess.run(["nft", "list", "chain", "ip", "filter", "INPUT"],
                               capture_output=True, timeout=12).returncode == 0)


def host_firewall_allow(network):
    """Allow host-bound traffic from this Waydroid bridge past host firewalls while active.

    Per-instance isolation is still enforced independently by table inet <network.firewall>.
    """
    if _iptables_has_input_chain():
        spec = ["-i", network.bridge, "-j", "ACCEPT", "-m", "comment", "--comment", network.tag]
        present = subprocess.run(["iptables", "-C", "INPUT", *spec],
                                 capture_output=True, timeout=12).returncode == 0
        if not present:
            run("iptables", "-I", "INPUT", "1", *spec)
    if shutil.which("firewall-cmd") is not None:
        active = subprocess.run(["firewall-cmd", "--state"], capture_output=True,
                                text=True, timeout=6).returncode == 0
        if active:
            subprocess.run(["firewall-cmd", "--zone=trusted", f"--add-interface={network.bridge}"],
                           capture_output=True, text=True, timeout=12)


def host_firewall_cleanup(network):
    if _iptables_has_input_chain():
        spec = ["-i", network.bridge, "-j", "ACCEPT", "-m", "comment", "--comment", network.tag]
        for _ in range(8):
            if subprocess.run(["iptables", "-C", "INPUT", *spec],
                              capture_output=True, timeout=12).returncode != 0:
                break
            subprocess.run(["iptables", "-D", "INPUT", *spec], capture_output=True, timeout=12)
    if shutil.which("firewall-cmd") is not None:
        active = subprocess.run(["firewall-cmd", "--state"], capture_output=True,
                                text=True, timeout=6).returncode == 0
        if active:
            subprocess.run(["firewall-cmd", "--zone=trusted", f"--remove-interface={network.bridge}"],
                           capture_output=True, text=True, timeout=12)


def network_firewall_rules(network, tap):
    bridge = network.bridge
    addrs = ", ".join(host_ipv4_addresses(network))
    return f'''
create table bridge {network.firewall} {{
    comment "{network.tag}"
    set isolated_guests {{
        type ipv4_addr
    }}
    set isolated_macs {{
        type ether_addr
    }}
    set host_addrs {{
        type ipv4_addr
        flags interval
        auto-merge
        elements = {{ {addrs} }}
    }}
    chain forward {{
        type filter hook forward priority -300; policy accept;
        oifname "{tap}" udp sport 68 udp dport 67 drop
        oifname "{tap}" ip saddr @isolated_guests ip daddr @host_addrs drop
        oifname "{tap}" ether saddr @isolated_macs ip daddr @host_addrs drop
        oifname "{tap}" ether saddr @isolated_macs meta protocol ip6 drop
    }}
}}
create table inet {network.firewall} {{
    comment "{network.tag}"
    set isolated_guests {{
        type ipv4_addr
    }}
    set isolated_macs {{
        type ether_addr
    }}
    chain input {{
        type filter hook input priority -10; policy accept;
        iifname "{bridge}" ct state established,related accept
        iifname "{bridge}" udp sport 68 udp dport 67 accept
        iifname "{bridge}" ip saddr @isolated_guests drop
        iifname "{bridge}" ether saddr @isolated_macs drop
    }}
    chain forward {{
        type filter hook forward priority -10; policy accept;
        iifname "{bridge}" oifname != "{bridge}" drop
        oifname "{bridge}" iifname != "{bridge}" drop
    }}
}}
'''


def apply_guest_isolation(network, ip, isolated):
    mac = guest_mac(ip)
    if isolated:
        addrs = ", ".join(host_ipv4_addresses(network))
        script = (
            f"flush set bridge {network.firewall} host_addrs\n"
            f"add element bridge {network.firewall} host_addrs {{ {addrs} }}\n"
            f"add element bridge {network.firewall} isolated_guests {{ {ip} }}\n"
            f"add element bridge {network.firewall} isolated_macs {{ {mac} }}\n"
            f"add element inet {network.firewall} isolated_guests {{ {ip} }}\n"
            f"add element inet {network.firewall} isolated_macs {{ {mac} }}\n"
        )
        try:
            run("nft", "-f", "-", input=script)
        except subprocess.CalledProcessError as error:
            raise RuntimeError(
                f"{network.subnet} bridge predates --isolate support; stop running profiles on it first"
            ) from error
    else:
        script = (
            f"destroy element bridge {network.firewall} isolated_guests {{ {ip} }}\n"
            f"destroy element bridge {network.firewall} isolated_macs {{ {mac} }}\n"
            f"destroy element inet {network.firewall} isolated_guests {{ {ip} }}\n"
            f"destroy element inet {network.firewall} isolated_macs {{ {mac} }}\n"
        )
        subprocess.run(["nft", "-f", "-"], input=script, text=True, capture_output=True, timeout=12)


def cleanup_network(instance):
    host_firewall_cleanup(instance)
    for family in ("bridge", "inet"):
        result = subprocess.run(["nft", "-j", "list", "table", family, instance.firewall],
                                capture_output=True, text=True, timeout=12)
        if result.returncode == 0:
            table = next(entry["table"] for entry in json.loads(result.stdout)["nftables"]
                         if "table" in entry)
            if table.get("comment") == instance.tag:
                run("nft", "delete", "table", family, instance.firewall)
    if bridge_alias(instance) == instance.tag:
        run("ip", "link", "delete", "dev", instance.bridge)


@contextmanager
def network_lock():
    # Serialize bridge creation and membership changes across profile services.
    with open("/run/lock/waydroid-manager.lock", "a") as guard:
        fcntl.flock(guard, fcntl.LOCK_EX)
        yield


def join_network(instance, address, isolated=False):
    """Add the instance to the shared network of its /24, starting it if needed.

    Returns the joined Network and its bridge ifindex."""
    with network_lock():
        network = Network.for_profiles(address.network, instance.uid)
        ip = address.ip
        previous = Network(address.network, instance.uid)
        if previous != network and systemd_status(previous)[0] != "inactive":
            # Profiles started before odd /24s moved to a /23 link still run on the /24
            # bridge. Join them there until the last one stops.
            if int(ip) - int(address.network.network_address) < 4:
                members = sorted(member.name for member in previous.members.iterdir())
                raise ValueError(f"{ip} needs the {network.subnet} network; stop the profiles still "
                                 f"on the {previous.subnet} network first ({', '.join(members)})")
            network = previous
        overlap = overlapping_routes(network.subnet, network)
        if overlap:
            raise ValueError(f"{network.subnet} overlaps host routes: {', '.join(overlap)}")
        active, _, _ = systemd_status(network)
        if active == "activating":
            run("systemctl", "start", network.unit, timeout=20)
        elif active != "active":
            if active != "inactive":
                run("systemctl", "stop", network.unit, timeout=20)
            command = [Path(sys.executable).resolve(), Path(__file__).resolve(), "network", str(network.uid)]
            run("systemd-run", "--unit", network.unit, "--description", network.tag,
                "--service-type=notify", "--collect", "--expand-environment=false",
                f"--property=RuntimeDirectory={network.unit_base}",
                "--property=TimeoutStartSec=12", "--property=TimeoutStopSec=8",
                f"--property=ExecStopPost={systemd_command([*command, 'cleanup', network.subnet])}",
                *command, "serve", str(network.subnet), timeout=24)
        for member in network.members.iterdir():
            if member.read_text() == str(ip):
                raise ValueError(f"{ip} is already in use by instance {member.name}")
        member_path = network.members / instance.name
        with member_path.open("x") as member:
            member.write(str(ip))
        isolated_path = network.isolated / instance.name
        try:
            if isolated:
                network.isolated.mkdir(mode=0o700, exist_ok=True)
                apply_guest_isolation(network, ip, True)
                isolated_path.write_text(str(ip))
            elif isolated_path.exists():
                apply_guest_isolation(network, ip, False)
                isolated_path.unlink(missing_ok=True)
        except Exception:
            member_path.unlink(missing_ok=True)
            isolated_path.unlink(missing_ok=True)
            if not any(network.members.iterdir()):
                subprocess.run(["systemctl", "stop", network.unit], capture_output=True, timeout=20)
            raise
        return network, network_ifindex(network)


def leave_network(instance, network):
    with network_lock():
        active, _, _ = systemd_status(network)
        if active == "inactive":
            return
        member_path = network.members / instance.name
        isolated_path = network.isolated / instance.name
        ip_text = None
        if member_path.is_file():
            ip_text = member_path.read_text().strip()
        was_isolated = isolated_path.exists()
        member_path.unlink(missing_ok=True)
        isolated_path.unlink(missing_ok=True)
        if not network.members.is_dir() or not any(network.members.iterdir()):
            run("systemctl", "stop", network.unit, timeout=20)
        elif was_isolated and ip_text:
            try:
                apply_guest_isolation(network, IPv4Address(ip_text), False)
            except ValueError:
                pass


def network_ifindex(network):
    if bridge_alias(network) != network.tag:
        raise RuntimeError(f"Waydroid bridge {network.bridge} is unavailable")
    return (Path("/sys/class/net") / network.bridge / "ifindex").read_text()


def start_network(network, children):
    bridge = network.bridge
    tap = f"wmt{bridge[4:]}"
    subnet = network.subnet
    host, gateway, dns = network.host, network.gateway, network.dns
    network.members.mkdir(mode=0o700)
    network.isolated.mkdir(mode=0o700, exist_ok=True)
    hosts = network.runtime / "dhcp-hosts"
    hosts.write_text("".join(f"{guest_mac(ip)},id:*,{ip},infinite\n" for ip in subnet.hosts() if ip > dns))

    run("ip", "link", "add", "name", bridge, "address", guest_mac(host), "type", "bridge")
    try:
        run("ip", "link", "set", "dev", bridge, "alias", network.tag)
    except (OSError, subprocess.SubprocessError, StopRequested):
        run("ip", "link", "delete", "dev", bridge)
        raise
    run("ip", "address", "add", f"{host}/{subnet.prefixlen}", "dev", bridge)
    run("ip", "link", "set", "dev", bridge, "up")

    # The TAP belongs to the slirp process through its fd. Dropping DHCP requests
    # to it lets dnsmasq assign the configured address to each guest. Host loopback
    # is allowed for bridge-mode guests; isolated guests are blocked from the host
    # in both the inet input chain and the bridge forward chain.
    with open("/dev/net/tun", "r+b", buffering=0) as tun:
        fcntl.ioctl(tun, 0x400454CA, struct.pack("16sH22x", tap.encode(), 0x0002 | 0x1000 | 0x8000))
        run("nft", "-f", "-", input=network_firewall_rules(network, tap))
        host_firewall_allow(network)
        run("ip", "link", "set", "dev", tap, "master", bridge, "up")
        children.append(subprocess.Popen(
            ["slirp4netns", "--netns-type=tapfd", f"--cidr={subnet}",
             str(tun.fileno())], pass_fds=(tun.fileno(),),
            user="nobody", group=pwd.getpwnam("nobody").pw_gid, extra_groups=[]))

    children.append(subprocess.Popen(
        ["dnsmasq", "--conf-file=/dev/null", "--keep-in-foreground", "--port=0",
         f"--interface={bridge}", "--bind-interfaces", "--dhcp-authoritative",
         f"--dhcp-range={subnet.network_address},static,{subnet.netmask}",
         f"--dhcp-hostsfile={hosts}",
         f"--dhcp-option=3,{gateway}", f"--dhcp-option=6,{dns}", "--leasefile-ro"]))


def serve_network(network):
    signal.signal(signal.SIGTERM, request_stop)
    signal.signal(signal.SIGINT, request_stop)
    children = []
    try:
        start_network(network, children)
        check_children(children)
        notify_ready(f"Network {network.subnet}")
        while True:
            time.sleep(1)
            check_children(children)
    except StopRequested:
        pass


def notify_ready(status):
    address = os.environ["NOTIFY_SOCKET"]
    message = f"READY=1\nSTATUS={status}".encode()
    with socket.socket(socket.AF_UNIX, socket.SOCK_DGRAM) as client:
        client.sendto(message, "\0" + address[1:] if address.startswith("@") else address)


def start_adb_server(instance, binary, vendor_keys):
    account = pwd.getpwuid(instance.uid)
    directory = instance.adb_socket.parent
    directory.mkdir(mode=0o700)
    os.chown(directory, instance.uid, account.pw_gid)
    environment = {"HOME": account.pw_dir, "PATH": os.defpath, "ADB_MDNS_AUTO_CONNECT": "0"}
    if vendor_keys:
        environment["ADB_VENDOR_KEYS"] = vendor_keys
    return subprocess.Popen(
        [binary, "-L", f"localfilesystem:{instance.adb_socket}",
         "--one-device", f"{instance.unit_base}-network", "server", "nodaemon"],
        user=instance.uid, group=account.pw_gid, extra_groups=[], env=environment)


class StopRequested(Exception):
    pass


def request_stop(_sig, _frame):
    raise StopRequested


def check_children(children):
    for child in children:
        if child.poll() is not None:
            raise RuntimeError(f"{child.args[0]} exited with status {child.returncode}")


def guest(instance, *args, timeout=6):
    if os.geteuid() != 0:
        return privileged("exec", instance.name, *args, timeout=timeout, capture_output=True).stdout.strip()
    return output(*instance.lxc_command("attach", "--clear-env", "--",
                                        "/system/bin/" + args[0], *args[1:]), timeout=timeout)


GUEST_PROGRAM = re.compile(r"[A-Za-z0-9_.+-]+")


def caller_uid():
    # sudo and pkexec set these from the real caller and drop them from user input.
    for key in ("SUDO_UID", "PKEXEC_UID"):
        value = os.environ.get(key, "")
        if value.isdecimal() and int(value) != 0:
            return int(value)
    raise ValueError("run wmctl-helper through sudo or pkexec from your desktop account")


def helper_main(argv):
    """Privileged operations, run as root on behalf of the calling desktop user."""
    if os.geteuid() != 0:
        raise ValueError("wmctl-helper must run as root through sudo or pkexec")
    if not argv:
        raise ValueError("expected a helper operation")
    uid = caller_uid()
    pwd.getpwuid(uid)
    os.environ["PATH"] = "/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin"
    operation, *args = argv
    if operation == "install-agent-guard" and not args:
        copy_system_agent_guard()
        return 0
    if not args or not INSTANCE_NAME.fullmatch(args[0]):
        raise ValueError("expected a valid instance name")
    instance = Instance(args[0], uid)
    if operation == "start" and len(args) == 2:
        request = json.loads(args[1])
        if request.get("instance") != instance.name:
            raise ValueError("start request names a different instance")
        launch(uid, request)
    elif operation == "stop" and len(args) == 1:
        active, _, _ = systemd_status(instance)
        if active != "inactive":
            run("systemctl", "stop", instance.unit, timeout=40)
    elif operation == "logs" and len(args) == 1:
        os.execvp("journalctl", ["journalctl", "--no-pager", "-n", "200", "-u", instance.unit])
    elif operation == "exec" and len(args) >= 2 and GUEST_PROGRAM.fullmatch(args[1]):
        active, _, _ = systemd_status(instance)
        if active != "active" and active != "activating":
            raise ValueError(f"{instance.name} is not running")
        command = instance.lxc_command("attach", "--clear-env", "--", "/system/bin/" + args[1], *args[2:])
        os.execvp(command[0], command)
    elif operation == "delete-disposable" and len(args) == 1:
        remove_disposable_state(Instance(instance.name, uid, disposable=True))
    elif operation == "delete-instance" and len(args) == 1:
        remove_instance_state(instance)
    elif operation == "import-stock" and len(args) == 2:
        require_images(Path(args[1]))
        copy_stock(instance, Path(args[1]))
    else:
        raise ValueError(f"unsupported helper operation: {operation}")
    return 0


def wait_for_boot(instance, children, address, width, height):
    deadline = time.monotonic() + BOOT_TIMEOUT
    while time.monotonic() < deadline:
        check_children(children)
        try:
            ready = guest(instance, "getprop", "sys.boot_completed") == "1"
            if ready:
                ready = str(address) in guest(instance, "ip", "-o", "-4", "address",
                                              "show", "dev", "eth0").split()
                if ready:
                    break
        except (subprocess.CalledProcessError, subprocess.TimeoutExpired):
            pass
        time.sleep(1)
    else:
        print(boot_diagnostics(instance), file=sys.stderr, flush=True)
        raise RuntimeError(f"Android did not boot with {address} within {BOOT_TIMEOUT} seconds")

    guest(instance, "wm", "size", f"{width}x{height}")
    guest(instance, "setprop", "waydroid.active_apps", "Waydroid")
    # Check the actual endpoint before the CLI reports a successful launch.
    while time.monotonic() < deadline:
        check_children(children)
        try:
            with socket.create_connection((str(address.ip), 5555), timeout=1):
                return
        except OSError:
            time.sleep(1)
    raise RuntimeError(f"ADB endpoint {address.ip}:5555 did not open")


BOOT_PROPERTIES = ("sys.boot_completed", "init.svc.servicemanager", "init.svc.hwservicemanager",
                   "init.svc.surfaceflinger", "init.svc.zygote", "init.svc.vold",
                   "init.svc.waydroid-net", "ro.build.flavor")


def boot_diagnostics(instance):
    """Describe a stalled boot for the journal: host memory, Android services and log tail."""
    lines = ["Boot diagnostics:"]
    try:
        memory = dict(line.split(":", 1) for line in Path("/proc/meminfo").read_text().splitlines())
        lines.append("host " + ", ".join(f"{key} {memory[key].strip()}"
                                         for key in ("MemAvailable", "SwapFree") if key in memory))
    except OSError:
        pass
    for prop in BOOT_PROPERTIES:
        try:
            lines.append(f"{prop}={guest(instance, 'getprop', prop, timeout=4)}")
        except (OSError, subprocess.SubprocessError) as error:
            lines.append(f"{prop}: unavailable ({type(error).__name__})")
            break
    else:
        try:
            log = guest(instance, "logcat", "-d", "-t", "60", "-b", "main,system,crash", timeout=8)
            lines.extend(f"logcat: {line}" for line in log.splitlines()[-60:])
        except (OSError, subprocess.SubprocessError):
            pass
    return "\n".join(lines)


def failure_reason(instance, since):
    """The last 'wmctl:' error a profile service logged since `since` (epoch seconds), if any."""
    try:
        log = output("journalctl", "--no-pager", "-o", "cat", "-u", instance.unit,
                     f"--since=@{int(since)}", timeout=10)
    except (OSError, subprocess.SubprocessError):
        return None
    reasons = [line.removeprefix("wmctl: ") for line in log.splitlines() if line.startswith("wmctl: ")]
    return reasons[-1] if reasons else None


def serve(instance, images, address, width, height, display, adb_key, adb_binary, adb_vendor_keys,
          magisk, compositor, imported_stock, media_percent, play_services=True, isolated=False):
    signal.signal(signal.SIGTERM, request_stop)
    signal.signal(signal.SIGINT, request_stop)
    children = []
    lxc = None
    adb_server = None
    log = instance.runtime / "lxc.log"
    try:
        if imported_stock and not (instance.state / "stock-origin.json").is_file():
            raise ValueError("profile is marked as imported, but its stock data is missing")
        cgroup = delegate_cgroup(instance)
        run("mount", "--make-rprivate", "/")
        if compositor:
            display, process = wmandroid.start_headless(instance, compositor, width, height,
                                                       pwd.getpwuid(instance.uid))
            children.append(process)
        validate_socket(display, instance.uid)
        session_socket = display.stat()
        rootfs = mount_images(instance, images)
        binderfs = mount_binder(instance)
        network, ifindex = join_network(instance, address, isolated=isolated)
        if isolated:
            (instance.runtime / "isolated").write_text("1\n")
        else:
            (instance.runtime / "isolated").unlink(missing_ok=True)
        # Android reports the link prefix: /23 for an odd /24.
        link_address = IPv4Interface(f"{address.ip}/{network.subnet.prefixlen}")
        write_container_config(instance, rootfs, binderfs, cgroup, width, height, display, adb_key, magisk,
                               network, address.ip)
        lxc = subprocess.Popen(instance.lxc_command("start", "-F", "-l", "INFO", "-o", log))
        children.append(lxc)
        wait_for_boot(instance, children, link_address, width, height)
        android = partial(guest, instance)
        wmandroid.set_google_services(android, play_services)
        wmandroid.disable_play_protect(android)
        if not imported_stock:
            wmandroid.disable_heads_up(android)
        if media_percent is not None:
            wmandroid.media_volume(android, media_percent)
        wmandroid.disable_keyboards(android)
        if compositor:
            android("settings", "put", "global", "stay_on_while_plugged_in", "7")
        if magisk:
            wmandroid.configure_root(android)
        if adb_binary:
            adb_server = start_adb_server(instance, adb_binary, adb_vendor_keys)
            deadline = time.monotonic() + 4
            while (not instance.adb_socket.is_socket() and adb_server.poll() is None
                   and time.monotonic() < deadline):
                time.sleep(0.05)
            if not instance.adb_socket.is_socket():
                print("Private ADB server did not open its socket.", file=sys.stderr, flush=True)
        print(f"Android ready at {address.ip}:5555 ({width}x{height})", flush=True)
        (instance.runtime / "display-size").write_text(f"{width} {height}\n")
        (instance.runtime / "images").write_text(f"{images}\n")
        notify_ready(f"ADB {address.ip}")
        while True:
            time.sleep(1)
            check_children(children)
            if network_ifindex(network) != ifindex:
                raise RuntimeError(f"Waydroid bridge {network.bridge} was recreated")
            if not os.path.samestat(session_socket, display.stat()):
                raise RuntimeError(f"Wayland display closed: {display}")
    except StopRequested:
        pass
    except Exception:
        if log.exists():
            print("\n".join(log.read_text(errors="replace").splitlines()[-50:]), flush=True)
        raise
    finally:
        signal.signal(signal.SIGTERM, signal.SIG_IGN)
        signal.signal(signal.SIGINT, signal.SIG_IGN)
        try:
            if lxc and lxc.poll() is None:
                try:
                    run(*instance.lxc_command("stop", "-t", "8"), timeout=10)
                except (subprocess.CalledProcessError, subprocess.TimeoutExpired):
                    run(*instance.lxc_command("stop", "-k"), timeout=6)
        finally:
            for child in children:
                child.terminate()
            if adb_server:
                adb_server.terminate()


def main():
    # Entry points are started as transient system services by wmctl-helper.
    if os.geteuid() != 0 or len(sys.argv) < 4:
        raise ValueError("expected a privileged Waydroid Manager service")
    name, uid, action, *args = sys.argv[1:]
    if not uid.isdecimal() or int(uid) == 0:
        raise ValueError("invalid instance name or desktop user ID")
    if name == "network":
        subnet, = args
        network = Network(IPv4Network(subnet), int(uid))
        if network.subnet.prefixlen not in (23, 24):
            raise ValueError("expected an IPv4 /23 or /24 network")
        if action == "cleanup":
            cleanup_network(network)
        elif action == "serve" and os.environ.get("RUNTIME_DIRECTORY") == str(network.runtime):
            serve_network(network)
        else:
            raise ValueError("unexpected Waydroid Manager network invocation")
        return
    if not re.fullmatch(r"[a-z][a-z0-9]{0,5}", name):
        raise ValueError("invalid instance name")
    instance = Instance(name, int(uid))
    if action == "cleanup":
        if args:
            subnet, = args
            subnet = IPv4Network(subnet)
            # The profile /24 maps to its link; it can also still be on a /24 bridge
            # started before odd /24s moved to /23 links (see join_network).
            for network in dict.fromkeys((Network.for_profiles(subnet, instance.uid),
                                          Network(subnet, instance.uid))):
                leave_network(instance, network)
        else:
            cleanup_network(instance)
        if DISPOSABLE_INSTANCE.fullmatch(name):
            touch_disposable_idle_on_cleanup(instance)
    elif action == "delete-disposable" and not args:
        remove_disposable_state(Instance(name, int(uid), disposable=True))
    elif action == "import-stock":
        images, = args
        copy_stock(instance, Path(images))
    elif action == "serve" and os.environ.get("RUNTIME_DIRECTORY") == str(instance.runtime):
        (images, address, width, height, display, adb_key, adb_binary, adb_vendor_keys,
         magisk, compositor, imported_stock, media_percent, services, *mode) = args
        if services not in ("gms", "no-gms"):
            raise ValueError("invalid Google services mode")
        flags = set(mode)
        if len(flags) != len(mode) or not flags <= {"disposable", "isolated"}:
            raise ValueError("invalid service mode flags")
        if "disposable" in flags:
            if not DISPOSABLE_INSTANCE.fullmatch(name) or imported_stock == "yes":
                raise ValueError("invalid disposable service invocation")
            instance = Instance(name, int(uid), disposable=True)
        serve(instance, Path(images), IPv4Interface(address), int(width), int(height),
              Path(display) if display else None, Path(adb_key) if adb_key else None, adb_binary,
              adb_vendor_keys, Path(magisk) if magisk else None, compositor, imported_stock == "yes",
              int(media_percent) if media_percent else None, services == "gms",
              isolated="isolated" in flags)
    else:
        raise ValueError("unexpected Waydroid Manager service invocation")


if __name__ == "__main__":
    try:
        main()
    except (OSError, ValueError, RuntimeError, subprocess.SubprocessError) as error:
        sys.exit(f"wmctl: {error}")
