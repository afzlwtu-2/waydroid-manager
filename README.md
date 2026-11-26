# Waydroid Manager

`wmctl` runs Android profiles on your Wayland desktop or with a persistent
headless display. Each profile has its own resolution, IPv4 address, authenticated
ADB endpoint, user data and writable overlays. Profiles share the read-only
Waydroid system and vendor images.

## Start a profile

Run these commands as your desktop user from the project directory. Starting
and stopping profiles uses `sudo` for the LXC container and network setup.

```sh
./wmctl doctor
./wmctl start agent-1
./wmctl status
./wmctl adb agent-1
./wmctl adb agent-1 shell wm size
./wmctl stop agent-1
```

Startup authorizes the configured `adb_public_key` or defaults to your host
ADB key in `~/.android/adbkey.pub`, so new profiles trust your desktop without
an approval prompt. You can connect directly with `adb connect
192.168.233.11:5555` and target it with `adb -s 192.168.233.11:5555`.

| Profile | Android IP | ADB target | Resolution |
| --- | --- | --- | --- |
| `agent-1` | `192.168.233.11` | `192.168.233.11:5555` | 480 × desktop work area |
| `agent-2` | `192.168.233.12` | `192.168.233.12:5555` | 1920 × 1080 |
| `rok` | `192.168.233.10` | `192.168.233.10:5555` | 1280 × 720 |

Profiles start headless by default. For `agent-1`, `height = 0` uses the
desktop work-area height at boot. It excludes desktop panels and COSMIC's
configured outer window gaps. Set `WMCTL_WORKAREA_HEIGHT` on a host without
a measurable desktop work area. Use `wmctl status` to see whether a testing
profile is available or reserved.

`wmctl status` also shows the live Android resolution and orientation, Media
volume percentage, and mute state. Stopped profiles show their configured size
and unavailable audio. If Android cannot be queried, display sizes are labeled
`runtime` or `configured` and audio is marked unavailable. `status --json`
includes `orientation`, `rotation` (degrees), `display_source`, `volume_percent`,
and `muted`; unavailable audio and rotation values are `null`.

Start `agent-2` the same way while `agent-1` is running. Use `./wmctl restart
agent-1` to apply configuration changes and keep the profile's Android data.
A running profile restarts in its current display mode unless you specify
`--headless` or `--window`.
Use `./wmctl logs agent-1` to see its boot logs or diagnose a failed launch.

## App scanning

Managed profiles disable Google Play Protect app scanning, unknown-app uploads,
and ADB install verification during startup, including existing and imported
profiles. Startup verifies the settings before reporting the instance ready.
This controls app scanning; Android package validity, signature, compatibility,
and permission checks still apply.

## Android audio

```sh
wmctl start agent-1 --mute
wmctl start agent-2 --volume 40
wmctl volume agent-1
wmctl volume agent-1 60
wmctl volume agent-1 --mute
```

`start` and `restart` accept `--volume PERCENT` and `--mute`. These commands
read and change Android's Media slider for that profile. Android rounds the
percentage to a supported step and saves the setting. Mute sets the slider
to zero. Set a positive level to restore sound.

## Create and attach to a headless profile

```sh
wmctl add build-test --headless --width 1600 --height 900
wmctl start build-test
wmctl shell build-test su -c id
wmctl attach build-test
```

`add` picks an unused guest address on the configured shared subnet. Pass
`--address 192.168.233.20/24` to choose one explicitly. Use
`start PROFILE --headless` or `--window`
to override the configured display mode for one launch.
Use `--width` and `--height` on `start` or `restart` to set the Android
display size for that boot. Use `--orientation portrait` or
`--orientation landscape` to arrange the dimensions.

Headless profiles use a dedicated Gamescope compositor supervised by the same
system service as Android. Closing the scrcpy viewer leaves that compositor
and Android running. `attach` can reconnect to the same display on the
desktop. Both headless and windowed startups authorize the configured ADB key,
or select the desktop user's key and create a manager key when needed.

For a windowed profile, `attach` wakes the native Wayland window. Switch a
running headless profile to a native window with `wmctl restart PROFILE --window`.

## Disposable profiles

Use `--disposable` when a profile should keep its data only for one task.
Choose your own name and work with its assigned ADB address.

```sh
wmctl add codex-build-test --disposable --headless
wmctl start codex-build-test
wmctl stop codex-build-test
wmctl delete codex-build-test
```

`delete` removes the profile and its Android data. It requires the profile
to be stopped and unreserved. `agent-1`, `agent-2`, and `rok` are persistent
profiles protected from `delete`. The shared images remain available.

## ROK profile

`wmctl start rok` opens the imported ROK profile in a native Wayland window.
On another installation, `wmctl import-stock rok` registers and clones the
stopped stock profile using filesystem reflinks. It carries forward Android
data, stock overlays and custom properties while keeping the original
storage available for rollback.

Use `wmctl create NAME` or `wmctl add NAME` to register a new profile.
Use `wmctl rename OLD NEW` to change its name and keep the data, instance ID,
and ADB address. Add `--testing` at creation to let agents claim the profile.

`wmctl install-agent-guard` adds user-level `wmctl` and `waydroid` commands
in `~/.local/bin`. The `waydroid` command directs agents to the manager.
Use `wmctl install-agent-guard --system` to cover the legacy command on
`sudo`'s PATH as well.
The original package command is available at `/usr/bin/waydroid`.

