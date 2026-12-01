<div align="center">

# 📱 Waydroid Manager

### Run multiple isolated Android containers on Linux, side by side, with one command

**`wmctl`** turns a single [Waydroid](https://waydro.id) install into a fleet of independent Android profiles.
Each one gets its own data, IP address, resolution, ADB endpoint and root. Run them in Wayland windows
or fully headless, start them at boot with systemd, and let AI agents drive them over MCP.

[![Platform: Linux](https://img.shields.io/badge/platform-Linux-FCC624?logo=linux&logoColor=black)](#requirements)
[![Wayland](https://img.shields.io/badge/display-Wayland%20%7C%20headless-1f6feb)](#display-modes-windowed-and-headless)
[![Python 3.11+](https://img.shields.io/badge/python-3.11%2B-3776AB?logo=python&logoColor=white)](#requirements)
[![systemd](https://img.shields.io/badge/init-systemd-30D475)](#start-profiles-at-boot-with-systemd)
[![Root: Magisk](https://img.shields.io/badge/root-Magisk-00AF9C)](#step-2--root-waydroid-with-magisk)
[![MCP server](https://img.shields.io/badge/AI%20agents-MCP%20server-8A2BE2)](#mcp-server-for-ai-agents)

[Features](#-features) •
[Installation](#-installation) •
[Quick start](#-quick-start) •
[Networking](#-networking) •
[systemd](#start-profiles-at-boot-with-systemd) •
[MCP](#mcp-server-for-ai-agents) •
[FAQ](#-faq)

</div>

---

## Why Waydroid Manager?

Stock Waydroid runs **one** Android container per machine. That's fine for a phone-on-the-desktop, but not
for app testing, CI, game multi-accounting, automation, or parallel AI-agent work. Waydroid Manager adds
**multi-instance Waydroid** without forking it. It reuses the official read-only system and vendor images
and gives every profile its own writable overlay, `/data`, Binder devices, network address and systemd service.

You don't hand-edit LXC configs, bridges, `iptables`/`nftables` rules or DHCP. `wmctl` creates and
tears down all of the networking and interfaces itself, supervised by systemd.

```console
$ wmctl start agent-1 && wmctl start agent-2
agent-1 is ready at 192.168.233.11:5555 (480x1048)
agent-2 is ready at 192.168.233.12:5555 (1920x1080)

$ wmctl status
agent-1   active (running)   192.168.233.11:5555   480x1048 portrait     media 40%
agent-2   active (running)   192.168.233.12:5555   1920x1080 landscape   media 0% (muted)
```

## ✨ Features

| | Feature | What you get |
| --- | --- | --- |
| 🧩 | **Multiple Waydroid instances** | Run any number of Android profiles at once, each with isolated `/data`, overlays, Binder devices and LXC container. |
| 🌐 | **Automatic networking** | A managed Linux bridge, nftables firewall, `dnsmasq` DHCP with static leases and `slirp4netns` NAT. Each profile gets a fixed IP and the profiles can reach each other. |
| ⚙️ | **systemd native** | Each profile and the shared network run as systemd services with cgroup v2 delegation and clean `ExecStopPost` teardown. `wmctl enable` starts profiles at login or boot. |
| 🖥️ | **Windowed or headless** | Native Wayland windows, or headless profiles on a private Gamescope compositor you can `attach` to with scrcpy at any time. |
| 📐 | **Per-profile resolution** | Choose width, height and orientation for each profile or for a single boot. `height = 0` fits the desktop work area. |
| 🔐 | **Root by default** | Every profile gets Magisk from your Waydroid bootstrap. The full Magisk app is installed and ADB shell gets `su`. |
| 🔌 | **Zero-prompt ADB** | Your host ADB key is trusted at boot. Every profile has a stable `IP:5555` target and its own private ADB server. |
| 🎮 | **GPU acceleration** | Passes the host render node through and selects the matching Vulkan driver, with an Intel launcher workaround. |
| 🔊 | **Audio control** | Read or set each profile's Android media volume, or start muted. |
| ♻️ | **Disposable profiles** | Throwaway Android instances for one task. `wmctl delete` removes all their data. |
| 📦 | **Import your existing Waydroid** | Clone the stock Waydroid data into a managed profile with reflinks, keeping the original for rollback. |
| 🛡️ | **Leaves your personal Waydroid alone** | The stock session, its data and images aren't touched. Shared images are mounted read-only. |
| 🤖 | **MCP server for AI agents** | Claude, Codex and other MCP clients can claim, boot, screenshot, shell into and install APKs on up to five profiles in parallel. |
| ⌨️ | **Desktop-friendly input** | Meta (Windows) keys are unmapped inside Android so your compositor shortcuts don't open Google Assistant. |

## 📋 Requirements

- A Linux desktop with **systemd**, **cgroup v2** and kernel **Binder** support (`binder_linux`, or a kernel such as linux-zen or CachyOS that ships it)
- **Python 3.11+**
- `sudo`, `lxc`, `iproute2` (`ip`), `nftables` (`nft`), `dnsmasq`, `slirp4netns`
- Optional: Android Platform Tools (`adb`), `gamescope` for headless profiles, `scrcpy` to view headless profiles, [`uv`](https://docs.astral.sh/uv/) for the MCP server

<details>
<summary>Install the host packages on common distros</summary>

```sh
# Arch Linux / CachyOS / EndeavourOS
sudo pacman -S --needed lxc nftables dnsmasq slirp4netns iproute2 android-tools gamescope scrcpy

# Debian / Ubuntu
sudo apt install lxc nftables dnsmasq-base slirp4netns iproute2 adb gamescope scrcpy

# Fedora
sudo dnf install lxc nftables dnsmasq slirp4netns iproute android-tools gamescope
# scrcpy for Fedora is available from COPR or as a release binary
```

</details>

## 🚀 Installation

Installation has three steps: install Waydroid the official way, root it with Magisk, then install `wmctl`.

### Step 1 — Install Waydroid (official method)

Follow the official guide at **[docs.waydro.id](https://docs.waydro.id/usage/install-on-desktops)**. In short:

```sh
# Ubuntu / Debian
sudo apt install curl ca-certificates
curl -s https://repo.waydro.id | sudo bash
sudo apt install waydroid

# Arch Linux and derivatives
sudo pacman -S waydroid          # or install it from the AUR

# Fedora
sudo dnf install waydroid
```

Then download the Android images once:

```sh
sudo waydroid init               # LineageOS without Google apps
sudo waydroid init -s GAPPS      # or with Google Play services
```

Waydroid Manager reads the images from `/var/lib/waydroid/images` and the LXC templates from the
Waydroid package. You don't need to configure Waydroid's own networking. `wmctl` handles that for its profiles.

### Step 2 — Root Waydroid with Magisk

**Required.** `wmctl` boots every profile with Magisk so ADB and apps can get root. Install the
Magisk bootstrap once with [**waydroid_script**](https://github.com/casualsnek/waydroid_script):

```sh
git clone https://github.com/casualsnek/waydroid_script
cd waydroid_script
python3 -m venv venv
venv/bin/pip install -r requirements.txt
sudo venv/bin/python3 main.py install magisk
```

This writes the bootstrap to `/var/lib/waydroid/overlay/system/etc/init`. `wmctl` copies it into each
profile, so your stock Waydroid overlay isn't modified any further. The same script can also add
`libhoudini`/`libndk` ARM translation, Widevine, and other extras.

### Step 3 — Install Waydroid Manager

```sh
git clone https://github.com/afzlwtu-2/waydroid-manager
cd waydroid-manager
./install.sh
```

`install.sh` checks every prerequisite above, links `wmctl` into `~/.local/bin`, and runs
`wmctl doctor`. Run it as your desktop user, not root. `wmctl` calls `sudo` only for the steps that need it.

```console
$ wmctl doctor
[ok] kernel Binder filesystem
[ok] cgroup v2
[ok] dnsmasq
[ok] slirp4netns
[ok] Waydroid Magisk bootstrap /var/lib/waydroid/overlay/system/etc/init
[ok] GPU render node /dev/dri/renderD128 (intel)
[ok] agent-1 subnet 192.168.233.0/24 is available
...
```

## ⚡ Quick start

```sh
wmctl status                          # list profiles and whether they're running
wmctl start agent-1                   # boot a profile (headless by default)
wmctl attach agent-1                  # open a viewer for it
wmctl adb agent-1 shell wm size       # run ADB against that profile
wmctl shell agent-1 su -c id          # root shell
wmctl stop agent-1                    # stop it and keep its data
```

Create your own profiles:

```sh
wmctl add work --window --width 1280 --height 800      # a windowed tablet-size profile
wmctl add bot --headless --width 1080 --height 1920    # a headless phone-size profile
wmctl add scratch --disposable                         # a throwaway profile
wmctl start work
wmctl rename bot farm-bot                              # keep data, IP and instance ID
wmctl delete scratch                                   # disposable profiles only
```

### Command reference

| Command | Purpose |
| --- | --- |
| `wmctl doctor [PROFILE]` | Check host prerequisites without starting anything |
| `wmctl plan [PROFILE]` | Show addresses, resolutions and paths as JSON |
| `wmctl status [PROFILE] [--json]` | Runtime state, live resolution, orientation, volume, ADB target, autostart |
| `wmctl start\|restart PROFILE` | Boot with `--headless`/`--window`, `--width`, `--height`, `--orientation`, `--volume`, `--mute` |
| `wmctl stop PROFILE` | Stop and keep Android data |
| `wmctl logs PROFILE` | Show the profile's systemd journal |
| `wmctl attach PROFILE` | Raise the window, or open a scrcpy viewer for a headless profile |
| `wmctl enable\|disable PROFILE [--now]` | Turn systemd autostart on or off |
| `wmctl add\|create PROFILE` | Register a profile (`--testing`, `--disposable`, `--address`, `--adb-public-key`) |
| `wmctl import-stock PROFILE` | Clone your stopped stock Waydroid data into a managed profile |
| `wmctl rename OLD NEW` | Rename and keep data, IP and instance ID |
| `wmctl delete PROFILE` | Delete a stopped disposable profile and its data |
| `wmctl volume PROFILE [PERCENT\|--mute]` | Read or set Android media volume |
| `wmctl adb\|shell PROFILE ...` | ADB or Android shell against a profile |
| `wmctl mcp --testing AGENT\|--profile PROFILE` | Serve MCP tools over stdio |

## 🌐 Networking

`wmctl` builds the network for you. All managed profiles share one private `/24` subnet
(`192.168.233.0/24` by default).

```mermaid
flowchart LR
    subgraph host["Linux host"]
        direction LR
        net["wmctl network service<br/>(systemd)"]
        br["Linux bridge<br/>192.168.233.1"]
        dns["dnsmasq<br/>static DHCP leases"]
        slirp["slirp4netns NAT<br/>gateway .2 · DNS .3"]
        fw["nftables<br/>isolation rules"]
        net --> br & dns & slirp & fw
    end
    A["Android profile A<br/>192.168.233.11"] --- br
    B["Android profile B<br/>192.168.233.12"] --- br
    C["Android profile C<br/>192.168.233.20"] --- br
    slirp --> internet(("Internet"))
```

- **The bridge, DHCP and firewall start with the first profile and are removed after the last one stops.** A transient systemd service owns them, and its `ExecStopPost` cleans up even after a crash.
- **Static, predictable IPs.** Each profile has a fixed address, so `adb connect 192.168.233.11:5555` always reaches the same profile.
- **Profiles reach each other directly**, and reach the internet through user-mode NAT (`slirp4netns`). Your host's firewall, routes and existing interfaces aren't changed.
- **No conflicts.** `wmctl add` picks a free address, and `wmctl doctor` blocks a subnet that overlaps an existing host route. The stock Waydroid network (`192.168.240.0/24`) keeps working beside it.

Guest addresses use `.4`–`.254`. The bridge uses `.1`, and the NAT gateway and DNS use `.2` and `.3`.

## ⚙️ systemd integration

Each running profile is a **transient systemd service** started with `systemd-run`. It uses a delegated
cgroup v2 subtree, a private mount namespace, `Type=notify` readiness and start/stop timeouts. The shared
network is a second service whose lifetime follows its members. Use `wmctl logs PROFILE` or `journalctl`
to see what happened during a boot.

### Start profiles at boot with systemd

```sh
wmctl enable agent-2           # start agent-2 automatically
wmctl enable work --now        # enable and start it right away
wmctl disable work --now       # disable and stop it
```

`wmctl enable` writes a `wmctl@.service` template to `~/.config/systemd/user/` and adds the profile
to the right target:

| Profile type | Started by | When |
| --- | --- | --- |
| Headless | `default.target` | When your user manager starts (at login, or at boot with lingering) |
| Windowed | `graphical-session.target` | When your Wayland desktop session starts |

`rename` and `delete` keep the autostart links up to date, and `wmctl status` shows which profiles are enabled.

Unattended starts need two one-time settings:

```sh
# 1. Start your user services at boot, before you log in (headless profiles)
sudo loginctl enable-linger "$USER"

# 2. Allow wmctl's privileged steps without a password prompt
sudo visudo -f /etc/sudoers.d/waydroid-manager
```

```sudoers
# /etc/sudoers.d/waydroid-manager — replace "alice" with your user name
alice ALL=(root) NOPASSWD: /usr/bin/systemd-run, /usr/bin/systemctl, /usr/bin/journalctl, /usr/bin/lxc-attach, /usr/bin/python3
```

> [!WARNING]
> Passwordless `systemd-run` and `python3` are equivalent to passwordless root for that user. Only add
> this rule on a single-user machine you control. Interactive `wmctl start` works without it and asks for your password.

> [!TIP]
> A profile with `height = 0` measures the desktop work area at boot. For a headless profile that starts
> before login, give it a fixed height, or set `WMCTL_WORKAREA_HEIGHT` in the unit's environment.

## 🖥️ Display modes: windowed and headless

- **Windowed** profiles open a native Wayland window on your desktop.
- **Headless** profiles run on a dedicated Gamescope compositor inside the profile's systemd service.
  Closing the viewer leaves Android running. `wmctl attach` reconnects with scrcpy, which decodes the
  stream with host VA-API.

Switch modes for one boot with `--headless` or `--window`, or permanently with `headless = true/false` in the config:

```sh
wmctl restart agent-1 --window
wmctl start agent-2 --width 1080 --height 1920 --orientation portrait --mute
```

## 🔐 Root, ADB and input

- **Magisk** comes from the bootstrap installed in [Step 2](#step-2--root-waydroid-with-magisk). Startup installs the full Magisk app (replacing the boot stub). Apps request `su` through Magisk's normal prompt, and the authenticated ADB shell is granted `su`.
- **ADB without prompts.** Startup trusts `adb_public_key` from the profile, or your `~/.android/adbkey.pub`. Each profile also gets a private host ADB server that `wmctl adb` and MCP use.
- **App scanning off.** Google Play Protect scanning, unknown-app uploads and ADB install verification are disabled and checked at every boot. Signature, compatibility and permission checks still apply.
- **Clean keyboard input.** Android's on-screen keyboard and voice-input services are disabled, and the Left/Right Meta keys are unmapped, so `Super+<key>` stays with your compositor.

## 🎮 Graphics

The host GPU render node is passed through and the matching Vulkan driver in the vendor image is selected.
On Intel, the Android UI uses Skia OpenGL to avoid a launcher crash during Vulkan initialization. Apps can
still use the Intel Vulkan driver and its Vulkan Video extensions. MediaCodec support depends on the codecs
in your Waydroid image.

## 🛠️ Configuration

Profiles live in [`profiles.toml`](profiles.toml) (or pass `--config /path/to/profiles.toml`):

```toml
[images]
directory = "/var/lib/waydroid/images"

[network]
subnet = "192.168.233.0/24"

[profiles.agent-1]
instance = "wma"                 # unique ID: names the unit, bridge membership and data directory
address = "192.168.233.11/24"    # fixed guest IP on the shared subnet
width = 480
height = 0                       # 0 = desktop work-area height
testing = true                   # let MCP agents claim this profile

[profiles.work]
instance = "wmwork"
address = "192.168.233.20/24"
width = 1280
height = 800
headless = false                 # open a Wayland window
adb_public_key = "~/.android/adbkey.pub"
```

Persistent Android data and overlays live in `/var/lib/waydroid-manager/<uid>/<instance>/`. Run
`wmctl plan` to see every resolved path. Use `wmctl restart PROFILE` to apply changes and keep the data.

## 🤖 MCP server for AI agents

`wmctl mcp` is a local stdio [Model Context Protocol](https://modelcontextprotocol.io) server built on the
official Python MCP SDK (run through [uv](https://docs.astral.sh/uv/)). Agents such as Claude Code and Codex
can manage Android test devices on their own:

| Tool | Description |
| --- | --- |
| `waydroid_profiles` | List profiles, availability, reservations and disposable status |
| `waydroid_add_profile` / `waydroid_delete_profile` / `waydroid_rename_profile` | Create and remove `<agent>-*` disposable test profiles |
| `waydroid_claim` / `waydroid_release` | Reserve up to 5 profiles in parallel; returns an explicit ADB serial |
| `waydroid_profile_action` | `start`, `stop` or `restart`, optionally headless or at a set size |
| `android_shell` | Run shell commands such as `input` or `am` |
| `android_screenshot` | Capture a PNG screenshot |
| `android_install_apk` | Install an APK |
| `waydroid_volume` | Read or set media volume |

```json
{
  "mcpServers": {
    "waydroid": {
      "command": "/absolute/path/to/waydroid-manager/wmctl",
      "args": ["mcp", "--testing", "claude"]
    }
  }
}
```

- `--testing AGENT` exposes the shared testing pool. Disposable profiles must be named `<agent>-*`, and the ones an agent creates are stopped and deleted on `waydroid_release` or when the server exits.
- `--profile PROFILE` pins a client to a single profile.
- Start the client with your desktop's Wayland environment and `PATH`. Lifecycle tools use non-interactive `sudo` (see [systemd](#start-profiles-at-boot-with-systemd)). Set the client's tool timeout to at least 305 seconds for cold boots.

`wmctl install-agent-guard` adds a `waydroid` shim to `~/.local/bin` that points agents to `wmctl`
instead of the stock CLI. Add `--system` to cover `sudo`'s PATH too.

## 📦 Import your existing Waydroid

```sh
waydroid session stop            # the stock session must be stopped
wmctl import-stock home --window
wmctl start home
```

This clones your stock Android data, overlays and custom properties with filesystem reflinks and leaves the
original storage in place for rollback.

## ❓ FAQ

<details>
<summary><b>How do I run multiple Waydroid instances at the same time?</b></summary>

Install Waydroid Manager, then `wmctl add NAME` for each instance and `wmctl start NAME`. Each instance is a
separate LXC container with its own data, IP and ADB port. The instances share the read-only Android images.
</details>

<details>
<summary><b>Does it change my normal Waydroid setup?</b></summary>

No. The stock `waydroid` session, its data, images and network keep working beside the managed
profiles. Managed profiles mount the images read-only and keep their own state in `/var/lib/waydroid-manager`.
</details>

<details>
<summary><b>Can I run Waydroid headless, without a desktop window?</b></summary>

Yes. Headless is the default. Each headless profile runs its own Gamescope compositor, and you can attach a
scrcpy viewer whenever you want to see it. Combined with `wmctl enable` and lingering, headless profiles can
boot with the machine.
</details>

<details>
<summary><b>Do I need to set up a bridge, iptables or DHCP for Waydroid networking?</b></summary>

No. `wmctl` creates the bridge, nftables rules, dnsmasq DHCP and NAT when the first profile starts, and
removes them after the last one stops.
</details>

<details>
<summary><b>Is root required?</b></summary>

Yes. Profiles boot with Magisk. Install the bootstrap once with `waydroid_script` (see
[Step 2](#step-2--root-waydroid-with-magisk)); `wmctl doctor` reports it if it's missing.
</details>

<details>
<summary><b>Does it work on X11?</b></summary>

Windowed profiles need a Wayland session, as Waydroid itself does. Headless profiles bring their own
Gamescope compositor, and you can view them with scrcpy from any desktop.
</details>

## 🧪 Development

```sh
uv run --with "mcp>=2.3,<3" python3 -m unittest discover -s tests -v
```

The tests mock `sudo`, `systemctl` and the network tools, so they run without starting Android.

---

<div align="center">

**Waydroid Manager**: multi-instance Waydroid, headless Android containers, automatic LXC networking,
systemd autostart, Magisk root and an MCP server for AI agents on Linux.

If it saves you time, ⭐ star the repo.

</div>
