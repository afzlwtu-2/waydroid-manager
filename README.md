# Waydroid Manager

`wmctl` runs extra Android instances on your existing Wayland desktop. Each
profile has its own full Android window, resolution, IPv4 address, authenticated
ADB endpoint, user data and writable overlays. Profiles can mount the same
Waydroid system and vendor images read-only.

## Start a profile

Run these commands as your desktop user from the project directory. Starting
and stopping profiles uses `sudo` for the LXC container and network setup.

```sh
./wmctl doctor
./wmctl start agent-a
./wmctl status
./wmctl adb agent-a
./wmctl adb agent-a shell wm size
./wmctl stop agent-a
```

When Android asks to allow USB debugging, approve the key in that profile's
window and connect again. You can also connect directly with `adb connect
192.168.231.10:5555` and target it with `adb -s 192.168.231.10:5555`.

| Profile | Android IP | ADB target | Resolution |
| --- | --- | --- | --- |
| `agent-a` | `192.168.231.10` | `192.168.231.10:5555` | 1280 × 720 |
| `agent-b` | `192.168.232.10` | `192.168.232.10:5555` | 1920 × 1080 |

Start `agent-b` the same way while `agent-a` is running. Use `./wmctl restart
agent-a` to apply configuration changes and keep the profile's Android data.
Use `./wmctl logs agent-a` to see its boot logs or diagnose a failed launch.

## Configuration

Edit [profiles.toml](profiles.toml) or pass `--config /path/to/profiles.toml`
before the command. Set `instance` to a unique short identifier and choose a
private IPv4 /24 per profile. The guest address can use host numbers 4 through
254. The bridge uses .1 and the userspace network uses .2 and .3 for its gateway
and DNS. `./wmctl plan` shows the resulting addresses, resolution and paths.
Persistent data and overlays live under `/var/lib/waydroid-manager/<uid>/<instance>/`.

For unattended ADB, set `adb_public_key = "~/.android/adbkey.pub"` in that
profile. Android will trust that public key at boot. With `adb` on the
starting user's `PATH`, each profile gets a private host ADB server for
`wmctl adb` and MCP. To use a custom key, configure its public file and set
`ADB_VENDOR_KEYS` to the corresponding private key before starting the profile.

The backend uses the installed Waydroid LXC templates and requires a Linux
systemd host with cgroup v2, Binder, LXC, `ip`, `nft`, `dnsmasq`, `slirp4netns`,
`sudo` and Python 3.11 or newer. Install Android Platform Tools for `adb`.

## MCP for AI agents

Run `./wmctl mcp` as a local stdio MCP server. It uses the official Python MCP
SDK through [uv](https://docs.astral.sh/uv/). Configure an MCP client to launch
it with the same Wayland environment and `PATH` as your desktop session.
Lifecycle tools use noninteractive `sudo`, so the client needs the same
authorization as an unattended `wmctl start`.

Example client configuration for an agent assigned to one instance.

```json
{
  "mcpServers": {
    "waydroid": {
      "command": "/absolute/path/to/waydroid-manager/wmctl",
      "args": ["mcp", "--profile", "agent-a"]
    }
  }
}
```

Leave out `--profile` to expose all profiles in the selected configuration.
The server offers profile discovery and lifecycle controls, Android shell
commands, PNG screenshots and APK installation. Use `android_shell` with
`input` or `am` to interact with Android apps. Set `adb_public_key` for
unattended access and set the client's tool timeout to at least 200 seconds
for cold boots.