## Root, input and graphics

Each managed profile gets Magisk from the host's Waydroid bootstrap at
`/var/lib/waydroid/overlay/system/etc/init`. Startup ensures the full Magisk
app is installed, replacing the boot-installed stub when present. Android
apps can request `su` through Magisk's per-app approval prompt. The profile
grants `su` to the authenticated Android ADB shell. Startup disables Android
keyboard and voice-input services, and unmaps Left/Right Meta (Windows) keys on
Waydroid's `wayland_keyboard` input device so WM `Meta` shortcuts do not leak
into Android or trigger Google Assistant. Physical keyboard input still works.

The manager passes the host GPU render node through to Android and selects
the matching Vulkan driver in the vendor image. On Intel, Android's UI uses
Skia OpenGL to avoid a Vulkan initialization crash in the launcher. Apps can
still use the Intel Vulkan driver and the available ANV Vulkan Video extensions.
Android apps using MediaCodec depend on the codecs supplied by the image. The
installed image exposes software encoders, and the attached viewer can decode
its stream using host VA-API.

## Configuration

Edit [profiles.toml](profiles.toml) or pass `--config /path/to/profiles.toml`
before the command. Set `network.subnet` to a private IPv4 /24 and give each
profile a unique `instance` identifier and guest address on that subnet.
Active managed profiles on the subnet share a bridge and can reach each other
directly by IP. Guest addresses use host numbers .4 through .254. The bridge
uses .1 and the userspace network uses .2 and .3 for its gateway and DNS.
`./wmctl plan` shows the addresses, resolution and paths.

To migrate an older config, add `[network]` with `subnet = "192.168.233.0/24"`
and update the profile addresses to unique IPs in that subnet. Restart the
running managed profiles to apply the change. If a running profile already uses
the chosen subnet, restart that profile first to release its old bridge.
Persistent data and overlays live under `/var/lib/waydroid-manager/<uid>/<instance>/`.

For unattended ADB, set `adb_public_key = "~/.android/adbkey.pub"` in that
profile. Android will trust that public key at boot. With `adb` on the
starting user's `PATH`, each profile gets a private host ADB server for
`wmctl adb` and MCP. To use a custom key, configure its public file and set
`ADB_VENDOR_KEYS` to the corresponding private key before starting the profile.

The backend uses the installed Waydroid LXC templates and requires a Linux
systemd host with cgroup v2, Binder, LXC, `ip`, `nft`, `dnsmasq`, `slirp4netns`,
`sudo` and Python 3.11 or newer. Install Android Platform Tools for `adb`.
Gamescope is required for headless mode and scrcpy for attaching a viewer.

## MCP for AI agents

Run `./wmctl mcp --testing AGENT_NAME` or `./wmctl mcp --profile PROFILE` as a
local stdio MCP server. It uses the official Python MCP SDK through
[uv](https://docs.astral.sh/uv/). Configure an MCP client to launch it with the
same Wayland environment and `PATH` as your desktop session. Lifecycle tools use
noninteractive `sudo`, so the client needs the same authorization as an
unattended `wmctl start`.

Register `wmctl mcp --testing AGENT_NAME` for shared Android testing; unnamed MCP
servers without `--testing` or `--profile` are rejected. Up to five test
profiles can be claimed and used concurrently by the same client.
For a fresh instance, call `waydroid_add_profile` with a profile name starting
with `<agent>-` (for example, `codex-build-test`) and `disposable: true`, then
pass that name to `waydroid_claim`. Use its returned serial explicitly for ADB
and Flutter. When a profile is no longer needed, call `waydroid_release` with
its `profile` name (or omit `profile` to release all claimed profiles).
Disposable profiles created during the MCP session are automatically stopped and
deleted on `waydroid_release` and on MCP server exit (or can be deleted
explicitly with `waydroid_delete_profile`). Reload an already-running MCP
connection to discover the new tool.

An unnamed `waydroid_claim` selects an available persistent testing profile.
`waydroid_profiles` shows availability, reservations, and disposable status.
Pass `width`, `height` or `orientation` to `waydroid_claim` or to a lifecycle
start or restart. For example, `{"width": 1080, "height": 1920}` claims a
free profile as a portrait tablet.

Set `volume` from 0 to 100 on a claim, start or restart. Use
`waydroid_volume` to read or change the running profile's Android media level.
Use 0 to mute.

Use `waydroid_add_profile` to create a disposable `<agent>-*` test profile and
pass its name to `waydroid_claim` when that profile is needed.
`waydroid_rename_profile` renames an unreserved `<agent>-*` profile after its
reservation has been released.

Example client configuration for an agent assigned to one instance.

```json
{
  "mcpServers": {
    "waydroid": {
      "command": "/absolute/path/to/waydroid-manager/wmctl",
      "args": ["mcp", "--profile", "agent-1"]
    }
  }
}
```

Use `--testing AGENT_NAME` instead of `--profile` to expose the shared testing
pool and `<agent>-*` disposable profile creation in the selected configuration.
Use `waydroid_profile_action` with `start`, `stop`, or `restart`. Set
`headless: true` to select headless mode for a start or restart. The server also
offers Android shell commands, PNG screenshots and APK installation. Use
`android_shell` with `input` or `am` to interact with Android apps. Set
`adb_public_key` for unattended access and set the client's tool timeout to at
least 305 seconds for cold boots.
