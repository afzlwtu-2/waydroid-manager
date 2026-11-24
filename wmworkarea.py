"""Read the usable height of the desktop without mapping a window."""

import os
from pathlib import Path
import re
import socket
import struct
import subprocess

HEIGHT_ENV = "WMCTL_WORKAREA_HEIGHT"
HEIGHT_HELP = f"could not measure the desktop work area; set {HEIGHT_ENV} to the usable pixel height"


def desktop_environment():
    env = os.environ.copy()
    if not env.get("WAYLAND_DISPLAY"):
        env.setdefault("XDG_RUNTIME_DIR", f"/run/user/{os.getuid()}")
        try:
            lines = subprocess.check_output(["systemctl", "--user", "show-environment"], env=env,
                                            stderr=subprocess.DEVNULL, text=True, timeout=2)
        except (OSError, subprocess.SubprocessError):
            return env
        for line in lines.splitlines():
            key, _, value = line.partition("=")
            if key in ("WAYLAND_DISPLAY", "XDG_CURRENT_DESKTOP", "XDG_CONFIG_HOME"):
                env[key] = value
    return env


def integers(*values):
    return struct.pack(f"={len(values)}I", *values)


def wire_string(value):
    data = value.encode() + b"\0"
    return integers(len(data)) + data + b"\0" * (-len(data) % 4)


def maximized_height(path):
    """Query the xdg-shell configure for a bufferless maximized toplevel."""
    with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as connection:
        connection.settimeout(2)
        connection.connect(str(path))

        def send(obj, opcode, payload=b""):
            connection.sendall(integers(obj, ((len(payload) + 8) << 16) | opcode) + payload)

        with connection.makefile("rb") as stream:
            def receive():
                obj, word = struct.unpack("=II", stream.read(8))
                opcode = word & 0xFFFF
                length = (word >> 16) - 8
                if length < 0 or length % 4:
                    raise ValueError("invalid Wayland message size")
                payload = stream.read(length)
                if obj == 1 and opcode == 0:
                    raise ValueError("Wayland configure failed")
                return obj, opcode, payload

            # wl_display.get_registry and sync, then wl_registry.bind.
            send(1, 1, integers(2))
            send(1, 0, integers(3))
            globals_by_name = {}
            while True:
                obj, opcode, payload = receive()
                if obj == 3:
                    break
                if obj == 2 and opcode == 0:
                    name, length = struct.unpack_from("=II", payload)
                    interface = payload[8:8 + length - 1].decode()
                    globals_by_name[interface] = name
            for interface, obj in (("wl_compositor", 4), ("xdg_wm_base", 5)):
                send(2, 0, integers(globals_by_name[interface]) + wire_string(interface) + integers(1, obj))

            # wl_compositor.create_surface, xdg_wm_base.get_xdg_surface,
            # xdg_surface.get_toplevel, xdg_toplevel.set_maximized, wl_surface.commit.
            send(4, 0, integers(6))
            send(5, 2, integers(7, 6))
            send(7, 1, integers(8))
            send(8, 9)
            send(6, 6)
            height = None
            while True:
                obj, opcode, payload = receive()
                if obj == 8 and opcode == 0:
                    _, height = struct.unpack_from("=ii", payload)
                elif obj == 7 and opcode == 0:
                    return height
                elif obj == 5 and opcode == 0:
                    send(5, 3, payload)


def cosmic_outer_gap(config_home):
    config = Path(config_home or Path.home() / ".config") / "cosmic"
    try:
        dark = (config / "com.system76.CosmicTheme.Mode/v1/is_dark").read_text().strip() == "true"
        theme = "Dark" if dark else "Light"
        gaps = (config / f"com.system76.CosmicTheme.{theme}/v2/gaps").read_text()
    except FileNotFoundError:
        return 0
    match = re.fullmatch(r"\s*\(\s*(\d+)\s*,\s*\d+\s*\)\s*", gaps)
    return int(match[1]) if match else 0


def height():
    if override := os.environ.get(HEIGHT_ENV):
        if not re.fullmatch(r"[0-9]{1,4}", override) or not int(override):
            raise ValueError(f"{HEIGHT_ENV} must be a pixel height between 1 and 9999")
        return int(override)

    env = desktop_environment()
    display = env.get("WAYLAND_DISPLAY")
    if not display:
        return None
    path = Path(env.get("XDG_RUNTIME_DIR") or f"/run/user/{os.getuid()}") / display
    try:
        measured = maximized_height(path)
    except (OSError, ValueError, KeyError, struct.error):
        return None
    if not measured:
        return None
    if "COSMIC" in env.get("XDG_CURRENT_DESKTOP", "").upper().split(":"):
        measured -= 2 * cosmic_outer_gap(env.get("XDG_CONFIG_HOME"))
    return measured if 1 <= measured <= 9999 else None
