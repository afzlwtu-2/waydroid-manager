<div align="center">

# 📱 Waydroid Manager

### Run multiple isolated Android containers on Linux, side by side, with one command

**`wmctl`** turns a single [Waydroid](https://waydro.id) install into a fleet of independent Android profiles.
Each one gets its own data, IP address, resolution, ADB endpoint and root. Run them in Wayland windows
or fully headless, start them at boot with systemd, and let AI agents drive them over MCP.

[![Platform: Linux](https://img.shields.io/badge/platform-Linux-FCC624?logo=linux&logoColor=black)](#-requirements)
[![Wayland](https://img.shields.io/badge/display-Wayland%20%7C%20headless-1f6feb)](#-display-modes-windowed-and-headless)
[![Python 3.11+](https://img.shields.io/badge/python-3.11%2B-3776AB?logo=python&logoColor=white)](#-requirements)
[![systemd](https://img.shields.io/badge/init-systemd-30D475)](#start-profiles-at-boot-with-systemd)
[![Root: Magisk](https://img.shields.io/badge/root-Magisk-00AF9C)](#step-2--root-waydroid-with-magisk)
[![MCP server](https://img.shields.io/badge/AI%20agents-MCP%20server-8A2BE2)](#mcp-server-for-ai-agents)

```sh
curl -fsSL https://raw.githubusercontent.com/afzlwtu-2/waydroid-manager/main/install.sh | bash
```

[Features](#-features) •
[Installation](#-installation) •
[Quick start](#-quick-start) •
[Dashboard](#-dashboard) •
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
tears down all of the networking and interfaces itself, supervised by systemd. Manage everything from the
**dashboard** (`wmctl ui`) or the command line.

<p align="center">
  <img src="docs/screenshots/dashboard-dark.png" alt="Waydroid Manager dashboard showing two running Android instances with live screens, CPU, memory, network and disk usage" width="100%">
</p>

```console
$ wmctl start phone && wmctl start tablet
phone is ready at 192.168.233.1:5555 (720x1280)
tablet is ready at 192.168.233.2:5555 (1280x800)

$ wmctl status
PROFILE  STATE      ADB                 IMAGE    ANDROID              ROOT         CPU   RAM      DISPLAY   MEDIA
phone    ● running  192.168.233.1:5555  VANILLA  13 (LineageOS 20.0)  Magisk 26.3  1.3%  342 MiB  720×1280  40%    available
tablet   ● running  192.168.233.2:5555  GAPPS    13 (LineageOS 20.0)  Magisk 26.3  3.5%  1.7 GiB  1280×800  muted
Latest Waydroid image: LineageOS 20.0 (Android 13), 2026-09-27 [GAPPS, VANILLA]
```

## ✨ Features

| | Feature | What you get |
| --- | --- | --- |
| 🖥️ | **Beautiful dashboard** | `wmctl ui` shows every instance with a live screen, state, CPU, memory, network and disk charts. Start, stop, restart, bring to front, switch between headless and window, change resolution and volume, toggle autostart, run shell commands and read logs. |
| 🧩 | **Multiple Waydroid instances** | Run any number of Android profiles at once, each with isolated `/data`, overlays, Binder devices and LXC container. |
| 🌐 | **Automatic networking** | A managed Linux bridge, nftables firewall, `dnsmasq` DHCP with static leases and `slirp4netns` NAT. Each profile gets a fixed IP and the profiles can reach each other. |
| 🔑 | **No passwordless sudo needed** | A small root-owned helper is the only privileged entry point. The installer authorizes just that helper through a scoped sudo or polkit rule, so you don't need general passwordless sudo. |
| 🐧 | **One-line install on any systemd distro** | `curl … \| bash` installs host packages on Arch, Debian/Ubuntu, Fedora and openSUSE, and can set up Magisk for you. |
| ⚙️ | **systemd native** | Each profile and the shared network run as systemd services with cgroup v2 delegation and clean `ExecStopPost` teardown. `wmctl enable` starts profiles at login or boot. |
| 🖥️ | **Windowed or headless** | Native Wayland windows, or headless profiles on a private Gamescope compositor you can `attach` to with scrcpy at any time. |
| 📐 | **Per-profile resolution** | Choose width, height and orientation for each profile or for a single boot. `height = 0` fits the desktop work area. |
| 🔐 | **Root by default** | Every profile gets Magisk from your Waydroid bootstrap. The full Magisk app is installed and ADB shell gets `su`. |
| 🔌 | **Zero-prompt ADB** | Your host ADB key is trusted at boot. Every profile has a stable `IP:5555` target and its own private ADB server. |
| 🎮 | **GPU acceleration** | Passes the host render node through and selects the matching Vulkan driver, with an Intel launcher workaround. |
| 🔊 | **Audio control** | Read or set each profile's Android media volume, or start muted. |
| ♻️ | **Disposable profiles** | Throwaway Android instances for one task. `wmctl delete` removes all their data, and idle ones are auto-deleted after 2 hours stopped. |
| 📦 | **Import your existing Waydroid** | Clone the stock Waydroid data into a managed profile with reflinks, keeping the original for rollback. |
| 🛡️ | **Leaves your personal Waydroid alone** | The stock session, its data and images aren't touched. Shared images are mounted read-only. |
| 🤖 | **MCP server for AI agents** | Claude, Codex and other MCP clients can claim, boot, screenshot, shell into and install APKs on up to five profiles in parallel. |
| ⌨️ | **Desktop-friendly input** | Meta (Windows) keys are unmapped inside Android so your compositor shortcuts don't open Google Assistant. |

## 📋 Requirements

- A Linux desktop with **systemd**, **cgroup v2** and kernel **Binder** support (`binder_linux`, or a kernel such as linux-zen or CachyOS that ships it)
- **Python 3.11+**
- `sudo` or polkit (`pkexec`) — any normal desktop install has one
- `lxc`, `iproute2` (`ip`), `nftables` (`nft`), `dnsmasq`, `slirp4netns` (the installer installs these)
- Optional: Android Platform Tools (`adb`), `gamescope` for headless profiles, `scrcpy` to view headless profiles, [`uv`](https://docs.astral.sh/uv/) for the MCP server

<details>
<summary>Install the host packages yourself (the installer does this for you)</summary>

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

Run the one-line installer as your normal desktop user:

```sh
curl -fsSL https://raw.githubusercontent.com/afzlwtu-2/waydroid-manager/main/install.sh | bash
```

It asks for your password **once**, then:

1. installs the host packages for your distro (`pacman`, `apt`, `dnf` or `zypper`)
2. checks Waydroid, its images and the Magisk bootstrap, and offers to run Step 2 for you if Magisk is missing
3. installs Waydroid Manager to `/opt/waydroid-manager` (root-owned) and links `/usr/local/bin/wmctl`
4. creates the `waydroid-manager` group, adds you to it, and authorizes **only** `wmctl-helper` through a scoped sudo rule and a polkit rule
5. runs `wmctl doctor`

```sh
# Options: pass them after "bash -s --"
curl -fsSL https://raw.githubusercontent.com/afzlwtu-2/waydroid-manager/main/install.sh | bash -s -- --yes --with-magisk
#   --yes           answer yes to every prompt
#   --with-magisk   install Magisk with waydroid_script if it's missing
#   --no-deps       skip installing host packages
#   --ref v1.0      install a specific branch or tag
#   --user NAME     authorize another desktop user (when running as root)
#   --uninstall     remove wmctl, the helper and its rules (keeps your Android data)
```

Prefer to read it first? `git clone https://github.com/afzlwtu-2/waydroid-manager && cd waydroid-manager && less install.sh && ./install.sh`.
The installer uses the checkout it runs from.

```console
$ wmctl doctor
[ok] kernel Binder filesystem
[ok] cgroup v2
[ok] dnsmasq
[ok] slirp4netns
[ok] privileged helper via sudo rule (no password)
[ok] Waydroid Magisk bootstrap /var/lib/waydroid/overlay/system/etc/init
[ok] GPU render node /dev/dri/renderD128 (intel)
[ok] phone network 192.168.232.0/23 is available
...
```

### How privileges work

`wmctl` runs as you. Creating LXC containers, bridges and firewall rules needs root, so every
privileged step goes through **`wmctl-helper`**, a small root-owned program in `/opt/waydroid-manager`:

- It acts only on **your own** profiles, identified by the user ID that `sudo` or `pkexec` reports. It can't touch another user's instances or the stock Waydroid session.
- It validates each request: instance names, private `/24` addresses, root-owned Android images, a Wayland socket you own, and ADB keys you can read.
- It's the **only** command the installer authorizes. You don't need general passwordless sudo.

`wmctl` picks the first method that works: the installed sudo rule, then the polkit rule, then an
ordinary `sudo` password prompt in a terminal, then a `pkexec` prompt. Without the installer, `wmctl` still works
from a Git checkout and asks for your password when it needs root.

> [!NOTE]
> Membership in the `waydroid-manager` group lets that user start root-run Android containers, much like the
> `docker` or `libvirt` groups. Add only users you trust.

## ⚡ Quick start

```sh
wmctl status                          # list profiles and whether they're running
wmctl start phone                     # boot a profile (headless by default)
wmctl attach phone                    # open a viewer for it
wmctl adb phone shell wm size         # run ADB against that profile
wmctl shell phone su -c id            # root shell
wmctl stop phone                      # stop it and keep its data
```

Your profiles live in `~/.config/waydroid-manager/profiles.toml`, which is created from
[`profiles.example.toml`](profiles.example.toml) on first run. It contains a headless `phone` and a windowed `tablet`.
Create your own profiles:

```sh
wmctl add work --window --width 1280 --height 800      # a windowed tablet-size profile
wmctl add bot --headless --width 1080 --height 1920    # a headless phone-size profile
wmctl add scratch --disposable                         # a throwaway profile
wmctl start work
wmctl rename bot farm-bot                              # keep data, IP and instance ID
wmctl delete scratch                                   # disposable profiles only
wmctl delete -f farm-bot                               # force-delete a non-disposable profile and its data
```

### Command reference

| Command | Purpose |
| --- | --- |
| `wmctl ui [--browser\|--no-open]` | Open the dashboard |
| `wmctl doctor [PROFILE]` | Check host prerequisites without starting anything |
| `wmctl plan [PROFILE]` | Show addresses, resolutions and paths as JSON |
| `wmctl status [PROFILE] [--json] [--brief]` | Runtime state, image edition (`GAPPS`, `VANILLA`, or `GAPPS (Google services off)` when VANILLA images are missing; JSON `gapps` and `edition`), Android/LineageOS version and build date, Magisk version, CPU (percent of one core, sampled over 0.5 s) and RAM, live resolution, orientation, volume, ADB target, autostart. It also shows the newest Waydroid image on each channel (checked at ota.waydro.id, cached for 6 hours) and flags profiles that boot an older build. Versions are read once per boot; a stopped profile shows what its images held when a profile last ran them. `--brief` skips the CPU sample, the update check and new version queries |
| `wmctl start\|restart PROFILE` | Boot with `--headless`/`--window`, `--width`, `--height`, `--orientation`, `--volume`, `--mute`, `--bridge`/`--isolate` |
| `wmctl stop PROFILE` | Stop and keep Android data |
| `wmctl logs PROFILE` | Show the profile's systemd journal |
| `wmctl attach PROFILE \| --all` | Raise the native window or open a scrcpy viewer for one running profile, or `--all` running profiles at once |
| `wmctl enable\|disable PROFILE [--now]` | Turn systemd autostart on or off |
| `wmctl add\|create PROFILE` | Register a profile (`--testing`, `--disposable`, `--gapps`, `--isolate`, `--address`, `--adb-public-key`). New profiles boot VANILLA in bridge mode unless `--gapps` or `--isolate` is given |
| `wmctl import-stock PROFILE` | Clone your stopped stock Waydroid data into a managed profile |
| `wmctl rename OLD NEW` | Rename and keep data, IP and instance ID |
| `wmctl delete [-f] PROFILE` | Delete a stopped disposable profile and its data (`-f` also deletes non-disposable profiles) |
| `wmctl volume PROFILE [PERCENT\|--mute]` | Read or set Android media volume |
| `wmctl adb\|shell PROFILE ...` | ADB or Android shell against a profile |
| `wmctl mcp --testing AGENT\|--profile PROFILE` | Serve MCP tools over stdio |

## 📊 Dashboard

```sh
wmctl ui                # opens an app window (Chromium-based browser) or your default browser
wmctl ui --browser      # always use the default browser
wmctl ui --no-open      # just print the URL
```

After installing, the dashboard is also in your app menu as **Waydroid Manager**.

<table>
<tr>
<td width="50%"><img src="docs/screenshots/instance-overview.png" alt="Instance detail with live screen and CPU, memory, network and disk I/O charts"></td>
<td width="50%"><img src="docs/screenshots/display-settings-light.png" alt="Display and audio settings: headless or window mode, resolution presets, orientation, volume and autostart"></td>
</tr>
</table>

Everything the CLI can do is available here:

| Area | What you can do |
| --- | --- |
| **Instances** | Live screen preview, state (running, booting, stopping, failed), ADB target with copy, resolution and orientation, mode, testing claims, disposable and autostart badges. Filter and search. |
| **Resource usage** | Per instance: CPU (% of host and cores), memory (current and peak), network down/up, disk read/write, processes and uptime, with 3-minute history charts. Host summary in the header. |
| **Control** | Start, stop, restart, **bring to front** (raise the window or open a scrcpy viewer for a headless instance), and switch between headless and window. |
| **Display & audio** | Resolution presets or custom size, orientation, media volume and mute (applied live), start or restart with those settings. |
| **Startup** | Toggle systemd autostart per instance. |
| **Shell & logs** | Run `adb shell` commands (with `su -c` for root) from a console with history and snippets, and read the systemd journal. |
| **Profiles** | Create profiles with device presets, testing pool and disposable options, import your stock Waydroid, rename, and delete disposable profiles. |
| **Health check** | Run `wmctl doctor` and see every prerequisite. |

The dashboard server listens on `127.0.0.1` only, needs a random per-launch token, rejects foreign `Host`
headers, and runs every action through `wmctl`. Resource numbers come from each instance's systemd cgroup
and bridge port, so reading them needs no root. It stops on its own after 15 minutes without an open
dashboard (`--idle-exit SECONDS`, `0` keeps it running).

## 🌐 Networking

`wmctl` builds the network for you. All managed profiles share one private `/24` subnet
(`192.168.233.0/24` by default). When the subnet's third number is odd, as in the default,
the bridge, gateway and DNS live in the `/24` below it (`192.168.232.1`–`.3`) on a shared
`/23` link, so profiles can use every address from `.1` to `.254`.

```mermaid
flowchart LR
    subgraph host["Linux host"]
        direction LR
        net["wmctl network service<br/>(systemd)"]
        br["Linux bridge<br/>192.168.232.1"]
        dns["dnsmasq<br/>static DHCP leases"]
        slirp["slirp4netns NAT<br/>gateway 192.168.232.2 · DNS .3"]
        fw["nftables<br/>isolation rules"]
        net --> br & dns & slirp & fw
    end
    A["Android profile A<br/>192.168.233.1"] --- br
    B["Android profile B<br/>192.168.233.2"] --- br
    C["Android profile C<br/>192.168.233.3"] --- br
    slirp --> internet(("Internet"))
```

- **The bridge, DHCP and firewall start with the first profile and are removed after the last one stops.** A transient systemd service owns them, and its `ExecStopPost` cleans up even after a crash.
- **Static, predictable IPs.** Each profile has a fixed address, so `adb connect 192.168.233.1:5555` always reaches the same profile.
- **Bridge mode by default (host ↔ Waydroid).** Every running profile can ping and access host services at the bridge's fixed IP (`192.168.232.1`, reported as `host_address` in `plan`, `status --json`, and MCP `waydroid_claim`), and host `127.0.0.1` loopback services at `gateway` (`192.168.232.2`). The host can ping and reach services on every Waydroid profile directly (`192.168.233.1`, `.2`, …). Pass `--isolate` (CLI `add`/`start`/`restart` or MCP `isolate=true`) to block an instance from accessing the host while keeping DHCP, internet/DNS, and host-initiated ADB working.
- **Profiles reach each other directly**, and reach the internet through user-mode NAT (`slirp4netns`). Scoped host firewall rules for the active bridge are removed automatically when the last profile stops.
- **Freed addresses are reused.** `wmctl add` assigns the lowest unused guest address on the subnet (starting at `.1` on an odd `/24` or `.4` on an even one), so deleting a profile returns its address to the pool for the next profile.
- **No conflicts.** `wmctl doctor` blocks a subnet that overlaps an existing host route. The stock Waydroid network (`192.168.240.0/24`) keeps working beside it.

On an odd `/24` (the default) guest addresses use `.1`–`.254`, and Android sees a `/23` netmask.
On an even `/24` the bridge, NAT gateway and DNS take its own `.1`, `.2` and `.3` (slirp4netns
fixes the last two), so guests use `.4`–`.254`. Profiles that were already running on the
older `/24` bridge keep it until the last of them stops; new ones on `.4` and up join them
meanwhile.

## ⚙️ systemd integration

Each running profile is a **transient systemd service** started with `systemd-run`. It uses a delegated
cgroup v2 subtree, a private mount namespace, `Type=notify` readiness and start/stop timeouts. The shared
network is a second service whose lifetime follows its members. Use `wmctl logs PROFILE` or `journalctl`
to see what happened during a boot.

### Start profiles at boot with systemd

```sh
wmctl enable phone             # start phone automatically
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

These units start without a password because the installer authorized `wmctl-helper`
([How privileges work](#how-privileges-work)). To start headless profiles at boot, before anyone logs in, enable lingering once:

```sh
sudo loginctl enable-linger "$USER"
```

> [!TIP]
> A profile with `height = 0` measures the desktop work area at boot. For a headless profile that starts
> before login, give it a fixed height, or set `WMCTL_WORKAREA_HEIGHT` in the unit's environment.

## 🪟 Display modes: windowed and headless

- **Windowed** profiles open a native Wayland window on your desktop.
- **Headless** profiles run on a dedicated Gamescope compositor inside the profile's systemd service.
  Closing the viewer leaves Android running. `wmctl attach` reconnects with scrcpy, which decodes the
  stream with host VA-API.

Switch modes for one boot with `--headless` or `--window`, or permanently with `headless = true/false` in the config:

```sh
wmctl restart phone --window
wmctl start tablet --width 1080 --height 1920 --orientation portrait --mute
```

## 🔐 Root, ADB and input

- **Magisk** comes from the bootstrap installed in [Step 2](#step-2--root-waydroid-with-magisk). Startup installs the full Magisk app (replacing the boot stub). Apps request `su` through Magisk's normal prompt, and the authenticated ADB shell is granted `su`.
- **ADB without prompts.** Startup trusts `adb_public_key` from the profile, or your `~/.android/adbkey.pub`. Each profile also gets a private host ADB server that `wmctl adb` and MCP use.
- **No Google apps by default.** New profiles boot `images.vanilla_directory` (VANILLA, `gapps = false`), so no "device isn't Play Protect certified" notification appears. `--gapps` (or `gapps = true`) boots the GAPPS images; imported stock profiles and older entries without the key keep GAPPS. If the VANILLA images are missing, a `gapps = false` profile boots GAPPS with Google Play services, the Services Framework and the Play Store disabled. Heads-up pop-ups are off on every profile except imported stock ones.
- **App scanning off.** Google Play Protect scanning, unknown-app uploads and ADB install verification are disabled and checked at every boot. Signature, compatibility and permission checks still apply.
- **Clean keyboard input.** Android's on-screen keyboard and voice-input services are disabled, and the Left/Right Meta keys are unmapped, so `Super+<key>` stays with your compositor.

## 🎮 Graphics

The host GPU render node is passed through and the matching Vulkan driver in the vendor image is selected.
On Intel, the Android UI uses Skia OpenGL to avoid a launcher crash during Vulkan initialization. Apps can
still use the Intel Vulkan driver and its Vulkan Video extensions. MediaCodec support depends on the codecs
in your Waydroid image.

## 🛠️ Configuration

Profiles live in `~/.config/waydroid-manager/profiles.toml`. Set `WMCTL_CONFIG` or pass `--config PATH` to use
another file. A Git checkout that has its own `profiles.toml` uses that file instead.

```toml
[images]
directory = "/var/lib/waydroid/images"

[network]
subnet = "192.168.233.0/24"

[profiles.phone]
instance = "wmph"                # unique ID (1-6 chars): names the unit and data directory
address = "192.168.233.1/24"     # fixed guest IP on the shared subnet (.1 to .254 on an odd /24)
width = 720
height = 1280                    # 0 = desktop work-area height
headless = true
testing = true                   # let MCP agents claim this profile

[profiles.work]
instance = "wmwork"
address = "192.168.233.2/24"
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
| `waydroid_profiles` | List profiles, availability, reservations, disposable status and image edition (`gapps`, `edition`) |
| `waydroid_add_profile` / `waydroid_delete_profile` / `waydroid_rename_profile` | Create and remove `<agent>-*` disposable test profiles (`name` is accepted as an alias of `profile`) |
| `waydroid_claim` / `waydroid_release` | Reserve up to 5 profiles in parallel; returns an explicit ADB serial and the image edition. A boot that stalls is retried once, and a named profile that can't be claimed gets the reason |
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
- Start the client with your desktop's Wayland environment and `PATH`. Lifecycle tools need the installer's helper authorization because MCP can't answer a password prompt. Set the client's tool timeout to at least 305 seconds for cold boots.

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
<summary><b>Do I need passwordless sudo?</b></summary>

No. The installer asks for your password once and authorizes only the root-owned `wmctl-helper`, through a
scoped sudo rule or a polkit rule. Without the installer, `wmctl` asks for your password when it needs root.
</details>

<details>
<summary><b>Which Linux distributions are supported?</b></summary>

Any systemd distribution that runs Waydroid. The installer installs packages automatically on Arch Linux,
CachyOS, Manjaro, EndeavourOS, Debian, Ubuntu, Linux Mint, Pop!_OS, Fedora and openSUSE. On other distributions,
install the packages listed in [Requirements](#-requirements) and run it with `--no-deps`.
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
From a checkout, `./wmctl` works directly and asks for your password when it needs root.

---

<div align="center">

**Waydroid Manager**: multi-instance Waydroid, headless Android containers, automatic LXC networking,
systemd autostart, Magisk root and an MCP server for AI agents on Linux.

If it saves you time, ⭐ star the repo.

</div>
